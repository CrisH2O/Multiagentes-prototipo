"""Mapa de alturas del terreno 3D para una semilla cualquiera.

Lo usan dos consumidores:

- ``herramientas/generar_assets_3d.py`` para guardar los PNG de referencia
  (semilla 3) que Unity usa como vista previa en el menú.
- El servidor local, en ``GET /heightmap``, para que Unity reciba el relieve
  de la semilla elegida y lo aplique antes de simular.

El resultado está normalizado en [0, 1] y conserva plana la meseta del
depósito y el borde del campo, igual que el resto del escenario 3D.
"""
from __future__ import annotations

from io import BytesIO

import numpy as np
from PIL import Image

import escenarios

RESOLUCION = 513            # 2^n + 1, requerido por Unity Terrain
TAMANO_MUNDO = 1000.0       # metros de lado (1000 x 1000 m = 100 ha)
CUADRICULA = 40             # 40 x 40 celdas de 25 m = 100 ha
DEPOSITO = (-470.0, -470.0)  # esquina donde vive la bodega
ALTURA_PLATEAU = 0.12       # altura normalizada del area plana del deposito
TERRENOS = ("plano", "colinas", "montanoso")


def _ruido_tileable(n: int, celdas: int, rng: np.random.Generator) -> np.ndarray:
    """Ruido de valor en [0, 1] que se repite sin costuras."""
    rejilla = rng.random((celdas, celdas))

    xs = np.arange(n) * celdas / n
    i0 = np.floor(xs).astype(int) % celdas
    i1 = (i0 + 1) % celdas
    f = xs - np.floor(xs)
    f = f * f * (3.0 - 2.0 * f)

    fila0 = rejilla[i0][:, i0] * (1.0 - f) + rejilla[i0][:, i1] * f
    fila1 = rejilla[i1][:, i0] * (1.0 - f) + rejilla[i1][:, i1] * f

    return fila0 * (1.0 - f)[:, None] + fila1 * f[:, None]


def _ruido_fractal(
    n: int, rng: np.random.Generator, octavas=(4, 8, 16, 32)
) -> np.ndarray:
    total = np.zeros((n, n))
    amplitud = 1.0
    suma = 0.0
    for celdas in octavas:
        total += _ruido_tileable(n, celdas, rng) * amplitud
        suma += amplitud
        amplitud *= 0.5
    return total / suma


def _remuestrear_bilineal(matriz: np.ndarray, n: int) -> np.ndarray:
    origen = matriz.shape[0]

    xs = np.linspace(0.0, origen - 1.0, n)
    i = np.clip(np.floor(xs).astype(int), 0, origen - 2)
    f = xs - i

    filas = matriz[i, :] * (1.0 - f)[:, None] + matriz[i + 1, :] * f[:, None]

    j = np.clip(np.floor(xs).astype(int), 0, origen - 2)
    g = xs - j

    return filas[:, j] * (1.0 - g)[None, :] + filas[:, j + 1] * g[None, :]


def _suavizar(matriz: np.ndarray, pasadas: int = 3) -> np.ndarray:
    """Desenfoque 3x3 repetido: quita el aspecto de bloques del muestreo."""
    salida = matriz.copy()

    for _ in range(pasadas):
        salida = (
            salida * 4.0
            + np.roll(salida, 1, axis=0) + np.roll(salida, -1, axis=0)
            + np.roll(salida, 1, axis=1) + np.roll(salida, -1, axis=1)
            + np.roll(np.roll(salida, 1, axis=0), 1, axis=1)
            + np.roll(np.roll(salida, 1, axis=0), -1, axis=1)
            + np.roll(np.roll(salida, -1, axis=0), 1, axis=1)
            + np.roll(np.roll(salida, -1, axis=0), -1, axis=1)
        ) / 12.0

    return salida


def generar_mapa_alturas(
    terreno: str = "colinas",
    semilla: int = 3,
    resolucion: int = RESOLUCION,
    cuadricula: int = CUADRICULA,
    tamano_mundo: float = TAMANO_MUNDO,
    deposito: tuple[float, float] = DEPOSITO,
    altura_plateau: float = ALTURA_PLATEAU,
) -> np.ndarray:
    """Devuelve la topografía normalizada [0, 1] para ``terreno`` y ``semilla``."""
    if terreno not in TERRENOS:
        raise ValueError(f"Terreno desconocido: {terreno!r}. Usa {list(TERRENOS)}")

    elevacion = escenarios.generar_elevacion(terreno, cuadricula, semilla)
    base = _suavizar(_remuestrear_bilineal(elevacion, resolucion), pasadas=2)

    rng = np.random.default_rng(semilla + 100)
    detalle = (_ruido_fractal(resolucion, rng) - 0.5) * 0.035

    alturas = np.clip(base + detalle, 0.0, 1.0)

    # Area plana alrededor del deposito para la bodega y los tractores
    coordenadas = np.linspace(-tamano_mundo / 2.0, tamano_mundo / 2.0, resolucion)
    xx, zz = np.meshgrid(coordenadas, coordenadas, indexing="xy")
    distancia = np.hypot(xx - deposito[0], zz - deposito[1])

    # 1 dentro de 35 m, 0 fuera de 55 m (cabe la bodega y los tractores)
    t = np.clip((distancia - 35.0) / 20.0, 0.0, 1.0)
    mascara = 1.0 - (t * t * (3.0 - 2.0 * t))

    alturas = alturas * (1.0 - mascara) + altura_plateau * mascara

    # Borde exterior plano: el terreno se une con el plano base del campo
    distancia_borde = np.minimum.reduce([
        xx + tamano_mundo / 2.0,
        tamano_mundo / 2.0 - xx,
        zz + tamano_mundo / 2.0,
        tamano_mundo / 2.0 - zz,
    ])
    borde = np.clip((distancia_borde - 20.0) / 40.0, 0.0, 1.0)
    borde = borde * borde * (3.0 - 2.0 * borde)

    return np.clip(alturas * borde + altura_plateau * (1.0 - borde), 0.0, 1.0)


def alturas_a_png(alturas: np.ndarray) -> bytes:
    """Codifica el mapa como PNG gris de 8 bits, listo para Unity."""
    gris = (np.clip(alturas, 0.0, 1.0) * 255.0).round().astype(np.uint8)
    buffer = BytesIO()
    Image.fromarray(np.flipud(gris), "L").save(buffer, format="PNG")
    return buffer.getvalue()


def guardar_alturas(alturas: np.ndarray, ruta) -> None:
    # PIL guarda la fila 0 arriba; Unity lee la fila 0 abajo.
    # Se voltea para que la altura del pixel (fila, columna) coincida con
    # (z, x) del terreno de Unity.
    gris = (np.clip(alturas, 0.0, 1.0) * 255.0).round().astype(np.uint8)
    Image.fromarray(np.flipud(gris), "L").save(ruta)
