from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_serializer, model_validator


Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=80)]
RevisionNumber = Annotated[int, Field(ge=1, le=2**63 - 1)]
LibraryLimit = Annotated[int, Field(ge=1, le=100)]
AssetSearch = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
ReviewFilter = Literal["approved", "rejected", "unreviewed"]
Version = Annotated[str, StringConstraints(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Color = Annotated[str, StringConstraints(pattern=r"^#[a-fA-F0-9]{6}$", to_upper=True)]
Pixels = Annotated[int, Field(ge=1, le=4096)]
GuidePixels = Annotated[int, Field(ge=256, le=1024, multiple_of=8)]
PixelOffset = Annotated[int, Field(ge=0, le=4095)]
Unit = Annotated[float, Field(ge=0, le=1)]
Seed = Annotated[int, Field(ge=0, le=2**32 - 1)]
Size = tuple[Pixels, Pixels]
Point = tuple[float, float]
Direction = Literal["n", "ne", "e", "se", "s", "sw", "w", "nw"]
StructureForm = Literal["wall-section", "wall-corner", "gate-section", "palisade-section", "palisade-gate", "cottage", "longhouse",
                        "storehouse"]
STRUCTURE_FORMS: tuple[StructureForm, ...] = ("wall-section", "wall-corner", "gate-section", "palisade-section", "palisade-gate",
                                              "cottage", "longhouse", "storehouse")
BUILDING_FORMS: tuple[StructureForm, ...] = ("cottage", "longhouse", "storehouse")
TowerSurface = Literal["stone", "timber", "roof"]
ExportTarget = Literal["standard", "unity", "godot", "unreal"]
AssetKind = Literal["pixel-sprite", "painted-sprite", "artcraft-render", "sound-effect", "watchtower", "sprite-animation", "rigged-character", "terrain-tileset", "biome-layout",
                    "environment-prop", "pbr-material", "sprite-effect", "training-dataset", "retargeted-rig",
                    "parallax-background", "asset-pack", "rig-sprite-animation", "sprite-composite", "animation-composite",
                    "tower-state", "atlas-animation", "authored-rig-animation", "authored-rig-retarget", "image-to-3d",
                    "structure-transition", "mesh-refine"]
DIRECTIONS: tuple[Direction, ...] = ("n", "ne", "e", "se", "s", "sw", "w", "nw")


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Versioned(Record):
    schema_version: Literal["1.0.0"] = "1.0.0"


class AssetRevision(Record):
    asset_id: Slug
    revision: RevisionNumber


class Art(Record):
    direction: str | None = Field(default=None, max_length=1200)
    palette: tuple[Color, ...] | None = Field(default=None, min_length=2, max_length=64)
    outline: Literal["none", "selective", "full"] | None = None
    shading: str | None = Field(default=None, max_length=400)
    lighting: str | None = Field(default=None, max_length=200)
    detail: Literal["simple", "moderate", "detailed"] | None = None
    negative: str | None = Field(default=None, max_length=800)


class StyleProfile(Versioned):
    project_id: Slug
    style_id: Slug
    version: Version
    defaults: Art
    factions: dict[Slug, Art] = Field(default_factory=dict)
    categories: dict[Slug, Art] = Field(default_factory=dict)
    locked_fields: tuple[Literal["palette", "outline", "lighting", "direction"], ...] = ()


class SpriteGeometry(Record):
    native_px: Size = (64, 64)
    generate_px: Size = (768, 768)
    facing: Direction = "e"
    projection: Literal["side", "top-down", "isometric", "front"] = "side"
    pixels_per_unit: Annotated[float, Field(gt=0, le=4096)] = 64
    anchor: Point | None = None
    pivot: Point | None = None
    source_crop: tuple[PixelOffset, PixelOffset, Pixels, Pixels] | None = Field(
        default=None, description="Source rectangle [x, y, width, height] using zero-based top-left pixel coordinates"
    )

    @model_validator(mode="after")
    def points_on_canvas(self) -> SpriteGeometry:
        width, height = self.native_px
        for point in (self.anchor, self.pivot):
            if point is not None and not (0 <= point[0] <= width and 0 <= point[1] <= height):
                raise ValueError("Canvas anchors and pivots must lie inside the native pixel canvas")
        if any(n > g for n, g in zip(self.native_px, self.generate_px, strict=True)):
            raise ValueError("Generation size must cover the native pixel canvas")
        return self


class OrthographicViews(Record):
    sprite_px: Annotated[int, Field(ge=32, le=512)] = 96
    directions: tuple[Direction, ...] = Field(default=DIRECTIONS, min_length=1, max_length=8)
    triangle_limit: Annotated[int, Field(ge=100, le=100_000)] = 10_000

    @model_validator(mode="after")
    def unique_directions(self) -> OrthographicViews:
        if len(set(self.directions)) != len(self.directions):
            raise ValueError("Render directions must be unique")
        return self


class TowerGeometry(OrthographicViews):
    footprint_m: Annotated[float, Field(ge=1, le=20)] = 3.2
    height_m: Annotated[float, Field(ge=2, le=35)] = 7.5
    levels: Annotated[int, Field(ge=1, le=4)] = 2
    roof: Literal["pyramid", "gable"] = "pyramid"


class RigPoseGuides(Record):
    direction: Direction = "se"
    frames_per_clip: Annotated[int, Field(ge=1, le=16)] = 4
    canvas_px: GuidePixels = 768


RigClip = Literal["idle", "walk", "run", "attack", "hurt", "death", "jump", "block", "cast", "shoot"]
LOOPING_RIG_CLIPS = ("idle", "walk", "run")
ONE_SHOT_RIG_CLIPS = ("attack", "hurt", "death", "jump", "block", "cast", "shoot")


class RigGeometry(OrthographicViews):
    height_m: Annotated[float, Field(ge=0.75, le=4)] = 1.8
    build: Literal["lean", "standard", "broad"] = "standard"
    directions: tuple[Direction, ...] = Field(default=("s", "se", "e"), min_length=1, max_length=8)
    clips: tuple[RigClip, ...] = Field(default=("idle", "walk"), min_length=1, max_length=10)
    pose_guides: RigPoseGuides | None = None
    outfit: Literal["armored", "robed", "hooded"] = Field(default="armored", description=(
        "armored: helmet, plate and tabard. robed: long robe, pointed hat and beard. hooded: long robe with a "
        "front panel and a deep hood that shades the face, with glowing eyes."))
    held: Literal["none", "staff"] = Field(default="none", description="A staff gripped in the right fist")
    shading: Literal["smooth", "cel"] = Field(default="smooth", description=(
        "smooth: soft studio lighting. cel: flat 2D look with one key light and three hard bands per material, "
        "like hand-drawn pixel art."))
    offhand: Literal["none", "orb"] = Field(default="none", description=(
        "orb: a glowing spell orb carried over the raised left palm. The cast clip throws from that hand."))

    @model_serializer(mode="wrap")
    def omit_default_outfit(self, handler):
        data = handler(self)
        if self.outfit == "armored":
            data.pop("outfit", None)
        if self.held == "none":
            data.pop("held", None)
        if self.offhand == "none":
            data.pop("offhand", None)
        if self.shading == "smooth":
            data.pop("shading", None)
        return data

    @model_validator(mode="after")
    def unique_clips(self) -> RigGeometry:
        if len(set(self.clips)) != len(self.clips):
            raise ValueError("Character animation clips must be unique")
        if (self.held != "none" or self.offhand != "none") and self.outfit == "armored":
            raise ValueError("Staffs and spell orbs are modelled for the robed and hooded outfits")
        if self.pose_guides is not None and self.pose_guides.direction not in self.directions:
            raise ValueError("Select a pose guide direction included in the rig's rendered views")
        return self


class PropGeometry(OrthographicViews):
    form: Literal["pine", "boulder", "shrub", "fallen-log"] | StructureForm
    height_m: Annotated[float, Field(ge=0.2, le=20)]
    footprint_m: Annotated[float, Field(ge=0.2, le=20)]
    directions: tuple[Direction, ...] = Field(default=("s", "se", "e"), min_length=1, max_length=8)


class Generation(Record):
    recipe: Literal["sdxl-pixel", "sdxl-pose", "sd15", "pixel-restore", "blender-tower", "blender-rig",
                    "sprite-animation", "terrain-corners", "compose-biome", "blender-prop", "procedural-pbr",
                    "procedural-effect", "pixel-paint", "artcraft-render", "soundcraft-sfx", "prepare-dataset", "blender-retarget", "procedural-parallax", "compose-pack",
                    "blender-sprite-clip", "compose-sprite", "compose-animation", "blender-tower-state", "import-atlas",
                    "blender-authored-clip", "blender-authored-retarget", "triposr-mesh"] | None = None
    seed: Seed | None = None
    steps: Annotated[int, Field(ge=1, le=60)] = 25
    guidance: Annotated[float, Field(ge=1, le=20)] = 6.0
    init_image: Slug | None = None
    denoise: Annotated[float, Field(gt=0, le=1)] = 0.65
    background: Color = "#00FF80"


class OutputSpec(Record):
    target: ExportTarget = "standard"
    destination: Slug = "generated"
    editable: Literal["openraster", "blender"] | None = None

    @model_serializer(mode="wrap")
    def omit_absent_editable(self, handler):
        data = handler(self)
        if self.editable is None:
            data.pop("editable", None)
        return data


class AssetSpecBase(Versioned):
    project_id: Slug
    asset_id: Slug
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(min_length=1, max_length=8000)
    style_id: Slug
    style_version: Version | None = None
    faction: Slug | None = None
    family_id: Slug | None = None
    depends_on: tuple[AssetRevision, ...] = ()
    art: Art = Field(default_factory=Art)
    generation: Generation = Field(default_factory=Generation)
    output: OutputSpec = Field(default_factory=OutputSpec)


class PoseCondition(Record):
    character: AssetRevision
    reference_id: Slug
    strength: Annotated[float, Field(gt=0, le=2)] = 0.9


class SpriteSpec(AssetSpecBase):
    kind: Literal["pixel-sprite"]
    geometry: SpriteGeometry = Field(default_factory=SpriteGeometry)
    pose: PoseCondition | None = None

    @model_serializer(mode="wrap")
    def omit_absent_pose(self, handler):
        data = handler(self)
        if self.pose is None:
            data.pop("pose", None)
        return data


class TowerSpec(AssetSpecBase):
    kind: Literal["watchtower"]
    geometry: TowerGeometry = Field(default_factory=TowerGeometry)
    materials: dict[TowerSurface, AssetRevision] | None = Field(default=None, min_length=1, max_length=3)

    @model_serializer(mode="wrap")
    def omit_absent_materials(self, handler):
        data = handler(self)
        if self.materials is None:
            data.pop("materials", None)
        return data


TowerStage = Literal["foundation", "framed", "reinforced", "damaged", "ruined"]


class TowerStateSpec(AssetSpecBase):
    kind: Literal["tower-state"]
    base: AssetRevision
    state: TowerStage


class RigSpec(AssetSpecBase):
    kind: Literal["rigged-character"]
    geometry: RigGeometry = Field(default_factory=RigGeometry)


class RetargetSpec(AssetSpecBase):
    kind: Literal["retargeted-rig"]
    source: AssetRevision
    target: AssetRevision
    clips: tuple[RigClip, ...] = Field(default=("idle", "walk"), min_length=1, max_length=10)
    sample_fps: Annotated[int, Field(ge=12, le=60)] = 24

    @model_validator(mode="after")
    def unique_clips(self) -> RetargetSpec:
        if len(set(self.clips)) != len(self.clips):
            raise ValueError("Choose each source clip at most once")
        return self


class PropSpec(AssetSpecBase):
    kind: Literal["environment-prop"]
    geometry: PropGeometry


class TerrainGeometry(Record):
    tile_px: Annotated[int, Field(ge=16, le=128)] = 32
    pixels_per_unit: Annotated[float, Field(gt=0, le=4096)] = 32
    variants: Annotated[int, Field(ge=1, le=4)] = 2


class TerrainSurface(Record):
    id: Slug
    swatches: tuple[Color, ...] = Field(min_length=2, max_length=8)
    blocking: bool = False

    @model_validator(mode="after")
    def unique_swatches(self) -> TerrainSurface:
        if len(set(self.swatches)) != len(self.swatches):
            raise ValueError("Each terrain surface needs distinct swatches")
        return self


class TerrainSpec(AssetSpecBase):
    kind: Literal["terrain-tileset"]
    geometry: TerrainGeometry = Field(default_factory=TerrainGeometry)
    base: TerrainSurface
    overlay: TerrainSurface

    @model_validator(mode="after")
    def distinct_surfaces(self) -> TerrainSpec:
        if self.base.id == self.overlay.id:
            raise ValueError("Base and overlay terrain surfaces need different IDs")
        return self


BiomeLayoutShape = Literal["road", "crossroads", "clearing", "fork"]


class BiomeGeometry(Record):
    width: Annotated[int, Field(ge=8, le=64)] = 24
    height: Annotated[int, Field(ge=8, le=64)] = 16
    path_width: Annotated[int, Field(ge=2, le=8)] = 3
    layout: BiomeLayoutShape = Field(default="road", description=(
        "road meanders west to east; crossroads adds a north-south road; clearing opens an area mid-route; "
        "fork splits the road around a central obstacle"))

    @model_validator(mode="after")
    def path_fits(self) -> BiomeGeometry:
        if self.path_width > self.height - 4:
            raise ValueError("Keep two rows beside each edge of the path corridor")
        if self.layout == "crossroads" and self.path_width > self.width - 4:
            raise ValueError("Keep two columns beside each edge of the crossing road")
        if self.layout == "fork" and self.height < 2 * self.path_width + 7:
            raise ValueError("A fork needs room for two corridors and an obstacle between them")
        return self

    @model_serializer(mode="wrap")
    def omit_default_layout(self, handler):
        data = handler(self)
        if self.layout == "road":
            data.pop("layout", None)
        return data


class BiomeProp(Record):
    source: AssetRevision
    artifact: str | None = Field(default=None, min_length=1, max_length=128)
    count: Annotated[int, Field(ge=1, le=64)] = 1
    area: Literal["walkable", "blocked"] = "blocked"
    spacing: Annotated[int, Field(ge=1, le=8)] = 2
    pattern: Literal["scatter", "cluster", "edge"] = Field(default="scatter", description=(
        "scatter places at random; cluster groups props around a few centers; edge prefers cells beside the route boundary"))

    @model_serializer(mode="wrap")
    def omit_default_pattern(self, handler):
        data = handler(self)
        if self.pattern == "scatter":
            data.pop("pattern", None)
        return data


class BiomeSpec(AssetSpecBase):
    kind: Literal["biome-layout"]
    geometry: BiomeGeometry = Field(default_factory=BiomeGeometry)
    terrain: AssetRevision
    props: tuple[BiomeProp, ...] = Field(default=(), max_length=16)

    @model_validator(mode="after")
    def placement_budget(self) -> BiomeSpec:
        if sum(item.count for item in self.props) > min(256, self.geometry.width * self.geometry.height):
            raise ValueError("The placement count exceeds the map's cell budget")
        return self


class MaterialGeometry(Record):
    pattern: Literal["stone", "wood", "earth", "metal"]
    texture_px: Literal[64, 128, 256, 512, 1024] = 256
    repeat_m: Annotated[float, Field(ge=0.1, le=32)] = 2.0
    relief_m: Annotated[float, Field(ge=0, le=0.2)] = 0.02
    roughness: Unit | None = None
    metallic: Unit | None = None


class MaterialSpec(AssetSpecBase):
    kind: Literal["pbr-material"]
    geometry: MaterialGeometry
    swatches: tuple[Color, ...] | None = Field(default=None, min_length=2, max_length=8)


class ParallaxGeometry(Record):
    width_px: Annotated[int, Field(ge=128, le=2048)] = 480
    height_px: Annotated[int, Field(ge=64, le=512)] = 192
    landscape: Literal["forest", "city"] = "forest"
    time_of_day: Literal["day", "dusk", "night"] = "dusk"
    season: Literal["summer", "autumn", "winter"] = "summer"
    scroll_x: tuple[Unit, Unit, Unit, Unit] = (0, 0.13, 0.33, 0.68)

    @model_validator(mode="after")
    def ordered_layers(self) -> ParallaxGeometry:
        if self.width_px < self.height_px:
            raise ValueError("A parallax background must be at least as wide as it is tall")
        if any(far >= near for far, near in zip(self.scroll_x, self.scroll_x[1:])):
            raise ValueError("Scroll speeds must increase from sky to foreground")
        return self


class ParallaxSpec(AssetSpecBase):
    kind: Literal["parallax-background"]
    geometry: ParallaxGeometry = Field(default_factory=ParallaxGeometry)


class ParallaxLayer(Record):
    name: Literal["sky", "clouds", "mountains", "foreground"]
    texture: str
    scroll_x: Unit


class ParallaxLayout(Versioned):
    width_px: Pixels
    height_px: Pixels
    repeat_x_px: Pixels
    layers: tuple[ParallaxLayer, ParallaxLayer, ParallaxLayer, ParallaxLayer]


class ModuleSocket(Record):
    name: Slug
    position_m: tuple[float, float, float]
    outward: Literal["positive-x", "negative-x", "negative-z", "positive-z"]


PositiveM = Annotated[float, Field(gt=0, le=20)]


class ModuleCollider(Record):
    center_m: tuple[float, float, float]
    size_m: tuple[PositiveM, PositiveM, PositiveM]


class StructureModule(Versioned):
    form: StructureForm
    grid_m: PositiveM
    height_m: PositiveM
    coordinate_system: Literal["gltf-y-up-meters"] = "gltf-y-up-meters"
    sockets: tuple[ModuleSocket, ...] = Field(min_length=1, max_length=2)
    collision: tuple[ModuleCollider, ...] = Field(min_length=1, max_length=8)
    opening_m: tuple[PositiveM, PositiveM] | None = Field(
        default=None, description="Width and height of a building's doorway, centered on its door socket's axis",
    )

    @model_validator(mode="after")
    def centered_grid(self) -> StructureModule:
        half = self.grid_m / 2
        boundaries = {"positive-x": (half, 0, 0), "negative-x": (-half, 0, 0), "negative-z": (0, 0, -half), "positive-z": (0, 0, half)}
        building = self.form in BUILDING_FORMS
        expected = {"positive-z"} if building else {"positive-x", "negative-z" if self.form == "wall-corner" else "negative-x"}
        if {socket.outward for socket in self.sockets} != expected or len({socket.name for socket in self.sockets}) != len(self.sockets) or any(
            socket.position_m != boundaries[socket.outward] for socket in self.sockets
        ) or building != (self.opening_m is not None):
            raise ValueError("Structure sockets must lie on the expected grid boundaries")
        for collider in self.collision:
            x, y, z = collider.center_m
            sx, sy, sz = collider.size_m
            if abs(x) + sx / 2 > half + 1e-6 or abs(z) + sz / 2 > half + 1e-6 or y - sy / 2 < -1e-6 or (
                y + sy / 2 > self.height_m + 1e-6
            ):
                raise ValueError("Structure collisions must remain inside the grid cell")
        return self


    @model_serializer(mode="wrap")
    def omit_absent_opening(self, handler):
        data = handler(self)
        if self.opening_m is None:
            data.pop("opening_m", None)
        return data


class EffectGeometry(Record):
    pattern: Literal["sparkle", "smoke", "water-ripple", "falling-leaves", "fireball", "fire-burst"] = Field(description=(
        "fireball is a looping projectile flying east with a trail. fire-burst is a one-shot impact."))
    sprite_px: Annotated[int, Field(ge=16, le=256)] = 64
    frames: Annotated[int, Field(ge=4, le=64)] = 12
    duration_ms: Annotated[int, Field(ge=4, le=60_000)] = 800
    pixels_per_unit: Annotated[float, Field(gt=0, le=4096)] = 64
    loop: bool = True

    @model_validator(mode="after")
    def positive_frame_durations(self) -> EffectGeometry:
        if self.duration_ms < self.frames:
            raise ValueError("The clip needs at least one millisecond per frame")
        return self


class EffectSpec(AssetSpecBase):
    kind: Literal["sprite-effect"]
    geometry: EffectGeometry
    swatches: tuple[Color, ...] | None = Field(default=None, min_length=2, max_length=8)
    markers: dict[Annotated[int, Field(ge=0, le=63)], Annotated[tuple[Slug, ...], Field(max_length=16)]] = Field(
        default_factory=dict, max_length=64,
    )

    @model_validator(mode="after")
    def markers_match_frames(self) -> EffectSpec:
        if any(index >= self.geometry.frames for index in self.markers):
            raise ValueError("An effect marker must refer to an existing frame")
        return self


PixelKey = Annotated[str, StringConstraints(pattern=r"^[!-~]$")]
PixelRow = Annotated[str, StringConstraints(pattern=r"^[!-~]+$", max_length=256)]


class PixelLayer(Record):
    name: Slug
    x: Annotated[int, Field(ge=-256, le=256)] = 0
    y: Annotated[int, Field(ge=-256, le=256)] = 0
    rows: tuple[PixelRow, ...] = Field(min_length=1, max_length=256, description=(
        "Top-to-bottom rows of equal length. Each character is a legend key, or '.' for transparent."))
    outlined: bool = Field(default=True, description=(
        "False keeps the layer out of the outline: ground shadows, wisps and loose sparks. Such layers placed before "
        "the first outlined layer draw behind the outlined figure, the rest in front."))

    @model_serializer(mode="wrap")
    def omit_default_outline(self, handler):
        data = handler(self)
        if self.outlined:
            data.pop("outlined", None)
        return data

    @model_validator(mode="after")
    def rectangular(self) -> PixelLayer:
        if len({len(row) for row in self.rows}) != 1:
            raise ValueError("Every row of a pixel layer must have the same length")
        return self


class PixelPlacement(Record):
    layer: Slug
    dx: Annotated[int, Field(ge=-256, le=256)] = 0
    dy: Annotated[int, Field(ge=-256, le=256)] = 0
    swap: dict[PixelKey, PixelKey] = Field(default_factory=dict, max_length=16, description=(
        "Repaint legend keys for this frame, such as a crystal that flares"))


class PixelFrame(Record):
    duration_ms: Annotated[int, Field(ge=4, le=60_000)] = 100
    layers: tuple[PixelPlacement, ...] = Field(min_length=1, max_length=16, description="Drawn in order, back to front")
    events: tuple[Slug, ...] = Field(default=(), max_length=16)


class PaintedGeometry(Record):
    width: Annotated[int, Field(ge=8, le=256)]
    height: Annotated[int, Field(ge=8, le=256)]
    pivot: tuple[Annotated[float, Field(ge=0, le=256)], Annotated[float, Field(ge=0, le=256)]] = Field(
        description="Ground point in pixels, usually between the feet")
    pixels_per_unit: Annotated[float, Field(gt=0, le=4096)] = 32
    direction: Direction = "s"
    legend: dict[PixelKey, Color] = Field(min_length=1, max_length=48)
    outline: PixelKey | None = Field(default=None, description=(
        "Legend key drawn as a one-pixel line around each frame's silhouette after the layers are composed"))
    layers: tuple[PixelLayer, ...] = Field(min_length=1, max_length=24)
    frames: tuple[PixelFrame, ...] = Field(min_length=1, max_length=64)
    loop: bool = True

    @model_validator(mode="after")
    def consistent(self) -> PaintedGeometry:
        if "." in self.legend:
            raise ValueError("'.' is reserved for transparent pixels")
        names = [layer.name for layer in self.layers]
        if len(set(names)) != len(names):
            raise ValueError("Pixel layer names must be unique")
        for layer in self.layers:
            if set("".join(layer.rows)) - set(self.legend) - {"."}:
                raise ValueError(f"Layer {layer.name} uses a key that is not in the legend")
        for frame in self.frames:
            for placement in frame.layers:
                if placement.layer not in names:
                    raise ValueError(f"A frame places unknown layer {placement.layer}")
                if not set(placement.swap) | set(placement.swap.values()) <= set(self.legend):
                    raise ValueError("Swapped keys must be in the legend")
        if self.outline is not None and self.outline not in self.legend:
            raise ValueError("The outline key must be in the legend")
        if not (self.pivot[0] <= self.width and self.pivot[1] <= self.height):
            raise ValueError("The pivot must lie inside the sprite")
        return self


class PaintedSpriteSpec(AssetSpecBase):
    """Pixel art painted key by key, with layered frames. No model or image generator is involved."""
    kind: Literal["painted-sprite"]
    geometry: PaintedGeometry


ArtCraftApp = Literal["anicraft", "effectcraft", "vectorcraft"]
# Drawing, animation and styling namespaces per app. Files, plug-ins, scripts, presets and the app's settings stay out.
ARTCRAFT_NAMESPACES: dict[str, frozenset[str]] = {
    "anicraft": frozenset({"draw", "layer", "timeline", "tween", "element", "modify", "edit", "doc", "bone", "motion", "ease",
                           "align", "filter", "raw", "swatch", "frames", "paint", "warp", "path", "brush", "stroke", "camera",
                           "symbol", "arrange", "library", "text", "scene", "instance"}),
    "effectcraft": frozenset({"comp", "layer", "keys", "prop", "effect", "mask", "shape", "text", "time", "markers", "path",
                              "paths", "anim", "camera", "light", "material", "puppet", "warp", "paint", "edit", "motion",
                              "liquify"}),
    "vectorcraft": frozenset({"shape", "path", "paint", "stroke", "color", "appearance", "transparency", "gradient", "layer",
                              "object", "select", "edit", "align", "effect", "threeD", "artboard", "type", "text", "symbol",
                              "brush", "pattern", "recolor", "pathfinder", "shapeBuilder", "livePaint", "perspective",
                              "graphicStyle", "swatch", "charStyle", "paraStyle", "dimension", "shaper"}),
    "soundcraft": frozenset({"track", "midi", "event", "mix", "clip", "edit", "automation", "markers"}),
}
ARTCRAFT_BLOCKED_WORDS = re.compile(r"import|export|save|open|load|publish|preset|plugin|script|macro|install|link|"
                                    r"browse|reveal|expr|clipboard|print|font|bounce|insert_state|sibelius|record",
                                    re.IGNORECASE)
# Third-party plug-in ids load native code, so only built-in instruments and effects are accepted.
EXTERNAL_PLUGIN = re.compile(r"^(clap|vst3|vst|au|lv2):", re.IGNORECASE)
STEP_REFERENCE = re.compile(r"^\$(\d+)\.([A-Za-z_]+)$")
ARTCRAFT_FILE_KEYS = frozenset({"path", "paths", "dir", "folder", "file", "files", "url", "uri", "database64",
                                "src", "expression", "script", "code"})


def artcraft_command_allowed(app: str, command: str) -> bool:
    namespace, _, action = command.partition(".")
    return namespace in ARTCRAFT_NAMESPACES[app] and bool(action) and not ARTCRAFT_BLOCKED_WORDS.search(action)


PROPERTY_PATH = re.compile(r"^[A-Za-z][A-Za-z0-9_ ]*(/[A-Za-z0-9_ ]+)*$")


def _file_keys(value: object) -> set[str]:
    """Parameter names that could reach a file or run code. A property path such as transform/scale is allowed."""
    if isinstance(value, dict):
        found = {key for key, item in value.items() if key.lower() in ARTCRAFT_FILE_KEYS
                 and not (key == "path" and isinstance(item, str) and PROPERTY_PATH.match(item))}
        for item in value.values():
            found |= _file_keys(item)
        return found
    if isinstance(value, list):
        return set().union(*(_file_keys(item) for item in value)) if value else set()
    if isinstance(value, str) and EXTERNAL_PLUGIN.match(value):
        return {"third-party plug-in"}
    return set()


def _references(value: object) -> list[int]:
    if isinstance(value, dict):
        return [index for item in value.values() for index in _references(item)]
    if isinstance(value, list):
        return [index for item in value for index in _references(item)]
    if isinstance(value, str) and (match := STEP_REFERENCE.match(value)):
        return [int(match.group(1))]
    return []


class ArtCraftStep(Record):
    command: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9]*(\.[A-Za-z0-9_]+)+$", max_length=96, description=(
        "An engine command id, such as draw.path in AniCraft. list_artcraft_commands lists the allowed ones."))
    params: dict[str, Any] = Field(default_factory=dict, description="The command's JSON parameters")


class ArtCraftGeometry(Record):
    app: ArtCraftApp = Field(description=(
        "anicraft: frame-by-frame and tweened 2D vector animation with bones. effectcraft: layered motion graphics "
        "and effects. vectorcraft: still vector art."))
    width: Annotated[int, Field(ge=8, le=1024)] = Field(description="Stage, composition or artboard width in pixels")
    height: Annotated[int, Field(ge=8, le=1024)]
    fps: Annotated[int, Field(ge=1, le=60)] = 12
    frames: Annotated[int, Field(ge=1, le=120)] = Field(default=1, description="Frames to render from the start")
    steps: tuple[ArtCraftStep, ...] = Field(min_length=1, max_length=4000, description=(
        "Commands run in order on a new document of this size. Artelvyn creates, renders and stores the document; "
        "steps never name files."))
    pixel_px: Annotated[int, Field(ge=8, le=256)] | None = Field(default=None, description=(
        "Turn the render into pixel art this many pixels wide: downsample, snap to the style palette and outline as "
        "the style says. Leave out to keep the app's full-colour render."))
    pivot: tuple[Annotated[float, Field(ge=0)], Annotated[float, Field(ge=0)]] | None = Field(default=None, description=(
        "Ground point in output pixels. Default: bottom centre"))
    pixels_per_unit: Annotated[float, Field(gt=0, le=4096)] = 32
    direction: Direction = "s"
    loop: bool = True

    @model_validator(mode="after")
    def safe_steps(self) -> ArtCraftGeometry:
        for index, step in enumerate(self.steps):
            if not artcraft_command_allowed(self.app, step.command):
                raise ValueError(f"Step {index}: {step.command} is not an allowed {self.app} drawing or animation command")
            if keys := _file_keys(step.params):
                raise ValueError(f"Step {index}: parameters may not name files or code ({', '.join(sorted(keys))})")
        if len(json.dumps([step.model_dump(mode="json") for step in self.steps])) > 2 * 1024**2:
            raise ValueError("The steps exceed 2 MiB of JSON")
        if self.app == "vectorcraft" and self.frames != 1:
            raise ValueError("VectorCraft renders one still frame")
        return self


class ArtCraftSpec(AssetSpecBase):
    """Art drawn and animated by an ArtCraft app run headless, then stored, checked and exported by Artelvyn."""
    kind: Literal["artcraft-render"]
    geometry: ArtCraftGeometry
    markers: dict[Annotated[int, Field(ge=0, le=119)], Annotated[tuple[Slug, ...], Field(max_length=16)]] = Field(
        default_factory=dict, max_length=64)

    @model_validator(mode="after")
    def markers_match_frames(self) -> ArtCraftSpec:
        if any(index >= self.geometry.frames for index in self.markers):
            raise ValueError("A marker must refer to a rendered frame")
        return self


class SoundGeometry(Record):
    seconds: Annotated[float, Field(ge=0.05, le=30)] = Field(description="Length of the bounce from the session start")
    steps: tuple[ArtCraftStep, ...] = Field(min_length=1, max_length=500, description=(
        "SoundCraft engine commands run in order on a new session: tracks, built-in instruments and effects, MIDI notes, "
        "automation. A string parameter written \"$N.field\" takes that field of step N's result, such as \"$2.clip\"."))
    sample_rate: Literal[22050, 44100, 48000] = 44100
    channels: Literal["mono", "stereo"] = "mono"
    peak_dbfs: Annotated[float, Field(ge=-24, le=-0.1)] = Field(default=-1.0, description="Normalize the peak to this level")
    trim_silence: bool = Field(default=True, description="Cut the silent tail, keeping a short fade")
    loop: bool = False

    @model_validator(mode="after")
    def safe_steps(self) -> SoundGeometry:
        for index, step in enumerate(self.steps):
            if not artcraft_command_allowed("soundcraft", step.command):
                raise ValueError(f"Step {index}: {step.command} is not an allowed SoundCraft command")
            if keys := _file_keys(step.params):
                raise ValueError(f"Step {index}: parameters may not name files, code or plug-ins ({', '.join(sorted(keys))})")
            if any(reference >= index for reference in _references(step.params)):
                raise ValueError(f"Step {index}: a $N reference must name an earlier step")
        return self


class SoundSpec(AssetSpecBase):
    """A game sound effect performed by SoundCraft's built-in instruments and effects, then measured and normalized."""
    kind: Literal["sound-effect"]
    geometry: SoundGeometry


class PaintedPreviewRequest(Record):
    spec: PaintedSpriteSpec
    frames: Literal["first", "all"] = "all"
    scale: Annotated[int, Field(ge=1, le=12)] = 4
    background: Color | None = Field(default="#000000", description="None keeps transparency")


class DatasetReference(Record):
    kind: Literal["reference"]
    reference_id: Slug


class DatasetAsset(Record):
    kind: Literal["asset"]
    asset: AssetRevision
    artifact: str = Field(min_length=1, max_length=128)


class DatasetItem(Record):
    source: Annotated[DatasetReference | DatasetAsset, Field(discriminator="kind")]
    split: Literal["train", "validation"] = "train"
    training_rights: str = Field(min_length=1, max_length=1200)
    training_rights_confirmed: Literal[True]
    caption: str | None = Field(default=None, min_length=1, max_length=600)
    tags: tuple[Slug, ...] = Field(default=(), max_length=24)

    @model_validator(mode="after")
    def validate_notes(self) -> DatasetItem:
        if not self.training_rights.strip() or (self.caption is not None and not self.caption.strip()):
            raise ValueError("Record training rights and supply a nonempty caption when overriding it")
        return self


class DatasetGeometry(Record):
    image_px: Literal[256, 512, 768, 1024] = 512
    matte: Color = "#202020"
    pixel_art: bool = True
    repeats: Annotated[int, Field(ge=1, le=100)] = 1


class DatasetSpec(AssetSpecBase):
    kind: Literal["training-dataset"]
    geometry: DatasetGeometry = Field(default_factory=DatasetGeometry)
    items: tuple[DatasetItem, ...] = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def train_inputs_required(self) -> DatasetSpec:
        if not any(item.split == "train" for item in self.items):
            raise ValueError("A dataset needs at least one training image")
        if self.output.target != "standard":
            raise ValueError("Use the portable output target for training data")
        return self


class AnimationFrame(Record):
    source: AssetRevision
    artifact: str | None = Field(default=None, min_length=1, max_length=128)
    duration_ms: int = Field(ge=1, le=60_000)
    events: tuple[Slug, ...] = Field(default=(), max_length=16)


class AnimationSpec(AssetSpecBase):
    kind: Literal["sprite-animation"]
    character: AssetRevision
    frames: tuple[AnimationFrame, ...] = Field(min_length=1, max_length=128)
    direction: Direction = "e"
    loop: bool = True


class AtlasFrame(Record):
    region_px: tuple[PixelOffset, PixelOffset, Pixels, Pixels]
    offset_px: tuple[PixelOffset, PixelOffset] = (0, 0)
    duration_ms: Annotated[int, Field(ge=1, le=60_000)]
    events: tuple[Slug, ...] = Field(default=(), max_length=16)


class AtlasAnimationSpec(AssetSpecBase):
    kind: Literal["atlas-animation"]
    reference_id: Slug
    atlas_size_px: Size
    canvas_px: Size
    frames: tuple[AtlasFrame, ...] = Field(min_length=1, max_length=128)
    direction: Direction = "e"
    pivot: Point | None = None
    pixels_per_unit: Annotated[float, Field(gt=0, le=4096)] = 64
    loop: bool = True

    @model_validator(mode="after")
    def valid_layout(self) -> AtlasAnimationSpec:
        width, height = self.canvas_px
        if self.pivot is not None and not (0 <= self.pivot[0] <= width and 0 <= self.pivot[1] <= height):
            raise ValueError("The atlas animation pivot must lie inside its frame canvas")
        for frame in self.frames:
            x, y, w, h = frame.region_px
            left, top = frame.offset_px
            if x + w > self.atlas_size_px[0] or y + h > self.atlas_size_px[1] or left + w > width or top + h > height:
                raise ValueError("An atlas frame exceeds its source rectangle or original canvas")
        return self


class RigAnimationSpec(AssetSpecBase):
    kind: Literal["rig-sprite-animation"]
    source: AssetRevision
    clip: RigClip = "walk"
    direction: Direction = "se"
    frame_count: Annotated[int, Field(ge=4, le=32)] = 8
    loop: bool = Field(default=True, description="Defaults to true for idle, walk and run, and false for the one-shot motions")
    markers: dict[Annotated[int, Field(ge=0, le=31)], Annotated[tuple[Slug, ...], Field(max_length=16)]] = Field(
        default_factory=dict, max_length=32,
    )

    @model_validator(mode="before")
    @classmethod
    def default_loop_for_clip(cls, value):
        if isinstance(value, dict) and "loop" not in value and value.get("clip") in ONE_SHOT_RIG_CLIPS:
            return {**value, "loop": False}
        return value

    @model_validator(mode="after")
    def markers_match_frames(self) -> RigAnimationSpec:
        if any(index >= self.frame_count for index in self.markers):
            raise ValueError("An animation marker must refer to an existing frame")
        return self


EquipmentOffset = Annotated[int, Field(ge=-1024, le=1024)]
AttachmentPoint = Literal["left-hand", "right-hand", "head", "chest", "hips", "left-foot", "right-foot"]
AuthoredAnimationIndex = Annotated[int, Field(ge=0, le=63)]
JointName = Annotated[str, StringConstraints(min_length=1, max_length=63)]


class RigAttachment(Record):
    joint: JointName
    endpoint: Literal["head", "tail"] = "head"


class AuthoredClipSpec(AssetSpecBase):
    animation: AuthoredAnimationIndex = 0
    direction: Direction = "se"
    sprite_px: Annotated[int, Field(ge=32, le=256)] = 96
    frame_count: Annotated[int, Field(ge=4, le=32)] = 8
    frame_padding: Annotated[float, Field(ge=1.05, le=4)] = 1.2
    loop: bool = False
    attachments: dict[AttachmentPoint, RigAttachment] = Field(default_factory=dict, max_length=7)
    markers: dict[Annotated[int, Field(ge=0, le=31)], Annotated[tuple[Slug, ...], Field(max_length=16)]] = Field(
        default_factory=dict, max_length=32,
    )

    @model_validator(mode="after")
    def markers_match_frames(self) -> AuthoredClipSpec:
        if any(index >= self.frame_count for index in self.markers):
            raise ValueError("An animation marker must refer to an existing frame")
        return self


class AuthoredRigAnimationSpec(AuthoredClipSpec):
    kind: Literal["authored-rig-animation"]
    rig_id: Slug


class RootMotion(Record):
    joint: JointName
    scale: Annotated[float, Field(gt=0, le=10)] = 1.0


class LimbConstraint(Record):
    effector: JointName = Field(description="Target joint whose head is placed, such as a foot or hand. Its parent and grandparent bend to reach it.")
    floor: bool = Field(default=True, description="Keep the effector at or above its bind-pose height")


class JointMapSuggestion(Record):
    joint_map: dict[str, str] = Field(description="Source joint names mapped to target joint names")
    unmatched_source: tuple[str, ...] = ()
    unmatched_target: tuple[str, ...] = ()


class AuthoredRetargetSpec(AuthoredClipSpec):
    kind: Literal["authored-rig-retarget"]
    source_rig_id: Slug
    target_rig_id: Slug
    joint_map: dict[JointName, JointName] = Field(min_length=1, max_length=256, description="Source joint names mapped to target joint names")
    sample_fps: Annotated[int, Field(ge=12, le=60)] = 30
    root_motion: RootMotion | None = None
    limbs: tuple[LimbConstraint, ...] = Field(
        default=(), max_length=4,
        description="Two-bone chains that follow the source effector's path, scaled to the target limb length",
    )

    @model_validator(mode="after")
    def mapping_is_unique(self) -> AuthoredRetargetSpec:
        if len(set(self.joint_map.values())) != len(self.joint_map):
            raise ValueError("Each target joint can appear only once")
        if self.root_motion is not None and self.root_motion.joint not in self.joint_map:
            raise ValueError("The source root-motion joint must be included in the joint map")
        effectors = [limb.effector for limb in self.limbs]
        if len(set(effectors)) != len(effectors) or not set(effectors) <= set(self.joint_map.values()):
            raise ValueError("Each limb effector must be a distinct mapped target joint")
        return self

    @model_serializer(mode="wrap")
    def omit_absent_limbs(self, handler):
        data = handler(self)
        if not self.limbs:
            data.pop("limbs", None)
        return data


class EquipmentLayer(Record):
    name: Slug
    source: AssetRevision
    artifact: str | None = Field(default=None, min_length=1, max_length=128)
    offset_px: tuple[EquipmentOffset, EquipmentOffset] = (0, 0)
    depth: Literal["behind", "in-front"] = "in-front"


class CompositeSpec(AssetSpecBase):
    kind: Literal["sprite-composite"]
    base: AssetRevision
    direction: Direction = "e"
    layers: tuple[EquipmentLayer, ...] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def layer_names(self) -> CompositeSpec:
        names = {layer.name for layer in self.layers}
        if "base" in names or len(names) != len(self.layers):
            raise ValueError("Equipment layers need unique names other than base")
        return self


class EquipmentFrame(Record):
    offset_px: tuple[EquipmentOffset, EquipmentOffset] | None = None
    visible: bool = True


class JointRotation(Record):
    reference_frame: Annotated[int, Field(ge=0, le=127)] = Field(
        default=0, description="Zero-based base frame whose joint angle matches the gear as drawn",
    )
    step_deg: Annotated[int, Field(ge=1, le=90)] = Field(
        default=15, description="Snap each frame's rotation to a multiple of this angle to limit pixel shimmer",
    )


class AnimatedEquipmentLayer(EquipmentLayer):
    frames: dict[Annotated[int, Field(ge=0, le=127)], EquipmentFrame] = Field(default_factory=dict, max_length=128)
    attachment: AttachmentPoint | None = Field(default=None, description="Align the gear's pivot to this point in the base frame")
    rotation: JointRotation | None = Field(default=None, description="Rotate the gear about its pivot as the attachment joint turns")

    @model_validator(mode="after")
    def rotation_needs_attachment(self) -> AnimatedEquipmentLayer:
        if self.rotation is not None and self.attachment is None:
            raise ValueError("A rotating equipment layer needs an attachment point")
        return self

    @model_serializer(mode="wrap")
    def omit_absent_attachment(self, handler):
        data = handler(self)
        if self.attachment is None:
            data.pop("attachment", None)
        if self.rotation is None:
            data.pop("rotation", None)
        return data


class AnimatedCompositeSpec(AssetSpecBase):
    kind: Literal["animation-composite"]
    base: AssetRevision
    layers: tuple[AnimatedEquipmentLayer, ...] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def layer_names(self) -> AnimatedCompositeSpec:
        names = {layer.name for layer in self.layers}
        if "base" in names or len(names) != len(self.layers):
            raise ValueError("Equipment layers need unique names other than base")
        return self


class ImageMeshSpec(AssetSpecBase):
    kind: Literal["image-to-3d"]
    reference_id: Slug | None = Field(default=None, description="Registered cutout image to reconstruct")
    concept: AssetRevision | None = Field(default=None, description=(
        "Approved generated sprite whose full-resolution image is cut out and reconstructed, for text-to-3D"))
    resolution: Literal[64, 96, 128, 160] = 128
    size_m: Annotated[float, Field(ge=0.05, le=30)] = 1.0
    texture_px: Literal[256, 512, 1024] | None = None
    triangle_budget: Annotated[int, Field(ge=500, le=100_000)] | None = None
    surface_cleanup: bool = False

    @model_validator(mode="after")
    def one_image_source(self) -> ImageMeshSpec:
        if (self.reference_id is None) == (self.concept is None):
            raise ValueError("Choose either a registered reference_id or an approved concept sprite")
        return self

    @model_serializer(mode="wrap")
    def omit_absent_mesh_options(self, handler):
        data = handler(self)
        for name in ("texture_px", "triangle_budget", "concept", "reference_id"):
            if getattr(self, name) is None:
                data.pop(name, None)
        if not self.surface_cleanup:
            data.pop("surface_cleanup", None)
        return data


class ConceptInputs(Record):
    manifest: Digest
    artifact: Digest
    cutout: Digest


class PackSpec(AssetSpecBase):
    kind: Literal["asset-pack"]
    assets: tuple[AssetRevision, ...] = Field(min_length=2, max_length=32)

    @model_validator(mode="after")
    def unique_revisions(self) -> PackSpec:
        if len(set(self.assets)) != len(self.assets):
            raise ValueError("An asset revision can appear only once in a pack")
        return self


class MeshRefineSpec(AssetSpecBase):
    kind: Literal["mesh-refine"]
    source: AssetRevision = Field(description="Approved revision with the dense static GLB to retopologize and bake")
    artifact: str | None = Field(default=None, min_length=1, max_length=128, description="GLB path when the source has several")
    low: AssetRevision | None = Field(default=None, description="Approved artist-made low-poly GLB to bake onto in place of automatic remeshing")
    target_faces: Annotated[int, Field(ge=100, le=50_000)] = Field(default=2000, description="Quad face budget for automatic remeshing")
    symmetry: Literal["none", "x"] = "none"
    preserve_sharp: bool = False
    sharp_angle_deg: Annotated[float, Field(ge=1, le=180)] = 30
    texture_px: Literal[512, 1024, 2048] = 1024
    bake_samples: Annotated[int, Field(ge=4, le=64)] = 16

    @model_validator(mode="after")
    def distinct_meshes(self) -> MeshRefineSpec:
        if self.low is not None and self.low == self.source:
            raise ValueError("Bake onto a different low-poly revision than the source")
        return self


TransitionStyle = Literal["build-up", "collapse", "dither"]


class StructureTransitionSpec(AssetSpecBase):
    kind: Literal["structure-transition"]
    start: AssetRevision = Field(description="Approved revision shown on the first frame")
    end: AssetRevision = Field(description="Approved revision shown on the last frame")
    direction: Direction = "se"
    style: TransitionStyle = Field(default="build-up", description="Reveal from the ground up, collapse with dust, or dither between states")
    frame_count: Annotated[int, Field(ge=4, le=32)] = 10
    frame_ms: Annotated[int, Field(ge=20, le=1000)] = 90
    hold_ms: Annotated[int, Field(ge=0, le=5000)] = Field(default=0, description="Extra time added to the first and last frames")

    @model_validator(mode="after")
    def distinct_states(self) -> StructureTransitionSpec:
        if self.start == self.end:
            raise ValueError("A transition needs two different revisions")
        return self


AssetSpec = Annotated[SpriteSpec | TowerSpec | AnimationSpec | RigSpec | TerrainSpec | BiomeSpec | PropSpec | MaterialSpec |
                      EffectSpec | PaintedSpriteSpec | ArtCraftSpec | SoundSpec | DatasetSpec | RetargetSpec | ParallaxSpec | PackSpec | RigAnimationSpec | CompositeSpec |
                      AnimatedCompositeSpec | TowerStateSpec | AtlasAnimationSpec | AuthoredRigAnimationSpec |
                      AuthoredRetargetSpec | ImageMeshSpec | StructureTransitionSpec | MeshRefineSpec,
                      Field(discriminator="kind")]


class ProjectConfig(Versioned):
    project_id: Slug
    destinations: dict[Slug, str] = Field(min_length=1)


class RegisteredReference(Record):
    reference_id: Slug
    sha256: Digest
    rights: str = Field(min_length=1, max_length=1200)
    bytes: Annotated[int, Field(gt=0, le=32 * 1024 * 1024)]
    commercial_use_reviewed: bool = False

    @model_serializer(mode="wrap")
    def omit_unreviewed_rights(self, handler):
        data = handler(self)
        if not self.commercial_use_reviewed:
            data.pop("commercial_use_reviewed", None)
        return data


class AuthoredAnimation(Record):
    index: AuthoredAnimationIndex
    name: str = Field(min_length=1, max_length=160)
    duration_ms: Annotated[int, Field(ge=1, le=60_000)]


class RegisteredRig(Versioned):
    rig_id: Slug
    sha256: Digest
    bytes: Annotated[int, Field(gt=0, le=32 * 1024 * 1024)]
    rights: str = Field(min_length=1, max_length=1200)
    commercial_use_reviewed: bool = False
    joints: tuple[JointName, ...] = Field(min_length=1, max_length=256)
    animations: tuple[AuthoredAnimation, ...] = Field(max_length=64)


class PromptBundle(Record):
    template_version: Version = "1.0.0"
    positive: str
    negative: str
    condition_image: Digest | None = None


class AnimationInputs(Record):
    character_manifest: Digest
    frame_manifests: tuple[Digest, ...] = Field(min_length=1, max_length=128)


class PoseInputs(Record):
    character_manifest: Digest
    character_artifact: Digest
    guide: RegisteredReference


class BiomeInputs(Record):
    terrain_manifest: Digest
    prop_manifests: tuple[Digest, ...] = Field(max_length=16)


class DatasetInput(Record):
    image_sha256: Digest
    caption: str
    reference: RegisteredReference | None = None
    manifest: Digest | None = None


class RetargetInputs(Record):
    source_manifest: Digest
    target_manifest: Digest


class RigAnimationInputs(Record):
    rig_manifest: Digest
    scene: Digest
    cel: SpriteMetadata
    height_m: float
    duration_ms: Annotated[int, Field(ge=1, le=60_000)]


class CompositeLayer(Record):
    name: Slug
    source_manifest: Digest
    source_artifact: Digest
    position_px: tuple[int, int]


class CompositeLayout(Versioned):
    cel: SpriteMetadata
    layers: tuple[CompositeLayer, ...] = Field(min_length=2, max_length=9, description="Layer order from back to front")


class PlacementRotation(Record):
    degrees: Annotated[float, Field(gt=-360, lt=360)] = Field(description="Clockwise on screen, with Y down")
    pivot_px: Point = Field(description="Center of rotation inside the source cell")


class AnimatedLayerPlacement(Record):
    position_px: tuple[int, int]
    source_rect_px: tuple[PixelOffset, PixelOffset, Pixels, Pixels]
    rotation: PlacementRotation | None = None

    @model_serializer(mode="wrap")
    def omit_absent_rotation(self, handler):
        data = handler(self)
        if self.rotation is None:
            data.pop("rotation", None)
        return data


class AnimatedCompositeTrack(Record):
    name: Slug
    texture: str
    depth: Literal["behind", "in-front"]
    source_manifest: Digest
    source_artifact: Digest
    source_size_px: Size
    frames: tuple[AnimatedLayerPlacement | None, ...] = Field(min_length=1, max_length=128)


class AnimatedCompositeLayout(Versioned):
    base_manifest: Digest
    base_artifact: Digest
    base_texture: Literal["layers/base.png"] = "layers/base.png"
    timing: Literal["animation.json"] = "animation.json"
    sheet: AnimationSheet
    layers: tuple[AnimatedCompositeTrack, ...] = Field(min_length=1, max_length=8, description="Back to front within each depth")
    attachment_artifact: Digest | None = None

    @model_serializer(mode="wrap")
    def omit_absent_attachments(self, handler):
        data = handler(self)
        if self.attachment_artifact is None:
            data.pop("attachment_artifact", None)
        return data


class MeshRefineInputs(Record):
    source_manifest: Digest
    source_artifact: Digest
    low_manifest: Digest | None = None
    low_artifact: Digest | None = None


class TransitionInputs(Record):
    start_manifest: Digest
    start_artifact: Digest
    end_manifest: Digest
    end_artifact: Digest
    cel: SpriteMetadata


class TowerStateLayout(Versioned):
    base_manifest: Digest
    state: TowerStage
    geometry: TowerGeometry
    views: tuple[SpriteMetadata, ...] = Field(min_length=1, max_length=8)


class ResolvedSpec(Record):
    spec: AssetSpec
    workflow_id: Slug
    workflow_version: Version
    style_version: Version
    art: Art
    seed: Seed
    prompt: PromptBundle | None
    reference: RegisteredReference | None
    provider_settings_sha256: Digest | None = None
    dependency_manifests: tuple[Digest, ...] = ()
    animation_inputs: AnimationInputs | None = None
    pose_inputs: PoseInputs | None = None
    biome_inputs: BiomeInputs | None = None
    material_manifests: dict[TowerSurface, Digest] | None = None
    dataset_inputs: tuple[DatasetInput, ...] | None = None
    retarget_inputs: RetargetInputs | None = None
    pack_manifests: tuple[Digest, ...] | None = None
    rig_animation_inputs: RigAnimationInputs | None = None
    authored_rig: RegisteredRig | None = None
    authored_retarget_target: RegisteredRig | None = None
    composite_inputs: CompositeLayout | None = None
    animated_composite_inputs: AnimatedCompositeLayout | None = None
    tower_state_inputs: TowerStateLayout | None = None
    transition_inputs: TransitionInputs | None = None
    mesh_refine_inputs: MeshRefineInputs | None = None
    concept_inputs: ConceptInputs | None = None

    def approval_dependencies(self) -> Iterator[str]:
        if self.animation_inputs is not None:
            yield self.animation_inputs.character_manifest
            yield from self.animation_inputs.frame_manifests
        if self.pose_inputs is not None:
            yield self.pose_inputs.character_manifest
        if self.biome_inputs is not None:
            yield self.biome_inputs.terrain_manifest
            yield from self.biome_inputs.prop_manifests
        if self.material_manifests is not None:
            yield from self.material_manifests.values()
        if self.dataset_inputs is not None:
            yield from (item.manifest for item in self.dataset_inputs if item.manifest is not None)
        if self.retarget_inputs is not None:
            yield self.retarget_inputs.source_manifest
            yield self.retarget_inputs.target_manifest
        if self.pack_manifests is not None:
            yield from self.pack_manifests
        if self.rig_animation_inputs is not None:
            yield self.rig_animation_inputs.rig_manifest
        if self.composite_inputs is not None:
            yield from (layer.source_manifest for layer in self.composite_inputs.layers)
        if self.animated_composite_inputs is not None:
            yield self.animated_composite_inputs.base_manifest
            yield from (layer.source_manifest for layer in self.animated_composite_inputs.layers)
        if self.tower_state_inputs is not None:
            yield self.tower_state_inputs.base_manifest
        if self.transition_inputs is not None:
            yield self.transition_inputs.start_manifest
            yield self.transition_inputs.end_manifest
        if self.concept_inputs is not None:
            yield self.concept_inputs.manifest
        if self.mesh_refine_inputs is not None:
            yield self.mesh_refine_inputs.source_manifest
            if self.mesh_refine_inputs.low_manifest is not None:
                yield self.mesh_refine_inputs.low_manifest

    @model_serializer(mode="wrap")
    def omit_new_absent_inputs(self, handler):
        data = handler(self)
        if self.pose_inputs is None:
            data.pop("pose_inputs", None)
        if self.biome_inputs is None:
            data.pop("biome_inputs", None)
        if self.material_manifests is None:
            data.pop("material_manifests", None)
        if self.dataset_inputs is None:
            data.pop("dataset_inputs", None)
        if self.retarget_inputs is None:
            data.pop("retarget_inputs", None)
        if self.pack_manifests is None:
            data.pop("pack_manifests", None)
        if self.rig_animation_inputs is None:
            data.pop("rig_animation_inputs", None)
        if self.authored_rig is None:
            data.pop("authored_rig", None)
        if self.authored_retarget_target is None:
            data.pop("authored_retarget_target", None)
        if self.composite_inputs is None:
            data.pop("composite_inputs", None)
        if self.animated_composite_inputs is None:
            data.pop("animated_composite_inputs", None)
        if self.tower_state_inputs is None:
            data.pop("tower_state_inputs", None)
        if self.transition_inputs is None:
            data.pop("transition_inputs", None)
        if self.mesh_refine_inputs is None:
            data.pop("mesh_refine_inputs", None)
        if self.concept_inputs is None:
            data.pop("concept_inputs", None)
        return data


class WorkflowStep(Record):
    id: Slug
    operation: Slug
    resource: Literal["cpu", "gpu"]
    depends_on: tuple[Slug, ...] = ()
    timeout_s: Annotated[int, Field(ge=1, le=3600)]


class Workflow(Versioned):
    workflow_id: Slug
    version: Version
    kind: AssetKind
    steps: tuple[WorkflowStep, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def ordered_dependencies(self) -> Workflow:
        previous = set()
        for step in self.steps:
            if step.id in previous or not set(step.depends_on) <= previous:
                raise ValueError("Workflow steps must have unique IDs and refer to earlier dependencies")
            previous.add(step.id)
        return self


class Finding(Record):
    code: str
    severity: Literal["info", "review", "error"]
    message: str


class QAReport(Record):
    validator_version: Version = "1.0.0"
    passed: bool
    findings: tuple[Finding, ...] = ()


class SpriteMetadata(Record):
    width: Pixels
    height: Pixels
    pivot_x: float
    pivot_y: float
    pixels_per_unit: float
    direction: Direction


class SpriteArtifactRef(Record):
    manifest_digest: Digest
    artifact_sha256: Digest | None = None


class SpriteComparisonRequest(Record):
    reference: SpriteArtifactRef
    candidate: SpriteArtifactRef


class ComparedSprite(Record):
    manifest_digest: Digest
    artifact_sha256: Digest
    sprite: SpriteMetadata


class SpriteComparison(Record):
    reference: ComparedSprite
    candidate: ComparedSprite
    canvas_matches: bool
    facing_matches: bool
    pixels_per_unit_match: bool
    pivot_delta_px: Point
    exact_rgba: bool
    silhouette_iou: Unit | None = None
    shared_opaque_pixels: int | None = None
    color_match_on_shared_pixels: Unit | None = None


class SheetFrame(Record):
    name: Slug
    x: PixelOffset
    y: PixelOffset
    start_ms: int = Field(ge=0)
    duration_ms: int = Field(ge=1)
    source_manifest: Digest | None = None
    source_artifact: Digest
    events: tuple[Slug, ...] = ()


class AnimationSheet(Versioned):
    width: Pixels
    height: Pixels
    cel: SpriteMetadata
    character_manifest: Digest | None = None
    loop: bool
    duration_ms: int = Field(ge=1)
    frames: tuple[SheetFrame, ...] = Field(min_length=1, max_length=128)


class AttachmentFrame(Record):
    name: Slug
    start_ms: Annotated[int, Field(ge=0)]
    points_px: dict[AttachmentPoint, Point] = Field(min_length=1, max_length=7)
    angles_deg: dict[AttachmentPoint, Annotated[float, Field(ge=-180, le=180)]] = Field(
        default_factory=dict, max_length=7,
        description="Projected joint direction from head to tail, clockwise from +X with Y down",
    )

    @model_validator(mode="after")
    def angles_have_points(self) -> AttachmentFrame:
        if not set(self.angles_deg) <= set(self.points_px):
            raise ValueError("Each attachment angle needs a matching attachment point")
        return self

    @model_serializer(mode="wrap")
    def omit_absent_angles(self, handler):
        data = handler(self)
        if not self.angles_deg:
            data.pop("angles_deg", None)
        return data


class AttachmentTrack(Versioned):
    cel: SpriteMetadata
    frames: tuple[AttachmentFrame, ...] = Field(min_length=1, max_length=128)


class TerrainTile(Record):
    code: Annotated[int, Field(ge=0, le=15)]
    variant: Annotated[int, Field(ge=0, le=3)]
    x: PixelOffset
    y: PixelOffset
    corners: tuple[Slug, Slug, Slug, Slug] = Field(description="Northwest, northeast, southeast, southwest")


class TerrainSheet(Versioned):
    width: Pixels
    height: Pixels
    geometry: TerrainGeometry
    base: TerrainSurface
    overlay: TerrainSurface
    tiles: tuple[TerrainTile, ...] = Field(min_length=16, max_length=64)


CellPosition = tuple[Annotated[int, Field(ge=0, le=63)], Annotated[int, Field(ge=0, le=63)]]


class BiomeCell(Record):
    code: Annotated[int, Field(ge=0, le=15)]
    variant: Annotated[int, Field(ge=0, le=3)]
    atlas_cell: CellPosition
    walkable: bool


class BiomeObject(Record):
    cell: CellPosition
    source_manifest: Digest
    source_artifact: Digest
    texture: str
    sprite: SpriteMetadata


class BiomeLayout(Versioned):
    width: Annotated[int, Field(ge=8, le=64)]
    height: Annotated[int, Field(ge=8, le=64)]
    tile_px: Annotated[int, Field(ge=16, le=128)]
    pixels_per_unit: Annotated[float, Field(gt=0, le=4096)]
    terrain_manifest: Digest
    cells: tuple[BiomeCell, ...] = Field(min_length=64, max_length=4096, description="Row-major from the top left")
    route: tuple[CellPosition, ...] = Field(min_length=2, max_length=4096)
    spawn: CellPosition | None = None
    goal: CellPosition | None = None
    props: tuple[BiomeObject, ...] = Field(max_length=256)

    @model_validator(mode="after")
    def matching_dimensions(self) -> BiomeLayout:
        if len(self.cells) != self.width * self.height:
            raise ValueError("A biome layout needs one tile per cell")
        if any(x >= self.width or y >= self.height for x, y in (*self.route, *(prop.cell for prop in self.props))):
            raise ValueError("Route and prop coordinates must lie inside the map")
        if (self.spawn is not None and self.spawn != self.route[0]) or (
            self.goal is not None and self.goal != self.route[-1]
        ):
            raise ValueError("Spawn and goal must identify the ends of the verified route")
        return self


class MaterialMaps(Versioned):
    geometry: MaterialGeometry
    albedo: Literal["albedo.png"] = "albedo.png"
    normal: Literal["normal.png"] = "normal.png"
    height: Literal["height.png"] = "height.png"
    roughness: Literal["roughness.png"] = "roughness.png"
    metallic: Literal["metallic.png"] = "metallic.png"
    occlusion: Literal["occlusion.png"] = "occlusion.png"
    orm: Literal["orm.png"] = "orm.png"
    orm_channels: tuple[Literal["occlusion"], Literal["roughness"], Literal["metallic"]] = (
        "occlusion", "roughness", "metallic",
    )
    normal_convention: Literal["tangent-space-positive-y"] = "tangent-space-positive-y"
    height_bits: Literal[16] = 16


class DatasetSample(Record):
    image: str
    caption: str
    sha256: Digest
    source_sha256: Digest
    source_manifest: Digest | None = None
    source_reference_id: Slug | None = None
    training_rights: str
    training_rights_confirmed: Literal[True] = True
    split: Literal["train", "validation"]


class DatasetManifest(Versioned):
    geometry: DatasetGeometry
    samples: tuple[DatasetSample, ...] = Field(min_length=1, max_length=256)


class ManifestArtifact(Record):
    role: Slug
    path: str
    sha256: Digest
    bytes: Annotated[int, Field(ge=0)]
    media_type: str
    sprite: SpriteMetadata | None = None
    atlas: AnimationSheet | None = None

    @property
    def exported(self) -> bool:
        return self.role not in {"raw", "preview"}


class LicenseEvidence(Record):
    identifier: str = Field(min_length=1, max_length=160)
    source: str = Field(min_length=1, max_length=1200)
    terms: str = Field(min_length=1, max_length=1200)
    commercial_use_reviewed: bool = False


class Provenance(Record):
    provider: Slug
    provider_version: str
    workflow_sha256: Digest
    input_sha256: Digest
    licenses: tuple[LicenseEvidence, ...] = ()
    components: dict[str, str] = Field(default_factory=dict)


class AssetManifest(Versioned):
    project_id: Slug
    asset: AssetRevision
    job_id: UUID
    resolved_spec: ResolvedSpec
    workflow: Workflow
    artifacts: tuple[ManifestArtifact, ...] = Field(min_length=1)
    provenance: Provenance
    qa: QAReport


class ManifestReceipt(Record):
    manifest_digest: Digest
    manifest: AssetManifest


class PackMember(Record):
    asset: AssetRevision
    kind: AssetKind
    target: ExportTarget
    manifest_digest: Digest
    manifest_path: str


class PackIndex(Versioned):
    target: ExportTarget
    members: tuple[PackMember, ...] = Field(min_length=2, max_length=32)


class LibraryItem(Record):
    asset: AssetRevision
    name: str
    kind: AssetKind
    manifest_digest: Digest
    preview_sha256: Digest | None = None
    decision: Literal["approved", "rejected"] | None = None
    qa_passed: bool


class Capabilities(Versioned):
    scopes: tuple[str, ...]
    asset_kinds: tuple[Slug, ...]
    workflows: tuple[Slug, ...]
    providers: dict[str, str]
    project_id: Slug | None = None


class ModelReadiness(Record):
    checkpoint: str
    lora: str | None
    pose_controlnet: str | None = None
    graph_sha256: Digest | None = None
    commercial_use_reviewed: bool


class GPUInfo(Record):
    name: str
    vram_mib: int
    free_mib: int
    driver: str


class Hardware(Record):
    gpus: tuple[GPUInfo, ...]
    nvidia_probe: Literal["ok", "unavailable"]


class JobSubmission(Record):
    request_id: UUID
    spec: AssetSpec


class BatchItem(Record):
    spec: AssetSpec
    after: tuple[Slug, ...] = Field(default=(), max_length=127)

    @model_validator(mode="after")
    def unique_prerequisites(self) -> BatchItem:
        if len(self.after) != len(set(self.after)):
            raise ValueError("Each batch prerequisite can appear only once")
        return self


class BatchSubmission(Versioned):
    request_id: UUID
    project_id: Slug
    items: tuple[BatchItem, ...] = Field(min_length=1, max_length=128)

    def ordered_items(self) -> list[BatchItem]:
        pending = {item.spec.asset_id: item for item in self.items}
        if len(pending) != len(self.items) or any(item.spec.project_id != self.project_id for item in self.items):
            raise ValueError("A batch needs unique asset IDs from a single project")
        if any(not set(item.after) <= pending.keys() for item in self.items):
            raise ValueError("An after edge must name an asset in the same batch")
        complete = set()
        ordered = []
        while pending:
            available = [item for item in pending.values() if set(item.after) <= complete]
            if not available:
                raise ValueError("The batch has a dependency cycle")
            for item in available:
                ordered.append(item)
                complete.add(item.spec.asset_id)
                del pending[item.spec.asset_id]
        return ordered

    @model_validator(mode="after")
    def dependency_graph(self) -> BatchSubmission:
        self.ordered_items()
        return self


class JobEvent(Record):
    cursor: int
    at: str
    stage: str
    message: str


class JobStatus(Record):
    job_id: UUID
    project_id: Slug
    asset_id: Slug
    state: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    stage: str
    plan_digest: Digest
    cancel_requested: bool
    revision: int | None = None
    error: dict[str, str | bool] | None = None


class BatchReceipt(Record):
    request_id: UUID
    project_id: Slug
    jobs: tuple[JobStatus, ...]


class BatchValidationItem(Record):
    asset_id: Slug
    workflow_id: Slug
    workflow_version: Version
    style_version: Version


class BatchValidation(Record):
    project_id: Slug
    execution_order: tuple[BatchValidationItem, ...]


class ReviewRequest(Record):
    manifest_digest: Digest
    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=1200)


class ReviewReceipt(Record):
    manifest_digest: Digest
    decision: Literal["approved", "rejected"]
    note: str
    at: str


class ExportRequest(Record):
    manifest_digest: Digest
    destination: Slug


class ExportPlan(Record):
    project_id: Slug
    manifest_digest: Digest
    destination: Slug
    relative_path: str
    files: tuple[str, ...]
    target: ExportTarget
    conflicts: tuple[str, ...] = ()


class ExportPlanReceipt(Record):
    plan: ExportPlan
    digest: Digest


class ApplyExportRequest(Record):
    manifest_digest: Digest
    destination: Slug
    plan_digest: Digest


class ExportReceipt(Record):
    plan_digest: Digest
    manifest_digest: Digest
    project_id: Slug
    relative_path: str
    files: tuple[str, ...]


RemoteCapability = Literal["comfyui", "triposr"]
RemoteLabel = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._+()/-]{0,119}$")]
REMOTE_FAILURES = ("CANCELLED", "MODEL_NOT_READY", "PROVIDER_FAILED", "PROVIDER_TIMEOUT", "PROVIDER_BUSY",
                   "RESOURCE_EXHAUSTED", "INTEGRITY_FAILED", "TRIANGLE_BUDGET", "INTERNAL_ERROR")


class RemoteClaim(Record):
    worker_id: Slug
    capabilities: tuple[RemoteCapability, ...] = Field(min_length=1, max_length=2)


class RemoteTask(Record):
    """A leased GPU step. Inputs are staged studio bytes named by role and digest."""
    job_id: UUID
    lease_id: str = Field(min_length=32, max_length=128)
    lease_s: int
    lease_expires_at: float
    capability: RemoteCapability
    plan: ResolvedSpec
    timeout_s: int
    inputs: dict[Literal["reference", "pose_guide", "image"], Digest]


class RemoteLease(Record):
    lease_expires_at: float
    cancel_requested: bool


class RemoteImageResult(Record):
    capability: Literal["comfyui"] = "comfyui"
    png: Digest
    comfyui_version: RemoteLabel
    pytorch_version: RemoteLabel
    weights: dict[Annotated[str, StringConstraints(max_length=260)], Digest] = Field(max_length=16)


class RemoteMeshResult(Record):
    capability: Literal["triposr"] = "triposr"
    mesh: Digest
    preview: Digest
    components: dict[Annotated[str, StringConstraints(pattern=r"^[a-z0-9_.-]{1,40}$")], RemoteLabel] = Field(max_length=24)


class RemoteCompletion(Record):
    result: Annotated[RemoteImageResult | RemoteMeshResult, Field(discriminator="capability")]


class RemoteFailure(Record):
    code: Literal[REMOTE_FAILURES]
