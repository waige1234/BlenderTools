"""在独立工厂进程实测片段导出、隔离复读和回执恢复。仅由专用运行器调用。"""

import json
from pathlib import Path

import bpy
import BlenderTools as bt
from blender_phase_one import check, success
import blender_dependencies as sample
from tools import run_dependency_test as files
from tools.run_exchange_test import _stage, _SUFFIX


CLIPS = [dict(name="First", start=1, end=9), dict(name="Return", start=11, end=19)]


def _error(out, expected):
    check(not out["ok"] and out["error"]["code"] == expected, out.get("error", "unexpected success"))
    return expected


def _read_clip(fmt, root, name):
    clip = next(c for c in CLIPS if c["name"] == name)
    folder = root.parent/"output"/name
    check(root.name == "read-"+name and not (root.parent/"BT_Color.png").exists(), "source image present")
    before = json.loads((root/"expected.json").read_text(encoding="utf8"))
    check(before == files.manifest(folder, fmt), "import identity")
    info = files.inspect(folder, fmt, start=clip["start"], end=clip["end"])
    from BlenderTools._clip_exchange import _receiver
    options = _receiver(bpy, fmt)["options"]
    imported = sample.stage("import", fmt, folder/("sample"+_SUFFIX[fmt]), "REFERENCE", import_options=options)
    check(imported["files"] == before == files.manifest(folder, fmt), "import changed assets")
    snap = imported["snapshot"]
    snap["samples"] = [v for v in snap["samples"] if clip["start"] <= v["frame"] <= clip["end"]]
    return dict(imported, file=info, clip=name)


def _guards(params, plan, scene, rig, root):
    stale = root/"stale"
    old = scene.frame_current, scene.frame_subframe
    scene.frame_set(5)
    try:
        _error(bt.export_clips(plan=plan, output=str(stale)), "STALE_PLAN")
    finally:
        scene.frame_set(old[0], subframe=old[1])
    check(not stale.exists(), "stale output")
    _error(bt.export_clips(plan=plan, output=str(root)), "OUTPUT_EXISTS")
    strip = rig.animation_data.nla_tracks[0].strips[0]
    strip.mute = True
    try:
        muted = success(bt.plan_clip_exchange(**params))
        check("CLIP_DISABLED" in muted["blockers"], muted["blockers"])
    finally:
        strip.mute = False
        scene.frame_set(old[0], subframe=old[1])
    check(plan == success(bt.plan_clip_exchange(**params)), "guards changed source")
    return dict(stale=True, existing=True, disabled=muted["blockers"])


def _exercise(fmt, root):
    from BlenderTools import _clip_exchange as api
    source = root/"BT_Color.png"
    output = root/"output"
    settings = files.parameters(fmt, "AXES")
    with source.open("xb") as f:
        f.write(files.png())
    image_id = files.identity(source)
    rig, mesh, _ = sample.setup(source, settings["scale"])
    scene = bpy.context.scene
    scene.frame_set(4, subframe=.25)
    initial = sample.measure(fmt, rig, mesh)
    sample.motion_check(initial)
    params = dict(settings["plan"], clips=CLIPS)
    del params["root_bone"]
    plan = success(bt.plan_clip_exchange(**params))
    check(not plan["blockers"] and plan["guard"], ("blocked", plan["blockers"]))
    check([c["kind"] for c in plan["clips"]] == ["ACTIVE", "NLA"] and
          [c["action_range"] for c in plan["clips"]] == [[1, 9], [1., 9.]], plan["clips"])
    check(plan["clips"][0]["action"] != plan["clips"][1]["action"], "distinct actions")
    guards = _guards(params, plan, scene, rig, root)

    # 默认预演也实际写文件，完成后要求全包与源都恢复。
    preview = root/"preview"
    dry = success(bt.export_clips(plan=plan, output=str(preview), timeout=120))
    check(not dry["kept"] and dry["cleanup"]["restored"] and not preview.exists()
          and success(bt.plan_clip_exchange(**params)) == plan, "preview restoration")
    guards["preview"] = dry["cleanup"]

    # 第二个算子派发前中断。此时第一个目录已经封存，第二个为空。
    dispatch = api._dispatch
    attempts = []

    def interrupt(bpy, current, path):
        attempts.append(path.parent.name)
        if len(attempts) == 2:
            raise api.QueryError("TEST_INTERRUPT", "片段间中断")
        return dispatch(bpy, current, path)
    aborted = root/"interrupted"
    api._dispatch = interrupt
    try:
        _error(bt.export_clips(plan=plan, output=str(aborted), keep=True, timeout=120), "TEST_INTERRUPT")
    finally:
        api._dispatch = dispatch
    check(attempts == ["First", "Return"] and not aborted.exists() and
          success(bt.plan_clip_exchange(**params)) == plan, "interrupted exchange not restored")
    guards["interrupted"] = True

    result = success(bt.export_clips(plan=json.loads(json.dumps(plan)), output=str(output),
                                     keep=True, timeout=120))
    receipt = result["receipt"]
    check(result["source_restored"] and result["kept"] and
          sample.measure(fmt, rig, mesh) == initial and success(bt.plan_clip_exchange(**params)) == plan,
          "export source changed")
    check(files.identity(source) == image_id and source.read_bytes() == files.png(), "texture changed")
    inputs = []
    for c in CLIPS:
        name = c["name"]
        manifest = files.manifest(output/name, fmt)
        check(manifest == {path.split("/", 1)[1]: item for path, item in receipt["files"].items()
                           if path.startswith(name+"/")}, "manifest mismatch")
        info = files.inspect(output/name, fmt, start=c["start"], end=c["end"])
        check(info["animations"] == 1 and info["morph"] == 1, "clip count")
        inputs.append((name, manifest))
    # 验证外部变更拒绝整包清理，再按测试台身份清理本次添加的对照。
    marker = output/"Return"/"sentinel.txt"
    with marker.open("xb") as f:
        f.write(b"ownership control")
    sentinel = files.identity(marker)
    _error(bt.restore_exchange(receipt=receipt), "BUNDLE_CONFLICT")
    check(files.identity(marker) == sentinel and files.manifest(output/"First", fmt) == inputs[0][1],
          "partial cleanup")
    marker.unlink()
    guards["conflict"] = True
    source.unlink()
    # 每一片都在全新的进程和配置中读取，不共用其他片段的动作、图像或文件状态。
    reads = []
    try:
        for name, manifest in inputs:
            reader = root/("read-"+name)
            reader.mkdir()
            (reader/"assets").mkdir()
            files._write(reader/"expected.json", manifest)
            data, ms = _stage(Path(bpy.app.binary_path), reader, "import", fmt, 1, 180, variant="CLIP_"+name)
            check(data["build"] == bpy.app.build_hash.decode() and data["clip"] == name, "wrong import")
            reads.append(dict(name=name, pid=data["pid"], elapsed_ms=ms))
    finally:
        clean = success(bt.restore_exchange(receipt=json.loads(json.dumps(receipt)), timeout=120))
    check(not output.exists() and sorted(clean["removed"]) == sorted(receipt["files"]), "recovery failed")
    _error(bt.restore_exchange(receipt=receipt), "INVALID_RECEIPT")
    guards["replay"] = True
    return dict(plan=plan, before=initial, source=image_id, restored=True, readers=reads,
                cleanup=clean, files=receipt["files"], guards=guards)


def stage(mode, fmt, path, variant):
    root = path.parent.parent
    if mode == "export" and variant == "CLIPS":
        return _exercise(fmt, root)
    check(mode == "import" and variant in ("CLIP_First", "CLIP_Return"), "unexpected clip operation")
    return _read_clip(fmt, root, variant[5:])
