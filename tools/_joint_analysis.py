"""双层遮罩与透视图集。按共同子样本位置复核真实着色和留出位置的风险。"""

import json
from math import floor
from pathlib import Path
import sys

if __package__:
    from . import _joint_capture as scene
else:
    import _joint_capture as scene

ref = scene.reference
_check = ref.atlas._check


def _probes(side):
    return [(round(i*(side-1)/7), round((j+.5)*side/4-.5)) for j in range(4) for i in range(8)]


def _model(np, side, masks, core):
    from BlenderTools._atlas_projection import _axes, _lod
    from BlenderTools._atlas_cutouts import _aniso_kernel, _aniso_sample
    levels = [m[..., 3].ravel().tolist() for m in masks]
    size = (128, 128)
    shape = (len(scene._OFFSETS), side, side)
    labels = np.zeros(shape, np.uint8)
    lod = np.empty(shape)
    uv = np.empty((*shape, 2))
    alphas = {mode: np.empty((*shape, 2)) for mode in scene._MODES}
    for i, (ox, oy) in enumerate(scene._OFFSETS):
        for y in range(side):
            for x in range(side):
                (u, v), dx, dy = scene._project(scene._ATLAS, side, x+ox, y+oy)
                labels[i, y, x] = core[floor(v*128) % 128, floor(u*128) % 128]
                lod[i, y, x] = _lod(_axes(dx, dy, size)[0], 7)
                uv[i, y, x] = u, v
                (s, t), dx, dy = scene._project(scene._MASK, side, x+ox, y+oy)
                for mode, a in alphas.items():
                    kernel = _aniso_kernel(dx, dy, size, 4 if mode == "AF4" else 1)
                    for j, (du, dv) in enumerate(((0., 0.), scene._SHIFT)):
                        a[i, y, x, j] = _aniso_sample(levels, size, s+du, t+dv, "REPEAT", kernel)
    return labels, lod, uv, alphas


def _errors(checker, uv, level):
    row = checker.measure(0, 0, uv, max(0., min(7., level)))
    _check(row["status"] in ("PASS", "FAIL") and row["normal"]["error"] is not None, "隔离参考异常")
    return row["ao"]["actual"][0]-row["ao"]["isolated"][0], row["normal"]["error"]


def _base(np, checker, uv, labels, lod):
    out = np.zeros((*lod.shape, 3, 2))
    for i, y, x in zip(*np.nonzero(labels)):
        for j, bias in enumerate((0., -.125, .125) if i else (0.,)):
            out[i, y, x, j] = _errors(checker, uv[i, y, x], lod[i, y, x]+bias)
    return out


def _weights(np, a, b, opacity, threshold):
    first = 1.-ref._opacity(np, a, opacity, threshold)
    second = 1.-ref._opacity(np, b, opacity, threshold)
    return first*second, first[1:].mean(axis=0)*second[1:].mean(axis=0)


def _integrate(np, signed, angle, weight):
    # 各子位置先用自己的供体隔离。颜色差有方向，角度按有贡献层的最大值。
    ao = abs((signed*weight).mean(axis=0))
    normal = np.where(weight > 0., angle, 0.).max(axis=0)
    return ao, normal, (ao > 8.+1e-9) | (normal > 5.+1e-9)


def _profiles(side, lod, measured, model_weight, weight):
    from BlenderTools._atlas_calibration import BiasProfile, LocalProfile
    pairs = []
    for x, y in _probes(side):
        level, obs = float(lod[0, y, x]), float(measured[0, y, x])
        if model_weight[0, y, x] and weight[0, y, x] and abs(obs-level) <= 1:
            pairs.append(((x, y), level, obs))
    grouped = BiasProfile([(a, b) for _, a, b in pairs])
    return len(pairs), grouped, LocalProfile(pairs, side*.45, .5)


def _calibrated(np, checker, profile, labels, uv, lod, w, held, baseline):
    evaluated = (w[1:] > 0).any(axis=0) & ((labels[1:] > 0) | (w[1:] == 0)).all(axis=0)
    supported = evaluated.copy()
    corrected = np.zeros((*w[1:].shape, 2))
    for y, x in zip(*np.nonzero(evaluated)):
        for k, (dx, dy) in enumerate(scene._OFFSETS[1:], 1):
            if not w[k, y, x]:
                continue
            level = float(lod[k, y, x])
            bias = profile.offset_at(x+dx, y+dy, level)
            if bias is None:
                supported[y, x] = False
                break
            corrected[k-1, y, x] = _errors(checker, uv[k, y, x], level+bias)
    _, _, flags = _integrate(np, corrected[..., 0], corrected[..., 1], w[1:])
    flags &= supported
    return (baseline | flags, dict(eligible=int(evaluated.sum()), supported=int(supported.sum()),
                                   held_supported=int((held & supported).sum()), failed=int(flags.sum())))


def _actual(np, arrays, prefix, side, mode, layer, opacity, threshold, shift, reference):
    keys = [f"{prefix}_{i}_{mode}" for i in range(len(scene._OFFSETS))]
    first = np.stack([ref._read(arrays, k, side) for k in keys])
    second = (first if not any(shift) else np.stack([ref._read(arrays, k+"_second", side) for k in keys]))
    weight, _ = _weights(np, first[..., 3], second[..., 3], opacity, threshold)
    frame = np.stack([ref._read(arrays, k+"_"+layer, side) for k in keys])
    raw, light, isolated, shade, angles, levels = reference
    _check(np.max(abs(1.-frame[..., 3]-weight)) < 2e-6
           and np.max(abs(frame[..., 0]-raw*weight)) < 2e-6
           and np.max(abs(frame[..., 1]-light*weight)) < 5e-6, "设备着色或遮挡率不一致")
    observed = 1.-frame[..., 3]
    ao = abs(((frame[..., 0]-isolated*observed)[1:]).mean(axis=0))*255
    delta = abs(((frame[..., 1]-shade*observed)[1:]).mean(axis=0))*255
    angle = np.where(observed[1:] > 0, angles[1:], 0.).max(axis=0)
    return observed, frame[1:, ..., 1].mean(axis=0), ao, angle, delta, ref._range(first[..., 0])


def _case(np, arrays, side, driver, mode, spec, model, base, reference, checker):
    layer, opacity, threshold, shift = spec
    labels, lod, uv, alphas = model
    alpha = alphas[mode]
    w, independent = _weights(np, alpha[..., 0], alpha[..., int(any(shift))], opacity, threshold)
    weight, light, ao, angle, delta, mask = _actual(np, arrays, f"{driver}_{side}", side, mode, *spec, reference)
    measured = reference[-1]
    joint = weight[1:].mean(axis=0)
    expected = w[1:].mean(axis=0)
    # 分母由几何与核心归属决定，不随设备、候选模型或透明度变化。
    complete = (labels > 0).all(axis=0)
    held = complete.copy()
    for x, y in _probes(side):
        held[y, x] = False
    actual = (ao > 8.) | (angle > 5.)
    center = ((w[0]*abs(base[0, ..., 0, 0]) > 8.+1e-9)
              | ((w[0] > 0) & (base[0, ..., 0, 1] > 5.+1e-9)))
    variants = [_integrate(np, base[1:, ..., i, 0], base[1:, ..., i, 1], w[1:])[2] for i in range(3)]
    nominal = variants[0]
    count, grouped, local = _profiles(side, lod, measured, w, weight)
    old, old_scope = _calibrated(np, checker, grouped, labels, uv, lod, w, held, nominal)
    adjusted, scope = _calibrated(np, checker, local, labels, uv, lod, w, held, nominal)
    tests = dict(center=center, nominal=nominal, fixed=nominal | variants[1] | variants[2],
                 grouped=old, local=adjusted)
    effective = ((labels[1:] > 0) | (w[1:] == 0)).all(axis=0) & (expected > 0.)
    visible = complete & (joint > 0)
    _check(visible.any() and held.any(), "缺少共同核心或留出验证位置")
    stats = dict(side=side, driver=driver, filter=mode, layer=layer, calibration_points=count,
                 model_lod=ref._range(lod), atlas_lod=ref._range(measured), mask_lod=mask,
                 visible=int(visible.sum()), ao=float(ao[visible].max()), normal=float(angle[visible].max()),
                 light=float(delta[visible].max()), partial=int(((joint > 0) & (joint < 1)).sum()),
                 effective_pixels=float(joint.sum()), expected_pixels=float(expected.sum()),
                 center_mae=float(abs(joint-w[0]).mean()), independent_mae=float(abs(joint-independent).mean()),
                 joint_mae=float(abs(joint-expected).mean()), local_scope=scope, grouped_scope=old_scope,
                 visibility_mismatches=int(((expected > 0) != (joint > 0)).sum()),
                 held_out={k: ref._classify(np, actual, flags, held) for k, flags in tests.items()},
                 projection={k: int((effective & flags).sum()) for k, flags in tests.items() if k != "center"})
    return stats, (joint, light, actual & held)


def evaluate(np, source, arrays, core, masks):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from BlenderTools._atlas_address import ScreenCheck, prepare_maps
        maps = {name: dict(path=str(source/(name+"_4.png")),
                           profile=json.loads((source/(name+"_4.profile.json")).read_bytes()))
                for name in ("ao", "normal")}
        checker = ScreenCheck(prepare_maps(maps, (128, 128), 1, 8, 5.), (128, 128), "REPEAT", 8, 5.)
        rows, comparisons = [], []
        for side in scene._SIDES:
            model = _model(np, side, masks, core)
            labels, lod, uv, _ = model
            base = _base(np, checker, uv, labels, lod)
            references = []
            for driver in scene._DEVICES:
                readings = [ref._reference(np, ref._read(arrays, f"{driver}_{side}_{i}", side, 16), tag)
                            for i, tag in enumerate(labels)]
                references.append(tuple(np.stack(group) for group in zip(*readings)))
            for mode in scene._MODES:
                for spec in scene._LAYERS:
                    results = []
                    for driver, reference in zip(scene._DEVICES, references):
                        row, measured = _case(np, arrays, side, driver, mode, spec, model, base, reference, checker)
                        rows.append(row)
                        results.append(measured)
                    (a, u, p), (b, v, q) = results
                    comparisons.append(dict(side=side, filter=mode, layer=spec[0],
                                            different_flags=int((p != q).sum()), light_gap=float(abs(u-v).max()*255),
                                            weight_gap=float(abs(a-b).max())))
        _check(len(rows) == 36, "透视对照组不完整")
        return dict(rows=rows, comparisons=comparisons, perspective=scene._WARP,
                    sample_offsets=[list(p) for p in scene._OFFSETS], second_shift=list(scene._SHIFT))
    finally:
        sys.path.pop(0)
