using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.U2D.Sprites;
using UnityEngine;
using UnityEngine.Tilemaps;

namespace Artelvyn.Editor
{
    public static partial class ArtelvynImporter
    {
        [Serializable]
        public sealed class ImportedTerrain
        {
            public string texture;
            public string[] tile_paths;
            public string biome_prefab;
        }

        [Serializable]
        private sealed class TerrainSheet
        {
            public string schema_version;
            public int width;
            public int height;
            public TerrainGeometry geometry;
            public TerrainTile[] tiles;
        }

        [Serializable]
        private sealed class TerrainGeometry
        {
            public int tile_px;
            public int variants;
            public float pixels_per_unit;
        }

        [Serializable]
        private sealed class TerrainTile
        {
            public int code;
            public int variant;
            public int x;
            public int y;

            public string Name => $"tile-{code:00}-{variant}";
        }

        private static ImportReceipt ImportTerrainManifest(Manifest manifest, string manifestPath, string directory,
            SpriteDataProviderFactories factories)
        {
            var terrain = JsonUtility.FromJson<TerrainSheet>(System.Text.Encoding.UTF8.GetString(
                ReadBundleArtifact(manifest, directory, "terrain-metadata", "terrain.json")));
            byte[] atlas = ReadBundleArtifact(manifest, directory, "terrain-atlas", "terrain.png");
            byte[] mask = ReadBundleArtifact(manifest, directory, "collision-mask", "collision.png");
            ValidateTerrain(terrain, atlas, mask);

            string texturePath = directory + "/terrain.png";
            var importer = AssetImporter.GetAtPath(texturePath) as TextureImporter;
            if (importer == null || factories.GetSpriteEditorDataProviderFromObject(importer) == null)
                throw new InvalidDataException("Unity cannot edit the terrain atlas at " + texturePath);
            int size = terrain.geometry.tile_px;
            var spriteSettings = new SpriteSettings { width = size, height = size, pivot_x = size / 2f,
                pivot_y = size / 2f, pixels_per_unit = terrain.geometry.pixels_per_unit };
            var outlines = ReadCollision(mask, terrain);
            string tilesDirectory = directory + "/TerrainTiles";
            CheckTerrainDirectory(tilesDirectory);
            string[] paths = terrain.tiles.Select(tile => tilesDirectory + "/" + tile.Name + ".asset").ToArray();
            var existing = new Tile[paths.Length];
            for (int index = 0; index < paths.Length; index++)
                existing[index] = ExistingTile(paths[index], texturePath, terrain.tiles[index], outlines);
            var biome = ReadBiome(manifest, directory, terrain, factories);
            var tilePaths = terrain.tiles.Select((tile, index) => new { tile, path = paths[index] })
                .ToDictionary(item => new Vector2Int(item.tile.x / size, item.tile.y / size), item => item.path);
            string prefabPath = biome == null ? null : directory + "/Biome.prefab";
            bool prefabExists = biome != null && ExistingBiomePrefab(prefabPath, biome, tilePaths);

            string prefix = manifest.project_id + "/" + manifest.asset.asset_id + "/terrain.png/";
            var rectangles = terrain.tiles.Select(tile => MakeRect(spriteSettings, tile.Name, prefix + tile.Name,
                tile.x, terrain.height - tile.y - size)).ToArray();
            var imported = ImportSprites(manifest, directory, new Artifact { path = "terrain.png", sprite = spriteSettings },
                factories, rectangles, outlines).ToList();
            if (!AssetDatabase.IsValidFolder(tilesDirectory))
                AssetDatabase.CreateFolder(directory, "TerrainTiles");
            var sprites = AssetDatabase.LoadAllAssetsAtPath(texturePath).OfType<Sprite>().ToDictionary(sprite => sprite.name);
            var byPosition = new Dictionary<Vector2Int, Tile>();
            for (int index = 0; index < paths.Length; index++)
            {
                TerrainTile definition = terrain.tiles[index];
                Tile tile = existing[index];
                if (tile == null)
                {
                    tile = ScriptableObject.CreateInstance<Tile>();
                    tile.name = definition.Name;
                    tile.sprite = sprites[definition.Name];
                    tile.colliderType = ColliderFor(definition, outlines);
                    AssetDatabase.CreateAsset(tile, paths[index]);
                    AssetDatabase.SaveAssetIfDirty(tile);
                }
                byPosition.Add(new Vector2Int(definition.x / size, definition.y / size), tile);
            }
            if (biome != null)
            {
                foreach (var prop in biome.props.GroupBy(item => item.texture).Select(group => group.First()))
                    imported.AddRange(ImportSprites(manifest, directory + "/props", PropSprite(prop), factories));
                if (!prefabExists)
                    CreateBiomePrefab(prefabPath, biome, byPosition);
            }
            return new ImportReceipt { manifest = manifestPath, sprites = imported.ToArray(), clips = Array.Empty<ImportedClip>(),
                terrain = new ImportedTerrain { texture = texturePath, tile_paths = paths, biome_prefab = prefabPath } };
        }

        private static byte[] ReadBundleArtifact(Manifest manifest, string directory, string role, string name)
        {
            var candidates = manifest.artifacts.Where(item => item.role == role && item.path == name).ToArray();
            if (candidates.Length != 1)
                throw new InvalidDataException("The manifest needs one " + name + " artifact");
            string path = directory + "/" + name;
            CheckNoLinks(path.Split('/'));
            if (new FileInfo(path).Length > 32 * 1024 * 1024)
                throw new InvalidDataException("An Artelvyn bundle artifact exceeds 32 MiB: " + path);
            byte[] data = File.ReadAllBytes(path);
            if (HexHash(data) != candidates[0].sha256)
                throw new InvalidDataException("Artelvyn hash does not match " + path);
            return data;
        }

        private static void ValidateTerrain(TerrainSheet terrain, byte[] atlas, byte[] mask)
        {
            var options = terrain?.geometry;
            if (terrain == null || terrain.schema_version != "1.0.0" || options == null || options.tile_px < 16 ||
                options.tile_px > 128 || options.variants < 1 || options.variants > 4 ||
                !(options.pixels_per_unit > 0 && options.pixels_per_unit <= 4096) ||
                terrain.width != options.tile_px * 4 * options.variants || terrain.height != options.tile_px * 4 ||
                terrain.tiles == null || terrain.tiles.Length != 16 * options.variants)
                throw new InvalidDataException("Invalid terrain dimensions, scale or variants.");
            int size = options.tile_px;
            if (terrain.tiles.Any(tile => tile == null || tile.code < 0 || tile.code > 15 || tile.variant < 0 ||
                tile.variant >= options.variants || tile.x != ((tile.code % 4) * options.variants + tile.variant) * size ||
                tile.y != tile.code / 4 * size) || terrain.tiles.Select(tile => tile.Name).Distinct().Count() != terrain.tiles.Length)
                throw new InvalidDataException("Terrain tile rectangles or names are invalid.");
            foreach (byte[] png in new[] { atlas, mask })
                if (png.Length < 24 || PngInteger(png, 16) != terrain.width || PngInteger(png, 20) != terrain.height)
                    throw new InvalidDataException("Terrain or collision image dimensions do not match the metadata.");
        }

        private static void CheckTerrainDirectory(string path)
        {
            if (File.Exists(path + ".meta"))
            {
                CheckNoLinks((path + ".meta").Split('/'));
                if (!Directory.Exists(path))
                    throw new InvalidDataException("A metadata file already occupies " + path + ".meta");
            }
            if (!Directory.Exists(path) && !File.Exists(path))
                return;
            CheckNoLinks(path.Split('/'));
            if (!AssetDatabase.IsValidFolder(path))
                throw new InvalidDataException("A different asset occupies " + path);
        }

        private static Tile.ColliderType ColliderFor(TerrainTile tile, Dictionary<string, List<Vector2[]>> outlines) =>
            outlines[tile.Name].Count == 0 ? Tile.ColliderType.None : Tile.ColliderType.Sprite;

        private static Tile ExistingTile(string path, string texture, TerrainTile definition,
            Dictionary<string, List<Vector2[]>> outlines)
        {
            if (File.Exists(path + ".meta"))
                CheckNoLinks((path + ".meta").Split('/'));
            if (File.Exists(path) || Directory.Exists(path))
                CheckNoLinks(path.Split('/'));
            var asset = AssetDatabase.LoadMainAssetAtPath(path);
            if (asset == null && !File.Exists(path) && !Directory.Exists(path) && !File.Exists(path + ".meta"))
                return null;
            if (asset is Tile tile && tile.sprite != null && tile.sprite.name == definition.Name &&
                AssetDatabase.GetAssetPath(tile.sprite) == texture && tile.colliderType == ColliderFor(definition, outlines))
                return tile;
            throw new InvalidDataException("A different asset occupies " + path);
        }

        private static Dictionary<string, List<Vector2[]>> ReadCollision(byte[] png, TerrainSheet terrain)
        {
            var texture = new Texture2D(2, 2, TextureFormat.RGBA32, false, true);
            try
            {
                if (!ImageConversion.LoadImage(texture, png) || texture.width != terrain.width || texture.height != terrain.height)
                    throw new InvalidDataException("Unity could not decode the collision mask.");
                Color32[] pixels = texture.GetPixels32();
                if (pixels.Any(p => (p.r != 0 && p.r != 255) || p.r != p.g || p.r != p.b || p.a != 255))
                    throw new InvalidDataException("The collision mask must contain opaque black or white pixels.");
                return terrain.tiles.ToDictionary(tile => tile.Name, tile => CollisionRectangles(pixels, terrain, tile));
            }
            finally { UnityEngine.Object.DestroyImmediate(texture); }
        }

        private static List<Vector2[]> CollisionRectangles(Color32[] pixels, TerrainSheet terrain, TerrainTile tile)
        {
            int size = terrain.geometry.tile_px;
            float half = size / 2f;
            var active = new Dictionary<Vector2Int, int>();
            var rectangles = new List<Vector2[]>();
            for (int row = 0; row <= size; row++)
            {
                var spans = new Dictionary<Vector2Int, int>();
                if (row < size)
                {
                    int offset = (terrain.height - 1 - (tile.y + row)) * terrain.width + tile.x;
                    for (int x = 0; x < size; x++)
                    {
                        if (pixels[offset + x].r == 0) continue;
                        int start = x;
                        while (x + 1 < size && pixels[offset + x + 1].r != 0) x++;
                        var span = new Vector2Int(start, x + 1);
                        spans.Add(span, active.TryGetValue(span, out int top) ? top : row);
                    }
                }
                foreach (var entry in active)
                    if (!spans.ContainsKey(entry.Key))
                    {
                        float left = entry.Key.x - half, right = entry.Key.y - half;
                        float top = half - entry.Value, bottom = half - row;
                        rectangles.Add(new[] { new Vector2(left, bottom), new Vector2(left, top),
                            new Vector2(right, top), new Vector2(right, bottom) });
                    }
                active = spans;
            }
            return rectangles;
        }
    }
}
