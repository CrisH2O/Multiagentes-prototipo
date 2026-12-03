// Texture Pack para Campo3D.
// Menu: Herramientas > Texture Pack > Aplicar texture pack
//
// Que hace:
//  1. Configura las texturas del terreno para que no se vean pixeladas ni con
//     patrones raros a lo lejos (mipmaps, filtro trilinear, anisotropico x16).
//  2. Asigna normal maps a las capas del terreno (surcos y pasto con relieve) y
//     ajusta el tamano de repeticion para que el pasto no se vea repetido.
//  3. Pone el shader de viento (TexturePack/FollajeViento) a las hojas de los arboles.
//  4. Reconstruye el post-proceso (bloom, tonemapping ACES, color, vineta).
//  5. Ajusta niebla, luz ambiental, sol y cielo de la escena Campo3D.
//
// Para deshacer: en la terminal, `git checkout -- escenario` y borrar Assets/TexturePack.
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;

public static class AplicarTexturePack
{
    private const string RutaEscena = "Assets/Scenes/Campo3D.unity";
    private const string RutaPerfil = "Assets/Settings/PerfilCampo3D.asset";
    private const string Texturas = "Assets/Texturas/";
    private const string Terreno = "Assets/Terreno/";

    [MenuItem("Herramientas/Texture Pack/Aplicar texture pack")]
    public static void Aplicar()
    {
        if (EditorApplication.isPlaying)
        {
            EditorUtility.DisplayDialog("Texture Pack", "Deten el Play antes de aplicar el texture pack.", "OK");
            return;
        }

        AssetDatabase.Refresh();

        ConfigurarTextura(Texturas + "cesped.png", false);
        ConfigurarTextura(Texturas + "tierra.png", false);
        ConfigurarTextura(Texturas + "sembrado.png", false);
        ConfigurarTextura(Texturas + "cesped_normal.png", true);
        ConfigurarTextura(Texturas + "tierra_normal.png", true);
        ConfigurarTextura(Texturas + "sembrado_normal.png", true);

        ConfigurarCapa("CapaCesped", "cesped_normal.png", 14f, 0.4f, 0f);
        ConfigurarCapa("CapaTierra", "tierra_normal.png", 8f, 0.7f, 0f);
        // El sembrado sigue midiendo 25 m: una repeticion = una celda de la rejilla.
        ConfigurarCapa("CapaSembrado", "sembrado_normal.png", 25f, 1.0f, 0f);

        ConfigurarMateriales();
        ConfigurarPostProceso();
        AssetDatabase.SaveAssets();

        ConfigurarEscena();

        Debug.Log("[TexturePack] Listo. Dale Play para verlo.");
        EditorUtility.DisplayDialog("Texture Pack", "Texture pack aplicado. Dale Play para verlo.", "OK");
    }

    private static void ConfigurarTextura(string ruta, bool esNormal)
    {
        var importer = AssetImporter.GetAtPath(ruta) as TextureImporter;
        if (importer == null)
        {
            Debug.LogWarning("[TexturePack] No se encontro " + ruta);
            return;
        }

        importer.textureType = esNormal ? TextureImporterType.NormalMap : TextureImporterType.Default;
        importer.sRGBTexture = !esNormal;
        importer.mipmapEnabled = true;
        importer.filterMode = FilterMode.Trilinear;
        importer.anisoLevel = 16;
        importer.wrapMode = TextureWrapMode.Repeat;
        importer.maxTextureSize = 2048;
        importer.textureCompression = TextureImporterCompression.CompressedHQ;
        importer.SaveAndReimport();
    }

    private static void ConfigurarCapa(string nombre, string normal, float tile, float fuerzaNormal, float brillo)
    {
        var capa = AssetDatabase.LoadAssetAtPath<TerrainLayer>(Terreno + nombre + ".terrainlayer");
        if (capa == null)
        {
            Debug.LogWarning("[TexturePack] No se encontro la capa " + nombre);
            return;
        }

        capa.tileSize = new Vector2(tile, tile);
        capa.normalMapTexture = AssetDatabase.LoadAssetAtPath<Texture2D>(Texturas + normal);
        capa.normalScale = fuerzaNormal;
        capa.smoothness = brillo;
        EditorUtility.SetDirty(capa);

        // Brillo constante (no desde el canal alfa de la textura): si no, el terreno se ve como espejo.
        var serializado = new SerializedObject(capa);
        var fuente = serializado.FindProperty("m_SmoothnessSource");
        if (fuente != null)
        {
            fuente.intValue = 0;
            serializado.ApplyModifiedPropertiesWithoutUndo();
        }
    }

    private static void ConfigurarMateriales()
    {
        var hoja = AssetDatabase.LoadAssetAtPath<Material>("Assets/Materials/Hoja.mat");
        var viento = Shader.Find("TexturePack/FollajeViento");
        if (hoja != null && viento != null)
        {
            hoja.shader = viento;
            hoja.SetColor("_BaseColor", new Color(0.22f, 0.42f, 0.16f));
            hoja.SetColor("_ColorPuntas", new Color(0.52f, 0.66f, 0.24f));
            hoja.SetColor("_ColorSombra", new Color(0.08f, 0.16f, 0.08f));
            hoja.SetFloat("_FuerzaViento", 0.12f);
            hoja.SetFloat("_VelocidadViento", 1.3f);
            hoja.enableInstancing = true;
            EditorUtility.SetDirty(hoja);
        }
        else
        {
            Debug.LogWarning("[TexturePack] No se pudo asignar el shader de viento a Hoja.mat.");
        }

        AjustarLit("Assets/Materials/Corteza.mat", new Color(0.33f, 0.23f, 0.15f), 0.08f);
        AjustarLit("Assets/Materials/Roca.mat", new Color(0.50f, 0.48f, 0.45f), 0.22f);

        // Pasto de fuera del campo (plano de 8 km): repeticion cada ~20 m y con relieve.
        var pastoBase = AssetDatabase.LoadAssetAtPath<Material>("Assets/Materials/CespedBase.mat");
        if (pastoBase != null)
        {
            pastoBase.SetTextureScale("_BaseMap", new Vector2(400f, 400f));
            var normalPasto = AssetDatabase.LoadAssetAtPath<Texture2D>(Texturas + "cesped_normal.png");
            if (normalPasto != null && pastoBase.HasProperty("_BumpMap"))
            {
                pastoBase.SetTexture("_BumpMap", normalPasto);
                pastoBase.SetTextureScale("_BumpMap", new Vector2(400f, 400f));
                pastoBase.SetFloat("_BumpScale", 0.4f);
                pastoBase.EnableKeyword("_NORMALMAP");
            }
            pastoBase.SetColor("_BaseColor", new Color(0.92f, 0.95f, 0.90f));
            pastoBase.SetFloat("_Smoothness", 0f);
            EditorUtility.SetDirty(pastoBase);
        }

        var cielo = AssetDatabase.LoadAssetAtPath<Material>("Assets/Materials/Cielo.mat");
        if (cielo != null)
        {
            cielo.SetColor("_ColorArriba", new Color(0.13f, 0.33f, 0.68f));
            cielo.SetColor("_ColorHorizonte", new Color(0.70f, 0.83f, 0.95f));
            cielo.SetColor("_ColorAbajo", new Color(0.40f, 0.44f, 0.36f));
            cielo.SetFloat("_Potencia", 2.2f);
            EditorUtility.SetDirty(cielo);
        }
    }

    private static void AjustarLit(string ruta, Color color, float suavidad)
    {
        var material = AssetDatabase.LoadAssetAtPath<Material>(ruta);
        if (material == null) return;
        if (material.HasProperty("_BaseColor")) material.SetColor("_BaseColor", color);
        if (material.HasProperty("_Smoothness")) material.SetFloat("_Smoothness", suavidad);
        EditorUtility.SetDirty(material);
    }

    private static void ConfigurarPostProceso()
    {
        var perfil = AssetDatabase.LoadAssetAtPath<VolumeProfile>(RutaPerfil);
        if (perfil == null)
        {
            perfil = ScriptableObject.CreateInstance<VolumeProfile>();
            AssetDatabase.CreateAsset(perfil, RutaPerfil);
        }

        // El perfil original tenia componentes vacios (null): se limpian.
        perfil.components.RemoveAll(c => c == null);

        var bloom = Obtener<Bloom>(perfil);
        bloom.threshold.Override(1.4f);
        bloom.intensity.Override(0.2f);
        bloom.scatter.Override(0.6f);

        var tonemap = Obtener<Tonemapping>(perfil);
        tonemap.mode.Override(TonemappingMode.ACES);

        var color = Obtener<ColorAdjustments>(perfil);
        color.postExposure.Override(0.5f);
        color.contrast.Override(10f);
        color.saturation.Override(14f);

        var balance = Obtener<WhiteBalance>(perfil);
        balance.temperature.Override(3f);

        var vineta = Obtener<Vignette>(perfil);
        vineta.intensity.Override(0.22f);
        vineta.smoothness.Override(0.45f);

        EditorUtility.SetDirty(perfil);
    }

    private static T Obtener<T>(VolumeProfile perfil) where T : VolumeComponent
    {
        if (!perfil.TryGet(out T componente))
        {
            componente = perfil.Add<T>(false);
            componente.name = typeof(T).Name;
            componente.hideFlags = HideFlags.HideInInspector | HideFlags.HideInHierarchy;
            AssetDatabase.AddObjectToAsset(componente, perfil);
        }

        componente.active = true;
        return componente;
    }

    private static void ConfigurarEscena()
    {
        var escena = EditorSceneManager.GetActiveScene();
        if (escena.path != RutaEscena)
        {
            if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo()) return;
            escena = EditorSceneManager.OpenScene(RutaEscena);
        }

        // Niebla mas ligera: antes tapaba casi todo el campo.
        RenderSettings.fog = true;
        RenderSettings.fogMode = FogMode.ExponentialSquared;
        RenderSettings.fogDensity = 0.0001f;
        RenderSettings.fogColor = new Color(0.70f, 0.80f, 0.90f);

        RenderSettings.ambientMode = AmbientMode.Trilight;
        RenderSettings.ambientSkyColor = new Color(0.55f, 0.66f, 0.82f);
        RenderSettings.ambientEquatorColor = new Color(0.44f, 0.47f, 0.40f);
        RenderSettings.ambientGroundColor = new Color(0.22f, 0.20f, 0.16f);

        foreach (var luz in Object.FindObjectsByType<Light>(FindObjectsInactive.Include, FindObjectsSortMode.None))
        {
            if (luz.type != LightType.Directional) continue;
            luz.transform.rotation = Quaternion.Euler(40f, -35f, 0f);
            luz.intensity = 1.6f;
            luz.color = new Color(1f, 0.93f, 0.82f);
            luz.shadows = LightShadows.Soft;
            luz.shadowStrength = 0.85f;
            EditorUtility.SetDirty(luz);
        }

        var perfil = AssetDatabase.LoadAssetAtPath<VolumeProfile>(RutaPerfil);
        foreach (var volumen in Object.FindObjectsByType<Volume>(FindObjectsInactive.Include, FindObjectsSortMode.None))
        {
            volumen.isGlobal = true;
            volumen.sharedProfile = perfil;
            EditorUtility.SetDirty(volumen);
        }

        foreach (var camara in Object.FindObjectsByType<Camera>(FindObjectsInactive.Include, FindObjectsSortMode.None))
        {
            var datos = camara.GetUniversalAdditionalCameraData();
            datos.renderPostProcessing = true;
            datos.antialiasing = AntialiasingMode.SubpixelMorphologicalAntiAliasing;
            EditorUtility.SetDirty(datos);
        }

        // A lo lejos el terreno usaba una textura de baja resolucion (basemap): se aleja.
        foreach (var terreno in Object.FindObjectsByType<Terrain>(FindObjectsInactive.Include, FindObjectsSortMode.None))
        {
            terreno.basemapDistance = 3000f;
            EditorUtility.SetDirty(terreno);
        }

        EditorSceneManager.MarkSceneDirty(escena);
        EditorSceneManager.SaveScene(escena);
    }
}
