"""验证首帧标定、同机位移与透射率折算后的临界带。"""

from math import isclose

if __package__:
    from . import review_atlas_dynamic as dynamic
    from .probe_atlas_stack import shift_at
else:
    import review_atlas_dynamic as dynamic
    from probe_atlas_stack import shift_at


signals = dynamic.signals


def verify(item, previous, margin=.02):
    require = dynamic.base.require
    step = item["step"]
    jump = item["label"] == "forward" and step % 3 == 1
    row = item["receiver"]
    data = row["data"]
    require(data["receiver_margin"] == margin and "receiver_baseline" not in data
            and row["critical"].keys() == row["receivers"].keys(), "临界或标定选项不符")
    pose = data["camera_pose"]
    require(len(pose) == 7 and abs(pose[0]-item["camera_x"]) < 1e-6
            and abs(pose[2]-item["distance"]) < 1e-5, "相机位置不符")
    expected = "JUMP" if jump else "TRACK" if step % 3 else "NO_PREVIOUS"
    require(data["motion_status"] == expected, "跳切状态不符")
    if step % 3:
        length = abs(previous["camera_x"]-item["camera_x"])
        require(isclose(data["motion_distance"], length, abs_tol=1e-6)
                and data["motion_degrees"] < .001 and (length >= .08) == jump, "相邻相机运动不符")
    for name, rows in row["receivers"].items():
        width = data["receivers"][name].get("applied_margin", margin)
        critical = [[x, y] for x, y, _, status, ao, angle in rows
                    if status == "PASS" and (ao >= (1-width)*8 or angle >= (1-width)*5)]
        raw = {(x, y): a for x, y, a in row["raw"][name]}
        info = data["receivers"][name]
        require(row["critical"][name] == critical and len(critical) == info["critical_pixels"]
                and info["critical_demotions"] == sum(raw[x, y] > 5+1e-9 for x, y in critical),
                "临界带与原角度归属不符")
    return dynamic.verify(item, previous, jump)


if __name__ == "__main__":
    import sys
    dynamic.base.main(dynamic.CASES, sys.modules[__name__])
