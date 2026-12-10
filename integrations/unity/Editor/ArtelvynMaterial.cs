using System;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

namespace Artelvyn.Editor
{
    public static partial class ArtelvynImporter
    {
        [Serializable]
        public sealed class ImportedMaterial
        {
            public string path;
            public string shader;
            public string mask;
            public float repeat_m;
        }

        [Serializable]
        private sealed class SurfaceMaps
        {
            public string schema_version;
            public MaterialGeometry geometry;
            public string normal_convention;
            public string[] orm_channels;
        }

        [Serializable]
        private sealed class MaterialGeometry
        {
            public int texture_px;
            public float repeat_m;
        }

        private static ImportReceipt ImportMaterialManifest(Manifest manifest, string manifestPath, string directory)
        {
            var maps = JsonUtility.FromJson<SurfaceMaps>(Encoding.UTF8.GetString(
                ReadBundleArtifact(manifest, directory, "material-metadata", "material.json")));
            if (maps == null || maps.schema_version != "1.0.0" || maps.geometry == null ||
                !(maps.geometry.repeat_m >= 0.1f && maps.geometry.repeat_m <= 32f) ||
                !(new[] { 64, 128, 256, 512, 1024 }).Contains(maps.geometry.texture_px) ||
                maps.normal_convention != "tangent-space-positive-y" || maps.orm_channels == null ||
                !maps.orm_channels.SequenceEqual(new[] { "occlusion", "roughness", "metallic" }))
                throw new InvalidDataException("Unsupported Artelvyn PBR map layout.");

            int size = maps.geometry.texture_px;
            string albedoPath = directory + "/albedo.png";
            string normalPath = directory + "/normal.png";
            byte[] albedo = ReadBundleArtifact(manifest, directory, "albedo", "albedo.png");
            byte[] normal = ReadBundleArtifact(manifest, directory, "normal", "normal.png");
            byte[] orm = ReadBundleArtifact(manifest, directory, "orm", "orm.png");
            foreach (byte[] png in new[] { albedo, normal, orm })
                if (png.Length < 24 || PngInteger(png, 16) != size || PngInteger(png, 20) != size)
                    throw new InvalidDataException("PBR map dimensions disagree with material.json.");

            var pipeline = GraphicsSettings.currentRenderPipeline;
            bool urp = pipeline != null && pipeline.GetType().Name == "UniversalRenderPipelineAsset";
            if (pipeline != null && !urp)
                throw new InvalidDataException("Use the portable PBR maps with this project's render pipeline.");
            string shaderName = urp ? "Universal Render Pipeline/Lit" : "Standard";
            Shader shader = Shader.Find(shaderName);
            if (shader == null)
                throw new InvalidDataException("Unity could not load " + shaderName + ".");

            string label = "artelvyn-source-" + HexHash(File.ReadAllBytes(manifestPath));
            string materialPath = directory + "/ArtelvynMaterial.mat";
            string maskPath = directory + "/ArtelvynMask.asset";
            var material = ExistingMaterialAsset<Material>(materialPath, label);
            var mask = ExistingMaterialAsset<Texture2D>(maskPath, label);
            if (material != null && material.shader != shader)
                throw new InvalidDataException("The existing Artelvyn material uses a different render pipeline.");
            var albedoImporter = AssetImporter.GetAtPath(albedoPath) as TextureImporter;
            var normalImporter = AssetImporter.GetAtPath(normalPath) as TextureImporter;
            if (albedoImporter == null || normalImporter == null)
                throw new InvalidDataException("Unity could not open the base color and normal textures.");

            if (mask == null)
            {
                mask = BuildMaterialMask(orm, size);
                AssetDatabase.CreateAsset(mask, maskPath);
                AssetDatabase.SetLabels(mask, new[] { label });
            }
            ConfigureMaterialTexture(albedoImporter, TextureImporterType.Default, true);
            ConfigureMaterialTexture(normalImporter, TextureImporterType.NormalMap, false);
            if (material == null)
            {
                material = new Material(shader) { name = manifest.asset.asset_id };
                AssetDatabase.CreateAsset(material, materialPath);
                AssetDatabase.SetLabels(material, new[] { label });
            }
            material.SetTexture(urp ? "_BaseMap" : "_MainTex", AssetDatabase.LoadAssetAtPath<Texture2D>(albedoPath));
            material.SetTexture("_BumpMap", AssetDatabase.LoadAssetAtPath<Texture2D>(normalPath));
            material.SetTexture("_MetallicGlossMap", mask);
            material.SetTexture("_OcclusionMap", mask);
            material.SetFloat("_SmoothnessTextureChannel", 0);
            material.SetFloat(urp ? "_Smoothness" : "_GlossMapScale", 1);
            material.EnableKeyword("_NORMALMAP");
            material.EnableKeyword(urp ? "_METALLICSPECGLOSSMAP" : "_METALLICGLOSSMAP");
            if (urp)
                material.EnableKeyword("_OCCLUSIONMAP");
            EditorUtility.SetDirty(material);
            AssetDatabase.SaveAssetIfDirty(material);
            return new ImportReceipt { manifest = manifestPath, sprites = Array.Empty<ImportedSprite>(),
                clips = Array.Empty<ImportedClip>(), material = new ImportedMaterial {
                    path = materialPath, shader = shaderName, mask = maskPath, repeat_m = maps.geometry.repeat_m } };
        }

        private static T ExistingMaterialAsset<T>(string path, string label) where T : UnityEngine.Object
        {
            if (File.Exists(path + ".meta"))
                CheckNoLinks((path + ".meta").Split('/'));
            if (File.Exists(path) || Directory.Exists(path))
                CheckNoLinks(path.Split('/'));
            var existing = AssetDatabase.LoadMainAssetAtPath(path);
            if (existing == null && !File.Exists(path) && !Directory.Exists(path) && !File.Exists(path + ".meta"))
                return null;
            if (existing is T compatible && AssetDatabase.GetLabels(existing).Contains(label))
                return compatible;
            throw new InvalidDataException("A different asset occupies " + path);
        }

        private static Texture2D BuildMaterialMask(byte[] orm, int size)
        {
            var input = new Texture2D(2, 2, TextureFormat.RGBA32, false, true);
            try
            {
                if (!ImageConversion.LoadImage(input, orm) || input.width != size || input.height != size)
                    throw new InvalidDataException("Unity could not decode the verified ORM texture.");
                Color32[] pixels = input.GetPixels32();
                for (int index = 0; index < pixels.Length; index++)
                {
                    Color32 value = pixels[index];
                    pixels[index] = new Color32(value.b, value.r, 0, (byte)(255 - value.g));
                }
                var texture = new Texture2D(size, size, TextureFormat.RGBA32, true, true) {
                    name = "Artelvyn surface mask", wrapMode = TextureWrapMode.Repeat, filterMode = FilterMode.Bilinear };
                texture.SetPixels32(pixels);
                texture.Apply();
                return texture;
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(input);
            }
        }

        private static void ConfigureMaterialTexture(TextureImporter importer, TextureImporterType type, bool srgb)
        {
            if (importer.textureType == type && importer.sRGBTexture == srgb && importer.wrapMode == TextureWrapMode.Repeat &&
                !importer.convertToNormalmap && !importer.flipGreenChannel && importer.mipmapEnabled)
                return;
            importer.textureType = type;
            importer.sRGBTexture = srgb;
            importer.wrapMode = TextureWrapMode.Repeat;
            importer.convertToNormalmap = false;
            importer.flipGreenChannel = false;
            importer.mipmapEnabled = true;
            importer.SaveAndReimport();
        }
    }
}
