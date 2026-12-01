"""Tests de lo que consume Unity de la API en vivo: GET /fotogramas y los
campos ``sesion_id`` y ``terreno`` de GET /estado."""
import json
import threading
import urllib.error
import urllib.request

import pytest

import agentesPrueba
import escenarios
import servidor_vivo
import sesion


TOKEN = "tok-unity-observador-0123456789"


def payload(**kwargs):
    base = dict(terreno="montanoso", n=12, n_agentes=3, obstaculos=5, semilla=2)
    base.update(kwargs)
    return escenarios.construir_payload(**base)


def test_los_fotogramas_en_vivo_son_los_de_simulate():
    datos = payload()
    referencia = agentesPrueba.run_simulation(datos)["frames"]
    vivo = sesion.SesionVivo(datos, bitacora=sesion.Bitacora(None))
    while not vivo.modelo.paso():
        pass

    recibidos = []
    while len(recibidos) < len(referencia):       # como Unity: por lotes
        lote = vivo.fotogramas(len(recibidos) + 1, limite=10)["fotogramas"]
        assert 0 < len(lote) <= 10
        recibidos += lote
    assert json.loads(json.dumps(recibidos)) == json.loads(json.dumps(referencia))
    assert [f["tick"] for f in recibidos] == list(range(1, len(recibidos) + 1))
    # Ponerse al día devuelve vacío, no un error
    assert vivo.fotogramas(len(recibidos) + 1)["fotogramas"] == []
    # desde 0 o negativo equivale a pedir todo
    assert vivo.fotogramas(0)["fotogramas"][0]["tick"] == 1
    assert vivo.fotogramas(-5)["fotogramas"][0]["tick"] == 1


def test_la_pausa_se_ve_en_los_fotogramas():
    vivo = sesion.SesionVivo(payload(), bitacora=sesion.Bitacora(None))
    for _ in range(4):
        vivo.modelo.paso()
    vivo.enviar_comando({"id": "f1", "accion": "pausar", "tractor": 1,
                         "motivo": "revisión"}, "operador")
    for _ in range(3):
        vivo.modelo.paso()
    lote = vivo.fotogramas(4)["fotogramas"]
    estados = [f["agents"][1]["state"] for f in lote]
    assert estados[0] != "PAUSADO" and estados[1:] == ["PAUSADO"] * 3


@pytest.mark.parametrize("terreno", list(escenarios.TERRENOS))
def test_estado_identifica_sesion_y_terreno(terreno):
    a = sesion.SesionVivo(payload(terreno=terreno), bitacora=sesion.Bitacora(None))
    b = sesion.SesionVivo(payload(terreno=terreno), bitacora=sesion.Bitacora(None))
    assert a.estado_flota()["terreno"] == terreno
    assert a.estado_flota()["sesion_id"] == a.fotogramas()["sesion_id"] == a.id
    assert a.id != b.id


def test_dificultad_desconocida_no_tiene_terreno():
    datos = payload()
    datos["difficulty"] = 9
    assert sesion.SesionVivo(datos, bitacora=sesion.Bitacora(None)).terreno() is None


@pytest.fixture
def api(tmp_path):
    ruta = tmp_path / "tokens.json"
    ruta.write_text(json.dumps({"tokens": [
        {"token": TOKEN, "nombre": "unity", "rol": "observador"}]}), encoding="utf-8")
    srv = servidor_vivo.crear_servidor(port=0, ruta_tokens=ruta,
                                       bitacora=sesion.Bitacora(None))
    hilo = threading.Thread(target=srv.serve_forever, daemon=True)
    hilo.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        hilo.join(timeout=5)


def pedir(srv, ruta, token=TOKEN):
    cabeceras = {"Authorization": f"Bearer {token}"} if token else {}
    peticion = urllib.request.Request(
        f"http://127.0.0.1:{srv.server_address[1]}{ruta}", headers=cabeceras)
    try:
        with urllib.request.urlopen(peticion, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_ruta_fotogramas(api):
    assert pedir(api, "/fotogramas", token=None)[0] == 401
    assert pedir(api, "/fotogramas")[1]["codigo"] == "sin_sesion"

    api.sesion = sesion.SesionVivo(payload(), bitacora=api.bitacora)
    for _ in range(6):
        api.sesion.modelo.paso()
    estado, datos = pedir(api, "/fotogramas?desde=5")      # basta observador
    assert estado == 200
    assert [f["tick"] for f in datos["fotogramas"]] == [5, 6]
    assert datos["tick"] == 6 and datos["sesion_id"] == api.sesion.id
    assert pedir(api, "/fotogramas?desde=x")[0] == 400
