"""同一组屏幕探针的设备实测与模型偏差。只接收显式数值，不访问设备。"""

from math import fsum
from typing import NamedTuple

from ._core import QueryError, checked
from ._queries import _invalid
from ._shaders import _text


class _Reading(NamedTuple):
    pixel: tuple
    lod: float | None
    weight: float
    failed: bool | None


def validate_devices(device_samples, probes, image_size, sources):
    """按探针顺序冻结设备记录。无设备输入时保留原有的探针选项。"""
    if type(device_samples) not in (list, tuple) or len(device_samples) > 8:
        _invalid("device_samples", "最多提供 8 组设备实测")
    if not device_samples:
        return ()
    pixels = tuple(tuple(p) for p in probes)
    if not pixels or len(set(pixels)) != len(pixels):
        _invalid("probes", "设备对照需要非空且唯一的屏幕探针")
    last = max(image_size).bit_length()-1
    devices = {}
    for device in device_samples:
        if type(device) is not dict or set(device) != {"name", "samples"}:
            _invalid("device_samples", "每个设备需要 name 和 samples")
        name, rows = device["name"], device["samples"]
        _text("device_samples.name", name)
        if not name.strip() or name != name.strip() or name in devices:
            _invalid("device_samples.name", "设备名须唯一且不能有首尾空白")
        if type(rows) not in (list, tuple) or len(rows) != len(pixels):
            _invalid("device_samples.samples", "每个设备应覆盖全部探针")
        readings = {}
        for row in rows:
            if (type(row) is not dict or not {"pixel", "lod", "weight"} <= row.keys()
                    or row.keys()-{"pixel", "lod", "weight", "failed"}):
                _invalid("device_samples.samples", "需要 pixel、lod、weight，可附加 failed")
            p = row["pixel"]
            if type(p) not in (list, tuple) or len(p) != 2 or any(type(v) is not int for v in p):
                _invalid("device_samples.pixel", "需要两个整数像素坐标")
            p = tuple(p)
            if p not in pixels or p in readings:
                _invalid("device_samples.pixel", "读数应逐一对应 probes，不能缺漏或重复")
            weight, lod = row["weight"], row["lod"]
            if type(weight) not in (int, float) or not 0 <= weight <= 1:
                _invalid("device_samples.weight", "目标可见贡献须在 0 至 1 之间")
            if (weight or lod is not None) and (type(lod) not in (int, float) or not 0 <= lod <= last):
                _invalid("device_samples.lod", "请提供有效图集层级，贡献为零时允许为空")
            if "failed" in row and (sources is None or type(row["failed"]) is not bool):
                _invalid("device_samples.failed", "设备超限判定须为布尔值，并提供 maps 供对照")
            readings[p] = _Reading(p, lod, weight, row.get("failed"))
        devices[name] = tuple(readings[p] for p in pixels)
    return tuple(devices.items())


def _stats(pairs):
    """有符号偏差为设备实测减模型估算。并列峰值按 probes 的输入顺序选取。"""
    if not pairs:
        return dict(count=0, range=None, mean=None, max_abs=None, pixel=None)
    values = [v for p, v in pairs]
    pixel, worst = max(pairs, key=lambda item: abs(item[1]))
    return dict(count=len(pairs), range=[min(values), max(values)], mean=fsum(values)/len(values),
                max_abs=abs(worst), pixel=list(pixel))


def compare_devices(devices, samples):
    """只对双方同时可见的像素比较最近目标的层级，仅在有共同参考时比较超限。"""
    if not devices:
        return []
    predicted = {tuple(item["pixel"]): item for item in samples}
    results = []
    for name, readings in devices:
        weights, levels, mismatch = [], [], []
        model_visible = device_visible = 0
        counts = dict(compared=0, missed=0, false_positives=0, true_positives=0, true_negatives=0,
                      unmatched=0, no_reference=0, unreported=0)
        for pixel, lod, weight, failed in checked(readings):
            model = predicted.get(pixel)
            if model is None:
                raise QueryError("INVALID_RESULT", "模型缺少设备对应的探针", pixel=list(pixel))
            hit = model["hit"] and model["weight"] > 0
            seen = weight > 0
            model_visible += hit
            device_visible += seen
            weights.append((pixel, weight-model["weight"]))
            if hit != seen:
                mismatch.append(list(pixel))
            if not hit or not seen:
                counts["unmatched"] += 1
                continue
            levels.append((pixel, lod-model["lod"]))
            if failed is None:
                counts["unreported"] += 1
                continue
            status = model.get("bleed", {}).get("composite", {}).get("status")
            if status not in ("PASS", "FAIL"):
                counts["no_reference"] += 1
                continue
            counts["compared"] += 1
            if failed:
                counts["true_positives" if status == "FAIL" else "missed"] += 1
            else:
                counts["false_positives" if status == "FAIL" else "true_negatives"] += 1
        results.append(dict(name=name, pixels=len(readings), model_visible=model_visible,
                            device_visible=device_visible, visibility_mismatches=len(mismatch),
                            mismatch_pixels=mismatch, weight=_stats(weights), lod=_stats(levels),
                            classification=counts))
    return results
