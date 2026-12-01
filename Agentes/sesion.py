"""Sesión de simulación en vivo para supervisión (OpenClaw y dashboard).

Una ``SesionVivo`` envuelve un ``FarmingModel`` y lo avanza tick a tick en un
hilo propio. Las órdenes (pausar, reanudar, paro total) se validan aquí, se
encolan y las aplica el hilo de la simulación **entre dos ticks**, nunca a la
mitad de uno. Cada orden, aceptada o rechazada, queda en la bitácora.

La autorización vive en esta capa (y en servidor_vivo.py), no en el LLM.
"""
from __future__ import annotations

import copy
import json
import queue
import threading
import time
import uuid
from pathlib import Path

import agentesPrueba
import escenarios


RAIZ = Path(__file__).resolve().parent.parent
RUTA_BITACORA = RAIZ / "resultados" / "vivo" / "bitacora_comandos.jsonl"

ROLES = ("observador", "operador", "supervisor")
PERMISOS = {
    "observador": ("consultar",),
    "operador": ("consultar", "pausar", "reanudar"),
    "supervisor": ("consultar", "pausar", "reanudar",
                   "detener_todo", "liberar_paro", "sesion"),
}
ACCIONES = ("pausar", "reanudar", "detener_todo", "liberar_paro")

# Código de rechazo -> estado HTTP que debe devolver la API
CODIGOS_HTTP = {
    "peticion_invalida": 400,
    "rol_no_autorizado": 403,
    "sin_sesion": 404,
    "tractor_inexistente": 404,
    "falta_confirmacion": 409,
    "tractor_terminado": 409,
    "tractor_ya_pausado": 409,
    "tractor_no_pausado": 409,
    "paro_total_activo": 409,
    "sin_paro_activo": 409,
    "tiempo_agotado": 202,   # sigue en cola: se aplicará más tarde
}

ESPERA_MAXIMA_S = 2.0
LARGO_MAX_MOTIVO = 200
LIMITE_FOTOGRAMAS = 500          # por respuesta de /fotogramas


def tiene_permiso(rol, permiso):
    return permiso in PERMISOS.get(rol, ())


class Bitacora:
    """Registro de comandos: una línea JSON por comando en un archivo .jsonl.

    También guarda las entradas en memoria para que la API pueda mostrar las
    últimas sin releer el archivo. Nunca contiene tokens.
    """

    CAMPOS = ("id", "t_recibido", "token_nombre", "rol", "accion", "tractor",
              "motivo", "resultado", "codigo", "razon", "tick_aplicado",
              "latencia_ms", "duplicado")

    def __init__(self, ruta=RUTA_BITACORA):
        self.ruta = Path(ruta) if ruta is not None else None
        self.entradas = []
        self._candado = threading.Lock()

    def agregar(self, **datos):
        entrada = {campo: datos.get(campo) for campo in self.CAMPOS}
        with self._candado:
            self.entradas.append(entrada)
            if self.ruta is not None:
                self.ruta.parent.mkdir(parents=True, exist_ok=True)
                with self.ruta.open("a", encoding="utf-8") as archivo:
                    archivo.write(json.dumps(entrada, ensure_ascii=False) + "\n")
        return entrada

    def ultimas(self, n=20):
        with self._candado:
            return copy.deepcopy(self.entradas[-n:] if n > 0 else [])


def _rechazo(id_comando, codigo, razon, tick=None):
    return {
        "id": id_comando,
        "resultado": "rechazado",
        "codigo": codigo,
        "razon": razon,
        "tick": tick,
        "duplicado": False,
    }


def validar_estatico(comando, rol):
    """Validaciones que no dependen del estado de la simulación.

    Orden: forma de la petición (400) -> rol con permiso (403) ->
    confirmación (409). Devuelve un rechazo o ``None`` si todo está bien.
    """
    if not isinstance(comando, dict):
        return _rechazo(None, "peticion_invalida",
                        "el cuerpo debe ser un objeto JSON")
    id_comando = comando.get("id")
    if not isinstance(id_comando, str) or not 1 <= len(id_comando) <= 64:
        return _rechazo(None, "peticion_invalida",
                        "'id' es obligatorio: texto de 1 a 64 caracteres")
    accion = comando.get("accion")
    if accion not in ACCIONES:
        return _rechazo(id_comando, "peticion_invalida",
                        f"'accion' debe ser una de: {', '.join(ACCIONES)}")
    if accion in ("pausar", "reanudar"):
        tractor = comando.get("tractor")
        if not isinstance(tractor, int) or isinstance(tractor, bool):
            return _rechazo(id_comando, "peticion_invalida",
                            "'tractor' debe ser un número entero")
    if accion in ("pausar", "detener_todo"):
        motivo = comando.get("motivo")
        if not isinstance(motivo, str) or not motivo.strip():
            return _rechazo(id_comando, "peticion_invalida",
                            "'motivo' es obligatorio (texto)")
        if len(motivo) > LARGO_MAX_MOTIVO:
            return _rechazo(id_comando, "peticion_invalida",
                            f"'motivo' admite hasta {LARGO_MAX_MOTIVO} caracteres")
    if not tiene_permiso(rol, accion):
        objetivo = {
            "pausar": "pausar tractores",
            "reanudar": "reanudar tractores",
            "detener_todo": "hacer un paro total",
            "liberar_paro": "liberar el paro total",
        }[accion]
        return _rechazo(id_comando, "rol_no_autorizado",
                        f"el rol {rol} no puede {objetivo}")
    if accion in ("reanudar", "liberar_paro") and comando.get("confirmacion") is not True:
        return _rechazo(id_comando, "falta_confirmacion",
                        f"'{accion}' requiere \"confirmacion\": true")
    return None


def registrar_rechazo_sin_sesion(bitacora, comando, rol, token_nombre=None):
    """Rechaza (y deja en bitácora) un comando que llegó sin sesión activa.

    El rol se valida primero, igual que con sesión.
    """
    t_recibido = time.time()
    rechazo = validar_estatico(comando, rol) or _rechazo(
        comando.get("id"), "sin_sesion", "no hay una sesión activa"
    )
    datos = comando if isinstance(comando, dict) else {}
    bitacora.agregar(
        id=rechazo["id"], t_recibido=round(t_recibido, 3),
        token_nombre=token_nombre, rol=rol, accion=datos.get("accion"),
        tractor=datos.get("tractor"), motivo=datos.get("motivo"),
        resultado="rechazado", codigo=rechazo["codigo"],
        razon=rechazo["razon"], duplicado=False,
    )
    return rechazo


class _Pendiente:
    """Un comando encolado esperando a que el hilo de la simulación lo aplique."""

    def __init__(self, comando, t_recibido, t0):
        self.comando = comando
        self.t_recibido = t_recibido
        self.t0 = t0
        self.listo = threading.Event()
        self.resultado = None


class SesionVivo:
    def __init__(self, payload, ticks_por_segundo=5.0, max_ticks=None,
                 bitacora=None):
        ticks_por_segundo = float(ticks_por_segundo)
        if not 0 < ticks_por_segundo <= 50:
            raise ValueError("ticks_por_segundo debe estar entre 0 (exclusivo) y 50")
        self.id = uuid.uuid4().hex          # distingue una sesión de la siguiente
        self.payload = payload
        self.ticks_por_segundo = ticks_por_segundo
        self.max_ticks = int(max_ticks if max_ticks is not None
                             else payload.get("steps", 2000))
        if self.max_ticks < 1:
            raise ValueError("max_ticks debe ser al menos 1")
        self.modelo = agentesPrueba.FarmingModel(
            agentesPrueba.parametros_desde_payload(payload)
        )
        self.candado = threading.Lock()
        self.hilo = None
        self.cola_comandos = queue.Queue()
        self.comandos_procesados = {}       # id -> resultado guardado
        self._pendientes = {}               # id -> _Pendiente aún sin aplicar
        self.bitacora = bitacora if bitacora is not None else Bitacora()
        self.estado = "lista"
        self._parar = threading.Event()
        self.t_inicio = None

    # ------------------------------------------------------------------ hilo
    def iniciar(self):
        with self.candado:
            if self.estado != "lista":
                raise RuntimeError(f"La sesión ya está {self.estado}")
            self.estado = "corriendo"
        self.t_inicio = time.time()
        self.hilo = threading.Thread(target=self._bucle, name="SesionVivo",
                                     daemon=True)
        self.hilo.start()

    def _bucle(self):
        periodo = 1.0 / self.ticks_por_segundo
        while not self._parar.is_set():
            with self.candado:
                self._aplicar_cola()
                fin = self.modelo.paso() or self.modelo.tick >= self.max_ticks
                if fin:
                    self._finalizar()
                    return
            # Entre ticks: los comandos que lleguen se aplican en cuanto
            # llegan (siempre en este hilo y con el candado), así la latencia
            # no depende de la velocidad de la simulación.
            limite = time.monotonic() + periodo
            while not self._parar.is_set():
                restante = limite - time.monotonic()
                if restante <= 0:
                    break
                try:
                    pendiente = self.cola_comandos.get(timeout=min(restante, 0.05))
                except queue.Empty:
                    continue
                with self.candado:
                    self._aplicar_pendiente(pendiente)
        with self.candado:
            self._finalizar()

    def _finalizar(self):
        """Marca la sesión como terminada y aplica lo que quede en cola.

        Se llama con el candado tomado: enviar_comando revisa el estado con
        el mismo candado, así ningún comando queda olvidado en la cola.
        """
        self.estado = "terminada"
        self._aplicar_cola()

    def cerrar(self, espera=5.0):
        self._parar.set()
        if self.hilo is not None and self.hilo is not threading.current_thread():
            self.hilo.join(timeout=espera)
        with self.candado:
            if self.estado != "terminada":
                self._finalizar()

    # ------------------------------------------------------------- lecturas
    def _tractor_dict(self, agente):
        return {
            "id": agente.id,
            "estado": agente.state,
            "pos": [agente.pos[0], agente.pos[1]],
            "semilla": agente.seeds,
            "combustible_L": round(agente.fuel, 2),
            "sembradas": agente.seeds_planted,
            "objetivo": (list(agente.target_pos)
                         if agente.target_pos is not None else None),
            "motivo_pausa": agente.motivo_pausa,
        }

    def _cobertura(self):
        total = self.modelo.celdas_sembrables
        if total <= 0:
            return 100.0
        return round(100.0 * (total - self.modelo.remaining_to_seed) / total, 1)

    def terreno(self):
        """Clave del terreno según la dificultad del payload, o ``None``."""
        dificultad = self.modelo.difficulty
        for clave, valor in escenarios.TERRENOS.items():
            if valor == dificultad:
                return clave
        return None

    def estado_flota(self):
        with self.candado:
            return {
                "sesion_id": self.id,
                "terreno": self.terreno(),
                "tick": self.modelo.tick,
                "estado_sesion": self.estado,
                "paro_total": self.modelo.detenido,
                "cobertura_pct": self._cobertura(),
                "celdas_restantes": self.modelo.remaining_to_seed,
                "ticks_por_segundo": self.ticks_por_segundo,
                "max_ticks": self.max_ticks,
                "tractores": [self._tractor_dict(a) for a in self.modelo.agents],
            }

    def _buscar_tractor(self, tractor_id):
        for agente in self.modelo.agents:
            if agente.id == tractor_id:
                return agente
        return None

    def tractor(self, tractor_id):
        """Detalle de un tractor, o ``None`` si no existe."""
        with self.candado:
            agente = self._buscar_tractor(tractor_id)
            if agente is None:
                return None
            datos = self._tractor_dict(agente)
            datos.update({
                "tick": self.modelo.tick,
                "estado_previo": agente.estado_previo,
                "semilla_max": agente.max_seeds,
                "combustible_max_L": agente.max_fuel,
                "combustible_usado_L": round(agente.total_fuel_used, 2),
                "pasos": agente.steps_taken,
                "deposito": list(agente.depot_pos),
            })
            return datos

    def eventos(self, desde_tick=0):
        with self.candado:
            return copy.deepcopy(
                [e for e in self.modelo.eventos if e["tick"] >= desde_tick]
            )

    def fotogramas(self, desde_tick=0, limite=LIMITE_FOTOGRAMAS):
        """Fotogramas con ``tick >= desde_tick`` (a lo más ``limite``).

        Tienen la misma forma que los de POST /simulate, para que Unity los
        dibuje igual. El fotograma del tick N está en la posición N - 1.
        """
        with self.candado:
            inicio = max(0, desde_tick - 1)
            # Un fotograma ya grabado no cambia: basta copiar la lista
            return {
                "sesion_id": self.id,
                "estado_sesion": self.estado,
                "tick": self.modelo.tick,
                "desde": desde_tick,
                "fotogramas": self.modelo.frames[inicio:inicio + limite],
            }

    def estimacion(self):
        with self.candado:
            return self.modelo.estimar_restante()

    def mapa(self):
        with self.candado:
            m = self.modelo
            sembradas = [
                [celda["x"], celda["y"]]
                for frame in m.frames for celda in frame["planted_cells"]
            ]
            return {
                "tick": m.tick,
                "ancho": m.width,
                "alto": m.height,
                "deposito": list(m.depot),
                "obstaculos": [
                    [x, y] for x in range(m.width) for y in range(m.height)
                    if m.is_obstacle((x, y))
                ],
                "sembradas": sembradas,
                "tractores": [self._tractor_dict(a) for a in m.agents],
            }

    # ------------------------------------------------------------- comandos
    def enviar_comando(self, comando, rol, token_nombre=None):
        """Valida, aplica (vía el hilo) y registra un comando.

        Devuelve el resultado; ``resultado`` es "aceptado" o "rechazado" y,
        si hubo rechazo, ``codigo`` indica el motivo (ver CODIGOS_HTTP).
        """
        t_recibido = time.time()
        t0 = time.perf_counter()
        datos = comando if isinstance(comando, dict) else {}
        id_comando = datos.get("id")

        def anotar(resultado):
            self.bitacora.agregar(
                id=resultado.get("id"), t_recibido=round(t_recibido, 3),
                token_nombre=token_nombre, rol=rol,
                accion=datos.get("accion"), tractor=datos.get("tractor"),
                motivo=datos.get("motivo"),
                resultado=("duplicado" if resultado.get("duplicado")
                           else resultado["resultado"]),
                codigo=resultado.get("codigo"), razon=resultado.get("razon"),
                tick_aplicado=resultado.get("tick_aplicado"),
                latencia_ms=resultado.get("latencia_ms"),
                duplicado=resultado.get("duplicado", False),
            )
            return resultado

        rechazo = validar_estatico(comando, rol)
        if rechazo is not None and rechazo["codigo"] == "peticion_invalida":
            with self.candado:
                rechazo["tick"] = self.modelo.tick
            return anotar(rechazo)

        pendiente = None
        with self.candado:
            # Idempotencia: un id ya visto no se vuelve a aplicar
            if id_comando in self.comandos_procesados:
                guardado = dict(self.comandos_procesados[id_comando])
                guardado["duplicado"] = True
                return anotar(guardado)
            en_espera = self._pendientes.get(id_comando)
            if en_espera is None:
                if rechazo is not None:
                    rechazo["tick"] = self.modelo.tick
                    self.comandos_procesados[id_comando] = rechazo
                    return anotar(rechazo)
                pendiente = _Pendiente(comando, t_recibido, t0)
                if self.estado == "corriendo":
                    self._pendientes[id_comando] = pendiente
                    self.cola_comandos.put(pendiente)
                else:
                    self._aplicar_pendiente(pendiente)

        if en_espera is not None:
            # Mismo id mientras el original sigue en cola: esperar a ese
            en_espera.listo.wait(ESPERA_MAXIMA_S)
            with self.candado:
                guardado = self.comandos_procesados.get(id_comando)
            if guardado is None:
                return anotar(self._agotado(id_comando, t0))
            guardado = dict(guardado)
            guardado["duplicado"] = True
            return anotar(guardado)

        if not pendiente.listo.wait(ESPERA_MAXIMA_S):
            # Sigue en cola: se aplicará después; reenviar el mismo id
            # devolverá el resultado final.
            return anotar(self._agotado(id_comando, t0))
        return anotar(dict(pendiente.resultado))

    def _agotado(self, id_comando, t0):
        with self.candado:
            tick = self.modelo.tick
        return {
            "id": id_comando,
            "resultado": "pendiente",
            "codigo": "tiempo_agotado",
            "razon": (f"el comando no se aplicó en {ESPERA_MAXIMA_S:g} s; sigue "
                      "en cola. Reenvíe el mismo id para conocer el resultado"),
            "tick": tick,
            "latencia_ms": round((time.perf_counter() - t0) * 1000, 1),
            "duplicado": False,
        }

    def _aplicar_cola(self):
        while True:
            try:
                pendiente = self.cola_comandos.get_nowait()
            except queue.Empty:
                return
            self._aplicar_pendiente(pendiente)

    def _aplicar_pendiente(self, pendiente):
        """Aplica un comando al modelo. Requiere el candado tomado."""
        comando = pendiente.comando
        id_comando = comando["id"]
        resultado = self._aplicar(comando)
        t_aplicado = time.time()
        resultado["t_recibido"] = round(pendiente.t_recibido, 3)
        if resultado["resultado"] == "aceptado":
            resultado["t_aplicado"] = round(t_aplicado, 3)
        resultado["latencia_ms"] = round(
            (time.perf_counter() - pendiente.t0) * 1000, 1
        )
        self.comandos_procesados[id_comando] = resultado
        self._pendientes.pop(id_comando, None)
        pendiente.resultado = resultado
        pendiente.listo.set()

    def _aplicar(self, comando):
        """Validaciones que dependen del estado y aplicación en el modelo.

        ``tick_aplicado`` es el último tick completado al aplicar la orden:
        su efecto se ve a partir del tick siguiente.
        """
        m = self.modelo
        accion = comando["accion"]
        id_comando = comando["id"]

        def aceptado(**extra):
            return {"id": id_comando, "resultado": "aceptado", "accion": accion,
                    "tick_aplicado": m.tick, "duplicado": False, **extra}

        if accion in ("pausar", "reanudar"):
            tractor_id = comando["tractor"]
            agente = self._buscar_tractor(tractor_id)
            if accion == "reanudar" and m.detenido:
                return _rechazo(id_comando, "paro_total_activo",
                                "hay un paro total activo; solo el supervisor "
                                "puede liberarlo", m.tick)
            if agente is None:
                return _rechazo(id_comando, "tractor_inexistente",
                                f"no existe el tractor {tractor_id}", m.tick)
            if accion == "pausar":
                if agente.state == "TERMINADO":
                    return _rechazo(id_comando, "tractor_terminado",
                                    f"el tractor {tractor_id} ya terminó", m.tick)
                if agente.state == "PAUSADO":
                    return _rechazo(id_comando, "tractor_ya_pausado",
                                    f"el tractor {tractor_id} ya está pausado",
                                    m.tick)
                agente.pausar(comando["motivo"])
                return aceptado(tractor=tractor_id)
            if agente.state != "PAUSADO":
                return _rechazo(id_comando, "tractor_no_pausado",
                                f"el tractor {tractor_id} no está pausado "
                                f"(estado {agente.state})", m.tick)
            agente.reanudar()
            return aceptado(tractor=tractor_id, estado=agente.state)

        if accion == "detener_todo":
            if m.detenido:
                return _rechazo(id_comando, "paro_total_activo",
                                "ya hay un paro total activo; libéralo antes "
                                "de ordenar otro", m.tick)
            pausados = m.detener_todo(comando["motivo"])
            return aceptado(tractor=None, tractores_afectados=pausados)

        # liberar_paro
        if not m.detenido:
            return _rechazo(id_comando, "sin_paro_activo",
                            "no hay un paro total activo", m.tick)
        reanudados = m.liberar_paro()
        return aceptado(tractor=None, tractores_afectados=reanudados)
