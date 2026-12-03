// Texture Pack - Paisaje (URP).
// Shader para la decoracion generada: montanas, bosques, granja, cerca, rocas.
// - El color viene del color de cada vertice (RGB).
// - El canal alfa del vertice dice cuanto se mueve con el viento (0 = base, 1 = punta).
// - Bruma por distancia (perspectiva aerea): lo lejano se vuelve azulado.
Shader "TexturePack/Paisaje"
{
    Properties
    {
        _Tinte ("Tinte", Color) = (1, 1, 1, 1)
        _Viento ("Movimiento por viento (m)", Range(0, 3)) = 0
        _VelocidadViento ("Velocidad del viento", Range(0, 5)) = 1.1
        _DireccionViento ("Direccion del viento (XZ)", Vector) = (1, 0, 0.35, 0)
        _Envolvente ("Luz envolvente", Range(0, 1)) = 0.25
        _ColorBruma ("Color de la bruma", Color) = (0.68, 0.78, 0.88, 1)
        _DensidadBruma ("Densidad de la bruma", Range(0, 0.003)) = 0.0002
        _BrumaMaxima ("Bruma maxima", Range(0, 1)) = 0.7
    }

    SubShader
    {
        Tags { "RenderType" = "Opaque" "Queue" = "Geometry" "RenderPipeline" = "UniversalPipeline" }

        HLSLINCLUDE
        #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"

        CBUFFER_START(UnityPerMaterial)
            float4 _Tinte;
            float _Viento;
            float _VelocidadViento;
            float4 _DireccionViento;
            float _Envolvente;
            float4 _ColorBruma;
            float _DensidadBruma;
            float _BrumaMaxima;
        CBUFFER_END

        float3 AplicarViento(float3 positionWS, float peso)
        {
            float t = _Time.y * _VelocidadViento;
            float3 dir = normalize(float3(_DireccionViento.x, 0, _DireccionViento.z) + 1e-4);
            float onda = sin(t + positionWS.x * 0.021 + positionWS.z * 0.017) * 0.7
                       + sin(t * 2.3 + positionWS.x * 0.05) * 0.3;
            return positionWS + dir * onda * _Viento * peso * peso;
        }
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

            struct Attributes
            {
                float4 positionOS : POSITION;
                float3 normalOS : NORMAL;
                float4 color : COLOR;
            };

            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                float3 positionWS : TEXCOORD0;
                float3 normalWS : TEXCOORD1;
                float4 color : TEXCOORD2;
                float fog : TEXCOORD3;
            };

            Varyings vert(Attributes entrada)
            {
                Varyings salida = (Varyings)0;
                float3 positionWS = TransformObjectToWorld(entrada.positionOS.xyz);
                positionWS = AplicarViento(positionWS, entrada.color.a);
                salida.positionWS = positionWS;
                salida.positionCS = TransformWorldToHClip(positionWS);
                salida.normalWS = TransformObjectToWorldNormal(entrada.normalOS);
                salida.color = entrada.color;
                salida.fog = ComputeFogFactor(salida.positionCS.z);
                return salida;
            }

            half4 frag(Varyings entrada) : SV_Target
            {
                float3 normalWS = normalize(entrada.normalWS);
                float4 shadowCoord = TransformWorldToShadowCoord(entrada.positionWS);
                Light sol = GetMainLight(shadowCoord);

                float ndl = dot(normalWS, sol.direction);
                float luz = saturate((ndl + _Envolvente) / (1.0 + _Envolvente));
                luz *= sol.shadowAttenuation;

                // Los colores de vertice vienen en sRGB: el proyecto trabaja en espacio lineal.
                float3 albedo = entrada.color.rgb;
                #if !defined(UNITY_COLORSPACE_GAMMA)
                    albedo = SRGBToLinear(albedo);
                #endif
                albedo *= _Tinte.rgb;
                float3 ambiente = SampleSH(normalWS);

                #if defined(_SCREEN_SPACE_OCCLUSION)
                    float2 uvPantalla = GetNormalizedScreenSpaceUV(entrada.positionCS);
                    AmbientOcclusionFactor ao = GetScreenSpaceAmbientOcclusion(uvPantalla);
                    ambiente *= ao.indirectAmbientOcclusion;
                    luz *= ao.directAmbientOcclusion;
                #endif

                float3 color = albedo * (ambiente + sol.color * luz);

                float distancia = length(entrada.positionWS - _WorldSpaceCameraPos);
                float bruma = (1.0 - exp(-distancia * _DensidadBruma)) * _BrumaMaxima;
                color = lerp(color, _ColorBruma.rgb, saturate(bruma));

                color = MixFog(color, entrada.fog);
                return half4(color, 1.0);
            }
            ENDHLSL
        }

        Pass
        {
            Name "ShadowCaster"
            Tags { "LightMode" = "ShadowCaster" }
            ZWrite On
            ZTest LEqual
            ColorMask 0

            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"

            float3 _LightDirection;

            struct Attributes
            {
                float4 positionOS : POSITION;
                float3 normalOS : NORMAL;
                float4 color : COLOR;
            };

            struct Varyings
            {
                float4 positionCS : SV_POSITION;
            };

            Varyings vert(Attributes entrada)
            {
                Varyings salida;
                float3 positionWS = TransformObjectToWorld(entrada.positionOS.xyz);
                positionWS = AplicarViento(positionWS, entrada.color.a);
                float3 normalWS = TransformObjectToWorldNormal(entrada.normalOS);
                float4 positionCS = TransformWorldToHClip(ApplyShadowBias(positionWS, normalWS, _LightDirection));
                #if UNITY_REVERSED_Z
                    positionCS.z = min(positionCS.z, UNITY_NEAR_CLIP_VALUE);
                #else
                    positionCS.z = max(positionCS.z, UNITY_NEAR_CLIP_VALUE);
                #endif
                salida.positionCS = positionCS;
                return salida;
            }

            half4 frag(Varyings entrada) : SV_Target { return 0; }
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

            struct Attributes
            {
                float4 positionOS : POSITION;
                float4 color : COLOR;
            };

            struct Varyings
            {
                float4 positionCS : SV_POSITION;
            };

            Varyings vert(Attributes entrada)
            {
                Varyings salida;
                float3 positionWS = TransformObjectToWorld(entrada.positionOS.xyz);
                positionWS = AplicarViento(positionWS, entrada.color.a);
                salida.positionCS = TransformWorldToHClip(positionWS);
                return salida;
            }

            half frag(Varyings entrada) : SV_Target { return 0; }
            ENDHLSL
        }
    }

    FallBack "Universal Render Pipeline/Unlit"
}
