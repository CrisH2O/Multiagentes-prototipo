"""Tests del servidor MCP (PLAN-OPENCLAW.md, Fase G, caso 8).

- Con una API simulada: cada herramienta llama a la ruta correcta con el token
  correcto y convierte los errores en ``{"ok": false, ...}`` sin lanzar.
- Contra el servidor_vivo real: los rechazos por rol llegan como datos.
- Con el SDK de MCP instalado (grupo ``openclaw``): se registran exactamente
  las seis herramientas y ninguna de paro total. Si no está, esos tests se
  saltan; el resto no depende del SDK.
"""
import asyncio
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import escenarios
import mcp_agrimas
import servidor_vivo
import sesion


TOKEN = "tok-agente-de-prueba-0123456789"


# ------------------------------------------------------------ API simulada
class ApiFalsa(ThreadingHTTPServer):
    """Registra cada petición y responde lo que diga ``respuestas``.

    ``respuestas`` mapea (método, ruta sin query) a una lista de
    (estado, cuerpo) que se consumen en orden; el último se repite.
    ``cuerpo`` puede ser un dict (se manda como JSON) o bytes crudos.
    """

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), ManejadorFalso)
        self.peticiones = []
        self.respuestas = {}

    def responder(self, metodo, ruta, *respuestas):
        self.respuestas[(metodo, ruta)] = list(respuestas)


class ManejadorFalso(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _atender(self, metodo):
        largo = int(self.headers.get("Content-Length", 0) or 0)
        crudo = self.rfile.read(largo) if largo else b""
        ruta = self.path.split("?", 1)[0]
        self.server.peticiones.append({
            "metodo": metodo,
            "ruta": self.path,
            "auth": self.headers.get("Authorization"),
            "cuerpo": json.loads(crudo) if crudo else None,
        })
        cola = self.server.respuestas.get((metodo, ruta))
        if not cola:
            estado, cuerpo = 404, {"status": "error", "codigo": "ruta_inexistente",
                                   "mensaje": "no configurada"}
        else:
            estado, cuerpo = cola.pop(0) if len(cola) > 1 else cola[0]
        datos = cuerpo if isinstance(cuerpo, bytes) else json.dumps(cuerpo).encode()
        self.send_response(estado)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        self.wfile.write(datos)

    def do_GET(self):
        self._atender("GET")

    def do_POST(self):
        self._atender("POST")


@pytest.fixture
def api():
    srv = ApiFalsa()
    hilo = threading.Thread(target=srv.serve_forever, daemon=True)
    hilo.start()
    host, port = srv.server_address[:2]
    srv.url = f"http://{host}:{port}"
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        hilo.join(timeout=5)


@pytest.fixture
def cliente(api):
    return mcp_agrimas.ClienteAgrimas(api.url, TOKEN)


def ultima(api):
    return api.peticiones[-1]


# ---------------------------------------------------- rutas, token y forma
@pytest.mark.parametrize("herramienta,args,ruta", [
    ("get_fleet_status", (), "/estado"),
    ("get_tractor", (2,), "/tractores/2"),
    ("estimate_completion", (), "/estimacion"),
    ("list_events", (), "/eventos?desde=0"),
    ("list_events", (17,), "/eventos?desde=17"),
])
def test_lecturas_llaman_a_la_ruta_correcta_con_el_token(api, cliente,
                                                         herramienta, args, ruta):
    api.responder("GET", ruta.split("?")[0], (200, {"tick": 42, "dato": "x"}))
    resultado = getattr(cliente, herramienta)(*args)
    assert resultado == {"ok": True, "tick": 42, "dato": "x"}
    assert len(api.peticiones) == 1
    peticion = ultima(api)
    assert (peticion["metodo"], peticion["ruta"]) == ("GET", ruta)
    assert peticion["auth"] == f"Bearer {TOKEN}"
    assert peticion["cuerpo"] is None


def test_request_pause_manda_el_comando_con_id_propio(api, cliente):
    api.responder("POST", "/comandos", (200, {
        "status": "ok", "resultado": "aceptado", "accion": "pausar",
        "tractor": 1, "tick_aplicado": 30, "latencia_ms": 12.5,
        "duplicado": False,
    }))
    resultado = cliente.request_pause(1, "revisión de llanta")
    assert resultado["ok"] is True
    assert resultado["tick_aplicado"] == 30
    assert "status" not in resultado

    peticion = ultima(api)
    assert (peticion["metodo"], peticion["ruta"]) == ("POST", "/comandos")
    assert peticion["auth"] == f"Bearer {TOKEN}"
    cuerpo = peticion["cuerpo"]
    assert {k: v for k, v in cuerpo.items() if k != "id"} == {
        "accion": "pausar", "tractor": 1, "motivo": "revisión de llanta"}
    assert cuerpo["id"].startswith("mcp-") and len(cuerpo["id"]) <= 64

    # Cada llamada genera un id nuevo (no lo decide el LLM)
    cliente.request_pause(1, "otra")
    assert ultima(api)["cuerpo"]["id"] != cuerpo["id"]


@pytest.mark.parametrize("confirmado,enviado", [
    (True, True), (False, False), ("true", False), (1, False),
])
def test_request_resume_solo_confirma_con_true(api, cliente, confirmado, enviado):
    api.responder("POST", "/comandos", (200, {
        "status": "ok", "resultado": "aceptado", "accion": "reanudar",
        "tractor": 0, "tick_aplicado": 5, "duplicado": False,
    }))
    cliente.request_resume(0, confirmado)
    cuerpo = ultima(api)["cuerpo"]
    assert cuerpo["accion"] == "reanudar"
    assert cuerpo["tractor"] == 0
    assert cuerpo["confirmacion"] is enviado
    assert "motivo" not in cuerpo


# --------------------------------------------------------------- errores
def test_error_de_lectura_se_devuelve_como_dato(api, cliente):
    api.responder("GET", "/tractores/9", (404, {
        "status": "error", "codigo": "tractor_inexistente",
        "mensaje": "no existe el tractor 9"}))
    assert cliente.get_tractor(9) == {
        "ok": False, "codigo": "tractor_inexistente",
        "mensaje": "no existe el tractor 9", "estado_http": 404,
    }


@pytest.mark.parametrize("estado,codigo", [
    (403, "rol_no_autorizado"), (409, "falta_confirmacion"),
    (404, "sin_sesion"), (400, "peticion_invalida"),
])
def test_comando_rechazado_se_devuelve_como_dato(api, cliente, estado, codigo):
    api.responder("POST", "/comandos", (estado, {
        "status": "error", "mensaje": "motivo legible", "id": "x",
        "resultado": "rechazado", "codigo": codigo, "razon": "motivo legible",
        "tick": 12, "duplicado": False,
    }))
    resultado = cliente.request_pause(0, "x")
    assert resultado["ok"] is False
    assert resultado["codigo"] == codigo
    assert resultado["mensaje"] == "motivo legible"
    assert resultado["estado_http"] == estado
    assert resultado["tick"] == 12
    assert "status" not in resultado


def test_error_sin_cuerpo_usual_tiene_codigo_y_mensaje(api, cliente):
    api.responder("GET", "/estado", (500, {}))
    resultado = cliente.get_fleet_status()
    assert resultado["ok"] is False
    assert resultado["codigo"] == "error_http"
    assert "500" in resultado["mensaje"]


def test_200_que_no_es_aceptado_no_cuenta_como_ejecutado(api, cliente):
    api.responder("POST", "/comandos", (200, {"status": "ok",
                                              "resultado": "rechazado"}))
    assert cliente.request_pause(0, "x")["ok"] is False


def test_pendiente_reenvia_el_mismo_id_una_vez(api, cliente):
    api.responder(
        "POST", "/comandos",
        (202, {"status": "pendiente", "resultado": "pendiente",
               "codigo": "tiempo_agotado", "razon": "sigue en cola"}),
        (200, {"status": "ok", "resultado": "aceptado", "accion": "pausar",
               "tractor": 0, "tick_aplicado": 8, "duplicado": True}),
    )
    resultado = cliente.request_pause(0, "x")
    assert resultado["ok"] is True
    assert len(api.peticiones) == 2
    assert api.peticiones[0]["cuerpo"] == api.peticiones[1]["cuerpo"]


def test_pendiente_dos_veces_no_es_ok(api, cliente):
    api.responder("POST", "/comandos", (202, {
        "status": "pendiente", "resultado": "pendiente",
        "codigo": "tiempo_agotado", "razon": "sigue en cola"}))
    resultado = cliente.request_pause(0, "x")
    assert resultado["ok"] is False
    assert resultado["codigo"] == "tiempo_agotado"
    assert len(api.peticiones) == 2


def test_respuesta_que_no_es_json(api, cliente):
    api.responder("GET", "/estado", (200, b"<html>no</html>"))
    resultado = cliente.get_fleet_status()
    assert resultado["ok"] is False
    assert resultado["codigo"] == "respuesta_invalida"


def test_api_apagada_no_lanza():
    with socket.socket() as s:            # puerto libre sin nadie escuchando
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cliente = mcp_agrimas.ClienteAgrimas(f"http://127.0.0.1:{port}", TOKEN,
                                         timeout=2)
    for resultado in (cliente.get_fleet_status(), cliente.request_pause(0, "x")):
        assert resultado["ok"] is False
        assert resultado["codigo"] == "api_inalcanzable"
        assert TOKEN not in resultado["mensaje"]


def test_el_token_no_aparece_en_repr():
    cliente = mcp_agrimas.ClienteAgrimas("http://127.0.0.1:5058/", TOKEN)
    assert TOKEN not in repr(cliente)
    assert cliente.url_base == "http://127.0.0.1:5058"
    with pytest.raises(ValueError):
        mcp_agrimas.ClienteAgrimas("http://127.0.0.1:5058", "")


# ------------------------------------------------------ arranque (main)
def test_main_sin_token_falla_sin_escribir_en_stdout(capsys):
    assert mcp_agrimas.main([], entorno={}) == 2
    salida = capsys.readouterr()
    assert salida.out == ""                  # stdout es el canal MCP
    assert "AGRIMAS_TOKEN" in salida.err


def test_main_con_url_invalida_falla(capsys):
    entorno = {"AGRIMAS_TOKEN": TOKEN, "AGRIMAS_API_URL": "ftp://algo"}
    assert mcp_agrimas.main([], entorno=entorno) == 2
    salida = capsys.readouterr()
    assert salida.out == ""
    assert TOKEN not in salida.err


# ------------------------------------- integración con servidor_vivo real
@pytest.fixture
def api_real(tmp_path):
    tokens = {"operador": "tok-mcp-operador-0123456789",
              "observador": "tok-mcp-observador-0123456789",
              "supervisor": "tok-mcp-supervisor-0123456789"}
    ruta = tmp_path / "tokens.json"
    ruta.write_text(json.dumps({"tokens": [
        {"token": t, "nombre": f"mcp-{rol}", "rol": rol}
        for rol, t in tokens.items()]}), encoding="utf-8")
    srv = servidor_vivo.crear_servidor(
        port=0, ruta_tokens=ruta,
        bitacora=sesion.Bitacora(tmp_path / "bitacora.jsonl"))
    hilo = threading.Thread(target=srv.serve_forever, daemon=True)
    hilo.start()
    host, port = srv.server_address[:2]
    url = f"http://{host}:{port}"
    srv.sesion = sesion.SesionVivo(
        escenarios.construir_payload(terreno="plano", n=20, n_agentes=3,
                                     obstaculos=5, semilla=2),
        ticks_por_segundo=2, bitacora=srv.bitacora)
    srv.sesion.iniciar()
    try:
        yield {rol: mcp_agrimas.ClienteAgrimas(url, t) for rol, t in tokens.items()}
    finally:
        srv.shutdown()
        srv.server_close()
        hilo.join(timeout=5)


def test_integracion_roles_llegan_como_datos(api_real):
    observador, operador = api_real["observador"], api_real["operador"]

    flota = observador.get_fleet_status()
    assert flota["ok"] is True
    assert [t["id"] for t in flota["tractores"]] == [0, 1, 2]
    assert observador.estimate_completion()["ok"] is True
    assert observador.list_events(0)["ok"] is True
    assert observador.get_tractor(1)["ok"] is True

    negado = observador.request_pause(1, "intento")
    assert negado == {**negado, "ok": False, "codigo": "rol_no_autorizado",
                      "estado_http": 403}

    pausa = operador.request_pause(1, "revisión")
    assert pausa["ok"] is True and pausa["accion"] == "pausar"
    assert operador.get_tractor(1)["estado"] == "PAUSADO"

    sin_confirmar = operador.request_resume(1, False)
    assert sin_confirmar["ok"] is False
    assert sin_confirmar["codigo"] == "falta_confirmacion"
    assert operador.request_resume(1, True)["ok"] is True

    inexistente = operador.get_tractor(99)
    assert inexistente["ok"] is False
    assert inexistente["codigo"] == "tractor_inexistente"
    assert inexistente["estado_http"] == 404


# ----------------------------------------------- servidor MCP (requiere SDK)
def _servidor_mcp(url):
    pytest.importorskip("mcp")
    return mcp_agrimas.crear_servidor_mcp(mcp_agrimas.ClienteAgrimas(url, TOKEN))


def test_mcp_registra_solo_las_seis_herramientas(api):
    servidor = _servidor_mcp(api.url)
    # Forma serializada (la que ve el cliente MCP): igual en mcp 1.x y 2.x
    herramientas = {
        h.name: h.model_dump(by_alias=True, exclude_none=True)
        for h in asyncio.run(servidor.list_tools())
    }
    assert set(herramientas) == set(mcp_agrimas.HERRAMIENTAS)
    for nombre in herramientas:
        assert not any(p in nombre for p in ("stop", "halt", "detener",
                                             "liberar", "release", "session"))

    for nombre in ("get_fleet_status", "get_tractor", "estimate_completion",
                   "list_events"):
        assert herramientas[nombre]["annotations"]["readOnlyHint"] is True
    for nombre in ("request_pause", "request_resume"):
        assert herramientas[nombre]["annotations"]["readOnlyHint"] is False
    for nombre, herramienta in herramientas.items():
        assert herramienta["description"] == mcp_agrimas.DESCRIPCIONES[nombre]

    pausa = herramientas["request_pause"]["inputSchema"]
    assert set(pausa["required"]) == {"tractor_id", "reason"}
    assert pausa["properties"]["tractor_id"]["type"] == "integer"
    assert "id" not in pausa["properties"]         # el id no lo pone el LLM
    reanudar = herramientas["request_resume"]["inputSchema"]
    assert reanudar["properties"]["confirmed"]["type"] == "boolean"


def test_mcp_call_tool_llega_a_la_api(api):
    servidor = _servidor_mcp(api.url)
    api.responder("POST", "/comandos", (403, {
        "status": "error", "resultado": "rechazado",
        "codigo": "rol_no_autorizado", "mensaje": "el rol observador no puede "
        "pausar tractores", "razon": "el rol observador no puede pausar tractores"}))
    resultado = asyncio.run(servidor.call_tool(
        "request_pause", {"tractor_id": 2, "reason": "prueba"}))
    peticion = ultima(api)
    assert peticion["auth"] == f"Bearer {TOKEN}"
    assert peticion["cuerpo"]["tractor"] == 2
    assert peticion["cuerpo"]["motivo"] == "prueba"
    # El rechazo vuelve como dato (sin excepción) y sin el token
    texto = str(resultado)
    assert "rol_no_autorizado" in texto
    assert TOKEN not in texto
