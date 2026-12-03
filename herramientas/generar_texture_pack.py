"""Genera las texturas del texture pack (seamless, 1024 px) y sus normal maps."""
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter

N = 1024
SALIDA = Path(sys.argv[1])
SALIDA.mkdir(parents=True, exist_ok=True)
rng = np.random.default_rng(7)


def ruido(sigma, n=N):
    """Ruido suave y repetible en los bordes (wrap), normalizado a 0..1."""
    r = gaussian_filter(rng.random((n, n)), sigma, mode="wrap")
    r -= r.min()
    return r / max(r.max(), 1e-6)


def fractal(sigmas, pesos):
    total = sum(p * ruido(s) for s, p in zip(sigmas, pesos))
    total -= total.min()
    return total / total.max()


def colorear(t, paleta):
    """Interpola una paleta [(pos, (r,g,b)), ...] segun t en 0..1."""
    pos = np.array([p for p, _ in paleta])
    cols = np.array([c for _, c in paleta], dtype=float) / 255.0
    out = np.empty(t.shape + (3,))
    for i in range(3):
        out[..., i] = np.interp(t, pos, cols[:, i])
    return out


def normal_map(altura, fuerza):
    """Normal map en espacio tangente a partir de una altura 0..1 (wrap)."""
    dx = (np.roll(altura, -1, 1) - np.roll(altura, 1, 1)) * fuerza
    dy = (np.roll(altura, -1, 0) - np.roll(altura, 1, 0)) * fuerza
    nz = np.ones_like(altura)
    largo = np.sqrt(dx * dx + dy * dy + nz * nz)
    n = np.stack([-dx / largo, dy / largo, nz / largo], -1)
    return n * 0.5 + 0.5


def guardar(img, nombre):
    arr = (np.clip(img, 0, 1) * 255).round().astype(np.uint8)
    Image.fromarray(arr).save(SALIDA / nombre)


# ---------- Cesped ----------
base = fractal([2, 6, 20, 60], [0.15, 0.25, 0.35, 0.25])
manchas = ruido(90)
briznas = gaussian_filter(rng.random((N, N)), (2.5, 0.6), mode="wrap")  # trazos verticales
briznas = (briznas - briznas.min()) / (briznas.max() - briznas.min())
t = np.clip(0.6 * base + 0.3 * briznas + 0.1 * manchas, 0, 1)
cesped = colorear(t, [
    (0.00, (48, 80, 30)),
    (0.35, (66, 104, 38)),
    (0.60, (84, 124, 44)),
    (0.85, (106, 138, 52)),
    (1.00, (124, 146, 62)),
])
seco = np.clip((manchas - 0.7) * 2, 0, 1)[..., None]  # parches secos
cesped = cesped * (1 - 0.35 * seco) + np.array([0.55, 0.52, 0.30]) * 0.35 * seco
guardar(cesped, "cesped.png")
guardar(normal_map(0.6 * briznas + 0.4 * base, 6.0), "cesped_normal.png")

# ---------- Tierra ----------
base = fractal([1.5, 5, 18, 70], [0.2, 0.3, 0.3, 0.2])
piedras = np.clip((ruido(1.2) - 0.72) * 6, 0, 1)
tierra = colorear(base, [
    (0.00, (62, 44, 30)),
    (0.45, (96, 70, 46)),
    (0.75, (122, 92, 62)),
    (1.00, (146, 116, 82)),
])
tierra = tierra * (1 - 0.4 * piedras[..., None]) + 0.4 * piedras[..., None] * np.array([0.62, 0.58, 0.52])
guardar(tierra, "tierra.png")
guardar(normal_map(0.7 * base + 0.3 * piedras, 5.0), "tierra_normal.png")

# ---------- Sembrado (surcos) ----------
# La capa cubre 25 m. 33 surcos por repeticion (~0.76 m) para que el patron sea seamless.
SURCOS = 33
v = (np.arange(N) + 0.5) / N
fase = (v * SURCOS) % 1.0
perfil = 0.5 - 0.5 * np.cos(fase * 2 * np.pi)          # 0 fondo del surco, 1 cresta
perfil = perfil ** 0.8
altura = np.repeat(perfil[:, None], N, 1)
altura = 0.8 * altura + 0.2 * fractal([1.5, 6], [0.5, 0.5])
t = np.clip(0.7 * altura + 0.3 * fractal([3, 25], [0.6, 0.4]), 0, 1)
sembrado = colorear(t, [
    (0.00, (48, 34, 24)),
    (0.40, (78, 56, 38)),
    (0.75, (104, 78, 54)),
    (1.00, (124, 96, 68)),
])
# Brotes verdes sobre la cresta de cada surco
brotes = (rng.random((N, N)) > 0.985).astype(float)
brotes = gaussian_filter(brotes, 1.2, mode="wrap")
brotes = np.clip(brotes * 12, 0, 1) * (np.abs(fase - 0.5) < 0.12)[:, None]
sembrado = sembrado * (1 - brotes[..., None]) + brotes[..., None] * np.array([0.36, 0.55, 0.20])
guardar(sembrado, "sembrado.png")
guardar(normal_map(altura, 9.0), "sembrado_normal.png")
print("ok", sorted(p.name for p in SALIDA.iterdir()))
