# BlenderTools

**Check what reaches the screen or the exporter.** BlenderTools is a Python library for Blender artists, technical artists and pipeline developers. Compare a source mesh with its evaluated geometry, trace shared data, validate skinning and animation, and inspect export settings before delivery.

[Download ZIP](https://github.com/waige1234/BlenderTools/archive/refs/heads/main.zip) · [中文首页](../README.md) · [API guide in Chinese](../BlenderTools/README.md) · [Issues](https://github.com/waige1234/BlenderTools/issues)

Tested on Windows with Blender 5.1.2 and, for offline discovery, Python 3.12.3. The library uses Python's standard library and Blender's bundled APIs. No pip dependencies, AI account or MCP server are needed for the quick start. The package adds no UI panel. The reference guide and most help text are in Chinese.

For asset delivery, use `delivery_check` to compare original and evaluated triangle counts across an explicit object list. You can also [bevel specific edges](EDGE_BEVEL.md), [check UV island overlaps](UV_OVERLAPS.md) and [bake tangent normals or AO from high to low](BAKE_PROJECTION.md). The [worked example](MAINTENANCE_02.md) includes FBX and GLB reimport checks. These detailed guides are in Chinese.

For [local perspective and measured texel weights](MAINTENANCE_30.md), a `FOOTPRINT` group accepts `derivatives="QUAD"`. With a single center sample, set `receiver_margin` and a group `request_limit` to list threshold candidates. Supply a matching `response` for measured positions. The D3D11 fixture measures combined texel weights for a specific view and sampler. Unmeasured positions retain the model's uncertainty.

For [animated UVs and continuous zoom](MAINTENANCE_29.md), set a receiver's `method` to `FOOTPRINT` and `max_anisotropy` to 2, 4, 8 or 16. Inspect coverage of the optional calibration table. The model approximates directional sampling and can miss isolated threshold crossings.

For [fast motion and optical cuts](MAINTENANCE_28.md), inspect `motion_causes` and pass the previous projection scale when tracking zoom. Use `receiver_kernel={"GPU": "FIXED8_XY"}` only for a tested trilinear sampler. Recheck calibration for each UV orientation and filter mode.

For [moving cameras and narrow slits](MAINTENANCE_21.md), try `joint_grid=2, edge_sampling=dict(pattern="AREA", budget=32768, visibility_band=[14/255, 18/255])`. Check `area.fallback_pixels`. For [cold starts and camera jumps](MAINTENANCE_27.md), use a separate calibration per device, retain the previous pose and inspect near-threshold pixels separately. For [animated opacity and camera cuts](MAINTENANCE_26.md), set a shot ID and pass the previous context back with each device profile. Transmission-weighted risk keeps the original normal angle for inspection. Use [STACK](MAINTENANCE_25.md) for self-occluding triangles and up to two independently mapped masks. The optional HISTORY receiver estimates the current mip level from the preceding integer frame on the same device. Check the uncalibrated count and keep the QUAD baseline. For [concave targets and layered transmission](MAINTENANCE_24.md), try `LAYERED` with the same grid settings. Both LAYERED and SURFACE accept a `receiver_lod` dictionary keyed by sample group. Compare neighboring pixels with `QUAD` or supply measured levels for those exact positions. Use [SURFACE](MAINTENANCE_23.md) with `joint_grid=2` and `grid=8` for a tilted planar target and partial silhouettes. Add named `receiver_points` inside `edge_sampling` to replay equal-weight sample positions measured from the bottom left of each pixel. These extra passes have separate limits. Check `area.surface`, `fallback_pixels` and `receiver_status` before trusting `receivers`. For a constant-depth rectangular target behind a [tilted planar mask](MAINTENANCE_22.md), AREA integrates full interior pixels with BASE linear repeat clipping. Set `receiver_samples` inside `edge_sampling` to prioritize warnings using the receiver’s actual samples per pixel. Raw failures remain available. Other pixels use stratified sampling.

For [periodic patterns and intersecting slits](MAINTENANCE_20.md), try `joint_grid=2, edge_sampling=dict(pattern="STRATIFIED", budget=32768)`. Compare detections and false alarms against the default grid at the same budget.

For [subpixel features and narrow openings](MAINTENANCE_19.md), use `joint_grid=2, edge_sampling=dict(budget=32768)` in `atlas_projection`. Compare `joint.edge_sampling.refined` with the independent shifted grid in `review`. The budget covers extra samples on selected pixels only.

For [multiple masks and silhouette edges](MAINTENANCE_18.md), set `joint_grid=4` at the top level of `atlas_projection`. Leave each cutout at its default `coverage_grid=1`. Compare the center estimate with `joint.effective_pixels`, `joint.edge_pixels` and `joint.bleed`. For tilted surfaces, use `adaptive_lod=dict(device="Receiver", radius=16, lod_radius=0.5)` with atlas maps and matching center probes. Check the unsupported pixel count before interpreting calibrated results.

For [anisotropic alpha masks and edge coverage](MAINTENANCE_17.md), set `filter="ANISOTROPIC"` and `anisotropy=4` inside a mask rule. Use `coverage_grid=4` on a clip rule to test 16 subpixel positions. With atlas maps and device probes, set `adaptive_lod` to the device name. Check the calibration range, uncalibrated pixels and union of warnings in `bleed.composite.adaptive_review`. Coverage samples the mask only. Geometry and depth stay at pixel centers.

For [mipmapped masks, transparency and device comparisons](MAINTENANCE_16.md), set `filter="TRILINEAR"` and `mode="BLEND"` on a `cutouts` rule. Inspect `visibility.effective_pixels` for the target contribution and `bleed.composite` for weighted AO error and the largest contributing normal angle. Supply measurements at the same screen probes in `device_samples` to compare LOD, visibility and risk classifications. The default remains a base-level alpha cutout.

For [cutouts, instances and animated coordinates](MAINTENANCE_15.md), use `instancer_uids` to expand visible mesh instances. Match each `cutouts` rule to the **source object** UID and material slot. Only fragments with alpha times opacity above the threshold write depth. Opt into evaluated Mapping values with `texture={"slot": 0, "node": "Atlas", "dynamic": True}`. The query stays at the current frame and subframe. With `maps`, try `bleed_offsets=[-0.125, 0.125]` to check sensitivity to LOD rounding. Extra warnings appear in `bleed.offset_review`.

For [visibility and texture addressing](MAINTENANCE_14.md), pass explicit mesh IDs in `occluder_uids` and a material selector such as `texture={"slot": 0, "node": "Atlas", "path": []}` to `atlas_projection`. It follows static UV transformations through the selected group instance. Optional `maps` check AO and normal bleed using RGB8 files and matching bake profiles. The analysis applies repeat, mirror, clamp or transparent border addressing separately to every trilinear tap. Check `bleed.status` for `PASS`, `FAIL` or `NO_SAMPLES`.

Use [camera projection](MAINTENANCE_13.md) in Blender Object Mode to estimate texture LOD for a single evaluated mesh. Call `bt.atlas_projection(uid=uid, layer="UVMap", image_size=[2048, 2048], probes=[[0, 0]], timeout=60)` for coverage, camera distances, UV derivatives and LOD bounds. Screen indices start at the bottom left. The optional GPU tests compare real implicit filtering and BC compression on a fixed fixture. The main package requires neither ModernGL nor NumPy.

For [continuous LOD analysis](MAINTENANCE_12.md), pass `continuous_lod=True`, `levels=[2.5, 3.25]`, `filters=["TRILINEAR"]` and `sample_domain="CONTINUOUS"` to `atlas_mipmaps` or `atlas_spacing`. Each interval includes both endpoints and all intermediate levels. Inspect `level_range` and the worst sample's `level`. Use `[x, y, lod]` probes. A layout must satisfy the entire range on every map. The range is explicit and independent of a renderer's automatic LOD selection.

For [joint AO and normal selection](MAINTENANCE_11.md), add `normal_maps={"NORMAL": 5}` to a continuous `atlas_spacing` candidate query. This sets a five-degree limit for the map named NORMAL. Other maps still use `max_error` in RGB8 codes. Use `atlas_mipmaps(color_space="NORMAL", sample_domain="CONTINUOUS", ...)` to inspect filtered directions against an isolated reference. Set both Y conventions to test a receiver mismatch. Unresolved angles, invalid directions and changed files block selection. Compare only matched layouts and reuse the original plan at `selection.index`.

Use [local error bounds and layout selection](MAINTENANCE_10.md) for gradients and other nonuniform atlases. In continuous mode, `atlas_mipmaps(local_depth=3, ...)` gives measured lower bounds and conservative upper bounds per owner. Use `plan_uv_pack(optimize=True, ...)` to refine the placement scale. Pass comparable baked alternatives as `candidates` to `atlas_spacing`. Only layouts where every map meets the RAW channel budget and the required core coverage can win. Reuse the selected original plan and retain its recovery token.

For a [bounded bleed budget](MAINTENANCE_09.md), call `bt.atlas_spacing(image_size=[128, 128], levels=[2.5], max_error=8, sample_domain="CONTINUOUS")`. This recommends 9 pixels per side and an 18-pixel gap. The budget is the maximum absolute deviation of any raw RGB8 channel, including background mixing. After baking, supply the profile and grouped UV triangles in pixel units to check a fixed layout. Use `atlas_mipmaps` with the same domain and `tolerance=8` to verify the PNG. Nonuniform islands can return `RISK` when the bound is inconclusive.

Use [atlas_spacing](MAINTENANCE_08.md) before packing. For example, a 512² atlas at trilinear LOD 2.5 needs 11 pixels of padding on each side and a 22-pixel gap in the worst alignment. Supply an existing island profile to check a fixed layout. For projected bakes, use `ao_samples` to set an AO budget or `normal_y` to choose positive or negative tangent Y. Compare the encoded and expected Y signs separately from filtering error.

For [island attribution, trilinear filtering and normal errors](MAINTENANCE_07.md), keep `data.atlas.island_profile` when available. It distinguishes different UV islands on a single mesh within a shared atlas. Use `filters=["TRILINEAR"]` with fractional levels, such as `levels=[2.5]`. Select `color_space="SRGB"` for sRGB color, `"RAW"` for data such as AO or `"NORMAL"` for RGB-encoded XYZ directions. The normal check uses an angular threshold in degrees. The test suite includes 1024² and 2048² tangent normals and AO.

For [MipMap and filter checks](MAINTENANCE_06.md), pass an absolute PNG path and its bake profile to `atlas_mipmaps`. It compares nearest and bilinear sampling after box reduction at the original core pixel centers. Inspect `foreign_pixels` and `background_pixels` separately. Keep `data.atlas.edge_check.profile` for padded atlases or `data.atlas.profile` for zero padding. Pixel layout and shared baking support up to 4,194,304 pixels. Sloping islands whose bounding boxes are too close get a second check against their actual UV shapes. Allow more time for large atlases.

For [UV folds and atlas bleed](MAINTENANCE_05.md), use `uv_self_overlaps` for folds within an island. Supply `image_size=[width, height]` and `margin_px=p` when packing, then use the same `margin_px` when baking to a shared image. Each island needs p pixels of clearance at the tile boundary and 2p between islands. The bake checks the staged RGB8 PNG before delivery. Keep the returned `atlas.edge_check.profile` to repeat the comparison offline with `atlas_edges`.

For [shared texture atlases](MAINTENANCE_04.md), use `plan_uv_pack` to move whole UV islands across objects. Islands with pinned corners and both sides of an allowed overlap stay in place. Use `plan_bake_execution(object_uids=..., ...)` for a single output PNG. Baking requires an exclusive writer per pixel, including regions allowed to overlap during layout. For selected edges, an integer `stack_position` inserts the bevel at that index after verifying how the preceding modifiers carry edge weights.

When using existing modifiers, see the [evaluated geometry workflow](MAINTENANCE_03.md). Set `stack_position="FIRST"` to bevel original edges before a supported stack. Pass `object_uids` to `uv_overlaps` to check a shared atlas, and `geometry_source="EVALUATED"` to `plan_bake_execution` to project normals or AO from the evaluated meshes in an isolated background process.

## Try it on a factory cube

1. [Download the ZIP](https://github.com/waige1234/BlenderTools/archive/refs/heads/main.zip) and extract it. Alternatively, run `git clone https://github.com/waige1234/BlenderTools.git`.
2. Open PowerShell in the directory containing `README.md`, `tools` and the inner `BlenderTools` folder.
3. Adjust the executable path and run the [read-only example](../tools/quickstart.py).

```powershell
$blender = "$env:ProgramFiles\Blender Foundation\Blender 5.1\blender.exe"
& $blender --background --factory-startup --disable-autoexec --offline-mode --python-exit-code 1 --python tools/quickstart.py
```

Look for the line starting with `BlenderTools`. Both `ORIGINAL` and `EVALUATED` should report **8 vertices, 6 polygons and 12 triangles** for the default cube. The command uses a separate Blender process without opening your project.

## Inspect your own mesh

Open a copy of your file. In Object Mode, make a mesh active. In **Scripting → Text Editor → New**, paste the snippet, set `root` to the extracted directory and click **Run Script**. On Windows, open **Window → Toggle System Console** to see the results.

```python
from pathlib import Path
import sys

root = Path.home() / "Downloads" / "BlenderTools-main"
entry = root / "BlenderTools" / "__init__.py"
if not entry.is_file():
    raise FileNotFoundError(entry)
sys.path.insert(0, str(root))
try:
    import BlenderTools as bt
finally:
    sys.path.pop(0)
if not entry.samefile(bt.__file__):
    raise RuntimeError("A different BlenderTools is loaded. Start a fresh session.")

print(bt.objects(type="MESH", limit=5, fields=["name", "uid", "data_uid"]))
print(bt.batch([
    {"tool": "mesh", "args": {"source": source, "fields": ["source", "triangles", "shared"]}}
    for source in ("ORIGINAL", "EVALUATED")
]))
```

Compare the triangle counts to see the impact of modifiers. `shared` refers to the original mesh. In Edit Mode use `source="EDIT"` for the live BMesh. Object UIDs are session-specific. Refresh them after reopening a file.

For offline help, run these commands in the repository root with regular Python. A `NO_HOST` error for a scene query means it needs Blender.

```sh
python -B -X utf8 -m BlenderTools catalog mesh
python -B -X utf8 -m BlenderTools help plan_weld
```

## Where it helps

- **Recurring scripts.** Pick fields, page through objects and compare source, edit and evaluated geometry. Use direct `bpy` when you need lower-level control.
- **MCP workflows.** A bridge such as [MCP for Blender](https://github.com/ahujasid/mcp-for-blender) connects your assistant to Blender. BlenderTools gives it reusable checks and per-step results. In a [local benchmark](PHASE_TEN_DELIVERY.md#交互往返), three requests took 758.5 ms in total at the median. One batch took 254 ms, with a larger response. A hand-written single request took 256 ms. The benefit came from fewer round trips.
- **Asset delivery.** For workflows that go beyond [pre-export FBX checks](https://github.com/HugoMontanes/Blender_Asset_Validator), use `asset_check`, `rig_check`, `animation_check`, `plan_export` and `plan_animation_export` to inspect meshes, skinning, action slots, NLA timing and export risks for FBX, glTF, GLB and USD. Check results in the target application before shipping.
- **Controlled edits.** All 37 preflights are read-only. Seven return reports only. The other 30 name the execution and recovery tools in `bt.help(...)`. See the [workflow table](MAINTENANCE_01.md). A successful call can still report a blocked plan or a failed quality check. Batch calls only accept queries and preflights.

Back up your file and test edits on a disposable copy. Even a preview can mark a file dirty. A retained `model` edit uses `data.recovery` as the `token` for `restore_model`. Other operations may require a complete receipt. Keep the same process and module loaded. Check conflicts and actual state before retrying a timed-out operation.

[Testing guide](../tests/README.md) · [Validation scope](PROJECT_ACCEPTANCE.md) · [Report an issue](https://github.com/waige1234/BlenderTools/issues). Include your Blender version, OS, mode, expected outcome and a minimal example without private assets or credentials.

## License

[GNU GPL version 3 or any later version](../LICENSE) (`GPL-3.0-or-later`). Independent community project, unaffiliated with the Blender Foundation.
