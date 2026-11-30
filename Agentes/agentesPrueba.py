from __future__ import annotations

from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import sys
import threading
import time
import traceback
from urllib.parse import parse_qs, urlparse

from boustrophedon3d import (
    BAStar3DPlanner,
    assign_border_starts,
    kmeans_partition_2d,
)
import escenarios
import relieve
import unidades


PENDING_UNITY_CONFIG = None

# Rate limit del endpoint /payload: minimo 0.5 s entre peticiones
RATE_LIMIT_PAYLOAD = 0.5
ULTIMO_PAYLOAD = 0.0
LOCK_PAYLOAD = threading.Lock()
CONFIG_LOCK = threading.Lock()
DIRECTIONS = ((-1, 0), (1, 0), (0, -1), (0, 1))


def plan_zigzag(model):
    """Recorrido en serpiente de todas las celdas sembrables.

    Es la ruta base contra la que se compara la planificación: cubre cada celda
    una sola vez, fila por fila, alternando el sentido.
    """
    plan = []
    for y in range(model.height):
        columnas = range(model.width) if y % 2 else range(model.width - 1, -1, -1)
        for x in columnas:
            if model.seeded[x][y] == 0:
                plan.append((x, y))
    return plan


def repartir_plan(plan, n_agentes):
    """Divide el recorrido en bloques contiguos, uno por tractor."""
    if n_agentes < 1:
        raise ValueError("Se requiere al menos un tractor")
    tamano = -(-len(plan) // n_agentes)  # división hacia arriba
    return [plan[i * tamano:(i + 1) * tamano] for i in range(n_agentes)]


class TractorAgent:
    def __init__(self, model, identifier, depot, start_pos=None, assigned_cluster=None):
        self.model = model
        self.id = identifier
        self.start_pos = tuple(start_pos) if start_pos is not None else tuple(depot)
        self.position = self.start_pos
        self.depot_pos = tuple(depot)
        self.max_fuel = model.max_fuel
        self.fuel = model.max_fuel
        self.max_seeds = model.max_seeds
        self.seeds = model.max_seeds
        self.total_fuel_used = 0.0
        self.seeds_planted = 0
        self.steps_taken = 0
        self.state = "SEMBRANDO"
        self.target_pos = None
        # Solo se usa con estrategia "zigzag"
        planes = getattr(model, "planes_zigzag", None)
        self.plan = planes[identifier] if planes and identifier < len(planes) else []
        self.plan_idx = 0
        # Supervisión en vivo: pausa ordenada desde la API (servidor_vivo.py)
        self.estado_previo = None
        self.motivo_pausa = None
        # Estado para la estrategia "boustrophedon" (BA* 3D + clusters K-Means)
        self.ba_mode = "BM"
        self.ba_path = deque()
        self.ba_region_id = identifier + 1
        self.return_path = deque()
        self.wait_ticks = 0
        self.initial_cluster = (
            set(assigned_cluster) if assigned_cluster is not None else None
        )
        self.assigned_cluster = (
            set(assigned_cluster) if assigned_cluster is not None else None
        )

    def pausar(self, motivo):
        """Detiene al tractor en su celda. Devuelve False si no se puede."""
        if self.state in ("TERMINADO", "PAUSADO"):
            return False
        self.estado_previo = self.state
        self.state = "PAUSADO"
        self.motivo_pausa = motivo
        # Libera la celda reclamada para que otro tractor pueda tomarla
        self.target_pos = None
        self.model.registrar_evento(
            "pausa", self.id, motivo=motivo, estado_previo=self.estado_previo
        )
        return True

    def reanudar(self):
        """Regresa al estado anterior a la pausa. False si no estaba pausado."""
        if self.state != "PAUSADO":
            return False
        motivo = self.motivo_pausa
        self.state = self.estado_previo or "SEMBRANDO"
        self.estado_previo = None
        self.motivo_pausa = None
        self.model.registrar_evento(
            "reanudacion", self.id, motivo_pausa=motivo, estado=self.state
        )
        return True

    @property
    def pos(self):
        return self.position

    def move_cost(self, origin, destination):
        step_dist = math.hypot(
            destination[0] - origin[0],
            destination[1] - origin[1],
        )
        difference = (
            self.model.elevation[destination[0]][destination[1]]
            - self.model.elevation[origin[0]][origin[1]]
        )
        if difference > 0:
            cost = 1.0 + difference * 0.5 * self.model.difficulty
        else:
            cost = max(0.5, 1.0 + difference * 0.2)
        # Convierte el costo abstracto a litros reales por paso (escala si es diagonal)
        return round(cost * step_dist * self.model.fuel_por_paso, 4)

    def find_next_step(self, condition):
        occupied = {
            agent.pos
            for agent in self.model.agents
            if agent is not self
            and agent.pos != self.depot_pos
            and agent.state != "TERMINADO"
        }
        queue = deque([(self.pos, [])])
        visited = {self.pos}
        candidates = []

        while queue:
            current, path = queue.popleft()
            if current != self.pos and condition(current):
                candidates.append((current, path))

            for dx, dy in DIRECTIONS:
                neighbor = (current[0] + dx, current[1] + dy)
                if not self.model.inside(neighbor) or neighbor in visited:
                    continue
                if self.model.is_obstacle(neighbor) or neighbor in occupied:
                    continue
                visited.add(neighbor)
                queue.append((neighbor, path + [neighbor]))

        if not candidates:
            self.target_pos = None
            return None

        other_positions = [
            agent.pos
            for agent in self.model.agents
            if agent is not self and agent.state != "TERMINADO"
        ]

        def score(candidate):
            position, path = candidate
            spacing = min(
                (
                    abs(position[0] - other[0]) +
                    abs(position[1] - other[1])
                    for other in other_positions
                ),
                default=8,
            )
            return len(path) - min(spacing, 8) * 0.25

        self.target_pos, path = min(candidates, key=score)
        return path[0] if path else None

    def step(self):
        # Un tractor pausado no se mueve ni siembra, pero sigue ocupando su
        # celda: find_next_step lo cuenta en `occupied` y los demás lo rodean.
        if self.state == "PAUSADO":
            return
        if self.model.estrategia == "zigzag":
            self._step_zigzag()
        elif self.model.estrategia == "boustrophedon":
            self._step_boustrophedon()
        else:
            self._step_greedy()

    def _occupied_cells(self):
        return {
            agent.pos
            for agent in self.model.agents
            if agent is not self
            and agent.pos != self.depot_pos
            and agent.state != "TERMINADO"
        }

    def _active_cluster(self):
        """Devuelve las celdas pendientes del cluster K-Means asignado, o None si ya acabó."""
        if self.assigned_cluster is None:
            return None
        self.assigned_cluster = {
            c
            for c in self.assigned_cluster
            if self.model.seeded[c[0]][c[1]] == 0
        }
        if not self.assigned_cluster:
            # Cluster completado: pasar a modo cooperativo ayudando al resto del campo
            self.assigned_cluster = None
            return None
        return self.assigned_cluster

    def _can_plant_here(self, pos, active_cluster):
        if self.model.seeded[pos[0]][pos[1]] != 0:
            return False
        if active_cluster is not None and pos not in active_cluster:
            return False
        return True

    def _register_if_covered(self, planner, pos):
        if pos == self.depot_pos or self.model.seeded[pos[0]][pos[1]] != 0:
            planner.register_tile(pos, self.ba_region_id)

    def _step_boustrophedon(self):
        """Siembra cooperativa con BA* 3D (K-Means por cluster + Boustrophedon + A* 3D + A*SPT)."""
        if self.state == "TERMINADO":
            return
        if self.model.remaining_to_seed <= 0:
            self.state = "TERMINADO"
            return

        planner = self.model.ba_planner
        occupied = self._occupied_cells()
        active_cluster = self._active_cluster()

        distance = (
            abs(self.pos[0] - self.depot_pos[0])
            + abs(self.pos[1] - self.depot_pos[1])
        )
        safe_return_fuel = (
            (distance + 3)
            * (1.0 + 0.5 * self.model.difficulty)
            * self.model.fuel_por_paso
        )

        if self.seeds <= 0 or self.fuel <= safe_return_fuel:
            if self.state != "RECARGANDO":
                self.state = "RECARGANDO"
                self.ba_path.clear()
                self.return_path.clear()
                self.target_pos = None

        if self.state == "RECARGANDO":
            if self.pos == self.depot_pos:
                self.fuel = self.max_fuel
                self.seeds = self.max_seeds
                self.state = "SEMBRANDO"
                self.ba_mode = "BM"
                self.ba_path.clear()
                self.return_path.clear()
                self.target_pos = None
                self.wait_ticks = 0
                return

            if not self.return_path:
                path = planner.astar_3d(
                    self.pos,
                    self.depot_pos,
                    restrict_to_M=False,
                    occupied=occupied,
                    allow_diagonal=True,
                )
                if not path and occupied:
                    path = planner.astar_3d(
                        self.pos,
                        self.depot_pos,
                        restrict_to_M=False,
                        occupied=None,
                        allow_diagonal=True,
                    )
                if path and len(path) > 1:
                    self.return_path = deque(path[1:])

            if self.return_path:
                nxt = self.return_path[0]
                if nxt != self.depot_pos and nxt in occupied:
                    self.wait_ticks += 1
                    if self.wait_ticks >= 2:
                        alt = planner.astar_3d(
                            self.pos,
                            self.depot_pos,
                            restrict_to_M=False,
                            occupied=occupied,
                            allow_diagonal=True,
                        )
                        if alt and len(alt) > 1:
                            self.return_path = deque(alt[1:])
                            nxt = self.return_path[0]
                        elif self.wait_ticks < 4:
                            return
                        # Si wait_ticks >= 4 en corredor de 1 celda, avanzar para romper bloqueo
                    else:
                        return
                self.return_path.popleft()
                self.wait_ticks = 0
                self.execute_move(nxt)
                self._register_if_covered(planner, self.pos)
            return

        # Sembrar celda actual si corresponde al cluster activo (o en modo cooperativo)
        if self._can_plant_here(self.pos, active_cluster):
            self.plant(self.pos)
            planner.register_tile(self.pos, self.ba_region_id)
            active_cluster = self._active_cluster()
            if self.model.remaining_to_seed <= 0:
                self.state = "TERMINADO"
                return

        if self.seeds <= 0 or self.fuel <= safe_return_fuel:
            return

        # Modo BACKTRACK: seguir la ruta suavizada A*SPT 3D hacia s_sp o entrada al cluster
        if self.ba_mode == "BACKTRACK":
            target_valid = self.target_pos is not None and (
                (
                    self.model.seeded[self.target_pos[0]][self.target_pos[1]] == 0
                    and (active_cluster is None or self.target_pos in active_cluster)
                )
                or planner.tile_has_valid_bm_move(
                    self.target_pos, self.model.seeded, allowed_cells=active_cluster
                )
            )
            if not target_valid:
                # Otro tractor ya cubrió esa zona o terminó el cluster: reevaluar
                self.ba_mode = "BM"
                self.ba_path.clear()
                self.target_pos = None
                self.wait_ticks = 0
            elif self.ba_path:
                nxt = self.ba_path[0]
                if nxt != self.depot_pos and nxt in occupied:
                    self.wait_ticks += 1
                    if self.wait_ticks >= 2:
                        # Replanificar el tramo restante alrededor del tractor bloqueante
                        replan = planner.astar_3d(
                            self.pos,
                            self.target_pos,
                            restrict_to_M=True,
                            occupied=occupied,
                            allow_diagonal=True,
                        )
                        req_in_M = True
                        if not replan:
                            replan = planner.astar_3d(
                                self.pos,
                                self.target_pos,
                                restrict_to_M=False,
                                occupied=occupied,
                                allow_diagonal=True,
                            )
                            req_in_M = False
                        if replan and len(replan) > 1:
                            smoothed = planner.smooth_path_aspt_3d(
                                replan, require_in_M=req_in_M, occupied=occupied
                            )
                            expanded = planner.expand_smoothed_path(
                                smoothed, require_in_M=req_in_M, occupied=occupied
                            )
                            if len(expanded) > 1:
                                self.ba_path = deque(expanded[1:])
                                nxt = self.ba_path[0]
                            else:
                                return
                        else:
                            # Si el corredor está cerrado temporalmente, reevaluar otro s_sp
                            self.ba_mode = "BM"
                            self.ba_path.clear()
                            self.target_pos = None
                            self.wait_ticks = 0
                            return
                    else:
                        return

                self.ba_path.popleft()
                self.wait_ticks = 0
                self.execute_move(nxt)
                if self._can_plant_here(self.pos, active_cluster):
                    self.plant(self.pos)
                    planner.register_tile(self.pos, self.ba_region_id)
                    if self.model.remaining_to_seed <= 0:
                        self.state = "TERMINADO"
                        return
                else:
                    self._register_if_covered(planner, self.pos)
                if not self.ba_path:
                    self.ba_mode = "BM"
                    self.target_pos = None
                    self.ba_region_id = planner.next_region_id()
                return
            else:
                self.ba_mode = "BM"
                self.target_pos = None
                self.ba_region_id = planner.next_region_id()

        # Modo BM (Algoritmo 3): barrido Boustrophedon N -> S -> E -> W dentro del cluster activo
        claimed = {
            agent.target_pos
            for agent in self.model.agents
            if agent is not self
            and agent.state == "SEMBRANDO"
            and agent.target_pos is not None
        }
        nxt = planner.choose_bm_step(
            self.pos,
            self.model.seeded,
            occupied=occupied,
            claimed=claimed,
            allowed_cells=active_cluster,
        )
        if nxt is not None:
            self.target_pos = nxt
            self.wait_ticks = 0
            self.execute_move(nxt)
            if self._can_plant_here(self.pos, active_cluster):
                self.plant(self.pos)
                planner.register_tile(self.pos, self.ba_region_id)
                if self.model.remaining_to_seed <= 0:
                    self.state = "TERMINADO"
            else:
                self._register_if_covered(planner, self.pos)
            return

        # Punto crítico s_cp alcanzado -> Pasos 3–8 del Algoritmo 5 (Backtracking BA* 3D)
        other_positions = [
            agent.pos
            for agent in self.model.agents
            if agent is not self and agent.state != "TERMINADO"
        ]
        s_sp, steps = planner.select_best_backtracking_point(
            self.pos,
            self.model.seeded,
            occupied=occupied,
            claimed_targets=claimed,
            other_positions=other_positions,
            allowed_cells=active_cluster,
        )
        if s_sp is None:
            # Respaldo seguro si quedan celdas por cubrir fuera de M
            next_pos = self.find_next_step(
                lambda position: self.model.seeded[position[0]][position[1]] == 0
                and (active_cluster is None or position in active_cluster)
            )
            if next_pos is None and active_cluster is not None:
                next_pos = self.find_next_step(
                    lambda position: self.model.seeded[position[0]][position[1]] == 0
                )
            if next_pos is not None:
                self.execute_move(next_pos)
                if self._can_plant_here(self.pos, active_cluster):
                    self.plant(self.pos)
                    planner.register_tile(self.pos, self.ba_region_id)
                    if self.model.remaining_to_seed <= 0:
                        self.state = "TERMINADO"
                else:
                    self._register_if_covered(planner, self.pos)
            return

        if not steps:
            # s_sp coincide con la posición actual (vecino temporalmente ocupado)
            return

        self.ba_mode = "BACKTRACK"
        self.target_pos = s_sp
        self.ba_path = deque(steps)

        # Dar el primer paso de backtracking en este mismo tick si está libre
        first = self.ba_path[0]
        if first == self.depot_pos or first not in occupied:
            self.ba_path.popleft()
            self.wait_ticks = 0
            self.execute_move(first)
            if self._can_plant_here(self.pos, active_cluster):
                self.plant(self.pos)
                planner.register_tile(self.pos, self.ba_region_id)
                if self.model.remaining_to_seed <= 0:
                    self.state = "TERMINADO"
                    return
            else:
                self._register_if_covered(planner, self.pos)
            if not self.ba_path:
                self.ba_mode = "BM"
                self.target_pos = None
                self.ba_region_id = planner.next_region_id()

    def _step_zigzag(self):
        """Sigue el recorrido en serpiente asignado."""
        if self.state == "TERMINADO":
            return
        if self.model.remaining_to_seed <= 0:
            self.state = "TERMINADO"
            return

        distance = (
            abs(self.pos[0] - self.depot_pos[0]) +
            abs(self.pos[1] - self.depot_pos[1])
        )
        safe_return_fuel = (
            (distance + 2) * (1.0 + 0.5 * self.model.difficulty)
            * self.model.fuel_por_paso
        )

        if self.seeds <= 0 or self.fuel <= safe_return_fuel:
            self.state = "RECARGANDO"

        if self.state == "RECARGANDO":
            if self.pos == self.depot_pos:
                self.fuel = self.max_fuel
                self.seeds = self.max_seeds
                self.state = "SEMBRANDO"
                return
            next_pos = self.find_next_step(lambda p: p == self.depot_pos)
            if next_pos is not None:
                self.execute_move(next_pos)
            return

        # Sembrar donde está parado, si toca
        if self.model.seeded[self.pos[0]][self.pos[1]] == 0:
            self.plant(self.pos)
            if self.model.remaining_to_seed <= 0:
                self.state = "TERMINADO"
                return

        # Saltar celdas ya resueltas
        while (self.plan_idx < len(self.plan)
               and self.model.seeded[self.plan[self.plan_idx][0]][self.plan[self.plan_idx][1]]):
            self.plan_idx += 1

        if self.plan_idx >= len(self.plan):
            # Se acabó el plan pero faltan celdas: terminar con el greedy
            if self.model.remaining_to_seed > 0:
                self._step_greedy()
                return
            self.state = "TERMINADO"
            return

        objetivo = self.plan[self.plan_idx]
        self.target_pos = objetivo
        next_pos = self.find_next_step(lambda p: p == objetivo)
        if next_pos is None:
            self.plan_idx += 1          # inalcanzable: descartar y seguir
            self.target_pos = None
            return
        self.execute_move(next_pos)

    def _step_greedy(self):
        if self.state == "TERMINADO":
            return
        if self.model.remaining_to_seed <= 0:
            self.state = "TERMINADO"
            return

        distance = (
            abs(self.pos[0] - self.depot_pos[0]) +
            abs(self.pos[1] - self.depot_pos[1])
        )
        safe_return_fuel = (
            (distance + 2) * (1.0 + 0.5 * self.model.difficulty)
            * self.model.fuel_por_paso
        )

        if self.seeds <= 0 or self.fuel <= safe_return_fuel:
            self.state = "RECARGANDO"

        if self.state == "RECARGANDO":
            if self.pos == self.depot_pos:
                self.fuel = self.max_fuel
                self.seeds = self.max_seeds
                self.state = "SEMBRANDO"
                return
            next_pos = self.find_next_step(lambda position: position == self.depot_pos)
            if next_pos is not None:
                self.execute_move(next_pos)
            return

        if self.model.seeded[self.pos[0]][self.pos[1]] == 0:
            self.plant(self.pos)
            if self.model.remaining_to_seed <= 0:
                self.state = "TERMINADO"
                return

        if self.seeds <= 0 or self.fuel <= safe_return_fuel:
            return

        claimed = {
            agent.target_pos
            for agent in self.model.agents
            if agent is not self
            and agent.state == "SEMBRANDO"
            and agent.target_pos is not None
        }
        next_pos = self.find_next_step(
            lambda position: (
                self.model.seeded[position[0]][position[1]] == 0
                and position not in claimed
            )
        )
        if next_pos is None:
            next_pos = self.find_next_step(
                lambda position: self.model.seeded[position[0]][position[1]] == 0
            )
        if next_pos is not None:
            self.execute_move(next_pos)
            if self.model.seeded[self.pos[0]][self.pos[1]] == 0:
                self.plant(self.pos)
                if self.model.remaining_to_seed <= 0:
                    self.state = "TERMINADO"

    def execute_move(self, destination):
        cost = self.move_cost(self.pos, destination)
        self.fuel = round(self.fuel - cost, 3)
        self.total_fuel_used = round(self.total_fuel_used + cost, 3)
        self.steps_taken += 1
        self.position = destination

    def plant(self, position):
        if self.model.seeded[position[0]][position[1]]:
            return
        self.model.seeded[position[0]][position[1]] = 1
        self.seeds -= 1
        self.seeds_planted += 1
        self.model.remaining_to_seed -= 1
        self.model.current_tick_planted.append(
            {"x": position[0], "y": position[1]}
        )


class FarmingModel:
    def __init__(self, parameters):
        self.width, self.height = parameters["grid_size"]
        self.grid_size = (self.width, self.height)
        self.difficulty = parameters["difficulty"]
        self.max_fuel = float(parameters["max_fuel"])
        self.max_seeds = int(parameters["max_seeds"])
        self.wage_per_tick = float(parameters["wage_per_tick"])
        self.cost_per_seed = float(parameters["cost_per_seed"])
        # Litros que consume avanzar una celda (calibrado: 8.6 L/ha / 123 celdas)
        self.fuel_por_paso = float(parameters.get("fuel_por_paso", 1.0))
        self.estrategia = parameters.get("estrategia", "greedy")
        self.elevation = parameters["elevation_map"]
        self.obstacles = parameters["obstacle_map"]
        self.elevation_scale = float(parameters.get("elevation_scale", 2.0))
        self.max_slope = parameters.get("max_slope", None)
        self.ba_cost_mode = str(parameters.get("ba_cost_mode", "aspt"))
        self.depot = tuple(parameters["depot_pos"])
        self.obstacles[self.depot[0]][self.depot[1]] = 0
        self.seeded = [
            [1 if self.is_obstacle((x, y)) else 0 for y in range(self.height)]
            for x in range(self.width)
        ]
        self.seeded[self.depot[0]][self.depot[1]] = 1
        reachable = self.reachable(self.depot)
        for x in range(self.width):
            for y in range(self.height):
                if (x, y) not in reachable:
                    self.seeded[x][y] = 1
        self.remaining_to_seed = sum(
            self.seeded[x][y] == 0
            for x in range(self.width)
            for y in range(self.height)
        )
        # La ruta base en serpiente se calcula una vez, antes de que nadie siembre
        self.planes_zigzag = []
        if self.estrategia == "zigzag":
            self.planes_zigzag = repartir_plan(
                plan_zigzag(self), parameters["n_agents"]
            )
        # Planificador BA* 3D compartido por la flota cuando estrategia == "boustrophedon"
        self.ba_planner = None
        self.ba_clusters = []
        self.ba_centroids = []
        self.ba_starts = []
        n_agents = int(parameters["n_agents"])

        if self.estrategia == "boustrophedon":
            self.ba_planner = BAStar3DPlanner(
                width=self.width,
                height=self.height,
                elevation=self.elevation,
                obstacles=self.obstacles,
                difficulty=self.difficulty,
                depot=self.depot,
                elevation_scale=self.elevation_scale,
                max_slope=self.max_slope,
                cost_mode=self.ba_cost_mode,
            )
            if n_agents > 1:
                plantable = [
                    (x, y)
                    for x in range(self.width)
                    for y in range(self.height)
                    if self.seeded[x][y] == 0
                ]
                self.ba_clusters, self.ba_centroids = kmeans_partition_2d(
                    plantable, n_agents, seed=42
                )
                self.ba_starts = assign_border_starts(
                    self.ba_clusters,
                    self.ba_centroids,
                    width=self.width,
                    height=self.height,
                    obstacles=self.obstacles,
                    reachable=reachable,
                    depot=self.depot,
                )

        self.agents = [
            TractorAgent(
                self,
                index,
                self.depot,
                start_pos=(
                    self.ba_starts[index]
                    if self.ba_starts and index < len(self.ba_starts)
                    else self.depot
                ),
                assigned_cluster=(
                    self.ba_clusters[index]
                    if self.ba_clusters and index < len(self.ba_clusters)
                    else None
                ),
            )
            for index in range(n_agents)
        ]
        self.current_tick_planted = []
        self.frames = []
        self.tick = 0
        # Avance tick a tick (paso) y supervisión en vivo
        self.celdas_sembrables = self.remaining_to_seed
        self.idle_ticks = 0
        self.terminado = False
        self.detenido = False
        self.motivo_paro = None
        self.eventos = []
        self._pausados_por_paro = set()

    def registrar_evento(self, tipo, tractor=None, **detalle):
        self.eventos.append({
            "tick": self.tick,
            "tipo": tipo,
            "tractor": tractor,
            "detalle": detalle,
        })

    def _fotograma(self):
        return {
            "tick": self.tick,
            "remaining_cells": self.remaining_to_seed,
            "planted_cells": self.current_tick_planted,
            "agents": [
                {
                    "id": agent.id,
                    "pos": [agent.pos[0], agent.pos[1]],
                    "fuel": agent.fuel,
                    "seeds": agent.seeds,
                    "state": agent.state,
                    "planted_total": agent.seeds_planted,
                }
                for agent in self.agents
            ],
        }

    def paso(self):
        """Ejecuta exactamente un tick. Devuelve True si la simulación terminó."""
        if self.terminado:
            return True
        self.tick += 1
        self.current_tick_planted = []
        previous = [agent.pos for agent in self.agents]
        for agent in self.agents:
            antes = agent.state
            agent.step()
            if agent.state != antes:
                self.registrar_evento("cambio_estado", agent.id,
                                      de=antes, a=agent.state)
        current = [agent.pos for agent in self.agents]
        if previous == current and not self.current_tick_planted:
            # Un tractor pausado no cuenta como "sin avance": si no, pausar a
            # toda la flota terminaría la simulación a los 15 ticks.
            if not any(agent.state == "PAUSADO" for agent in self.agents):
                self.idle_ticks += 1
        else:
            self.idle_ticks = 0
        # El fin de la simulación se decide antes de grabar el fotograma,
        # para que el último frame ya muestre a todos en TERMINADO.
        terminado = self.remaining_to_seed <= 0 or self.idle_ticks >= 15
        if terminado:
            for agent in self.agents:
                if agent.state != "TERMINADO":
                    self.registrar_evento("cambio_estado", agent.id,
                                          de=agent.state, a="TERMINADO")
                agent.state = "TERMINADO"
            self.registrar_evento(
                "fin",
                motivo=("sembrado_completo" if self.remaining_to_seed <= 0
                        else "sin_avance"),
            )
            self.terminado = True
        self.frames.append(self._fotograma())
        return terminado

    def detener_todo(self, motivo):
        """Paro total: pausa a todos los tractores no terminados."""
        pausados = [agent.id for agent in self.agents if agent.pausar(motivo)]
        self._pausados_por_paro.update(pausados)
        self.detenido = True
        self.motivo_paro = motivo
        self.registrar_evento("paro_total", motivo=motivo, tractores=pausados)
        return pausados

    def liberar_paro(self):
        """Quita el paro total y reanuda solo a los tractores que pausó el paro.

        Un tractor pausado individualmente antes del paro sigue pausado.
        """
        motivo = self.motivo_paro
        reanudados = []
        for agent in self.agents:
            if agent.id in self._pausados_por_paro and agent.reanudar():
                reanudados.append(agent.id)
        self._pausados_por_paro.clear()
        self.detenido = False
        self.motivo_paro = None
        self.registrar_evento("paro_liberado", motivo=motivo,
                              tractores=reanudados)
        return reanudados

    def estimar_restante(self, ventana=30):
        """Ticks que faltan si el ritmo reciente de siembra se mantiene."""
        recientes = self.frames[-ventana:] if ventana > 0 else []
        considerados = len(recientes)
        sembradas = sum(len(frame["planted_cells"]) for frame in recientes)
        ritmo = sembradas / considerados if considerados else 0.0
        restantes = self.remaining_to_seed
        if restantes <= 0:
            ticks_restantes = 0
        elif ritmo > 0:
            ticks_restantes = math.ceil(restantes / ritmo)
        else:
            ticks_restantes = None
        return {
            "tick": self.tick,
            "celdas_restantes": restantes,
            "ritmo_celdas_por_tick": round(ritmo, 3),
            "ticks_restantes_estimados": ticks_restantes,
            "ticks_considerados": considerados,
            "supuestos": (
                f"Ritmo = celdas sembradas en los últimos {considerados} ticks "
                f"/ {considerados} ticks. Se asume que ese ritmo se mantiene "
                "(misma flota activa, sin pausas nuevas ni recargas extra). "
                "Si el ritmo es 0 no hay estimación. Datos simulados."
            ),
        }

    def inside(self, position):
        return (
            0 <= position[0] < self.width
            and 0 <= position[1] < self.height
        )

    def is_obstacle(self, position):
        return bool(self.obstacles[position[0]][position[1]])

    def reachable(self, start):
        queue = deque([start])
        visited = {start}
        while queue:
            current = queue.popleft()
            for dx, dy in DIRECTIONS:
                neighbor = (current[0] + dx, current[1] + dy)
                if (
                    self.inside(neighbor)
                    and neighbor not in visited
                    and not self.is_obstacle(neighbor)
                ):
                    if self.max_slope is not None:
                        slope = abs(
                            self.elevation[neighbor[0]][neighbor[1]]
                            - self.elevation[current[0]][current[1]]
                        )
                        if slope > self.max_slope:
                            continue
                    visited.add(neighbor)
                    queue.append(neighbor)
        return visited

    def run(self, max_ticks):
        # Mismo ciclo de siempre, ahora un tick a la vez (ver paso()).
        while self.tick < max_ticks and not self.paso():
            pass


def parametros_desde_payload(payload):
    """Convierte el payload de /simulate en los parámetros de FarmingModel."""
    elevation = payload.get("elevation_map")
    obstacles = payload.get("obstacle_map")
    if elevation is None or obstacles is None:
        raise ValueError("El payload debe incluir elevation_map y obstacle_map.")

    return {
        "grid_size": tuple(payload.get("grid_size", [20, 20])),
        "difficulty": int(payload.get("difficulty", 2)),
        "n_agents": int(payload.get("n_agents", 3)),
        "depot_pos": tuple(payload.get("depot_pos", [0, 0])),
        "elevation_map": elevation,
        "obstacle_map": obstacles,
        # Valores calibrados por defecto (ver INVESTIGACION-AGRICOLA.md):
        # un tanque = un costal = 1 ha, diésel en litros reales.
        "max_fuel": float(payload.get("max_fuel", unidades.TANQUE_DIESEL_L)),
        "max_seeds": int(payload.get("max_seeds", 123)),
        "wage_per_tick": float(payload.get("wage_per_tick",
                                          unidades.salario_por_tick())),
        "cost_per_seed": float(payload.get("cost_per_seed",
                                           unidades.COSTO_SEMILLA_POR_CELDA)),
        "fuel_por_paso": float(payload.get("fuel_por_paso",
                                           unidades.LITROS_POR_CELDA)),
        "estrategia": str(payload.get("estrategia", "greedy")),
        "elevation_scale": float(payload.get("elevation_scale", 2.0)),
        "max_slope": payload.get("max_slope", None),
        "ba_cost_mode": str(payload.get("ba_cost_mode", "aspt")),
    }


def run_simulation(payload):
    parameters = parametros_desde_payload(payload)
    model = FarmingModel(parameters)
    model.run(int(payload.get("steps", 2000)))
    total_fuel = sum(agent.total_fuel_used for agent in model.agents)
    total_steps = sum(agent.steps_taken for agent in model.agents)
    metrics = {
        "total_ticks": model.tick,
        "total_steps": total_steps,
        "total_fuel_consumed": round(total_fuel, 2),
        "driver_wage_cost": round(
            model.tick * model.wage_per_tick * len(model.agents), 2
        ),
        "seed_cost": round(
            sum(agent.seeds_planted for agent in model.agents)
            * model.cost_per_seed,
            2,
        ),
        "remaining_cells": model.remaining_to_seed,
    }
    result = {
        "status": "success",
        "depot_pos": list(model.depot),
        "metrics": metrics,
        "frames": model.frames,
        "obstacles": [
            {"x": x, "y": y}
            for x in range(model.width)
            for y in range(model.height)
            if model.is_obstacle((x, y))
        ],
    }
    if model.estrategia == "boustrophedon":
        # Solo BA* reparte posiciones iniciales distintas del depósito; para
        # greedy y zigzag la respuesta se mantiene idéntica a main.
        result["start_positions"] = [list(agent.start_pos) for agent in model.agents]
    if model.ba_clusters:
        result["cluster_sizes"] = [len(c) for c in model.ba_clusters]
    return result


class SimulationHTTPRequestHandler(BaseHTTPRequestHandler):
    def respond(self, status, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def respond_bytes(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def handle_one_request(self):
        """Nunca cerrar la conexion sin respuesta: si el handler falla,
        se devuelve un 500 con el mensaje en vez de una respuesta vacia."""
        try:
            super().handle_one_request()
        except Exception as error:
            traceback.print_exc()

            try:
                self.respond(500, {
                    "status": "error",
                    "message": f"{type(error).__name__}: {error}",
                })
            except Exception:
                pass

    def do_OPTIONS(self):
        self.respond(200, {})

    def do_GET(self):
        ruta = urlparse(self.path)

        if ruta.path == "/heightmap":
            try:
                consulta = parse_qs(ruta.query)
                terreno = consulta.get("terreno", ["colinas"])[0]
                semilla = int(consulta.get("semilla", ["3"])[0])
                alturas = relieve.generar_mapa_alturas(terreno, semilla)
                self.respond_bytes(
                    200, relieve.alturas_a_png(alturas), "image/png"
                )
            except (ValueError, KeyError) as error:
                self.respond(400, {"status": "error", "message": str(error)})
            return

        if ruta.path == "/payload":
            global ULTIMO_PAYLOAD

            with LOCK_PAYLOAD:
                ahora = time.monotonic()

                if ahora - ULTIMO_PAYLOAD < RATE_LIMIT_PAYLOAD:
                    self.respond(429, {
                        "status": "rate_limited",
                        "message": "Espera medio segundo entre peticiones de payload",
                    })
                    return

                ULTIMO_PAYLOAD = ahora

            try:
                consulta = parse_qs(ruta.query)
                terreno = consulta.get("terreno", ["colinas"])[0]
                agentes = int(consulta.get("agentes", ["3"])[0])
                estrategia = consulta.get("estrategia", ["greedy"])[0]
                costales = float(consulta.get("costales", ["16"])[0])
                semilla = int(consulta.get("semilla", ["3"])[0])
                obstaculos = int(consulta.get(
                    "obstaculos",
                    [str(escenarios.obstaculos_para_semilla(semilla))],
                )[0])

                payload = escenarios.construir_payload(
                    terreno=terreno,
                    n=40,
                    n_agentes=agentes,
                    obstaculos=obstaculos,
                    semilla=semilla,
                    costales=costales,
                    estrategia=estrategia,
                    steps=6000,
                    lado_celda_m=25.0,
                )
                self.respond(200, payload)
            except (ValueError, KeyError) as error:
                self.respond(400, {"status": "error", "message": str(error)})
            return

        if self.path.startswith("/pending_config"):
            with CONFIG_LOCK:
                config = PENDING_UNITY_CONFIG
                globals()["PENDING_UNITY_CONFIG"] = None
            self.respond(200, {"has_config": config is not None, **(config or {})})
            return
        self.respond(200, {"status": "ok", "message": "Servidor activo"})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            self.respond(200, run_simulation(payload))
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            self.respond(400, {"status": "error", "message": str(error)})

    def log_message(self, format_string, *args):
        if "/pending_config" not in (args[0] if args else ""):
            super().log_message(format_string, *args)


def start_server(host="127.0.0.1", port=5057):
    try:
        server = ThreadingHTTPServer((host, port), SimulationHTTPRequestHandler)
    except OSError as error:
        print(f"No se pudo abrir {host}:{port} -> {error}")
        print("El puerto puede estar ocupado por AirPlay (ControlCenter) o por")
        print("una instancia anterior. Cierra la otra instancia y reintenta.")
        raise SystemExit(1)
    print(f"Servidor Python activo en http://{host}:{port}/simulate")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    start_server()
