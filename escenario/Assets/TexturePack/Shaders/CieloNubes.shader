// Texture Pack - Cielo con nubes (skybox para URP).
// Degradado de cielo, sol con resplandor y nubes procedurales que se mueven.
Shader "TexturePack/CieloNubes"
{
    Properties
    {
        _ColorCenit ("Color arriba", Color) = (0.16, 0.38, 0.74, 1)
        _ColorHorizonte ("Color del horizonte", Color) = (0.72, 0.83, 0.93, 1)
        _ColorSuelo ("Color bajo el horizonte", Color) = (0.42, 0.48, 0.45, 1)
        _Exponente ("Curva del degradado", Range(0.1, 3)) = 0.55
        _DirSol ("Direccion hacia el sol", Vector) = (0.4, 0.6, 0.6, 0)
        _ColorSol ("Color del sol", Color) = (1, 0.92, 0.78, 1)
        _TamanoSol ("Tamano del sol", Range(0.99, 0.99999)) = 0.9993
        _IntensidadSol ("Intensidad del sol", Range(0, 40)) = 18
        _ColorNube ("Color de las nubes", Color) = (1, 1, 1, 1)
        _ColorNubeSombra ("Sombra de las nubes", Color) = (0.62, 0.68, 0.78, 1)
        _Cobertura ("Cobertura de nubes", Range(0, 1)) = 0.5
        _Suavidad ("Suavidad de las nubes", Range(0.01, 0.6)) = 0.28
        _EscalaNubes ("Escala de las nubes", Float) = 1.6
        _VelocidadNubes ("Velocidad de las nubes", Float) = 0.006
        _OpacidadNubes ("Opacidad de las nubes", Range(0, 1)) = 0.92
    }

    SubShader
    {
        Tags { "Queue" = "Background" "RenderType" = "Background" "PreviewType" = "Skybox" "RenderPipeline" = "UniversalPipeline" }
        Cull Off
        ZWrite Off

        Pass
        {
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"

            CBUFFER_START(UnityPerMaterial)
                float4 _ColorCenit;
                float4 _ColorHorizonte;
                float4 _ColorSuelo;
                float _Exponente;
                float4 _DirSol;
                float4 _ColorSol;
                float _TamanoSol;
                float _IntensidadSol;
                float4 _ColorNube;
                float4 _ColorNubeSombra;
                float _Cobertura;
                float _Suavidad;
                float _EscalaNubes;
                float _VelocidadNubes;
                float _OpacidadNubes;
            CBUFFER_END

            struct Attributes { float4 positionOS : POSITION; };
            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                float3 direccion : TEXCOORD0;
            };

            float Hash21(float2 p)
            {
                p = frac(p * float2(123.34, 456.21));
                p += dot(p, p + 45.32);
                return frac(p.x * p.y);
            }

            float Ruido(float2 p)
            {
                float2 i = floor(p);
                float2 f = frac(p);
                float a = Hash21(i);
                float b = Hash21(i + float2(1, 0));
                float c = Hash21(i + float2(0, 1));
                float d = Hash21(i + float2(1, 1));
                float2 u = f * f * (3.0 - 2.0 * f);
                return lerp(lerp(a, b, u.x), lerp(c, d, u.x), u.y);
            }

            float Fbm(float2 p)
            {
                float v = 0.0;
                float a = 0.5;
                for (int k = 0; k < 6; k++)
                {
                    v += a * Ruido(p);
                    p = p * 2.02 + float2(13.7, 9.2);
                    a *= 0.5;
                }
                return v;
            }

            Varyings vert(Attributes entrada)
            {
                Varyings salida;
                salida.positionCS = TransformObjectToHClip(entrada.positionOS.xyz);
                salida.direccion = entrada.positionOS.xyz;
                return salida;
            }

            half4 frag(Varyings entrada) : SV_Target
            {
                float3 d = normalize(entrada.direccion);
                float h = d.y;

                float3 cielo = lerp(_ColorHorizonte.rgb, _ColorCenit.rgb, pow(saturate(h), _Exponente));
                cielo = lerp(cielo, _ColorSuelo.rgb, saturate(-h * 6.0));

                float3 dirSol = normalize(_DirSol.xyz);
                float s = saturate(dot(d, dirSol));
                float disco = smoothstep(_TamanoSol, _TamanoSol + 0.0003, s);
                float resplandor = pow(s, 600.0) * 1.5 + pow(s, 48.0) * 0.35 + pow(s, 6.0) * 0.12;
                cielo += _ColorSol.rgb * resplandor;

                // Nubes proyectadas sobre un "techo" plano.
                if (h > 0.0)
                {
                    float2 uv = d.xz / (h + 0.12) * _EscalaNubes;
                    float2 viento = float2(1.0, 0.35) * _Time.y * _VelocidadNubes;
                    float forma = Fbm(uv + viento);
                    float cobertura = smoothstep(1.0 - _Cobertura - _Suavidad, 1.0 - _Cobertura + _Suavidad, forma);

                    // Iluminacion: comparar con el ruido desplazado hacia el sol.
                    float haciaSol = Fbm(uv + viento + dirSol.xz * 0.12);
                    float luz = saturate(0.55 + (forma - haciaSol) * 3.5);
                    float3 nube = lerp(_ColorNubeSombra.rgb, _ColorNube.rgb, luz);
                    nube += _ColorSol.rgb * pow(s, 8.0) * 0.6 * (1.0 - cobertura * 0.5);

                    float desvanecer = smoothstep(0.0, 0.18, h);
                    cielo = lerp(cielo, nube, cobertura * desvanecer * _OpacidadNubes);
                }

                // El disco del sol encima de todo (pero tapado por nubes densas).
                cielo += _ColorSol.rgb * disco * _IntensidadSol;
                return half4(cielo, 1.0);
            }
            ENDHLSL
        }
    }
    FallBack Off
}
