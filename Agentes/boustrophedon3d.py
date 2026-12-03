"""Adaptación 3D del algoritmo Boustrophedon A* (BA*) para terrenos con relieve.

Traduce la lógica completa de ``boustrophedon.py`` (Algoritmos 2, 3, 4 y 5;
Ecuaciones 6–9) a una rejilla discreta con mapa de elevación ``z(x, y)`` y
soporte multi-tractor compartido, compatible con ``agentesPrueba.py`` y la
escena 3D de Unity (``Simulacion3D.cs``).

Diferencias clave respecto a ``boustrophedon.py`` (2D plano, 1 robot):
- **Geometría y costos 3D**: las distancias y costos de A*, A*SPT y selección
  de punto de backtracking ``s_sp`` incorporan el desnivel ``elevation[x][y]``
  (distancia 3D sobre la superficie + penalización asimétrica por subir/bajar
  pendientes, alineada con el modelo físico de combustible del tractor).
- **Límite opcional de pendiente máxima** (``max_slope``): permite tratar
  transiciones demasiado empinadas como no transitables.
- **Modelo incremental compartido ``M``**: múltiples tractores comparten el
  conjunto de baldosas cubiertas/visitadas y descoordinan sus puntos de
  backtracking para cubrir distintas regiones sin solaparse.
- **Suavizado A*SPT seguro en rejilla**: la línea de visión 3D verifica que
  todos los pasos rasterizados permanezcan dentro de ``M``, libres de
  obstáculos y sin cortar esquinas junto a árboles/rocas.
"""
from __future__ import annotations

from dataclasses import dataclass
import heapq
import math
from typing import Iterable, Optional

import numpy as np


def kmeans_partition_2d(
    cells: list[tuple[int, int]],
    k: int,
    seed: int = 42,
    n_init: int = 5,
    max_iter: int = 100,
) -> tuple[list[set[tuple[int, int]]], list[tuple[float, float]]]:
    """Particiona las celdas sembrables en ``k`` clusters compactos con K-Means++ 2D.

    Determinista a partir de ``seed`` (sin dependencia de scikit-learn).
    Los clusters se ordenan de forma estable por centroide ``(cx, cy)``.
    """
    if k <= 1:
        if not cells:
            return [set()], [(0.0, 0.0)]
        pts = np.asarray(cells, dtype=np.float64)
        mean = pts.mean(axis=0)
        return [set(cells)], [(float(mean[0]), float(mean[1]))]

    n = len(cells)
    if n == 0:
        return [set() for _ in range(k)], [(0.0, 0.0) for _ in range(k)]

    if n <= k:
        clusters = [{c} for c in sorted(cells)] + [set() for _ in range(k - n)]
        centroids = [(float(c[0]), float(c[1])) for c in sorted(cells)] + [
            (0.0, 0.0) for _ in range(k - n)
        ]
        return clusters, centroids

    sorted_cells = sorted(cells)
    pts = np.asarray(sorted_cells, dtype=np.float64)

    best_inertia = math.inf
    best_labels: Optional[np.ndarray] = None
    best_centroids: Optional[np.ndarray] = None

    for init_idx in range(max(1, n_init)):
        rng = np.random.default_rng(seed + init_idx * 997)

        # Inicialización K-Means++
        centroids = np.empty((k, 2), dtype=np.float64)
        first_idx = int(rng.integers(0, n))
        centroids[0] = pts[first_idx]
        chosen = {first_idx}

        min_d2 = np.sum((pts - centroids[0]) ** 2, axis=1)
        for cid in range(1, k):
            total_d2 = float(min_d2.sum())
            if total_d2 <= 1e-12:
                next_idx = next(i for i in range(n) if i not in chosen)
            else:
                probs = min_d2 / total_d2
                next_idx = int(rng.choice(n, p=probs))
            centroids[cid] = pts[next_idx]
            chosen.add(next_idx)
            d2_new = np.sum((pts - centroids[cid]) ** 2, axis=1)
            min_d2 = np.minimum(min_d2, d2_new)

        labels = np.full(n, -1, dtype=np.int32)
        for _ in range(max_iter):
            # Distancias cuadradas (n, k)
            diff = pts[:, None, :] - centroids[None, :, :]
            dists_sq = np.sum(diff * diff, axis=2)
            new_labels = np.argmin(dists_sq, axis=1).astype(np.int32)

            if np.array_equal(new_labels, labels):
                break
            labels = new_labels

            for cid in range(k):
                mask = labels == cid
                if np.any(mask):
                    centroids[cid] = pts[mask].mean(axis=0)
                else:
                    # Resembrar cluster vacío en el punto más alejado de su centroide actual
                    assigned_d2 = dists_sq[np.arange(n), labels]
                    farthest = int(np.argmax(assigned_d2))
                    centroids[cid] = pts[farthest]
                    labels[farthest] = cid

        diff = pts[:, None, :] - centroids[None, :, :]
        dists_sq = np.sum(diff * diff, axis=2)
        inertia = float(dists_sq[np.arange(n), labels].sum())

        if inertia < best_inertia:
            best_inertia = inertia
            best_labels = labels.copy()
            best_centroids = centroids.copy()

    assert best_labels is not None and best_centroids is not None

    raw_clusters: list[set[tuple[int, int]]] = [set() for _ in range(k)]
    for idx, cid in enumerate(best_labels):
        raw_clusters[int(cid)].add(sorted_cells[idx])

    raw_centroids = [(float(c[0]), float(c[1])) for c in best_centroids]

    # Orden determinista por centroide (el cluster más cercano al origen queda primero)
    order = sorted(
        range(k),
        key=lambda i: (round(raw_centroids[i][0], 6), round(raw_centroids[i][1], 6)),
    )
    return [raw_clusters[i] for i in order], [raw_centroids[i] for i in order]


def assign_border_starts(
    clusters: list[set[tuple[int, int]]],
    centroids: list[tuple[float, float]],
    width: int,
    height: int,
    obstacles: list[list[int]],
    reachable: set[tuple[int, int]],
    depot: tuple[int, int] = (0, 0),
) -> list[tuple[int, int]]:
    """Asigna a cada cluster una celda inicial distinta en la orilla del terreno.

    - Si el cluster toca la orilla, elige la celda de borde perteneciente al
      cluster más cercana a su centroide (prefiriendo celdas sembrables != depot).
    - Si el cluster es interior (p. ej. con >= 5 tractores), elige la celda de
      orilla alcanzable más cercana al cluster.
    """
    all_border = sorted(
        c
        for c in reachable
        if (c[0] in (0, width - 1) or c[1] in (0, height - 1))
        and not obstacles[c[0]][c[1]]
    )
    all_border_set = set(all_border)
    taken: set[tuple[int, int]] = set()
    starts: list[tuple[int, int]] = []

    for cluster, (cx, cy) in zip(clusters, centroids):
        if not cluster:
            starts.append(depot)
            continue

        # Caso A: celdas de orilla que pertenecen al propio cluster
        border_in_cluster = [
            c for c in cluster if c in all_border_set and c not in taken
        ]
        if border_in_cluster:
            non_depot = [c for c in border_in_cluster if c != depot]
            pool = non_depot if non_depot else border_in_cluster
            chosen = min(
                pool,
                key=lambda c: (math.hypot(c[0] - cx, c[1] - cy), c[0], c[1]),
            )
            taken.add(chosen)
            starts.append(chosen)
            continue

        # Caso B: cluster interior -> celda de orilla más cercana al cluster
        avail_border = [c for c in all_border if c not in taken]
        if not avail_border:
            avail_border = all_border
        if avail_border:
            non_depot = [c for c in avail_border if c != depot]
            pool = non_depot if non_depot else avail_border
            chosen = min(
                pool,
                key=lambda b: (
                    min(math.hypot(b[0] - px, b[1] - py) for px, py in cluster),
                    math.hypot(b[0] - cx, b[1] - cy),
                    b[0],
                    b[1],
                ),
            )
            taken.add(chosen)
            starts.append(chosen)
        else:
            starts.append(depot)

    return starts


@dataclass
class Tile3D:
    """Baldosa cubierta/visitada ``s = (x, y, z)`` perteneciente al modelo ``M``."""

    x: int
    y: int
    z: float
    region_id: int = 1


class BAStar3DPlanner:
    """Planificador BA* en 3D con mapa incremental ``M`` compartido por la flota."""

    # Prioridad del Algoritmo 3 (Boustrophedon Motion): Norte -> Sur -> Este -> Oeste
    CARDINAL_PRIORITY: list[tuple[str, tuple[int, int]]] = [
        ("north", (0, 1)),
        ("south", (0, -1)),
        ("east", (1, 0)),
        ("west", (-1, 0)),
    ]

    # 8 vecinos s1..s8 según Fig. 4 de boustrophedon.py: E, NE, N, NW, W, SW, S, SE
    NEIGHBORS_8: list[tuple[int, int]] = [
        (1, 0),    # s1: Este
        (1, 1),    # s2: Noreste
        (0, 1),    # s3: Norte
        (-1, 1),   # s4: Noroeste
        (-1, 0),   # s5: Oeste
        (-1, -1),  # s6: Suroeste
        (0, -1),   # s7: Sur
        (1, -1),   # s8: Sureste
    ]

    # Pares de Ecuación (7) para detectar esquinas de backtracking mu(s)
    BACKTRACK_PAIRS: list[tuple[int, int]] = [
        (0, 7),  # b(s1, s8): E libre, SE bloqueado
        (0, 1),  # b(s1, s2): E libre, NE bloqueado
        (4, 5),  # b(s5, s6): W libre, SW bloqueado
        (4, 3),  # b(s5, s4): W libre, NW bloqueado
        (6, 5),  # b(s7, s6): S libre, SW bloqueado
        (6, 7),  # b(s7, s8): S libre, SE bloqueado
    ]

    def __init__(
        self,
        width: int,
        height: int,
        elevation: list[list[float]],
        obstacles: list[list[int]],
        difficulty: float = 2.0,
        depot: tuple[int, int] = (0, 0),
        elevation_scale: float = 2.0,
        max_slope: Optional[float] = None,
        cost_mode: str = "aspt",
    ):
        self.width = width
        self.height = height
        self.elevation = elevation
        self.obstacles = obstacles
        self.difficulty = float(difficulty)
        self.depot = tuple(depot)
        self.elevation_scale = float(elevation_scale)
        self.max_slope = max_slope
        self.cost_mode = cost_mode  # "aspt" o "euclidean"

        # Modelo incremental compartido M = {pos: Tile3D} (Ec. 5)
        self.tiles: dict[tuple[int, int], Tile3D] = {}
        self.region_counter: int = 1
        self.backtrack_count: int = 0

        # Paso 1 (Algoritmo 5): inicializar M con la baldosa del depósito
        self.register_tile(self.depot, region_id=0)

    # ------------------------------------------------------------------
    # Consultas de terreno 3D y costos por relieve
    # ------------------------------------------------------------------
    def inside(self, pos: tuple[int, int]) -> bool:
        return 0 <= pos[0] < self.width and 0 <= pos[1] < self.height

    def is_obstacle(self, pos: tuple[int, int]) -> bool:
        return bool(self.obstacles[pos[0]][pos[1]])

    def elevation_at(self, pos: tuple[int, int]) -> float:
        return float(self.elevation[pos[0]][pos[1]])

    def distance_3d(self, a: tuple[int, int], b: tuple[int, int]) -> float:
        """Distancia euclidiana 3D entre los centros de dos celdas sobre el relieve."""
        dx = b[0] - a[0]
        dy = b[1] - a[1]
        dz = (self.elevation_at(b) - self.elevation_at(a)) * self.elevation_scale
        return math.sqrt(dx * dx + dy * dy + dz * dz)

    def slope_between(self, a: tuple[int, int], b: tuple[int, int]) -> float:
        """Pendiente absoluta |dz| / d_xy entre dos celdas."""
        d_xy = math.hypot(b[0] - a[0], b[1] - a[1])
        if d_xy < 1e-9:
            return 0.0
        return abs(self.elevation_at(b) - self.elevation_at(a)) / d_xy

    def is_slope_allowed(self, a: tuple[int, int], b: tuple[int, int]) -> bool:
        if self.max_slope is None:
            return True
        return self.slope_between(a, b) <= self.max_slope

    def step_cost_3d(self, origin: tuple[int, int], destination: tuple[int, int]) -> float:
        """Costo direccional 3D de desplazarse entre dos celdas vecinas.

        Combina la distancia real 3D sobre la superficie con la penalización
        asimétrica por pendiente (subir cuesta más que bajar o ir a nivel),
        consistente con ``TractorAgent.move_cost``.
        """
        dist_3d = self.distance_3d(origin, destination)
        diff = self.elevation_at(destination) - self.elevation_at(origin)
        if diff > 0.0:
            slope_factor = 1.0 + diff * 0.5 * self.difficulty
        else:
            slope_factor = max(0.5, 1.0 + diff * 0.2)
        return dist_3d * slope_factor

    def heuristic_3d(self, a: tuple[int, int], b: tuple[int, int]) -> float:
        """Heurística 3D admisible h(s) <= costo real mínimo desde `a` hasta `b`."""
        return 0.5 * self.distance_3d(a, b)

    def can_step_grid(
        self,
        origin: tuple[int, int],
        destination: tuple[int, int],
        occupied: Optional[set[tuple[int, int]]] = None,
        allow_diagonal: bool = True,
    ) -> bool:
        """Verifica si un paso adyacente (4 u 8 vecinos) es físicamente válido."""
        if not self.inside(destination) or self.is_obstacle(destination):
            return False

        dx = destination[0] - origin[0]
        dy = destination[1] - origin[1]
        if abs(dx) > 1 or abs(dy) > 1 or (dx == 0 and dy == 0):
            return False
        if not allow_diagonal and dx != 0 and dy != 0:
            return False

        # Evitar cortar esquinas a través de obstáculos al moverse en diagonal
        if dx != 0 and dy != 0:
            if (
                self.is_obstacle((origin[0] + dx, origin[1]))
                or self.is_obstacle((origin[0], origin[1] + dy))
            ):
                return False

        if not self.is_slope_allowed(origin, destination):
            return False

        if occupied and destination != self.depot and destination in occupied:
            return False

        return True

    # ------------------------------------------------------------------
    # Modelo de tiling incremental compartido M
    # ------------------------------------------------------------------
    def register_tile(
        self, pos: tuple[int, int], region_id: Optional[int] = None
    ) -> Tile3D:
        """Añade la baldosa 3D a M si aún no existe y la devuelve."""
        existing = self.tiles.get(pos)
        if existing is not None:
            return existing
        rid = self.region_counter if region_id is None else region_id
        tile = Tile3D(x=pos[0], y=pos[1], z=self.elevation_at(pos), region_id=rid)
        self.tiles[pos] = tile
        return tile

    def next_region_id(self) -> int:
        self.region_counter += 1
        return self.region_counter

    def is_blocked(
        self,
        pos: tuple[int, int],
        seeded: list[list[int]],
        allowed_cells: Optional[set[tuple[int, int]]] = None,
    ) -> bool:
        """Una celda está bloqueada si está fuera, fuera del cluster, es obstáculo o ya está cubierta."""
        if not self.inside(pos) or self.is_obstacle(pos):
            return True
        if allowed_cells is not None and pos not in allowed_cells:
            return True
        if seeded[pos[0]][pos[1]] != 0 or pos in self.tiles:
            return True
        return False

    # ------------------------------------------------------------------
    # Algoritmo 3: Boustrophedon Motion (BM) en 3D
    # ------------------------------------------------------------------
    def choose_bm_step(
        self,
        pos: tuple[int, int],
        seeded: list[list[int]],
        occupied: Optional[set[tuple[int, int]]] = None,
        claimed: Optional[set[tuple[int, int]]] = None,
        allowed_cells: Optional[set[tuple[int, int]]] = None,
    ) -> Optional[tuple[int, int]]:
        """Elige el siguiente paso de barrido Boustrophedon (N -> S -> E -> W).

        Si ``allowed_cells`` está definido (cluster K-Means asignado), restringe el
        barrido a las celdas de ese cluster. Devuelve ``None`` al alcanzar un punto
        crítico ``s_cp``.
        """
        occupied = occupied or set()
        claimed = claimed or set()

        # Primera pasada: respetar prioridad N -> S -> E -> W evitando celdas reclamadas
        fallback: Optional[tuple[int, int]] = None
        for _, (dx, dy) in self.CARDINAL_PRIORITY:
            nxt = (pos[0] + dx, pos[1] + dy)
            if not self.inside(nxt) or self.is_obstacle(nxt):
                continue
            if allowed_cells is not None and nxt not in allowed_cells:
                continue
            if seeded[nxt[0]][nxt[1]] != 0:
                continue
            if not self.is_slope_allowed(pos, nxt):
                continue
            if nxt in occupied:
                continue
            if nxt in claimed:
                if fallback is None:
                    fallback = nxt
                continue
            return nxt

        return fallback

    # ------------------------------------------------------------------
    # Ecuaciones (6), (7) y (8): Lista de Backtracking L
    # ------------------------------------------------------------------
    def tile_has_valid_bm_move(
        self,
        pos: tuple[int, int],
        seeded: list[list[int]],
        allowed_cells: Optional[set[tuple[int, int]]] = None,
    ) -> bool:
        """Comprueba si desde la baldosa ``pos`` existe al menos una celda libre sin sembrar."""
        for _, (dx, dy) in self.CARDINAL_PRIORITY:
            nxt = (pos[0] + dx, pos[1] + dy)
            if (
                self.inside(nxt)
                and not self.is_obstacle(nxt)
                and (allowed_cells is None or nxt in allowed_cells)
                and seeded[nxt[0]][nxt[1]] == 0
                and self.is_slope_allowed(pos, nxt)
            ):
                return True
        return False

    def detect_backtracking_list(
        self,
        seeded: list[list[int]],
        allowed_cells: Optional[set[tuple[int, int]]] = None,
    ) -> list[tuple[int, int]]:
        """Ecuaciones (6)-(8): detecta baldosas esquina en M con espacio libre adyacente.

        ``mu(s) = b(s1,s8) + b(s1,s2) + b(s5,s6) + b(s5,s4) + b(s7,s6) + b(s7,s8)``
        ``L = {s in M | mu(s) >= 1}``
        """
        candidates: list[tuple[int, int]] = []
        for pos in self.tiles:
            if not self.tile_has_valid_bm_move(pos, seeded, allowed_cells=allowed_cells):
                continue
            px, py = pos
            blocked = [
                self.is_blocked(
                    (px + dx, py + dy), seeded, allowed_cells=allowed_cells
                )
                for dx, dy in self.NEIGHBORS_8
            ]
            mu = sum(
                1 for i, j in self.BACKTRACK_PAIRS if (not blocked[i]) and blocked[j]
            )
            if mu >= 1:
                candidates.append(pos)

        # Respaldo idéntico a boustrophedon.py cuando no se activó ninguna esquina
        if not candidates:
            candidates = [
                pos
                for pos in self.tiles
                if self.tile_has_valid_bm_move(pos, seeded, allowed_cells=allowed_cells)
            ]

        return candidates

    # ------------------------------------------------------------------
    # Algoritmo 2: A* 3D sobre el modelo de tiling M (o todo el terreno libre)
    # ------------------------------------------------------------------
    def _neighbors_for_search(
        self,
        curr: tuple[int, int],
        restrict_to_M: bool,
        occupied: Optional[set[tuple[int, int]]],
        allow_diagonal: bool,
    ) -> Iterable[tuple[int, int]]:
        cx, cy = curr
        deltas = self.NEIGHBORS_8 if allow_diagonal else [d for _, d in self.CARDINAL_PRIORITY]
        for dx, dy in deltas:
            nxt = (cx + dx, cy + dy)
            if restrict_to_M and nxt not in self.tiles:
                continue
            if not self.can_step_grid(curr, nxt, occupied=occupied, allow_diagonal=allow_diagonal):
                continue
            # En diagonal dentro de M, asegurar que las esquinas también sean transitables
            if restrict_to_M and dx != 0 and dy != 0:
                if (cx + dx, cy) not in self.tiles and (cx, cy + dy) not in self.tiles:
                    continue
            yield nxt

    def astar_3d(
        self,
        start: tuple[int, int],
        goal: tuple[int, int],
        restrict_to_M: bool = True,
        occupied: Optional[set[tuple[int, int]]] = None,
        allow_diagonal: bool = True,
    ) -> Optional[list[tuple[int, int]]]:
        """Algoritmo 2 en 3D con costo de relieve y heurística euclidiana 3D admisible."""
        if start == goal:
            return [start]
        if restrict_to_M and (start not in self.tiles or goal not in self.tiles):
            return None
        if not self.inside(goal) or self.is_obstacle(goal):
            return None

        open_heap: list[tuple[float, int, tuple[int, int]]] = []
        counter = 0
        heapq.heappush(open_heap, (self.heuristic_3d(start, goal), counter, start))

        g_score: dict[tuple[int, int], float] = {start: 0.0}
        parent: dict[tuple[int, int], tuple[int, int]] = {start: start}
        closed: set[tuple[int, int]] = set()

        while open_heap:
            _, _, curr = heapq.heappop(open_heap)
            if curr in closed:
                continue

            if curr == goal:
                path: list[tuple[int, int]] = []
                node = goal
                while True:
                    path.append(node)
                    if parent[node] == node:
                        break
                    node = parent[node]
                path.reverse()
                return path

            closed.add(curr)
            curr_g = g_score[curr]

            for nxt in self._neighbors_for_search(
                curr, restrict_to_M, occupied, allow_diagonal
            ):
                if nxt in closed:
                    continue
                tentative_g = curr_g + self.step_cost_3d(curr, nxt)
                if tentative_g < g_score.get(nxt, math.inf):
                    g_score[nxt] = tentative_g
                    parent[nxt] = curr
                    counter += 1
                    f_val = tentative_g + self.heuristic_3d(nxt, goal)
                    heapq.heappush(open_heap, (f_val, counter, nxt))

        return None

    def _dijkstra_3d(
        self,
        start: tuple[int, int],
        targets: set[tuple[int, int]],
        restrict_to_M: bool = True,
        occupied: Optional[set[tuple[int, int]]] = None,
        allow_diagonal: bool = True,
        stop_at_first: bool = False,
    ) -> dict[tuple[int, int], list[tuple[int, int]]]:
        """Búsqueda 3D óptima desde ``start`` hacia ``targets`` en una sola pasada."""
        if not targets:
            return {}
        if restrict_to_M and start not in self.tiles:
            return {}

        open_heap: list[tuple[float, int, tuple[int, int]]] = [(0.0, 0, start)]
        counter = 0
        g_score: dict[tuple[int, int], float] = {start: 0.0}
        parent: dict[tuple[int, int], tuple[int, int]] = {start: start}
        closed: set[tuple[int, int]] = set()
        remaining = set(targets)
        found_paths: dict[tuple[int, int], list[tuple[int, int]]] = {}

        while open_heap and remaining:
            _, _, curr = heapq.heappop(open_heap)
            if curr in closed:
                continue
            closed.add(curr)

            if curr in remaining:
                remaining.remove(curr)
                path: list[tuple[int, int]] = []
                node = curr
                while True:
                    path.append(node)
                    if parent[node] == node:
                        break
                    node = parent[node]
                path.reverse()
                found_paths[curr] = path
                if stop_at_first or not remaining:
                    break

            curr_g = g_score[curr]
            for nxt in self._neighbors_for_search(
                curr,
                restrict_to_M=restrict_to_M,
                occupied=occupied,
                allow_diagonal=allow_diagonal,
            ):
                if nxt in closed:
                    continue
                tentative_g = curr_g + self.step_cost_3d(curr, nxt)
                if tentative_g < g_score.get(nxt, math.inf):
                    g_score[nxt] = tentative_g
                    parent[nxt] = curr
                    counter += 1
                    heapq.heappush(open_heap, (tentative_g, counter, nxt))

        return found_paths

    def _dijkstra_3d_on_M(
        self,
        start: tuple[int, int],
        targets: set[tuple[int, int]],
        occupied: Optional[set[tuple[int, int]]] = None,
        allow_diagonal: bool = True,
    ) -> dict[tuple[int, int], list[tuple[int, int]]]:
        return self._dijkstra_3d(
            start,
            targets,
            restrict_to_M=True,
            occupied=occupied,
            allow_diagonal=allow_diagonal,
            stop_at_first=False,
        )

    # ------------------------------------------------------------------
    # Algoritmo 4: A*SPT 3D (suavizado por línea de visión sobre el relieve)
    # ------------------------------------------------------------------
    def _rasterize_segment_3d(
        self,
        a: tuple[int, int],
        b: tuple[int, int],
        require_in_M: bool = True,
        occupied: Optional[set[tuple[int, int]]] = None,
    ) -> Optional[list[tuple[int, int]]]:
        """Rasteriza el segmento recto ``a -> b`` en pasos adyacentes 8-conectados válidos.

        Devuelve la secuencia de celdas (incluyendo ``a`` y ``b``) si todo el
        corredor permanece dentro de ``M``, libre de obstáculos, sin cortar
        esquinas y dentro de ``max_slope``; en caso contrario devuelve ``None``.
        """
        if a == b:
            return [a]

        ax, ay = a
        bx, by = b
        vx = bx - ax
        vy = by - ay
        seg_len_sq = float(vx * vx + vy * vy)

        cells = [a]
        curr = a
        max_steps = abs(vx) + abs(vy) + 2

        for _ in range(max_steps):
            if curr == b:
                return cells
            cx, cy = curr
            step_x = 0 if cx == bx else (1 if bx > cx else -1)
            step_y = 0 if cy == by else (1 if by > cy else -1)

            # Evaluar los candidatos que avanzan hacia `b` (diagonal y/o ortogonales)
            candidates: list[tuple[int, int]] = []
            if step_x != 0 and step_y != 0:
                candidates.append((cx + step_x, cy + step_y))
            if step_x != 0:
                candidates.append((cx + step_x, cy))
            if step_y != 0:
                candidates.append((cx, cy + step_y))

            best_nxt: Optional[tuple[int, int]] = None
            best_err = math.inf

            for nxt in candidates:
                if require_in_M and nxt not in self.tiles:
                    continue
                if not self.can_step_grid(curr, nxt, occupied=occupied, allow_diagonal=True):
                    continue
                # Distancia perpendicular al segmento recto a -> b (prioriza recta exacta)
                cross = abs((nxt[0] - ax) * vy - (nxt[1] - ay) * vx)
                perp_dist = cross / math.sqrt(seg_len_sq)
                # Desempate ligero a favor del avance directo hacia b
                rem_dist = math.hypot(bx - nxt[0], by - nxt[1])
                score = perp_dist + rem_dist * 1e-4
                if score < best_err:
                    best_err = score
                    best_nxt = nxt

            if best_nxt is None or best_err > 0.75:
                return None

            cells.append(best_nxt)
            curr = best_nxt

        return None

    def has_line_of_sight_3d(
        self,
        a: tuple[int, int],
        b: tuple[int, int],
        require_in_M: bool = True,
        occupied: Optional[set[tuple[int, int]]] = None,
    ) -> bool:
        """Verifica visibilidad 3D segura (dentro de M, sin obstáculos ni pendientes prohibidas)."""
        return self._rasterize_segment_3d(
            a, b, require_in_M=require_in_M, occupied=occupied
        ) is not None

    def smooth_path_aspt_3d(
        self,
        path: list[tuple[int, int]],
        require_in_M: bool = True,
        occupied: Optional[set[tuple[int, int]]] = None,
    ) -> list[tuple[int, int]]:
        """Algoritmo 4: barre desde el final hacia atrás hallando el waypoint visible más lejano."""
        if len(path) <= 2:
            return list(path)

        smoothed = [path[0]]
        curr_idx = 0
        n = len(path) - 1

        while curr_idx < n:
            farthest = curr_idx + 1
            for i in range(n, curr_idx + 1, -1):
                if self.has_line_of_sight_3d(
                    path[curr_idx], path[i], require_in_M=require_in_M, occupied=occupied
                ):
                    farthest = i
                    break
            smoothed.append(path[farthest])
            curr_idx = farthest

        return smoothed

    def expand_smoothed_path(
        self,
        smoothed: list[tuple[int, int]],
        require_in_M: bool = True,
        occupied: Optional[set[tuple[int, int]]] = None,
    ) -> list[tuple[int, int]]:
        """Convierte los waypoints A*SPT en la secuencia completa de celdas paso a paso."""
        if not smoothed:
            return []
        expanded = [smoothed[0]]
        for i in range(len(smoothed) - 1):
            seg = self._rasterize_segment_3d(
                smoothed[i], smoothed[i + 1], require_in_M=require_in_M, occupied=occupied
            )
            if seg is None:
                # Respaldo seguro si la ocupación cambió: A* local
                seg = self.astar_3d(
                    smoothed[i],
                    smoothed[i + 1],
                    restrict_to_M=require_in_M,
                    occupied=occupied,
                    allow_diagonal=True,
                )
            if not seg:
                return expanded
            expanded.extend(seg[1:])
        return expanded

    def path_cost_3d(self, path: list[tuple[int, int]]) -> float:
        """Costo 3D acumulado (distancia superficial + esfuerzo por pendiente) de una ruta."""
        return sum(
            self.step_cost_3d(path[i], path[i + 1]) for i in range(len(path) - 1)
        )

    # ------------------------------------------------------------------
    # Ecuación (9): Selección del mejor punto de backtracking s_sp en 3D
    # ------------------------------------------------------------------
    def select_best_backtracking_point(
        self,
        s_cp: tuple[int, int],
        seeded: list[list[int]],
        occupied: Optional[set[tuple[int, int]]] = None,
        claimed_targets: Optional[set[tuple[int, int]]] = None,
        other_positions: Optional[list[tuple[int, int]]] = None,
        allowed_cells: Optional[set[tuple[int, int]]] = None,
    ) -> tuple[Optional[tuple[int, int]], Optional[list[tuple[int, int]]]]:
        """Selecciona el punto ``s_sp`` óptimo en 3D y devuelve ``(s_sp, pasos)``.

        1. Prioriza la búsqueda BA* clásica sobre las baldosas cubiertas ``M``.
        2. Si ``M`` aún tiene componentes desconectadas (p. ej. clusters K-Means
           que inician en distintas orillas, islas separadas por obstáculos o un
           tractor que ya terminó su cluster y cruza para ayudar a otro), usa
           Dijkstra 3D sobre el terreno libre para tender el puente óptimo.
        """
        candidates = self.detect_backtracking_list(seeded, allowed_cells=allowed_cells)

        # Excluir s_cp si hay otros candidatos (evita quedarse en el mismo punto bloqueado)
        non_self = [c for c in candidates if c != s_cp]
        if non_self:
            candidates = non_self

        # Coordinación multi-tractor: preferir puntos aún no reclamados por otro tractor
        if claimed_targets and candidates:
            unclaimed = [c for c in candidates if c not in claimed_targets]
            if unclaimed:
                candidates = unclaimed

        # Asegurar que s_cp pertenece a M si ya fue sembrado o es el depósito
        if s_cp == self.depot or seeded[s_cp[0]][s_cp[1]] != 0:
            self.register_tile(s_cp)

        raw_paths: dict[tuple[int, int], list[tuple[int, int]]] = {}
        used_occupied = occupied
        require_in_M = True

        if candidates and s_cp in self.tiles:
            # Primera pasada BA* pura dentro de M evitando celdas ocupadas
            raw_paths = self._dijkstra_3d(
                s_cp,
                set(candidates),
                restrict_to_M=True,
                occupied=occupied,
                allow_diagonal=True,
            )
            if not raw_paths and occupied:
                raw_paths = self._dijkstra_3d(
                    s_cp,
                    set(candidates),
                    restrict_to_M=True,
                    occupied=None,
                    allow_diagonal=True,
                )
                used_occupied = None

        # Respaldo entre componentes desconectadas de M (clusters K-Means / islas)
        if not raw_paths and candidates:
            require_in_M = False
            used_occupied = occupied
            raw_paths = self._dijkstra_3d(
                s_cp,
                set(candidates),
                restrict_to_M=False,
                occupied=occupied,
                allow_diagonal=True,
            )
            if not raw_paths and occupied:
                raw_paths = self._dijkstra_3d(
                    s_cp,
                    set(candidates),
                    restrict_to_M=False,
                    occupied=None,
                    allow_diagonal=True,
                )
                used_occupied = None

        # Si ninguna baldosa en M toca todavía las celdas pendientes del cluster
        # (p. ej. cluster interior arrancando desde la orilla o subregión aislada por obstáculos),
        # buscar la entrada más eficiente en 3D directamente a una celda pendiente.
        if not raw_paths:
            if allowed_cells is not None:
                pending = {
                    c
                    for c in allowed_cells
                    if seeded[c[0]][c[1]] == 0 and not self.is_obstacle(c)
                }
            else:
                pending = {
                    (x, y)
                    for x in range(self.width)
                    for y in range(self.height)
                    if seeded[x][y] == 0 and not self.is_obstacle((x, y))
                }
            if not pending:
                return None, None
            if claimed_targets:
                unclaimed_pending = {c for c in pending if c not in claimed_targets}
                if unclaimed_pending:
                    pending = unclaimed_pending

            require_in_M = False
            used_occupied = occupied
            raw_paths = self._dijkstra_3d(
                s_cp,
                pending,
                restrict_to_M=False,
                occupied=occupied,
                allow_diagonal=True,
                stop_at_first=True,
            )
            if not raw_paths and occupied:
                raw_paths = self._dijkstra_3d(
                    s_cp,
                    pending,
                    restrict_to_M=False,
                    occupied=None,
                    allow_diagonal=True,
                    stop_at_first=True,
                )
                used_occupied = None

        if not raw_paths:
            return None, None

        others = other_positions or []

        def spacing_bonus(pos: tuple[int, int]) -> float:
            if not others:
                return 0.0
            min_dist = min(
                abs(pos[0] - o[0]) + abs(pos[1] - o[1]) for o in others
            )
            return min(min_dist, 8) * 0.25

        if self.cost_mode == "euclidean":
            ordered = sorted(
                raw_paths.keys(),
                key=lambda c: self.distance_3d(s_cp, c) - spacing_bonus(c),
            )
            best_tile = ordered[0]
            smoothed = self.smooth_path_aspt_3d(
                raw_paths[best_tile],
                require_in_M=require_in_M,
                occupied=used_occupied,
            )
            expanded = self.expand_smoothed_path(
                smoothed, require_in_M=require_in_M, occupied=used_occupied
            )
            self.backtrack_count += 1
            return best_tile, expanded[1:]

        # Modo "aspt": evalúa la ruta A*SPT 3D más eficiente (óptimo en obstáculos en U y colinas).
        # Ordenamos por costo bruto de Dijkstra ascendente para podar con cota inferior exacta
        # (branch-and-bound) y evitar suavizar candidatos que no pueden mejorar `best_score`.
        best_tile: Optional[tuple[int, int]] = None
        best_steps: Optional[list[tuple[int, int]]] = None
        best_score = math.inf

        ordered_items = sorted(
            raw_paths.items(),
            key=lambda item: self.path_cost_3d(item[1]) - spacing_bonus(item[0]),
        )

        for cand, raw in ordered_items:
            bonus = spacing_bonus(cand)
            # Cota inferior exacta: ninguna ruta 3D puede costar menos que heuristic_3d(s_cp, cand)
            if self.heuristic_3d(s_cp, cand) - bonus >= best_score:
                continue
            # En malla 8-conectada, suavizar A*SPT no acorta más de ~15 % respecto al A* bruto
            raw_cost = self.path_cost_3d(raw)
            if raw_cost * 0.80 - bonus >= best_score:
                continue

            smoothed = self.smooth_path_aspt_3d(
                raw, require_in_M=require_in_M, occupied=used_occupied
            )
            expanded = self.expand_smoothed_path(
                smoothed, require_in_M=require_in_M, occupied=used_occupied
            )
            if not expanded or expanded[-1] != cand:
                expanded = raw
            cost = self.path_cost_3d(expanded)
            score = cost - bonus
            if score < best_score:
                best_score = score
                best_tile = cand
                best_steps = expanded[1:]

        if best_tile is not None:
            self.backtrack_count += 1

        return best_tile, best_steps
