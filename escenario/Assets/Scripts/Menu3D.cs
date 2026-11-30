using UnityEngine;

/// <summary>
/// Menu inicial de la escena 3D, equivalente al de la version 2D:
/// elegir terreno, cantidad de tractores y estrategia antes de simular.
///
/// El relieve de cada terreno se genera al arrancar (RelieveTerreno) y la
/// semilla es fija: ya no se piden obstaculos porque las colinas y montañas
/// del propio terreno son el unico relieve que importa.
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

    private static readonly float[] relieves = { 4f, 55f, 140f };

    // Objetos decorativos del escenario: hay que subirlos al nuevo relieve.
    private static readonly string[] decoracion =
    {
        "Arbol_01", "Arbol_02", "Arbol_03", "Roca_01", "Roca_02"
    };

    private int terrenoElegido = 1;
    private int agentes = 3;
    private int estrategiaElegida;
    private int semilla = 3;
    private float ultimoInicio = -10f;
    private string aviso;
    private float avisoHasta;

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
            semilla = Mathf.Clamp(numSemilla, 0, 999);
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
            float relieve = i < relieves.Length ? relieves[i] : 55f;
            RelieveTerreno.Aplicar(terrenos[i], archivosHeightmap[i], relieve);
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

        AjustarDecoracion();
    }

    /// <summary>
    /// Sube arboles y rocas decorativas a la superficie del terreno activo.
    /// </summary>
    private void AjustarDecoracion()
    {
        if (terrenos == null || terrenoElegido >= terrenos.Length)
        {
            return;
        }

        Terrain terreno = terrenos[terrenoElegido];

        if (terreno == null)
        {
            return;
        }

        foreach (string nombre in decoracion)
        {
            GameObject objeto = GameObject.Find(nombre);

            if (objeto == null)
            {
                continue;
            }

            Vector3 posicion = objeto.transform.position;
            posicion.y = terreno.SampleHeight(
                new Vector3(posicion.x, 0f, posicion.z)
            );

            objeto.transform.position = posicion;
        }
    }

    private void Iniciar()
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
        ActivarTerreno();

        if (simulacion == null)
        {
            return;
        }

        simulacion.terreno = terrenos != null && terrenoElegido < terrenos.Length
            ? terrenos[terrenoElegido]
            : null;

        simulacion.IniciarCon(
            clavesTerreno[terrenoElegido],
            agentes,
            clavesEstrategia[estrategiaElegida],
            0,
            semilla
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
        float alto = 420f;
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

        // --- Iniciar ---
        if (GUI.Button(new Rect(x, y, ancho - 48f, 44f), "INICIAR", boton))
        {
            Iniciar();
        }

        if (!string.IsNullOrEmpty(aviso) && Time.unscaledTime < avisoHasta)
        {
            GUI.Label(new Rect(x, y + 50f, ancho - 48f, 24f), aviso, centrado);
        }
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
