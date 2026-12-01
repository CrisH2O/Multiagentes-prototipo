using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using UnityEngine;

/// <summary>
/// Modo EN VIVO de Simulacion3D: en lugar de pedir la corrida completa a
/// /simulate, sigue la sesion que corre en servidor_vivo.py (puerto 5058).
///
/// La sesion no pertenece a Unity: la pueden crear el menu o el dashboard, y
/// las ordenes (pausar, reanudar, paro total) llegan desde OpenClaw o el
/// dashboard. Unity la dibuja unos ticks detras y refleja lo que pase.
///
///   POST /sesion               crea la sesion con lo elegido en el menu
///   GET  /estado               sesion activa, paro total, pausas y motivos
///   GET  /mapa, /tractores/ID  tamano del campo, obstaculos y capacidades
///   GET  /fotogramas?desde=N   lo nuevo desde el ultimo tick recibido
/// </summary>
public partial class Simulacion3D
{
    public enum ModoSimulacion
    {
        EnVivo,         // API en vivo (5058)
        Reproduccion    // corrida completa con /simulate (5057)
    }

    private enum Consulta
    {
        Igual,          // sigue la misma sesion
        Cambio,         // se cerro o hay otra
        SinRed          // la API no respondio: reintentar
    }

    [Header("API EN VIVO")]
    public ModoSimulacion modo = ModoSimulacion.EnVivo;
    public string apiUrl = "http://127.0.0.1:5058";

    [Tooltip("Segundos entre consultas a la API")]
    public float intervaloConsulta = 0.25f;

    // Ticks que el dibujo va detras de la simulacion: la curva Catmull-Rom
    // necesita conocer el punto siguiente para no deformarse a medio tramo.
    private const int RetrasoTicks = 2;
    private const int SaltoTicks = 60;      // si se atrasa mas, salta
    private const float EsperaReintento = 1f;
    private const int LargoMotivo = 60;

    private ClienteVivo3D cliente;
    [NonSerialized] private EstadoVivo3D vivo;
    private string sesionVivo;              // id de la sesion que se dibuja
    private bool sesionTerminada;           // el servidor ya no dara mas ticks
    private bool sesionCambio;
    private bool sinRed;
    private float combustibleFinal = -1f;
    private GUIStyle estiloEtiqueta;

    public bool EnVivo { get { return modo == ModoSimulacion.EnVivo; } }
    public EstadoVivo3D Vivo { get { return vivo; } }

    /// <summary>Velocidad de la sesion que se cree, segun la escala 1:N.</summary>
    public float TicksPorSegundoElegidos
    {
        get
        {
            return Mathf.Clamp(
                EscalaActual / Mathf.Max(segundosRealesPorTick, 0.001f), 0.1f, 50f
            );
        }
    }

    /// <summary>Crea una sesion con lo elegido en el menu y la sigue.</summary>
    public void IniciarVivo(bool reemplazar)
    {
        StopAllCoroutines();
        StartCoroutine(CrearYSeguir(reemplazar));
    }

    /// <summary>Sigue la sesion que ya este corriendo, sin crear otra.</summary>
    public void SeguirSesionActiva()
    {
        StopAllCoroutines();
        PrepararEspera();

        if (ClienteListo())
        {
            StartCoroutine(SeguirSesiones());
        }
    }

    private void PrepararEspera()
    {
        // Las ordenes se dan desde otra ventana (Telegram, dashboard): la vista
        // debe seguir avanzando aunque Unity no tenga el foco
        Application.runInBackground = true;

        ReiniciarEstado();
        LimpiarObstaculos();
        vivo = null;
        sesionVivo = null;
        sinRed = false;
        combustibleFinal = -1f;
        estado = "Conectando con la API en vivo...";
    }

    private bool ClienteListo()
    {
        cliente = new ClienteVivo3D(apiUrl);

        if (cliente.TieneToken)
        {
            return true;
        }

        Fallar(
            "Falta el token de Unity. Ponlo en Agentes/config/token_unity.txt o en " +
            "la variable de entorno " + ClienteVivo3D.VariableToken + ", y agregalo " +
            "a Agentes/config/tokens.json."
        );
        return false;
    }

    private IEnumerator CrearYSeguir(bool reemplazar)
    {
        PrepararEspera();

        if (!ClienteListo())
        {
            yield break;
        }

        var parametros = new ParametrosSesion3D
        {
            terreno = terrenoElegido,
            agentes = agentesElegidos,
            estrategia = estrategiaElegida,
            obstaculos = obstaculosSolicitados,
            semilla = semillaSolicitada,
            ticks_por_segundo = TicksPorSegundoElegidos,
            reemplazar = reemplazar
        };

        RespuestaVivo3D creada = null;
        yield return cliente.Post("/sesion", parametros, r => creada = r);

        if (creada.Http == 409 && creada.Codigo == "sesion_activa")
        {
            // Reemplazar la sesion de alguien mas requiere una decision
            conectando = false;
            estado = "Ya hay una sesion corriendo";
            var menu = UnityEngine.Object.FindAnyObjectByType<Menu3D>();

            if (menu != null)
            {
                menu.MostrarConflicto();
            }
            else
            {
                Fallar(creada.Mensaje);
            }

            yield break;
        }

        if (!creada.Ok)
        {
            Fallar(MensajeDe(creada));
            yield break;
        }

        yield return SeguirSesiones();
    }

    private string MensajeDe(RespuestaVivo3D fallo)
    {
        if (fallo.SinRespuesta)
        {
            return "No se pudo conectar con " + apiUrl + " (" + fallo.Mensaje + "). " +
                   "Arranca la API con: python Agentes/servidor_vivo.py";
        }

        return "La API respondio " + fallo.Http +
               (string.IsNullOrEmpty(fallo.Codigo) ? "" : " " + fallo.Codigo) +
               ": " + fallo.Mensaje;
    }

    // =====================================================================
    // SEGUIMIENTO
    // =====================================================================

    /// <summary>
    /// Dibuja la sesion activa y, cuando se cierra o se reemplaza, espera a
    /// la siguiente. Solo termina con "Volver al menu" o un token rechazado.
    /// </summary>
    private IEnumerator SeguirSesiones()
    {
        while (true)
        {
            // 1) Esperar una sesion distinta de la que ya se dibujo
            bool hay = false;

            while (!hay)
            {
                RespuestaVivo3D consulta = null;
                yield return cliente.Get("/estado", r => consulta = r);

                if (consulta.Http == 401 || consulta.Http == 403)
                {
                    Fallar(MensajeDe(consulta));
                    yield break;
                }

                var leido = consulta.Ok ? consulta.Leer<EstadoVivo3D>() : null;

                if (leido != null && string.IsNullOrEmpty(leido.sesion_id))
                {
                    Fallar("La API en vivo es una version anterior: reinicia servidor_vivo.py.");
                    yield break;
                }

                hay = leido != null && leido.sesion_id != sesionVivo;

                if (hay)
                {
                    vivo = leido;
                    break;
                }

                conectando = false;     // permite volver al menu

                if (!terminado)
                {
                    estado = consulta.SinRespuesta
                        ? "La API no responde, reintentando..."
                        : "Sin sesion activa, esperando...";
                }

                yield return new WaitForSecondsRealtime(EsperaReintento);
            }

            // 2) Dibujarla hasta que termine o cambie
            bool preparada = false;
            yield return PrepararSesion(ok => preparada = ok);

            if (!preparada)
            {
                // Se cerro a media carga o fallo la red: volver a intentar
                sesionVivo = null;
                yield return new WaitForSecondsRealtime(EsperaReintento);
                continue;
            }

            Coroutine sondeo = StartCoroutine(Sondear());
            yield return ReproducirVivo();
            StopCoroutine(sondeo);

            if (sesionCambio)
            {
                estado = "La sesion se cerro o se reemplazo";
                continue;
            }

            yield return LeerCierre();
            terminado = true;
            estado = "Sesion terminada";
            ContarCeldasPintadas();
            Debug.Log(
                "[VIVO] sesion terminada | ticks=" + UltimoTick() +
                " | celdas=" + celdasMarcadas.Count +
                " | tractores=" + tractores.Count
            );

            if (autotest)
            {
                Debug.Log("[AUTOTEST] OK | modo=vivo");
                yield return new WaitForSeconds(0.5f);
                Application.Quit(0);
            }
        }
    }

    /// <summary>Terreno, obstaculos, capacidades y fotogramas ya simulados.</summary>
    private IEnumerator PrepararSesion(Action<bool> alTerminar)
    {
        string id = vivo.sesion_id;

        var menu = UnityEngine.Object.FindAnyObjectByType<Menu3D>();
        Terrain deLaSesion = menu != null ? menu.UsarTerreno(vivo.terreno) : null;

        if (deLaSesion != null)
        {
            terreno = deLaSesion;
        }

        ReiniciarEstado();
        LimpiarObstaculos();
        estado = "Cargando la sesion...";
        sesionVivo = id;
        sesionTerminada = false;
        sesionCambio = false;
        sinRed = false;
        combustibleFinal = -1f;

        RespuestaVivo3D mapaHttp = null;
        yield return cliente.Get("/mapa", r => mapaHttp = r);

        RespuestaVivo3D tractorHttp = null;
        yield return cliente.Get("/tractores/0", r => tractorHttp = r);

        var mapa = mapaHttp.Ok ? mapaHttp.Leer<MapaVivo3D>() : null;
        var tractor = tractorHttp.Ok ? tractorHttp.Leer<TractorVivo3D>() : null;

        if (mapa == null || mapa.ancho < 1 || tractor == null)
        {
            alTerminar(false);
            yield break;
        }

        grilla = mapa.ancho;
        maxSemillas = Mathf.Max(1, tractor.semilla_max);
        maxCombustible = Mathf.Max(1f, tractor.combustible_max_L);

        respuesta = new Respuesta3D
        {
            frames = new Frame3D[0],
            obstacles = ClienteVivo3D.LeerObstaculos(mapaHttp.Cuerpo)
        };

        // El mapa y los fotogramas deben ser de la MISMA sesion: consultar
        // comprueba el id, asi un reemplazo a media carga se detecta.
        while (respuesta.frames.Length == 0)
        {
            Consulta resultado = Consulta.Igual;
            yield return Consultar(r => resultado = r);

            if (resultado != Consulta.Igual ||
                (sesionTerminada && respuesta.frames.Length == 0))
            {
                alTerminar(false);
                yield break;
            }

            if (respuesta.frames.Length == 0)
            {
                yield return new WaitForSecondsRealtime(intervaloConsulta);
            }
        }

        conectando = false;
        PrepararEscena();
        estado = "En vivo";

        Debug.Log(
            "[VIVO] sesion " + id + " | terreno=" + vivo.terreno +
            " | tractores=" + tractores.Count + " | ticks ya simulados=" +
            respuesta.frames.Length
        );

        alTerminar(true);
    }

    private IEnumerator Sondear()
    {
        while (!sesionCambio && !sesionTerminada)
        {
            Consulta resultado = Consulta.Igual;
            yield return Consultar(r => resultado = r);

            sinRed = resultado == Consulta.SinRed;
            sesionCambio = resultado == Consulta.Cambio;

            yield return new WaitForSecondsRealtime(
                sinRed ? EsperaReintento : intervaloConsulta
            );
        }
    }

    /// <summary>Una ronda: estado actual y todos los fotogramas pendientes.</summary>
    private IEnumerator Consultar(Action<Consulta> alTerminar)
    {
        RespuestaVivo3D estadoHttp = null;
        yield return cliente.Get("/estado", r => estadoHttp = r);

        EstadoVivo3D leido = estadoHttp.Ok ? estadoHttp.Leer<EstadoVivo3D>() : null;

        if (leido == null || leido.sesion_id != sesionVivo)
        {
            alTerminar(leido != null || estadoHttp.Http == 404
                ? Consulta.Cambio
                : Consulta.SinRed);
            yield break;
        }

        vivo = leido;

        while (true)
        {
            RespuestaVivo3D loteHttp = null;
            yield return cliente.Get(
                "/fotogramas?desde=" + (UltimoTick() + 1), r => loteHttp = r
            );

            FotogramasVivo3D lote = loteHttp.Ok
                ? loteHttp.Leer<FotogramasVivo3D>()
                : null;

            if (lote == null || lote.sesion_id != sesionVivo)
            {
                alTerminar(lote != null || loteHttp.Http == 404
                    ? Consulta.Cambio
                    : Consulta.SinRed);
                yield break;
            }

            AgregarFotogramas(lote.fotogramas);

            if (UltimoTick() >= lote.tick)
            {
                sesionTerminada = lote.estado_sesion == "terminada";
                alTerminar(Consulta.Igual);
                yield break;
            }

            if (lote.fotogramas == null || lote.fotogramas.Length == 0)
            {
                alTerminar(Consulta.SinRed);
                yield break;
            }
        }
    }

    private int UltimoTick()
    {
        return respuesta != null && respuesta.frames != null &&
               respuesta.frames.Length > 0
            ? respuesta.frames[respuesta.frames.Length - 1].tick
            : 0;
    }

    private void AgregarFotogramas(Frame3D[] nuevos)
    {
        if (nuevos == null || nuevos.Length == 0)
        {
            return;
        }

        int antes = respuesta.frames.Length;
        Array.Resize(ref respuesta.frames, antes + nuevos.Length);
        Array.Copy(nuevos, 0, respuesta.frames, antes, nuevos.Length);

        // Antes de PrepararEscena no hay rutas: ella las arma completas
        foreach (Frame3D frame in nuevos)
        {
            for (int i = 0; i < rutas.Count && i < frame.agents.Length; i++)
            {
                int[] pos = frame.agents[i].pos;
                rutas[i].Agregar(CeldaAMundo(terreno, grilla, pos[0], pos[1]));
            }
        }
    }

    /// <summary>Estado definitivo (todos TERMINADO) y combustible usado.</summary>
    private IEnumerator LeerCierre()
    {
        RespuestaVivo3D estadoHttp = null;
        yield return cliente.Get("/estado", r => estadoHttp = r);

        var leido = estadoHttp.Ok ? estadoHttp.Leer<EstadoVivo3D>() : null;

        if (leido == null || leido.sesion_id != sesionVivo)
        {
            yield break;
        }

        vivo = leido;
        float total = 0f;

        for (int i = 0; i < tractores.Count; i++)
        {
            RespuestaVivo3D http = null;
            yield return cliente.Get("/tractores/" + i, r => http = r);

            var tractor = http.Ok ? http.Leer<TractorVivo3D>() : null;

            if (tractor == null)
            {
                yield break;
            }

            total += tractor.combustible_usado_L;
        }

        combustibleFinal = total;
    }

    // =====================================================================
    // REPRODUCCION
    // =====================================================================

    /// <summary>
    /// Avanza a la velocidad de la sesion, un par de ticks detras del ultimo
    /// recibido. Si se atrasa acelera, y si se atrasa mucho (se unio tarde o
    /// la vista estuvo congelada) salta.
    /// </summary>
    private IEnumerator ReproducirVivo()
    {
        float progreso = Mathf.Max(0f, respuesta.frames.Length - 1f - RetrasoTicks);

        while (!sesionCambio)
        {
            int ultimo = respuesta.frames.Length - 1;
            float limite = sesionTerminada ? ultimo : Mathf.Max(0f, ultimo - RetrasoTicks);

            if (!pausado)
            {
                float pendiente = limite - progreso;
                float porSegundo = Mathf.Max(vivo.ticks_por_segundo, 0.1f);

                if (pendiente > SaltoTicks)
                {
                    progreso = limite;
                }
                else
                {
                    // Lo normal es tener pendiente una consulta de ticks
                    float normal = 1f + porSegundo * intervaloConsulta;
                    float ritmo = Mathf.Clamp(pendiente / normal, 0.5f, 4f);
                    progreso = Mathf.Max(progreso, Mathf.Min(
                        limite, progreso + porSegundo * ritmo * Time.deltaTime
                    ));
                }
            }

            int objetivo = Mathf.FloorToInt(progreso);

            while (tickVisible < objetivo)
            {
                tickVisible++;
                AplicarCeldas(tickVisible);
            }

            PosicionarTractores(progreso);

            if (Time.time >= siguienteVolcado)
            {
                VolcarAlphamap();
                siguienteVolcado = Time.time + 0.4f;
            }

            if (sesionTerminada && tickVisible >= ultimo)
            {
                break;
            }

            yield return null;
        }

        VolcarAlphamap();
    }

    // =====================================================================
    // INTERFAZ
    // =====================================================================

    private void TextoVivo(StringBuilder texto)
    {
        if (vivo == null)
        {
            return;
        }

        if (vivo.paro_total)
        {
            texto.AppendLine("*** PARO TOTAL ACTIVO ***");
        }

        if (sinRed)
        {
            texto.AppendLine("(la API no responde, reintentando)");
        }

        float ladoCelda = terreno != null && terreno.terrainData != null
            ? terreno.terrainData.size.x / Mathf.Max(1, grilla)
            : 25f;

        float hectareasPorCelda = ladoCelda * ladoCelda / 10000f;

        texto.AppendLine("Tick: " + vivo.tick);
        texto.AppendLine(
            "Cobertura: " + vivo.cobertura_pct.ToString("F1", CultureInfo.InvariantCulture) +
            "%  (" + (celdasMarcadas.Count * hectareasPorCelda).ToString(
                "F1", CultureInfo.InvariantCulture) + " ha)"
        );
        texto.AppendLine(
            "Faltan: " + (vivo.celdas_restantes * hectareasPorCelda).ToString(
                "F1", CultureInfo.InvariantCulture) + " ha"
        );
        texto.AppendLine(
            "Velocidad: 1:" +
            Mathf.RoundToInt(vivo.ticks_por_segundo * segundosRealesPorTick) +
            (pausado ? "  [VISTA CONGELADA]" : "  (espacio congela la vista)")
        );
        texto.AppendLine(
            "Tiempo de campo: " + FormatoHoras(vivo.tick * segundosRealesPorTick)
        );

        if (vivo.tractores != null)
        {
            texto.AppendLine("---");

            foreach (TractorVivo3D tractor in vivo.tractores)
            {
                texto.AppendLine(
                    "Tractor " + tractor.id + ": " + tractor.estado + MotivoDe(tractor)
                );
            }
        }

        if (terminado && combustibleFinal >= 0f)
        {
            texto.AppendLine("---");
            texto.AppendLine("Combustible: " + combustibleFinal.ToString(
                "F2", CultureInfo.InvariantCulture) + " L");
        }
    }

    private static string MotivoDe(TractorVivo3D tractor)
    {
        string motivo = tractor.motivo_pausa;

        if (string.IsNullOrEmpty(motivo))
        {
            return "";
        }

        motivo = motivo.Replace('\n', ' ').Replace('\r', ' ');

        return " - " + (motivo.Length > LargoMotivo
            ? motivo.Substring(0, LargoMotivo) + "..."
            : motivo);
    }

    /// <summary>
    /// Numero y estado sobre cada tractor. El numero es el id de la API: es el
    /// mismo que se usa al hablar con el agente ("pausa el tractor 1").
    /// </summary>
    private void DibujarEtiquetas()
    {
        Camera camara = Camera.main;

        if (camara == null || vivo == null || vivo.tractores == null)
        {
            return;
        }

        if (estiloEtiqueta == null)
        {
            estiloEtiqueta = new GUIStyle(GUI.skin.box)
            {
                fontSize = 12,
                richText = false,       // el motivo es texto de otra persona
                alignment = TextAnchor.MiddleCenter
            };
            estiloEtiqueta.normal.textColor = Color.white;
        }

        Color anterior = GUI.contentColor;

        for (int i = 0; i < tractores.Count && i < vivo.tractores.Length; i++)
        {
            if (tractores[i] == null)
            {
                continue;
            }

            Vector3 punto = camara.WorldToScreenPoint(
                tractores[i].position + Vector3.up * 5f
            );

            if (punto.z <= 0f)
            {
                continue;
            }

            TractorVivo3D tractor = vivo.tractores[i];
            bool detenido = tractor.estado == "PAUSADO";
            var contenido = new GUIContent(
                detenido ? tractor.id + "  PAUSADO" + MotivoDe(tractor)
                         : tractor.id.ToString()
            );

            Vector2 tamano = estiloEtiqueta.CalcSize(contenido);
            GUI.contentColor = detenido ? new Color(1f, 0.45f, 0.4f) : Color.white;
            GUI.Box(
                new Rect(punto.x - tamano.x / 2f, Screen.height - punto.y - tamano.y,
                         tamano.x + 4f, tamano.y),
                contenido, estiloEtiqueta
            );
        }

        GUI.contentColor = anterior;
    }
}
