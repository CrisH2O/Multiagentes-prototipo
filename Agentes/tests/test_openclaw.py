"""Coherencia de la carpeta openclaw/ con el código (Fase F).

La plantilla de OpenClaw y la skill nombran herramientas y archivos del repo;
si alguien renombra una herramienta en mcp_agrimas.py, esto lo detecta.
"""
import json
import re
from pathlib import Path

import mcp_agrimas

RAIZ = Path(__file__).resolve().parents[2]
CARPETA = RAIZ / "openclaw"


def plantilla():
    return json.loads((CARPETA / "openclaw.ejemplo.json").read_text(encoding="utf-8"))


def herramientas_nombradas(patrones, servidor):
    """Herramientas de ``servidor`` que cubre una lista allow/deny."""
    cubiertas = set()
    for patron in patrones:
        if not patron.startswith(servidor + "__"):
            continue
        sufijo = patron[len(servidor) + 2:]
        regex = re.compile("^" + re.escape(sufijo).replace(r"\*", ".*") + "$")
        cubiertas |= {h for h in mcp_agrimas.HERRAMIENTAS if regex.match(h)}
        assert cubiertas or sufijo == "*", f"patrón sin herramientas: {patron}"
    return cubiertas


def test_plantilla_es_json_valido_y_sin_secretos():
    texto = (CARPETA / "openclaw.ejemplo.json").read_text(encoding="utf-8")
    datos = plantilla()
    cuentas = datos["channels"]["telegram"]["accounts"]
    for cuenta in cuentas.values():
        assert re.fullmatch(r"\$\{[A-Z_][A-Z0-9_]*\}", cuenta["botToken"])
        assert cuenta["dmPolicy"] == "allowlist" and cuenta["allowFrom"]
    for servidor in datos["mcp"]["servers"].values():
        assert re.fullmatch(r"\$\{[A-Z_][A-Z0-9_]*\}", servidor["env"]["AGRIMAS_TOKEN"])
        assert servidor["args"][-1].endswith("Agentes/mcp_agrimas.py")
    assert "tok-" not in texto and "CAMBIAR-" not in texto


def test_un_solo_agente_agrimas_con_un_bot_y_un_servidor():
    datos = plantilla()
    agentes = datos["agents"]["entries"]
    assert set(datos["mcp"]["servers"]) == {"agrimas-operador"}
    assert (RAIZ / "Agentes" / "mcp_agrimas.py").exists()
    assert set(agentes) == {"main", "agrimas-operador"}

    operador = agentes["agrimas-operador"]
    herramientas = operador["tools"]
    permitidas = (herramientas_nombradas(herramientas["allow"], "agrimas-operador")
                  - herramientas_nombradas(herramientas["deny"], "agrimas-operador"))
    assert permitidas == set(mcp_agrimas.HERRAMIENTAS)
    assert operador["skills"] == ["agrimas"]

    assert datos["bindings"] == [{"agentId": "agrimas-operador",
                                  "match": {"channel": "telegram",
                                            "accountId": "operador"}}]
    assert set(datos["channels"]["telegram"]["accounts"]) == {"operador"}

    # Del observador no queda nada en la plantilla (el rol sigue en la API)
    texto = (CARPETA / "openclaw.ejemplo.json").read_text(encoding="utf-8")
    assert "observador" not in texto


def test_plantilla_de_secretos_coincide_con_la_configuracion():
    """Cada ${VAR} de la plantilla está en .env.ejemplo, y no sobra ninguna."""
    texto = (CARPETA / "openclaw.ejemplo.json").read_text(encoding="utf-8")
    usadas = set(re.findall(r"\$\{([A-Z_][A-Z0-9_]*)\}", texto))
    lineas = (CARPETA / ".env.ejemplo").read_text(encoding="utf-8").splitlines()
    definidas = {linea.split("=", 1)[0] for linea in lineas
                 if linea.strip() and not linea.startswith("#")}
    assert usadas == definidas == {"TELEGRAM_BOT_TOKEN_OPERADOR",
                                   "AGRIMAS_TOKEN_OPERADOR"}
    assert all(linea.endswith("=CAMBIAR") for linea in lineas
               if linea.strip() and not linea.startswith("#"))


def test_ningun_agente_ajeno_a_agrimas_tiene_sus_herramientas():
    datos = plantilla()
    servidores = set(datos["mcp"]["servers"])
    agentes = datos["agents"]["entries"]
    ajenos = {agente: config for agente, config in agentes.items()
              if agente not in servidores}
    assert "main" in ajenos                               # el agente principal

    for agente, config in ajenos.items():
        herramientas = config.get("tools", {})
        assert "skills" not in config or "agrimas" not in config["skills"], agente
        for servidor in servidores:
            # deny cubre todas las herramientas del servidor...
            assert herramientas_nombradas(herramientas.get("deny", []), servidor) \
                == set(mcp_agrimas.HERRAMIENTAS), (agente, servidor)
            # ...y ningún allow del agente las vuelve a abrir
            assert not any(p.startswith(servidor + "__")
                           for p in herramientas.get("allow", [])), (agente, servidor)

    # Un allow global de AgriMAS alcanzaría a todos los agentes
    for patron in datos.get("tools", {}).get("allow", []):
        assert not any(patron.startswith(s + "__") for s in servidores), patron


def test_skill_tiene_frontmatter_y_menciona_todas_las_herramientas():
    texto = (CARPETA / "skills" / "agrimas" / "SKILL.md").read_text(encoding="utf-8")
    frontmatter = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", texto, re.S)
    assert frontmatter
    campos = dict(linea.split(": ", 1) for linea in frontmatter.group(1).splitlines())
    assert campos["name"] == "agrimas"                    # = nombre de la carpeta
    assert re.fullmatch(r"[a-z0-9-]{1,64}", campos["name"])
    assert campos["description"]
    for herramienta in mcp_agrimas.HERRAMIENTAS:
        assert f"`{herramienta}`" in texto
    for prohibida in ("detener_todo", "liberar_paro"):
        assert prohibida not in texto


def test_configuracion_real_ignorada_por_git():
    reglas = (RAIZ / ".gitignore").read_text(encoding="utf-8").splitlines()
    for ruta in ("openclaw/openclaw.json", "openclaw/.env",
                 "Agentes/config/tokens.json"):
        assert ruta in reglas
