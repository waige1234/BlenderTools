"""双层动画首帧、镜头重置和同机跳切。只在工厂后台使用。"""

from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_atlas_dynamic as scene_test

setup = scene_test.setup
position = scene_test.position
activate = scene_test.activate
material_state = scene_test.material_state


def offset(label, step):
    from tools.probe_atlas_stack import shift_at
    return shift_at(label, step)


def guarded(profiles, step, devices):
    options = scene_test.options(profiles, step)
    motion = dict(distance=.08, degrees=25.)
    if step % 3:
        motion["previous"] = pose
    return dict(options, history_motion=motion, receiver_margin=.02,
                receiver_baseline={name: spec["baseline"] for name, spec in devices.items()})


def verify(receiver, scene, label, step):
    global pose
    data = receiver["data"]
    pose = data["camera_pose"]
    scene_test.context = data["history_context"]
    receiver["camera"] = scene.camera.session_uid
    jump = label == "forward" and step % 3 == 1
    reset = jump or label == "wide" and step % 3 == 1
    state = "JUMP" if jump else "TRACK" if step % 3 else "NO_PREVIOUS"
    if data["motion_status"] != state:
        raise RuntimeError((data["motion_status"], label, step))
    for name in ("WARP", "HARDWARE"):
        method = "BASELINE" if reset or not step % 3 else "HISTORY"
        if data["receivers"][name]["method"] != method:
            raise RuntimeError("选层来源异常")


if __name__ == "__main__":
    from blender_atlas_strata import main

    main(__file__, stack=sys.modules[__name__])
