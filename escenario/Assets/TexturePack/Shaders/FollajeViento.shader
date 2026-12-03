// Texture Pack - Follaje con viento (URP).
// Las hojas se mecen con el viento (desplazamiento de vertices en el tiempo),
// reciben la luz del sol con iluminacion "envolvente" (wrap) para que no se vean
// planas, tienen variacion de color por arbol y proyectan/reciben sombras.
Shader "TexturePack/FollajeViento"
{
    Properties
    {
        _BaseColor ("Color base", Color) = (0.24, 0.45, 0.17, 1)
        _ColorPuntas ("Color de las puntas (arriba)", Color) = (0.55, 0.68, 0.25, 1)
        _ColorSombra ("Color en sombra", Color) = (0.08, 0.16, 0.08, 1)
        _VariacionColor ("Variacion de color entre arboles", Range(0, 1)) = 0.35
        _FuerzaViento ("Fuerza del viento", Range(0, 1)) = 0.12
        _VelocidadViento ("Velocidad del viento", Range(0, 5)) = 1.3
        _DireccionViento ("Direccion del viento (XZ)", Vector) = (1, 0, 0.35, 0)
        _Envolvente ("Luz envolvente", Range(0, 1)) = 0.5
    }

    SubShader
    {
        Tags
        {
            "RenderType" = "Opaque"
            "Queue" = "Geometry"
            "RenderPipeline" = "UniversalPipeline"
        }

        HLSLINCLUDE
        #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"

        CBUFFER_START(UnityPerMaterial)
            float4 _BaseColor;
            float4 _ColorPuntas;
            float4 _ColorSombra;
            float _VariacionColor;
            float _FuerzaViento;
            float _VelocidadViento;
            float4 _DireccionViento;
            float _Envolvente;
        CBUFFER_END

        float Hash(float2 p)
        {
            return frac(sin(dot(p, float2(12.9898, 78.233))) * 43758.5453);
        }

        // Desplaza el vertice con el viento. La parte de arriba se mueve mas que la de abajo.
        float3 AplicarViento(float3 positionOS, float3 positionWS)
        {
            float3 origen = TransformObjectToWorld(float3(0, 0, 0));
            float fase = Hash(origen.xz) * 6.2831;
            float altura = saturate(positionOS.y + 0.5);
            float t = _Time.y * _VelocidadViento;

            float3 dir = normalize(float3(_DireccionViento.x, 0, _DireccionViento.z) + 1e-4);
            float rafaga = sin(t + fase) * 0.7 + sin(t * 2.3 + fase * 1.7) * 0.3;
            float temblor = sin(t * 6.0 + positionWS.x * 3.0 + positionWS.z * 2.0) * 0.15;

            return positionWS + dir * (rafaga + temblor) * _FuerzaViento * altura;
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
            #pragma multi_compile_fog
            #pragma multi_compile_instancing

            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"

            struct Attributes
            {
                float4 positionOS : POSITION;
                float3 normalOS : NORMAL;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                float3 positionWS : TEXCOORD0;
                float3 normalWS : TEXCOORD1;
                float altura : TEXCOORD2;
                float variacion : TEXCOORD3;
                float fog : TEXCOORD4;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            Varyings vert(Attributes entrada)
            {
                Varyings salida = (Varyings)0;
                UNITY_SETUP_INSTANCE_ID(entrada);
                UNITY_TRANSFER_INSTANCE_ID(entrada, salida);

                float3 positionWS = TransformObjectToWorld(entrada.positionOS.xyz);
                positionWS = AplicarViento(entrada.positionOS.xyz, positionWS);

                salida.positionWS = positionWS;
                salida.positionCS = TransformWorldToHClip(positionWS);
                salida.normalWS = TransformObjectToWorldNormal(entrada.normalOS);
                salida.altura = saturate(entrada.positionOS.y + 0.5);
                salida.variacion = Hash(TransformObjectToWorld(float3(0, 0, 0)).xz);
                salida.fog = ComputeFogFactor(salida.positionCS.z);
                return salida;
            }

            half4 frag(Varyings entrada) : SV_Target
            {
                UNITY_SETUP_INSTANCE_ID(entrada);
                float3 normalWS = normalize(entrada.normalWS);

                float4 shadowCoord = TransformWorldToShadowCoord(entrada.positionWS);
                Light sol = GetMainLight(shadowCoord);

                float ndl = dot(normalWS, sol.direction);
                float envolvente = saturate((ndl + _Envolvente) / (1.0 + _Envolvente));
                float luz = envolvente * sol.shadowAttenuation * sol.distanceAttenuation;

                // Color: mas claro arriba, con variacion por arbol.
                float3 albedo = lerp(_BaseColor.rgb, _ColorPuntas.rgb, entrada.altura * entrada.altura);
                albedo *= lerp(1.0 - _VariacionColor * 0.5, 1.0 + _VariacionColor * 0.5, entrada.variacion);

                float3 ambiente = SampleSH(normalWS) * albedo;
                float3 directa = albedo * sol.color * luz;
                float3 color = lerp(_ColorSombra.rgb * ambiente * 2.0, ambiente, 0.5) + directa;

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
            #pragma multi_compile_instancing

            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"

            float3 _LightDirection;

            struct Attributes
            {
                float4 positionOS : POSITION;
                float3 normalOS : NORMAL;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            struct Varyings
            {
                float4 positionCS : SV_POSITION;
            };

            Varyings vert(Attributes entrada)
            {
                Varyings salida;
                UNITY_SETUP_INSTANCE_ID(entrada);
                float3 positionWS = TransformObjectToWorld(entrada.positionOS.xyz);
                positionWS = AplicarViento(entrada.positionOS.xyz, positionWS);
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

            half4 frag(Varyings entrada) : SV_Target
            {
                return 0;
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
            #pragma multi_compile_instancing

            struct Attributes
            {
                float4 positionOS : POSITION;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            struct Varyings
            {
                float4 positionCS : SV_POSITION;
            };

            Varyings vert(Attributes entrada)
            {
                Varyings salida;
                UNITY_SETUP_INSTANCE_ID(entrada);
                float3 positionWS = TransformObjectToWorld(entrada.positionOS.xyz);
                positionWS = AplicarViento(entrada.positionOS.xyz, positionWS);
                salida.positionCS = TransformWorldToHClip(positionWS);
                return salida;
            }

            half frag(Varyings entrada) : SV_Target
            {
                return 0;
            }
            ENDHLSL
        }
    }

    FallBack "Universal Render Pipeline/Lit"
}
