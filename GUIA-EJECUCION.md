# Guía paso a paso para instalar y ejecutar el proyecto

Esta guía parte de que recibiste el enlace de este repositorio en GitHub y quieres ejecutar el simulador en tu computadora. El proyecto tiene dos partes que trabajan juntas:

- **Python** calcula la simulación y ofrece sus resultados mediante un servidor local.
- **Unity** muestra el campo 3D y envía al servidor Python las opciones elegidas en el menú.

Para ver la simulación 3D necesitas iniciar ambas partes. También se explica cómo ejecutar las pruebas, los experimentos y el dashboard, que son usos opcionales.

## 1. Qué necesitas instalar

Antes de clonar el repositorio, prepara lo siguiente:

1. **Git**, para descargar el código desde GitHub.
2. **Unity Hub** y el editor **Unity 6000.6.8f1**. La versión exacta está indicada en `escenario/ProjectSettings/ProjectVersion.txt`.
3. **Python 3.11 o superior** y **uv**, recomendado para instalar las dependencias de Python. La versión mínima del proyecto es Python 3.11; el archivo `.python-version` selecciona 3.11.
4. Una conexión a Internet la primera vez que configures el proyecto. Unity puede tener que descargar paquetes declarados por el proyecto y Python debe descargar sus dependencias.

Los pasos siguientes están escritos principalmente para **Windows con PowerShell**. En macOS o Linux, utiliza la terminal del sistema y la variante de ruta/comando indicada cuando corresponda.

## 2. Instalar Git

1. Descarga Git desde [git-scm.com/downloads](https://git-scm.com/downloads) e instala la versión correspondiente a tu sistema operativo. En Windows, puedes aceptar las opciones predeterminadas del instalador.
2. Abre una terminal nueva:
   - Windows: **PowerShell** o **Terminal de Windows**.
   - macOS: **Terminal**.
   - Linux: tu emulador de terminal.
3. Comprueba que Git se instaló:

   ```powershell
   git --version
   ```

   Debe aparecer un número de versión. Si el comando no se reconoce, cierra y vuelve a abrir la terminal; si sigue sin reconocerse, revisa la instalación de Git y que esté disponible en el `PATH`.

## 3. Clonar el repositorio de GitHub

### Opción A: usar la terminal

1. Abre en el navegador la página de GitHub que te compartieron. Si el repositorio es privado, inicia sesión con una cuenta que tenga permiso para acceder.
2. En la página del repositorio, pulsa **Code** y copia la URL HTTPS. Para este repositorio, la URL es:

   ```text
   https://github.com/CrisH2O/Multiagentes-prototipo.git
   ```

3. En PowerShell, cambia a la carpeta donde quieras guardar el proyecto. Por ejemplo:

   ```powershell
   Set-Location "$HOME\Documents"
   ```

   Puedes reemplazar `Documents` por otra carpeta de tu preferencia. En macOS/Linux, por ejemplo, podrías usar `cd ~/Documents`.

4. Clona el repositorio:

   ```powershell
   git clone https://github.com/CrisH2O/Multiagentes-prototipo.git
   ```

   Si recibiste otro repositorio o una URL SSH, sustituye la URL por la que te compartieron. Para SSH, tu cuenta de GitHub debe tener configurada una clave SSH.

5. Entra en la carpeta creada y confirma que estás en la raíz del proyecto:

   ```powershell
   Set-Location .\Multiagentes-prototipo
   Get-ChildItem
   ```

   Entre los elementos que debes ver están `Agentes`, `escenario`, `pyproject.toml`, `README.md` y `GUIA-EJECUCION.md`. **No abras `Agentes` ni `escenario` como si fueran la raíz del repositorio para los comandos de Python**: los pasos de Python se ejecutan desde `Multiagentes-prototipo`.

### Opción B: usar GitHub Desktop

1. Instala y abre [GitHub Desktop](https://desktop.github.com/), e inicia sesión en GitHub.
2. Selecciona **File > Clone repository...**.
3. Elige el repositorio compartido o pega su URL HTTPS en la pestaña **URL**.
4. Selecciona una carpeta local de destino y pulsa **Clone**.
5. En GitHub Desktop, usa **Repository > Show in Explorer** (Windows) o la opción equivalente para abrir la carpeta local. Abre PowerShell en esa carpeta para seguir las instrucciones de terminal de esta guía.

Si GitHub solicita autenticación, sigue el inicio de sesión que ofrece Git/GitHub Desktop. No pegues contraseñas ni tokens dentro de archivos del proyecto.

## 4. Instalar Python y preparar las dependencias

### 4.1 Comprobar Python

Abre PowerShell en la carpeta raíz `Multiagentes-prototipo` y ejecuta:

```powershell
python --version
```

La versión debe ser **3.11 o superior**. Si `python` no se reconoce, instala Python desde [python.org/downloads](https://www.python.org/downloads/), activa la opción para añadir Python al `PATH` durante la instalación y abre una terminal nueva. También puedes comprobar el lanzador de Windows con:

```powershell
py -3.11 --version
```

En macOS/Linux, comprueba `python3 --version`.

### 4.2 Instalar uv (recomendado)

En Windows con `winget`:

```powershell
winget install --id=astral-sh.uv -e
```

Si `winget` no está disponible, sigue las instrucciones de instalación para tu sistema operativo en [docs.astral.sh/uv/getting-started/installation](https://docs.astral.sh/uv/getting-started/installation/). Cierra y vuelve a abrir la terminal después de instalarlo. Comprueba la instalación:

```powershell
uv --version
```

### 4.3 Crear el entorno virtual e instalar los paquetes

Desde la carpeta raíz del repositorio, ejecuta:

```powershell
uv sync
```

Este comando usa `pyproject.toml` y `uv.lock`, crea el entorno virtual local `.venv` si no existe e instala las dependencias del proyecto, incluidas las de desarrollo como `pytest`. La primera ejecución necesita conexión a Internet. Espera a que termine antes de ejecutar el servidor, las pruebas o el dashboard.

Comprueba que el Python del entorno quedó instalado:

```powershell
uv run python --version
```

El comando `uv run` ejecuta Python usando el entorno del proyecto. En Windows, el ejecutable de ese entorno está en `.venv\Scripts\python.exe`; en macOS/Linux, está en `.venv/bin/python`.

### Alternativa: preparar el entorno con pip

Usa esta alternativa si no vas a instalar uv. Primero asegúrate de tener Python 3.11 o superior. En PowerShell, desde la raíz del repositorio:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r Agentes\requirements.txt
```

Si `py -3.11` no existe pero `python --version` mostró Python 3.11 o superior, sustituye `py -3.11` por `python`. En macOS/Linux, los comandos equivalentes son:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r Agentes/requirements.txt
```

Después de instalar con pip, utiliza la ruta de Python de `.venv` en los pasos que siguen. No necesitas ejecutar `uv sync` también.

## 5. Abrir el proyecto correcto en Unity

1. Instala [Unity Hub](https://unity.com/download) e inícialo.
2. En Unity Hub, abre **Installs** y añade el editor **Unity 6000.6.8f1**. Si no aparece en la lista, búscalo en el archivo de versiones de Unity e instálalo desde Unity Hub.
   - Este proyecto declara paquetes de Unity 6 y URP en `escenario/Packages/manifest.json`; la versión del editor está guardada en `escenario/ProjectSettings/ProjectVersion.txt`.
   - Para ejecutar el proyecto dentro del editor no necesitas instalar módulos de compilación para otras plataformas.
3. En Unity Hub, pulsa **Add > Add project from disk** (el texto puede variar ligeramente según la versión de Hub).
4. Selecciona la carpeta **`Multiagentes-prototipo\escenario`**, no la carpeta raíz `Multiagentes-prototipo`, ni `Assets`, ni la carpeta `unity`.
5. Abre el proyecto con el editor **6000.6.8f1**.
6. La primera apertura puede tardar: Unity importa los assets, compila los scripts y resuelve/descarga paquetes. Mantén Unity abierto y espera a que termine. Si aparece una petición de confiar en el proyecto, confirma que es el repositorio que acabas de clonar antes de aceptarla.
7. En la ventana **Project** de Unity, abre `Assets > Scenes > Campo3D`. También puedes abrir el archivo `escenario/Assets/Scenes/Campo3D.unity` desde el explorador, pero asegúrate de que se abra en el editor de este proyecto.
8. Comprueba que la escena activa se llame **Campo3D**. Es la escena 3D configurada para la ejecución. `SampleScene` es la escena 2D original, no la escena principal descrita en esta guía.

> **No confundas las carpetas:** abre `escenario/` como proyecto en Unity. El servidor y los demás comandos de Python, en cambio, se ejecutan desde la carpeta raíz `Multiagentes-prototipo`.

## 6. Ejecutar el simulador 3D (Python y Unity)

La conexión entre Unity y Python usa el servidor local `http://127.0.0.1:5057`. Mantén Unity y Python en la misma computadora. El servidor debe permanecer activo durante la simulación.

### 6.1 Iniciar el servidor Python

1. Abre una **segunda ventana de PowerShell** (no cierres Unity).
2. Cambia a la carpeta raíz del repositorio que clonaste. Usa la ruta real de tu computadora; por ejemplo:

   ```powershell
   Set-Location "$HOME\Documents\Multiagentes-prototipo"
   ```

3. Si preparaste las dependencias con uv, inicia el servidor así:

   ```powershell
   uv run python Agentes\agentesPrueba.py
   ```

   Si preparaste el entorno con pip, usa:

   ```powershell
   .\.venv\Scripts\python.exe Agentes\agentesPrueba.py
   ```

   En macOS/Linux, para un entorno creado con uv o pip:

   ```bash
   .venv/bin/python Agentes/agentesPrueba.py
   ```

4. Deja esta terminal abierta. Cuando esté listo, debe mostrar un mensaje indicando que el servidor está activo en `http://127.0.0.1:5057/simulate`. No cierres esta ventana mientras uses la simulación.
5. Opcionalmente, abre otra terminal y confirma que responde:

   ```powershell
   Invoke-RestMethod http://127.0.0.1:5057/
   ```

   La respuesta debe indicar que el servidor está activo. También puedes abrir `http://127.0.0.1:5057/` en un navegador de la misma computadora.

### 6.2 Iniciar la simulación desde Unity

1. Vuelve a Unity y confirma que `Campo3D` es la escena activa.
2. Pulsa **Play** en la parte superior del editor.
3. En el menú del juego, elige el terreno, la cantidad de tractores (de 1 a 4), la estrategia y la **semilla**. La semilla define la topografía del terreno y la cantidad de obstáculos (entre 1 y 60). El relieve del terreno (plano, colinas o montañoso) se genera al arrancar: las colinas y montañas ya no son decorativas, forman parte del campo. Las estrategias son **Planificador**, **Zigzag (base)** y **BA\* 3D** (boustrophedon con clusters K-Means y A\* 3D).
4. Pulsa **COMENZAR**.
5. Unity solicita a Python los datos del escenario y la simulación; Python calcula los fotogramas y Unity los reproduce. Espera a que cargue si el escenario o el número de tractores hace que el cálculo tarde.
6. Para finalizar la sesión de juego, pulsa **Play** otra vez. Para parar el servidor Python, ve a su ventana de PowerShell y pulsa **Ctrl+C**.

**En Windows, inicia el servidor manualmente como se indicó arriba.** Aunque el editor tiene un intento de arranque automático, el código busca `.venv/bin/python`, ruta utilizada por macOS/Linux y no por un entorno virtual normal de Windows (`.venv\Scripts\python.exe`). La forma documentada y fiable en Windows es mantener el servidor manualmente en marcha antes de iniciar la simulación.

## 7. Usos opcionales de Python

Estos pasos no son necesarios para jugar la simulación 3D en Unity. Ejecútalos desde la raíz del repositorio; si usas pip en vez de uv, reemplaza `uv run` por `.\.venv\Scripts\python.exe`.

### Ejecutar las pruebas

Las pruebas están en `Agentes/tests`. En PowerShell:

```powershell
Set-Location .\Agentes
..\.venv\Scripts\python.exe -m pytest -q
```

O, desde la raíz y usando uv:

```powershell
uv run --directory Agentes python -m pytest -q
```

El comando termina indicando cuántas pruebas pasaron y si alguna falló. Si `pytest` no está instalado, vuelve a la raíz del repositorio y ejecuta `uv sync`, o instala las dependencias con pip siguiendo la sección 4.

### Ejecutar experimentos

Desde la raíz, este comando corre el conjunto predeterminado de experimentos y escribe los resultados en `resultados/`:

```powershell
uv run python experimentos.py
```

También puedes limitar repeticiones y bloques; por ejemplo:

```powershell
uv run python experimentos.py --repeticiones 3 --solo flota
```

### Ejecutar Q-Learning

```powershell
uv run python experimentos_qlearning.py
```

El resumen se guarda en `resultados/qlearning_resumen.json`; las gráficas, si se generan, se guardan bajo `resultados/figuras/`.

### Generar figuras y reporte

Genera primero las figuras:

```powershell
uv run python figuras.py
```

El generador del reporte técnico utiliza `python-docx`, que no forma parte de las dependencias base del proyecto. Para usarlo puntualmente con uv, instala el paquete solo para ese comando:

```powershell
uv run --with python-docx python reporte\generar_reporte.py
```

Si preparaste el entorno con pip, instala primero `python-docx` en ese entorno y luego ejecuta el script:

```powershell
.\.venv\Scripts\python.exe -m pip install python-docx
.\.venv\Scripts\python.exe reporte\generar_reporte.py
```

El reporte usa los datos de experimentos disponibles en `resultados/experimentos.csv`.

### Abrir el dashboard

```powershell
uv run streamlit run dashboard.py
```

Streamlit mostrará en la terminal una dirección local (normalmente `http://localhost:8501`). Ábrela en un navegador. El dashboard lee los resultados existentes de `resultados/`; para ver resultados de experimentos nuevos, ejecuta primero `experimentos.py`. Para detenerlo, pulsa **Ctrl+C** en la terminal donde corre Streamlit.

## 8. Problemas frecuentes

- **`git` o `uv` no se reconoce:** instala la herramienta, cierra la terminal y abre una nueva. Comprueba el comando con `git --version` o `uv --version`.
- **GitHub indica que no tienes acceso:** verifica que iniciaste sesión con la cuenta autorizada para el repositorio. Si es privado, solicita acceso a quien te compartió el enlace.
- **`uv sync` no encuentra Python:** instala Python 3.11 o posterior, vuelve a abrir la terminal y ejecuta otra vez `uv sync`. El archivo `.python-version` indica la versión mínima preferida para este proyecto.
- **Falla una importación de Python** (por ejemplo, `No module named ...`): confirma que estás en la raíz correcta y usa `uv sync`; después ejecuta los comandos con `uv run`. Si usas pip, activa el entorno correcto o invoca explícitamente `.venv\Scripts\python.exe`.
- **Unity no termina de abrir, muestra errores de compilación o faltan paquetes:** confirma que abriste la carpeta `escenario/` con Unity **6000.6.8f1**, espera a que Unity termine de importar y comprueba que haya conexión a Internet para resolver los paquetes del manifest. Revisa la ventana **Console** de Unity para ver el primer error completo.
- **Unity no puede conectar con Python:** confirma que la ventana del servidor sigue abierta y muestra que escucha en `127.0.0.1:5057`. Comprueba en el navegador o con `Invoke-RestMethod http://127.0.0.1:5057/`. Inicia el servidor desde la raíz del repositorio y luego vuelve a iniciar la simulación en Unity.
- **El puerto 5057 ya está ocupado:** revisa si ya tienes otra instancia del servidor abierta y detén esa instancia con **Ctrl+C** en su terminal. Si sigue ocupado, identifica qué aplicación está usando el puerto antes de detener procesos; no cierres procesos desconocidos.
- **El menú no aparece o se carga otra vista:** sal de **Play**, abre explícitamente `escenario/Assets/Scenes/Campo3D.unity` y pulsa **Play** de nuevo.
- **Los resultados del dashboard no cambian:** el dashboard muestra los archivos de `resultados/`; primero ejecuta los experimentos y luego recarga la página.

## 9. Dónde encontrar más información

- [`README.md`](README.md): descripción general, arquitectura y resultados del proyecto.
- [`DOCUMENTACION-3D.md`](DOCUMENTACION-3D.md): controles y explicación detallada de la escena 3D.
- [`ANALISIS.md`](ANALISIS.md): interpretación de los experimentos y limitaciones.
- [`RESPUESTA-QLEARNING.md`](RESPUESTA-QLEARNING.md): resultados y análisis de Q-Learning.
- `Agentes/requirements.txt` y `pyproject.toml`: dependencias de Python.
- `escenario/ProjectSettings/ProjectVersion.txt` y `escenario/Packages/manifest.json`: versión y paquetes de Unity.
