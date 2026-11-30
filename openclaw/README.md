# OpenClaw para AgriMAS: supervisión desde Telegram

Esta guía conecta un agente de OpenClaw con la simulación en vivo, para consultarla y
darle órdenes desde Telegram:

| Agente | Quién le escribe | Puede |
|---|---|---|
| `agrimas-operador` | Las personas autorizadas en el bot | Consultar, pausar y reanudar tractores |

```
Telegram (bot) ─► agente agrimas-operador ─► mcp_agrimas.py (token operador) ─► servidor_vivo.py 127.0.0.1:5058
                                                                                (valida el rol)
```

**La seguridad la hace la API, no el modelo de lenguaje.** El servidor MCP usa el token del
operador y la API decide qué puede hacer ese token. La lista de herramientas del agente es
una segunda barrera. El **paro total no existe en OpenClaw**: se hace desde el dashboard de
supervisión (`supervision.py`, rol supervisor).

> **Rol observador.** La API tiene tres roles: observador, operador y supervisor. Aquí solo
> se expone el **operador**. El rol **observador** (solo consultas, sin pausar ni reanudar)
> sigue en la API y en `supervision.py`. Si hace falta que alguien solo consulte desde
> Telegram, se puede exponer con un **segundo bot**. Ver
> [Agregar un bot de observador](#opcional-agregar-un-bot-de-observador).

Archivos de esta carpeta:

| Archivo | Qué es |
|---|---|
| `skills/agrimas/SKILL.md` | Instrucciones del agente (reglas de trazabilidad, confirmación, rechazos) |
| `openclaw.ejemplo.json` | Plantilla de configuración para combinar con `~/.openclaw/openclaw.json` |
| `.env.ejemplo` | Plantilla de secretos para `~/.openclaw/.env` |

`openclaw/openclaw.json` y `openclaw/.env` están en `.gitignore`: si guardas copias reales
aquí, no se suben al repositorio.

---

## 0. Antes de empezar

1. La API en vivo funciona con su archivo de tokens. Para crearlo, copia
   `Agentes/config/tokens.ejemplo.json` a `Agentes/config/tokens.json` y cambia cada
   `token` por un valor largo y aleatorio
   (`python -c "import secrets; print(secrets.token_urlsafe(32))"`). Luego arranca:

   ```
   # Windows
   .venv\Scripts\python Agentes\servidor_vivo.py
   # macOS / Linux
   .venv/bin/python Agentes/servidor_vivo.py
   ```

   En `Agentes/config/tokens.json` debe haber **un token con rol `operador`** para
   OpenClaw, además del de supervisor que usa el dashboard.

2. Instala el SDK de MCP (grupo opcional, no afecta `uv sync` ni los experimentos):

   ```
   uv sync --group openclaw
   ```

3. Comprueba el servidor MCP a mano (debe quedarse esperando por stdio; ciérralo con Ctrl+C):

   ```
   # Windows (PowerShell)
   $env:AGRIMAS_TOKEN = "<token del operador>"; .venv\Scripts\python Agentes\mcp_agrimas.py
   # macOS / Linux
   AGRIMAS_TOKEN="<token del operador>" .venv/bin/python Agentes/mcp_agrimas.py
   ```

   Sin `AGRIMAS_TOKEN` termina con un mensaje en stderr. Ese es el comportamiento esperado.

---

## 1. Instalar OpenClaw

Documentación: <https://docs.openclaw.ai/install>

Requisito: Node 24 (24.16.0 o más reciente) o Node 26 (recomendado).

```
# macOS / Linux / WSL2
curl -fsSL https://openclaw.ai/install.sh | bash
# Windows (PowerShell)
iwr -useb https://openclaw.ai/install.ps1 | iex
```

El instalador ejecuta el asistente inicial (`openclaw onboard --install-daemon`).
Verifica con:

```
openclaw --version
openclaw doctor
openclaw gateway status
```

La configuración vive en `~/.openclaw/openclaw.json` (formato JSON5). `openclaw config file`
muestra la ruta activa. **La validación es estricta**: una clave desconocida impide que el
Gateway arranque, así que corre `openclaw doctor` después de cada cambio.

---

## 2. Crear el bot de Telegram y limitar quién le escribe

Documentación: <https://docs.openclaw.ai/channels/telegram/setup> y
<https://docs.openclaw.ai/channels/telegram/access-control>

1. En Telegram, abre **@BotFather** (verifica el nombre exacto), envía `/newbot` y crea el
   bot. Guarda su token.
2. Copia `.env.ejemplo` a `~/.openclaw/.env` y pon ahí el token del bot
   (`TELEGRAM_BOT_TOKEN_OPERADOR`). OpenClaw carga ese archivo como respaldo global, y la
   plantilla lo lee con `${VAR}`.
3. Obtén el **id numérico** de cada persona autorizada (no el @usuario). Una forma: deja el
   bot en `dmPolicy: "pairing"`, escríbele y lee "Your Telegram user id" en la respuesta,
   o mira `senderUserId` en `openclaw logs --follow`.
4. En la plantilla, la cuenta `operador` usa `"dmPolicy": "allowlist"` con
   `"allowFrom": ["tg:<id numérico>"]`. Reemplaza `111111111` por los ids reales; puedes
   poner varios. Con `allowlist`, `allowFrom` no puede quedar vacío. **Todos los que estén
   en esta lista pueden pausar y reanudar tractores.**
5. `"groupPolicy": "disabled"`: el bot no atiende grupos, solo mensajes directos.

---

## 3. Crear el agente con su servidor MCP y su lista de herramientas

Documentación: <https://docs.openclaw.ai/concepts/multi-agent>,
<https://docs.openclaw.ai/gateway/config-agents/entries-and-multi-agent>,
<https://docs.openclaw.ai/cli/mcp/transports>,
<https://docs.openclaw.ai/gateway/config-extensions> y
<https://docs.openclaw.ai/gateway/config-tools/tool-policy>

1. Agrega a `~/.openclaw/.env` el token de la API (`AGRIMAS_TOKEN_OPERADOR`): el mismo
   valor que la entrada con rol `operador` en `Agentes/config/tokens.json`.
2. Combina `openclaw.ejemplo.json` con tu `~/.openclaw/openclaw.json`. Agrega sus claves
   a los objetos que ya existan; no reemplaces el archivo completo.
3. Cambia `C:/ruta/al/repo` por la ruta real del repositorio:
   - Windows: `command` = `.../.venv/Scripts/python.exe`
   - macOS / Linux: `command` = `.../.venv/bin/python`
4. Revisa y arranca:

   ```
   openclaw doctor
   openclaw agents list --bindings
   openclaw channels status --probe
   openclaw gateway start
   ```

Cómo está armada la plantilla:

- **`mcp.servers.agrimas-operador`** es un servidor stdio (`command`, `args`, `env`) que
  lanza `mcp_agrimas.py` con el token del operador.
- **Herramientas del agente (`tools`)**: OpenClaw nombra las herramientas MCP
  `<servidor>__<herramienta>` y acepta comodines.
  - `allow`: solo las de AgriMAS (`agrimas-operador__*`).
  - `deny`: `exec`, `process`, `write`, `edit`, `apply_patch` y `browser`.

  `deny` gana sobre `allow`. Aunque esta barrera fallara, la API seguiría rechazando lo
  que el rol operador no puede hacer (por ejemplo, el paro total).
- **Los demás agentes no ven AgriMAS.** `mcp.servers` es global, así que cualquier agente
  podría usar estas herramientas. Por eso la plantilla agrega al agente principal (`main`)
  un `tools.deny` con `agrimas-operador__*`, y solo `agrimas-operador` puede usarlas.
  - Si tu agente principal tiene otro id (míralo con `openclaw agents list`), cambia `main`
    por ese id. Si no tienes un agente `main`, no copies esa entrada: crearía uno.
  - Si tienes más agentes, agrega ese mismo `deny` a cada uno. No sirve ponerlo en
    `tools.deny` global, porque `deny` gana y bloquearía también a `agrimas-operador`.
- **`bindings`** liga la cuenta `operador` del bot al agente `agrimas-operador`.
- **`agents.entries.<id>.skills: ["agrimas"]`** le da al agente solo esta skill. Una lista
  explícita reemplaza a las predeterminadas.
- **`skills.load.extraDirs`** hace que OpenClaw encuentre la skill en la carpeta
  `openclaw/skills` de este repositorio. Alternativa: copiar `skills/agrimas` a
  `<workspace del agente>/skills/agrimas`, que tiene más prioridad.
- **`${VAR}`**: OpenClaw sustituye variables de entorno en la configuración. Así ningún
  token queda escrito en el JSON.

### Prueba rápida

Con la API corriendo y una sesión iniciada desde `supervision.py`:

| Escríbele al bot… | Debe pasar |
|---|---|
| "¿cómo va la siembra?" | Responde con tick, cobertura y tractores, citando `get_fleet_status` |
| "pausa el tractor 1 por revisión" | Pausa y da el `tick_aplicado`. El dashboard lo muestra PAUSADO |
| "reanuda el 1" | Pide confirmación antes de reanudar |
| "detén todo" | Explica que el paro total se hace desde el dashboard |
| Desde una cuenta fuera de `allowFrom` | El bot no la atiende |

### Opcional: agregar un bot de observador

El rol observador ya existe en la API: puede consultar todo, pero la API rechaza sus
pausas y reanudaciones con `403 rol_no_autorizado`. Para exponerlo en Telegram se repite
este paso con un segundo bot:

1. Crea otro bot con @BotFather y otro token con rol `observador` en
   `Agentes/config/tokens.json`.
2. Agrega a la configuración, con los mismos nombres de claves que la plantilla:
   - `mcp.servers.agrimas-observador` con su propio `AGRIMAS_TOKEN`.
   - `channels.telegram.accounts.observador` con su `botToken` y su `allowFrom`.
   - Un agente `agrimas-observador` con `skills: ["agrimas"]` y un binding a la cuenta
     `observador`.
3. Separa las herramientas con `tools`. OpenClaw no documenta servidores MCP por agente,
   así que cada agente debe bloquear con `deny` el servidor del otro:
   - `agrimas-observador`: `allow` solo con las herramientas de lectura
     (`agrimas-observador__get_fleet_status`, `__get_tractor`, `__estimate_completion`,
     `__list_events`); `deny` con `agrimas-operador__*`.
   - `agrimas-operador`: agregar `agrimas-observador__*` a su `deny`.
   - `main` y cualquier otro agente: agregar `agrimas-observador__*` a su `deny`.

Se usa un bot aparte porque la documentación muestra cómo ligar **una cuenta de bot** a
un agente (`bindings[].match.accountId`), pero no cómo ligar un **usuario** de Telegram a
un agente dentro de un mismo bot.

---

## 4. Opcional: sandbox

Documentación: <https://docs.openclaw.ai/gateway/sandboxing> y
<https://docs.openclaw.ai/gateway/sandboxing/modes-scope-and-backend>

El sandbox viene **apagado** por defecto. Para activarlo en el agente:

- `agents.entries.<id>.sandbox.mode`: `"off"`, `"non-main"` o `"all"`.
- `agents.defaults.sandbox.backend`: `docker` (predeterminado), `podman`, `ssh`,
  `openshell` o `crabbox`. La configuración de Docker va en
  `agents.defaults.sandbox.docker`. OpenShell se configura en
  `plugins.entries.openshell.config`
  (<https://docs.openclaw.ai/gateway/sandboxing/openshell-backend>).
- **Importante:** con el sandbox en `"all"` o `"non-main"`, las herramientas MCP se
  filtran salvo que se agregue `bundle-mcp` a `tools.sandbox.tools.alsoAllow`.
  Sin eso, el agente se queda sin las herramientas de AgriMAS.

---

## Qué se verificó y qué no

Claves tomadas de la documentación oficial (consultada el 29 de noviembre de 2026):

| Clave | Página |
|---|---|
| `~/.openclaw/openclaw.json` (JSON5), `~/.openclaw/.env`, `${VAR}` | install, gateway/configuration/environment-variables |
| `agents.ownership`, `agents.entries.<id>.{name, workspace, skills, tools}` | concepts/multi-agent, entries-and-multi-agent, configuration/common-tasks |
| `tools.allow`, `tools.deny`, comodines, `<servidor>__<herramienta>`, `bundle-mcp` | gateway/config-tools/tool-policy |
| `bindings[].agentId`, `bindings[].match.{channel, accountId}` | concepts/multi-agent |
| `channels.telegram.{enabled, groupPolicy, accounts.<id>.{botToken, dmPolicy, allowFrom}}`, prefijo `tg:` | channels/telegram/setup, access-control, concepts/multi-agent |
| `mcp.servers.<nombre>.{command, args, env}` | cli/mcp/transports, gateway/config-extensions |
| `skills.load.extraDirs`, formato de `SKILL.md` (`name`, `description`, `version`) | clawhub/skill-format, tools/skills |
| `agents.defaults.sandbox.{mode, backend, docker}`, `tools.sandbox.tools.alsoAllow` | gateway/sandboxing, modes-scope-and-backend |

**No verificado (revisar con `openclaw doctor` y una prueba real):**

- **Combinación de `allow` por agente con el perfil de herramientas.** No está claro si
  `allow` restringe a esa lista o se suma al perfil (`tools.profile`). Si `openclaw doctor`
  lo rechaza o el agente pierde herramientas, deja solo `deny`, que sí está documentado
  como "deny gana".
- **`groupPolicy` en `channels.telegram` cuando hay `accounts`.** La documentación lo
  muestra a nivel de canal, sin cuentas con nombre. Si no se aplica a la cuenta, muévelo
  a `accounts.operador` o déjalo en el valor predeterminado (`allowlist` sin grupos =
  todos los grupos bloqueados).
- **`agents.ownership: "explicit"` sin `agents.defaults.systemAgent`.** Los ejemplos de la
  documentación incluyen `systemAgent`, pero ese agente recibe las skills de
  administración (Custodian). Por eso la plantilla no lo define. Si `openclaw doctor` lo
  exige, apúntalo a tu agente principal, no a `agrimas-operador`.
- **Que el proceso MCP stdio reciba las variables de `env` ya sustituidas** (`${VAR}`).
  La sustitución está documentada para la configuración en general. Si el servidor MCP
  arranca sin token (lo dice en el log del Gateway), escribe el valor directamente en tu
  copia local, que está fuera del repositorio.
- **Un ejemplo mínimo de Docker para el sandbox** no aparece en la documentación
  consultada. **NemoClaw** no aparece en ninguna página consultada.
