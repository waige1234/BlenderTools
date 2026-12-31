"""独立复读双目标投射的六张 PNG，比较切线法线与不同采样数的遮蔽。"""

from hashlib import sha256
import json
from math import isfinite, sqrt
from pathlib import Path

if __package__:
    from .review_projection_large import _coverage, _pixels
    from .run_render_test import decode, require
else:
    from review_projection_large import _coverage, _pixels
    from run_render_test import decode, require


def _regions(raw):
    """先后取左平面、左坡、右坡、右平面。PNG 首行为顶端，采样坐标从左下起算。"""
    rows = []
    for x, y in ((131, 136), (131, 376), (380, 136), (380, 376)):
        sums, squares = [], []
        for c in range(3):
            values = [raw[3*(512*line+i)+c] for line in range(496-y, 528-y)
                      for i in range(x-16, x+16)]
            sums.append(sum(values))
            squares.append(sum(v*v for v in values))
        rows.append(dict(center=[x, y], sums=sums, squares=squares))
    return rows


def _normal_delta(positive, negative):
    require(len(positive) == len(negative) > 0 and not len(positive) % 3, "法线尺寸不符")
    require(positive[0::3] == negative[0::3] and positive[2::3] == negative[2::3],
            "翻转 Y 时红或蓝通道也发生变化")
    changed = maximum = error = 0
    for a, b in zip(positive[1::3], negative[1::3]):
        changed += a != b
        maximum = max(maximum, abs(a-b))
        error = max(error, abs(a+b-255))
    require(error <= 1, "翻转后绿通道未互补")
    return dict(green_changed=changed, max_green_delta=maximum, max_complement_error=error)


def _ao_delta(gray, reference):
    """与同种子 64 样本成图的全核心差值。64 样本本身也有噪声。"""
    require(len(gray) == len(reference) > 0, "遮蔽图尺寸不符")
    changed = total = squares = 0
    for a, b in zip(gray, reference):
        changed += a != b
        total += abs(a-b)
        squares += (a-b)**2
    return dict(changed_vs_64=changed, mae_vs_64=total/len(gray), rmse_vs_64=sqrt(squares/len(gray)))


def _verify_calls(calls, normal_y, ao_samples):
    require(len(calls) == 2 and all(c["seed"] == 0 for c in calls), "目标数量或随机种子不符")
    if normal_y:
        require(all(c["normal_g"] == c["operator_y"] == normal_y and c["operator_space"] == "TANGENT"
                    for c in calls), "实际切线空间或 Y 方向不符")
    else:
        require(all(c["samples"] == ao_samples and not c["adaptive"] for c in calls),
                "遮蔽采样数或自适应开关不符")


def review(folder, receipt):
    """按固定文件和布局核查像素及恢复。斜坡标准差取两个 32×32 内区，单位为 RGB8 码值。"""
    folder = Path(folder)
    conflicts = dict(normal_g=True, samples=True,
                     temporary=dict(interrupted_members=1, blocked_restore=True, restored=True))
    require(receipt["pid"] > 0 and receipt["build"] and receipt["device"] == "CPU"
            and receipt["restored"] is True and receipt["conflicts"] == conflicts, "投射环境或恢复证据不符")
    expected = (("normal_pos", "POS_Y", None), ("normal_neg", "NEG_Y", None),
                *((f"ao_{n}", None, n) for n in (1, 4, 16, 64)))
    means, slopes, maps = {}, {}, {}
    peak = 0
    core, grown = 462*480, 494*496
    for row, (stem, normal_y, ao_samples) in zip(receipt["rows"], expected, strict=True):
        path, record = folder/(stem+".png"), folder/(stem+".json")
        kind = "NORMAL" if normal_y else "AO"
        require(row["source"] == path.name and row["profile"] == record.name and row["kind"] == kind
                and row["normal_y"] == normal_y and row["ao_samples"] == ao_samples and row["restored"] is True
                and row["size"] == 512 and row["margin_px"] == 8 and row["core_pixels"] == core
                and row["padded_pixels"] == grown-core and row["remaining"] == 512*512-grown, "投射回执不符")
        _verify_calls(row["calls"], normal_y, ao_samples)
        require(all(isfinite(row[k]) and row[k] > 0 for k in ("plan_s", "elapsed_s", "cpu_s"))
                and 0 < row["peak_bytes"] >= peak, "计时或内存数据不符")
        peak = row["peak_bytes"]
        profile = json.loads(record.read_text(encoding="utf8"))
        _coverage(512, profile)
        data = path.read_bytes()
        require(sha256(data).hexdigest() == profile["png_sha256"] == row["sha256"], "成图字节已变")
        raw = decode(data, 512, 512)
        require(_pixels(raw, 512, kind, profile) == grown-core, "扩边数量不符")
        regions = _regions(raw)
        require(regions == row["regions"], "独立解码与 Blender 读数不符")
        rgb = [[v/1024 for v in roi["sums"]] for roi in regions]
        means[path.name] = rgb
        pixels = b"".join(raw[3*(y*512+lo):3*(y*512+hi)] for y in range(16, 496)
                          for lo, hi in ((16, 247), (265, 496)))
        if normal_y:
            a, b = (218, 37) if normal_y == "POS_Y" else (37, 218)
            target = ((128, 128, 255), (128, a, 218), (128, b, 218), (128, 128, 255))
            require(all(abs(v-ref) <= 1 for values, refs in zip(rgb, target) for v, ref in zip(values, refs)),
                    "平面或凹槽两侧法线方向异常")
            maps[normal_y] = pixels
        else:
            require(pixels[::3] == pixels[1::3] == pixels[2::3] and
                    all(rgb[f][0] > 245 and rgb[f][0]-rgb[s][0] > 20 for f, s in ((0, 1), (3, 2))),
                    "遮蔽图应为灰度且凹槽内应更暗")
            maps[ao_samples] = pixels[::3]
            slopes[ao_samples] = [sqrt(max(0, regions[i]["squares"][0]/1024-rgb[i][0]**2)) for i in (1, 2)]
    require(peak <= receipt["peak_bytes"], "进程峰值数据不符")
    normal = _normal_delta(maps["POS_Y"], maps["NEG_Y"])
    require(normal["green_changed"] > core//4 and normal["max_green_delta"] >= 179, "缺少足量斜坡变化")
    ao = {str(n): dict(slope_stddev=slopes[n], **_ao_delta(maps[n], maps[64])) for n in slopes}
    require(ao["1"]["rmse_vs_64"] > ao["16"]["rmse_vs_64"] > 0 and
            all(a > b for a, b in zip(slopes[1], slopes[64])), "未观察到采样预算变化的效果")
    return dict(normal=normal, ao=ao, regions=means, core_pixels=core, padded_pixels=grown-core,
                peak_bytes=receipt["peak_bytes"], conflicts=conflicts, restored=True)
