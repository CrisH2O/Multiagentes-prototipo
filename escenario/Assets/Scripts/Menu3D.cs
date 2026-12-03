using UnityEngine;

/// <summary>
/// Menu inicial de la escena 3D, equivalente al de la version 2D:
/// elegir terreno, cantidad de tractores, estrategia y semilla.
///
/// La semilla define la topografia del terreno y la cantidad de obstaculos
/// (de 1 a 60). El relieve se reconstruye al iniciar con el heightmap que
/// genera el servidor para esa semilla (RelieveTerreno).
/// </summary>
public class Menu3D : MonoBehaviour
{
    public Simulacion3D simulacion;
    public Terrain[] terrenos;

    private readonly string[] etiquetasTerreno = { "Plano", "Colinas", "Montañoso" };
    private readonly string[] clavesTerreno = { "plano", "colinas", "montanoso" };
    private readonly string[] etiquetasEstrategia = { "Planificador", "Zigzag", "BA* 3D" };
    private readonly string[] clavesEstrategia = { "greedy", "zigzag", "boustrophedon" };

    // Heightmap y altura real (metros) de cada terreno, en el mismo orden
    // que etiquetasTerreno.
    private static readonly string[] archivosHeightmap =
    {
        "heightmap_plano.png",
        "heightmap_colinas.png",
        "heightmap_montanoso.png"
    };

    private int terrenoElegido = 1;
    private int agentes = 3;
    private int estrategiaElegida;
    private string textoSemilla = "3";
    private float ultimoInicio = -10f;
    private string aviso;
    private float avisoHasta;

    private bool conflicto;
    private bool visible = true;
    private GUIStyle estilo;
    private GUIStyle boton;
    private GUIStyle titulo;
    private GUIStyle centrado;

    void Start()
    {
        GenerarRelieves();

        string[] argumentos = System.Environment.GetCommandLineArgs();
        int posSemilla = System.Array.IndexOf(argumentos, "-semilla");

        if (posSemilla >= 0 && posSemilla + 1 < argumentos.Length &&
            int.TryParse(argumentos[posSemilla + 1], out int numSemilla))
        {
            textoSemilla = Mathf.Clamp(numSemilla, 0, 999).ToString();
        }

        ActivarTerreno();

        if (System.Array.IndexOf(argumentos, "-autoiniciar") >= 0)
        {
            Iniciar();
        }
        else if (System.Array.IndexOf(argumentos, "-capturas") >= 0)
        {
            StartCoroutine(CapturarMenu());
        }
    }

    private System.Collections.IEnumerator CapturarMenu()
    {
        yield return new WaitForSeconds(1.5f);
        ScreenCapture.CaptureScreenshot("/tmp/menu_campo3d.png");
        yield return new WaitForSeconds(0.5f);
        Application.Quit(0);
    }

    /// <summary>
    /// Reconstruye los tres terrenos con su altura real. Sin esto el campo
    /// se ve plano: el TerrainData original solo tiene 8 m de alto.
    /// </summary>
    private void GenerarRelieves()
    {
        if (terrenos == null)
        {
            return;
        }

        for (int i = 0; i < terrenos.Length && i < archivosHeightmap.Length; i++)
        {
            RelieveTerreno.Aplicar(
                terrenos[i], archivosHeightmap[i],
                RelieveTerreno.AlturaPara(clavesTerreno[i])
            );
        }
    }

    private void ActivarTerreno()
    {
        if (terrenos == null)
        {
            return;
        }

        for (int i = 0; i < terrenos.Length; i++)
        {
            if (terrenos[i] != null)
            {
                terrenos[i].gameObject.SetActive(i == terrenoElegido);
            }
        }

        if (terrenos != null && terrenoElegido < terrenos.Length)
        {
            RelieveTerreno.AjustarDecoracion(terrenos[terrenoElegido]);
        }
    }

    private bool EnVivo { get { return simulacion != null && simulacion.EnVivo; } }

    /// <summary>
    /// Activa el terreno con esa clave y lo devuelve (null si no existe: se
    /// queda el actual). Lo usa el modo en vivo, donde el terreno lo decide
    /// la sesion y no el menu.
    /// </summary>
    public Terrain UsarTerreno(string clave)
    {
        int indice = System.Array.IndexOf(clavesTerreno, clave);

        if (terrenos == null || indice < 0 || indice >= terrenos.Length)
        {
            return null;
        }

        terrenoElegido = indice;
        ActivarTerreno();
        return terrenos[indice];
    }

    /// <summary>Ya hay una sesion corriendo: preguntar si se reemplaza.</summary>
    public void MostrarConflicto()
    {
        conflicto = true;
        visible = true;
    }

    private void VerSesionActiva()
    {
        conflicto = false;
        visible = false;
        simulacion.SeguirSesionActiva();
    }

    private void Iniciar(bool reemplazar = false)
    {
        // Rate limit: no permitir lanzar corridas mas rapido que 1 cada 1.5 s
        if (Time.unscaledTime - ultimoInicio < 1.5f)
        {
            aviso = "Espera un momento antes de iniciar otra corrida.";
            avisoHasta = Time.unscaledTime + 2f;
            return;
        }

        ultimoInicio = Time.unscaledTime;

        visible = false;
        conflicto = false;
        ActivarTerreno();

        if (simulacion == null)
        {
            return;
        }

        simulacion.terreno = terrenos != null && terrenoElegido < terrenos.Length
            ? terrenos[terrenoElegido]
            : null;

        int semilla = Semilla();

        simulacion.IniciarCon(
            clavesTerreno[terrenoElegido],
            agentes,
            clavesEstrategia[estrategiaElegida],
            ObstaculosParaSemilla(semilla),
            semilla,
            reemplazar
        );
    }

    /// <summary>Vuelve a abrir el menu (por ejemplo desde el HUD).</summary>
    public void Mostrar()
    {
        visible = true;
    }

    private void OnGUI()
    {
        CrearEstilos();

        if (!visible)
        {
            if (GUI.Button(
                    new Rect(Screen.width - 128f, Screen.height - 44f, 116f, 30f),
                    "Menú", boton))
            {
                visible = true;
            }

            return;
        }

        float ancho = 460f;
        float alto = 440f;
        var panel = new Rect(
            (Screen.width - ancho) / 2f, (Screen.height - alto) / 2f, ancho, alto
        );

        GUI.Box(panel, GUIContent.none, estilo);

        float x = panel.x + 24f;
        float y = panel.y + 16f;

        GUI.Label(new Rect(x, y, ancho - 48f, 34f), "SIMULACIÓN 3D", titulo);
        y += 44f;

        // --- Terreno ---
        GUI.Label(new Rect(x, y, ancho - 48f, 22f), "SELECCIONAR TERRENO");
        y += 24f;

        for (int i = 0; i < etiquetasTerreno.Length; i++)
        {
            var rect = new Rect(x + i * 140f, y, 132f, 32f);
            string etiqueta = terrenoElegido == i
                ? "> " + etiquetasTerreno[i] + " <"
                : etiquetasTerreno[i];

            if (GUI.Button(rect, etiqueta, boton))
            {
                terrenoElegido = i;
                ActivarTerreno();
            }
        }

        y += 42f;

        // --- Tractores ---
        GUI.Label(
            new Rect(x, y, ancho - 48f, 22f),
            "TRACTORES: " + agentes
        );

        y += 24f;

        if (GUI.Button(new Rect(x, y, 56f, 30f), "-", boton))
        {
            agentes = Mathf.Max(1, agentes - 1);
        }

        if (GUI.Button(new Rect(x + 64f, y, 56f, 30f), "+", boton))
        {
            agentes = Mathf.Min(4, agentes + 1);
        }

        y += 40f;

        // --- Estrategia ---
        GUI.Label(new Rect(x, y, ancho - 48f, 22f), "ESTRATEGIA");
        y += 24f;

        for (int i = 0; i < etiquetasEstrategia.Length; i++)
        {
            var rect = new Rect(x + i * 140f, y, 132f, 32f);
            string etiqueta = estrategiaElegida == i
                ? "> " + etiquetasEstrategia[i] + " <"
                : etiquetasEstrategia[i];

            if (GUI.Button(rect, etiqueta, boton))
            {
                estrategiaElegida = i;
            }
        }

        y += 42f;

        // --- Semilla: define topografia y cantidad de obstaculos ---
        GUI.Label(new Rect(x, y, ancho - 48f, 22f), "SEMILLA (0 a 999)");
        y += 24f;

        textoSemilla = CampoNumero(
            new Rect(x, y, 120f, 30f), textoSemilla, 3
        );

        if (GUI.Button(new Rect(x + 130f, y, 140f, 30f), "Aleatoria", boton))
        {
            textoSemilla = Random.Range(0, 1000).ToString();
        }

        y += 34f;

        GUI.Label(
            new Rect(x, y, ancho - 48f, 22f),
            "OBSTÁCULOS: " + ObstaculosParaSemilla(Semilla()) + " (según semilla)"
        );

        y += 40f;

        // --- Iniciar ---
        if (EnVivo)
        {
            GUI.Label(
                new Rect(x, y, ancho - 48f, 22f),
                "VELOCIDAD 1:" + simulacion.EscalaActual + " (tecla T)"
            );
            y += 24f;

            if (conflicto)
            {
                GUI.Label(
                    new Rect(x, y - 2f, ancho - 48f, 22f),
                    "Ya hay una sesión corriendo. ¿Reemplazarla?", centrado
                );
                y += 22f;

                if (GUI.Button(new Rect(x, y, 186f, 36f), "Reemplazar", boton))
                {
                    Iniciar(true);
                }

                if (GUI.Button(new Rect(x + 206f, y, 186f, 36f), "Ver la activa", boton))
                {
                    VerSesionActiva();
                }

                y += 42f;

                if (GUI.Button(new Rect(x, y, ancho - 48f, 28f), "Cancelar", boton))
                {
                    conflicto = false;
                }

                DibujarAviso(x, y + 30f, ancho);
                return;
            }

            if (GUI.Button(
                    new Rect(x, y + 50f, ancho - 48f, 36f), "VER SESIÓN ACTIVA", boton))
            {
                VerSesionActiva();
                return;
            }
        }

        if (GUI.Button(new Rect(x, y, ancho - 48f, 44f), "INICIAR", boton))
        {
            Iniciar();
        }

        DibujarAviso(x, y + (EnVivo ? 90f : 50f), ancho);
    }

    private void DibujarAviso(float x, float y, float ancho)
    {
        if (!string.IsNullOrEmpty(aviso) && Time.unscaledTime < avisoHasta)
        {
            GUI.Label(new Rect(x, y, ancho - 48f, 24f), aviso, centrado);
        }
    }

    /// <summary>Campo de texto que solo acepta digitos.</summary>
    private string CampoNumero(Rect rect, string texto, int maximoDigitos)
    {
        string escrito = GUI.TextField(rect, texto ?? string.Empty, maximoDigitos, boton);
        string soloDigitos = string.Empty;

        foreach (char caracter in escrito)
        {
            if (char.IsDigit(caracter))
            {
                soloDigitos += caracter;
            }
        }

        return soloDigitos;
    }

    private int Semilla()
    {
        return int.TryParse(textoSemilla, out int valor)
            ? Mathf.Clamp(valor, 0, 999)
            : 3;
    }

    /// <summary>
    /// Misma regla que escenarios.obstaculos_para_semilla: 1 a 60
    /// obstaculos deterministas para cada semilla.
    /// </summary>
    public static int ObstaculosParaSemilla(int semilla)
    {
        long mezcla = ((long)semilla * 2654435761L + 1013904223L) & 0x7FFFFFFFL;
        return 1 + (int)(mezcla % 60L);
    }

    /// <summary>Selector [-] valor [+] que modifica una variable.</summary>
    private void Paso(float x, float y, ref int valor, int paso, int minimo, int maximo)
    {
        if (GUI.Button(new Rect(x, y, 48f, 30f), "-", boton))
        {
            valor = Mathf.Max(minimo, valor - paso);
        }

        GUI.Label(new Rect(x + 54f, y, 50f, 30f), valor.ToString(), centrado);

        if (GUI.Button(new Rect(x + 110f, y, 48f, 30f), "+", boton))
        {
            valor = Mathf.Min(maximo, valor + paso);
        }
    }

    private void CrearEstilos()
    {
        if (estilo != null)
        {
            return;
        }

        estilo = new GUIStyle(GUI.skin.box)
        {
            padding = new RectOffset(12, 12, 12, 12)
        };

        boton = new GUIStyle(GUI.skin.button)
        {
            fontSize = 14
        };

        titulo = new GUIStyle(GUI.skin.label)
        {
            fontSize = 20,
            fontStyle = FontStyle.Bold,
            alignment = TextAnchor.MiddleCenter
        };

        centrado = new GUIStyle(GUI.skin.label)
        {
            alignment = TextAnchor.MiddleCenter,
            fontSize = 14
        };
    }
}
