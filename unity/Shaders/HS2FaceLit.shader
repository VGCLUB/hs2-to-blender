Shader "HS2/FaceLit"
{
    Properties
    {
        [MainTexture] _BaseMap("Base Map (Skin UV0)", 2D) = "white" {}
        [MainColor] _BaseColor("Base Color", Color) = (1,1,1,1)
        _Smoothness("Smoothness", Range(0.0, 1.0)) = 0.24
        _Metallic("Metallic", Range(0.0, 1.0)) = 0.0
        [Enum(UnityEngine.Rendering.CullMode)] _Cull("Cull", Float) = 0

        [Header(Eyebrow Layer (UV2))]
        _EyebrowMap("Eyebrow Mask (Alpha, UV2)", 2D) = "black" {}
        _EyebrowColor("Eyebrow Color", Color) = (0.35, 0.25, 0.18, 0.85)
        _EyebrowUV("Eyebrow UV (OffsetX, OffsetY, ScaleX, ScaleY)", Vector) = (0, 0, 1, 1)
        _EyebrowRotation("Eyebrow Rotation (rad)", Range(-0.5, 0.5)) = 0.0
        _EyebrowPivot("Eyebrow Pivot (X, Y)", Vector) = (0.5, 0.45, 0, 0)
        _EyebrowStrength("Eyebrow Strength", Range(0.0, 2.0)) = 1.35
        _EyebrowMultiply("Eyebrow Multiply Skin (Dark Brows)", Range(0.0, 1.0)) = 0.85
        _EyebrowContrast("Eyebrow Mask Gamma", Range(0.5, 3.0)) = 1.55
        _EyebrowThinY("Eyebrow Vertical Thinness", Range(0.5, 2.0)) = 1.15
    }

    SubShader
    {
        Tags
        {
            "RenderType" = "Opaque"
            "RenderPipeline" = "UniversalPipeline"
            "UniversalMaterialType" = "Lit"
            "Queue" = "Geometry"
        }
        LOD 300

        Pass
        {
            Name "ForwardLit"
            Tags { "LightMode" = "UniversalForward" }

            Blend One Zero
            ZWrite On
            Cull [_Cull]

            HLSLPROGRAM
            #pragma target 3.5

            #pragma vertex HS2FaceVert
            #pragma fragment HS2FaceFrag

            #pragma multi_compile _ _MAIN_LIGHT_SHADOWS _MAIN_LIGHT_SHADOWS_CASCADE _MAIN_LIGHT_SHADOWS_SCREEN
            #pragma multi_compile _ _ADDITIONAL_LIGHTS_VERTEX _ADDITIONAL_LIGHTS
            #pragma multi_compile_fragment _ _ADDITIONAL_LIGHT_SHADOWS
            #pragma multi_compile_fragment _ _SHADOWS_SOFT _SHADOWS_SOFT_LOW _SHADOWS_SOFT_MEDIUM _SHADOWS_SOFT_HIGH
            #pragma multi_compile_fragment _ _SCREEN_SPACE_OCCLUSION
            #pragma multi_compile_fragment _ _LIGHT_LAYERS
            #pragma multi_compile_fragment _ _LIGHT_COOKIES
            #pragma multi_compile _ _FORWARD_PLUS
            #pragma multi_compile_fog
            #pragma multi_compile_instancing
            #pragma multi_compile _ EVALUATE_SH_MIXED EVALUATE_SH_VERTEX

            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"

            TEXTURE2D(_BaseMap);
            SAMPLER(sampler_BaseMap);
            TEXTURE2D(_EyebrowMap);
            SAMPLER(sampler_EyebrowMap);

            CBUFFER_START(UnityPerMaterial)
                float4 _BaseMap_ST;
                half4 _BaseColor;
                half _Smoothness;
                half _Metallic;
                half _Cull;

                float4 _EyebrowMap_ST;
                half4 _EyebrowColor;
                float4 _EyebrowUV;
                float _EyebrowRotation;
                float4 _EyebrowPivot;
                half _EyebrowStrength;
                half _EyebrowMultiply;
                half _EyebrowContrast;
                half _EyebrowThinY;
            CBUFFER_END

            struct Attributes
            {
                float4 positionOS : POSITION;
                float3 normalOS   : NORMAL;
                float2 uv0        : TEXCOORD0;
                float2 uv1        : TEXCOORD1;
                UNITY_VERTEX_INPUT_INSTANCE_ID
            };

            struct Varyings
            {
                float4 positionCS  : SV_POSITION;
                float2 uv0         : TEXCOORD0;
                float2 uv1         : TEXCOORD1;
                float3 positionWS  : TEXCOORD2;
                float3 normalWS    : TEXCOORD3;
                half3  vertexSH    : TEXCOORD4;
                half   fogFactor   : TEXCOORD5;
                UNITY_VERTEX_INPUT_INSTANCE_ID
                UNITY_VERTEX_OUTPUT_STEREO
            };

            Varyings HS2FaceVert(Attributes input)
            {
                Varyings output = (Varyings)0;
                UNITY_SETUP_INSTANCE_ID(input);
                UNITY_TRANSFER_INSTANCE_ID(input, output);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(output);

                VertexPositionInputs posInputs = GetVertexPositionInputs(input.positionOS.xyz);
                VertexNormalInputs normInputs = GetVertexNormalInputs(input.normalOS);

                output.positionCS = posInputs.positionCS;
                output.positionWS = posInputs.positionWS;
                output.normalWS = NormalizeNormalPerVertex(normInputs.normalWS);
                output.uv0 = TRANSFORM_TEX(input.uv0, _BaseMap);
                output.uv1 = input.uv1;
                output.vertexSH = SampleSHVertex(output.normalWS);
                output.fogFactor = ComputeFogFactor(posInputs.positionCS.z);
                return output;
            }

            half4 HS2FaceFrag(Varyings input) : SV_Target
            {
                UNITY_SETUP_INSTANCE_ID(input);
                UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(input);

                half4 baseTex = SAMPLE_TEXTURE2D(_BaseMap, sampler_BaseMap, input.uv0);
                half3 albedo = baseTex.rgb * _BaseColor.rgb;

                // Composite HS2 eyebrows on UV2 (UVMap_2)
                if (_EyebrowStrength > 0.001h && _EyebrowColor.a > 0.001h)
                {
                    float2 scale = float2(
                        abs(_EyebrowUV.z) > 1e-4 ? _EyebrowUV.z : 1.0,
                        (abs(_EyebrowUV.w) > 1e-4 ? _EyebrowUV.w : 1.0) * _EyebrowThinY
                    );
                    float2 ebOffset = float2(-_EyebrowUV.x, _EyebrowUV.y);
                    float2 ebUV = (input.uv1 + ebOffset - _EyebrowPivot.xy) * scale;
                    float s = sin(_EyebrowRotation);
                    float c = cos(_EyebrowRotation);
                    ebUV = float2(ebUV.x * c - ebUV.y * s, ebUV.x * s + ebUV.y * c);
                    ebUV += _EyebrowPivot.xy;

                    // Clip outside [0, 1] so eyebrows never repeat across the head
                    half inBounds = step(0.0, ebUV.x) * step(ebUV.x, 1.0)
                                  * step(0.0, ebUV.y) * step(ebUV.y, 1.0);
                    half ebMask = SAMPLE_TEXTURE2D(_EyebrowMap, sampler_EyebrowMap, ebUV).a * inBounds;
                    ebMask = pow(saturate(ebMask), _EyebrowContrast);
                    half ebFactor = saturate(ebMask * _EyebrowColor.a * _EyebrowStrength);
                    // Only multiply dark/medium brows with skin so light/blonde brows stay bright
                    half ebLum = dot(_EyebrowColor.rgb, half3(0.299h, 0.587h, 0.114h));
                    half autoMul = saturate((0.40h - ebLum) * 3.0h) * _EyebrowMultiply;
                    half3 ebTarget = lerp(_EyebrowColor.rgb, albedo * _EyebrowColor.rgb, autoMul);
                    albedo = lerp(albedo, ebTarget, ebFactor);
                }

                InputData inputData = (InputData)0;
                inputData.positionWS = input.positionWS;
                inputData.normalWS = NormalizeNormalPerPixel(input.normalWS);
                inputData.viewDirectionWS = GetWorldSpaceNormalizeViewDir(input.positionWS);
                inputData.shadowCoord = TransformWorldToShadowCoord(input.positionWS);
                inputData.fogCoord = InitializeInputDataFog(float4(input.positionWS, 1.0), input.fogFactor);
                inputData.bakedGI = SampleSHPixel(input.vertexSH, inputData.normalWS);
                inputData.normalizedScreenSpaceUV = GetNormalizedScreenSpaceUV(input.positionCS);
                inputData.shadowMask = half4(1, 1, 1, 1);

                SurfaceData surfaceData = (SurfaceData)0;
                surfaceData.albedo = albedo;
                surfaceData.metallic = _Metallic;
                surfaceData.specular = half3(0.0h, 0.0h, 0.0h);
                surfaceData.smoothness = _Smoothness;
                surfaceData.normalTS = half3(0.0h, 0.0h, 1.0h);
                surfaceData.emission = half3(0.0h, 0.0h, 0.0h);
                surfaceData.occlusion = 1.0h;
                surfaceData.alpha = 1.0h;

                half4 color = UniversalFragmentPBR(inputData, surfaceData);
                color.rgb = MixFog(color.rgb, inputData.fogCoord);
                return color;
            }
            ENDHLSL
        }

        UsePass "Universal Render Pipeline/Lit/ShadowCaster"
        UsePass "Universal Render Pipeline/Lit/DepthOnly"
        UsePass "Universal Render Pipeline/Lit/DepthNormals"
    }

    FallBack "Universal Render Pipeline/Lit"
}
