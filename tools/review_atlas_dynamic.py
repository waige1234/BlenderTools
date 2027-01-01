"""连续透明度变化与相机切换验收。"""

if __package__:
    from . import review_atlas_stack as base
else:
    import review_atlas_stack as base

CASES = tuple(c for c in base.CASES if c[0] != "slit")


def signals(step):
    return ((.35, .85, 0.), (.70, .65, .4375), (.96, .45, .875))[step % 3]


def verify(item, previous, jump=False):
    require = base.require
    row = item["receiver"]
    data = row["data"]
    step = item["step"]
    reset = item["label"] == "wide" and step % 3 == 1
    require(all(abs(a-b) < 1e-6 for a, b in zip(row["opacity"], signals(step)[:2], strict=True))
            and all(item["runs"][mode]["data"]["area"]["blend_textures"] == 2
                    for mode in ("STACK4", "STACK12")), "动画遮罩不符")
    states = {}
    if step % 3:
        before = previous["receiver"]
        require((row["camera"] != before["camera"]) == reset
                and (data["history_context"] != before["data"]["history_context"]) == reset,
                "镜头归属不符")
        states = {k: "RESET" if reset or jump else "MATCHED" for k in ("HARDWARE", "WARP")}
    require(data["history_states"] == states and row["raw"].keys() == base.POINTS.keys(), "历史保护错误")
    for name, rows in row["receivers"].items():
        raw = {(x, y): a for x, y, a in row["raw"][name]}
        info = data["receivers"][name]
        known = [(x, y, ao, normal) for x, y, _, status, ao, normal in rows if status != "NO_REFERENCE"]
        require(info["normal_rule"] == "TRANSMITTANCE" and len(raw) == len(known) == len(row["raw"][name])
                and all(0 <= angle <= raw[x, y]+1e-9 <= 180+1e-9 for x, y, _, angle in known)
                and info["raw_peak"] == max(raw.values())
                and info["raw_failed"] == info["review_pixels"]+info["bleed"]["failed_pixels"]
                and info["raw_failed"] == sum(ao > 8+1e-9 or raw[x, y] > 5+1e-9
                                              for x, y, ao, _ in known), "原始角度不符")
    return reset or jump


if __name__ == "__main__":
    import sys
    base.main(CASES, sys.modules[__name__])
