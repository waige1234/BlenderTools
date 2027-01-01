"""实测接收端定点分配、滚转与焦距跳切的画面差异。"""

from math import isclose

if __package__:
    from . import review_atlas_cuts as cuts
    from .review_atlas_motion import _errors, _png, _read, require
else:
    import review_atlas_cuts as cuts
    from review_atlas_motion import _errors, _png, _read, require


shift_at = cuts.shift_at
signals = cuts.signals


def verify(item, previous):
    data = item["receiver"]["data"]
    require(data["receiver_kernel"] == {"HARDWARE": "FIXED8_XY"}
            and data["receivers"]["HARDWARE"]["kernel"] == "FIXED8_XY"
            and data["projection_scale"] > 0, "权重模型或投影比例错误")
    widths = {"BASELINE": .02, "HISTORY": .003}
    require(data["receiver_bands"] == {"HARDWARE": widths}, "复核带设置错误")
    for name, group in data["receivers"].items():
        expected = widths[group["method"]] if name == "HARDWARE" else .002
        require(group["applied_margin"] == expected, "复核带未随实际选层方法切换")
    if item["step"] % 3:
        expected = ["TRANSLATION"] if item["label"] == "forward" and item["step"] % 3 == 1 else []
        require(data["motion_causes"] == expected and data["motion_zoom"] == 1, "运动原因不符")
    return cuts.verify(item, previous, margin=.002)


def optics(folder, receipt):
    roi = [(x, y) for y in range(32, 96) for x in range(32, 96)]
    out = {}
    for kind in ("ROTATION", "ZOOM"):
        a, b = receipt["optics"][kind]
        before, after = a["receiver"], b["receiver"]
        data = after["data"]
        require(before["camera"] == after["camera"] and data["motion_causes"] == [kind]
                and data["motion_status"] == "JUMP" and before["data"]["motion_status"] == "NO_PREVIOUS"
                and (before["data"]["history_context"] == data["history_context"]) == (kind == "ROTATION")
                and all(data["history_states"][k] == "RESET" and data["receivers"][k]["method"] == "BASELINE"
                        for k in ("HARDWARE", "WARP")), "同机跳切未隔离")
        require(isclose(data["motion_degrees"], 35 if kind == "ROTATION" else 0, abs_tol=.001)
                and isclose(data["motion_zoom"], 4/3 if kind == "ZOOM" else 1, abs_tol=1e-6), "相机读数错误")
        previous = None
        for step, item in enumerate((a, b)):
            require(item["restored"] and item["name"] == f"48_back_{step}", "未恢复")
            rgb = _png(folder/kind/item["name"]/"main.png", 128, item["sha256"])
            gray = [rgb[3*(128*y+x)] for x, y in roi]
            predicted, _ = _read(item["runs"]["STACK4"]["readings"], roi, True)
            result = _errors(predicted, gray, previous)
            require(sum(gray) > 0 and result["mae"] < 1, "画面不符")
            previous = predicted, gray
        out[kind] = dict(result, angle=data["motion_degrees"], ratio=data["motion_zoom"])
    return out


if __name__ == "__main__":
    import sys
    cuts.dynamic.base.main(cuts.dynamic.CASES, sys.modules[__name__])
