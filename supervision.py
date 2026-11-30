"""Dashboard de supervisión en vivo (Streamlit). Separado de dashboard.py.

Ejecutar (con servidor_vivo.py ya corriendo en 127.0.0.1:5058):

    streamlit run supervision.py --server.address 127.0.0.1

(Sin ``--server.address``, Streamlit escucha en todas las interfaces de red.)

Desde un celular, SOLO en la red del laboratorio:

    streamlit run supervision.py --server.address 0.0.0.0

La API en vivo sigue escuchando solo en 127.0.0.1: Streamlit la consulta
desde este mismo equipo, el celular solo habla con Streamlit.

Cada persona entra con su token (config/tokens.json). Los botones que el rol no
puede usar aparecen deshabilitados, pero la validación real la hace la API.
El paro total sale de aquí directo a la API, sin pasar por ningún LLM.
"""
from __future__ import annotations

import inspect
import json
import os
import urllib.error
import urllib.request
import uuid

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402


URL_POR_DEFECTO = os.environ.get("AGRIMAS_API_URL", "http://127.0.0.1:5058")
REFRESCO_S = 1.0
# Botón a todo el ancho sin el parámetro obsoleto use_container_width
BOTON_ANCHO = ({"width": "stretch"} if "width" in inspect.signature(st.button).parameters
               else {"use_container_width": True})
TIMEOUT_S = 5.0

# Mismos parámetros y límites que el menú de Unity (Menu3D.cs)
TERRENOS = {"plano": "Plano", "colinas": "Colinas", "montanoso": "Montañoso"}
ESTRATEGIAS = {"greedy": "Planificador", "zigzag": "Zigzag"}

COLORES_ESTADO = {
    "SEMBRANDO": "#2e7d32",
    "RECARGANDO": "#ef6c00",
    "PAUSADO": "#c62828",
    "TERMINADO": "#757575",
}
COLOR_DESCONOCIDO = "#1565c0"

ETIQUETAS_TRACTOR = {
    "id": "Tractor",
    "estado": "Estado",
    "pos": "Posición",
    "semilla": "Semilla",
    "combustible_L": "Combustible (L)",
    "sembradas": "Sembradas",
    "motivo_pausa": "Motivo de pausa",
}


# ---------------------------------------------------------------------------
# Cliente de la API en vivo
# ---------------------------------------------------------------------------
class ClienteVivo:
    """Llamadas HTTP a servidor_vivo.py. Nunca lanza por errores de red o API.

    Cada método devuelve ``(estado_http, datos)``; si no hubo respuesta,
    ``estado_http`` es None y ``datos`` trae ``codigo`` y ``mensaje``.
    """

    def __init__(self, url_base, token, timeout=TIMEOUT_S):
        self.url_base = url_base.rstrip("/")
        self._token = token
        self.timeout = timeout

    def __repr__(self):
        return f"ClienteVivo({self.url_base!r})"

    def pedir(self, metodo, ruta, cuerpo=None):
        encabezados = {"Accept": "application/json"}
        if self._token:
            encabezados["Authorization"] = f"Bearer {self._token}"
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
            return None, {
                "codigo": "api_inalcanzable",
                "mensaje": (f"No se pudo contactar la API en {self.url_base} "
                            f"({getattr(error, 'reason', error)}). "
                            "¿Está corriendo servidor_vivo.py?"),
            }
        try:
            cuerpo_resp = json.loads(crudo.decode("utf-8")) if crudo else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            cuerpo_resp = None
        if not isinstance(cuerpo_resp, dict):
            return None, {"codigo": "respuesta_invalida",
                          "mensaje": f"La API respondió HTTP {estado} sin JSON válido"}
        return estado, cuerpo_resp

    def quien_soy(self):
        return self.pedir("GET", "/quien_soy")

    def estado(self):
        return self.pedir("GET", "/estado")

    def estimacion(self):
        return self.pedir("GET", "/estimacion")

    def mapa(self):
        return self.pedir("GET", "/mapa")

    def eventos(self, desde=0):
        return self.pedir("GET", f"/eventos?desde={int(desde)}")

    def bitacora(self, ultimos=10):
        return self.pedir("GET", f"/bitacora?ultimos={int(ultimos)}")

    def crear_sesion(self, parametros):
        return self.pedir("POST", "/sesion", parametros)

    def cerrar_sesion(self):
        return self.pedir("DELETE", "/sesion")

    def comando(self, accion, **campos):
        """Envía una orden con un id nuevo (el dashboard nunca reutiliza ids)."""
        cuerpo = {"id": f"dash-{uuid.uuid4().hex}", "accion": accion, **campos}
        return self.pedir("POST", "/comandos", cuerpo)


# ---------------------------------------------------------------------------
# Lógica de presentación (sin Streamlit: se puede probar aparte)
# ---------------------------------------------------------------------------
def puede(permisos, permiso):
    return permiso in (permisos or ())


def mensaje_de_error(estado, datos):
    datos = datos or {}
    texto = datos.get("mensaje") or datos.get("razon") or "error desconocido"
    codigo = datos.get("codigo")
    prefijo = f"HTTP {estado}" if estado else "Sin conexión"
    return f"{prefijo} · {codigo}: {texto}" if codigo else f"{prefijo}: {texto}"


def resumen_comando(accion, estado, datos):
    """Una línea legible con el resultado de una orden y su latencia."""
    datos = datos or {}
    latencia = datos.get("latencia_ms")
    lat = f" · {latencia:.1f} ms" if isinstance(latencia, (int, float)) else ""
    objetivo = f" tractor {datos['tractor']}" if datos.get("tractor") is not None else ""
    if datos.get("resultado") == "aceptado":
        tick = datos.get("tick_aplicado")
        afectados = datos.get("tractores_afectados")
        extra = f" · tractores {afectados}" if afectados is not None else ""
        return ("ok", f"{accion}{objetivo}: aceptado en el tick {tick}{lat}{extra}")
    if datos.get("resultado") == "pendiente":
        return ("aviso", f"{accion}{objetivo}: sigue en cola{lat}. "
                         f"{datos.get('razon', '')}")
    return ("error", f"{accion}{objetivo}: rechazado · {mensaje_de_error(estado, datos)}")


def tabla_tractores(estado):
    filas = []
    for tractor in estado.get("tractores", []):
        fila = {ETIQUETAS_TRACTOR[k]: tractor.get(k) for k in ETIQUETAS_TRACTOR}
        pos = tractor.get("pos")
        fila[ETIQUETAS_TRACTOR["pos"]] = f"({pos[0]}, {pos[1]})" if pos else ""
        fila[ETIQUETAS_TRACTOR["motivo_pausa"]] = tractor.get("motivo_pausa") or ""
        filas.append(fila)
    return pd.DataFrame(filas, columns=list(ETIQUETAS_TRACTOR.values()))


def texto_estimacion(estimacion):
    ticks = (estimacion or {}).get("ticks_restantes_estimados")
    return "sin estimación" if ticks is None else f"~{ticks} ticks"


def tabla_eventos(eventos, ultimos=12):
    filas = [{
        "Tick": e.get("tick"),
        "Tipo": e.get("tipo"),
        "Tractor": "" if e.get("tractor") is None else e.get("tractor"),
        "Detalle": ", ".join(f"{k}={v}" for k, v in (e.get("detalle") or {}).items()),
    } for e in reversed((eventos or [])[-ultimos:])]
    return pd.DataFrame(filas, columns=["Tick", "Tipo", "Tractor", "Detalle"])


def tabla_bitacora(entradas):
    columnas = ["t_recibido", "token_nombre", "rol", "accion", "tractor",
                "resultado", "codigo", "tick_aplicado", "latencia_ms"]
    filas = [{c: e.get(c) for c in columnas} for e in reversed(entradas or [])]
    tabla = pd.DataFrame(filas, columns=columnas)
    if not tabla.empty:
        tabla["t_recibido"] = pd.to_datetime(tabla["t_recibido"], unit="s",
                                             errors="coerce").dt.strftime("%H:%M:%S")
    return tabla.rename(columns={
        "t_recibido": "Hora (UTC)", "token_nombre": "Quién", "rol": "Rol",
        "accion": "Acción", "tractor": "Tractor", "resultado": "Resultado",
        "codigo": "Código", "tick_aplicado": "Tick", "latencia_ms": "Latencia (ms)",
    })


def dibujar_mapa_vivo(mapa):
    """Mapa 2D: obstáculos, celdas sembradas, depósito y tractores por estado."""
    ancho, alto = int(mapa["ancho"]), int(mapa["alto"])
    fig, ax = plt.subplots(figsize=(6.0, 6.0), dpi=110)
    ax.set_facecolor("#f3efe2")

    sembradas = mapa.get("sembradas") or []
    if sembradas:
        xs, ys = zip(*sembradas)
        ax.scatter(xs, ys, marker="s", s=max(4, 3600 / max(ancho, alto) ** 1.4),
                   color="#ffd54f", edgecolor="none", label="Sembrada", zorder=1)
    obstaculos = mapa.get("obstaculos") or []
    if obstaculos:
        xs, ys = zip(*obstaculos)
        ax.scatter(xs, ys, marker="X", s=max(6, 4000 / max(ancho, alto) ** 1.4),
                   color="#37474f", label="Obstáculo", zorder=2)
    deposito = mapa.get("deposito") or [0, 0]
    ax.scatter([deposito[0]], [deposito[1]], marker="s", s=160, facecolor="none",
               edgecolor="#0044cc", linewidth=2.0, label="Depósito", zorder=3)

    vistos = set()
    for tractor in mapa.get("tractores", []):
        estado = tractor.get("estado")
        x, y = tractor["pos"]
        etiqueta = estado if estado not in vistos else None
        vistos.add(estado)
        ax.scatter([x], [y], s=190, color=COLORES_ESTADO.get(estado, COLOR_DESCONOCIDO),
                   edgecolor="black", linewidth=1.1, zorder=5, label=etiqueta)
        ax.annotate(str(tractor["id"]), (x, y), ha="center", va="center",
                    fontsize=7, color="white", fontweight="bold", zorder=6)

    ax.set_xlim(-0.5, ancho - 0.5)
    ax.set_ylim(-0.5, alto - 0.5)
    ax.set_aspect("equal")
    ax.set_xlabel("x (celdas)")
    ax.set_ylabel("y (celdas)")
    ax.set_title(f"Tick {mapa.get('tick', '?')} · datos simulados", fontsize=10)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.1), ncol=4, fontsize=8,
              frameon=False)
    fig.tight_layout()
    return fig


def parametros_sesion(terreno, agentes, estrategia, obstaculos, semilla,
                      costales, ticks_por_segundo):
    """Cuerpo de POST /sesion con los parámetros del menú de Unity."""
    return {
        "terreno": terreno,
        "agentes": int(agentes),
        "estrategia": estrategia,
        "obstaculos": int(obstaculos),
        "semilla": int(semilla),
        "costales": float(costales),
        "ticks_por_segundo": float(ticks_por_segundo),
    }


# ---------------------------------------------------------------------------
# Interfaz
# ---------------------------------------------------------------------------
CSS = """
<style>
.st-key-detener_todo button {
    background-color: #c62828; color: #ffffff; border: 1px solid #8e0000;
    font-weight: 700;
}
.st-key-detener_todo button:hover { background-color: #b71c1c; color: #ffffff; }
.st-key-detener_todo button:disabled { background-color: #e0a0a0; }
</style>
"""


def cliente_actual():
    return ClienteVivo(st.session_state.get("api_url", URL_POR_DEFECTO),
                       st.session_state.get("token", ""))


def anotar_resultado(accion, estado, datos):
    st.session_state.setdefault("resultados", [])
    st.session_state["resultados"].insert(0, resumen_comando(accion, estado, datos))
    del st.session_state["resultados"][8:]


def barra_lateral():
    st.sidebar.header("Acceso")
    identidad = st.session_state.get("identidad")
    if identidad:
        st.sidebar.success(f"{identidad['nombre']} · rol **{identidad['rol']}**")
        st.sidebar.caption("Permisos: " + ", ".join(identidad["permisos"]))
        if st.sidebar.button("Salir"):
            for clave in ("token", "identidad", "resultados"):
                st.session_state.pop(clave, None)
            st.rerun()
        return identidad

    with st.sidebar.form("entrar"):
        url = st.text_input("API en vivo", value=st.session_state.get(
            "api_url", URL_POR_DEFECTO))
        token = st.text_input("Token", type="password")
        entrar = st.form_submit_button("Entrar")
    if entrar:
        estado, datos = ClienteVivo(url, token.strip()).quien_soy()
        if estado == 200:
            st.session_state.update(api_url=url, token=token.strip(), identidad=datos)
            st.rerun()
        st.sidebar.error(mensaje_de_error(estado, datos))
    return None


def panel_estado():
    """Indicadores, mapa, tabla, eventos y bitácora (se refresca solo)."""
    cliente = cliente_actual()
    estado_http, estado = cliente.estado()
    if estado_http == 404 and estado.get("codigo") == "sin_sesion":
        st.info("No hay una sesión activa. El supervisor puede iniciar una abajo.")
        return
    if estado_http != 200:
        st.error(mensaje_de_error(estado_http, estado))
        return
    _, estimacion = cliente.estimacion()

    if estado.get("paro_total"):
        st.error("PARO TOTAL ACTIVO: todos los tractores están detenidos.")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Tick", estado["tick"], help=f"Sesión {estado['estado_sesion']}")
    c2.metric("Cobertura", f"{estado['cobertura_pct']:.1f} %")
    c3.metric("Celdas restantes", estado["celdas_restantes"])
    c4.metric("Estimación", texto_estimacion(estimacion),
              help=(estimacion or {}).get("supuestos"))

    izquierda, derecha = st.columns([3, 2])
    with izquierda:
        estado_mapa, mapa = cliente.mapa()
        if estado_mapa == 200:
            figura = dibujar_mapa_vivo(mapa)
            st.pyplot(figura)
            plt.close(figura)
        else:
            st.warning(mensaje_de_error(estado_mapa, mapa))
    with derecha:
        st.subheader("Tractores")
        st.dataframe(tabla_tractores(estado), hide_index=True)
        st.subheader("Últimos eventos")
        _, eventos = cliente.eventos(max(0, estado["tick"] - 200))
        st.dataframe(tabla_eventos(eventos.get("eventos")), hide_index=True,
                     height=220)

    st.subheader("Bitácora de comandos")
    _, bitacora = cliente.bitacora(10)
    st.dataframe(tabla_bitacora(bitacora.get("entradas")), hide_index=True)


def panel_comandos(identidad):
    permisos = identidad["permisos"]
    cliente = cliente_actual()
    estado_http, estado = cliente.estado()
    ids = [t["id"] for t in estado.get("tractores", [])] if estado_http == 200 else []
    hay_sesion = estado_http == 200

    st.subheader("Comandos")
    for tipo, texto in st.session_state.get("resultados", []):
        {"ok": st.success, "aviso": st.warning}.get(tipo, st.error)(texto)

    col_tractor, col_super = st.columns(2)
    with col_tractor:
        st.markdown("**Un tractor** (operador y supervisor)")
        tractor = st.selectbox("Tractor", ids, disabled=not ids)
        motivo = st.text_input("Motivo de la pausa", max_chars=200, key="motivo_pausa")
        if st.button("Pausar", disabled=not (hay_sesion and puede(permisos, "pausar"))):
            if not motivo.strip():
                anotar_resultado("pausar", None, {"codigo": "peticion_invalida",
                                                  "mensaje": "escribe un motivo"})
            else:
                anotar_resultado("pausar", *cliente.comando(
                    "pausar", tractor=tractor, motivo=motivo.strip()))
            st.rerun()
        confirma = st.checkbox("Confirmo que es seguro reanudar este tractor",
                               key="confirma_reanudar")
        if st.button("Reanudar", disabled=not (hay_sesion and puede(permisos, "reanudar"))):
            anotar_resultado("reanudar", *cliente.comando(
                "reanudar", tractor=tractor, confirmacion=confirma))
            st.rerun()

    with col_super:
        st.markdown("**Toda la flota** (solo supervisor)")
        es_supervisor = puede(permisos, "detener_todo")
        motivo_paro = st.text_input("Motivo del paro", value="paro desde el dashboard",
                                    max_chars=200, disabled=not es_supervisor)
        if st.button("DETENER TODO", key="detener_todo", **BOTON_ANCHO,
                     disabled=not (hay_sesion and es_supervisor)):
            anotar_resultado("detener_todo", *cliente.comando(
                "detener_todo", motivo=motivo_paro.strip() or "paro desde el dashboard"))
            st.rerun()
        confirma_paro = st.checkbox("Confirmo que es seguro liberar el paro",
                                    key="confirma_liberar", disabled=not es_supervisor)
        if st.button("Liberar paro", disabled=not (hay_sesion and es_supervisor)):
            anotar_resultado("liberar_paro", *cliente.comando(
                "liberar_paro", confirmacion=confirma_paro))
            st.rerun()

    if puede(permisos, "sesion"):
        panel_sesion(cliente, hay_sesion and estado.get("estado_sesion") == "corriendo")


def panel_sesion(cliente, corriendo):
    with st.expander("Sesión (supervisor)", expanded=not corriendo):
        with st.form("nueva_sesion"):
            c1, c2, c3 = st.columns(3)
            terreno = c1.selectbox("Terreno", list(TERRENOS), index=1,
                                   format_func=TERRENOS.get)
            estrategia = c2.selectbox("Estrategia", list(ESTRATEGIAS),
                                      format_func=ESTRATEGIAS.get)
            agentes = c3.number_input("Tractores", 1, 4, 3)
            c4, c5, c6, c7 = st.columns(4)
            obstaculos = c4.number_input("Obstáculos", 0, 300, 0)
            semilla = c5.number_input("Semilla", 0, 999, 3)
            costales = c6.number_input("Costales por tanque", 0.5, 64.0, 16.0, 0.5)
            tps = c7.number_input("Ticks por segundo", 0.5, 50.0, 5.0, 0.5)
            reemplazar = st.checkbox("Reemplazar la sesión que está corriendo",
                                     disabled=not corriendo)
            iniciar = st.form_submit_button("Iniciar sesión nueva")
        if iniciar:
            cuerpo = parametros_sesion(terreno, agentes, estrategia, obstaculos,
                                       semilla, costales, tps)
            if reemplazar:
                cuerpo["reemplazar"] = True
            estado, datos = cliente.crear_sesion(cuerpo)
            if estado == 201:
                st.session_state["resultados"] = [("ok", "Sesión nueva iniciada")]
            else:
                st.session_state["resultados"] = [("error", mensaje_de_error(estado, datos))]
            st.rerun()
        if st.button("Cerrar sesión activa", disabled=not corriendo):
            estado, datos = cliente.cerrar_sesion()
            st.session_state["resultados"] = [
                ("ok", f"Sesión cerrada en el tick {datos.get('tick_final')}")
                if estado == 200 else ("error", mensaje_de_error(estado, datos))]
            st.rerun()


def main():
    st.set_page_config(page_title="Supervisión en vivo · AgriMAS", layout="wide")
    st.markdown(CSS, unsafe_allow_html=True)
    st.title("Supervisión en vivo")
    st.caption("Flota de tractores simulada. Las órdenes las valida la API, "
               "no este dashboard.")

    identidad = barra_lateral()
    if not identidad:
        st.info("Entra con tu token en la barra lateral.")
        return

    fragmento = getattr(st, "fragment", None)
    if fragmento is not None:
        fragmento(run_every=REFRESCO_S)(panel_estado)()
    else:  # Streamlit sin st.fragment: refresco manual
        st.button("Actualizar")
        panel_estado()
    st.divider()
    panel_comandos(identidad)


if __name__ == "__main__":
    main()
