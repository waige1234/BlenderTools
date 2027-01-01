"""动态遮罩接收端定点权重、同机滚转和焦距跳变。"""

from math import radians
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_atlas_cuts as base

setup = base.setup
position = base.position
offset = base.offset
material_state = base.material_state
change = None


def activate(scene, cfg, params, label, step):
    base.activate(scene, cfg, params, label, step)
    if change and step:
        if change == "ROTATION":
            scene.camera.rotation_euler.z += radians(35)
        else:
            scene.camera.data.lens *= .75


def guarded(profiles, step, devices):
    options = base.guarded(profiles, step, devices)
    motion = options["history_motion"]
    motion["zoom_ratio"] = 1.2
    if step % 3:
        motion["previous_scale"] = scale
    return dict(options, receiver_kernel={"HARDWARE": "FIXED8_XY"}, receiver_margin=.002,
                receiver_bands={"HARDWARE": {"BASELINE": .02, "HISTORY": .003}})


def verify(receiver, scene, label, step):
    global scale
    data = receiver["data"]
    scale = data["projection_scale"]
    if change and step:
        receiver["camera"] = scene.camera.session_uid
        if (data["motion_causes"] != [change] or data["motion_status"] != "JUMP"
                or any(data["history_states"][k] != "RESET" or data["receivers"][k]["method"] != "BASELINE"
                       for k in ("HARDWARE", "WARP"))):
            raise RuntimeError("镜头变换未重置历史")
    else:
        base.verify(receiver, scene, label, step)


def optics(test, root, scene, cfg, maps):
    global change
    cam = cfg[0]
    initial = tuple(cam.rotation_euler), cam.data.lens
    spec = next(c for c in test.CASES if c[0] == "back")
    result = {}
    for kind in ("ROTATION", "ZOOM"):
        try:
            (root/kind).mkdir()
            change = kind
            result[kind] = [test.measure(root/kind, scene, cfg, 48, spec, maps, i) for i in range(2)]
        finally:
            cam.rotation_euler, cam.data.lens = initial
            change = None
            test.bpy.context.view_layer.update()
        test.check(initial == (tuple(cam.rotation_euler), cam.data.lens), "optics restore")
    return result


if __name__ == "__main__":
    from blender_atlas_strata import main

    main(__file__, stack=sys.modules[__name__])
