"""API HTTP de supervisión en vivo (puerto 5058).

Separada del servidor de Unity (agentesPrueba.py, puerto 5057), que no cambia.
Cada petición se identifica con ``Authorization: Bearer <token>``; el token
determina el rol (observador, operador o supervisor) y el rol, los permisos.
La validación de las órdenes vive aquí y en sesion.py, nunca en el LLM.

Uso:
    python servidor_vivo.py                       # 127.0.0.1:5058
    python servidor_vivo.py --port 5060 --tokens config/tokens.json

Los tokens se leen de ``config/tokens.json`` (ignorado por git). Para crearlo,
copiar ``config/tokens.ejemplo.json`` y cambiar los valores de ``token``.
"""
from __future__ import annotations

import argparse
import hmac
import json
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import escenarios
import sesion as sesion_mod


AQUI = Path(__file__).resolve().parent
RUTA_TOKENS = AQUI / "config" / "tokens.json"
RUTA_TOKENS_EJEMPLO = AQUI / "config" / "tokens.ejemplo.json"
MAX_CUERPO_BYTES = 5 * 1024 * 1024
MAX_BITACORA = 500


class ErrorTokens(Exception):
    """El archivo de tokens no existe o tiene un formato inválido."""


def cargar_tokens(ruta=RUTA_TOKENS):
    """Lee el archivo de tokens y devuelve ``{token: {"nombre", "rol"}}``."""
    ruta = Path(ruta)
    if not ruta.exists():
        raise ErrorTokens(
            f"No existe {ruta}.\n"
            f"Créalo a partir de la plantilla:\n"
            f"    copiar {RUTA_TOKENS_EJEMPLO.name} -> {ruta.name} (en {ruta.parent})\n"
            "y reemplaza cada \"token\" por un valor largo y aleatorio, por ejemplo:\n"
            "    python -c \"import secrets; print(secrets.token_urlsafe(32))\"\n"
            "El archivo tokens.json está en .gitignore: no lo subas al repositorio."
        )
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        entradas = datos["tokens"]
        if not isinstance(entradas, list) or not entradas:
            raise ValueError("'tokens' debe ser una lista no vacía")
    except (ValueError, KeyError, TypeError) as error:
        raise ErrorTokens(f"Formato inválido en {ruta}: {error}") from error

    tokens = {}
    for i, entrada in enumerate(entradas):
        if not isinstance(entrada, dict):
            raise ErrorTokens(f"La entrada {i} de {ruta} no es un objeto")
        token = entrada.get("token")
        nombre = entrada.get("nombre")
        rol = entrada.get("rol")
        if not isinstance(token, str) or not token:
            raise ErrorTokens(f"La entrada {i} de {ruta} no tiene 'token'")
        if not isinstance(nombre, str) or not nombre:
            raise ErrorTokens(f"La entrada {i} de {ruta} no tiene 'nombre'")
        if rol not in sesion_mod.ROLES:
            raise ErrorTokens(
                f"Rol inválido {rol!r} en la entrada {i} de {ruta}; "
                f"usa uno de: {', '.join(sesion_mod.ROLES)}"
            )
        if token in tokens:
            raise ErrorTokens(f"Token repetido en {ruta} (entrada {i})")
        tokens[token] = {"nombre": nombre, "rol": rol}
    return tokens


def advertencias_tokens(tokens):
    avisos = []
    for token, identidad in tokens.items():
        if token.startswith("CAMBIAR"):
            avisos.append(f"El token de '{identidad['nombre']}' es el de la "
                          "plantilla: cámbialo antes de usar el servidor.")
        elif len(token) < 16:
            avisos.append(f"El token de '{identidad['nombre']}' es corto "
                          "(menos de 16 caracteres).")
    return avisos


def payload_desde_parametros(datos):
    """Mismos parámetros y valores por defecto que ``GET /payload`` (5057)."""
    return escenarios.construir_payload(
        terreno=str(datos.get("terreno", "colinas")),
        n=40,
        n_agentes=int(datos.get("agentes", 3)),
        obstaculos=int(datos.get("obstaculos", 140)),
        semilla=int(datos.get("semilla", 3)),
        costales=float(datos.get("costales", 16)),
        estrategia=str(datos.get("estrategia", "greedy")),
        steps=6000,
        lado_celda_m=25.0,
    )


class ServidorVivo(ThreadingHTTPServer):
    """Servidor HTTP con su propio estado: tokens, bitácora y sesión activa."""

    daemon_threads = True

    def __init__(self, direccion, tokens, bitacora=None):
        super().__init__(direccion, ManejadorVivo)
        self.tokens = tokens
        self.bitacora = (bitacora if bitacora is not None
                         else sesion_mod.Bitacora())
        self.sesion = None                  # una sola sesión activa a la vez
        self.candado_sesion = threading.Lock()

    def identificar(self, token):
        """Compara en tiempo constante y devuelve la identidad o ``None``."""
        encontrada = None
        for conocido, identidad in self.tokens.items():
            if hmac.compare_digest(conocido.encode("utf-8"), token.encode("utf-8")):
                encontrada = identidad
        return encontrada

    def sesion_actual(self):
        with self.candado_sesion:
            return self.sesion

    def cerrar_sesion(self):
        with self.candado_sesion:
            anterior, self.sesion = self.sesion, None
        if anterior is not None:
            anterior.cerrar()
        return anterior

    def server_close(self):
        self.cerrar_sesion()
        super().server_close()


class ManejadorVivo(BaseHTTPRequestHandler):
    server_version = "AgriMASVivo/1.0"
    identidad = None

    # ------------------------------------------------------------ respuestas
    def respond(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def error(self, status, codigo, mensaje):
        self.respond(status, {"status": "error", "codigo": codigo,
                              "mensaje": mensaje})

    def handle_one_request(self):
        """Nunca cerrar la conexión sin respuesta: si el handler falla,
        se devuelve un 500 con el mensaje en vez de una respuesta vacía."""
        try:
            super().handle_one_request()
        except Exception as error:
            traceback.print_exc()
            try:
                self.error(500, "error_interno", f"{type(error).__name__}: {error}")
            except Exception:
                pass

    def log_message(self, format_string, *args):
        # Solo la línea de la petición y quién la hizo; nunca los encabezados
        # (ahí viaja el token).
        quien = (f"{self.identidad['nombre']}/{self.identidad['rol']}"
                 if self.identidad else "anonimo")
        print(f"[{self.log_date_time_string()}] {self.address_string()} "
              f"{quien} {format_string % args}")

    # -------------------------------------------------------------- utilidades
    def autenticar(self, permiso=None):
        """Devuelve la identidad o responde 401/403 y devuelve ``None``."""
        encabezado = self.headers.get("Authorization", "")
        partes = encabezado.split(None, 1)
        if len(partes) != 2 or partes[0].lower() != "bearer" or not partes[1].strip():
            self.error(401, "sin_token",
                       "falta el encabezado 'Authorization: Bearer <token>'")
            return None
        identidad = self.server.identificar(partes[1].strip())
        if identidad is None:
            self.error(401, "token_desconocido", "token desconocido")
            return None
        self.identidad = identidad
        if permiso is not None and not sesion_mod.tiene_permiso(identidad["rol"], permiso):
            self.error(403, "rol_no_autorizado",
                       f"el rol {identidad['rol']} no tiene el permiso '{permiso}'")
            return None
        return identidad

    def leer_json(self):
        """Lee el cuerpo como JSON. Devuelve (datos, None) o (None, mensaje)."""
        try:
            largo = int(self.headers.get("Content-Length", 0))
        except ValueError:
            return None, "Content-Length inválido"
        if largo <= 0:
            return None, "el cuerpo está vacío"
        if largo > MAX_CUERPO_BYTES:
            return None, f"el cuerpo excede {MAX_CUERPO_BYTES} bytes"
        try:
            return json.loads(self.rfile.read(largo).decode("utf-8")), None
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            return None, f"JSON inválido: {error}"

    def sesion_o_404(self):
        sesion = self.server.sesion_actual()
        if sesion is None:
            self.error(404, "sin_sesion", "no hay una sesión activa")
        return sesion

    @staticmethod
    def entero(texto, defecto):
        if texto is None:
            return defecto
        return int(texto)

    # ------------------------------------------------------------------- GET
    def do_GET(self):
        ruta = urlparse(self.path)
        consulta = parse_qs(ruta.query)
        partes = [p for p in ruta.path.split("/") if p]

        if ruta.path == "/salud":
            self.respond(200, {"status": "ok"})
            return

        if ruta.path == "/quien_soy":
            identidad = self.autenticar()
            if identidad:
                self.respond(200, {
                    "nombre": identidad["nombre"],
                    "rol": identidad["rol"],
                    "permisos": list(sesion_mod.PERMISOS[identidad["rol"]]),
                })
            return

        rutas_lectura = ("/estado", "/estimacion", "/eventos", "/bitacora", "/mapa",
                         "/fotogramas")
        if ruta.path not in rutas_lectura and not (
            len(partes) == 2 and partes[0] == "tractores"
        ):
            self.error(404, "ruta_inexistente", f"ruta desconocida: {ruta.path}")
            return
        if not self.autenticar("consultar"):
            return

        try:
            desde = self.entero(consulta.get("desde", [None])[0], 0)
            ultimos = self.entero(consulta.get("ultimos", [None])[0], 20)
        except ValueError:
            self.error(400, "peticion_invalida",
                       "'desde' y 'ultimos' deben ser enteros")
            return

        if ruta.path == "/bitacora":
            ultimos = max(0, min(ultimos, MAX_BITACORA))
            self.respond(200, {"entradas": self.server.bitacora.ultimas(ultimos)})
            return

        sesion = self.sesion_o_404()
        if sesion is None:
            return

        if ruta.path == "/estado":
            self.respond(200, sesion.estado_flota())
        elif ruta.path == "/estimacion":
            self.respond(200, sesion.estimacion())
        elif ruta.path == "/eventos":
            self.respond(200, {"desde": desde, "eventos": sesion.eventos(desde)})
        elif ruta.path == "/fotogramas":
            self.respond(200, sesion.fotogramas(desde))
        elif ruta.path == "/mapa":
            self.respond(200, sesion.mapa())
        else:  # /tractores/{id}
            try:
                tractor_id = int(partes[1])
            except ValueError:
                self.error(400, "peticion_invalida",
                           "el id del tractor debe ser un entero")
                return
            datos = sesion.tractor(tractor_id)
            if datos is None:
                self.error(404, "tractor_inexistente",
                           f"no existe el tractor {tractor_id}")
            else:
                self.respond(200, datos)

    # ------------------------------------------------------------------ POST
    def do_POST(self):
        ruta = urlparse(self.path).path
        if ruta == "/sesion":
            self.crear_sesion()
        elif ruta == "/comandos":
            self.recibir_comando()
        else:
            self.error(404, "ruta_inexistente", f"ruta desconocida: {ruta}")

    def crear_sesion(self):
        if not self.autenticar("sesion"):
            return
        datos, problema = self.leer_json()
        if problema:
            self.error(400, "peticion_invalida", problema)
            return
        if not isinstance(datos, dict):
            self.error(400, "peticion_invalida", "el cuerpo debe ser un objeto JSON")
            return
        try:
            if "payload" in datos:
                payload = datos["payload"]
                if not isinstance(payload, dict):
                    raise ValueError("'payload' debe ser un objeto")
            else:
                payload = payload_desde_parametros(datos)
            nueva = sesion_mod.SesionVivo(
                payload,
                ticks_por_segundo=datos.get("ticks_por_segundo", 5.0),
                max_ticks=datos.get("max_ticks"),
                bitacora=self.server.bitacora,
            )
        except (ValueError, KeyError, TypeError, IndexError) as error:
            self.error(400, "peticion_invalida", f"parámetros inválidos: {error}")
            return

        with self.server.candado_sesion:
            actual = self.server.sesion
            if (actual is not None and actual.estado == "corriendo"
                    and datos.get("reemplazar") is not True):
                self.error(409, "sesion_activa",
                           "ya hay una sesión corriendo; ciérrala con "
                           "DELETE /sesion o envía \"reemplazar\": true")
                return
            self.server.sesion = nueva
        if actual is not None:
            actual.cerrar()
        nueva.iniciar()
        self.respond(201, {"status": "ok", "sesion": nueva.estado_flota()})

    def recibir_comando(self):
        identidad = self.autenticar()
        if not identidad:
            return
        bitacora = self.server.bitacora
        datos, problema = self.leer_json()
        if problema:
            bitacora.agregar(token_nombre=identidad["nombre"],
                             rol=identidad["rol"], resultado="rechazado",
                             codigo="peticion_invalida", razon=problema)
            self.error(400, "peticion_invalida", problema)
            return

        sesion = self.server.sesion_actual()
        if sesion is None:
            resultado = sesion_mod.registrar_rechazo_sin_sesion(
                bitacora, datos, identidad["rol"], identidad["nombre"]
            )
        else:
            resultado = sesion.enviar_comando(datos, identidad["rol"],
                                              identidad["nombre"])

        if resultado["resultado"] == "aceptado":
            self.respond(200, {"status": "ok", **resultado})
            return
        codigo = resultado.get("codigo", "peticion_invalida")
        status = sesion_mod.CODIGOS_HTTP.get(codigo, 409)
        estado = "pendiente" if resultado["resultado"] == "pendiente" else "error"
        self.respond(status, {"status": estado, "mensaje": resultado.get("razon"),
                              **resultado})

    # ---------------------------------------------------------------- DELETE
    def do_DELETE(self):
        ruta = urlparse(self.path).path
        if ruta != "/sesion":
            self.error(404, "ruta_inexistente", f"ruta desconocida: {ruta}")
            return
        if not self.autenticar("sesion"):
            return
        anterior = self.server.cerrar_sesion()
        if anterior is None:
            self.error(404, "sin_sesion", "no hay una sesión activa")
            return
        self.respond(200, {"status": "ok", "tick_final": anterior.modelo.tick,
                           "mensaje": "sesión cerrada"})


def crear_servidor(host="127.0.0.1", port=5058, ruta_tokens=RUTA_TOKENS,
                   bitacora=None):
    """Crea el servidor sin arrancarlo (útil para pruebas: ``port=0``)."""
    tokens = cargar_tokens(ruta_tokens)
    return ServidorVivo((host, port), tokens, bitacora)


def main(argv=None):
    parser = argparse.ArgumentParser(description="API de supervisión en vivo (AgriMAS)")
    parser.add_argument("--host", default="127.0.0.1",
                        help="interfaz de escucha (por defecto solo este equipo)")
    parser.add_argument("--port", type=int, default=5058)
    parser.add_argument("--tokens", default=str(RUTA_TOKENS),
                        help="archivo JSON con los tokens y roles")
    args = parser.parse_args(argv)

    try:
        tokens = cargar_tokens(args.tokens)
    except ErrorTokens as error:
        print(f"No se pudo arrancar el servidor en vivo:\n{error}")
        raise SystemExit(1)
    for aviso in advertencias_tokens(tokens):
        print(f"AVISO: {aviso}")
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"AVISO: escuchando en {args.host}; la API quedará visible en la red. "
              "Úsalo solo en una red de confianza.")

    try:
        servidor = ServidorVivo((args.host, args.port), tokens)
    except OSError as error:
        print(f"No se pudo abrir {args.host}:{args.port} -> {error}")
        print("El puerto puede estar ocupado por otra instancia. Ciérrala y reintenta.")
        raise SystemExit(1)

    print(f"API en vivo activa en http://{args.host}:{args.port} "
          f"({len(tokens)} tokens cargados)")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        servidor.server_close()


if __name__ == "__main__":
    main()
