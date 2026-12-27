"""在独立 UE 5.8 编辑器进程执行。只读本次生成的 FBX，仅在首次导入时保存新包。"""

import hashlib
import json
import os
from pathlib import Path
import sys
import traceback

import unreal as u


def check(value, message):
    if not value:
        raise RuntimeError(str(message))


def save(path, data):
    with path.open("x", encoding="utf8") as f:
        json.dump(data, f, allow_nan=False)


def options(fbx, hz):
    mode = u.FBXImportType.FBXIT_SKELETAL_MESH if hz else u.FBXImportType.FBXIT_STATIC_MESH
    opt = fbx._set(u.FbxImportUI(), automated_import_should_detect_type=False, import_mesh=True,
                   import_as_skeletal=bool(hz), import_materials=False, import_textures=False,
                   import_animations=bool(hz), create_physics_asset=False,
                   mesh_type_to_import=mode, original_import_type=mode)
    common = dict(convert_scene=True, convert_scene_unit=True, force_front_x_axis=False,
                  import_translation=u.Vector(0, 0, 0), import_rotation=u.Rotator(0, 0, 0),
                  import_uniform_scale=1.)
    if hz:
        fbx._set(opt.skeletal_mesh_import_data, update_skeleton_reference_pose=False,
                 import_morph_targets=False, use_t0_as_ref_pose=False, **common)
        fbx._set(opt.anim_sequence_import_data,
                 animation_length=u.FBXAnimationLengthImportType.FBXALIT_EXPORTED_TIME,
                 use_default_sample_rate=False, custom_sample_rate=hz, snap_to_closest_frame_boundary=False,
                 preserve_local_transform=True, import_bone_tracks=True, import_custom_attribute=False,
                 add_curve_metadata_to_skeleton=False, **common)
    else:
        fbx._set(opt.static_mesh_import_data, combine_meshes=True, auto_generate_collision=False, **common)
    return opt


def static_read(mesh):
    points, indices, *_ = u.ProceduralMeshLibrary.get_section_from_static_mesh(mesh, 0, 0)
    check(len(indices) == 12, "expected four triangles")
    return dict(points=[[v.x, v.y, v.z] for v in points], indices=list(indices))


def read_actor(ut, mesh, clip):
    rig = ut.skeleton(mesh.get_path_name())
    source = ut.capture_clip(clip.get_path_name(), space="component")
    check(source["rig"]["skeleton"] == rig["skeleton"], "skeleton mismatch")
    return dict(rig=rig, source=source, ready=u.SoleReviewLibrary.review_compressed_ready(clip))


def run(config):
    sys.path.insert(0, config["ut"])
    import UnrealTools as ut
    from UnrealTools import fbx
    from editor_toolset.toolsets.asset import import_asset

    project, folder, out = (Path(config[k]).resolve(strict=True) for k in ("project", "folder", "out"))
    phase = config["phase"]
    check(project.name == "BTExchange.uproject" and phase in ("import", "cold"), "test project")
    check(Path(ut.__file__).resolve().parents[1] == Path(config["ut"]), "unexpected UnrealTools")
    check(u.SystemLibrary.get_engine_version().startswith("5.8.4-"), "engine version")
    fbx._context(u, project)
    check(not fbx._dirty(u), "dirty packages")
    content = project.parent/"Content"
    if phase != "cold":
        check(not (content/"BTExchange").exists() and not any(p.is_file() or p.is_symlink()
              for p in content.rglob("*")), "expected unused destination and no content files")
    baseline = dict(pid=os.getpid(), engine=u.SystemLibrary.get_engine_version(), project=str(project),
                    world=u.get_editor_subsystem(u.UnrealEditorSubsystem).get_editor_world().get_path_name(),
                    phase=phase, tools=ut.__file__)
    save(out/"start.json", baseline)
    cases = json.loads((folder/"export.json").read_bytes())["cases"]
    results = {}
    for case in config["cases"]:
        key = {"at30": "fps24", "halfAt30": "half24"}.get(case, case)
        path = folder/"assets"/(key+".fbx")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        check(digest == cases[key]["file"]["sha256"] == config["digests"][key], "FBX changed")
        dest = "/Game/BTExchange/"+case
        grid = cases[key]["sampling"]
        hz = 30 if case != key else int(grid["sample_hz"] or 0)
        if phase != "cold":
            check(not u.EditorAssetLibrary.does_directory_exist(dest), "occupied destination")
            imported = import_asset(dest, "BT_"+case, str(path), factory=u.FbxFactory(), options=options(fbx, hz))
            check(imported and all(x and x.get_path_name().startswith(dest+"/") for x in imported), "scope")
        paths = list(u.EditorAssetLibrary.list_assets(dest, recursive=True, include_folder=False))
        assets = [u.load_asset(p) for p in paths]
        names = {x.get_class().get_name(): x.get_path_name() for x in assets}
        save(out/(case+"-objects.json"), names)
        wanted = {"SkeletalMesh", "Skeleton", "AnimSequence"} if hz else {"StaticMesh"}
        check(set(names) == wanted and len(assets) == len(wanted), names)
        check(all(p.startswith(dest+"/") for p in names.values()), names)
        if phase == "import":
            for typ in ("Skeleton", "SkeletalMesh", "AnimSequence", "StaticMesh"):
                if typ in names:
                    check(u.EditorAssetLibrary.save_loaded_asset(u.load_asset(names[typ]), False), typ)
        if hz:
            mesh = u.load_asset(names["SkeletalMesh"])
            clip = u.load_asset(names["AnimSequence"])
            result = read_actor(ut, mesh, clip)
            save(out/(case+"-pose.json"), result)
            if phase == "cold":
                sys.path.insert(0, str(Path(__file__).resolve().parent))
                from unreal_playback import playback
                times = [(i/10)/grid["fps"] for i in range(81)]
                result.update(playback(mesh, clip, result, times))
        else:
            result = static_read(assets[0])
        result.update(names=names, sha256=digest, hz=hz)
        save(out/(case+".json"), result)
        results[case] = result
    check(not fbx._dirty(u), "residual dirty packages")
    save(out/"done.json", dict(baseline, cases=list(results)))


if __name__ == "__main__":
    params = json.loads(os.environ["BT_UE_CASE"])
    try:
        run(params)
    except Exception:
        save(Path(params["out"])/"error.json", traceback.format_exc())
        raise
