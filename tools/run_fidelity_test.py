"""复核两段交换文件、三种接收时钟及校正前后的绝对秒读数。"""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

if __package__:
    from .run_variant_exchange_test import _plan, cut, measure, variants
    from .run_dependency_test import _write, png
    from .run_exchange_test import _helper, _stage, _SUFFIX, require
else:
    from run_variant_exchange_test import _plan, cut, measure, variants
    from run_dependency_test import _write, png
    from run_exchange_test import _helper, _stage, _SUFFIX, require


_TIMING = _helper("exchange_clip_timing")
_CLOCKS = {"24": (24, 1.), "match": variants.rate("COMBINED"), "60": (60, 1.)}
_SAMPLES = {"raw": 1, "dense": 4}


def _digest(data):
    return sha256(json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def _files(source, name):
    return {k.split("/", 1)[1]: v for k, v in source["files"].items() if k.startswith(name+"/")}


def _prepared(folder, src):
    require(src["ok"] and src["mode"] == "export" and src["case"] == "COMBINED" and src["restored"]
            and src["format"] in _SUFFIX and src["build"]
            and src["source"]["sha256"] == sha256(png()).hexdigest(), "源样例或恢复不符")
    out = src["outputs"]
    require(out.keys() == _SAMPLES.keys(), "需要原方案和四倍采样两组")
    raw, dense = out["raw"]["plan"], out["dense"]["plan"]
    _plan(dict(src, plan=raw))
    require(not raw.get("subdivisions") and dense["subdivisions"] == 4 and not dense["blockers"]
            and dense["format"] == src["format"] and dense["guard"] == raw["guard"]
            and dense["review"] == raw["review"] and dense["receiver"] == raw["receiver"] and len(dense["clips"]) == 2
            and out["dense"]["handoffs"].keys() == {"First", "Return"}
            and "CLIP_KEYS_OFF_GRID" not in dense["warnings"], "加密预检不符")
    for name in (*_SAMPLES, "BT_Color.png"):
        path = folder/name
        require(not path.exists() and not path.is_symlink(), "样本文件未清理")
    removed = []
    for profile, output in out.items():
        require(output["cleanup"]["restored"] and sorted(output["files"]) == output["cleanup"]["removed"]
                and all(k.startswith(("First/", "Return/")) and v["size"] > 0 and len(v["sha256"]) == 64
                        for k, v in output["files"].items()), "片段文件清单或恢复不符")
        removed.extend(profile+"/"+k for k in output["cleanup"]["removed"])
    for a, b in zip(raw["clips"], dense["clips"], strict=True):
        start, end = a["scene_range"]
        require(all(a[k] == b[k] for k in ("name", "kind", "action", "slot", "scene_range", "action_range"))
                and b["file_range"] == [start*4, end*4] and b["sample_count"] == 33
                and all(b["off_grid"][channel]["count"] == 0 for channel in ("pose", "shape")), "片段来源或采样不符")
        name = a["name"]
        handoff = out["dense"]["handoffs"][name]
        meta = handoff["meta"]
        files = {k: v["sha256"] for k, v in _files(out["dense"], name).items()}
        require(handoff["digest"] == _digest(meta) and files and files == meta["files"]
                and (meta["name"], meta["format"], meta["start"], meta["end"], meta["subdivisions"])
                == (name, src["format"], start, end, 4)
                and all(meta[k] == dense["review"][k] for k in ("fps", "fps_base"))
                and all(meta[k] == v for k, v in dense["reference"].items()), "片段交接记录不符")
    return {c["name"]: c["scene_range"] for c in raw["clips"]}, sorted(removed)


def _timing(info, fmt, start, end, fps, n):
    require(info["container"] == fmt and info["animations"] == info["morph"] == 1, "文件动画或形态缺失")
    channels = [(c["target"], c["path"], c["seconds"]) for c in info["channels"]]
    require(_TIMING._report(info, channels, start*n, end*n, fps*n) == info, "文件秒数或采样报告不符")
    return dict(first_frame=info["first_frame"]/n, last_frame=info["last_frame"]/n,
                max_error_frames=info["max_error_frames"]/n, issues=info["issues"], unverified=info["unverified"])


def _bindings(report, owner):
    items = report["items"]
    active = [i for i in items if i["kind"] == "ACTIVE"]
    strips = [i for i in items if i["kind"] == "NLA"]
    require(not report["truncated"] and len(items) == report["total"] == 1+len(strips)
            and len(active) == report["active_total"] == 1 and all(i["owner_kind"] == owner for i in items)
            and len(strips) == report["nla_total"] == report["disabled_total"]
            and report["action_total"] == len({i["action"]["uid"] for i in items})
            and all(i["disabled"] and i["track_mute"] and not i["track_solo"] and not i["other_solo"]
                    for i in strips), "活动绑定不完整或 NLA 未静音")
    return active[0], strips


def _active_view(data):
    """导入器可能把原活动动作留在静音轨。先核验原件与副本，再单独测量活动槽。"""
    initial, view = data["initial"], data["corrected"].copy()
    timing = data["plan"]["timing"]
    originals, copies = {}, {}
    roll = data.get("roll") if data.get("case") == "M2_60" else None
    stashed = []
    if roll:
        require(data["format"] == "GLB" and roll["points"] == 65*9 and roll["radians"] == .61
                and 0 <= roll["max_m"] < 1e-6 and roll["original_users"] == 4,
                "混轴样本的引用范围或换基前后世界几何不符")
    for key, owner in (("rig_clips", "OBJECT"), ("mesh_clips", "SHAPE_KEYS")):
        old, strips = _bindings(initial[key], owner)
        active, kept = _bindings(view[key], owner)
        src, dst = old["action"], active["action"]
        uid = src["uid"]
        expected = src
        if roll:
            # 换基只写两个活动槽的共同副本。静音轨必须仍指向同一个独立的导入原件。
            require(len(strips) == 1 and old["slot"]["handle"] == roll["slots"][len(stashed)],
                    "换基样本的静音轨或绑定槽不符")
            expected = strips[0]["action"]
            stashed.append(expected)
        require(strips == kept and all(s["action"] == expected and s["slot"] == old["slot"]
                                       and s["owner"] == old["owner"] for s in strips), "静音 NLA 原件不符")
        require(old["owner"] == active["owner"] and old["slot"] == active["slot"]
                and any(o["owner_uid"] == old["owner"]["uid"] and o["action_uid"] == uid
                        and o["slot_handle"] == old["slot"]["handle"] for o in timing["owners"])
                and originals.setdefault(uid, src) == src and copies.setdefault(uid, dst) == dst, "活动槽或副本不符")
        view[key] = dict(view[key], items=[active], action_total=1, slot_total=1, total=1, nla_total=0, disabled_total=0)
    copy_ids = {a["uid"] for a in copies.values()}
    src_names = {a["name"] for a in originals.values()}
    dst_names = {a["name"] for a in copies.values()}
    if roll:
        require(len(originals) == 1 and len(stashed) == 2 and stashed[0] == stashed[1]
                and stashed[0]["uid"] not in originals.keys() | copy_ids and stashed[0]["name"] not in src_names,
                "换基活动动作、静音原件及校时动作须独立")
        src_names.add(stashed[0]["name"])
    require(len(copy_ids) == len(originals) == timing["actions"] == len(dst_names)
            and copy_ids.isdisjoint(originals) and src_names.isdisjoint(dst_names)
            and set(initial["actions"]) == src_names and set(view["actions"]) == src_names | dst_names,
            "动作副本身份或清单不符")
    return view


def _reader(folder, src, reader, output, fps):
    name, clock, profile = reader["name"], reader["clock"], reader["profile"]
    fmt = src["format"]
    folder_in = folder/("read-"+profile+"-"+name+"-"+clock)
    data = json.loads((folder_in/"import.json").read_bytes())
    require(data["ok"] and data["mode"] == "import" and data["build"] == src["build"]
            and (data["name"], data["profile"], data["clock"], data["format"]) == (name, profile, clock, fmt)
            and data["pid"] == reader["pid"] and data["pid"] != src["pid"], "复读身份异常")
    manifest = _files(output, name)
    inputs = json.loads((folder_in/"expected.json").read_bytes())
    require("sample"+_SUFFIX[fmt] in manifest and manifest == data["files"] == inputs["files"]
            and inputs["handoff"] == output.get("handoffs", {}).get(name)
            and tuple(data["import_rate"]) == _CLOCKS[clock] and inputs["fps"] == fps
            and output["plan"]["receiver"]["options"] == inputs["options"] == data["options"], "复读输入不符")
    return data


def _corrected(data, source, output, name, clock, start, end, *, subdivisions=4, compare=None):
    plan = data["plan"]
    request = plan["request"]
    fps, base = _CLOCKS[clock] if isinstance(clock, str) else clock
    checks = ("stale", "conflict", "preview", "replay", "direction")
    require(data["restored"] and all(data["guards"][key] for key in checks),
            "接收端保护或恢复失败")
    require(plan["policy"] == "CONFORM_CLIP" and plan["guard"] and not plan.get("blockers")
            and plan["files"] == _digest(data["files"]) and plan["background"]
            and request["handoff"] == output["handoffs"][name] and request["fps"] == fps
            and abs(request["fps_base"]-base) < 1e-7 and plan["timing"]["count"] == (end-start)*subdivisions+1
            and abs(plan["timing"]["target_rate"]-fps/base) < 2e-5
            and plan["timing"]["source_range"] == [start, end], "接收方案或时钟错误")
    metrics = (compare or measure)(source, _active_view(data), start, end)
    require(abs(metrics["received_fps"]-fps/base) < 2e-5 and metrics["time_max"] < 1e-7,
            "接收端最终速率或秒数配对错误")
    return metrics


def verify(folder, src):
    """重算文件网格和场景误差。保留 FPS 提示，保真判定允许接收速率与源不同。"""
    spans, removed = _prepared(folder, src)
    fmt = src["format"]
    fps = src["outputs"]["raw"]["plan"]["review"]["fps_effective"]
    expected = {(name, clock, p) for name in spans for clock in _CLOCKS for p in _SAMPLES}
    require(len(src["readers"]) == len(expected) and
            {(r["name"], r["clock"], r["profile"]) for r in src["readers"]} == expected, "接收对照不完整")
    pids, validation, timing, files = [src["pid"]], {}, {}, {}
    faithful = True
    for reader in src["readers"]:
        name, clock, profile = reader["name"], reader["clock"], reader["profile"]
        start, end = spans[name]
        output = src["outputs"][profile]
        source = cut(src["before"], start, end)
        data = _reader(folder, src, reader, output, fps)
        pids.append(data["pid"])
        info = data["timing"]
        require(files.setdefault((name, profile), info) == info, "同文件的时间读数不一致")
        times = _timing(info, fmt, start, end, fps, _SAMPLES[profile])
        timing.setdefault(name, {})[profile] = times
        row = dict(initial=measure(source, data["initial"], start, end))
        require(row["initial"]["time_max"] < 1e-7, "初始秒数配对错误")
        if profile == "dense":
            row["corrected"] = _corrected(data, source, output, name, clock, start, end)
            if times["issues"] or set(row["corrected"]["issues"])-{"FPS"}:
                faithful = False
        validation.setdefault(name, {}).setdefault(clock, {})[profile] = row
    return dict(format=fmt, case=src["case"], build=src["build"], processes=pids, faithful=faithful,
                validation=validation, timing=timing, removed=removed)


def run(blender, output, fmt, *, timeout=1200):
    if fmt not in _SUFFIX or type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("格式或超时无效")
    exe = blender.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=False)
    root = output.resolve(strict=True)
    (root/"assets").mkdir()
    started = datetime.now(timezone.utc).isoformat()
    _write(root/"start.json", dict(utc=started, fmt=fmt, case="COMBINED"))
    src, ms = _stage(exe, root, "export", fmt, 1, timeout, variant="FIDELITY:ALL")
    _write(root/"elapsed.json", dict(ms=ms))
    result = dict(verify(root, src), started_utc=started, elapsed_ms=ms)
    _write(root/"receipt.json", result)
    return result


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--format", choices=_SUFFIX, required=True)
    args = parser.parse_args()
    receipt = run(args.blender, args.output, args.format)
    print(json.dumps(dict(format=args.format, faithful=receipt["faithful"], timing=receipt["timing"],
                          issues={name: {clock: runs["dense"]["corrected"]["issues"]
                                        for clock, runs in clocks.items()}
                                  for name, clocks in receipt["validation"].items()})))
