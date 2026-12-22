"""独立工厂进程，分片测量骨架、帧率与键间峰值。"""

import json
from pathlib import Path

import bpy
import BlenderTools as bt
from blender_phase_one import check, success
from blender_clip_exchange import CLIPS
import blender_clip_variants as variants
import blender_dependencies as sample
from tools import run_dependency_test as files
from tools.run_exchange_test import _stage, _SUFFIX
from exchange_clip_timing import inspect_timing


def _times(start, end):
    return [start+i/4 for i in range(4*(end-start)+1)]


def _read(fmt, root, case, name, clock):
    clip, = [c for c in CLIPS if c["name"] == name]
    check(clock == "match" or clock == "default" and case == "RATE", "reader clock")
    check(root.name == "read-"+name+"-"+clock, "reader directory")
    folder = root.parent/"output"/name
    source = root.parent/"BT_Color.png"
    expected = json.loads((root/"expected.json").read_text(encoding="utf8"))
    check(not source.exists() and not source.is_symlink() and
          files.manifest(folder, fmt) == expected["files"], "reader inputs")
    start, end = clip["start"], clip["end"]
    fps = expected["fps"]
    timing = inspect_timing(folder, fmt, start, end, fps)
    rate = variants.rate(case) if clock == "match" else (24, 1.)

    def readback(fmt, rig, mesh):
        render = bpy.context.scene.render
        ratio = (render.fps/render.fps_base)/fps
        times = _times(start, end)
        data = sample.measure(fmt, rig, mesh, times=times, all_bones=True)
        # 另按原绝对秒复读。两组读数保留场景帧号和实际取样帧号，禁止事后拟合偏移。
        if abs(ratio-1) > 1e-10:
            other = sample.measure(fmt, rig, mesh, times=[f*ratio for f in times], all_bones=True)
            data["seconds"] = other["snapshot"]
            for t, row in zip(times, data["seconds"]["samples"], strict=True):
                row["frame"], row["received_frame"] = t, row["frame"]
        return data

    data = sample.stage("import", fmt, folder/("sample"+_SUFFIX[fmt]), "REFERENCE",
                        import_rate=rate, readback=readback, import_options=expected["options"])
    check(data["files"] == expected["files"] == files.manifest(folder, fmt), "reader changed assets")
    return dict(data, case=case, clip=name, clock=clock, import_rate=rate, timing=timing)


def _exercise(fmt, root, case, source):
    rig, mesh = variants.setup(source, case)
    scene = bpy.context.scene
    scene.frame_set(4, subframe=.25)

    def measure():
        return sample.measure(fmt, rig, mesh, times=_times(1, 19), all_bones=True)

    before = measure()
    variants.validate_source(case, before["snapshot"])
    params = dict(files.parameters(fmt, "AXES")["plan"], clips=CLIPS)
    del params["root_bone"]
    plan = success(bt.plan_clip_exchange(**params))
    check(not plan["blockers"] and plan["guard"], ("preflight", plan["blockers"]))
    output = root/"output"
    image_id = files.identity(source)
    result = success(bt.export_clips(plan=plan, output=str(output), keep=True, timeout=120))
    receipt = result["receipt"]
    readers = []
    try:
        check(result["source_restored"] and measure() == before and success(bt.plan_clip_exchange(**params)) == plan,
              "source changed")
        check(files.identity(source) == image_id and source.read_bytes() == files.png(), "texture changed")
        source.unlink()
        clocks = ("match", "default") if case == "RATE" else ("match",)
        for c in CLIPS:
            name = c["name"]
            manifest = files.manifest(output/name, fmt)
            check(manifest == {k.split("/", 1)[1]: v for k, v in receipt["files"].items()
                               if k.startswith(name+"/")}, "manifest mismatch")
            for clock in clocks:
                reader = root/("read-"+name+"-"+clock)
                reader.mkdir()
                (reader/"assets").mkdir()
                files._write(reader/"expected.json", dict(files=manifest, fps=plan["review"]["fps_effective"],
                                                          options=plan["receiver"]["options"]))
                data, ms = _stage(Path(bpy.app.binary_path), reader, "import", fmt, 1, 180,
                                  variant=":".join(("VARIANT", case, name, clock)))
                check(data["build"] == bpy.app.build_hash.decode() and data["clip"] == name, "wrong reader")
                readers.append(dict(name=name, clock=clock, pid=data["pid"], elapsed_ms=ms))
    finally:
        clean = success(bt.restore_exchange(receipt=receipt, timeout=120))
    # 源 PNG 已按身份移除，依赖状态必然改变。独立复核回执、求值和原帧，不再请求文件预检。
    check(not output.exists() and sorted(clean["removed"]) == sorted(receipt["files"]) and
          measure()["snapshot"] == before["snapshot"] and scene.frame_current == 4 and
          scene.frame_subframe == .25, "exchange recovery")
    return dict(case=case, plan=plan, before=before, source=image_id, restored=True, readers=readers,
                cleanup=clean, files=receipt["files"])


def stage(mode, fmt, root, parts):
    case = parts[0]
    check(case in variants.CASES, "unknown case")
    if mode == "import":
        check(len(parts) == 3, "reader arguments")
        return _read(fmt, root, *parts)
    check(mode == "export" and len(parts) == 1, "export arguments")
    source = root/"BT_Color.png"
    with source.open("xb") as f:
        f.write(files.png())
    initial = files.identity(source)
    try:
        return _exercise(fmt, root, case, source)
    finally:
        if source.exists() and files.identity(source) == initial:
            source.unlink()
