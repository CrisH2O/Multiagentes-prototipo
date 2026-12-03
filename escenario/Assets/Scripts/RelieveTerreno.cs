using System.IO;
using UnityEngine;

/// <summary>
/// Da relieve visible a los tres terrenos de Campo3D.
///
/// El heightmap de cada terreno (Assets/Texturas/heightmap_*.png) ya trae la
/// forma que calcula el modelo de Python, pero el TerrainData se generó con
/// solo 8 m de altura sobre un campo de 1000 m: las colinas y montañas se ven
/// casi planas. Aquí se reconstruye el TerrainData en tiempo de ejecución con
/// una escala vertical real (4 m / 55 m / 140 m) para que sí se formen.
///
/// El deposito se deja a la misma altura del escenario original (0.96 m) para
/// que la bodega y los tractores estáticos no queden enterrados o flotando.
/// El TerrainData se clona en memoria: no se modifica el asset del proyecto.
/// </summary>
public static class RelieveTerreno
{
    /// <summary>Altura del area plana del deposito en el escenario original.</summary>
    private const float AlturaPlataforma = 0.96f;

    /// <summary>Altura normalizada del plateau dentro del heightmap.</summary>
    private const float PlateauHeightmap = 0.12f;

    /// <summary>Margen sobre el pico mas alto para no saturar el heightmap.</summary>
    private const float MargenCumbre = 2f;

    // Objetos decorativos del escenario: hay que apoyarlos en el relieve.
    private static readonly string[] Decoracion =
    {
        "Arbol_01", "Arbol_02", "Arbol_03", "Roca_01", "Roca_02"
    };

    /// <summary>Apoya árboles y rocas decorativas en la superficie del terreno.</summary>
    public static void AjustarDecoracion(Terrain terreno)
    {
        if (terreno == null)
        {
            return;
        }

        foreach (string nombre in Decoracion)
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

    /// <summary>Altura vertical (metros) que corresponde a cada terreno.</summary>
    public static float AlturaPara(string terreno)
    {
        switch (terreno)
        {
            case "plano":
                return 4f;
            case "montanoso":
                return 140f;
            default:
                return 55f;
        }
    }

    /// <summary>
    /// Aplica el relieve a un terreno leyendo su PNG desde StreamingAssets.
    /// </summary>
    public static void Aplicar(Terrain terreno, string archivoHeightmap, float relieve)
    {
        if (terreno == null || string.IsNullOrEmpty(archivoHeightmap))
        {
            return;
        }

        string ruta = Path.Combine(
            Application.streamingAssetsPath, "terrenos", archivoHeightmap
        );

        if (!File.Exists(ruta))
        {
            Debug.LogWarning(
                "[RelieveTerreno] No existe el heightmap " + ruta +
                ". Corre: .venv/bin/python herramientas/generar_assets_3d.py"
            );
            return;
        }

        var textura = new Texture2D(2, 2, TextureFormat.RGBA32, false);

        if (!textura.LoadImage(File.ReadAllBytes(ruta)))
        {
            Debug.LogWarning("[RelieveTerreno] No se pudo leer " + ruta);
            Object.Destroy(textura);
            return;
        }

        Aplicar(terreno, textura, relieve);
        Object.Destroy(textura);
    }

    /// <summary>Aplica el relieve a un terreno a partir de una textura de alturas.</summary>
    public static void Aplicar(Terrain terreno, Texture2D heightmap, float relieve)
    {
        if (terreno == null || heightmap == null)
        {
            return;
        }

        TerrainData original = terreno.terrainData;

        if (original == null)
        {
            return;
        }

        bool eraCopiaEnMemoria =
            (original.hideFlags & HideFlags.DontSave) != 0;
        var datos = Object.Instantiate<TerrainData>(original);

        if (datos == null)
        {
            Debug.LogWarning("[RelieveTerreno] No se pudo clonar el TerrainData.");
            return;
        }

        datos.name = original.name + "_relieve";
        datos.hideFlags = HideFlags.DontSave;

        int resolucion = heightmap.width;

        if (heightmap.height != resolucion)
        {
            Debug.LogWarning("[RelieveTerreno] El heightmap debe ser cuadrado.");
            return;
        }

        datos.heightmapResolution = resolucion;

        float alturaTotal = AlturaPlataforma + relieve + MargenCumbre;
        datos.size = new Vector3(original.size.x, alturaTotal, original.size.z);

        Color[] pixeles = heightmap.GetPixels();
        float maximo = PlateauHeightmap;

        for (int i = 0; i < pixeles.Length; i++)
        {
            if (pixeles[i].grayscale > maximo)
            {
                maximo = pixeles[i].grayscale;
            }
        }

        float rango = Mathf.Max(0.001f, maximo - PlateauHeightmap);
        var alturas = new float[resolucion, resolucion];

        // Misma orientacion que usa Campo3DSceneBuilder: la fila 0 es z = -10.
        for (int z = 0; z < resolucion; z++)
        {
            for (int x = 0; x < resolucion; x++)
            {
                float gris = pixeles[z * resolucion + x].grayscale;
                float relativo = Mathf.Clamp01(
                    (gris - PlateauHeightmap) / rango
                );

                alturas[z, x] = (
                    AlturaPlataforma + relativo * relieve
                ) / alturaTotal;
            }
        }

        datos.SetHeights(0, 0, alturas);
        terreno.terrainData = datos;

        // El collider guarda su propia referencia al TerrainData.
        var colisionador = terreno.GetComponent<TerrainCollider>();

        if (colisionador != null)
        {
            colisionador.terrainData = datos;
        }

        // Si el terreno ya tenia una copia en memoria de una corrida previa,
        // liberarla para no acumular TerrainData de 513x513.
        if (eraCopiaEnMemoria)
        {
            Object.Destroy(original);
        }
    }
}
