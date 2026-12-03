// Texture Pack - Suelo de pasto (URP).
// Para el plano de pasto que rodea al campo. Usa coordenadas del mundo, mezcla
// la textura a varias escalas (asi no se nota que se repite), agrega manchas
// grandes de color (zonas mas verdes y mas secas) y no tiene brillo especular.
Shader "TexturePack/SueloPasto"
{
    Properties
    {
        _BaseMap ("Textura de pasto", 2D) = "white" {}
        _BumpMap ("Normal map", 2D) = "bump" {}
        _FuerzaNormal ("Fuerza del relieve", Range(0, 2)) = 0.6
        _Escala ("Tamano de la textura (m)", Float) = 16
        _ColorVerde ("Tono verde", Color) = (0.95, 1.0, 0.85, 1)
        _ColorSeco ("Tono seco", Color) = (1.15, 1.05, 0.70, 1)
        _EscalaManchas ("Tamano de las manchas (m)", Float) = 380
        _Brillo ("Brillo general", Range(0.3, 1.5)) = 0.9
        _ColorBruma ("Color de la bruma", Color) = (0.68, 0.78, 0.88, 1)
        _DensidadBruma ("Densidad de la bruma", Range(0, 0.003)) = 0.00014
        _BrumaMaxima ("Bruma maxima", Range(0, 1)) = 0.6
    }

    SubShader
    {
        Tags { "RenderType" = "Opaque" "Queue" = "Geometry" "RenderPipeline" = "UniversalPipeline" }

        HLSLINCLUDE
        #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"

        CBUFFER_START(UnityPerMaterial)
            float4 _BaseMap_ST;
            float4 _BumpMap_ST;
            float _FuerzaNormal;
            float _Escala;
            float4 _ColorVerde;
            float4 _ColorSeco;
            float _EscalaManchas;
            float _Brillo;
            float4 _ColorBruma;
            float _DensidadBruma;
            float _BrumaMaxima;
        CBUFFER_END
        ENDHLSL

        Pass
        {
            Name "ForwardLit"
            Tags { "LightMode" = "UniversalForward" }

            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma multi_compile _ _MAIN_LIGHT_SHADOWS _MAIN_LIGHT_SHADOWS_CASCADE _MAIN_LIGHT_SHADOWS_SCREEN
            #pragma multi_compile_fragment _ _SHADOWS_SOFT _SHADOWS_SOFT_LOW _SHADOWS_SOFT_MEDIUM _SHADOWS_SOFT_HIGH
            #pragma multi_compile_fragment _ _SCREEN_SPACE_OCCLUSION
            #pragma multi_compile_fog

            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"

            TEXTURE2D(_BaseMap);
            SAMPLER(sampler_BaseMap);
            TEXTURE2D(_BumpMap);
            SAMPLER(sampler_BumpMap);

            struct Attributes
            {
                float4 positionOS : POSITION;
            };

            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                float3 positionWS : TEXCOORD0;
                float fog : TEXCOORD1;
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
                for (int k = 0; k < 4; k++)
                {
                    v += a * Ruido(p);
                    p = p * 2.03 + 17.1;
                    a *= 0.5;
                }
                return v;
            }

            Varyings vert(Attributes entrada)
            {
                Varyings salida;
                float3 positionWS = TransformObjectToWorld(entrada.positionOS.xyz);
                salida.positionWS = positionWS;
                salida.positionCS = TransformWorldToHClip(positionWS);
                salida.fog = ComputeFogFactor(salida.positionCS.z);
                return salida;
            }

            half4 frag(Varyings entrada) : SV_Target
            {
                float2 p = entrada.positionWS.xz;
                float distancia = length(entrada.positionWS - _WorldSpaceCameraPos);

                // Dos escalas rotadas: rompe la repeticion.
                float2 uv1 = p / _Escala;
                float2 uv2 = float2(p.x * 0.8 - p.y * 0.6, p.x * 0.6 + p.y * 0.8) / (_Escala * 2.7);
                float3 c1 = SAMPLE_TEXTURE2D(_BaseMap, sampler_BaseMap, uv1).rgb;
                float3 c2 = SAMPLE_TEXTURE2D(_BaseMap, sampler_BaseMap, uv2).rgb;
                float3 c3 = SAMPLE_TEXTURE2D(_BaseMap, sampler_BaseMap, p / (_Escala * 9.0)).rgb;
                float3 albedo = lerp(c1 * 0.6 + c2 * 0.4, c2 * 0.5 + c3 * 0.5, saturate(distancia / 700.0));

                // Manchas grandes: zonas mas verdes y zonas mas secas.
                float manchas = Fbm(p / _EscalaManchas);
                float detalle = Fbm(p / 37.0);
                float mezcla = saturate((manchas - 0.35) * 2.2 + (detalle - 0.5) * 0.4);
                albedo *= lerp(_ColorVerde.rgb, _ColorSeco.rgb, mezcla) * _Brillo;

                // Relieve con el normal map (plano horizontal: tangente = X, bitangente = Z).
                float3 n = UnpackNormalScale(SAMPLE_TEXTURE2D(_BumpMap, sampler_BumpMap, uv1), _FuerzaNormal);
                float3 normalWS = normalize(float3(n.x, n.z, n.y));

                float4 shadowCoord = TransformWorldToShadowCoord(entrada.positionWS);
                Light sol = GetMainLight(shadowCoord);
                float luz = saturate(dot(normalWS, sol.direction)) * sol.shadowAttenuation;
                float3 ambiente = SampleSH(normalWS);

                #if defined(_SCREEN_SPACE_OCCLUSION)
                    AmbientOcclusionFactor ao = GetScreenSpaceAmbientOcclusion(GetNormalizedScreenSpaceUV(entrada.positionCS));
                    ambiente *= ao.indirectAmbientOcclusion;
                    luz *= ao.directAmbientOcclusion;
                #endif

                float3 color = albedo * (ambiente + sol.color * luz);

                float bruma = (1.0 - exp(-distancia * _DensidadBruma)) * _BrumaMaxima;
                color = lerp(color, _ColorBruma.rgb, saturate(bruma));
                color = MixFog(color, entrada.fog);
                return half4(color, 1.0);
            }
            ENDHLSL
        }

        Pass
        {
            Name "DepthOnly"
            Tags { "LightMode" = "DepthOnly" }
            ZWrite On
            ColorMask R

            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag

            struct Attributes { float4 positionOS : POSITION; };
            struct Varyings { float4 positionCS : SV_POSITION; };

            Varyings vert(Attributes entrada)
            {
                Varyings salida;
                salida.positionCS = TransformObjectToHClip(entrada.positionOS.xyz);
                return salida;
            }

            half frag(Varyings entrada) : SV_Target { return 0; }
            ENDHLSL
        }
    }

    FallBack "Universal Render Pipeline/Unlit"
}
