"""Tests del dashboard de supervisión en vivo (supervision.py, Fase E).

- Funciones de presentación con datos reales de una SesionVivo.
- La app completa con streamlit.testing (AppTest) contra un servidor_vivo
  real: inicio de sesión por token, botones según el rol y comandos.
"""
import json
import sys
import threading
from pathlib import Path

import matplotlib.pyplot as plt
import pytest

import escenarios
import servidor_vivo
import sesion

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
import supervision  # noqa: E402

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest

TOKENS = {
    "supervisor": "tok-dash-supervisor-0123456789",
    "operador": "tok-dash-operador-0123456789",
    "observador": "tok-dash-observador-0123456789",
}


def payload(**kwargs):
    base = dict(terreno="plano", n=20, n_agentes=3, obstaculos=8, semilla=2)
    base.update(kwargs)
    return escenarios.construir_payload(**base)


# ------------------------------------------------------- presentación pura
def test_tabla_y_mapa_con_datos_reales():
    vivo = sesion.SesionVivo(payload(), bitacora=sesion.Bitacora(None))
    for _ in range(6):
        vivo.modelo.paso()
    vivo.modelo.agents[1].pausar("revisión")
    estado = vivo.estado_flota()

    tabla = supervision.tabla_tractores(estado)
    assert list(tabla["Tractor"]) == [0, 1, 2]
    assert tabla.loc[1, "Estado"] == "PAUSADO"
    assert tabla.loc[1, "Motivo de pausa"] == "revisión"
    assert tabla.loc[0, "Posición"].startswith("(")

    figura = supervision.dibujar_mapa_vivo(json.loads(json.dumps(vivo.mapa())))
    etiquetas = figura.axes[0].get_legend_handles_labels()[1]
    assert {"Sembrada", "Obstáculo", "Depósito", "PAUSADO"} <= set(etiquetas)
    plt.close(figura)

    eventos = supervision.tabla_eventos(vivo.eventos())
    assert eventos.iloc[0]["Tipo"] == "pausa"           # el más reciente primero


def test_mapa_sin_sembradas_ni_obstaculos():
    figura = supervision.dibujar_mapa_vivo({
        "tick": 0, "ancho": 5, "alto": 5, "deposito": [0, 0],
        "obstaculos": [], "sembradas": [],
        "tractores": [{"id": 0, "estado": "OTRO", "pos": [0, 0]}],
    })
    plt.close(figura)


def test_resumen_de_comandos():
    tipo, texto = supervision.resumen_comando("pausar", 200, {
        "resultado": "aceptado", "tractor": 1, "tick_aplicado": 40,
        "latencia_ms": 12.34})
    assert tipo == "ok" and "tick 40" in texto and "12.3 ms" in texto

    tipo, texto = supervision.resumen_comando("detener_todo", 403, {
        "resultado": "rechazado", "codigo": "rol_no_autorizado",
        "razon": "el rol operador no puede hacer un paro total"})
    assert tipo == "error" and "HTTP 403" in texto and "rol_no_autorizado" in texto

    tipo, _ = supervision.resumen_comando("pausar", 202, {"resultado": "pendiente"})
    assert tipo == "aviso"
    tipo, texto = supervision.resumen_comando("pausar", None, {
        "codigo": "api_inalcanzable", "mensaje": "sin API"})
    assert tipo == "error" and "Sin conexión" in texto


def test_parametros_de_sesion_son_los_de_unity():
    cuerpo = supervision.parametros_sesion("colinas", 3, "zigzag", 0, 3, 16, 5)
    # El servidor los convierte igual que GET /payload del puerto 5057
    assert servidor_vivo.payload_desde_parametros(cuerpo)["n_agents"] == 3
    assert set(cuerpo) == {"terreno", "agentes", "estrategia", "obstaculos",
                           "semilla", "costales", "ticks_por_segundo"}


def test_texto_estimacion():
    assert supervision.texto_estimacion({"ticks_restantes_estimados": None}) \
        == "sin estimación"
    assert supervision.texto_estimacion({"ticks_restantes_estimados": 7}) == "~7 ticks"


def test_cliente_sin_api_no_lanza():
    estado, datos = supervision.ClienteVivo("http://127.0.0.1:9", "x",
                                            timeout=1).estado()
    assert estado is None and datos["codigo"] == "api_inalcanzable"
    assert "secreto" not in repr(supervision.ClienteVivo("http://h", "secreto-xyz"))


# ------------------------------------------------- app completa (AppTest)
@pytest.fixture
def api(tmp_path):
    ruta = tmp_path / "tokens.json"
    ruta.write_text(json.dumps({"tokens": [
        {"token": t, "nombre": f"dash-{rol}", "rol": rol}
        for rol, t in TOKENS.items()]}), encoding="utf-8")
    srv = servidor_vivo.crear_servidor(
        port=0, ruta_tokens=ruta, bitacora=sesion.Bitacora(tmp_path / "b.jsonl"))
    hilo = threading.Thread(target=srv.serve_forever, daemon=True)
    hilo.start()
    srv.url = "http://127.0.0.1:%d" % srv.server_address[1]
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        hilo.join(timeout=5)


@pytest.fixture
def con_sesion(api):
    api.sesion = sesion.SesionVivo(payload(), ticks_por_segundo=2,
                                   bitacora=api.bitacora)
    api.sesion.iniciar()
    return api


def entrar(api, rol=None, token=None):
    app = AppTest.from_file(str(RAIZ / "supervision.py"), default_timeout=30).run()
    assert not app.exception
    app.sidebar.text_input[0].input(api.url)
    app.sidebar.text_input[1].input(token if token is not None else TOKENS[rol])
    app.sidebar.button[0].click().run()
    assert not app.exception
    return app


def boton(app, etiqueta):
    return next(b for b in app.button if b.label == etiqueta)


def mensajes(app):
    return [m.value for m in list(app.success) + list(app.error) + list(app.warning)]


def test_sin_token_pide_entrar():
    app = AppTest.from_file(str(RAIZ / "supervision.py"), default_timeout=30).run()
    assert not app.exception
    assert any("token" in i.value for i in app.info)
    assert not [b for b in app.button if b.label == "DETENER TODO"]


def test_token_desconocido_no_entra(api):
    app = entrar(api, token="no-es-un-token")
    assert any("401" in e.value for e in app.sidebar.error)
    assert not [b for b in app.button if b.label == "Pausar"]


def test_observador_ve_todo_pero_no_puede_ordenar(con_sesion):
    app = entrar(con_sesion, "observador")
    assert "observador" in app.sidebar.success[0].value
    assert [m.label for m in app.metric] == ["Tick", "Cobertura",
                                             "Celdas restantes", "Estimación"]
    assert len(app.dataframe) >= 3                      # tractores, eventos, bitácora
    for etiqueta in ("Pausar", "Reanudar", "DETENER TODO", "Liberar paro"):
        assert boton(app, etiqueta).disabled
    assert not [b for b in app.button if b.label == "Iniciar sesión nueva"]


def test_operador_pausa_y_reanuda_con_confirmacion(con_sesion):
    app = entrar(con_sesion, "operador")
    assert boton(app, "DETENER TODO").disabled
    app.selectbox[0].select(2)
    app.text_input(key="motivo_pausa").input("revisión de llanta")
    boton(app, "Pausar").click().run()
    assert con_sesion.sesion.tractor(2)["estado"] == "PAUSADO"
    assert any("pausar tractor 2: aceptado" in m for m in mensajes(app))

    boton(app, "Reanudar").click().run()                # sin confirmar
    assert con_sesion.sesion.tractor(2)["estado"] == "PAUSADO"
    assert any("falta_confirmacion" in m for m in mensajes(app))

    app.checkbox(key="confirma_reanudar").check()
    boton(app, "Reanudar").click().run()
    assert con_sesion.sesion.tractor(2)["estado"] != "PAUSADO"


def test_supervisor_inicia_sesion_y_detiene_todo(api):
    app = entrar(api, "supervisor")
    assert any("No hay una sesión activa" in i.value for i in app.info)
    boton(app, "Iniciar sesión nueva").click().run()
    assert not app.exception
    assert api.sesion is not None and api.sesion.estado == "corriendo"
    assert len(api.sesion.modelo.agents) == 3               # valores del menú
    try:
        boton(app, "DETENER TODO").click().run()
        assert api.sesion.modelo.detenido
        assert any("PARO TOTAL ACTIVO" in e.value for e in app.error)

        boton(app, "Liberar paro").click().run()            # sin confirmar
        assert api.sesion.modelo.detenido
        app.checkbox(key="confirma_liberar").check()
        boton(app, "Liberar paro").click().run()
        assert not api.sesion.modelo.detenido

        boton(app, "Cerrar sesión activa").click().run()
        assert api.sesion is None
    finally:
        api.cerrar_sesion()
