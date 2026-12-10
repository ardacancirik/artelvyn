using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using UnityEditor;
using UnityEditor.U2D.Sprites;
using UnityEngine;

namespace Artelvyn.Editor
{
    public static partial class ArtelvynImporter
    {
        [Serializable]
        private sealed class Manifest
        {
            public string schema_version;
            public string project_id;
            public Revision asset;
            public Artifact[] artifacts;
        }

        [Serializable]
        private sealed class Revision
        {
            public string asset_id;
            public int revision;
        }

        [Serializable]
        private sealed class Artifact
        {
            public string role;
            public string path;
            public string sha256;
            public SpriteSettings sprite;
            public SheetSettings atlas;

            public bool IsSheet => role == "sprite-sheet";
            public SpriteSettings Cel => IsSheet ? atlas?.cel : sprite;
        }

        [Serializable]
        private sealed class SheetSettings
        {
            public string schema_version;
            public int width;
            public int height;
            public SpriteSettings cel;
            public Frame[] frames;
            public int duration_ms;
            public bool loop;
        }

        [Serializable]
        private sealed class Frame
        {
            public string name;
            public int x;
            public int y;
            public int start_ms;
            public int duration_ms;
            public string[] events;
        }

        [Serializable]
        private sealed class SpriteSettings
        {
            public int width;
            public int height;
            public float pivot_x;
            public float pivot_y;
            public float pixels_per_unit;
        }

        [Serializable]
        public sealed class ImportedSprite
        {
            public string path;
            public string name;
            public string texture_guid;
            public string sprite_id;
            public string local_file_id;
            public float rect_x;
            public float rect_y;
            public float pivot_x;
            public float pivot_y;
            public float pixels_per_unit;
            public string filter_mode;
        }

        [Serializable]
        public sealed class ImportReceipt
        {
            public string manifest;
            public ImportedSprite[] sprites;
            public ImportedClip[] clips;
            public ImportedTerrain terrain;
            public ImportedMaterial material;
        }

        [MenuItem("Assets/Artelvyn/Import Selected Manifest", true)]
        private static bool IsManifestSelected()
        {
            string path = AssetDatabase.GetAssetPath(Selection.activeObject);
            return !string.IsNullOrEmpty(path) && Path.GetFileName(path) == "artelvyn-manifest.json";
        }

        [MenuItem("Assets/Artelvyn/Import Selected Manifest")]
        private static void ImportSelectedManifest()
        {
            ImportReceipt receipt = Import(AssetDatabase.GetAssetPath(Selection.activeObject));
            Debug.Log(JsonUtility.ToJson(receipt));
        }

        public static void ImportFromCommandLine()
        {
            string[] arguments = Environment.GetCommandLineArgs();
            int flag = Array.IndexOf(arguments, "-artelvynManifest");
            if (flag < 0 || flag + 1 == arguments.Length)
                throw new ArgumentException("Pass -artelvynManifest Assets/.../artelvyn-manifest.json");

            ImportReceipt receipt = Import(arguments[flag + 1]);
            Debug.Log("Artelvyn import receipt: " + JsonUtility.ToJson(receipt));
        }

        public static ImportReceipt Import(string manifestPath)
        {
            if (string.IsNullOrWhiteSpace(manifestPath) || manifestPath.Contains('\\') ||
                !manifestPath.StartsWith("Assets/", StringComparison.Ordinal) ||
                Path.GetFileName(manifestPath) != "artelvyn-manifest.json")
                throw new ArgumentException("Select a versioned Artelvyn manifest inside Assets.");

            string[] parts = manifestPath.Split('/');
            if (parts.Any(part => part.Length == 0 || part == "." || part == ".."))
                throw new ArgumentException("The manifest must have a normalized Unity asset path.");

            CheckNoLinks(parts);
            Manifest manifest = JsonUtility.FromJson<Manifest>(File.ReadAllText(manifestPath));
            if (manifest == null || manifest.schema_version != "1.0.0" || manifest.asset == null ||
                manifest.artifacts == null || manifest.artifacts.Any(item => item == null) ||
                string.IsNullOrWhiteSpace(manifest.project_id) ||
                string.IsNullOrWhiteSpace(manifest.asset.asset_id) || manifest.asset.revision < 1)
                throw new InvalidDataException("Unsupported or incomplete Artelvyn manifest.");

            string directory = manifestPath.Substring(0, manifestPath.LastIndexOf('/'));
            if (manifest.artifacts.Any(item => item.role == "material-metadata"))
                return ImportMaterialManifest(manifest, manifestPath, directory);
            Artifact[] sprites = manifest.artifacts.Where(item => item.role == "sprite" ||
                item.role == "directional-sprite" || item.IsSheet).ToArray();
            var factories = new SpriteDataProviderFactories();
            factories.Init();
            if (manifest.artifacts.Any(item => item.role == "terrain-metadata"))
                return ImportTerrainManifest(manifest, manifestPath, directory, factories);
            if (sprites.Length == 0)
                throw new InvalidDataException("This Artelvyn bundle contains no sprite artifacts.");
            if (sprites.Select(item => item.path).Distinct(StringComparer.OrdinalIgnoreCase).Count() != sprites.Length)
                throw new InvalidDataException("The manifest contains duplicate sprite paths.");

            foreach (Artifact artifact in sprites)
                ValidateSprite(directory, artifact, factories);

            var imported = new List<ImportedSprite>(sprites.Length);
            foreach (Artifact artifact in sprites)
                imported.AddRange(ImportSprites(manifest, directory, artifact, factories));

            var clips = sprites.Where(artifact => artifact.IsSheet)
                .Select(artifact => ImportClip(directory + "/" + artifact.path, artifact.atlas)).ToArray();
            return new ImportReceipt { manifest = manifestPath, sprites = imported.ToArray(), clips = clips };
        }

        private static void CheckNoLinks(IEnumerable<string> parts)
        {
            string path = Directory.GetCurrentDirectory();
            foreach (string part in parts)
            {
                path = Path.Combine(path, part);
                if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                    throw new InvalidDataException("Artelvyn bundles must not traverse links or junctions.");
            }
        }

        private static void ValidateSprite(string directory, Artifact artifact, SpriteDataProviderFactories factories)
        {
            string name = artifact.path;
            if (string.IsNullOrWhiteSpace(name) || name != Path.GetFileName(name) || name.Contains('\\') ||
                name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 || !name.EndsWith(".png", StringComparison.Ordinal))
                throw new InvalidDataException("An Artelvyn sprite artifact has an unsafe path.");
            string path = directory + "/" + name;
            CheckNoLinks(path.Split('/'));
            byte[] png = File.ReadAllBytes(path);
            if (!string.Equals(HexHash(png), artifact.sha256, StringComparison.Ordinal))
                throw new InvalidDataException("Artelvyn sprite hash does not match " + path);
            SpriteSettings settings = artifact.Cel;
            if (settings == null || settings.width < 1 || settings.width > 4096 ||
                settings.height < 1 || settings.height > 4096 ||
                !(settings.pixels_per_unit > 0 && settings.pixels_per_unit <= 4096) ||
                !(settings.pivot_x >= 0 && settings.pivot_x <= settings.width) ||
                !(settings.pivot_y >= 0 && settings.pivot_y <= settings.height))
                throw new InvalidDataException("Invalid sprite size, pivot or pixels per unit for " + path);

            int width = artifact.IsSheet ? artifact.atlas.width : settings.width;
            int height = artifact.IsSheet ? artifact.atlas.height : settings.height;
            if (width < 1 || width > 4096 || height < 1 || height > 4096 || png.Length < 24 ||
                PngInteger(png, 16) != width || PngInteger(png, 20) != height)
                throw new InvalidDataException("The manifest and PNG dimensions differ for " + path);

            if (artifact.IsSheet)
            {
                Frame[] frames = artifact.atlas.frames;
                if (frames == null || frames.Length == 0 || frames.Length > 128 ||
                    frames.Any(frame => frame == null || string.IsNullOrWhiteSpace(frame.name) ||
                        frame.x < 0 || frame.x > width - settings.width || frame.y < 0 || frame.y > height - settings.height) ||
                    frames.Select(frame => frame.name).Distinct(StringComparer.Ordinal).Count() != frames.Length)
                    throw new InvalidDataException("Invalid frame names or rectangles in " + path);

                ValidateTimeline(artifact.atlas, path);
                FindExistingClip(path, artifact.atlas);
            }

            if (!(AssetImporter.GetAtPath(path) is TextureImporter texture) ||
                factories.GetSpriteEditorDataProviderFromObject(texture) == null)
                throw new InvalidDataException("The Unity Sprite Editor cannot edit " + path);
        }

        private static int PngInteger(byte[] bytes, int index)
        {
            return (bytes[index] << 24) | (bytes[index + 1] << 16) | (bytes[index + 2] << 8) | bytes[index + 3];
        }

        private static IEnumerable<ImportedSprite> ImportSprites(Manifest manifest, string directory, Artifact artifact,
            SpriteDataProviderFactories factories, SpriteRect[] customRects = null,
            Dictionary<string, List<Vector2[]>> physicsOutlines = null)
        {
            string path = directory + "/" + artifact.path;
            var importer = (TextureImporter)AssetImporter.GetAtPath(path);
            SpriteSettings settings = artifact.Cel;
            importer.textureType = TextureImporterType.Sprite;
            importer.spriteImportMode = SpriteImportMode.Multiple;
            importer.spritePixelsPerUnit = settings.pixels_per_unit;
            importer.alphaIsTransparency = true;
            importer.alphaSource = TextureImporterAlphaSource.FromInput;
            importer.filterMode = FilterMode.Point;
            importer.wrapMode = TextureWrapMode.Clamp;
            importer.mipmapEnabled = false;
            importer.npotScale = TextureImporterNPOTScale.None;
            importer.textureCompression = TextureImporterCompression.Uncompressed;
            importer.maxTextureSize = 4096;
            if (physicsOutlines != null)
            {
                var textureSettings = new TextureImporterSettings();
                importer.ReadTextureSettings(textureSettings);
                textureSettings.spriteGenerateFallbackPhysicsShape = false;
                importer.SetTextureSettings(textureSettings);
            }
            importer.SaveAndReimport();

            var provider = factories.GetSpriteEditorDataProviderFromObject(AssetImporter.GetAtPath(path));
            provider.InitSpriteEditorDataProvider();
            var names = provider.GetDataProvider<ISpriteNameFileIdDataProvider>();
            if (names == null)
                throw new InvalidOperationException("Unity did not provide stable sprite IDs for " + path);

            string key = manifest.project_id + "/" + manifest.asset.asset_id + "/" + artifact.path;
            SpriteRect[] rects = customRects;
            if (rects == null && artifact.IsSheet)
            {
                rects = artifact.atlas.frames.Select(frame => MakeRect(settings, frame.name, key + "/" + frame.name,
                    frame.x, artifact.atlas.height - frame.y - settings.height)).ToArray();
            }
            else if (rects == null)
            {
                rects = new[] { MakeRect(settings, Path.GetFileNameWithoutExtension(artifact.path), key, 0, 0) };
            }
            provider.SetSpriteRects(rects);
            names.SetNameFileIdPairs(rects.Select(sprite => new SpriteNameFileIdPair(sprite.name, sprite.spriteID)));
            if (physicsOutlines != null)
            {
                var physics = provider.GetDataProvider<ISpritePhysicsOutlineDataProvider>();
                if (physics == null)
                    throw new InvalidOperationException("Unity did not provide a sprite physics outline editor for " + path);
                foreach (SpriteRect rect in rects)
                    physics.SetOutlines(rect.spriteID, physicsOutlines[rect.name]);
            }
            provider.Apply();
            ((AssetImporter)provider.targetObject).SaveAndReimport();

            var sprites = AssetDatabase.LoadAllAssetsAtPath(path).OfType<Sprite>().ToDictionary(sprite => sprite.name);
            foreach (SpriteRect rect in rects)
            {
                Sprite imported = sprites[rect.name];
                if (!AssetDatabase.TryGetGUIDAndLocalFileIdentifier(imported, out string textureGuid, out long localFileId))
                    throw new InvalidOperationException("Unity failed to resolve the imported sprite at " + path);
                yield return new ImportedSprite
                {
                    path = path,
                    name = rect.name,
                    texture_guid = textureGuid,
                    sprite_id = rect.spriteID.ToString(),
                    local_file_id = localFileId.ToString(CultureInfo.InvariantCulture),
                    rect_x = imported.rect.x,
                    rect_y = imported.rect.y,
                    pivot_x = imported.pivot.x,
                    pivot_y = imported.pivot.y,
                    pixels_per_unit = imported.pixelsPerUnit,
                    filter_mode = imported.texture.filterMode.ToString()
                };
            }
        }

        private static SpriteRect MakeRect(SpriteSettings settings, string name, string key, int x, int y)
        {
            return new SpriteRect
            {
                name = name,
                spriteID = new GUID(HexHash(Encoding.UTF8.GetBytes(key)).Substring(0, 32)),
                rect = new Rect(x, y, settings.width, settings.height),
                alignment = SpriteAlignment.Custom,
                pivot = new Vector2(settings.pivot_x / settings.width, 1 - settings.pivot_y / settings.height)
            };
        }

        private static string HexHash(byte[] bytes)
        {
            using (SHA256 hash = SHA256.Create())
            {
                byte[] digest = hash.ComputeHash(bytes);
                return string.Concat(digest.Select(b => b.ToString("x2", CultureInfo.InvariantCulture)));
            }
        }
    }
}
