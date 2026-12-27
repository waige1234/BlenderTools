"""合成 FBX 台架。由本机官方 run_script 分次执行，每次只做一个阶段。"""

import hashlib
import os

import csc
import CascadeurTools as ct


def context():
    return dict(pid=os.getpid(), tabs=ct.Scene.list_scenes(), info=ct.Scene.info(),
                selection=ct.Scene.selection(), play=ct.Timeline.playback(),
                timeline=ct.Timeline.info(), jobs=ct.Jobs.active(), workflow=ct.Workflow.active())


def state(view):
    return dict(info=ct.Scene.info(view), objects=ct.Scene.objects(scene=view),
                timeline=ct.Timeline.info(view), layers=ct.Timeline.layers(view),
                assets=ct.Scene.assets(scene=view), joints=ct.Skeleton.joints(scene=view))


def capture(view):
    sample = state(view)
    frames = sample["timeline"]["frame_count"]
    if not 1 <= frames <= 40 or sample["objects"]["total"] > 4:
        raise ValueError("Unexpected scene size")
    # Scene.assets 提供面角总数。实际拓扑与权重取自随附 API 的 Mesh 和 MeshDependency。
    assets = view.domain_scene().assets_manager()
    mesh, = [assets.at(i) for i in assets.all_ids() if isinstance(assets.at(i), csc.domain.assets.Mesh)]
    dep, = [assets.at(i) for i in assets.all_ids() if isinstance(assets.at(i), csc.domain.assets.MeshDependency)]
    if mesh.vertices_in_polygon() != 3 or mesh.vertices_count() != 12:
        raise ValueError("Expected four triangles")
    indices = [int(v.position_index) for v in mesh.vertices()]
    faces = [indices[i:i+3] for i in range(0, len(indices), 3)]
    obj, = [o for o in sample["objects"]["items"] if o["type"] == "Mesh Object"]
    tracks, points = None, []
    if sample["joints"]["total"]:
        tracks = ct.Sampling.capture(space="global", scene=view)
        points = [ct.Scene.mesh_points(obj["id"], f, limit=32, scene=view)["points"] for f in range(frames)]
    return dict(temp=sample, transform=ct.Pose.get_transform(obj["id"], scene=view),
                links=ct.Skeleton.info(obj["id"], scene=view), faces=faces,
                weights=[[[int(w.index), float(w.weight)] for w in row] for row in dep.vertices_weights()],
                raw=[p[:3].tolist() for p in mesh.positions()], points=points, tracks=tracks, context=context())


def receive(stage, pid, *, base=None, blank=None, expected=None, path=None, sha=None, case=None):
    now = context()
    if now["pid"] != pid or now["jobs"] or now["workflow"] or now["play"]["playing"]:
        raise ValueError("Wrong or busy host")
    manager = csc.app.get_application().get_scene_manager()
    scenes = list(manager.scenes())
    if stage == "inspect":
        if len(scenes) != 1 or now["info"]["path"] or now["info"]["object_count"] or now["play"]["fps"] != 30:
            raise ValueError("Expected a single empty unsaved tab at 30 fps")
        return dict(context=now, anchor=state(scenes[0]))
    anchor = scenes[0]
    if state(anchor) != base["anchor"]:
        raise ValueError("Original tab changed")
    if stage == "new":
        if now != base["context"]:
            raise ValueError("Workspace changed")
        ct.Scene.new(activate=True)
        return state(manager.current_scene())
    if len(scenes) != 2 or now["tabs"][1]["path"]:
        raise ValueError("Unexpected tab")
    view = scenes[1]
    if stage == "close":
        if manager.current_scene() != anchor or state(view) != expected:
            raise ValueError("Cannot confirm parked tab")
        return ct.Scene.close(view, discard=True)
    if manager.current_scene() != view:
        raise ValueError("Temporary tab lost focus")
    if stage == "import":
        if blank != state(view) or blank["objects"]["total"] or blank["assets"]["total"]:
            raise ValueError("Expected owned blank tab")
        with open(path, "rb") as stream:
            if hashlib.sha256(stream.read()).hexdigest() != sha:
                raise ValueError("FBX changed")
        if case == "gauge":
            return ct.FBX.import_model(path, scene=view)
        takes = ct.FBX.takes(path, scene=view)
        if len(takes) != 1:
            raise ValueError("Expected one take")
        return dict(receipt=ct.FBX.import_scene(path, take=0, set_offset=True, scene=view), takes=takes)
    if stage == "read":
        data = capture(view)
        names = {"BT_Gauge"} if case == "gauge" else {"BT_Rig", "BT_Skin", "Root", "Tip"}
        if [x["id"] for x in data["temp"]["layers"]] != [x["id"] for x in blank["layers"]]:
            raise ValueError("Temporary layer identity changed")
        if {o["name"] for o in data["temp"]["objects"]["items"]} != names:
            raise ValueError("Unexpected imported objects")
        return data
    if stage == "park" and state(view) == expected:
        return ct.Scene.activate(anchor)
    raise ValueError("Unknown stage or changed temporary tab")
