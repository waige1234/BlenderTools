"""固定图集，比较斜向遮罩与子像素覆盖。离线复核不初始化图形设备。"""

from math import floor, log2
from pathlib import Path
import sys

if __package__:
    from . import _coverage_capture as scene
else:
    import _coverage_capture as scene

ref = scene.reference
_check = ref.atlas._check


def _model(np, side, mode, levels):
    """同一变换分别采样中心和裁切子网格，不把 Alpha 均值当作二值覆盖。"""
    from BlenderTools._atlas_cutouts import _aniso_kernel, _aniso_sample
    matrix = scene._MASK
    size = (128, 128)
    dx, dy = (tuple(row[j]/side for row in matrix) for j in (0, 1))
    limit = int(mode[2:]) if mode.startswith("AF") else 1
    lod, taps = _aniso_kernel(dx, dy, size, limit)
    if mode == "BASE":
        lod = 0.
    elif mode == "NEAREST_MIP":
        lod = float(floor(lod+.5))
    kernel = lod, taps
    offsets = [((i-1.5)/4, (j-1.5)/4) for i in range(4) for j in range(4)]
    center = np.empty((side, side))
    grid = np.empty_like(center)

    def sample(x, y):
        uv = scene._coords(matrix, side, x, y)
        return _aniso_sample(levels, size, *uv, "REPEAT", kernel)

    for y in range(side):
        for x in range(side):
            center[y, x] = sample(x, y)
            grid[y, x] = sum(sample(x+i, y+j)*.7 > .5 for i, j in offsets)/16
    return center, grid, lod, len(taps)


def _calibrate(np, labels, model_lod, measured, visible):
    """从画面核心中等距选 16 点，仅取共同可见位置的标尺。保留其余位置验证。"""
    from BlenderTools._atlas_calibration import BiasProfile
    core = labels > 0
    chosen = np.zeros_like(core)
    ids = np.flatnonzero(core)
    _check(len(ids) > 16, "核心位置不足")
    chosen.flat[ids[np.linspace(0, len(ids)-1, 16, dtype=int)]] = True
    pairs = [(model_lod, float(v)) for v in measured[chosen & visible]]
    profile = BiasProfile(pairs)
    offset = profile.offset(model_lod)
    _check(offset is not None and abs(offset) <= 1., "有效校准点不足或层级偏差过大")
    return offset, len(pairs), core & ~chosen


def _assessment(np, frame, target, labels, reference, predicted, held_out, bias, count):
    """逐位置比较自动、固定范围并集、校准层和保留原预警的校准并集。"""
    raw, light, single, shade, angles, lod = reference
    weight = 1.-frame[..., 3]
    _check(np.all((weight >= 0) & (weight <= 1)) and np.max(abs(raw*weight-frame[..., 0])) < 2e-6
           and np.max(abs(light*weight-frame[..., 1])) < 5e-6, "着色输出与透明贡献不符")
    ao = abs(frame[..., 0]-single*weight)*255
    delta = abs(frame[..., 1]-shade*weight)*255
    valid = (labels > 0) & (weight > 0)
    actual = (weight > 0) & ((ao > 8) | (angles > 5))
    flags = ((target[..., None] > 0) & ((target[..., None]*predicted[..., 0] > 8.+1e-9)
                                        | (predicted[..., 1] > 5.+1e-9)))
    tests = dict(nominal=flags[..., 0], fixed=flags[..., :3].any(axis=2), calibrated=flags[..., 3],
                 adaptive=flags[..., 0] | flags[..., 3])

    def classify(scope):
        return {k: ref._classify(np, actual, v, scope) for k, v in tests.items()}

    def peak(values):
        return float(values[valid].max()) if valid.any() else None

    stats = dict(visible=int(valid.sum()), ao=peak(ao), normal=peak(angles), light=peak(delta),
                 weight_gap=float(abs(target-weight).max()), mean_gap=float(abs(target-weight).mean()),
                 effective_pixels=float(weight.sum()), expected_pixels=float(target.sum()),
                 visibility_mismatches=int((((weight > 0) != (target > 0)) & (labels > 0)).sum()),
                 atlas_lod=ref._range(lod), bias=bias, calibration_points=count,
                 held_out=classify(held_out), screen=classify(labels > 0))
    return stats, actual & (labels > 0), tests


def _edge(np, frame, center, coverage):
    observed = frame[..., 3]
    _check(np.max(abs(observed*16-np.rint(observed*16))) < 1e-5, "裁切覆盖不在 1/16 网格上")
    return dict(partial=int(((observed > 0) & (observed < 1)).sum()),
                modeled_partial=int(((coverage > 0) & (coverage < 1)).sum()),
                center_mae=float(abs(observed-center).mean()), grid_mae=float(abs(observed-coverage).mean()),
                center_peak=float(abs(observed-center).max()), grid_peak=float(abs(observed-coverage).max()))


def evaluate(np, source, arrays, core, masks):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        return _analyze(np, source, arrays, core, masks)
    finally:
        sys.path.pop(0)


def _analyze(np, source, arrays, core, masks):
    rows, comparisons = [], []
    levels = [m[..., 3].ravel().tolist() for m in masks]
    for side in scene._SIDES:
        buffers = [ref._read(arrays, f"{d}_{side}", side, 16) for d in scene._DEVICES]
        # 平行平面每端只有一个实测层级。基线与校准复算均不把留出点标尺当输入。
        lod_planes = [v[..., -1] for v in buffers]
        _check(all(np.ptp(p) == 0. and 0 <= p[0, 0] <= 7 for p in lod_planes), "标尺不是固定平面")
        labels, predictions = ref._predict_atlas(np, source, core, side, [])
        cache = {}
        refs = [ref._reference(np, v, labels) for v in buffers]
        nominal = log2(592/side)
        for mode in scene._MODES:
            alpha, coverage, lod, taps = _model(np, side, mode, levels)
            keys = [f"{d}_{side}_{mode}" for d in scene._DEVICES]
            samples = [ref._read(arrays, k, side) for k in keys]
            for layer, opacity, threshold in (*scene._LAYERS, ("grid4", .7, .5)):
                center = ref._opacity(np, alpha, opacity, threshold)
                target = 1.-(coverage if layer == "grid4" else center)
                measures = []
                for j, driver in enumerate(scene._DEVICES):
                    frame = ref._read(arrays, keys[j]+"_"+layer, side)
                    mask = samples[j]
                    if layer != "grid4":
                        actual = ref._opacity(np, mask[..., 3], opacity, threshold)
                        _check(np.max(abs(frame[..., 3]-actual)) < 2e-6, "实测遮罩与着色输出不一致")
                    common = (target > 0) & (frame[..., 3] < 1)
                    bias, count, held = _calibrate(np, labels, nominal, lod_planes[j], common)
                    if bias not in cache:
                        shifted = np.full_like(labels, nominal+bias, dtype=float)
                        _, adjusted = ref._predict_atlas(np, source, core, side, [shifted], include_nominal=False)
                        cache[bias] = np.concatenate((predictions, adjusted), axis=2)
                    planes = cache[bias]
                    stats, actual, _ = _assessment(np, frame, target, labels, refs[j], planes, held, bias, count)
                    stats.update(driver=driver, side=side, depth=256/side, filter=mode, layer=layer,
                                 opacity=opacity, threshold=threshold, mask_lod=ref._range(mask[..., 0]),
                                 mask_reference=lod, taps=taps)
                    if layer == "grid4":
                        stats["edge"] = _edge(np, frame, center, coverage)
                    rows.append(stats)
                    measures.append((actual, frame))
                (a, left), (b, right) = measures
                comparisons.append(dict(side=side, filter=mode, layer=layer, different_flags=int((a != b).sum()),
                                        light_gap=float(abs(left[..., 1]-right[..., 1]).max()*255),
                                        weight_gap=float(abs(left[..., 3]-right[..., 3]).max())))
    _check(len(rows) == 180 and len(comparisons) == 90, "设备采样不完整")
    return dict(rows=rows, comparisons=comparisons)
