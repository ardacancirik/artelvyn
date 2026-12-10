using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEditor.U2D.Sprites;
using UnityEngine;
using UnityEngine.Tilemaps;

namespace Artelvyn.Editor
{
    public static partial class ArtelvynImporter
    {
        [Serializable]
        private sealed class BiomeLayout
        {
            public string schema_version;
            public int width;
            public int height;
            public int tile_px;
            public float pixels_per_unit;
            public BiomeCell[] cells;
            public int[] spawn;
            public int[] goal;
            public BiomeProp[] props;

            public float CellSize => tile_px / pixels_per_unit;
            public Vector3 CellCenter(int[] cell) => new Vector3((cell[0] + 0.5f) * CellSize, -(cell[1] + 0.5f) * CellSize);
        }

        [Serializable]
        private sealed class BiomeCell
        {
            public int code;
            public int variant;
            public int[] atlas_cell;
            public bool walkable;

            public Vector2Int AtlasPosition => new Vector2Int(atlas_cell[0], atlas_cell[1]);
        }

        [Serializable]
        private sealed class BiomeProp
        {
            public int[] cell;
            public string source_artifact;
            public string texture;
            public SpriteSettings sprite;
        }

        private static BiomeLayout ReadBiome(Manifest manifest, string directory, TerrainSheet terrain,
            SpriteDataProviderFactories factories)
        {
            if (!manifest.artifacts.Any(item => item.role == "biome-layout"))
                return null;
            var biome = JsonUtility.FromJson<BiomeLayout>(Encoding.UTF8.GetString(
                ReadBundleArtifact(manifest, directory, "biome-layout", "biome.json")));
            if (biome == null || biome.schema_version != "1.0.0" || biome.width < 8 || biome.width > 64 ||
                biome.height < 8 || biome.height > 64 || biome.tile_px != terrain.geometry.tile_px ||
                biome.pixels_per_unit != terrain.geometry.pixels_per_unit || biome.cells == null ||
                biome.cells.Length != biome.width * biome.height || biome.props == null || biome.props.Length > 256)
                throw new InvalidDataException("Invalid biome dimensions or layout.");

            int variants = terrain.geometry.variants;
            if (biome.cells.Any(cell => cell == null || cell.atlas_cell == null || cell.atlas_cell.Length != 2 ||
                cell.code < 0 || cell.code > 15 || cell.variant < 0 || cell.variant >= variants ||
                cell.atlas_cell[0] != (cell.code % 4) * variants + cell.variant || cell.atlas_cell[1] != cell.code / 4))
                throw new InvalidDataException("The biome references unknown terrain cells.");

            biome.spawn ??= EdgeCell(biome, 0);
            biome.goal ??= EdgeCell(biome, biome.width - 1);
            if (!IsBiomeCell(biome, biome.spawn) || !IsBiomeCell(biome, biome.goal) || biome.spawn[0] != 0 ||
                biome.goal[0] != biome.width - 1 || !biome.cells[biome.spawn[1] * biome.width].walkable ||
                !biome.cells[biome.goal[1] * biome.width + biome.goal[0]].walkable)
                throw new InvalidDataException("The biome spawn and goal must be walkable edge cells.");

            foreach (BiomeProp prop in biome.props)
                if (prop == null || !IsBiomeCell(biome, prop.cell) || prop.sprite == null || prop.texture == null ||
                    !Regex.IsMatch(prop.texture, @"\Aprops/prop-[0-9]{2}\.png\z"))
                    throw new InvalidDataException("An Artelvyn biome prop has invalid coordinates or texture metadata.");
            foreach (var group in biome.props.GroupBy(prop => prop.texture))
            {
                BiomeProp prop = group.First();
                if (group.Any(item => item.source_artifact != prop.source_artifact || !SameSprite(item.sprite, prop.sprite)))
                    throw new InvalidDataException("A copied prop texture has conflicting source metadata.");
                byte[] data = ReadBundleArtifact(manifest, directory, "prop-texture", prop.texture);
                if (HexHash(data) != prop.source_artifact)
                    throw new InvalidDataException("The biome prop differs from its pinned source.");
                ValidateSprite(directory + "/props", PropSprite(prop), factories);
            }
            return biome;
        }

        private static int[] EdgeCell(BiomeLayout biome, int x)
        {
            for (int y = 0; y < biome.height; y++)
                if (biome.cells[y * biome.width + x].walkable)
                    return new[] { x, y };
            return null;
        }

        private static bool IsBiomeCell(BiomeLayout biome, int[] cell) => cell != null && cell.Length == 2 &&
            cell[0] >= 0 && cell[0] < biome.width && cell[1] >= 0 && cell[1] < biome.height;

        private static bool SameSprite(SpriteSettings left, SpriteSettings right) =>
            left.width == right.width && left.height == right.height && left.pivot_x == right.pivot_x &&
            left.pivot_y == right.pivot_y && left.pixels_per_unit == right.pixels_per_unit;

        private static Artifact PropSprite(BiomeProp prop) => new Artifact
        {
            role = "sprite", path = Path.GetFileName(prop.texture), sha256 = prop.source_artifact, sprite = prop.sprite
        };

        private static Vector3Int TilePosition(BiomeLayout biome, int index) =>
            new Vector3Int(index % biome.width, -1 - index / biome.width, 0);

        private static bool ExistingBiomePrefab(string path, BiomeLayout biome, Dictionary<Vector2Int, string> tiles)
        {
            if (File.Exists(path + ".meta"))
                CheckNoLinks((path + ".meta").Split('/'));
            if (File.Exists(path) || Directory.Exists(path))
                CheckNoLinks(path.Split('/'));
            var asset = AssetDatabase.LoadMainAssetAtPath(path);
            if (asset == null && !File.Exists(path) && !Directory.Exists(path) && !File.Exists(path + ".meta"))
                return false;
            if (asset is GameObject prefab)
            {
                var grid = prefab.GetComponent<Grid>();
                var map = prefab.transform.Find("Terrain")?.GetComponent<Tilemap>();
                var props = prefab.transform.Find("Props");
                if (grid != null && grid.cellSize == new Vector3(biome.CellSize, biome.CellSize, 1) && map != null &&
                    map.GetComponent<TilemapCollider2D>() != null && props != null && props.childCount == biome.props.Length &&
                    prefab.transform.Find("Spawn")?.localPosition == biome.CellCenter(biome.spawn) &&
                    prefab.transform.Find("Goal")?.localPosition == biome.CellCenter(biome.goal) &&
                    biome.cells.Select((cell, index) => AssetDatabase.GetAssetPath(map.GetTile(TilePosition(biome, index))) ==
                        tiles[cell.AtlasPosition]).All(value => value))
                    return true;
            }
            throw new InvalidDataException("A different asset occupies " + path);
        }

        private static void CreateBiomePrefab(string path, BiomeLayout biome, Dictionary<Vector2Int, Tile> tiles)
        {
            var root = new GameObject("ArtelvynBiome", typeof(Grid));
            try
            {
                root.GetComponent<Grid>().cellSize = new Vector3(biome.CellSize, biome.CellSize, 1);
                var terrain = new GameObject("Terrain", typeof(Tilemap), typeof(TilemapRenderer), typeof(TilemapCollider2D));
                terrain.transform.SetParent(root.transform, false);
                var map = terrain.GetComponent<Tilemap>();
                map.SetTiles(biome.cells.Select((cell, index) => TilePosition(biome, index)).ToArray(),
                    biome.cells.Select(cell => (TileBase)tiles[cell.AtlasPosition]).ToArray());
                SetBiomeMarker(root.transform, "Spawn", biome.CellCenter(biome.spawn));
                SetBiomeMarker(root.transform, "Goal", biome.CellCenter(biome.goal));
                Transform props = SetBiomeMarker(root.transform, "Props", Vector3.zero);
                string directory = path.Substring(0, path.LastIndexOf('/'));
                var sources = new Dictionary<string, Sprite>();
                for (int index = 0; index < biome.props.Length; index++)
                {
                    BiomeProp prop = biome.props[index];
                    if (!sources.TryGetValue(prop.texture, out Sprite sprite))
                    {
                        sprite = AssetDatabase.LoadAllAssetsAtPath(directory + "/" + prop.texture).OfType<Sprite>().Single();
                        sources.Add(prop.texture, sprite);
                    }
                    var item = new GameObject($"Prop_{index:000}", typeof(SpriteRenderer));
                    item.transform.SetParent(props, false);
                    item.transform.localPosition = biome.CellCenter(prop.cell);
                    var renderer = item.GetComponent<SpriteRenderer>();
                    renderer.sprite = sprite;
                    renderer.sortingOrder = 1 + prop.cell[1];
                }
                if (PrefabUtility.SaveAsPrefabAsset(root, path) == null)
                    throw new InvalidOperationException("Unity could not save the biome prefab at " + path);
            }
            finally { UnityEngine.Object.DestroyImmediate(root); }
        }

        private static Transform SetBiomeMarker(Transform parent, string name, Vector3 position)
        {
            var marker = new GameObject(name).transform;
            marker.SetParent(parent, false);
            marker.localPosition = position;
            return marker;
        }
    }
}
