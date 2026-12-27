"""在 UnrealTools 的临时预览世界读 LOD0。既读 SOURCE 姿势，又实测单节点播放。"""

import json
import math

import unreal as u
from UnrealTools import animation, capture_clip, sole_editor
from UnrealTools.transaction import _require


def packet(component, names, topology):
    root, tip = names
    raw = u.UnrealToolsReadbackLibrary.read_skinned_foot(component, root, tip, topology)
    _require(raw, "missing LOD0 data")
    result = json.loads(raw)
    _require(result["count"] == 4 and 6 <= len(result["vertices"]) <= 12, "skin topology")
    for name, key in zip(names, ("root", "tip")):
        transform = component.get_socket_transform(name, u.RelativeTransformSpace.RTS_COMPONENT)
        result[key] = animation._row(0, name, transform)
        del result[key]["frame"]
    return result


def playback(mesh, clip, data, times):
    api = u.SoleReviewLibrary
    local = capture_clip(clip.get_path_name())
    _require(local["rig"] == data["source"]["rig"] and data["ready"], "compression or rig not ready")
    _require(not clip.get_editor_property("enable_root_motion") and not clip.get_editor_property("force_root_lock")
             and clip.get_editor_property("rate_scale") == 1., "unexpected playback settings")
    names = {name.casefold(): name for name in local["rig"]["bones"]}
    pair = names["root"], names["tip"]
    _require(local["rig"]["parents"][pair[1]] == pair[0], "missing direct chain")
    _require(api.open_review(["BT"], [len(local["poses"])]), "preview unavailable")
    try:
        order = [names[str(b).casefold()] for b in api.review_mesh(mesh)]
        _require(set(order) == set(names.values()) and len(order) == len(names), "LOD0 bone order")
        source = [packet(sole_editor._place(u, api, 0, order, pose), pair, i == 0)
                  for i, pose in enumerate(local["poses"])]
        actual = []
        for index, seconds in enumerate(times):
            component = api.review_sample(clip, seconds)
            _require(component and component.get_skeletal_mesh_asset() == mesh, "clip sampling failed")
            row = packet(component, pair, index == 0)
            _require(math.isclose(component.get_position(), seconds, abs_tol=1e-6), "wrong component time")
            actual.append(dict(seconds=seconds, **row))
        _require(source[0]["faces"] == actual[0]["faces"], "preview and playback topology differ")
        return dict(order=order, posed=source, playback=actual)
    finally:
        _require(api.close_review(), "preview cleanup failed")
