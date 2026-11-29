"""Servidor MCP de AgriMAS: puente entre OpenClaw y la API en vivo (5058).

Expone seis herramientas a un agente de lenguaje (OpenClaw). Cada una es una
llamada HTTP a ``servidor_vivo.py`` con el token de ESTE agente: el rol (y por
lo tanto lo que puede hacer) lo decide la API, nunca el modelo de lenguaje.

No hay herramienta de paro total, de liberar el paro ni de crear sesiones:
eso solo se hace desde el dashboard de supervisión (rol supervisor).

Configuración por variables de entorno:
    AGRIMAS_TOKEN    (obligatoria) token del agente, ver config/tokens.json
    AGRIMAS_API_URL  (opcional) por defecto http://127.0.0.1:5058

Uso:
    python mcp_agrimas.py                    # transporte stdio (OpenClaw)
    python mcp_agrimas.py --http --port 8765 # Streamable HTTP en 127.0.0.1

Requiere el SDK oficial de MCP (grupo opcional ``openclaw`` de pyproject.toml):
funciona con ``mcp`` 1.x (``FastMCP``) y 2.x (``MCPServer``).

En modo stdio, la salida estándar es el canal del protocolo: todo mensaje
para personas va a stderr.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from urllib.parse import urlparse


URL_POR_DEFECTO = "http://127.0.0.1:5058"
TIMEOUT_S = 10.0
NOMBRE_SERVIDOR = "agrimas"

INSTRUCCIONES = (
    "Herramientas para supervisar una flota de tractores sembradores SIMULADA "
    "(AgriMAS). Los datos vienen de una simulación, no de tractores reales. "
    "Cita el tick y la herramienta de donde sale cada dato. Una orden solo se "
    "ejecutó si la herramienta devolvió ok: true. Antes de request_resume, pide "
    "confirmación explícita a la persona. Si la API rechaza una orden por rol, "
    "explícalo y no intentes rodearlo. El paro total no está disponible aquí: "
    "se hace desde el dashboard de supervisión."
)


def _es_local(url):
    return urlparse(url).hostname in ("127.0.0.1", "localhost", "::1")


class ClienteAgrimas:
    """Cliente HTTP mínimo de la API en vivo (solo biblioteca estándar).

    Ningún método lanza excepciones por errores de la API o de red: siempre
    devuelve un diccionario con ``ok``. Si ``ok`` es False trae ``codigo`` y
    ``mensaje``, para que el agente lo explique en lugar de fallar.
    """

    def __init__(self, url_base, token, timeout=TIMEOUT_S):
        if not token:
            raise ValueError("Falta el token del agente (AGRIMAS_TOKEN)")
        self.url_base = url_base.rstrip("/")
        self._token = token
        self.timeout = timeout

    def __repr__(self):
        # Nunca mostrar el token
        return f"ClienteAgrimas({self.url_base!r})"

    # ----------------------------------------------------------- transporte
    def _pedir(self, metodo, ruta, cuerpo=None):
        """Hace la petición y devuelve ``(estado_http, datos)``.

        Si no hubo una respuesta JSON utilizable (API apagada, tiempo agotado,
        cuerpo que no es un objeto JSON), ``estado_http`` es None y ``datos``
        ya es el error en el formato de las herramientas.
        """
        encabezados = {"Authorization": f"Bearer {self._token}",
                       "Accept": "application/json"}
        datos = None
        if cuerpo is not None:
            datos = json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")
            encabezados["Content-Type"] = "application/json; charset=utf-8"
        peticion = urllib.request.Request(self.url_base + ruta, data=datos,
                                          headers=encabezados, method=metodo)
        try:
            with urllib.request.urlopen(peticion, timeout=self.timeout) as resp:
                estado, crudo = resp.status, resp.read()
        except urllib.error.HTTPError as error:
            estado, crudo = error.code, error.read()
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            razon = getattr(error, "reason", error)
            return None, {
                "ok": False,
                "codigo": "api_inalcanzable",
                "mensaje": (f"no se pudo contactar la API en vivo en "
                            f"{self.url_base}: {razon}. ¿Está corriendo "
                            "servidor_vivo.py?"),
            }
        try:
            cuerpo_resp = json.loads(crudo.decode("utf-8")) if crudo else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            cuerpo_resp = None
        if not isinstance(cuerpo_resp, dict):
            return None, {
                "ok": False,
                "codigo": "respuesta_invalida",
                "mensaje": f"la API respondió HTTP {estado} con un cuerpo que no "
                           "es un objeto JSON",
                "estado_http": estado,
            }
        return estado, cuerpo_resp

    @staticmethod
    def _error(estado, datos):
        """Convierte una respuesta de error de la API al formato de las herramientas."""
        resultado = {k: v for k, v in datos.items() if k != "status"}
        resultado.update({
            "ok": False,
            "codigo": datos.get("codigo", "error_http"),
            "mensaje": (datos.get("mensaje") or datos.get("razon")
                        or f"la API respondió HTTP {estado}"),
            "estado_http": estado,
        })
        return resultado

    def _consultar(self, ruta):
        estado, datos = self._pedir("GET", ruta)
        if estado is None:
            return datos
        if estado != 200:
            return self._error(estado, datos)
        return {"ok": True, **datos}

    def _comando(self, cuerpo):
        """Envía una orden con un id nuevo y devuelve el resultado confirmado.

        Si la API contesta "pendiente" (no se aplicó en 2 s), se reenvía el
        mismo id una vez: la API es idempotente y devuelve el resultado final
        sin aplicar la orden dos veces.
        """
        cuerpo = {"id": f"mcp-{uuid.uuid4().hex}", **cuerpo}
        estado, datos = self._pedir("POST", "/comandos", cuerpo)
        if estado == 202 and datos.get("resultado") == "pendiente":
            estado, datos = self._pedir("POST", "/comandos", cuerpo)
        if estado is None:
            return datos
        if estado == 200 and datos.get("resultado") == "aceptado":
            resultado = {k: v for k, v in datos.items() if k != "status"}
            return {"ok": True, **resultado}
        return self._error(estado, datos)

    # --------------------------------------------------------- herramientas
    def get_fleet_status(self):
        return self._consultar("/estado")

    def get_tractor(self, tractor_id):
        return self._consultar(f"/tractores/{int(tractor_id)}")

    def estimate_completion(self):
        return self._consultar("/estimacion")

    def list_events(self, since_tick=0):
        return self._consultar(f"/eventos?desde={int(since_tick)}")

    def request_pause(self, tractor_id, reason):
        return self._comando({"accion": "pausar", "tractor": int(tractor_id),
                              "motivo": reason})

    def request_resume(self, tractor_id, confirmed):
        # Solo True cuenta como confirmación; la API rechaza cualquier otra cosa
        return self._comando({"accion": "reanudar", "tractor": int(tractor_id),
                              "confirmacion": confirmed is True})


# ---------------------------------------------------------------- servidor MCP
HERRAMIENTAS = (
    "get_fleet_status", "get_tractor", "estimate_completion",
    "list_events", "request_pause", "request_resume",
)

DESCRIPCIONES = {
    "get_fleet_status": (
        "Estado actual de toda la flota (datos SIMULADOS). Devuelve el tick, "
        "estado de la sesión, si hay paro total, cobertura sembrada en %, "
        "celdas restantes y, por tractor: id, estado (SEMBRANDO, RECARGANDO, "
        "PAUSADO, TERMINADO), posición, semilla, combustible en litros, celdas "
        "sembradas, objetivo y motivo de pausa. Solo lectura."
    ),
    "get_tractor": (
        "Detalle de un tractor por su id entero (datos SIMULADOS): estado, "
        "estado previo a una pausa, posición, semilla y combustible actuales y "
        "máximos, combustible usado, pasos y depósito. Si el id no existe "
        "devuelve ok: false con codigo tractor_inexistente. Solo lectura."
    ),
    "estimate_completion": (
        "Estimación de cuántos ticks faltan para terminar la siembra (datos "
        "SIMULADOS): celdas restantes, ritmo reciente en celdas por tick, "
        "ticks restantes estimados (null si el ritmo es 0) y un texto "
        "'supuestos' que explica el cálculo; menciónalo al responder. "
        "Solo lectura."
    ),
    "list_events": (
        "Eventos de la simulación desde el tick indicado (incluido): cambios "
        "de estado de los tractores, pausas, reanudaciones, paros totales y "
        "fin. Cada evento trae tick, tipo, tractor (o null) y detalle. "
        "Solo lectura."
    ),
    "request_pause": (
        "Solicita pausar un tractor de la simulación. 'reason' es obligatorio: "
        "el motivo de la pausa en texto breve. La API valida el rol y el estado "
        "del tractor: la pausa solo se aplicó si la respuesta trae ok: true "
        "(con tick_aplicado y latencia_ms). Si ok es false, explica 'mensaje' a "
        "la persona; no reintentes por otro camino."
    ),
    "request_resume": (
        "Solicita reanudar un tractor pausado. Antes de llamarla, pide a la "
        "persona confirmación explícita y pasa confirmed=true solo si la dio; "
        "sin ella la API rechaza la orden. Durante un paro total no se puede "
        "reanudar (lo libera el supervisor desde el dashboard). Solo se aplicó "
        "si la respuesta trae ok: true."
    ),
}


def _clase_servidor():
    """Devuelve (clase, versión mayor) del SDK de MCP instalado."""
    try:
        from mcp.server.mcpserver import MCPServer      # mcp 2.x
        return MCPServer, 2
    except ImportError:
        pass
    try:
        from mcp.server.fastmcp import FastMCP          # mcp 1.x
        return FastMCP, 1
    except ImportError as error:
        raise ImportError(
            "Falta el SDK de MCP. Instálalo con el grupo opcional:\n"
            "    uv sync --group openclaw\n"
            "o bien:  pip install \"mcp>=1.0\""
        ) from error


def crear_servidor_mcp(cliente, host="127.0.0.1", port=8765):
    """Crea el servidor MCP con las seis herramientas ligadas a ``cliente``.

    ``host`` y ``port`` solo se usan con el transporte Streamable HTTP.
    """
    from mcp.types import ToolAnnotations

    clase, version = _clase_servidor()
    if version == 1:
        servidor = clase(NOMBRE_SERVIDOR, instructions=INSTRUCCIONES,
                         host=host, port=port)
    else:
        servidor = clase(NOMBRE_SERVIDOR, instructions=INSTRUCCIONES)
    servidor.agrimas_http = {"host": host, "port": port}
    servidor.agrimas_version_sdk = version

    lectura = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                              openWorldHint=False)
    orden = ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                            idempotentHint=False, openWorldHint=False)

    def herramienta(anotaciones):
        def registrar(funcion):
            return servidor.tool(name=funcion.__name__,
                                 description=DESCRIPCIONES[funcion.__name__],
                                 annotations=anotaciones)(funcion)
        return registrar

    @herramienta(lectura)
    def get_fleet_status() -> dict:
        return cliente.get_fleet_status()

    @herramienta(lectura)
    def get_tractor(tractor_id: int) -> dict:
        return cliente.get_tractor(tractor_id)

    @herramienta(lectura)
    def estimate_completion() -> dict:
        return cliente.estimate_completion()

    @herramienta(lectura)
    def list_events(since_tick: int = 0) -> dict:
        return cliente.list_events(since_tick)

    @herramienta(orden)
    def request_pause(tractor_id: int, reason: str) -> dict:
        return cliente.request_pause(tractor_id, reason)

    @herramienta(orden)
    def request_resume(tractor_id: int, confirmed: bool = False) -> dict:
        return cliente.request_resume(tractor_id, confirmed)

    return servidor


def ejecutar(servidor, http=False):
    if not http:
        servidor.run("stdio")
    elif servidor.agrimas_version_sdk == 1:
        servidor.run("streamable-http")
    else:
        servidor.run("streamable-http", **servidor.agrimas_http)


def main(argv=None, entorno=None):
    entorno = os.environ if entorno is None else entorno
    parser = argparse.ArgumentParser(
        description="Servidor MCP de AgriMAS (puente OpenClaw -> API en vivo)")
    parser.add_argument("--http", action="store_true",
                        help="usar Streamable HTTP en lugar de stdio")
    parser.add_argument("--host", default="127.0.0.1",
                        help="interfaz para --http (por defecto solo este equipo)")
    parser.add_argument("--port", type=int, default=8765,
                        help="puerto para --http")
    args = parser.parse_args(argv)

    token = entorno.get("AGRIMAS_TOKEN", "").strip()
    url = entorno.get("AGRIMAS_API_URL", "").strip() or URL_POR_DEFECTO
    if not token:
        print("Falta la variable de entorno AGRIMAS_TOKEN (el token de este "
              "agente en Agentes/config/tokens.json).", file=sys.stderr)
        return 2
    if urlparse(url).scheme not in ("http", "https") or not urlparse(url).hostname:
        print(f"AGRIMAS_API_URL inválida: {url!r} (ejemplo: {URL_POR_DEFECTO})",
              file=sys.stderr)
        return 2
    if not _es_local(url) and urlparse(url).scheme != "https":
        print(f"AVISO: {url} no es local y no usa https: el token viajará sin "
              "cifrar por la red.", file=sys.stderr)
    if args.http and args.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"AVISO: el servidor MCP escuchará en {args.host}; quedará visible "
              "en la red sin autenticación propia.", file=sys.stderr)

    try:
        servidor = crear_servidor_mcp(ClienteAgrimas(url, token),
                                      host=args.host, port=args.port)
    except ImportError as error:
        print(error, file=sys.stderr)
        return 1
    print(f"Servidor MCP '{NOMBRE_SERVIDOR}' -> {url} "
          f"({'Streamable HTTP' if args.http else 'stdio'})", file=sys.stderr)
    ejecutar(servidor, http=args.http)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
