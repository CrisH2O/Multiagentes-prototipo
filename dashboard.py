"""Dashboard del simulador agrícola multiagente (Streamlit).

Ejecutar con:

    streamlit run dashboard.py

Lee los resultados de ``experimentos.py`` en dos escalas (ver
``unidades.ESCALAS``):

* 3 ha: ``resultados/experimentos.csv`` y ``resultados/runs/``.
* 100 ha: ``resultados/experimentos_100ha.csv`` y ``resultados/runs_100ha/``
  (``python experimentos.py --escala 100ha``).

Pestañas:

* Métricas destacadas: el modelo propuesto (BA* + K-Means) frente a la ruta
  base en zigzag, la curva de cobertura, las trayectorias y el tamaño de flota
  con costo fijo por tractor.
* Comparación de métricas entre variantes de cada bloque experimental.
* Reproducción del mapa 2D de una corrida concreta.
* Distribuciones por repetición y tabla de datos crudos descargable.

El costo fijo por tractor es un supuesto ajustable en la barra lateral: se suma
aquí, sin tocar el modelo ni el CSV, para que los resultados sigan siendo
reproducibles. Se puede cobrar una vez por tractor o por jornada iniciada.
"""
from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

RAIZ = Path(__file__).resolve().parent
RESULTADOS = RAIZ / "resultados"
sys.path.insert(0, str(RAIZ / "Agentes"))

import paleta as P  # noqa: E402
import unidades  # noqa: E402

plt.rcParams.update(P.estilo_matplotlib())

CMAP_TERRENO = LinearSegmentedColormap.from_list("tierra", P.TIERRA)

METRICAS = {
    "costo_ha_sembrada": "Costo por hectárea sembrada (MXN/ha)",
    "costo_operativo": "Costo operativo: diésel + salarios (MXN)",
    "costo_ha_con_fijo": "Costo por ha sembrada con costo fijo (MXN/ha)",
    "tiempo": "Tiempo de siembra",
    "jornadas": "Jornadas de 8 h por tractor",
    "costo_total": "Costo total (MXN)",
    "costo_ha": "Costo por hectárea del lote (MXN/ha)",
    "combustible_ha": "Combustible por hectárea (L/ha)",
    "combustible_l": "Combustible (L)",
    "colisiones": "Colisiones entre tractores",
    "ratio_repeticion": "Fracción de pasos repetidos",
    "ticks": "Ticks",
    "pasos": "Pasos totales",
    "cobertura": "Cobertura del terreno",
}

PREGUNTAS = {
    "terreno": "¿Cuánto encarece el relieve la misma tarea?",
    "flota": "¿Cuántos tractores conviene mandar antes de que se estorben?",
    "obstaculos": "¿Cuánto degrada un terreno más fragmentado el recorrido?",
    "costales": "¿Cuánto cuesta reabastecerse muchas veces?",
    "estrategia": "¿Qué estrategia de cobertura conviene: planificador, serpiente o BA* con clusters?",
}

ORDEN_TERRENO = ["plano", "colinas", "montanoso"]
ETIQUETA_TERRENO = {"plano": "Plano", "colinas": "Colinas", "montanoso": "Montañoso"}

COBROS = {
    "jornada": "Por jornada iniciada (8 h)",
    "unico": "Una sola vez por tractor",
}


@dataclass(frozen=True)
class Escala:
    """Lo que cambia entre 3 ha y 100 ha: archivos, celda y unidad de tiempo."""
    clave: str
    nombre: str
    lado_celda_m: float
    csv: Path
    runs: Path

    @property
    def segundos_por_tick(self) -> float:
        return unidades.segundos_por_celda(self.lado_celda_m)

    @property
    def en_horas(self) -> bool:
        return self.lado_celda_m > unidades.LADO_CELDA_M

    @property
    def unidad(self) -> str:
        return "h" if self.en_horas else "min"

    def tiempo(self, ticks):
        """Ticks a la unidad de la escala (min a 3 ha, h a 100 ha)."""
        segundos = ticks * self.segundos_por_tick
        return segundos / (3600.0 if self.en_horas else 60.0)

    def fmt_tiempo(self, valor: float) -> str:
        return f"{valor:.1f} {self.unidad}"


def escalas_disponibles() -> list[Escala]:
    lista = []
    for clave, datos in unidades.ESCALAS.items():
        escala = Escala(clave, datos["nombre"], datos["lado_celda_m"],
                        RESULTADOS / datos["csv"], RESULTADOS / datos["runs"])
        if escala.csv.exists():
            lista.append(escala)
    return lista


def nombre_metrica(clave: str, esc: Escala) -> str:
    if clave == "tiempo":
        return f"Tiempo de siembra ({esc.unidad})"
    return METRICAS[clave]


# ---------------------------------------------------------------------------
# Carga y preparación
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def cargar_csv(ruta: str, mtime: float) -> pd.DataFrame:
    return pd.read_csv(ruta)


@st.cache_data(show_spinner=False)
def cargar_corrida(ruta: str, mtime: float) -> dict:
    return json.loads(Path(ruta).read_text(encoding="utf-8"))


def preparar(df: pd.DataFrame, esc: Escala, costo_fijo: float, cobro: str) -> pd.DataFrame:
    """Columnas derivadas: tiempo real, jornadas, costo operativo y costo con fijo.

    La semilla es igual en todas las estrategias, así que la diferencia real
    entre ellas está en el costo operativo (diésel + salarios).
    """
    df = df.copy()
    df["tiempo"] = esc.tiempo(df["ticks"])
    horas = df["ticks"] * esc.segundos_por_tick / 3600.0
    df["jornadas"] = np.maximum(1, np.ceil(horas / unidades.HORAS_JORNADA - 1e-9)).astype(int)
    df["costo_operativo"] = df["costo_total"] - df["costo_semillas"]
    veces = df["jornadas"] if cobro == "jornada" else 1
    df["costo_fijo"] = df["n_agentes"] * veces * costo_fijo
    df["costo_total_con_fijo"] = df["costo_total"] + df["costo_fijo"]
    df["costo_ha_con_fijo"] = df["costo_total_con_fijo"] / df["area_sembrada_ha"]
    return df


def valor_de(variante: str) -> str:
    return variante.split("=")[-1]


def ordenar_variantes(escenario: str, variantes) -> list[str]:
    variantes = list(dict.fromkeys(variantes))

    def llave(nombre: str):
        valor = valor_de(nombre)
        if escenario == "estrategia":
            return (0, P.ORDEN_ESTRATEGIA.index(valor) if valor in P.ORDEN_ESTRATEGIA else 99)
        if escenario == "terreno":
            return (0, ORDEN_TERRENO.index(valor) if valor in ORDEN_TERRENO else 99)
        try:
            return (0, float(valor))
        except ValueError:
            return (1, 0.0)

    return sorted(variantes, key=llave)


def numero(valor: str) -> str:
    """'16.0' -> '16'; '0.25' -> '0.25'."""
    try:
        x = float(valor)
    except ValueError:
        return valor
    return f"{x:g}"


def etiqueta(escenario: str, variante: str) -> str:
    valor = valor_de(variante)
    if escenario == "estrategia":
        return P.ETIQUETA_ESTRATEGIA.get(valor, valor)
    if escenario == "terreno":
        return ETIQUETA_TERRENO.get(valor, valor)
    if escenario == "flota":
        return f"{valor} tractor" + ("" if valor == "1" else "es")
    if escenario == "obstaculos":
        return f"{valor} obst."
    if escenario == "costales":
        return f"{numero(valor)} costales"
    return valor


def colores(escenario: str, variantes: list[str]) -> list[str]:
    """Estrategias: su color fijo. Bloques con orden: rampa verde."""
    if escenario == "estrategia":
        return [P.ESTRATEGIA.get(valor_de(v), P.VERDE_JD) for v in variantes]
    return P.rampa(len(variantes))


def mostrar(fig: plt.Figure) -> None:
    st.pyplot(fig)
    plt.close(fig)


def pesos(v: float) -> str:
    if abs(v) >= 1_000_000:
        return f"${v / 1_000_000:,.2f}M"
    if abs(v) >= 10_000:
        return f"${v / 1000:,.1f}k"
    return f"${v:,.0f}"


# ---------------------------------------------------------------------------
# Piezas de gráfica
# ---------------------------------------------------------------------------
def barras(ax, nombres, medias, errores, cols, fmt, puntos=None):
    """Barras con valor escrito encima y, si se dan, los puntos por semilla."""
    pos = np.arange(len(nombres))
    errores = np.nan_to_num(np.asarray(errores, dtype=float))
    rect = ax.bar(pos, medias, yerr=errores, color=cols, width=0.62,
                  edgecolor=P.FONDO, linewidth=2,
                  error_kw={"ecolor": P.TINTA_SECUNDARIA, "capsize": 3, "elinewidth": 1})
    alturas = np.asarray(medias, dtype=float) + errores
    if puntos is not None:
        rng = np.random.default_rng(0)
        for i, valores in enumerate(puntos):
            xs = pos[i] + rng.uniform(-0.13, 0.13, len(valores))
            ax.scatter(xs, valores, s=12, color=P.TINTA, alpha=0.55,
                       linewidths=0, zorder=3)
            if len(valores):
                alturas[i] = max(alturas[i], float(np.max(valores)))
    # El valor va encima de todo lo que tiene la barra (error y puntos)
    for x, alto, media in zip(pos, alturas, medias):
        ax.annotate(fmt(media), (x, alto), xytext=(0, 5), textcoords="offset points",
                    ha="center", va="bottom", fontsize=8.5, color=P.TINTA)
    ax.set_xticks(pos, nombres)
    tope = float(np.max(alturas)) if len(alturas) else 0.0
    ax.set_ylim(0, tope * 1.2 if tope > 0 else 1)
    if tope >= 1000:
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
    return rect


def resumen(df: pd.DataFrame, escenario: str, metrica: str):
    orden = ordenar_variantes(escenario, df["variante"])
    grupos = df.groupby("variante")[metrica]
    medias = grupos.mean().reindex(orden).values
    errores = grupos.std().reindex(orden).fillna(0).values
    puntos = [df[df["variante"] == v][metrica].values for v in orden]
    return orden, medias, errores, puntos


def formato_valor(metrica: str, esc: Escala):
    if metrica in ("ratio_repeticion", "cobertura"):
        return lambda v: f"{v:.1%}"
    if metrica == "tiempo":
        return esc.fmt_tiempo
    if metrica.startswith("costo"):
        return pesos
    return lambda v: f"{v:,.1f}" if abs(v) < 100 else f"{v:,.0f}"


# ---------------------------------------------------------------------------
# Métricas destacadas
# ---------------------------------------------------------------------------
def kpis_estrategia(df: pd.DataFrame) -> dict | None:
    bloque = df[df["escenario"] == "estrategia"]
    base = bloque[bloque["variante"] == "estrategia=zigzag"].set_index("repeticion")
    prop = bloque[bloque["variante"] == "estrategia=boustrophedon"].set_index("repeticion")
    if base.empty or prop.empty:
        return None
    comunes = base.index.intersection(prop.index)
    return {
        "tiempo": (prop["tiempo"].mean() / base["tiempo"].mean() - 1) * 100,
        "operativo": (prop["costo_operativo"].mean() / base["costo_operativo"].mean() - 1) * 100,
        "ha": (prop["costo_ha_sembrada"].mean() / base["costo_ha_sembrada"].mean() - 1) * 100,
        "gana": int((prop.loc[comunes, "tiempo"] < base.loc[comunes, "tiempo"]).sum()),
        "total": len(comunes),
    }


def fig_estrategia(df: pd.DataFrame, esc: Escala) -> plt.Figure:
    bloque = df[df["escenario"] == "estrategia"]
    fig, ejes = plt.subplots(1, 2, figsize=(9.6, 3.6), dpi=130)
    paneles = [
        ("tiempo", f"Tiempo de siembra ({esc.unidad})", esc.fmt_tiempo),
        ("costo_operativo", "Costo operativo (MXN)", pesos),
    ]
    for ax, (metrica, titulo, fmt) in zip(ejes, paneles):
        orden, medias, errores, puntos = resumen(bloque, "estrategia", metrica)
        nombres = [etiqueta("estrategia", v) for v in orden]
        barras(ax, nombres, medias, errores, colores("estrategia", orden), fmt, puntos)
        base = medias[0]
        for i in range(1, len(medias)):
            cambio = (medias[i] / base - 1) * 100
            ax.text(i, medias[i] * 0.5, f"{cambio:+.0f} %\nvs base", ha="center",
                    va="center", fontsize=8.5, fontweight="bold", color=P.FONDO)
        ax.set_title(titulo, loc="left")
    fig.text(0.01, -0.02, "Barras: promedio de 5 semillas · puntos: cada semilla · "
             "el costo operativo excluye la semilla, que es igual en todas.",
             fontsize=8, color=P.TINTA_SECUNDARIA)
    fig.tight_layout()
    return fig


def curva_cobertura(corrida: dict, esc: Escala) -> tuple[np.ndarray, np.ndarray]:
    frames = corrida["frames"]
    total = frames[0]["remaining_cells"] + len(frames[0].get("planted_cells", []))
    ticks = np.array([f["tick"] for f in frames], dtype=float)
    cubierto = np.array([1 - f["remaining_cells"] / total for f in frames]) * 100
    return esc.tiempo(ticks), cubierto


def fig_cobertura(corridas: dict[str, dict], esc: Escala) -> plt.Figure:
    fig, ax = plt.subplots(figsize=(9.6, 3.6), dpi=130)
    fin_max = 0.0
    for clave in P.ORDEN_ESTRATEGIA:
        if clave not in corridas:
            continue
        tiempo, cubierto = curva_cobertura(corridas[clave], esc)
        color = P.ESTRATEGIA[clave]
        ancho = 2.6 if clave == "boustrophedon" else 1.8
        ax.plot(tiempo, cubierto, color=color, linewidth=ancho,
                label=f"{P.ETIQUETA_ESTRATEGIA[clave]} · termina en {esc.fmt_tiempo(tiempo[-1])}")
        ax.scatter([tiempo[-1]], [cubierto[-1]], s=40, color=color,
                   edgecolor=P.FONDO, linewidth=1.5, zorder=3)
        fin_max = max(fin_max, tiempo[-1])
    ax.axhline(50, color=P.EJE, linewidth=0.8, linestyle=(0, (3, 3)))
    ax.text(fin_max * 0.01, 52, "mitad del campo", fontsize=8, color=P.TINTA_SECUNDARIA)
    if esc.en_horas:
        ax.axvline(unidades.HORAS_JORNADA, color=P.AMARILLO_JD, linewidth=1.6)
        ax.text(unidades.HORAS_JORNADA, 103, "fin de la jornada (8 h) ", fontsize=8,
                ha="right", color=P.TINTA_SECUNDARIA)
    ax.set_xlim(0, fin_max * 1.04)
    ax.set_ylim(0, 108)
    ax.legend(loc="upper left", bbox_to_anchor=(0.0, 0.94), fontsize=8.5)
    ax.set_xlabel("Horas de trabajo" if esc.en_horas else "Minutos de trabajo")
    ax.set_ylabel("Campo sembrado (%)")
    ax.set_title("Avance de la siembra (semilla 1, 3 tractores)", loc="left")
    ax.grid(axis="x", color=P.REJILLA, linewidth=0.8)
    fig.tight_layout()
    return fig


def fondo_campo(ax, corrida: dict) -> None:
    elevacion = np.array(corrida["elevation_map"], dtype=float)
    obstaculos = np.array(corrida["obstacle_map"], dtype=int)
    n, m = elevacion.shape
    ax.imshow(elevacion.T, origin="lower", cmap=CMAP_TERRENO,
              extent=(-0.5, n - 0.5, -0.5, m - 0.5))
    ys, xs = np.nonzero(obstaculos.T)
    tam = max(8, 45 * (20 / max(n, 1)) ** 2)
    ax.scatter(xs, ys, marker="X", s=tam, color=P.TINTA, label="Obstáculo", zorder=3)
    ax.set_xlim(-0.5, n - 0.5)
    ax.set_ylim(-0.5, m - 0.5)
    ax.set_aspect("equal")
    ax.grid(False)
    ax.set_xticks([])
    ax.set_yticks([])
    for lado in ("left", "bottom"):
        ax.spines[lado].set_visible(False)


def trayectorias(corrida: dict) -> dict[int, np.ndarray]:
    rutas: dict[int, list] = {}
    for frame in corrida["frames"]:
        for agente in frame.get("agents", []):
            rutas.setdefault(agente["id"], []).append(agente["pos"])
    return {k: np.array(v, dtype=float) for k, v in rutas.items()}


def fig_trayectorias(corridas: dict[str, dict], esc: Escala) -> plt.Figure:
    claves = [c for c in P.ORDEN_ESTRATEGIA if c in corridas]
    fig, ejes = plt.subplots(1, len(claves), figsize=(3.4 * len(claves), 3.9), dpi=130)
    ejes = np.atleast_1d(ejes)
    ancho = 1.3 if not esc.en_horas else 0.8
    for ax, clave in zip(ejes, claves):
        corrida = corridas[clave]
        fondo_campo(ax, corrida)
        for i, ruta in sorted(trayectorias(corrida).items()):
            ax.plot(ruta[:, 0], ruta[:, 1], color=P.tractor(i), linewidth=ancho,
                    alpha=0.9, label=f"Tractor {i + 1}")
        ax.scatter([0], [0], marker="s", s=90, facecolor=P.AMARILLO_JD,
                   edgecolor=P.TINTA, linewidth=1, zorder=4, label="Depósito")
        ticks = corrida["frames"][-1]["tick"]
        ax.set_title(f"{P.ETIQUETA_ESTRATEGIA[clave]} · {esc.fmt_tiempo(esc.tiempo(ticks))}",
                     color=P.ESTRATEGIA[clave], loc="left")
    manejadores, nombres = ejes[0].get_legend_handles_labels()
    fig.legend(manejadores, nombres, loc="lower center", ncol=len(nombres),
               bbox_to_anchor=(0.5, -0.02), fontsize=8)
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    return fig


def fig_flota(df: pd.DataFrame, esc: Escala, costo_fijo: float, cobro: str) -> plt.Figure:
    bloque = df[df["escenario"] == "flota"]
    sufijo = "/tractor/jornada" if cobro == "jornada" else "/tractor"
    fig, ejes = plt.subplots(1, 3, figsize=(11.2, 3.5), dpi=130)
    paneles = [
        ("tiempo", f"Tiempo de siembra ({esc.unidad})",
         lambda v: f"{v:.1f}" if esc.en_horas else f"{v:.0f}"),
        ("costo_ha_con_fijo", f"Costo por ha sembrada (fijo {pesos(costo_fijo)}{sufijo})",
         pesos),
        ("colisiones", "Colisiones por corrida", lambda v: f"{v:.1f}"),
    ]
    for ax, (metrica, titulo, fmt) in zip(ejes, paneles):
        orden, medias, errores, puntos = resumen(bloque, "flota", metrica)
        nombres = [valor_de(v) for v in orden]
        barras(ax, nombres, medias, errores, colores("flota", orden), fmt, puntos)
        ax.set_title(titulo, loc="left", fontsize=9.5)
        ax.set_xlabel("Tractores")
        if metrica == "tiempo" and esc.en_horas:
            ax.axhline(unidades.HORAS_JORNADA, color=P.AMARILLO_JD, linewidth=1.6, zorder=0)
            ax.text(len(orden) - 0.5, unidades.HORAS_JORNADA, "1 jornada", ha="right",
                    va="bottom", fontsize=8, color=P.TINTA_SECUNDARIA)
    fig.tight_layout()
    return fig


def tab_destacadas(df: pd.DataFrame, esc: Escala, costo_fijo: float, cobro: str) -> None:
    k = kpis_estrategia(df)
    if k is None:
        st.warning("Falta el bloque de estrategia con zigzag y BA*: corre `python experimentos.py`.")
        return

    st.markdown(f"#### BA* + K-Means frente a la ruta base en zigzag · {esc.nombre}")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Tiempo de siembra", f"{k['tiempo']:+.0f} %", "vs zigzag", delta_color="off")
    c2.metric("Costo operativo", f"{k['operativo']:+.0f} %", "diésel + salarios",
              delta_color="off")
    c3.metric("Costo por ha sembrada", f"{k['ha']:+.1f} %", "incluye la semilla",
              delta_color="off")
    c4.metric("Semillas en que gana", f"{k['gana']} de {k['total']}", "en tiempo",
              delta_color="off")

    mostrar(fig_estrategia(df, esc))
    st.caption(
        "La semilla cuesta lo mismo con cualquier estrategia; por eso la mejora se ve en el "
        "costo operativo y casi no en el costo por hectárea."
    )

    corridas = {}
    for clave in P.ORDEN_ESTRATEGIA:
        ruta = esc.runs / f"estrategia_{clave}_s1.json"
        if ruta.exists():
            corridas[clave] = cargar_corrida(str(ruta), ruta.stat().st_mtime)

    st.markdown("#### Cuándo se separan las estrategias")
    if corridas:
        mostrar(fig_cobertura(corridas, esc))
        st.markdown("#### Por qué gana BA*: cada tractor trabaja su zona")
        mostrar(fig_trayectorias(corridas, esc))
        st.caption(
            "Recorrido de cada tractor en la semilla 1. En BA* el campo se divide en una "
            "zona por tractor (K-Means) y cada uno la barre en franjas; en el zigzag los "
            "recorridos se cruzan y se repiten más pasos."
        )
    else:
        st.info("No hay fotogramas de estrategia: corre `python experimentos.py` sin `--sin-frames`.")

    st.markdown("#### Cuántos tractores conviene mandar")
    flota = df[df["escenario"] == "flota"]
    if flota.empty:
        st.info("Falta el bloque de flota.")
        return
    mostrar(fig_flota(df, esc, costo_fijo, cobro))
    por_n = flota.groupby("n_agentes")["costo_ha_con_fijo"].mean()
    jornadas = flota.groupby("n_agentes")["jornadas"].mean()
    mejor = int(por_n.idxmin())
    estrategia_flota = P.ETIQUETA_ESTRATEGIA.get(flota["estrategia"].iloc[0],
                                                 flota["estrategia"].iloc[0])
    variacion = (por_n.max() / por_n.min() - 1) * 100
    cobro_txt = "por tractor y por jornada" if cobro == "jornada" else "por tractor"
    if variacion < 2:
        veredicto = (f"Con {pesos(costo_fijo)} {cobro_txt}, el costo por hectárea casi no "
                     f"cambia con el número de tractores (menos de {variacion:.1f} % entre el "
                     f"mayor y el menor): el trabajo total es el mismo, solo se reparte.")
    else:
        empatados = por_n[por_n <= por_n.min() * 1.01].index.astype(int).tolist()
        cuales = (f"{mejor}" if len(empatados) == 1
                  else " o ".join(str(n) for n in empatados) + " (empatados)")
        veredicto = (f"Con {pesos(costo_fijo)} {cobro_txt}, lo más barato por hectárea es "
                     f"mandar {cuales}.")
    detalle_jornadas = ""
    if esc.en_horas:
        partes = [f"{n} → {j:g}" for n, j in jornadas.items()]
        detalle_jornadas = (" Jornadas por tractor (tractores → jornadas): "
                            + ", ".join(partes) + ".")
    st.caption(
        f"Bloque de flota con la estrategia {estrategia_flota}. Más tractores reducen el "
        f"tiempo casi en proporción, pero cada uno suma su costo fijo y con muchos aparecen "
        f"colisiones. {veredicto}{detalle_jornadas} Cambia el costo fijo y su cobro en la "
        f"barra lateral."
    )


# ---------------------------------------------------------------------------
# Comparación por bloque y distribuciones
# ---------------------------------------------------------------------------
def fig_bloque(sub: pd.DataFrame, escenario: str, metrica: str, esc: Escala) -> plt.Figure:
    orden, medias, errores, puntos = resumen(sub, escenario, metrica)
    fig, ax = plt.subplots(figsize=(8.4, 3.6), dpi=130)
    barras(ax, [etiqueta(escenario, v) for v in orden], medias, errores,
           colores(escenario, orden), formato_valor(metrica, esc), puntos)
    ax.set_ylabel(nombre_metrica(metrica, esc))
    ax.set_title(nombre_metrica(metrica, esc), loc="left")
    fig.tight_layout()
    return fig


def fig_costo_colisiones(sub: pd.DataFrame, escenario: str) -> plt.Figure:
    """Dos paneles con su propio eje (nunca doble eje)."""
    fig, ejes = plt.subplots(1, 2, figsize=(9.6, 3.4), dpi=130)
    paneles = [
        ("costo_ha_sembrada", "Costo por ha sembrada (MXN/ha)", pesos),
        ("colisiones", "Colisiones por corrida", lambda v: f"{v:.1f}"),
    ]
    for ax, (metrica, titulo, fmt) in zip(ejes, paneles):
        orden, medias, errores, puntos = resumen(sub, escenario, metrica)
        barras(ax, [etiqueta(escenario, v) for v in orden], medias, errores,
               colores(escenario, orden), fmt, puntos)
        ax.set_title(titulo, loc="left")
        ax.tick_params(axis="x", labelsize=8)
    fig.tight_layout()
    return fig


def fig_caja(sub: pd.DataFrame, escenario: str, metrica: str, esc: Escala) -> plt.Figure:
    orden = ordenar_variantes(escenario, sub["variante"])
    datos = [sub[sub["variante"] == v][metrica].values for v in orden]
    fig, ax = plt.subplots(figsize=(8.4, 3.6), dpi=130)
    caja = ax.boxplot(datos, tick_labels=[etiqueta(escenario, v) for v in orden],
                      patch_artist=True, widths=0.5)
    for parche, color in zip(caja["boxes"], colores(escenario, orden)):
        parche.set_facecolor(color)
        parche.set_edgecolor(P.TINTA)
        parche.set_alpha(0.85)
    for parte in ("whiskers", "caps"):
        for linea in caja[parte]:
            linea.set_color(P.TINTA_SECUNDARIA)
    for mediana in caja["medians"]:
        mediana.set_color(P.FONDO)
        mediana.set_linewidth(2)
    ax.set_ylabel(nombre_metrica(metrica, esc))
    fig.tight_layout()
    return fig


# ---------------------------------------------------------------------------
# Mapa 2D
# ---------------------------------------------------------------------------
def dibujar_mapa(corrida: dict, indice: int) -> plt.Figure:
    frames = corrida["frames"]
    indice = min(indice, len(frames) - 1)
    frame = frames[indice]
    forma = np.array(corrida["obstacle_map"]).shape

    sembradas = np.zeros(forma, dtype=bool)
    for previo in frames[:indice + 1]:
        for celda in previo.get("planted_cells", []):
            sembradas[celda["x"], celda["y"]] = True

    escala = (20 / max(forma[0], 1)) ** 2
    fig, ax = plt.subplots(figsize=(6.4, 6.0), dpi=130)
    fondo_campo(ax, corrida)
    ys, xs = np.nonzero(sembradas.T)
    ax.scatter(xs, ys, marker="s", s=max(10, 80 * escala), color=P.RAMPA_VERDE[0],
               alpha=0.9, linewidths=0, label="Sembrada", zorder=2)
    ax.scatter([0], [0], marker="s", s=150, facecolor=P.AMARILLO_JD,
               edgecolor=P.TINTA, linewidth=1.2, label="Depósito", zorder=4)
    for i, agente in enumerate(frame.get("agents", [])):
        x, y = agente["pos"]
        ax.scatter([x], [y], s=max(60, 140 * math.sqrt(escala)), color=P.tractor(i),
                   edgecolor=P.FONDO, linewidth=1.6, zorder=5,
                   label=f"Tractor {agente['id'] + 1}")
    ax.set_title(
        f"Tick {frame['tick']} · sin sembrar: {frame.get('remaining_cells', '?')} · "
        f"{corrida['variante']} (semilla {corrida['semilla']})",
        loc="left", fontsize=9.5)
    ax.legend(loc="upper left", bbox_to_anchor=(1.01, 1.0), fontsize=8)
    fig.tight_layout()
    return fig


# ---------------------------------------------------------------------------
# Aplicación
# ---------------------------------------------------------------------------
ENCABEZADO = f"""
<div style="border-left: 6px solid {P.VERDE_JD}; padding: 0.4rem 0 0.4rem 0.9rem;
            margin-bottom: 0.6rem; background: {P.FONDO_PANEL};
            box-shadow: inset 0 -3px 0 {P.AMARILLO_JD};">
  <div style="font-size: 1.7rem; font-weight: 700; color: {P.TINTA};">
    Plantación Óptima · simulador agrícola multiagente</div>
  <div style="color: {P.TINTA_SECUNDARIA};">
    Reto John Deere · rutas de siembra con varios tractores ·
    Python decide, Unity y Streamlit visualizan</div>
</div>
"""


def main() -> None:
    st.set_page_config(page_title="Plantación Óptima · dashboard", layout="wide")
    st.markdown(ENCABEZADO, unsafe_allow_html=True)

    escalas = escalas_disponibles()
    if not escalas:
        st.error("No encuentro resultados en `resultados/`.\n\n"
                 "Ejecuta primero:  `python experimentos.py` "
                 "(y `python experimentos.py --escala 100ha` para 100 ha)")
        return

    with st.sidebar:
        st.header("Escala del campo")
        por_defecto = next((i for i, e in enumerate(escalas) if e.clave == "100ha"), 0)
        esc = st.radio("Resultados de", escalas, index=por_defecto,
                       format_func=lambda e: e.nombre, label_visibility="collapsed")
        st.caption(f"1 tick ≈ {esc.segundos_por_tick:.0f} s de trabajo real "
                   f"(celdas de {esc.lado_celda_m:g} m, sembradora de "
                   f"{unidades.ANCHO_SEMBRADORA_M} m).")

        st.divider()
        st.header("Supuestos de costo")
        costo_fijo = st.number_input(
            "Costo fijo por tractor (MXN)", min_value=0.0, max_value=500_000.0,
            value=float(unidades.COSTO_FIJO_TRACTOR_MXN), step=1_000.0,
            help="Renta o depreciación, traslado y operador por tractor que entra al "
                 "lote. Supuesto: la cifra usada en clase. No está en el CSV.")
        cobro = st.radio("Se cobra", list(COBROS), format_func=lambda k: COBROS[k])
        st.caption("Solo afecta las métricas «con costo fijo».")

    df = preparar(cargar_csv(str(esc.csv), esc.csv.stat().st_mtime), esc, costo_fijo, cobro)

    with st.sidebar:
        st.divider()
        st.header("Comparación por bloque")
        bloques = list(dict.fromkeys(df["escenario"]))
        escenario = st.selectbox("Bloque experimental", bloques,
                                 index=bloques.index("estrategia")
                                 if "estrategia" in bloques else 0)
        metrica = st.selectbox("Métrica a comparar", list(METRICAS),
                               format_func=lambda k: nombre_metrica(k, esc))
        sub = df[df["escenario"] == escenario]
        st.divider()
        st.metric("Corridas en el bloque", len(sub))
        st.metric("Repeticiones por variante", sub["repeticion"].nunique())
        grid = int(df["grid"].iloc[0])
        st.caption(f"Campo de {grid}×{grid} celdas "
                   f"(≈ {df['area_ha'].iloc[0]:.1f} ha) · {len(df)} corridas en total")

    destacadas, comparacion, mapa, distribuciones, datos = st.tabs(
        ["Métricas destacadas", "Comparación por bloque", "Mapa 2D",
         "Distribuciones", "Datos"])

    with destacadas:
        tab_destacadas(df, esc, costo_fijo, cobro)

    with comparacion:
        st.info(f"**{escenario.capitalize()}** — {PREGUNTAS.get(escenario, '')}")
        por_variante = sub.groupby("variante")["costo_ha_sembrada"].mean()
        mejor = por_variante.idxmin()
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Costo por ha sembrada (promedio)", f"${por_variante.mean():,.0f}")
        c2.metric("Variante más barata", etiqueta(escenario, mejor),
                  f"${por_variante[mejor] - por_variante.mean():,.0f}/ha vs promedio",
                  delta_color="inverse")
        c3.metric("Colisiones totales", int(sub["colisiones"].sum()))
        c4.metric("Pasos repetidos", f"{sub['ratio_repeticion'].mean() * 100:.1f} %")
        mostrar(fig_bloque(sub, escenario, metrica, esc))
        st.markdown("#### Costo y colisiones")
        mostrar(fig_costo_colisiones(sub, escenario))

    with mapa:
        disponibles = sorted(esc.runs.glob(f"{escenario}_*.json")) if esc.runs.exists() else []
        if not disponibles:
            st.warning("No hay fotogramas guardados. Vuelve a correr "
                       "`python experimentos.py` sin `--sin-frames`.")
        else:
            elegido = st.selectbox("Corrida a reproducir", disponibles,
                                   format_func=lambda p: p.stem,
                                   key=f"corrida_{esc.clave}_{escenario}")
            corrida = cargar_corrida(str(elegido), elegido.stat().st_mtime)
            total = len(corrida["frames"])
            indice = st.slider("Tick", 0, total - 1, total - 1,
                               key=f"tick_{esc.clave}_{elegido.stem}")
            mostrar(dibujar_mapa(corrida, indice))
            m = corrida["metrics"]
            k1, k2, k3, k4 = st.columns(4)
            k1.metric("Tiempo", esc.fmt_tiempo(esc.tiempo(m["ticks"])))
            k2.metric("Combustible", f"{m['combustible_l']:,.0f} L")
            k3.metric("Costo total", f"${m['costo_total']:,.0f}")
            k4.metric("Colisiones", m["colisiones"])

    with distribuciones:
        st.markdown(f"#### Variabilidad de {nombre_metrica(metrica, esc).lower()} entre semillas")
        st.caption("Cada caja son las 5 repeticiones del mismo escenario con semillas distintas.")
        mostrar(fig_caja(sub, escenario, metrica, esc))

    with datos:
        st.markdown("#### Datos crudos del bloque")
        st.dataframe(sub.sort_values(["variante", "repeticion"]), width="stretch",
                     height=380)
        st.download_button("Descargar CSV completo",
                           data=esc.csv.read_bytes(),
                           file_name=esc.csv.name, mime="text/csv")


if __name__ == "__main__":
    main()
