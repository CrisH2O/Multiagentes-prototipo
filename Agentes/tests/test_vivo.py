"""Tests de la supervisión en vivo (PLAN-OPENCLAW.md, Fase G, casos 1 a 7).

Protegen el contrato de lo ya construido (modelo tick a tick, pausa, paro
total, eventos, SesionVivo y la API HTTP del puerto 5058) para que el
servidor MCP y el dashboard de supervisión no lo rompan sin que se note.

1. Equivalencia de fotogramas: ciclo original de main == run() == paso().
2. run_simulation idéntica a main (referencia en tests/datos).
3. Pausa de un tractor.
4. Paro total.
5. Registro de eventos.
6. SesionVivo: arranque, comandos encolados, fin.
7. Servidor HTTP: autenticación, roles, idempotencia y errores.
"""
import inspect
import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import agentesPrueba
import escenarios
import servidor_vivo
import sesion


DATOS = Path(__file__).resolve().parent / "datos"


def payload(**kwargs):
    base = dict(terreno="plano", n=12, n_agentes=3, obstaculos=5, semilla=2)
    base.update(kwargs)
    return escenarios.construir_payload(**base)


def nuevo_modelo(**kwargs):
    return agentesPrueba.FarmingModel(
        agentesPrueba.parametros_desde_payload(payload(**kwargs))
    )


def modelo_avanzado(ticks=5, **kwargs):
    modelo = nuevo_modelo(**kwargs)
    for _ in range(ticks):
        modelo.paso()
    return modelo


def esperar(condicion, limite_s=10.0, intervalo_s=0.01):
    """Espera hasta que ``condicion()`` sea verdadera; falla si se agota."""
    fin = time.monotonic() + limite_s
    while time.monotonic() < fin:
        if condicion():
            return
        time.sleep(intervalo_s)
    raise AssertionError(f"no se cumplió la condición en {limite_s} s")


# =========================================================================
# 1. Equivalencia de fotogramas
# =========================================================================
def correr_como_main(modelo, max_ticks):
    """Copia literal del cuerpo de FarmingModel.run() en main (b2e0bb7).

    Es la referencia contra la que se compara el run() actual, que ahora
    delega en paso(). No modificar: si el modelo cambia a propósito, la
    diferencia debe verse aquí.
    """
    idle_ticks = 0
    for modelo.tick in range(1, max_ticks + 1):
        modelo.current_tick_planted = []
        previous = [agent.pos for agent in modelo.agents]
        for agent in modelo.agents:
            agent.step()
        current = [agent.pos for agent in modelo.agents]
        idle_ticks = idle_ticks + 1 if (
            previous == current and not modelo.current_tick_planted
        ) else 0
        terminado = modelo.remaining_to_seed <= 0 or idle_ticks >= 15
        if terminado:
            for agent in modelo.agents:
                agent.state = "TERMINADO"
        modelo.frames.append({
            "tick": modelo.tick,
            "remaining_cells": modelo.remaining_to_seed,
            "planted_cells": modelo.current_tick_planted,
            "agents": [
                {
                    "id": agent.id,
                    "pos": [agent.pos[0], agent.pos[1]],
                    "fuel": agent.fuel,
                    "seeds": agent.seeds,
                    "state": agent.state,
                    "planted_total": agent.seeds_planted,
                }
                for agent in modelo.agents
            ],
        })
        if terminado:
            break
    return modelo.frames


CASOS_EQUIVALENCIA = [
    dict(estrategia=estrategia, n_agentes=n_agentes, obstaculos=obstaculos,
         terreno=terreno, semilla=semilla)
    for estrategia in ("greedy", "zigzag")
    for n_agentes in (1, 3, 8)
    for obstaculos, terreno, semilla in ((0, "plano", 1), (12, "colinas", 4))
]


def _nombre_caso(caso):
    return (f"{caso['estrategia']}-{caso['n_agentes']}t-"
            f"{caso['obstaculos']}obs-{caso['terreno']}")


@pytest.mark.parametrize("caso", CASOS_EQUIVALENCIA, ids=_nombre_caso)
def test_run_y_paso_producen_los_fotogramas_de_main(caso):
    max_ticks = 2000
    referencia = correr_como_main(nuevo_modelo(**caso), max_ticks)

    con_run = nuevo_modelo(**caso)
    con_run.run(max_ticks)

    con_paso = nuevo_modelo(**caso)
    while con_paso.tick < max_ticks and not con_paso.paso():
        pass

    assert len(referencia) > 1
    assert con_run.frames == referencia
    assert con_paso.frames == referencia
    assert con_run.tick == con_paso.tick == referencia[-1]["tick"]
    assert con_paso.terminado
    assert all(a["state"] == "TERMINADO" for a in referencia[-1]["agents"])


@pytest.mark.parametrize("estrategia", ["greedy", "zigzag"])
def test_corte_por_max_ticks_es_igual_que_en_main(estrategia):
    referencia = correr_como_main(nuevo_modelo(estrategia=estrategia), 10)
    con_run = nuevo_modelo(estrategia=estrategia)
    con_run.run(10)
    assert len(referencia) == 10
    assert con_run.frames == referencia
    assert con_run.tick == 10
    assert not con_run.terminado


@pytest.mark.parametrize("estrategia", ["greedy", "zigzag"])
def test_tanque_diminuto_llega_a_max_ticks_igual_que_en_main(estrategia):
    # Con 1 L de diésel los tractores no completan el campo: la corrida se
    # corta por max_ticks tras muchas idas al depósito.
    caso = dict(estrategia=estrategia, terreno="colinas", obstaculos=12,
                semilla=4, tanque_litros=1.0)
    referencia = correr_como_main(nuevo_modelo(**caso), 300)
    con_run = nuevo_modelo(**caso)
    con_run.run(300)
    assert len(referencia) == 300
    assert referencia[-1]["remaining_cells"] > 0
    assert con_run.frames == referencia


def test_fin_por_inactividad_igual_que_en_main():
    # Ningún escenario real termina por "sin_avance"; se fuerza dejando a
    # los tractores sin moverse para ejercitar la regla de 15 ticks.
    def atascado():
        modelo = nuevo_modelo()
        for agente in modelo.agents:
            agente.step = lambda: None
        return modelo

    referencia = correr_como_main(atascado(), 2000)
    con_paso = atascado()
    while not con_paso.paso():
        pass
    assert len(referencia) == 15
    assert con_paso.frames == referencia
    fin = con_paso.eventos[-1]
    assert fin["tipo"] == "fin"
    assert fin["detalle"] == {"motivo": "sin_avance"}


def test_paso_despues_de_terminar_no_hace_nada():
    modelo = nuevo_modelo()
    modelo.run(2000)
    assert modelo.terminado
    tick, n_frames, n_eventos = modelo.tick, len(modelo.frames), len(modelo.eventos)
    assert modelo.paso() is True
    assert (modelo.tick, len(modelo.frames), len(modelo.eventos)) == (
        tick, n_frames, n_eventos)


# =========================================================================
# 2. run_simulation sin cambios respecto a main
# =========================================================================
def _casos_referencia():
    datos = json.loads((DATOS / "referencia_simulate.json").read_text(encoding="utf-8"))
    return datos["casos"]


@pytest.mark.parametrize("caso", _casos_referencia(), ids=lambda c: c["nombre"])
def test_run_simulation_igual_a_la_referencia_de_main(caso):
    # Ida y vuelta por JSON: es lo que recibe Unity en POST /simulate
    respuesta = json.loads(json.dumps(agentesPrueba.run_simulation(caso["payload"])))
    assert respuesta == caso["respuesta"]


# =========================================================================
# 3. Pausa de un tractor
# =========================================================================
def test_tractor_pausado_no_se_mueve_ni_siembra_y_los_demas_siguen():
    modelo = modelo_avanzado(5)
    pausado = modelo.agents[1]
    otros = [a for a in modelo.agents if a is not pausado]
    estado_previo = pausado.state
    assert estado_previo not in ("PAUSADO", "TERMINADO")

    assert pausado.pausar("revisión") is True
    assert pausado.state == "PAUSADO"
    assert pausado.motivo_pausa == "revisión"
    assert pausado.estado_previo == estado_previo
    assert pausado.target_pos is None          # libera su celda reclamada

    pos = pausado.pos
    sembradas = pausado.seeds_planted
    combustible = pausado.fuel
    avance_otros = sum(a.seeds_planted for a in otros)
    for _ in range(10):
        modelo.paso()
        assert pausado.pos == pos
        assert pausado.seeds_planted == sembradas
        assert pausado.fuel == combustible
        assert pausado.target_pos is None
        assert pausado.state == "PAUSADO"
    assert sum(a.seeds_planted for a in otros) > avance_otros
    # Los fotogramas también lo muestran pausado
    assert modelo.frames[-1]["agents"][1]["state"] == "PAUSADO"

    assert pausado.reanudar() is True
    assert pausado.state == estado_previo
    assert pausado.estado_previo is None
    assert pausado.motivo_pausa is None


def test_pausar_y_reanudar_rechazan_estados_invalidos():
    modelo = modelo_avanzado(3)
    tractor = modelo.agents[0]
    assert tractor.reanudar() is False                 # no está pausado
    assert tractor.pausar("a") is True
    assert tractor.pausar("b") is False                # ya pausado
    assert tractor.motivo_pausa == "a"

    modelo.run(2000)
    terminado = modelo.agents[2]
    assert terminado.state == "TERMINADO"
    assert terminado.pausar("tarde") is False


def test_reanudar_restaura_recargando():
    # Tanque pequeño: los tractores van al depósito muy seguido
    modelo = nuevo_modelo(costales=0.1)
    for _ in range(500):
        recargando = [a for a in modelo.agents if a.state == "RECARGANDO"]
        if recargando:
            break
        assert not modelo.paso()
    else:
        pytest.fail("ningún tractor llegó a RECARGANDO")
    tractor = recargando[0]
    assert tractor.pausar("revisión en camino")
    modelo.paso()
    assert tractor.reanudar()
    assert tractor.state == "RECARGANDO"


def test_flota_pausada_no_termina_por_inactividad():
    modelo = modelo_avanzado(5)
    for agente in modelo.agents:
        assert agente.pausar("pausa larga")
    restantes = modelo.remaining_to_seed
    for _ in range(60):                         # mucho más que 15 ticks
        assert modelo.paso() is False
    assert modelo.idle_ticks == 0
    assert not modelo.terminado
    assert modelo.remaining_to_seed == restantes

    for agente in modelo.agents:
        assert agente.reanudar()
    modelo.run(5000)
    assert modelo.terminado
    assert modelo.remaining_to_seed == 0


# =========================================================================
# 4. Paro total
# =========================================================================
def test_detener_todo_pausa_a_todos_y_liberar_los_reanuda():
    modelo = modelo_avanzado(5)
    estados_previos = {a.id: a.state for a in modelo.agents}
    posiciones = {a.id: a.pos for a in modelo.agents}

    assert modelo.detener_todo("tormenta") == [0, 1, 2]
    assert modelo.detenido
    assert modelo.motivo_paro == "tormenta"
    assert all(a.state == "PAUSADO" and a.motivo_pausa == "tormenta"
               for a in modelo.agents)

    for _ in range(30):
        assert modelo.paso() is False
    assert {a.id: a.pos for a in modelo.agents} == posiciones

    assert modelo.liberar_paro() == [0, 1, 2]
    assert not modelo.detenido
    assert modelo.motivo_paro is None
    assert {a.id: a.state for a in modelo.agents} == estados_previos
    modelo.run(5000)
    assert modelo.remaining_to_seed == 0


def test_liberar_paro_no_reanuda_una_pausa_individual_previa():
    modelo = modelo_avanzado(5)
    assert modelo.agents[0].pausar("revisión de llanta")
    assert modelo.detener_todo("tormenta") == [1, 2]
    assert modelo.liberar_paro() == [1, 2]
    assert modelo.agents[0].state == "PAUSADO"
    assert modelo.agents[0].motivo_pausa == "revisión de llanta"


def test_dos_paros_seguidos_y_liberar_reanuda_a_todos():
    modelo = modelo_avanzado()
    estados_previos = {a.id: a.state for a in modelo.agents}

    assert modelo.detener_todo("primer paro") == [0, 1, 2]
    # El segundo paro no encuentra tractores por pausar (ya lo están)
    # y cambia el motivo del paro activo.
    assert modelo.detener_todo("segundo paro") == []
    assert all(a.state == "PAUSADO" for a in modelo.agents)

    assert modelo.liberar_paro() == [0, 1, 2]
    assert not modelo.detenido
    assert {a.id: a.state for a in modelo.agents} == estados_previos
    assert all(a.motivo_pausa is None for a in modelo.agents)


# =========================================================================
# 5. Eventos
# =========================================================================
def test_eventos_registran_cambios_de_estado_y_fin():
    modelo = nuevo_modelo(costales=0.3)         # fuerza recargas
    modelo.run(5000)
    cambios = [e for e in modelo.eventos if e["tipo"] == "cambio_estado"]
    assert cambios
    assert {e["detalle"]["a"] for e in cambios} >= {"RECARGANDO", "TERMINADO"}

    # Cada cambio de estado visible en los fotogramas tiene su evento
    esperados = set()
    anterior = {a["id"]: a["state"] for a in modelo.frames[0]["agents"]}
    for frame in modelo.frames[1:]:
        for agente in frame["agents"]:
            if agente["state"] != anterior[agente["id"]]:
                esperados.add((frame["tick"], agente["id"],
                               anterior[agente["id"]], agente["state"]))
            anterior[agente["id"]] = agente["state"]
    registrados = {(e["tick"], e["tractor"], e["detalle"]["de"], e["detalle"]["a"])
                   for e in cambios}
    assert esperados <= registrados

    fines = [e for e in modelo.eventos if e["tipo"] == "fin"]
    assert len(fines) == 1
    assert fines[0]["tick"] == modelo.tick
    assert fines[0]["tractor"] is None
    assert fines[0]["detalle"] == {"motivo": "sembrado_completo"}
    assert modelo.eventos[-1] is fines[0]


def test_eventos_registran_pausas_y_paro_total():
    modelo = modelo_avanzado(4)
    previo = modelo.agents[1].state
    modelo.agents[1].pausar("revisión")
    modelo.paso()
    modelo.agents[1].reanudar()
    modelo.detener_todo("lluvia")
    modelo.liberar_paro()

    propios = [(e["tipo"], e["tractor"]) for e in modelo.eventos
               if e["tipo"] != "cambio_estado"]
    assert propios == [
        ("pausa", 1), ("reanudacion", 1),
        ("pausa", 0), ("pausa", 1), ("pausa", 2), ("paro_total", None),
        ("reanudacion", 0), ("reanudacion", 1), ("reanudacion", 2),
        ("paro_liberado", None),
    ]
    por_tipo = {e["tipo"]: e for e in modelo.eventos}
    assert modelo.eventos[0]["detalle"] == {"motivo": "revisión",
                                            "estado_previo": previo}
    assert por_tipo["paro_total"]["detalle"] == {"motivo": "lluvia",
                                                 "tractores": [0, 1, 2]}
    assert por_tipo["paro_liberado"]["detalle"] == {"motivo": "lluvia",
                                                    "tractores": [0, 1, 2]}
    assert all(e["tick"] in (4, 5) for e in modelo.eventos if e["tipo"] != "cambio_estado")
    # Serializables a JSON (los lee la API)
    json.dumps(modelo.eventos)


def test_estimar_restante():
    modelo = nuevo_modelo()
    vacio = modelo.estimar_restante()
    assert vacio["ticks_restantes_estimados"] is None
    assert vacio["ritmo_celdas_por_tick"] == 0
    assert vacio["supuestos"]

    for _ in range(10):
        modelo.paso()
    est = modelo.estimar_restante(ventana=30)
    assert est["ticks_considerados"] == 10
    assert est["celdas_restantes"] == modelo.remaining_to_seed
    assert est["ritmo_celdas_por_tick"] > 0
    assert est["ticks_restantes_estimados"] >= 1

    modelo.run(5000)
    assert modelo.estimar_restante()["ticks_restantes_estimados"] == 0


# =========================================================================
# 6. SesionVivo
# =========================================================================
def nueva_sesion(tmp_path=None, **kwargs):
    ruta = tmp_path / "bitacora.jsonl" if tmp_path is not None else None
    return sesion.SesionVivo(payload(), bitacora=sesion.Bitacora(ruta), **kwargs)


def test_sesion_valida_ticks_por_segundo():
    for invalido in (0, -1, 51):
        with pytest.raises(ValueError):
            nueva_sesion(ticks_por_segundo=invalido)
    assert nueva_sesion(ticks_por_segundo=50).ticks_por_segundo == 50


def test_sesion_arranca_aplica_comando_en_el_siguiente_tick_y_termina(tmp_path):
    vivo = nueva_sesion(tmp_path, ticks_por_segundo=40)
    assert vivo.estado == "lista"
    vivo.iniciar()
    try:
        assert vivo.estado == "corriendo"
        with pytest.raises(RuntimeError):
            vivo.iniciar()
        esperar(lambda: vivo.estado_flota()["tick"] >= 3)

        r = vivo.enviar_comando(
            {"id": "s1", "accion": "pausar", "tractor": 1, "motivo": "revisión"},
            "operador", token_nombre="prueba",
        )
        assert r["resultado"] == "aceptado"
        assert r["tractor"] == 1
        assert r["latencia_ms"] < 2000
        assert r["t_aplicado"] >= r["t_recibido"]
        aplicado = r["tick_aplicado"]

        esperar(lambda: vivo.estado_flota()["tick"] >= aplicado + 3)
        with vivo.candado:
            frames = [f["agents"][1] for f in vivo.modelo.frames]
        # El fotograma del tick aplicado aún no lo ve; el siguiente sí
        assert frames[aplicado - 1]["state"] != "PAUSADO"
        assert all(f["state"] == "PAUSADO" for f in frames[aplicado:])
        assert len({tuple(f["pos"]) for f in frames[aplicado:]}) == 1

        tractor = vivo.tractor(1)
        assert tractor["estado"] == "PAUSADO"
        assert tractor["motivo_pausa"] == "revisión"
        assert vivo.tractor(99) is None

        r = vivo.enviar_comando(
            {"id": "s2", "accion": "reanudar", "tractor": 1, "confirmacion": True},
            "operador",
        )
        assert r["resultado"] == "aceptado"
        esperar(lambda: vivo.estado == "terminada", limite_s=30)
    finally:
        vivo.cerrar()

    flota = vivo.estado_flota()
    assert flota["estado_sesion"] == "terminada"
    assert flota["celdas_restantes"] == 0
    assert flota["cobertura_pct"] == 100.0
    assert all(t["estado"] == "TERMINADO" for t in flota["tractores"])
    assert any(e["tipo"] == "fin" for e in vivo.eventos())
    assert vivo.estimacion()["ticks_restantes_estimados"] == 0
    json.dumps(flota)
    json.dumps(vivo.mapa())

    # Después de terminar, los comandos se aplican (y rechazan) directo
    r = vivo.enviar_comando(
        {"id": "s3", "accion": "pausar", "tractor": 0, "motivo": "tarde"},
        "operador",
    )
    assert r["codigo"] == "tractor_terminado"

    # Bitácora en disco: una línea por comando y sin tokens
    lineas = (tmp_path / "bitacora.jsonl").read_text(encoding="utf-8").splitlines()
    entradas = [json.loads(linea) for linea in lineas]
    assert [e["id"] for e in entradas] == ["s1", "s2", "s3"]
    assert [e["resultado"] for e in entradas] == ["aceptado", "aceptado", "rechazado"]
    assert entradas[0]["token_nombre"] == "prueba"
    assert set(entradas[0]) == set(sesion.Bitacora.CAMPOS)


def test_sesion_se_detiene_en_max_ticks():
    vivo = nueva_sesion(ticks_por_segundo=50, max_ticks=5)
    vivo.iniciar()
    esperar(lambda: vivo.estado == "terminada")
    vivo.cerrar()
    assert vivo.modelo.tick == 5


def test_sesion_cerrar_detiene_el_hilo():
    vivo = nueva_sesion(ticks_por_segundo=5)
    vivo.iniciar()
    vivo.cerrar()
    assert not vivo.hilo.is_alive()
    assert vivo.estado == "terminada"
    tick = vivo.modelo.tick
    time.sleep(0.3)
    assert vivo.modelo.tick == tick


def test_sesion_lista_aplica_el_comando_directo():
    vivo = nueva_sesion()
    r = vivo.enviar_comando(
        {"id": "d1", "accion": "pausar", "tractor": 0, "motivo": "antes de iniciar"},
        "supervisor",
    )
    assert r["resultado"] == "aceptado"
    assert r["tick_aplicado"] == 0
    assert vivo.modelo.agents[0].state == "PAUSADO"


def test_sesion_rechaza_un_segundo_paro_total():
    vivo = sesion.SesionVivo(payload(), bitacora=sesion.Bitacora(None))

    primero = vivo.enviar_comando(
        {"id": "p1", "accion": "detener_todo", "motivo": "primer paro"},
        "supervisor",
    )
    assert primero["resultado"] == "aceptado"

    segundo = vivo.enviar_comando(
        {"id": "p2", "accion": "detener_todo", "motivo": "segundo paro"},
        "supervisor",
    )
    assert segundo["resultado"] == "rechazado"
    assert segundo["codigo"] == "paro_total_activo"
    assert sesion.CODIGOS_HTTP[segundo["codigo"]] == 409
    assert vivo.modelo.motivo_paro == "primer paro"

    liberado = vivo.enviar_comando(
        {"id": "p3", "accion": "liberar_paro", "confirmacion": True},
        "supervisor",
    )
    assert liberado["tractores_afectados"] == [0, 1, 2]
    assert all(t["estado"] != "PAUSADO"
               for t in vivo.estado_flota()["tractores"])


# =========================================================================
# 7. Servidor HTTP (puerto libre, tokens y bitácora temporales)
# =========================================================================
TOKENS = {
    "supervisor": "tok-supervisor-0123456789",
    "operador": "tok-operador-0123456789",
    "observador": "tok-observador-0123456789",
}


class Cliente:
    def __init__(self, base):
        self.base = base

    def pedir(self, metodo, ruta, rol=None, cuerpo=None, token=None,
              encabezados=None):
        """Devuelve (estado HTTP, JSON, encabezados). No lanza en 4xx/5xx."""
        datos = None
        cabeceras = dict(encabezados or {})
        if token is None and rol is not None:
            token = TOKENS[rol]
        if token is not None:
            cabeceras["Authorization"] = f"Bearer {token}"
        if cuerpo is not None:
            datos = json.dumps(cuerpo).encode("utf-8")
            cabeceras["Content-Type"] = "application/json"
        peticion = urllib.request.Request(self.base + ruta, data=datos,
                                          headers=cabeceras, method=metodo)
        try:
            with urllib.request.urlopen(peticion, timeout=10) as respuesta:
                return (respuesta.status, json.loads(respuesta.read()),
                        respuesta.headers)
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read()), error.headers

    def comando(self, rol, **campos):
        estado, datos, _ = self.pedir("POST", "/comandos", rol, campos)
        return estado, datos


@pytest.fixture
def servidor(tmp_path):
    ruta_tokens = tmp_path / "tokens.json"
    ruta_tokens.write_text(json.dumps({"tokens": [
        {"token": token, "nombre": f"prueba-{rol}", "rol": rol}
        for rol, token in TOKENS.items()
    ]}), encoding="utf-8")
    srv = servidor_vivo.crear_servidor(
        port=0, ruta_tokens=ruta_tokens,
        bitacora=sesion.Bitacora(tmp_path / "bitacora.jsonl"),
    )
    hilo = threading.Thread(target=srv.serve_forever, daemon=True)
    hilo.start()
    host, port = srv.server_address[:2]
    cliente = Cliente(f"http://{host}:{port}")
    cliente.servidor = srv
    cliente.ruta_bitacora = tmp_path / "bitacora.jsonl"
    try:
        yield cliente
    finally:
        srv.shutdown()
        srv.server_close()
        hilo.join(timeout=5)


@pytest.fixture
def con_sesion(servidor):
    """Servidor con una sesión lenta (no termina durante el test)."""
    estado, datos, _ = servidor.pedir("POST", "/sesion", "supervisor", {
        "payload": payload(n=20, n_agentes=3),
        "ticks_por_segundo": 2,
    })
    assert estado == 201, datos
    assert datos["sesion"]["estado_sesion"] == "corriendo"
    return servidor


def es_error(datos, codigo):
    return (datos.get("status") == "error" and datos.get("codigo") == codigo
            and isinstance(datos.get("mensaje"), str))


def test_valores_por_defecto_solo_en_este_equipo():
    assert inspect.signature(servidor_vivo.crear_servidor).parameters[
        "host"].default == "127.0.0.1"
    assert inspect.signature(servidor_vivo.crear_servidor).parameters[
        "port"].default == 5058


def test_cargar_tokens_sin_archivo_explica_como_crearlo(tmp_path):
    with pytest.raises(servidor_vivo.ErrorTokens, match="tokens.ejemplo.json"):
        servidor_vivo.cargar_tokens(tmp_path / "no_existe.json")


def test_salud_y_quien_soy(servidor):
    estado, datos, encabezados = servidor.pedir("GET", "/salud")
    assert (estado, datos) == (200, {"status": "ok"})
    assert encabezados.get("Access-Control-Allow-Origin") is None

    estado, datos, _ = servidor.pedir("GET", "/quien_soy", "operador")
    assert estado == 200
    assert datos == {"nombre": "prueba-operador", "rol": "operador",
                     "permisos": ["consultar", "pausar", "reanudar"]}


@pytest.mark.parametrize("metodo,ruta", [
    ("GET", "/quien_soy"), ("GET", "/estado"), ("POST", "/comandos"),
    ("POST", "/sesion"), ("DELETE", "/sesion"),
])
def test_sin_token_o_token_desconocido_es_401(servidor, metodo, ruta):
    cuerpo = {"id": "x"} if metodo == "POST" else None
    estado, datos, _ = servidor.pedir(metodo, ruta, cuerpo=cuerpo)
    assert estado == 401 and es_error(datos, "sin_token")

    estado, datos, _ = servidor.pedir(metodo, ruta, cuerpo=cuerpo,
                                      token="no-es-un-token")
    assert estado == 401 and es_error(datos, "token_desconocido")

    estado, datos, _ = servidor.pedir(
        metodo, ruta, cuerpo=cuerpo,
        encabezados={"Authorization": TOKENS["supervisor"]},  # sin "Bearer"
    )
    assert estado == 401 and es_error(datos, "sin_token")


def test_sin_sesion_es_404(servidor):
    estado, datos, _ = servidor.pedir("GET", "/estado", "observador")
    assert estado == 404 and es_error(datos, "sin_sesion")
    estado, datos = servidor.comando("operador", id="n1", accion="pausar",
                                     tractor=0, motivo="x")
    assert estado == 404 and datos["codigo"] == "sin_sesion"
    # El rol se valida antes que la sesión
    estado, datos = servidor.comando("observador", id="n2", accion="pausar",
                                     tractor=0, motivo="x")
    assert estado == 403 and datos["codigo"] == "rol_no_autorizado"


def test_solo_el_supervisor_crea_o_cierra_sesiones(servidor):
    for rol in ("observador", "operador"):
        estado, datos, _ = servidor.pedir("POST", "/sesion", rol, {"agentes": 2})
        assert estado == 403 and es_error(datos, "rol_no_autorizado")
        estado, datos, _ = servidor.pedir("DELETE", "/sesion", rol)
        assert estado == 403


def test_lecturas_con_sesion(con_sesion):
    estado, datos, _ = con_sesion.pedir("GET", "/estado", "observador")
    assert estado == 200
    assert {"tick", "estado_sesion", "paro_total", "cobertura_pct",
            "celdas_restantes", "tractores"} <= set(datos)
    assert [t["id"] for t in datos["tractores"]] == [0, 1, 2]
    assert {"id", "estado", "pos", "semilla", "combustible_L", "sembradas",
            "objetivo", "motivo_pausa"} <= set(datos["tractores"][0])

    for ruta in ("/estimacion", "/eventos?desde=0", "/mapa", "/tractores/2",
                 "/bitacora?ultimos=5"):
        estado, datos, _ = con_sesion.pedir("GET", ruta, "observador")
        assert estado == 200, (ruta, datos)

    estado, datos, _ = con_sesion.pedir("GET", "/tractores/abc", "observador")
    assert estado == 400 and es_error(datos, "peticion_invalida")
    estado, datos, _ = con_sesion.pedir("GET", "/no_existe", "observador")
    assert estado == 404 and es_error(datos, "ruta_inexistente")


def test_observador_no_pausa_y_operador_si(con_sesion):
    estado, datos = con_sesion.comando("observador", id="c1", accion="pausar",
                                       tractor=1, motivo="revisión")
    assert estado == 403
    assert datos["resultado"] == "rechazado"
    assert datos["codigo"] == "rol_no_autorizado"
    assert datos["razon"] == "el rol observador no puede pausar tractores"

    estado, datos = con_sesion.comando("operador", id="c2", accion="pausar",
                                       tractor=1, motivo="revisión")
    assert estado == 200
    assert datos["resultado"] == "aceptado"
    assert datos["accion"] == "pausar"
    assert datos["tractor"] == 1
    assert datos["duplicado"] is False
    assert isinstance(datos["tick_aplicado"], int)
    assert datos["latencia_ms"] < 2000

    estado, tractor, _ = con_sesion.pedir("GET", "/tractores/1", "observador")
    assert tractor["estado"] == "PAUSADO"
    assert tractor["motivo_pausa"] == "revisión"

    # Pausar de nuevo el mismo tractor (otro id) -> 409
    estado, datos = con_sesion.comando("operador", id="c3", accion="pausar",
                                       tractor=1, motivo="otra vez")
    assert estado == 409 and datos["codigo"] == "tractor_ya_pausado"


def test_mismo_id_se_aplica_una_sola_vez(con_sesion):
    cuerpo = dict(id="dup-1", accion="pausar", tractor=0, motivo="revisión")
    estado1, primera = con_sesion.comando("operador", **cuerpo)
    estado2, segunda = con_sesion.comando("operador", **cuerpo)
    assert (estado1, estado2) == (200, 200)
    assert primera["duplicado"] is False
    assert segunda["duplicado"] is True
    assert segunda["tick_aplicado"] == primera["tick_aplicado"]

    _, eventos, _ = con_sesion.pedir("GET", "/eventos?desde=0", "observador")
    pausas = [e for e in eventos["eventos"]
              if e["tipo"] == "pausa" and e["tractor"] == 0]
    assert len(pausas) == 1

    # Un rechazo también se guarda: reenviarlo no cambia el resultado
    estado, datos = con_sesion.comando("operador", id="dup-1", accion="reanudar",
                                       tractor=0, confirmacion=True)
    assert estado == 200 and datos["duplicado"] is True
    assert datos["accion"] == "pausar"


def test_reanudar_sin_confirmacion_es_409(con_sesion):
    con_sesion.comando("operador", id="r0", accion="pausar", tractor=2,
                       motivo="revisión")
    for i, extra in enumerate(({}, {"confirmacion": False},
                               {"confirmacion": "true"})):
        estado, datos = con_sesion.comando("operador", id=f"r{i + 1}",
                                           accion="reanudar", tractor=2, **extra)
        assert estado == 409
        assert datos["codigo"] == "falta_confirmacion"

    estado, datos = con_sesion.comando("operador", id="r9", accion="reanudar",
                                       tractor=2, confirmacion=True)
    assert estado == 200 and datos["resultado"] == "aceptado"

    # Reanudar uno que no está pausado -> 409
    estado, datos = con_sesion.comando("operador", id="r10", accion="reanudar",
                                       tractor=2, confirmacion=True)
    assert estado == 409 and datos["codigo"] == "tractor_no_pausado"


def test_paro_total_solo_supervisor_y_bloquea_reanudar(con_sesion):
    estado, datos = con_sesion.comando("operador", id="t1",
                                       accion="detener_todo", motivo="tormenta")
    assert estado == 403 and datos["codigo"] == "rol_no_autorizado"
    estado, datos = con_sesion.comando("observador", id="t2",
                                       accion="detener_todo", motivo="tormenta")
    assert estado == 403

    estado, datos = con_sesion.comando("supervisor", id="t3",
                                       accion="detener_todo", motivo="tormenta")
    assert estado == 200
    assert datos["resultado"] == "aceptado"
    assert datos["tractores_afectados"] == [0, 1, 2]
    _, flota, _ = con_sesion.pedir("GET", "/estado", "observador")
    assert flota["paro_total"] is True
    assert all(t["estado"] == "PAUSADO" for t in flota["tractores"])

    # Ni el operador ni el supervisor reanudan un tractor durante el paro
    for rol, id_cmd in (("operador", "t4"), ("supervisor", "t5")):
        estado, datos = con_sesion.comando(rol, id=id_cmd, accion="reanudar",
                                           tractor=0, confirmacion=True)
        assert estado == 409 and datos["codigo"] == "paro_total_activo"

    # liberar_paro: solo supervisor y con confirmación
    estado, datos = con_sesion.comando("operador", id="t6",
                                       accion="liberar_paro", confirmacion=True)
    assert estado == 403
    estado, datos = con_sesion.comando("supervisor", id="t7",
                                       accion="liberar_paro")
    assert estado == 409 and datos["codigo"] == "falta_confirmacion"
    estado, datos = con_sesion.comando("supervisor", id="t8",
                                       accion="liberar_paro", confirmacion=True)
    assert estado == 200 and datos["tractores_afectados"] == [0, 1, 2]
    estado, datos = con_sesion.comando("supervisor", id="t9",
                                       accion="liberar_paro", confirmacion=True)
    assert estado == 409 and datos["codigo"] == "sin_paro_activo"


def test_tractor_inexistente_es_404(con_sesion):
    estado, datos = con_sesion.comando("operador", id="i1", accion="pausar",
                                       tractor=99, motivo="x")
    assert estado == 404 and datos["codigo"] == "tractor_inexistente"
    estado, datos, _ = con_sesion.pedir("GET", "/tractores/99", "observador")
    assert estado == 404 and es_error(datos, "tractor_inexistente")


@pytest.mark.parametrize("cuerpo", [
    {"accion": "pausar", "tractor": 0, "motivo": "sin id"},
    {"id": "", "accion": "pausar", "tractor": 0, "motivo": "id vacío"},
    {"id": "x" * 65, "accion": "pausar", "tractor": 0, "motivo": "id largo"},
    {"id": "v1", "accion": "explotar"},
    {"id": "v2", "accion": "pausar", "tractor": "1", "motivo": "texto"},
    {"id": "v3", "accion": "pausar", "tractor": True, "motivo": "bool"},
    {"id": "v4", "accion": "pausar", "tractor": 0},
    {"id": "v5", "accion": "pausar", "tractor": 0, "motivo": "   "},
    {"id": "v6", "accion": "detener_todo", "motivo": "x" * 201},
    ["no", "es", "objeto"],
])
def test_comando_mal_formado_es_400(con_sesion, cuerpo):
    estado, datos, _ = con_sesion.pedir("POST", "/comandos", "supervisor", cuerpo)
    assert estado == 400
    assert datos["codigo"] == "peticion_invalida"


def test_cuerpo_vacio_o_json_invalido_es_400(con_sesion):
    estado, datos, _ = con_sesion.pedir("POST", "/comandos", "operador")
    assert estado == 400 and es_error(datos, "peticion_invalida")
    peticion = urllib.request.Request(
        con_sesion.base + "/comandos", data=b"{no es json", method="POST",
        headers={"Authorization": f"Bearer {TOKENS['operador']}"},
    )
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(peticion, timeout=10)
    assert error.value.code == 400


def test_bitacora_registra_todo_sin_tokens(con_sesion):
    con_sesion.comando("observador", id="b1", accion="pausar", tractor=0,
                       motivo="x")
    con_sesion.comando("operador", id="b2", accion="pausar", tractor=0,
                       motivo="x")
    con_sesion.comando("operador", id="b2", accion="pausar", tractor=0,
                       motivo="x")
    con_sesion.comando("operador", id="b3", accion="reanudar", tractor=0)

    _, datos, _ = con_sesion.pedir("GET", "/bitacora?ultimos=10", "observador")
    entradas = datos["entradas"]
    assert [(e["id"], e["resultado"]) for e in entradas] == [
        ("b1", "rechazado"), ("b2", "aceptado"), ("b2", "duplicado"),
        ("b3", "rechazado"),
    ]
    assert entradas[0]["token_nombre"] == "prueba-observador"
    assert entradas[0]["rol"] == "observador"
    assert entradas[3]["codigo"] == "falta_confirmacion"

    texto = con_sesion.ruta_bitacora.read_text(encoding="utf-8")
    assert len(texto.splitlines()) == 4
    assert not any(token in texto for token in TOKENS.values())
    assert not any(token in json.dumps(entradas) for token in TOKENS.values())


def test_crear_sesion_desde_parametros_y_reemplazar(servidor):
    parametros = {"terreno": "plano", "agentes": 2, "estrategia": "zigzag",
                  "costales": 4, "obstaculos": 10, "semilla": 7,
                  "ticks_por_segundo": 2}
    estado, datos, _ = servidor.pedir("POST", "/sesion", "supervisor", parametros)
    assert estado == 201
    assert len(datos["sesion"]["tractores"]) == 2

    # Ya hay una corriendo: sin "reemplazar" -> 409
    estado, datos, _ = servidor.pedir("POST", "/sesion", "supervisor", parametros)
    assert estado == 409 and es_error(datos, "sesion_activa")

    anterior = servidor.servidor.sesion_actual()
    estado, datos, _ = servidor.pedir("POST", "/sesion", "supervisor",
                                      {**parametros, "agentes": 3,
                                       "reemplazar": True})
    assert estado == 201
    assert len(datos["sesion"]["tractores"]) == 3
    assert anterior.estado == "terminada"

    estado, datos, _ = servidor.pedir("POST", "/sesion", "supervisor",
                                      {"ticks_por_segundo": 0})
    assert estado == 400 and es_error(datos, "peticion_invalida")

    estado, datos, _ = servidor.pedir("DELETE", "/sesion", "supervisor")
    assert estado == 200 and datos["status"] == "ok"
    estado, datos, _ = servidor.pedir("DELETE", "/sesion", "supervisor")
    assert estado == 404 and es_error(datos, "sin_sesion")
