"""Paleta común del dashboard y de las figuras del reporte.

Inspirada en el reto (verde y amarillo John Deere, tierra para el terreno) y
validada con las pruebas de color del método de visualización:

* ESTRATEGIA: tres colores categóricos que se distinguen entre sí también con
  daltonismo (protan/deutan), en cualquier par. El ámbar queda bajo 3:1 de
  contraste sobre blanco, así que sus barras siempre llevan etiqueta de valor.
* RAMPA_VERDE: rampa ordinal de un solo tono, de claro a oscuro, para los
  bloques cuyo valor tiene orden (tractores, obstáculos, costales, relieve).
* TRACTORES: identidad de cada tractor en mapas y trayectorias.

Un color siempre significa lo mismo: BA* es verde, el planificador azul y el
zigzag ámbar en todas las gráficas.
"""
from __future__ import annotations

import numpy as np

# Marca del reto
VERDE_JD = "#367c2b"
AMARILLO_JD = "#ffde00"

# Tinta, ejes y fondos
TINTA = "#1f2a1c"
TINTA_SECUNDARIA = "#5b6656"
EJE = "#9aa594"
REJILLA = "#e4e9df"
FONDO = "#ffffff"
FONDO_PANEL = "#f3f6ee"

# Terreno: de tierra clara (bajo) a tierra oscura (alto)
TIERRA = ["#f6f2e7", "#e6dcc3", "#cdbd96"]

# Estrategias (categórica, validada en todos los pares)
ESTRATEGIA = {
    "zigzag": "#c98a00",          # ruta base
    "greedy": "#2a78d6",          # planificador
    "boustrophedon": VERDE_JD,    # modelo propuesto
}
ETIQUETA_ESTRATEGIA = {
    "zigzag": "Zigzag (base)",
    "greedy": "Planificador",
    "boustrophedon": "BA* + K-Means",
}
# De la base al modelo propuesto
ORDEN_ESTRATEGIA = ["zigzag", "greedy", "boustrophedon"]

# Rampa ordinal verde (claro -> oscuro), validada como rampa ordinal
RAMPA_VERDE = ["#8fc27c", "#62a653", "#367c2b", "#245a1c", "#14380f"]

# Identidad de tractores (paleta categórica de referencia, en su orden)
TRACTORES = [
    "#2a78d6", "#eb6834", "#1baf7a", "#eda100",
    "#e87ba4", "#008300", "#6250d6", "#e34948",
]


def rampa(n: int) -> list[str]:
    """n tonos de la rampa verde, repartidos de claro a oscuro."""
    if n <= 1:
        return [VERDE_JD]
    indices = np.linspace(0, len(RAMPA_VERDE) - 1, min(n, len(RAMPA_VERDE)))
    tonos = [RAMPA_VERDE[int(round(i))] for i in indices]
    # Más de 5 variantes: se repite el tono más oscuro (no se inventan tonos)
    return tonos + [RAMPA_VERDE[-1]] * (n - len(tonos))


def tractor(i: int) -> str:
    return TRACTORES[i % len(TRACTORES)]


def estilo_matplotlib() -> dict:
    """rcParams para que todas las gráficas compartan tipografía y ejes."""
    return {
        "font.size": 9,
        "axes.titlesize": 10,
        "axes.titleweight": "bold",
        "axes.labelsize": 9,
        "axes.edgecolor": EJE,
        "axes.labelcolor": TINTA,
        "axes.titlecolor": TINTA,
        "axes.facecolor": FONDO,
        "axes.grid": True,
        "axes.grid.axis": "y",
        "axes.axisbelow": True,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "grid.color": REJILLA,
        "grid.linewidth": 0.8,
        "xtick.color": TINTA_SECUNDARIA,
        "ytick.color": TINTA_SECUNDARIA,
        "text.color": TINTA,
        "figure.facecolor": FONDO,
        "legend.frameon": False,
        "legend.fontsize": 8,
    }
