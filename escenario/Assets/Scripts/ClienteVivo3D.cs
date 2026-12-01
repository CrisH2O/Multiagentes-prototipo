using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using UnityEngine;
using UnityEngine.Networking;

// ---------------------------------------------------------------------------
// Estructuras del JSON de la API en vivo (Agentes/servidor_vivo.py, 5058)
// ---------------------------------------------------------------------------
[Serializable]
public class TractorVivo3D
{
    public int id;
    public string estado;
    public int[] pos;
    public int semilla;
    public float combustible_L;
    public int sembradas;
    public string motivo_pausa;

    // Solo en GET /tractores/{id}
    public int semilla_max;
    public float combustible_max_L;
    public float combustible_usado_L;
}

[Serializable]
public class EstadoVivo3D
{
    public string sesion_id;
    public string terreno;
    public int tick;
    public string estado_sesion;
    public bool paro_total;
    public float cobertura_pct;
    public int celdas_restantes;
    public float ticks_por_segundo;
    public TractorVivo3D[] tractores;
}

[Serializable]
public class FotogramasVivo3D
{
    public string sesion_id;
    public string estado_sesion;
    public int tick;
    public Frame3D[] fotogramas;
}

[Serializable]
public class ParametrosSesion3D
{
    public string terreno;
    public int agentes;
    public string estrategia;
    public int obstaculos;
    public int semilla;
    public float ticks_por_segundo;
    public bool reemplazar;
}

[Serializable]
public class MapaVivo3D
{
    public int ancho;
    public int alto;

    // "obstaculos" es una lista de pares [x, y]; JsonUtility no lee listas
    // anidadas, asi que se extraen aparte (ver ClienteVivo3D.LeerObstaculos).
}

/// <summary>Respuesta HTTP ya interpretada.</summary>
public class RespuestaVivo3D
{
    [Serializable]
    private class CuerpoError
    {
        public string codigo = "";
        public string mensaje = "";
    }

    public readonly long Http;          // 0 = no hubo respuesta
    public readonly string Cuerpo;
    public readonly string Codigo = "";
    public readonly string Mensaje = "";

    public bool Ok { get { return Http >= 200 && Http < 300; } }
    public bool SinRespuesta { get { return Http == 0; } }

    public RespuestaVivo3D(long http, string cuerpo, string errorRed)
    {
        Http = http;
        Cuerpo = cuerpo ?? "";

        if (Ok)
        {
            return;
        }

        var error = Leer<CuerpoError>();
        Codigo = error != null ? error.codigo : "";
        Mensaje = error != null && !string.IsNullOrEmpty(error.mensaje)
            ? error.mensaje
            : errorRed ?? "error desconocido";
    }

    /// <summary>Convierte el cuerpo, o null si no es el JSON esperado.</summary>
    public T Leer<T>() where T : class
    {
        try
        {
            return JsonUtility.FromJson<T>(Cuerpo);
        }
        catch (ArgumentException)
        {
            return null;
        }
    }
}

/// <summary>
/// Cliente de la API en vivo. Cada peticion lleva el token de Unity; el rol de
/// ese token (y lo que puede hacer) lo decide la API.
///
/// El token NO se guarda en la escena ni en StreamingAssets (terminarian en
/// git o dentro del ejecutable). Se lee, en este orden, de:
///   1. la variable de entorno AGRIMAS_TOKEN_UNITY
///   2. Agentes/config/token_unity.txt (ignorado por git)
/// </summary>
public class ClienteVivo3D
{
    public const string VariableToken = "AGRIMAS_TOKEN_UNITY";
    private const int TimeoutSegundos = 10;

    private readonly string urlBase;
    private readonly string token;

    public bool TieneToken { get { return !string.IsNullOrEmpty(token); } }

    public ClienteVivo3D(string urlBase)
    {
        this.urlBase = urlBase.TrimEnd('/');
        token = BuscarToken();
    }

    private static string BuscarToken()
    {
        string valor = Environment.GetEnvironmentVariable(VariableToken);

        if (!string.IsNullOrWhiteSpace(valor))
        {
            return valor.Trim();
        }

        try
        {
            // Desde el editor o un ejecutable dentro del repositorio: subir
            // carpetas hasta encontrar Agentes/config/token_unity.txt
            for (var carpeta = new DirectoryInfo(Application.dataPath);
                 carpeta != null; carpeta = carpeta.Parent)
            {
                string ruta = Path.Combine(
                    carpeta.FullName, "Agentes", "config", "token_unity.txt"
                );

                if (File.Exists(ruta))
                {
                    return File.ReadAllText(ruta).Trim();
                }
            }
        }
        catch (Exception excepcion)
        {
            Debug.LogWarning("[ClienteVivo3D] No se pudo leer el token: " +
                             excepcion.Message);
        }

        return null;
    }

    public IEnumerator Get(string ruta, Action<RespuestaVivo3D> alTerminar)
    {
        return Pedir("GET", ruta, null, alTerminar);
    }

    public IEnumerator Post(string ruta, object cuerpo, Action<RespuestaVivo3D> alTerminar)
    {
        return Pedir("POST", ruta, JsonUtility.ToJson(cuerpo), alTerminar);
    }

    private IEnumerator Pedir(
        string metodo, string ruta, string json, Action<RespuestaVivo3D> alTerminar
    )
    {
        using (var peticion = new UnityWebRequest(urlBase + ruta, metodo))
        {
            peticion.downloadHandler = new DownloadHandlerBuffer();
            peticion.SetRequestHeader("Authorization", "Bearer " + token);
            peticion.timeout = TimeoutSegundos;
            peticion.redirectLimit = 0;     // el token no viaja a otro servidor

            if (json != null)
            {
                peticion.uploadHandler = new UploadHandlerRaw(Encoding.UTF8.GetBytes(json));
                peticion.SetRequestHeader("Content-Type", "application/json");
            }

            yield return peticion.SendWebRequest();

            alTerminar(new RespuestaVivo3D(
                peticion.responseCode, peticion.downloadHandler.text, peticion.error
            ));
        }
    }

    /// <summary>Extrae "obstaculos": [[x, y], ...] de la respuesta de /mapa.</summary>
    public static CeldaFrame3D[] LeerObstaculos(string json)
    {
        var celdas = new List<CeldaFrame3D>();
        Match lista = Regex.Match(
            json ?? "",
            "\"obstaculos\"\\s*:\\s*\\[((?:\\s*\\[\\s*\\d+\\s*,\\s*\\d+\\s*\\]\\s*,?)*)\\s*\\]"
        );

        foreach (Match par in Regex.Matches(
                     lista.Groups[1].Value, "\\[\\s*(\\d+)\\s*,\\s*(\\d+)\\s*\\]"))
        {
            celdas.Add(new CeldaFrame3D
            {
                x = int.Parse(par.Groups[1].Value),
                y = int.Parse(par.Groups[2].Value)
            });
        }

        return celdas.ToArray();
    }
}
