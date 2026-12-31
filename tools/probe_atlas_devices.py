"""在相同屏幕位置比较 D3D11 硬件和 WARP 实测。--review 只读已保存的采样值。"""

import argparse
from hashlib import sha256
import json
from math import cos, floor, log2, radians, sin
from pathlib import Path
import sys
from time import perf_counter

if __package__:
    from . import probe_atlas_gpu as atlas
    from ._d3d_sampler import Sampler
else:
    import probe_atlas_gpu as atlas
    from _d3d_sampler import Sampler

_SIDES = (64, 48, 32)
_MODES = ("BASE", "NEAREST_MIP", "TRILINEAR", "AF4")
_DEVICES = ("HARDWARE", "WARP")
_LAYERS = (("thin", .35, None), ("blend", .7, None), ("dense", 1., None), ("clip", .7, .5))


def _matrix(sx, sy, angle, tx, ty):
    c, s = cos(radians(angle)), sin(radians(angle))
    return ((sx*c, -sy*s, tx), (sx*s, sy*c, ty))


_ATLAS = _matrix(4.625, .875, 15, .5478515625, -.109375)
_MASK = _matrix(1.25, .75, 30, .125, -.25)


def _coords(matrix, size, x, y):
    return tuple((a*(x+.5)+b*(y+.5))/size+c for a, b, c in matrix)


def _masks(np):
    # Alpha 保存遮罩，红通道保存实际层级标尺，分别独立读取。
    y, x = np.indices((128, 128))
    alpha = (.0625+.625*((x//8+y//8) % 2)+.25*((x+y) % 2)).astype(np.float32)
    levels = []
    for i in range(8):
        n = len(alpha)
        rgba = np.zeros((n, n, 4), np.float32)
        rgba[..., 0], rgba[..., 3] = i, alpha
        levels.append(rgba)
        if n > 1:
            alpha = alpha.reshape(n//2, 2, n//2, 2).mean(axis=(1, 3))
    return levels


def _capture(np, pixels, tags, masks):
    levels = list(atlas._mips(np, pixels, tags))
    planes = {k: [v[k] for v in levels] for k in ("raw", "member1", "member2", "weights")}
    arrays, devices = {}, {}
    for driver in _DEVICES:
        with Sampler(driver) as device:
            start = perf_counter()
            for side in _SIDES:
                prefix = f"{driver}_{side}"
                arrays[prefix] = np.concatenate([device.sample(chain, side, _ATLAS)
                                                  for chain in planes.values()], axis=2)
                for mode in _MODES:
                    key = prefix+"_"+mode
                    arrays[key] = device.sample(masks, side, _MASK, mode)
                    for label, opacity, threshold in _LAYERS:
                        arrays[key+"_"+label] = device.blend(planes["raw"], side, _ATLAS, masks, _MASK,
                                                             opacity, mask_mode=mode, threshold=threshold,
                                                             shade=True)
            elapsed = perf_counter()-start
        atlas._check(device.closed and device.info["software"] == (driver == "WARP"), "设备或释放状态异常")
        devices[driver] = dict(device.info, draw_read_s=elapsed, released=True)
    return arrays, devices


def _predict_atlas(np, source, core, side, lod_planes, *, include_nominal=True):
    # 按相同像素中心复用工具库三线性估算。显卡对照的隔离参考来自同设备的预乘纹理。
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from BlenderTools._atlas_address import ScreenCheck, prepare_maps
    finally:
        sys.path.pop(0)
    maps = {name: dict(path=str(source/(name+"_4.png")),
                       profile=json.loads((source/(name+"_4.profile.json")).read_bytes()))
            for name in ("ao", "normal")}
    size = (128, 128)
    check = ScreenCheck(prepare_maps(maps, size, 1, 8, 5.), size, "REPEAT", 8, 5.)
    atlas_lod = log2(592/side)
    labels = np.zeros((side, side), np.uint8)
    fixed = (atlas_lod, atlas_lod-.125, atlas_lod+.125) if include_nominal else ()
    predictions = np.zeros((side, side, len(fixed)+len(lod_planes), 2))
    for y in range(side):
        for x in range(side):
            uv = _coords(_ATLAS, side, x, y)
            label = core[floor(uv[1]*128) % 128, floor(uv[0]*128) % 128]
            labels[y, x] = label
            if label:
                lods = (*fixed, *(float(g[y, x]) for g in lod_planes))
                for i, level in enumerate(lods):
                    row = check.measure(x, y, uv, level)
                    atlas._check(row["label"] == label, "屏幕纹素归属不一致")
                    predictions[y, x, i] = row["ao"]["error"], row["normal"]["error"]
    return labels, predictions


def _nominal(np, source, core, side, masks, devices):
    labels, predictions = _predict_atlas(np, source, core, side, [g for g, _ in devices])
    from BlenderTools._atlas_cutouts import _sample
    levels = [m[..., 3].ravel().tolist() for m in masks]
    mask_lod = log2(160/side)
    mask_values = np.zeros((side, side, 3+len(devices)))
    for y in range(side):
        for x in range(side):
            u, v = _coords(_MASK, side, x, y)

            def sample(level):
                n = 128 >> level
                return _sample(levels[level], n, n, u, v, "REPEAT", True)

            def trilinear(lod):
                low = floor(lod)
                a = sample(low)
                if lod == low:
                    return a
                return a+(sample(low+1)-a)*(lod-low)

            mask_values[y, x] = (sample(0), sample(floor(mask_lod+.5)), trilinear(mask_lod),
                                 *(trilinear(float(m[y, x])) for _, m in devices))
    return labels, mask_values, predictions


def _classify(np, reference, model, scope):
    count = lambda a: int(np.count_nonzero(scope & a))
    return dict(count=count(scope), actual=count(reference), predicted=count(model),
                missed=count(reference & ~model), false_positives=count(~reference & model))


def _range(values):
    return [float(values.min()), float(values.max())]


def _lighting(np, value):
    vectors = 2.*value[..., 1:]-1.
    length = np.linalg.norm(vectors, axis=2)
    atlas._check(length.min() > 1e-6, "法线退化")
    normals = vectors/length[..., None]
    lamp = np.array([.25, .6, 1.])
    return normals, value[..., 0]*np.maximum(0., normals@(lamp/np.linalg.norm(lamp)))


def _reference(np, buf, labels):
    raw = buf[..., :4]
    weights = buf[..., 12:]
    core = labels > 0
    atlas._check(np.max(abs(weights[..., :3].sum(axis=2)-1)) < 1e-5, "供体权重和异常")
    first = labels == 1
    kept = np.where(first[..., None], buf[..., 4:8], buf[..., 8:12])
    own = np.where(first, weights[..., 0], weights[..., 1])
    atlas._check(own[core].min() > 1e-6, "隔离贡献缺失")
    isolated = np.where(core[..., None], kept/np.maximum(own[..., None], 1e-7), raw)
    a, light = _lighting(np, raw)
    b, alone = _lighting(np, isolated)
    angles = np.degrees(np.arctan2(np.linalg.norm(np.cross(a, b), axis=2), (a*b).sum(axis=2)))
    return raw[..., 0], light, isolated[..., 0], alone, angles, weights[..., 3]


def _read(arrays, key, side, channels=4):
    a = arrays[key]
    if a.shape != (side, side, channels) or a.dtype.name != "float32":
        raise ValueError("采样形状或精度异常")
    if not (a.min() >= -1e-5 and a.max() <= 7.00001):
        raise ValueError("纹理或选层记录超界")
    return a.astype("float64")


def _opacity(np, plane, opacity, threshold):
    value = plane*opacity
    return value if threshold is None else (value > threshold).astype(float)


def _metrics(np, actual, opacity, threshold, sampled, nominal, ref, labels, predicted, replay, mask_replay):
    raw, light, single, shade, angles, lod = ref
    weight = 1.-actual[..., 3]
    estimated = 1.-_opacity(np, nominal, opacity, threshold)
    atlas._check(np.max(abs(actual[..., 3]-_opacity(np, sampled[..., 3], opacity, threshold))) < 2e-6
                 and np.max(abs(raw*weight-actual[..., 0])) < 2e-6
                 and np.max(abs(light*weight-actual[..., 1])) < 5e-6, "硬件透明混合或明暗复读不符")
    core = labels > 0
    visible, modeled = weight > 0., estimated > 0.
    joint = core & visible & modeled
    valid = core & visible
    ao = abs(actual[..., 0]-single*weight)*255
    delta = abs(actual[..., 1]-shade*weight)*255
    truth = visible & ((ao > 8.) | (angles > 5.))
    flags = modeled[..., None] & ((estimated[..., None]*predicted[..., 0] > 8.+1e-9)
                                  | (predicted[..., 1] > 5.+1e-9))

    def peak(plane):
        return float(plane[valid].max()) if valid.any() else None

    stats = dict(core=int(core.sum()), visible=int(valid.sum()), effective_pixels=float(weight.sum()),
                 weight_gap=float(abs(weight-estimated).max()), ao=peak(ao), normal=peak(angles), light=peak(delta),
                 visibility_mismatches=int((core & (visible != modeled)).sum()),
                 common=_classify(np, truth, flags[..., 0], joint), screen=_classify(np, truth, flags[..., 0], core),
                 offset_screen=_classify(np, truth, flags.any(axis=2), core))
    # 只替换实际采样层级。颜色、法线和遮罩仍从原图集独立重算。
    def evaluate(w):
        return (w > 0.) & ((w*replay[..., 0] > 8.+1e-9) | (replay[..., 1] > 5.+1e-9))

    stats["atlas_replay"] = _classify(np, truth, evaluate(estimated), core)
    if mask_replay is not None:
        both = 1.-_opacity(np, mask_replay, opacity, threshold)
        stats["joint_replay"] = _classify(np, truth, evaluate(both), core)
        stats["joint_replay_weight_gap"] = float(abs(weight-both).max())
    return stats, (truth & core, actual[..., 1], weight)

def _evaluate(np, source, arrays, core, masks):
    results, comparisons = [], []
    for side in _SIDES:
        inputs = [_read(arrays, f"{d}_{side}", side, 16) for d in _DEVICES]
        markers = [(buf[..., -1], _read(arrays, f"{d}_{side}_TRILINEAR", side)[..., 0])
                   for d, buf in zip(_DEVICES, inputs)]
        labels, model, predicted = _nominal(np, source, core, side, masks, markers)
        refs = [_reference(np, buf, labels) for buf in inputs]
        atlas_lod = log2(592/side)
        for index, mode in enumerate(_MODES):
            # AF4 仍与各向同性估计比较，单列为跨过滤方式的压力样例。
            expected = log2(160/side)
            if mode == "BASE":
                expected = 0.
            elif mode == "NEAREST_MIP":
                expected = floor(expected+.5)
            keys = [f"{d}_{side}_{mode}" for d in _DEVICES]
            samples = [_read(arrays, key, side) for key in keys]
            for label, opacity, threshold in _LAYERS:
                measurements = []
                for driver, ref, key, mask in zip(_DEVICES, refs, keys, samples):
                    actual = _read(arrays, key+"_"+label, side)
                    j = 3+_DEVICES.index(driver)
                    mask_replay = None if mode == "AF4" else model[..., j if mode == "TRILINEAR" else index]
                    stats, values = _metrics(np, actual, opacity, threshold, mask, model[..., min(index, 2)],
                                             ref, labels, predicted[..., :3, :], predicted[..., j, :], mask_replay)
                    stats.update(driver=driver, side=side, depth=256/side, filter=mode, layer=label,
                                 opacity=opacity, threshold=threshold, atlas_lod=_range(ref[-1]),
                                 mask_lod=_range(mask[..., 0]), atlas_bias=_range(ref[-1]-atlas_lod),
                                 mask_bias=_range(mask[..., 0]-expected), mask_reference=expected)
                    results.append(stats)
                    measurements.append(values)
                a, b = measurements
                comparisons.append(dict(side=side, filter=mode, layer=label,
                                        different_flags=int((a[0] != b[0]).sum()),
                                        light_gap=float(abs(a[1]-b[1]).max()*255),
                                        weight_gap=float(abs(a[2]-b[2]).max()),
                                        mask_lod_gap=float(abs(samples[0][..., 0]-samples[1][..., 0]).max()),
                                        atlas_lod_gap=float(abs(refs[0][-1]-refs[1][-1]).max())))
    atlas._check(len(results) == 96 and len(comparisons) == 48, "设备对照不完整")
    for row in results:
        if row["filter"] in ("BASE", "NEAREST_MIP"):
            atlas._check(max(map(abs, row["mask_bias"])) < 1e-5, "基础层或最近层标尺异常")
        atlas._check(all(-1e-6 <= v <= 7.000001 for v in row["mask_lod"]+row["atlas_lod"]), "层级标尺超界")
    return dict(rows=results, comparisons=comparisons)


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def probe(source, output, review=False, *, coverage=False, joint_coverage=False):
    """只在采集时创建全新目录。复查时重算全部统计，不初始化图形设备。"""
    import numpy as np
    if joint_coverage and coverage:
        raise ValueError("每次只运行一组")
    if joint_coverage:
        if __package__:
            from ._joint_capture import _capture as capture, _MASK as matrix
            from ._joint_analysis import evaluate
        else:
            from _joint_capture import _capture as capture, _MASK as matrix
            from _joint_analysis import evaluate
    elif coverage:
        if __package__:
            from ._coverage_capture import _capture as capture, _MASK as matrix
            from ._coverage_analysis import evaluate
        else:
            from _coverage_capture import _capture as capture, _MASK as matrix
            from _coverage_analysis import evaluate
    else:
        capture, matrix, evaluate = _capture, _MASK, _evaluate
    start = perf_counter()
    source, output = Path(source).resolve(strict=True), Path(output).resolve()
    if not review and output.exists():
        raise FileExistsError(output)
    hashes = atlas._hashes(source)
    pixels, tags, core = atlas._load(source, np)
    masks = _masks(np)
    raw, result = output/"samples.npz", output/"report.json"
    if review:
        info = json.loads(result.read_bytes())
        atlas._check(info["restored"] is True and info["source"] == hashes and info["sha256"] == _digest(raw),
                     "源文件或读回记录变化")
        atlas._check(info["mask_matrix"] == [list(row) for row in matrix]
                     and info["atlas_matrix"] == [list(row) for row in _ATLAS]
                     and info["tolerance"] == dict(ao=8, degrees=5) and info["offsets"] == [-.125, .125],
                     "验证组、坐标或容限不一致")
        devices = info["devices"]
    else:
        arrays, devices = capture(np, pixels, tags, masks)
        output.mkdir()
        with raw.open("xb") as f:
            np.savez_compressed(f, **arrays)
    atlas._check(devices["WARP"]["software"] and not devices["HARDWARE"]["software"]
                 and devices["WARP"]["shader_sha256"] == devices["HARDWARE"]["shader_sha256"]
                 and all(devices[k]["released"] is True and devices[k]["driver"] == k for k in _DEVICES),
                 "适配器类型、着色器或释放证据不匹配")
    with np.load(raw, allow_pickle=False) as data:
        atlas._check(len(data.files) == (330 if joint_coverage else 222 if coverage else 126), "采样数量错误")
        if not review:
            atlas._check(all(np.array_equal(data[k], a) for k, a in arrays.items()), "保存的浮点采样不一致")
        analysis = evaluate(np, source, data, core, masks)
    atlas._check(hashes == atlas._hashes(source), "源图发生变化")
    if review:
        atlas._check(all(info[k] == v for k, v in analysis.items()), "逐点复查结果与记录不一致")
        return info
    info = dict(analysis, devices=devices, source=hashes, restored=True, sha256=_digest(raw),
                atlas_matrix=_ATLAS, mask_matrix=matrix, tolerance=dict(ao=8, degrees=5),
                offsets=[-.125, .125], seconds=perf_counter()-start)
    with result.open("x", encoding="utf8") as f:
        json.dump(info, f, allow_nan=False, ensure_ascii=False, indent=2)
    return info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--review", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--joint-coverage", action="store_true", help="透视双遮罩、共同子点与局部校准")
    group.add_argument("--coverage", action="store_true", help="斜向遮罩、子像素裁切和自适应层级")
    args = parser.parse_args()
    result = probe(args.source, args.output, args.review, coverage=args.coverage, joint_coverage=args.joint_coverage)
    print([d["name"] for d in result["devices"].values()], len(result["rows"]), args.output/"report.json")
