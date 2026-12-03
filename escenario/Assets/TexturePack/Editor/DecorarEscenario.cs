// Decoracion del escenario de Campo3D (no toca la simulacion ni el algoritmo).
// Menu: Herramientas > Texture Pack > Decorar escenario
//
// Genera fuera del campo de 1 km x 1 km:
//   montanas a lo lejos, bosques (pinos y arboles frondosos), arbustos, rocas,
//   una cerca de madera alrededor del campo, una granja (granero, silos, casa,
//   pacas), un camino de tierra y un lago.
// Ademas: cielo con nubes, pasto sin brillo ni repeticion, sombras suaves en
// cascadas, oclusion ambiental (SSAO) y ajuste de color.
//
// Todo queda dentro del objeto "DECORACION" de la escena y los modelos en
// Assets/TexturePack/Generado. Se puede volver a ejecutar: borra lo anterior.
using System;
using System.Collections.Generic;
using System.Reflection;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;
using Object = UnityEngine.Object;

public static class DecorarEscenario
{
    private const string Carpeta = "Assets/TexturePack/Generado";
    private const string RutaEscena = "Assets/Scenes/Campo3D.unity";
    private const string RutaPerfil = "Assets/Settings/PerfilCampo3D.asset";

    private const float LimiteCampo = 545f;     // nada se pone dentro de este cuadrado
    private const float RadioCerca = 516f;      // la cerca rodea al campo (que mide +-500)
    private const float RadioDecoracion = 1720f;
    private const float RadioMontanas = 1750f;
    private const float RadioMontanasFin = 2950f;
    private const float TamanoBloque = 400f;

    private static readonly Vector2 Granja = new Vector2(-790f, -520f);
    private static readonly Vector2 Lago = new Vector2(1000f, -950f);
    private static readonly Vector2 RadiosLago = new Vector2(230f, 150f);

    private static readonly Color Horizonte = new Color(0.72f, 0.82f, 0.92f);
    private static readonly Color ColorBruma = new Color(0.66f, 0.75f, 0.85f);

    private static System.Random azar;
    private static float suelo;
    private static List<Vector2> camino;

    [MenuItem("Herramientas/Texture Pack/Decorar escenario")]
    public static void Decorar()
    {
        if (EditorApplication.isPlaying)
        {
            EditorUtility.DisplayDialog("Decorar escenario", "Deten el Play antes de decorar.", "OK");
            return;
        }

        var escena = EditorSceneManager.GetActiveScene();
        if (escena.path != RutaEscena)
        {
            if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo()) return;
            escena = EditorSceneManager.OpenScene(RutaEscena);
        }

        try
        {
            AssetDatabase.Refresh();
            Progreso("Preparando", 0.02f);
            PrepararCarpeta();

            var matPaisaje = CrearMaterial("MatPaisaje", 0f);
            var matVegetacion = CrearMaterial("MatVegetacion", 0.55f);
            var matAgua = CrearAgua();

            var anterior = GameObject.Find("DECORACION");
            if (anterior != null) Object.DestroyImmediate(anterior);

            var campoBase = GameObject.Find("CampoBase");
            suelo = campoBase != null ? campoBase.transform.position.y : 0.95f;
            azar = new System.Random(2026);
            camino = CalcularCamino();
            PrepararIcosfera();

            var raiz = new GameObject("DECORACION").transform;

            Progreso("Montanas", 0.1f);
            CrearMontanas(raiz, matPaisaje);
            Progreso("Camino y lago", 0.2f);
            CrearCamino(raiz, matPaisaje);
            CrearLago(raiz, matAgua, matPaisaje);
            Progreso("Cerca", 0.3f);
            CrearCerca(raiz, matPaisaje);
            Progreso("Granja", 0.4f);
            CrearGranja(raiz, matPaisaje, matVegetacion);
            Progreso("Bosques", 0.5f);
            CrearVegetacion(raiz, matVegetacion);

            Progreso("Cielo, pasto e iluminacion", 0.85f);
            ConfigurarSuelo();
            ConfigurarCielo();
            ConfigurarCalidad();
            ConfigurarPostProceso();

            foreach (var camara in Object.FindObjectsByType<Camera>(FindObjectsInactive.Include, FindObjectsSortMode.None))
            {
                camara.farClipPlane = 9000f;
                EditorUtility.SetDirty(camara);
            }

            DynamicGI.UpdateEnvironment();
            AssetDatabase.SaveAssets();
            EditorSceneManager.MarkSceneDirty(escena);
            EditorSceneManager.SaveScene(escena);
        }
        finally
        {
            EditorUtility.ClearProgressBar();
        }

        Debug.Log("[Decoracion] Listo. Dale Play para verlo.");
        EditorUtility.DisplayDialog("Decorar escenario", "Escenario decorado. Dale Play para verlo.", "OK");
    }

    private static void Progreso(string texto, float valor)
    {
        EditorUtility.DisplayProgressBar("Decorando escenario", texto, valor);
    }

    // ------------------------------------------------------------------ assets

    private static void PrepararCarpeta()
    {
        if (!AssetDatabase.IsValidFolder("Assets/TexturePack"))
            AssetDatabase.CreateFolder("Assets", "TexturePack");

        if (AssetDatabase.IsValidFolder(Carpeta))
        {
            foreach (var guid in AssetDatabase.FindAssets("", new[] { Carpeta }))
                AssetDatabase.DeleteAsset(AssetDatabase.GUIDToAssetPath(guid));
        }
        else
        {
            AssetDatabase.CreateFolder("Assets/TexturePack", "Generado");
        }
    }

    private static Material CrearMaterial(string nombre, float viento)
    {
        var shader = Shader.Find("TexturePack/Paisaje");
        if (shader == null) shader = Shader.Find("Universal Render Pipeline/Unlit");
        var material = new Material(shader) { name = nombre };
        if (material.HasProperty("_Viento")) material.SetFloat("_Viento", viento);
        if (material.HasProperty("_ColorBruma")) material.SetColor("_ColorBruma", ColorBruma);
        if (material.HasProperty("_DensidadBruma")) material.SetFloat("_DensidadBruma", 0.0002f);
        if (material.HasProperty("_BrumaMaxima")) material.SetFloat("_BrumaMaxima", 0.7f);
        AssetDatabase.CreateAsset(material, Carpeta + "/" + nombre + ".mat");
        return material;
    }

    private static Material CrearAgua()
    {
        var material = new Material(Shader.Find("Universal Render Pipeline/Lit")) { name = "MatAgua" };
        material.SetColor("_BaseColor", new Color(0.07f, 0.17f, 0.21f));
        material.SetFloat("_Smoothness", 0.94f);
        material.SetFloat("_Metallic", 0f);
        AssetDatabase.CreateAsset(material, Carpeta + "/MatAgua.mat");
        return material;
    }

    private static GameObject CrearObjeto(Transform padre, string nombre, Malla malla, Material material, bool sombras)
    {
        if (malla.Vertices == 0) return null;
        var mesh = malla.Construir(nombre);
        AssetDatabase.CreateAsset(mesh, Carpeta + "/" + nombre + ".asset");

        var objeto = new GameObject(nombre);
        objeto.transform.SetParent(padre, false);
        objeto.AddComponent<MeshFilter>().sharedMesh = mesh;
        var render = objeto.AddComponent<MeshRenderer>();
        render.sharedMaterial = material;
        render.shadowCastingMode = sombras ? ShadowCastingMode.On : ShadowCastingMode.Off;
        render.receiveShadows = true;
        return objeto;
    }

    // ------------------------------------------------------------------ utilidades

    private static float R(float a, float b) => a + (float)azar.NextDouble() * (b - a);

    private static Color Variar(Color c, float cantidad)
    {
        float k = 1f + R(-cantidad, cantidad);
        return new Color(c.r * k * (1f + R(-0.04f, 0.04f)), c.g * k, c.b * k * (1f + R(-0.04f, 0.04f)), 1f);
    }

    private static float DistanciaAlCamino(Vector2 p)
    {
        float mejor = float.MaxValue;
        for (int i = 0; i < camino.Count - 1; i++)
        {
            Vector2 a = camino[i], b = camino[i + 1];
            Vector2 ab = b - a;
            float t = Mathf.Clamp01(Vector2.Dot(p - a, ab) / ab.sqrMagnitude);
            mejor = Mathf.Min(mejor, (a + ab * t - p).magnitude);
        }
        return mejor;
    }

    /// <summary>True si en (x, z) se puede poner decoracion.</summary>
    private static bool Libre(float x, float z, float margen)
    {
        if (Mathf.Abs(x) < LimiteCampo + margen && Mathf.Abs(z) < LimiteCampo + margen) return false;
        var p = new Vector2(x, z);
        if (p.magnitude > RadioDecoracion) return false;
        if ((p - Granja).magnitude < 170f + margen) return false;
        var l = (p - Lago);
        float e = (l.x * l.x) / Sq(RadiosLago.x + 30f + margen) + (l.y * l.y) / Sq(RadiosLago.y + 30f + margen);
        if (e < 1f) return false;
        if (DistanciaAlCamino(p) < 14f + margen) return false;
        return true;
    }

    private static float Sq(float v) => v * v;

    private static List<Vector2> CalcularCamino()
    {
        var puntos = new List<Vector2>();
        for (float x = -RadioCerca; x >= -2000f; x -= 20f)
        {
            float d = -RadioCerca - x;
            float z = -470f + Mathf.Sin(d / 420f) * 70f * Mathf.Clamp01(d / 300f) + d * 0.04f;
            puntos.Add(new Vector2(x, z));
        }
        return puntos;
    }

    // ------------------------------------------------------------------ montanas

    private static void CrearMontanas(Transform raiz, Material material)
    {
        const int segmentos = 384;
        const int anillos = 46;
        var vertices = new Vector3[(anillos + 1) * segmentos];
        var alturas = new float[vertices.Length];

        Vector2 finCamino = camino[camino.Count - 1];
        float anguloCamino = Mathf.Atan2(finCamino.y, finCamino.x);

        for (int i = 0; i <= anillos; i++)
        {
            float t = i / (float)anillos;
            float radio = Mathf.Lerp(RadioMontanas, RadioMontanasFin, t);
            for (int j = 0; j < segmentos; j++)
            {
                float a = j / (float)segmentos * Mathf.PI * 2f;
                float x = Mathf.Cos(a) * radio;
                float z = Mathf.Sin(a) * radio;

                float n1 = Mathf.PerlinNoise(x * 0.0011f + 31.7f, z * 0.0011f + 7.3f);
                float n2 = Mathf.PerlinNoise(x * 0.0034f + 3.1f, z * 0.0034f + 91.2f);
                float n3 = Mathf.PerlinNoise(x * 0.009f + 61.4f, z * 0.009f + 12.8f);
                float cresta = 1f - Mathf.Abs(n1 * 2f - 1f);
                float perfil = Mathf.Pow(Mathf.SmoothStep(0f, 1f, t), 1.35f);
                float n4 = Mathf.PerlinNoise(x * 0.022f + 5.5f, z * 0.022f + 33.3f);
                float h = perfil * (100f + 380f * cresta * cresta + 110f * n2) + perfil * (70f * n3 + 18f * n4);

                // Un valle por donde se va el camino.
                float da = Mathf.Abs(Mathf.DeltaAngle(a * Mathf.Rad2Deg, anguloCamino * Mathf.Rad2Deg)) * Mathf.Deg2Rad;
                h *= Mathf.Lerp(0.3f, 1f, Mathf.SmoothStep(0f, 1f, da / 0.35f));

                int k = i * segmentos + j;
                alturas[k] = h;
                vertices[k] = new Vector3(x, suelo - 1.5f + h, z);
            }
        }

        var triangulos = new List<int>();
        for (int i = 0; i < anillos; i++)
        {
            for (int j = 0; j < segmentos; j++)
            {
                int a = i * segmentos + j;
                int b = i * segmentos + (j + 1) % segmentos;
                int c = (i + 1) * segmentos + j;
                int d = (i + 1) * segmentos + (j + 1) % segmentos;
                // Normal hacia arriba (ver Malla.Triangulo para la convencion).
                triangulos.Add(a); triangulos.Add(b); triangulos.Add(c);
                triangulos.Add(b); triangulos.Add(d); triangulos.Add(c);
            }
        }

        var mesh = new Mesh { name = "Montanas", indexFormat = IndexFormat.UInt32 };
        mesh.SetVertices(vertices);
        mesh.SetTriangles(triangulos, 0);
        mesh.RecalculateNormals();
        var normales = mesh.normals;

        var colores = new Color[vertices.Length];
        var pasto = new Color(0.33f, 0.46f, 0.21f);
        var bosque = new Color(0.17f, 0.30f, 0.14f);
        var roca = new Color(0.40f, 0.37f, 0.33f);
        var nieve = new Color(0.94f, 0.95f, 0.97f);
        for (int k = 0; k < vertices.Length; k++)
        {
            float h = alturas[k];
            float pendiente = 1f - normales[k].y;
            float ruido = Mathf.PerlinNoise(vertices[k].x * 0.02f, vertices[k].z * 0.02f);
            Color c = Color.Lerp(pasto, bosque, Mathf.SmoothStep(0f, 1f, (h - 15f) / 70f) * (0.75f + 0.25f * ruido));
            c = Color.Lerp(c, roca, Mathf.Clamp01((h - 280f - 60f * ruido) / 90f + pendiente * 1.6f - 0.4f));
            c = Color.Lerp(c, nieve, Mathf.Clamp01((h - 470f - 50f * ruido) / 45f) * Mathf.Clamp01(normales[k].y * 1.8f - 0.8f));
            c.a = 0f;
            colores[k] = c;
        }
        mesh.colors = colores;
        mesh.RecalculateBounds();
        AssetDatabase.CreateAsset(mesh, Carpeta + "/Montanas.asset");

        var objeto = new GameObject("Montanas");
        objeto.transform.SetParent(raiz, false);
        objeto.AddComponent<MeshFilter>().sharedMesh = mesh;
        var render = objeto.AddComponent<MeshRenderer>();
        render.sharedMaterial = material;
        render.shadowCastingMode = ShadowCastingMode.Off;
    }

    // ------------------------------------------------------------------ camino y lago

    private static void CrearCamino(Transform raiz, Material material)
    {
        var malla = new Malla();
        var tierra = new Color(0.45f, 0.36f, 0.25f);
        var orilla = new Color(0.36f, 0.38f, 0.22f);
        float y = suelo + 0.14f;
        for (int i = 0; i < camino.Count - 1; i++)
        {
            Vector2 a = camino[i], b = camino[i + 1];
            Vector2 dir = (b - a).normalized;
            Vector2 lado = new Vector2(-dir.y, dir.x);
            float anchoA = 4f, anchoB = 4f;
            Vector3 aI = V(a - lado * anchoA, y), aC = V(a, y + 0.02f), aD = V(a + lado * anchoA, y);
            Vector3 bI = V(b - lado * anchoB, y), bC = V(b, y + 0.02f), bD = V(b + lado * anchoB, y);
            Vector3 aII = V(a - lado * (anchoA + 2f), y - 0.06f), aDD = V(a + lado * (anchoA + 2f), y - 0.06f);
            Vector3 bII = V(b - lado * (anchoB + 2f), y - 0.06f), bDD = V(b + lado * (anchoB + 2f), y - 0.06f);
            Color t1 = Variar(tierra, 0.06f), t2 = Variar(tierra * 1.08f, 0.06f);
            malla.Quad(aII, aI, bI, bII, orilla, t1, t1, orilla, Vector3.up);
            malla.Quad(aI, aC, bC, bI, t1, t2, t2, t1, Vector3.up);
            malla.Quad(aC, aD, bD, bC, t2, t1, t1, t2, Vector3.up);
            malla.Quad(aD, aDD, bDD, bD, t1, orilla, orilla, t1, Vector3.up);
        }
        CrearObjeto(raiz, "Camino", malla, material, false);
    }

    private static Vector3 V(Vector2 p, float y) => new Vector3(p.x, y, p.y);

    private static void CrearLago(Transform raiz, Material agua, Material material)
    {
        const int lados = 72;
        var lago = new Malla();
        var orilla = new Malla();
        var arena = new Color(0.56f, 0.51f, 0.38f);
        var pastoHumedo = new Color(0.27f, 0.36f, 0.17f);
        Vector3 centro = V(Lago, suelo + 0.2f);
        for (int k = 0; k < lados; k++)
        {
            float a0 = k / (float)lados * Mathf.PI * 2f;
            float a1 = (k + 1) / (float)lados * Mathf.PI * 2f;
            float r0 = 1f + 0.08f * Mathf.PerlinNoise(Mathf.Cos(a0) * 2f + 5f, Mathf.Sin(a0) * 2f + 5f);
            float r1 = 1f + 0.08f * Mathf.PerlinNoise(Mathf.Cos(a1) * 2f + 5f, Mathf.Sin(a1) * 2f + 5f);
            Vector3 p0 = Punto(a0, r0, 0.2f), p1 = Punto(a1, r1, 0.2f);
            lago.Triangulo(centro, p0, p1, Color.white, Vector3.up);

            Vector3 q0 = Punto(a0, r0 * 1.05f, 0.16f), q1 = Punto(a1, r1 * 1.05f, 0.16f);
            Vector3 s0 = Punto(a0, r0 * 1.16f, 0.06f), s1 = Punto(a1, r1 * 1.16f, 0.06f);
            Vector3 i0 = Punto(a0, r0 * 0.98f, 0.12f), i1 = Punto(a1, r1 * 0.98f, 0.12f);
            orilla.Quad(i0, q0, q1, i1, arena, arena, arena, arena, Vector3.up);
            orilla.Quad(q0, s0, s1, q1, arena, pastoHumedo, pastoHumedo, arena, Vector3.up);
        }
        CrearObjeto(raiz, "Lago", lago, agua, false);
        CrearObjeto(raiz, "OrillaLago", orilla, material, false);
    }

    private static Vector3 Punto(float angulo, float escala, float altura)
    {
        return new Vector3(
            Lago.x + Mathf.Cos(angulo) * RadiosLago.x * escala,
            suelo + altura,
            Lago.y + Mathf.Sin(angulo) * RadiosLago.y * escala);
    }

    // ------------------------------------------------------------------ cerca

    private static void CrearCerca(Transform raiz, Material material)
    {
        var malla = new Malla();
        var madera = new Color(0.42f, 0.31f, 0.20f);
        const float paso = 4f;
        int postes = Mathf.RoundToInt(RadioCerca * 2f / paso);

        // Los 4 lados del cuadrado.
        for (int lado = 0; lado < 4; lado++)
        {
            for (int i = 0; i <= postes; i++)
            {
                float u = -RadioCerca + i * paso;
                Vector2 p = PuntoCerca(lado, u);
                if (EnPuerta(p)) continue;

                Color c = Variar(madera, 0.1f);
                float alto = R(1.3f, 1.45f);
                malla.Caja(new Vector3(p.x, suelo + alto / 2f - 0.1f, p.y), new Vector3(0.16f, alto, 0.16f), R(-4f, 4f), c);

                if (i == postes) continue;
                Vector2 siguiente = PuntoCerca(lado, u + paso);
                if (EnPuerta(siguiente)) continue;
                Vector2 medio = (p + siguiente) / 2f;
                bool horizontal = lado % 2 == 0;
                var tamano = horizontal ? new Vector3(paso, 0.09f, 0.05f) : new Vector3(0.05f, 0.09f, paso);
                malla.Caja(new Vector3(medio.x, suelo + 0.55f, medio.y), tamano, 0f, Variar(madera, 0.08f));
                malla.Caja(new Vector3(medio.x, suelo + 1.05f, medio.y), tamano, 0f, Variar(madera, 0.08f));
            }
        }

        // Postes gruesos de la entrada.
        foreach (float z in new[] { -486f, -454f })
            malla.Caja(new Vector3(-RadioCerca, suelo + 0.9f, z), new Vector3(0.35f, 2f, 0.35f), 0f, madera * 0.85f);

        CrearObjeto(raiz, "Cerca", malla, material, true);
    }

    private static Vector2 PuntoCerca(int lado, float u)
    {
        switch (lado)
        {
            case 0: return new Vector2(u, -RadioCerca);
            case 1: return new Vector2(RadioCerca, u);
            case 2: return new Vector2(u, RadioCerca);
            default: return new Vector2(-RadioCerca, u);
        }
    }

    private static bool EnPuerta(Vector2 p)
    {
        return Mathf.Abs(p.x + RadioCerca) < 0.5f && p.y > -486f && p.y < -454f;
    }

    // ------------------------------------------------------------------ granja

    private static void CrearGranja(Transform raiz, Material material, Material vegetacion)
    {
        var malla = new Malla();
        float y = suelo - 0.1f;

        // Granero rojo con techo a dos aguas.
        var rojo = new Color(0.55f, 0.13f, 0.10f);
        var blanco = new Color(0.88f, 0.86f, 0.80f);
        var techo = new Color(0.26f, 0.26f, 0.28f);
        Vector3 granero = new Vector3(Granja.x + 20f, y, Granja.y - 30f);
        malla.Caja(granero + Vector3.up * 5f, new Vector3(36f, 10f, 20f), 0f, rojo);
        malla.Techo(granero + Vector3.up * 10f, 22f, 38f, 7f, 90f, techo);
        malla.Caja(granero + new Vector3(0f, 3.5f, 10.05f), new Vector3(8f, 7f, 0.3f), 0f, rojo * 0.6f);
        malla.Caja(granero + new Vector3(0f, 7.3f, 10.1f), new Vector3(8.6f, 0.4f, 0.35f), 0f, blanco);
        malla.Caja(granero + new Vector3(-4.1f, 3.5f, 10.1f), new Vector3(0.4f, 7f, 0.35f), 0f, blanco);
        malla.Caja(granero + new Vector3(4.1f, 3.5f, 10.1f), new Vector3(0.4f, 7f, 0.35f), 0f, blanco);

        // Silos.
        var metal = new Color(0.68f, 0.70f, 0.73f);
        foreach (float dx in new[] { 52f, 64f })
        {
            Vector3 b = new Vector3(Granja.x + dx, y, Granja.y - 34f);
            malla.Cilindro(b, 4.5f, 24f, 20, metal, true, 0f, 0f);
            for (int anillo = 1; anillo < 6; anillo++)
                malla.Cilindro(b + Vector3.up * (anillo * 4f), 4.56f, 0.3f, 20, metal * 0.8f, false, 0f, 0f);
            malla.Icosfera(b + Vector3.up * 24f, new Vector3(4.6f, 3f, 4.6f), metal * 1.1f, 0f, 1, 0f, 0f, false);
        }

        // Casa.
        var crema = new Color(0.86f, 0.82f, 0.72f);
        var tejas = new Color(0.45f, 0.16f, 0.12f);
        Vector3 casa = new Vector3(Granja.x - 40f, y, Granja.y + 85f);
        malla.Caja(casa + Vector3.up * 3.2f, new Vector3(16f, 6.4f, 11f), 0f, crema);
        malla.Techo(casa + Vector3.up * 6.4f, 12.4f, 17.4f, 4.2f, 90f, tejas);
        malla.Caja(casa + new Vector3(4.5f, 9.5f, 0f), new Vector3(1.2f, 3f, 1.2f), 0f, new Color(0.5f, 0.45f, 0.42f));
        malla.Caja(casa + new Vector3(0f, 1.3f, -5.55f), new Vector3(1.6f, 2.6f, 0.2f), 0f, new Color(0.35f, 0.22f, 0.14f));
        foreach (float vx in new[] { -5f, 5f })
            malla.Caja(casa + new Vector3(vx, 3.6f, -5.55f), new Vector3(2f, 1.5f, 0.15f), 0f, new Color(0.25f, 0.35f, 0.45f));

        // Pacas de paja.
        var paja = new Color(0.80f, 0.67f, 0.36f);
        for (int i = 0; i < 16; i++)
        {
            Vector3 p = new Vector3(Granja.x + R(-30f, 10f), y, Granja.y + R(-5f, 25f));
            malla.Cilindro(p, 0.85f, 1.25f, 14, Variar(paja, 0.08f), true, 0f, 0f);
        }

        // Corral de madera junto al granero.
        var madera = new Color(0.42f, 0.31f, 0.20f);
        Vector2 corral = new Vector2(Granja.x - 20f, Granja.y - 40f);
        for (int i = 0; i <= 10; i++)
        {
            foreach (var p in new[]
            {
                new Vector2(corral.x - 15f + i * 3f, corral.y - 12f),
                new Vector2(corral.x - 15f + i * 3f, corral.y + 12f),
                new Vector2(corral.x - 15f, corral.y - 12f + i * 2.4f),
            })
            {
                malla.Caja(new Vector3(p.x, y + 0.7f, p.y), new Vector3(0.15f, 1.4f, 0.15f), 0f, Variar(madera, 0.1f));
            }
        }
        malla.Caja(new Vector3(corral.x, y + 1f, corral.y - 12f), new Vector3(30f, 0.1f, 0.06f), 0f, madera);
        malla.Caja(new Vector3(corral.x, y + 1f, corral.y + 12f), new Vector3(30f, 0.1f, 0.06f), 0f, madera);
        malla.Caja(new Vector3(corral.x - 15f, y + 1f, corral.y), new Vector3(0.06f, 0.1f, 24f), 0f, madera);

        CrearObjeto(raiz, "Granja", malla, material, true);

        // Unos arboles alrededor de la casa.
        var arboles = new Malla();
        for (int i = 0; i < 9; i++)
        {
            float a = i / 9f * Mathf.PI * 2f;
            Vector2 p = new Vector2(casa.x, casa.z) + new Vector2(Mathf.Cos(a), Mathf.Sin(a)) * R(22f, 34f);
            if (DistanciaAlCamino(p) < 12f) continue;
            ArbolFrondoso(arboles, p.x, p.y, R(10f, 15f));
        }
        CrearObjeto(raiz, "ArbolesGranja", arboles, vegetacion, true);
    }

    // ------------------------------------------------------------------ vegetacion

    private static void CrearVegetacion(Transform raiz, Material material)
    {
        var bloques = new Dictionary<Vector2Int, Malla>();
        Func<float, float, Malla> bloque = (x, z) =>
        {
            var clave = new Vector2Int(Mathf.FloorToInt(x / TamanoBloque), Mathf.FloorToInt(z / TamanoBloque));
            if (!bloques.TryGetValue(clave, out var m))
            {
                m = new Malla();
                bloques[clave] = m;
            }
            return m;
        };

        // Arboles: bosques en manchas + algunos sueltos.
        int arboles = 0;
        for (int intento = 0; intento < 140000 && arboles < 6500; intento++)
        {
            float x = R(-RadioDecoracion, RadioDecoracion);
            float z = R(-RadioDecoracion, RadioDecoracion);
            if (!Libre(x, z, 0f)) continue;

            float densidad = Mathf.PerlinNoise(x * 0.0028f + 11f, z * 0.0028f + 4f);
            float radio = new Vector2(x, z).magnitude;
            densidad += Mathf.Clamp01((radio - 1350f) / 300f) * 0.25f;   // mas bosque hacia las montanas
            float probabilidad = densidad > 0.5f ? 0.95f : densidad > 0.42f ? 0.3f : 0.02f;
            if (azar.NextDouble() > probabilidad) continue;

            float tipo = Mathf.PerlinNoise(x * 0.0015f + 50f, z * 0.0015f + 20f);
            var m = bloque(x, z);
            if (azar.NextDouble() < 0.2f + tipo * 0.65f)
                Pino(m, x, z, R(13f, 26f));
            else
                ArbolFrondoso(m, x, z, R(10f, 19f));
            arboles++;
        }

        // Arbustos: en las orillas de los bosques y junto a la cerca.
        for (int i = 0, puestos = 0; i < 40000 && puestos < 1800; i++)
        {
            float x = R(-RadioDecoracion, RadioDecoracion);
            float z = R(-RadioDecoracion, RadioDecoracion);
            if (!Libre(x, z, -6f)) continue;
            float densidad = Mathf.PerlinNoise(x * 0.0028f + 11f, z * 0.0028f + 4f);
            bool orillaBosque = densidad > 0.4f && densidad < 0.54f;
            bool cercaDelCampo = Mathf.Max(Mathf.Abs(x), Mathf.Abs(z)) < LimiteCampo + 40f;
            if (!orillaBosque && !cercaDelCampo && azar.NextDouble() > 0.05) continue;
            Arbusto(bloque(x, z), x, z);
            puestos++;
        }

        // Rocas.
        var gris = new Color(0.46f, 0.45f, 0.43f);
        for (int i = 0, puestas = 0; i < 20000 && puestas < 420; i++)
        {
            float x = R(-RadioDecoracion, RadioDecoracion);
            float z = R(-RadioDecoracion, RadioDecoracion);
            if (!Libre(x, z, -4f)) continue;
            var escala = new Vector3(R(0.8f, 3.6f), R(0.5f, 1.8f), R(0.8f, 3.6f));
            if (azar.NextDouble() < 0.1) escala *= R(1.8f, 3f);
            bloque(x, z).Icosfera(new Vector3(x, suelo + escala.y * 0.25f, z), escala, Variar(gris, 0.15f), 0.32f, azar.Next(1000), 0f, 0f, true);
            puestas++;
        }

        var contenedor = new GameObject("Vegetacion").transform;
        contenedor.SetParent(raiz, false);
        foreach (var par in bloques)
            CrearObjeto(contenedor, "Vegetacion_" + par.Key.x + "_" + par.Key.y, par.Value, material, true);
    }

    private static void Pino(Malla m, float x, float z, float alto)
    {
        float y = suelo - 0.3f;
        var tronco = new Color(0.30f, 0.21f, 0.14f);
        var hojas = Variar(new Color(0.17f, 0.33f, 0.16f), 0.15f);
        m.Cilindro(new Vector3(x, y, z), 0.15f + alto * 0.012f, alto * 0.45f, 6, tronco, false, 0f, 0.3f, y, alto);
        for (int k = 0; k < 4; k++)
        {
            float baseY = y + alto * (0.2f + 0.17f * k);
            float radio = alto * (0.25f - 0.048f * k) * R(0.9f, 1.1f);
            float h = alto * (0.36f - 0.03f * k);
            m.Cono(new Vector3(x, baseY, z), radio, h, 9, hojas * (0.88f + 0.07f * k), y, alto);
        }
    }

    private static void ArbolFrondoso(Malla m, float x, float z, float alto)
    {
        float y = suelo - 0.3f;
        var tronco = new Color(0.33f, 0.24f, 0.16f);
        Color hojas = azar.NextDouble() < 0.08
            ? Variar(new Color(0.52f, 0.44f, 0.14f), 0.12f)
            : Variar(new Color(0.30f, 0.47f, 0.18f), 0.18f);
        m.Cilindro(new Vector3(x, y, z), 0.2f + alto * 0.02f, alto * 0.6f, 7, tronco, false, 0f, 0.4f, y, alto);
        int copas = azar.Next(4, 7);
        for (int k = 0; k < copas; k++)
        {
            var offset = new Vector3(R(-0.17f, 0.17f), R(-0.08f, 0.12f), R(-0.17f, 0.17f)) * alto;
            float s = alto * R(0.2f, 0.3f);
            var centro = new Vector3(x, y + alto * 0.68f, z) + offset;
            m.Icosfera(centro, new Vector3(s, s * 0.85f, s), hojas * R(0.9f, 1.1f), 0.2f, azar.Next(1000), y, alto, true);
        }
    }

    private static void Arbusto(Malla m, float x, float z)
    {
        var verde = Variar(new Color(0.26f, 0.41f, 0.16f), 0.2f);
        int partes = azar.Next(1, 4);
        for (int k = 0; k < partes; k++)
        {
            float s = R(0.9f, 2.2f);
            var centro = new Vector3(x + R(-1.2f, 1.2f), suelo + s * 0.35f, z + R(-1.2f, 1.2f));
            m.Icosfera(centro, new Vector3(s, s * 0.75f, s), verde * R(0.9f, 1.1f), 0.22f, azar.Next(1000), suelo, 6f, true);
        }
    }

    // ------------------------------------------------------------------ suelo, cielo, calidad

    private static void ConfigurarSuelo()
    {
        var matSuelo = AssetDatabase.LoadAssetAtPath<Material>("Assets/Materials/CespedBase.mat");
        var shader = Shader.Find("TexturePack/SueloPasto");
        if (matSuelo != null && shader != null)
        {
            var textura = AssetDatabase.LoadAssetAtPath<Texture2D>("Assets/Texturas/cesped.png");
            var normal = AssetDatabase.LoadAssetAtPath<Texture2D>("Assets/Texturas/cesped_normal.png");
            matSuelo.shader = shader;
            matSuelo.SetTexture("_BaseMap", textura);
            matSuelo.SetTextureScale("_BaseMap", Vector2.one);
            matSuelo.SetTexture("_BumpMap", normal);
            matSuelo.SetTextureScale("_BumpMap", Vector2.one);
            matSuelo.SetFloat("_Escala", 16f);
            matSuelo.SetFloat("_Brillo", 0.85f);
            matSuelo.SetColor("_ColorVerde", new Color(0.86f, 0.93f, 0.74f));
            matSuelo.SetColor("_ColorSeco", new Color(1.08f, 1.0f, 0.66f));
            matSuelo.SetColor("_ColorBruma", ColorBruma);
            matSuelo.SetFloat("_DensidadBruma", 0.00014f);
            matSuelo.SetFloat("_BrumaMaxima", 0.6f);
            EditorUtility.SetDirty(matSuelo);
        }

        // El pasto del campo, un poco menos chillante para que combine.
        var capa = AssetDatabase.LoadAssetAtPath<TerrainLayer>("Assets/Terreno/CapaCesped.terrainlayer");
        if (capa != null)
        {
            capa.diffuseRemapMax = new Vector4(0.9f, 0.93f, 0.82f, 1f);
            EditorUtility.SetDirty(capa);
        }
    }

    private static void ConfigurarCielo()
    {
        Light sol = null;
        foreach (var luz in Object.FindObjectsByType<Light>(FindObjectsInactive.Include, FindObjectsSortMode.None))
            if (luz.type == LightType.Directional) sol = luz;

        if (sol != null)
        {
            sol.transform.rotation = Quaternion.Euler(36f, -38f, 0f);
            sol.intensity = 1.5f;
            sol.color = new Color(1f, 0.94f, 0.85f);
            sol.shadows = LightShadows.Soft;
            sol.shadowStrength = 0.8f;
            EditorUtility.SetDirty(sol);
        }

        var cielo = AssetDatabase.LoadAssetAtPath<Material>("Assets/Materials/Cielo.mat");
        var shader = Shader.Find("TexturePack/CieloNubes");
        if (cielo != null && shader != null)
        {
            cielo.shader = shader;
            cielo.SetColor("_ColorCenit", new Color(0.17f, 0.39f, 0.75f));
            cielo.SetColor("_ColorHorizonte", Horizonte);
            cielo.SetColor("_ColorSuelo", new Color(0.45f, 0.50f, 0.46f));
            if (sol != null)
            {
                Vector3 haciaSol = -sol.transform.forward;
                cielo.SetVector("_DirSol", new Vector4(haciaSol.x, haciaSol.y, haciaSol.z, 0f));
            }
            EditorUtility.SetDirty(cielo);
            RenderSettings.skybox = cielo;
        }

        RenderSettings.fog = true;
        RenderSettings.fogMode = FogMode.ExponentialSquared;
        RenderSettings.fogDensity = 0.00008f;
        RenderSettings.fogColor = Horizonte;

        RenderSettings.ambientMode = AmbientMode.Trilight;
        RenderSettings.ambientSkyColor = new Color(0.50f, 0.62f, 0.80f);
        RenderSettings.ambientEquatorColor = new Color(0.50f, 0.54f, 0.50f);
        RenderSettings.ambientGroundColor = new Color(0.24f, 0.23f, 0.19f);
        RenderSettings.defaultReflectionMode = DefaultReflectionMode.Skybox;
    }

    private static void ConfigurarCalidad()
    {
        var pipeline = GraphicsSettings.defaultRenderPipeline as UniversalRenderPipelineAsset;
        if (QualitySettings.renderPipeline is UniversalRenderPipelineAsset calidad) pipeline = calidad;
        if (pipeline == null) return;

        var serializado = new SerializedObject(pipeline);
        Poner(serializado, "m_SoftShadowsSupported", 1);
        Poner(serializado, "m_SoftShadowQuality", 3);
        Poner(serializado, "m_ShadowCascadeCount", 4);
        Poner(serializado, "m_MainLightShadowmapResolution", 4096);
        var distancia = serializado.FindProperty("m_ShadowDistance");
        if (distancia != null) distancia.floatValue = 1200f;
        serializado.ApplyModifiedPropertiesWithoutUndo();
        EditorUtility.SetDirty(pipeline);

        try
        {
            AgregarSSAO(pipeline);
        }
        catch (Exception e)
        {
            Debug.LogWarning("[Decoracion] No se pudo activar SSAO: " + e.Message);
        }
    }

    private static void Poner(SerializedObject s, string nombre, int valor)
    {
        var p = s.FindProperty(nombre);
        if (p == null) return;
        if (p.propertyType == SerializedPropertyType.Boolean) p.boolValue = valor != 0;
        else p.intValue = valor;   // en enums, intValue es el valor real del enum
    }

    private static void AgregarSSAO(UniversalRenderPipelineAsset pipeline)
    {
        var listaRenderers = typeof(UniversalRenderPipelineAsset).GetField("m_RendererDataList", BindingFlags.NonPublic | BindingFlags.Instance);
        var renderers = listaRenderers != null ? listaRenderers.GetValue(pipeline) as ScriptableRendererData[] : null;
        if (renderers == null || renderers.Length == 0 || renderers[0] == null) return;
        var datos = renderers[0];

        var tipo = typeof(ScriptableRendererFeature).Assembly.GetType("UnityEngine.Rendering.Universal.ScreenSpaceAmbientOcclusion");
        if (tipo == null) return;

        ScriptableRendererFeature ssao = null;
        foreach (var f in datos.rendererFeatures)
            if (f != null && f.GetType() == tipo) ssao = f;

        if (ssao == null)
        {
            ssao = (ScriptableRendererFeature)ScriptableObject.CreateInstance(tipo);
            ssao.name = "SSAO";
            AssetDatabase.AddObjectToAsset(ssao, datos);
            datos.rendererFeatures.Add(ssao);

            var mapa = typeof(ScriptableRendererData).GetField("m_RendererFeatureMap", BindingFlags.NonPublic | BindingFlags.Instance);
            if (mapa != null && mapa.GetValue(datos) is List<long> lista
                && AssetDatabase.TryGetGUIDAndLocalFileIdentifier(ssao, out string _, out long id))
            {
                lista.Add(id);
            }
        }

        var s = new SerializedObject(ssao);
        Poner(s, "m_Settings.Source", 0);           // usar profundidad (funciona con todos los shaders)
        var intensidad = s.FindProperty("m_Settings.Intensity");
        if (intensidad != null) intensidad.floatValue = 1.3f;
        var radio = s.FindProperty("m_Settings.Radius");
        if (radio != null) radio.floatValue = 1.2f;
        var caida = s.FindProperty("m_Settings.Falloff");
        if (caida != null) caida.floatValue = 450f;
        var directa = s.FindProperty("m_Settings.DirectLightingStrength");
        if (directa != null) directa.floatValue = 0.2f;
        s.ApplyModifiedPropertiesWithoutUndo();
        ssao.SetActive(true);

        EditorUtility.SetDirty(ssao);
        EditorUtility.SetDirty(datos);
    }

    private static void ConfigurarPostProceso()
    {
        var perfil = AssetDatabase.LoadAssetAtPath<VolumeProfile>(RutaPerfil);
        if (perfil == null) return;
        perfil.components.RemoveAll(c => c == null);

        if (perfil.TryGet(out ColorAdjustments color))
        {
            color.postExposure.Override(0.15f);
            color.contrast.Override(16f);
            color.saturation.Override(2f);
        }
        if (perfil.TryGet(out Bloom bloom))
        {
            bloom.threshold.Override(1.1f);
            bloom.intensity.Override(0.3f);
            bloom.scatter.Override(0.7f);
        }
        if (perfil.TryGet(out WhiteBalance balance)) balance.temperature.Override(4f);
        if (perfil.TryGet(out Vignette vineta)) vineta.intensity.Override(0.24f);
        EditorUtility.SetDirty(perfil);
    }

    // ------------------------------------------------------------------ geometria

    private static List<Vector3> icoVertices;
    private static List<int> icoTriangulos;

    private static void PrepararIcosfera()
    {
        if (icoVertices != null) return;
        float f = (1f + Mathf.Sqrt(5f)) / 2f;
        var v = new List<Vector3>
        {
            new Vector3(-1, f, 0), new Vector3(1, f, 0), new Vector3(-1, -f, 0), new Vector3(1, -f, 0),
            new Vector3(0, -1, f), new Vector3(0, 1, f), new Vector3(0, -1, -f), new Vector3(0, 1, -f),
            new Vector3(f, 0, -1), new Vector3(f, 0, 1), new Vector3(-f, 0, -1), new Vector3(-f, 0, 1),
        };
        for (int i = 0; i < v.Count; i++) v[i] = v[i].normalized;
        var t = new List<int>
        {
            0, 11, 5, 0, 5, 1, 0, 1, 7, 0, 7, 10, 0, 10, 11, 1, 5, 9, 5, 11, 4, 11, 10, 2, 10, 7, 6, 7, 1, 8,
            3, 9, 4, 3, 4, 2, 3, 2, 6, 3, 6, 8, 3, 8, 9, 4, 9, 5, 2, 4, 11, 6, 2, 10, 8, 6, 7, 9, 8, 1,
        };

        // Subdividir una vez (42 vertices, 80 triangulos).
        var cache = new Dictionary<long, int>();
        Func<int, int, int> medio = (a, b) =>
        {
            long clave = a < b ? ((long)a << 32) + b : ((long)b << 32) + a;
            if (cache.TryGetValue(clave, out int indice)) return indice;
            v.Add(((v[a] + v[b]) / 2f).normalized);
            cache[clave] = v.Count - 1;
            return v.Count - 1;
        };
        var nuevos = new List<int>();
        for (int i = 0; i < t.Count; i += 3)
        {
            int a = t[i], b = t[i + 1], c = t[i + 2];
            int ab = medio(a, b), bc = medio(b, c), ca = medio(c, a);
            nuevos.AddRange(new[] { a, ab, ca, b, bc, ab, c, ca, bc, ab, bc, ca });
        }

        // Orientar todos los triangulos hacia afuera.
        for (int i = 0; i < nuevos.Count; i += 3)
        {
            Vector3 p0 = v[nuevos[i]], p1 = v[nuevos[i + 1]], p2 = v[nuevos[i + 2]];
            if (Vector3.Dot(Vector3.Cross(p1 - p0, p2 - p0), p0 + p1 + p2) < 0f)
            {
                int tmp = nuevos[i + 1];
                nuevos[i + 1] = nuevos[i + 2];
                nuevos[i + 2] = tmp;
            }
        }

        icoVertices = v;
        icoTriangulos = nuevos;
    }

    /// <summary>
    /// Constructor de mallas con color por vertice.
    /// Convencion: un triangulo (a, b, c) mira hacia Cross(b - a, c - a).
    /// </summary>
    private class Malla
    {
        private readonly List<Vector3> v = new List<Vector3>();
        private readonly List<Vector3> n = new List<Vector3>();
        private readonly List<Color> c = new List<Color>();
        private readonly List<int> t = new List<int>();

        public int Vertices => v.Count;

        private int Vertice(Vector3 p, Vector3 normal, Color color)
        {
            v.Add(p);
            n.Add(normal);
            c.Add(color);
            return v.Count - 1;
        }

        public void Triangulo(Vector3 a, Vector3 b, Vector3 cc, Color color, Vector3 haciaAfuera)
        {
            Vector3 normal = Vector3.Cross(b - a, cc - a);
            if (Vector3.Dot(normal, haciaAfuera) < 0f)
            {
                var tmp = b; b = cc; cc = tmp;
                normal = -normal;
            }
            normal.Normalize();
            int i = Vertice(a, normal, color);
            Vertice(b, normal, color);
            Vertice(cc, normal, color);
            t.Add(i); t.Add(i + 1); t.Add(i + 2);
        }

        public void Quad(Vector3 a, Vector3 b, Vector3 cc, Vector3 d, Color ca, Color cb, Color ccol, Color cd, Vector3 haciaAfuera)
        {
            Vector3 normal = Vector3.Cross(b - a, cc - a);
            bool invertir = Vector3.Dot(normal, haciaAfuera) < 0f;
            if (invertir) normal = -normal;
            normal.Normalize();
            int i = Vertice(a, normal, ca);
            Vertice(b, normal, cb);
            Vertice(cc, normal, ccol);
            Vertice(d, normal, cd);
            if (!invertir)
            {
                t.Add(i); t.Add(i + 1); t.Add(i + 2);
                t.Add(i); t.Add(i + 2); t.Add(i + 3);
            }
            else
            {
                t.Add(i); t.Add(i + 2); t.Add(i + 1);
                t.Add(i); t.Add(i + 3); t.Add(i + 2);
            }
        }

        public void Caja(Vector3 centro, Vector3 tamano, float giroY, Color color)
        {
            var rot = Quaternion.Euler(0f, giroY, 0f);
            Vector3 h = tamano / 2f;
            Func<float, float, float, Vector3> p = (x, y, z) => centro + rot * new Vector3(x * h.x, y * h.y, z * h.z);
            Color abajo = color * 0.85f;
            abajo.a = 0f;
            // +Y, -Y, +X, -X, +Z, -Z
            Quad(p(-1, 1, -1), p(-1, 1, 1), p(1, 1, 1), p(1, 1, -1), color, color, color, color, rot * Vector3.up);
            Quad(p(-1, -1, -1), p(1, -1, -1), p(1, -1, 1), p(-1, -1, 1), abajo, abajo, abajo, abajo, rot * Vector3.down);
            Quad(p(1, -1, -1), p(1, 1, -1), p(1, 1, 1), p(1, -1, 1), abajo, color, color, abajo, rot * Vector3.right);
            Quad(p(-1, -1, 1), p(-1, 1, 1), p(-1, 1, -1), p(-1, -1, -1), abajo, color, color, abajo, rot * Vector3.left);
            Quad(p(1, -1, 1), p(1, 1, 1), p(-1, 1, 1), p(-1, -1, 1), abajo, color, color, abajo, rot * Vector3.forward);
            Quad(p(-1, -1, -1), p(-1, 1, -1), p(1, 1, -1), p(1, -1, -1), abajo, color, color, abajo, rot * Vector3.back);
        }

        /// <summary>Techo a dos aguas. El caballete va a lo largo del eje Z local.</summary>
        public void Techo(Vector3 alero, float ancho, float largo, float alto, float giroY, Color color)
        {
            var rot = Quaternion.Euler(0f, giroY, 0f);
            float w = ancho / 2f, l = largo / 2f;
            Func<float, float, float, Vector3> p = (x, y, z) => alero + rot * new Vector3(x, y, z);
            Vector3 a = p(-w, 0, -l), b = p(w, 0, -l), cc = p(w, 0, l), d = p(-w, 0, l);
            Vector3 r1 = p(0, alto, -l), r2 = p(0, alto, l);
            Quad(a, r1, r2, d, color, color, color, color, rot * new Vector3(-alto, w, 0));
            Quad(b, cc, r2, r1, color, color, color, color, rot * new Vector3(alto, w, 0));
            Color frente = color * 0.9f;
            Triangulo(a, b, r1, frente, rot * Vector3.back);
            Triangulo(d, r2, cc, frente, rot * Vector3.forward);
            Quad(a, d, cc, b, frente * 0.7f, frente * 0.7f, frente * 0.7f, frente * 0.7f, Vector3.down);
        }

        public void Cilindro(Vector3 baseCentro, float radio, float alto, int lados, Color color, bool tapa,
                             float pesoAbajo, float pesoArriba, float baseY = 0f, float altoTotal = 0f)
        {
            int inicio = v.Count;
            Color abajo = color * 0.8f;
            for (int k = 0; k <= lados; k++)
            {
                float a = k / (float)lados * Mathf.PI * 2f;
                var dir = new Vector3(Mathf.Cos(a), 0f, Mathf.Sin(a));
                abajo.a = pesoAbajo;
                var arriba = color;
                arriba.a = altoTotal > 0f ? Mathf.Clamp01((baseCentro.y + alto - baseY) / altoTotal) * pesoArriba : pesoArriba;
                Vertice(baseCentro + dir * radio, dir, abajo);
                Vertice(baseCentro + dir * radio + Vector3.up * alto, dir, arriba);
            }
            for (int k = 0; k < lados; k++)
            {
                int b0 = inicio + k * 2, t0 = b0 + 1, b1 = b0 + 2, t1 = b0 + 3;
                t.Add(b0); t.Add(t0); t.Add(b1);
                t.Add(b1); t.Add(t0); t.Add(t1);
            }
            if (!tapa) return;
            Vector3 centroArriba = baseCentro + Vector3.up * alto;
            Color colorTapa = color * 1.05f;
            colorTapa.a = 0f;
            int ct = Vertice(centroArriba, Vector3.up, colorTapa);
            int anillo = v.Count;
            for (int k = 0; k <= lados; k++)
            {
                float a = k / (float)lados * Mathf.PI * 2f;
                Vertice(centroArriba + new Vector3(Mathf.Cos(a), 0f, Mathf.Sin(a)) * radio, Vector3.up, colorTapa);
            }
            for (int k = 0; k < lados; k++)
            {
                t.Add(ct); t.Add(anillo + k + 1); t.Add(anillo + k);
            }
        }

        public void Cono(Vector3 baseCentro, float radio, float alto, int lados, Color color, float baseY, float altoTotal)
        {
            Vector3 punta = baseCentro + Vector3.up * alto;
            Color colorPunta = color * 1.08f;
            colorPunta.a = Mathf.Clamp01((punta.y - baseY) / altoTotal);
            Color colorBase = color * 0.82f;
            colorBase.a = Mathf.Clamp01((baseCentro.y - baseY) / altoTotal);

            float giro = (float)(baseCentro.x * 0.37 + baseCentro.z * 0.11);
            for (int k = 0; k < lados; k++)
            {
                float a0 = giro + k / (float)lados * Mathf.PI * 2f;
                float a1 = giro + (k + 1) / (float)lados * Mathf.PI * 2f;
                float am = (a0 + a1) / 2f;
                var d0 = new Vector3(Mathf.Cos(a0), 0f, Mathf.Sin(a0));
                var d1 = new Vector3(Mathf.Cos(a1), 0f, Mathf.Sin(a1));
                var dm = new Vector3(Mathf.Cos(am), 0f, Mathf.Sin(am));
                Vector3 n0 = (d0 * alto + Vector3.up * radio).normalized;
                Vector3 n1 = (d1 * alto + Vector3.up * radio).normalized;
                Vector3 nm = (dm * alto + Vector3.up * radio).normalized;
                int i = Vertice(baseCentro + d0 * radio, n0, colorBase);
                Vertice(punta, nm, colorPunta);
                Vertice(baseCentro + d1 * radio, n1, colorBase);
                t.Add(i); t.Add(i + 1); t.Add(i + 2);

                // Tapa de abajo (sombra bajo las ramas).
                Color sombra = color * 0.45f;
                sombra.a = colorBase.a;
                int j = Vertice(baseCentro, Vector3.down, sombra);
                Vertice(baseCentro + d0 * radio, Vector3.down, sombra);
                Vertice(baseCentro + d1 * radio, Vector3.down, sombra);
                t.Add(j); t.Add(j + 1); t.Add(j + 2);
            }
        }

        public void Icosfera(Vector3 centro, Vector3 escala, Color color, float rugosidad, int semilla,
                             float baseY, float altoTotal, bool sombraAbajo)
        {
            int inicio = v.Count;
            var inversa = new Vector3(1f / escala.x, 1f / escala.y, 1f / escala.z);
            foreach (var d in icoVertices)
            {
                float ruido = Mathf.PerlinNoise(d.x * 1.9f + d.z * 0.7f + semilla * 0.37f, d.y * 1.9f + semilla * 0.11f);
                float r = 1f + (ruido - 0.5f) * 2f * rugosidad;
                Vector3 p = centro + Vector3.Scale(d * r, escala);
                Vector3 normal = Vector3.Scale(d, inversa).normalized;
                Color col = color * (sombraAbajo ? Mathf.Lerp(0.62f, 1.08f, (d.y + 1f) / 2f) : 1f);
                col.a = altoTotal > 0f ? Mathf.Clamp01((p.y - baseY) / altoTotal) : 0f;
                Vertice(p, normal, col);
            }
            foreach (int indice in icoTriangulos) t.Add(inicio + indice);
        }

        public Mesh Construir(string nombre)
        {
            var mesh = new Mesh { name = nombre, indexFormat = IndexFormat.UInt32 };
            mesh.SetVertices(v);
            mesh.SetNormals(n);
            mesh.SetColors(c);
            mesh.SetTriangles(t, 0);
            mesh.RecalculateBounds();
            return mesh;
        }
    }
}
