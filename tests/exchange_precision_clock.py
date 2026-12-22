"""逐次只替换一个时间或插值条件，离线核对八倍交换后 Tip 的局部四元数。"""

from bisect import bisect_left
from importlib.util import module_from_spec, spec_from_file_location
from math import atan2, dist, floor, hypot, isclose, isfinite, sin
from pathlib import Path


_spec = spec_from_file_location("exchange_rotation_keys", Path(__file__).with_name("exchange_rotation_keys.py"))
_keys = module_from_spec(_spec)
_spec.loader.exec_module(_keys)
_TICKS = 256
_STEP = _TICKS//8


def _number(x):
    if type(x) not in (float, int) or not isfinite(x):
        raise ValueError("时间和四元数分量须为有限数")
    return x


def _unit(q):
    n = hypot(*q)
    return tuple(v/n for v in q)


def _track(rows):
    curves = _keys._curves(rows)
    frames = list(curves[_keys._TIP[0]])
    if len(frames) < 2 or any(list(curves[key]) != frames for key in _keys._TIP):
        raise ValueError("Tip 四轴的时间网格不同或不完整")
    # 分量线性混合须保留存储的范数差，不能先将每个输入端点归一化。
    values = [tuple(curves[k][t] for k in _keys._TIP) for t in frames]
    if any(abs(hypot(*q)-1) > 1e-5 for q in values) or any(
            sum(x*y for x, y in zip(a, b)) <= 1e-7 for a, b in zip(values, values[1:])):
        raise ValueError("Tip 原始键或加密键非单位、符号不连续或短弧不唯一")
    return frames, values


def _angle(a, b):
    # 矩阵分解可返回相反符号的等价四元数。半角公式也能分辨接近零的偏差。
    d, s = dist(a, b), hypot(*(x+y for x, y in zip(a, b)))
    return 4*atan2(min(d, s), max(d, s))


def _slerp(a, b, t):
    a, b = _unit(a), _unit(b)
    theta = _angle(a, b)/2
    if not theta:
        return a
    u, v = sin((1-t)*theta), sin(t*theta)
    return _unit([u*x+v*y for x, y in zip(a, b)])


def _at(track, time, *, spherical=False):
    frames, values = track
    # 每次单独定位。靠近原键的两个时间可能分列其左右，片段外按端点常值处理。
    i = bisect_left(frames, time)
    if i == len(frames):
        return _unit(values[-1])
    if i == 0 or time == frames[i]:
        return _unit(values[i])
    t = (time-frames[i-1])/(frames[i]-frames[i-1])
    a, b = values[i-1:i+1]
    if spherical:
        return _slerp(a, b, t)
    return _unit([x+t*(y-x) for x, y in zip(a, b)])


def _readings(base, current, samples, start, end):
    frames, values = base
    if (not 0 <= start < end or start % 1 or end % 1
            or len(samples) != (end-start)*_TICKS+1 or len(frames) != 8*(end-start)+1
            or (frames[0], frames[-1]) != (current[0][0], current[0][-1])
            or not dict(zip(frames, values)).items() <= dict(zip(*current)).items()):
        raise ValueError("原键、加密键或采样区间不符")
    ratio = _number(samples[-1]["received_frame"])/end
    for i, row in enumerate(samples):
        frame = _number(row["frame"])
        request = _number(row["received_frame"])
        host = _number(row["evaluated_frame"])
        if (frame != start+i/_TICKS or not isclose(request, frame*ratio, rel_tol=1e-12)
                or (i and (request <= previous_request or host < previous_host))):
            raise ValueError("采样时钟或帧序异常")
        previous_request, previous_host = request, host
        if i % _STEP == 0 and not isclose(frames[i//_STEP], request, rel_tol=2e-7, abs_tol=1e-7):
            raise ValueError("原键时刻与接收端时钟不符")
        local = row["pose"]["Tip"]["local"]
        if len(local) != 4 or abs(hypot(*map(_number, local))-1) > 1e-5:
            raise ValueError("实测 Tip 局部旋转不是单位四元数")
        yield i, frame, request, host, _unit(local)


def _measure(base, current, samples, start, end, fps):
    ideal = (range(0, len(samples), _STEP), base[1])
    times, angles = {}, {}
    single_matches = 0
    for i, frame, request, host, observed in _readings(base, current, samples, start, end):
        rounded = _keys._single(request)
        single_matches += host == rounded
        location = dict(frame=frame, received_frame=request, evaluated_frame=host, rounded_frame=rounded)
        shifts = dict(rounding=abs(request-rounded), host=abs(request-host), host_vs_f32=abs(host-rounded))
        if i % _STEP == 0:
            shifts["key"] = abs(request-base[0][i//_STEP])
        for name, delta in shifts.items():
            if name not in times or delta > times[name]["max_frames"]:
                times[name] = dict(max_frames=delta, max_seconds=delta/fps if fps else None, **location)

        reference = _at(ideal, i, spherical=True)
        stored_arc = _at(base, request, spherical=True)
        raw = _at(current, request)
        single = _at(current, rounded)
        actual = single if host == rounded else _at(current, host)
        errors = dict(key=_angle(reference, stored_arc), interpolation=_angle(stored_arc, raw),
                      rounding=_angle(raw, single), host=_angle(raw, actual), host_vs_f32=_angle(actual, single),
                      residual=_angle(actual, observed), residual_f32=_angle(single, observed),
                      residual_request=_angle(raw, observed), total=_angle(reference, observed))
        if "total" not in angles or errors["total"] > angles["total"]["max_rad"]:
            at_peak = dict(**location, radians=errors)
        for name, value in errors.items():
            if name not in angles or value > angles[name]["max_rad"]:
                angles[name] = dict(max_rad=value, **location)
    return dict(count=len(samples), fps=fps, times=times, angles=angles,
                single_matches=single_matches, at_total_peak=at_peak)


def clock_metrics(base_keys, keys, samples, start, end, *, fps=None):
    """测接收端局部旋转。传实际接收 fps 才报告秒数。各项独立取峰，不能相加。

    times 以目标帧和秒比较原键实际时刻与请求时刻（key）、单精度与请求时刻
    （rounding）、宿主与请求时刻（host）、宿主与单精度时刻（host_vs_f32）。
    angles 以弧度比较对应的旋转，key 比较等间隔与已存原键时间轴上的两条短弧。
    interpolation 比较同一请求帧的已存原键短弧与全部存储键的归一化分量插值。
    residual、residual_f32、residual_request 分别比较宿主帧、单精度帧、请求帧
    的分量插值与实测局部旋转。total 比较等间隔原键短弧与实测局部旋转，不含
    源曲线丢失的运动。at_total_peak 保留 total 最大时的全部角度，single_matches
    统计宿主读数与单精度帧完全相同的时刻数。
    """
    try:
        if (type(start) is not int or type(end) is not int or not 0 <= start < end
                or fps is not None and _number(fps) <= 0):
            raise ValueError("片段范围或接收帧率无效")
        return _measure(_track(base_keys), _track(keys), samples, start, end, fps)
    except (KeyError, AttributeError, TypeError, IndexError, ArithmeticError) as exc:
        raise ValueError("缺少有效的键、采样时钟或姿势读数") from exc


def _neighborhood(base, current, samples):
    start, end = (_number(samples[i]["frame"]) for i in (0, -1))
    frames, values = current
    # 对照为等间隔采样。先按名义时间给每枚键指定读数，不能按与实测帧号的距离选组。
    index = {}
    for time, q in zip(frames, values, strict=True):
        i = round((time-frames[0])/(frames[-1]-frames[0])*(len(samples)-1))
        if i in index or not isclose(time, _number(samples[i]["received_frame"]), rel_tol=5e-7, abs_tol=1e-7):
            raise ValueError("无法将原键或新增键唯一对应到采样网格")
        index[i] = time, _unit(q)
    groups = {k: dict(count=0, over=0, max_rad=0., frame=None, max_frames=0., key_max_rad=0.)
              for k in ("original", "inserted_exact", "inserted_near", "between")}
    groups["between"].update(max_frames=None, key_max_rad=None)
    threshold = 1e-6
    matches, largest = 0, 0.
    for i, frame, request, host, observed in _readings(base, current, samples, start, end):
        whole = floor(request)
        predicted = _keys._single(whole+_keys._single(request-whole))
        matches += host == predicted
        largest = max(largest, abs(host-predicted))
        if i in index:
            time, q = index[i]
            name = "original" if i % _STEP == 0 else ("inserted_exact" if time == host else "inserted_near")
            group = groups[name]
            group["max_frames"] = max(group["max_frames"], abs(time-host))
            group["key_max_rad"] = max(group["key_max_rad"], _angle(q, observed))
        else:
            group = groups["between"]
        error = _angle(_at(current, host), observed)
        group["count"] += 1
        group["over"] += error > threshold
        if group["frame"] is None or group["max_rad"] < error:
            group.update(max_rad=error, frame=frame)
    return dict(count=len(samples), two_step_matches=matches, two_step_max_frames=largest,
                threshold_rad=threshold, groups=groups)


def key_neighborhood(base_keys, keys, samples):
    """按新增键与实测时间是否一致区分模型残差，另对照子帧和总帧分别取单精度的预测。

    original、inserted_exact、inserted_near、between 分别指原键、命中新增键、
    名义对应新增键但帧号不等、其余采样。max_rad 和 over 记录按实测帧插值的
    最大角残差和超过 1e−6 弧度的个数。另列实测帧号与键的最大帧差 max_frames
    及直接读取该键的最大角残差 key_max_rad。后两项在 between 组留空。
    """
    try:
        return _neighborhood(_track(base_keys), _track(keys), samples)
    except (KeyError, AttributeError, TypeError, IndexError, ArithmeticError) as exc:
        raise ValueError("缺少有效的键或邻近时刻读数") from exc
