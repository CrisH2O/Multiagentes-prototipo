import heapq
import math
from dataclasses import dataclass
from typing import Optional
import numpy as np


def wrap_angle(angle: float) -> float:
    """Normaliza un ángulo en radianes al intervalo (-pi, pi]."""
    while angle > math.pi:
        angle -= 2.0 * math.pi
    while angle <= -math.pi:
        angle += 2.0 * math.pi
    return angle


@dataclass
class RobotConfig:
    """Ecuación (1): configuración del robot q = [x, y, theta]^T."""
    x: float
    y: float
    theta: float  # ángulo de orientación en radianes


@dataclass
class Tile:
    """Baldosa cuadrada s = (x, y, 2r) perteneciente al modelo incremental M."""
    id: int
    x: float
    y: float
    size: float      # diámetro del robot (2 * r)
    region_id: int = 1


class UnknownWorkspaceSim:
    """
    Simulador del entorno (Sección 4.1: mapa binario de 200x200 píxeles, r=5).
    BA* NO accede a `grid` ni conoce las dimensiones del mapa; solo interactúa
    a través de los sensores locales (`sense_obstacle_at` y `try_move_forward`).
    """

    def __init__(self, grid: np.ndarray, robot_radius: float):
        # grid[y, x] == 1 representa obstáculo; 0 representa espacio libre
        self.grid = grid
        self.height, self.width = grid.shape
        self.r = robot_radius

    def is_valid_position(self, x: float, y: float) -> bool:
        """Ecuación (4): verifica si el círculo del robot (radio r) está en C_free."""
        r = self.r
        if (
            x - r < -1e-6
            or x + r > self.width + 1e-6
            or y - r < -1e-6
            or y + r > self.height + 1e-6
        ):
            return False

        x_min = max(0, int(math.floor(x - r)))
        x_max = min(self.width - 1, int(math.ceil(x + r) - 1))
        y_min = max(0, int(math.floor(y - r)))
        y_max = min(self.height - 1, int(math.ceil(y + r) - 1))
        if x_min > x_max or y_min > y_max:
            return False

        yy, xx = np.ogrid[y_min : y_max + 1, x_min : x_max + 1]
        mask = (xx + 0.5 - x) ** 2 + (yy + 0.5 - y) ** 2 <= r**2
        return not np.any(self.grid[y_min : y_max + 1, x_min : x_max + 1][mask] == 1)

    def sense_obstacle_at(self, x: float, y: float) -> bool:
        """Simula sensores locales para detectar si una celda vecina es obstáculo."""
        return not self.is_valid_position(x, y)

    def try_move_forward(
        self, q: RobotConfig, distance: float, step_res: float = 0.5
    ) -> tuple[float, bool]:
        """
        Simula el avance con sensor de choque (Sección 3.2):
        si topa con un obstáculo antes de recorrer `distance`, frena y devuelve
        la distancia medida hasta el contacto.
        """
        traveled = 0.0
        while traveled + step_res <= distance + 1e-9:
            cand_d = min(traveled + step_res, distance)
            nx = q.x + cand_d * math.cos(q.theta)
            ny = q.y + cand_d * math.sin(q.theta)
            if not self.is_valid_position(nx, ny):
                return traveled, True
            traveled = cand_d
        return traveled, False


class BAStarPlanner:
    """Implementación completa del algoritmo BA* (Algoritmos 2, 3, 4 y 5)."""

    # Prioridad del Algoritmo 3: Norte -> Sur -> Este -> Oeste
    CARDINAL_PRIORITY: list[tuple[str, float, tuple[int, int]]] = [
        ("north", math.pi / 2.0, (0, 1)),
        ("south", -math.pi / 2.0, (0, -1)),
        ("east", 0.0, (1, 0)),
        ("west", math.pi, (-1, 0)),
    ]

    # 8 vecinos s1..s8 según Fig. 4: E, NE, N, NW, W, SW, S, SE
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

    def __init__(
        self,
        env: UnknownWorkspaceSim,
        start_q: RobotConfig,
        robot_radius: float,
        cost_mode: str = "aspt",  # "aspt" (óptimo en obstáculos en U) o "euclidean"
    ):
        self.env = env
        self.q = RobotConfig(start_q.x, start_q.y, start_q.theta)
        self.r = robot_radius
        self.d_tile = 2.0 * robot_radius
        self.cost_mode = cost_mode

        # Modelo incremental M = {s | s in C_free} (Ec. 5)
        self.tiles: list[Tile] = []
        # Índice espacial dinámico (no requiere conocer dimensiones del terreno)
        self.spatial_index: dict[tuple[int, int], list[int]] = {}

        # Historial de trayectorias para métricas y graficación
        self.bm_paths: list[list[tuple[float, float]]] = []
        self.backtrack_paths: list[list[tuple[float, float]]] = []
        self.total_distance: float = 0.0

    # ------------------------------------------------------------------
    # Cinemática: Ecuaciones (2) y (3)
    # ------------------------------------------------------------------
    def _rotate(self, alpha: float) -> None:
        """Ecuación (3): q' = q + [0, 0, alpha]^T."""
        self.q.theta = wrap_angle(self.q.theta + alpha)

    def _move_forward(self, d: float) -> None:
        """Ecuación (2): q' = q + [d*cos(theta), d*sin(theta), 0]^T."""
        self.q.x += d * math.cos(self.q.theta)
        self.q.y += d * math.sin(self.q.theta)
        self.total_distance += d

    # ------------------------------------------------------------------
    # Modelo de tiling incremental M (sin dimensiones predefinidas)
    # ------------------------------------------------------------------
    def _bucket(self, x: float, y: float) -> tuple[int, int]:
        return (math.floor(x / self.d_tile), math.floor(y / self.d_tile))

    def _add_tile(self, x: float, y: float, region_id: int) -> Tile:
        tile = Tile(
            id=len(self.tiles),
            x=x,
            y=y,
            size=self.d_tile,
            region_id=region_id,
        )
        self.tiles.append(tile)
        self.spatial_index.setdefault(self._bucket(x, y), []).append(tile.id)
        return tile

    def _nearby_tiles(self, x: float, y: float, bucket_radius: int = 1) -> list[Tile]:
        bx, by = self._bucket(x, y)
        result: list[Tile] = []
        for dx in range(-bucket_radius, bucket_radius + 1):
            for dy in range(-bucket_radius, bucket_radius + 1):
                for tid in self.spatial_index.get((bx + dx, by + dy), ()):
                    result.append(self.tiles[tid])
        return result

    def _is_covered(self, x: float, y: float, tol: float = 0.85) -> bool:
        """Comprueba cobertura usando distancia Chebyshev (baldosas cuadradas 2r x 2r)."""
        threshold = self.d_tile * tol
        for t in self._nearby_tiles(x, y, bucket_radius=1):
            if max(abs(x - t.x), abs(y - t.y)) < threshold:
                return True
        return False

    def _is_blocked(self, x: float, y: float) -> bool:
        """Una celda está bloqueada si ya está cubierta en M o es un obstáculo."""
        if self._is_covered(x, y):
            return True
        return self.env.sense_obstacle_at(x, y)

    # ------------------------------------------------------------------
    # Algoritmo 3: Boustrophedon Motion (BM)
    # ------------------------------------------------------------------
    def _can_advance_in_dir(self, gamma: float) -> tuple[bool, float]:
        """
        Evalúa si en dirección cardinal `gamma` el robot puede avanzar 2r
        (o un paso parcial si choca con un obstáculo) hacia una zona no cubierta.
        """
        dx, dy = math.cos(gamma), math.sin(gamma)
        cand_x = self.q.x + dx * self.d_tile
        cand_y = self.q.y + dy * self.d_tile

        if self._is_covered(cand_x, cand_y, tol=0.85):
            return False, 0.0

        probe_q = RobotConfig(self.q.x, self.q.y, gamma)
        measured_d, _ = self.env.try_move_forward(probe_q, self.d_tile)

        if measured_d < 0.4 * self.d_tile:
            return False, 0.0

        end_x = self.q.x + dx * measured_d
        end_y = self.q.y + dy * measured_d
        if self._is_covered(end_x, end_y, tol=0.6):
            return False, 0.0

        return True, measured_d

    def _boustrophedon_motion(self, region_id: int, current_tile: Tile) -> Tile:
        path = [(self.q.x, self.q.y)]

        while True:
            chosen_gamma: Optional[float] = None
            chosen_dist: float = 0.0

            # Paso 1: primera dirección disponible en prioridad N -> S -> E -> W
            for _, gamma, _ in self.CARDINAL_PRIORITY:
                ok, dist = self._can_advance_in_dir(gamma)
                if ok:
                    chosen_gamma = gamma
                    chosen_dist = dist
                    break

            if chosen_gamma is None:
                # Todas las direcciones bloqueadas -> punto crítico alcanzado
                break

            # Paso 2: rotar hacia la dirección elegida y avanzar un paso
            alpha = wrap_angle(chosen_gamma - self.q.theta)
            self._rotate(alpha)
            self._move_forward(chosen_dist)
            path.append((self.q.x, self.q.y))

            # Pasos 3 y 4: crear baldosa s = (x, y, 2r) y añadirla a M
            current_tile = self._add_tile(self.q.x, self.q.y, region_id)

        self.bm_paths.append(path)
        return current_tile

    # ------------------------------------------------------------------
    # Ecuaciones (6), (7) y (8): Lista de Backtracking L
    # ------------------------------------------------------------------
    def _tile_has_valid_move(self, tile: Tile) -> bool:
        """Verifica que desde `tile` exista al menos un paso BM ejecutable."""
        saved_q = RobotConfig(self.q.x, self.q.y, self.q.theta)
        self.q = RobotConfig(tile.x, tile.y, saved_q.theta)
        can_move = any(
            self._can_advance_in_dir(gamma)[0]
            for _, gamma, _ in self.CARDINAL_PRIORITY
        )
        self.q = saved_q
        return can_move

    def _detect_backtracking_list(self) -> list[Tile]:
        """
        Ecuaciones (6)-(8):
        mu(s) = b(s1,s8) + b(s1,s2) + b(s5,s6) + b(s5,s4) + b(s7,s6) + b(s7,s8)
        L = {s in M | mu(s) >= 1}
        """
        pairs = [
            (0, 7),  # b(s1, s8): E libre, SE bloqueado
            (0, 1),  # b(s1, s2): E libre, NE bloqueado
            (4, 5),  # b(s5, s6): W libre, SW bloqueado
            (4, 3),  # b(s5, s4): W libre, NW bloqueado
            (6, 5),  # b(s7, s6): S libre, SW bloqueado
            (6, 7),  # b(s7, s8): S libre, SE bloqueado
        ]

        candidates: list[Tile] = []
        for s in self.tiles:
            blocked = [
                self._is_blocked(s.x + dx * self.d_tile, s.y + dy * self.d_tile)
                for dx, dy in self.NEIGHBORS_8
            ]
            mu = sum(1 for i, j in pairs if (not blocked[i]) and blocked[j])
            if mu >= 1 and self._tile_has_valid_move(s):
                candidates.append(s)

        # Respaldo para geometrías donde no se activó esquina pero queda espacio libre
        if not candidates:
            candidates = [s for s in self.tiles if self._tile_has_valid_move(s)]

        return candidates

    # ------------------------------------------------------------------
    # Algoritmo 2: A* Search sobre el modelo de tiling M
    # ------------------------------------------------------------------
    def _tile_neighbors_in_M(self, tile: Tile) -> list[Tile]:
        """Conecta baldosas visitadas adyacentes en M para construir el grafo de A*."""
        max_dist = self.d_tile * 1.55
        return [
            other
            for other in self._nearby_tiles(tile.x, tile.y, bucket_radius=2)
            if other.id != tile.id
            and math.hypot(other.x - tile.x, other.y - tile.y) <= max_dist
        ]

    def _astar_on_tiling(self, start: Tile, goal: Tile) -> Optional[list[Tile]]:
        """Algoritmo 2 con heurística euclidiana admisible h(s)."""
        open_heap: list[tuple[float, int]] = []
        heapq.heappush(
            open_heap, (math.hypot(goal.x - start.x, goal.y - start.y), start.id)
        )

        g_score: dict[int, float] = {start.id: 0.0}
        parent: dict[int, int] = {start.id: start.id}
        closed: set[int] = set()

        while open_heap:
            _, curr_id = heapq.heappop(open_heap)
            if curr_id in closed:
                continue

            if curr_id == goal.id:
                path_ids: list[int] = []
                node = goal.id
                while True:
                    path_ids.append(node)
                    if parent[node] == node:
                        break
                    node = parent[node]
                path_ids.reverse()
                return [self.tiles[i] for i in path_ids]

            closed.add(curr_id)
            curr = self.tiles[curr_id]

            for nxt in self._tile_neighbors_in_M(curr):
                if nxt.id in closed:
                    continue
                tentative_g = g_score[curr_id] + math.hypot(
                    nxt.x - curr.x, nxt.y - curr.y
                )
                if tentative_g < g_score.get(nxt.id, math.inf):
                    g_score[nxt.id] = tentative_g
                    parent[nxt.id] = curr_id
                    h = math.hypot(goal.x - nxt.x, goal.y - nxt.y)
                    heapq.heappush(open_heap, (tentative_g + h, nxt.id))

        return None

    # ------------------------------------------------------------------
    # Algoritmo 4: A*SPT (suavizado de ruta por línea de visión)
    # ------------------------------------------------------------------
    def _has_line_of_sight(self, t1: Tile, t2: Tile) -> bool:
        """
        Verifica que el segmento recto de ancho 2r entre t1 y t2 cruce solo
        región ya conocida/cubierta en M y libre de obstáculos.
        """
        dist = math.hypot(t2.x - t1.x, t2.y - t1.y)
        if dist < 1e-6:
            return True

        steps = max(2, int(math.ceil(dist / (self.r * 0.5))))
        for k in range(1, steps):
            u = k / steps
            px = t1.x + u * (t2.x - t1.x)
            py = t1.y + u * (t2.y - t1.y)
            if not self._is_covered(px, py, tol=1.05):
                return False
            if self.env.sense_obstacle_at(px, py):
                return False
        return True

    def _smooth_path_aspt(self, path: list[Tile]) -> list[Tile]:
        """Algoritmo 4: barre desde el final hacia atrás para hallar el punto más lejano visible."""
        if len(path) <= 2:
            return list(path)

        smoothed = [path[0]]
        curr_idx = 0
        n = len(path) - 1

        while curr_idx < n:
            farthest = curr_idx + 1
            for i in range(n, curr_idx, -1):
                if self._has_line_of_sight(path[curr_idx], path[i]):
                    farthest = i
                    break
            smoothed.append(path[farthest])
            curr_idx = farthest

        return smoothed

    @staticmethod
    def _path_length(path: list[Tile]) -> float:
        return sum(
            math.hypot(path[i + 1].x - path[i].x, path[i + 1].y - path[i].y)
            for i in range(len(path) - 1)
        )

    # ------------------------------------------------------------------
    # Ecuación (9): Selección del mejor punto de backtracking s_sp
    # ------------------------------------------------------------------
    def _select_best_backtracking_point(
        self, s_cp: Tile, candidates: list[Tile]
    ) -> tuple[Optional[Tile], Optional[list[Tile]]]:
        if self.cost_mode == "euclidean":
            candidates_sorted = sorted(
                candidates, key=lambda s: math.hypot(s.x - s_cp.x, s.y - s_cp.y)
            )
            for cand in candidates_sorted:
                raw = self._astar_on_tiling(s_cp, cand)
                if raw is not None:
                    return cand, self._smooth_path_aspt(raw)
            return None, None

        # Modo "aspt": selecciona el candidato con la ruta A*SPT más corta
        best_tile: Optional[Tile] = None
        best_smoothed: Optional[list[Tile]] = None
        best_cost = math.inf

        for cand in candidates:
            raw = self._astar_on_tiling(s_cp, cand)
            if raw is None:
                continue
            smoothed = self._smooth_path_aspt(raw)
            cost = self._path_length(smoothed)
            if cost < best_cost:
                best_cost = cost
                best_tile = cand
                best_smoothed = smoothed

        return best_tile, best_smoothed

    # ------------------------------------------------------------------
    # Ecuaciones (10), (11) y (12): Seguimiento de A*SPT y reorientación
    # ------------------------------------------------------------------
    def _follow_backtracking_path(self, smoothed_path: list[Tile]) -> None:
        pts = [(self.q.x, self.q.y)]
        for i in range(len(smoothed_path) - 1):
            nxt = smoothed_path[i + 1]
            # Ec. (10): ángulo beta hacia la siguiente baldosa
            beta = math.atan2(nxt.y - self.q.y, nxt.x - self.q.x)
            # Ec. (11): rotación alpha y distancia d
            alpha = wrap_angle(beta - self.q.theta)
            d = math.hypot(nxt.x - self.q.x, nxt.y - self.q.y)

            self._rotate(alpha)
            self._move_forward(d)
            pts.append((self.q.x, self.q.y))

        self.backtrack_paths.append(pts)

    def _align_heading_for_next_bm(self) -> None:
        """Ecuación (12): alpha = gamma - q.theta con gamma en {pi/2, -pi/2, 0, pi}."""
        for _, gamma, _ in self.CARDINAL_PRIORITY:
            ok, _ = self._can_advance_in_dir(gamma)
            if ok:
                alpha = wrap_angle(gamma - self.q.theta)
                self._rotate(alpha)
                return

    # ------------------------------------------------------------------
    # Algoritmo 5: Bucle principal BA*
    # ------------------------------------------------------------------
    def run(self, max_regions: int = 200) -> dict:
        # Paso 1: inicializar M con la baldosa en la posición inicial
        region_id = 1
        current_tile = self._add_tile(self.q.x, self.q.y, region_id)

        while region_id <= max_regions:
            # Paso 2: cubrir región mediante movimiento Boustrophedon (Algoritmo 3)
            s_cp = self._boustrophedon_motion(region_id, current_tile)

            # Paso 3: detectar lista de puntos de backtracking L (Ec. 8)
            backtrack_list = self._detect_backtracking_list()

            # Paso 4: si L está vacía, terminar cobertura
            if not backtrack_list:
                break

            # Pasos 5, 6 y 7: elegir mejor s_sp (Ec. 9), correr A* y suavizar (Algoritmo 4)
            s_sp, smoothed_path = self._select_best_backtracking_point(
                s_cp, backtrack_list
            )
            if s_sp is None or smoothed_path is None:
                break

            # Paso 8: seguir la ruta A*SPT (Ec. 10 y 11)
            self._follow_backtracking_path(smoothed_path)

            # Paso 9: ajustar ángulo en s_sp (Ec. 12) y volver al Paso 2
            self._align_heading_for_next_bm()
            current_tile = s_sp
            region_id += 1

        return {
            "regions": region_id,
            "tiles": len(self.tiles),
            "total_distance_diameters": round(self.total_distance / self.d_tile, 2),
        }


# ======================================================================
# Ejemplo de ejecución (simulación tipo Sección 4.1: 200x200, r = 5)
# ======================================================================
if __name__ == "__main__":
    grid = np.zeros((200, 200), dtype=np.uint8)
    # Obstáculos rectangulares similares a la Fig. 3 del paper
    grid[40:55, 60:150] = 1
    grid[95:115, 25:105] = 1
    grid[140:160, 70:165] = 1

    radius = 5.0
    sim = UnknownWorkspaceSim(grid, robot_radius=radius)
    planner = BAStarPlanner(
        env=sim,
        start_q=RobotConfig(x=5.0, y=5.0, theta=math.pi / 2.0),
        robot_radius=radius,
        cost_mode="aspt",
    )

    stats = planner.run()

    # Tasa de cobertura (píxeles libres cubiertos por las baldosas 2r x 2r)
    sq_mask = np.zeros_like(grid, dtype=bool)
    for t in planner.tiles:
        x0, x1 = max(0, int(round(t.x - radius))), min(200, int(round(t.x + radius)))
        y0, y1 = max(0, int(round(t.y - radius))), min(200, int(round(t.y + radius)))
        sq_mask[y0:y1, x0:x1] = True

    coverage = 100.0 * np.sum(sq_mask & (grid == 0)) / np.sum(grid == 0)
    print(f"Resultados BA*: {stats} | Cobertura: {coverage:.2f}%")

    # Visualización opcional (requiere matplotlib)
    try:
        import matplotlib.pyplot as plt
        from matplotlib.patches import Rectangle

        fig, ax = plt.subplots(figsize=(7, 7))
        ax.imshow(grid, origin="lower", cmap="gray_r", alpha=0.4)

        for t in planner.tiles:
            ax.add_patch(
                Rectangle(
                    (t.x - radius, t.y - radius),
                    t.size,
                    t.size,
                    fill=False,
                    edgecolor="lightgray",
                    linewidth=0.6,
                )
            )

        colors = plt.cm.tab10.colors
        for idx, path in enumerate(planner.bm_paths):
            xs, ys = zip(*path)
            ax.plot(xs, ys, color=colors[idx % len(colors)], linewidth=1.8, label=f"BM {idx + 1}")

        for idx, path in enumerate(planner.backtrack_paths):
            xs, ys = zip(*path)
            ax.plot(xs, ys, "k--*", linewidth=1.3, markersize=4, label="A*SPT" if idx == 0 else None)

        ax.set_title(f"BA* | Regiones: {stats['regions']} | Cobertura: {coverage:.1f}%")
        ax.set_aspect("equal")
        ax.legend(loc="upper right", fontsize=8)
        plt.tight_layout()
        plt.show()
    except ImportError:
        pass