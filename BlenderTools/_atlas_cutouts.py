"""显式硬裁切或 Alpha 混合。按遮罩自己的导数采样，不改材质。"""

from array import array
from math import floor, isfinite
from typing import NamedTuple

from ._atlas_address import _index
from ._atlas_mapping import trace_mask, validate_texture
from ._atlas_projection import _axes, _lod
from ._core import QueryError, check_time
from ._plans import _validate_uid
from ._queries import _invalid
from ._shaders import _text


class _Rule(NamedTuple):
    opacity: float
    threshold: float | None
    layer: str | None
    filtering: str
    bias: float
    spec: object


def validate_cutouts(rows):
    if type(rows) not in (list, tuple) or len(rows) > 64:
        _invalid("cutouts", "最多 64 个源对象与材质槽组合")
    rules = {}
    for row in rows:
        if (type(row) is not dict or not {"uid", "slot"} <= row.keys()
                or row.keys()-{"uid", "slot", "opacity", "threshold", "layer", "node", "path", "dynamic",
                              "mode", "filter", "lod_bias"}):
            _invalid("cutouts", "需要源对象 uid、slot 及裁切参数")
        uid, slot = row["uid"], row["slot"]
        _validate_uid("cutouts.uid", uid)
        if type(slot) is not int or slot < 0 or slot in rules.get(uid, {}):
            _invalid("cutouts.slot", "需要非负整数，每个源对象的同一材质槽只能声明一次")
        opacity, threshold = row.get("opacity", 1.), row.get("threshold", .5)
        if any(type(n) not in (float, int) or not 0 <= n <= 1 for n in (opacity, threshold)):
            _invalid("cutouts", "opacity 和 threshold 必须在 0 至 1 之间")
        mode, filtering, bias = row.get("mode", "CLIP"), row.get("filter", "BASE"), row.get("lod_bias", 0.)
        if type(mode) is not str or mode not in ("CLIP", "BLEND"):
            _invalid("cutouts.mode", "仅支持 CLIP 或 BLEND")
        if mode == "BLEND":
            if "threshold" in row:
                _invalid("cutouts.threshold", "BLEND 不接受裁切阈值")
            threshold = None
        if type(filtering) is not str or filtering not in ("BASE", "NEAREST_MIP", "TRILINEAR"):
            _invalid("cutouts.filter", "仅支持 BASE、NEAREST_MIP 或 TRILINEAR")
        if type(bias) not in (int, float) or not -2 <= bias <= 2 or (bias and filtering == "BASE"):
            _invalid("cutouts.lod_bias", "需要 -2 至 2 的数值，基础层不能使用非零偏移")
        layer = row.get("layer")
        spec = None
        if "node" in row:
            _text("cutouts.layer", layer)
            spec = validate_texture({k: row[k] for k in ("slot", "node", "path", "dynamic") if k in row})
        elif "opacity" not in row or row.keys() & {"layer", "path", "dynamic"} or filtering != "BASE":
            _invalid("cutouts", "常量遮罩需要 opacity，贴图及缩小过滤需要 node 和 layer")
        rules.setdefault(uid, {})[slot] = _Rule(opacity, threshold, layer, filtering, bias, spec)
    return rules


def _sample(alpha, w, h, u, v, mode, linear):
    if not (isfinite(u*w) and isfinite(v*h)):
        raise QueryError("INVALID_RESULT", "裁切坐标无效")

    def read(x, y):
        i, j = _index(x, w, mode), _index(y, h, mode)
        return 0. if i is None or j is None else alpha[j*w+i]

    if not linear:
        return read(floor(u*w), floor(v*h))
    x, y = u*w-.5, v*h-.5
    i, j = floor(x), floor(y)
    a, b = x-i, y-j
    return ((1-b)*((1-a)*read(i, j)+a*read(i+1, j))
            + b*((1-a)*read(i, j+1)+a*read(i+1, j+1)))


def _plane(image, cache):
    uid = image.session_uid
    if uid not in cache:
        w, h = image.size
        n = w*h
        if (not n or image.channels != 4 or image.alpha_mode == "NONE"
                or len(image.pixels) != n*4):
            raise QueryError("UNSUPPORTED", "裁切需要含有效 Alpha 的已加载 RGBA 图像", uid=uid)
        if n + sum(len(chain[0]) for chain in cache.values()) > 8_388_608:
            raise QueryError("LIMIT_EXCEEDED", "独立裁切图像合计超过 8388608 像素")
        rgba = array("f", [0.])*(4*n)
        image.pixels.foreach_get(rgba)
        check_time()
        cache[uid] = [rgba[3::4]]
    return cache[uid]


def _reduce(alpha, w, h):
    """按 2×2、2×1 或 1×2 BOX 缩小。只沿可精确减半的维度构建。"""
    check_time()
    if (w > 1 and w % 2) or (h > 1 and h % 2):
        raise QueryError("UNSUPPORTED", "遮罩无法按 BOX 精确减半", width=w, height=h)
    cols, rows = max(1, w//2), max(1, h//2)
    out = array("f", [0.])*(cols*rows)
    # 单纹素轴重复同一值，避免越界，也不改变该轴的权重。
    dx, dy = int(w > 1), w if h > 1 else 0
    for j in range(rows):
        start = j*2*w
        for i in range(cols):
            k = j*cols+i
            if k % 16384 == 0:
                check_time()
            a = start+2*i
            b = a+dy
            p, q, r, s = alpha[a], alpha[a+dx], alpha[b], alpha[b+dx]
            if not (0 <= p <= 1 and 0 <= q <= 1 and 0 <= r <= 1 and 0 <= s <= 1):
                raise QueryError("INVALID_RESULT", "遮罩 Alpha 超出 0 至 1")
            out[k] = (p+q+r+s)*.25
    return out


def _mask_lod(planes, q, u, v, w, h, bias):
    """在寻址前对独立的透视校正 UV 求导，按纹素空间长轴选层。"""
    _, gx, gy = planes
    dx = float((gx[9]-gx[3]*u)/q), float((gx[10]-gx[3]*v)/q)
    dy = float((gy[9]-gy[3]*u)/q), float((gy[10]-gy[3]*v)/q)
    if not all(map(isfinite, (*dx, *dy))):
        raise QueryError("INVALID_RESULT", "遮罩导数无效")
    major = _axes(dx, dy, (w, h))[0]
    if not isfinite(major):
        raise QueryError("INVALID_RESULT", "遮罩足迹无效")
    # 在上下限钳制前加偏移，避免放大时凭空抬高层级。
    return _lod(major*2**bias, max(w, h).bit_length()-1)


class Cutout:
    def __init__(self, uid, owner, slot, rule, cache):
        if len(rule) == 4:
            rule = _Rule(*rule[:3], "BASE", 0., rule[-1])
        self.opacity, self.threshold, self.layer, self.filter, self.bias, spec = rule
        self.blend = self.threshold is None
        self._last_planes = None
        if slot >= len(owner.material_slots):
            raise QueryError("NOT_FOUND", "裁切材质槽不存在", uid=uid, slot=slot)
        self.trace = None
        if spec is not None:
            self.trace, image = trace_mask(owner, spec, self.layer)
            if self.trace["interpolation"] not in ("Closest", "Linear"):
                raise QueryError("UNSUPPORTED", "裁切图像仅支持 Closest 或 Linear")
            self.linear = self.trace["interpolation"] == "Linear"
            self.mode = self.trace["extension"]
            self.chain = _plane(image, cache)
            self.alpha = self.chain[0]
            self.w, self.h = image.size
        self.record = dict(uid=uid, slot=slot, opacity=self.opacity, threshold=self.threshold,
                           mode="BLEND" if self.blend else "CLIP", filter=self.filter, lod_bias=self.bias,
                           texture=self.trace, tested_fragments=0, discarded_fragments=0,
                           lod_range=None, partial_fragments=0, coverage_sum=0.)

    def _level(self, level, u, v):
        while len(self.chain) <= level:
            last = len(self.chain)-1
            self.chain.append(_reduce(self.chain[-1], max(1, self.w >> last), max(1, self.h >> last)))
        return _sample(self.chain[level], max(1, self.w >> level), max(1, self.h >> level),
                       u, v, self.mode, True)

    def _filtered(self, planes, q, u, v):
        if self.filter == "BASE":
            return 0., _sample(self.alpha, self.w, self.h, float(u), float(v), self.mode, self.linear)
        if self._last_planes is planes:
            lod = self._last_lod
        else:
            lod = _mask_lod(planes, q, u, v, self.w, self.h, self.bias)
            if self.filter == "NEAREST_MIP":
                lod = float(floor(lod+.5))
            if planes[1][3] == planes[2][3] == 0:
                self._last_planes, self._last_lod = planes, lod
        u, v = float(u), float(v)
        level = floor(lod)
        alpha = self._level(level, u, v)
        if level != lod:
            alpha += (self._level(level+1, u, v)-alpha)*(lod-level)
        return lod, alpha

    def sample(self, planes, x, y):
        """返回深度测试前片元覆盖。CLIP 为 0/1，BLEND 为连续不透明度。"""
        alpha = 1.
        if self.trace:
            # 最后两列是独立掩码的 UV / W，与目标图集坐标分开做透视校正。
            a, gx, gy = planes
            s, t = x-a[0], y-a[1]
            q = a[3]+s*gx[3]+t*gy[3]
            if q <= 0:
                raise ArithmeticError("裁切深度无效")
            u = (a[9]+s*gx[9]+t*gy[9])/q
            v = (a[10]+s*gx[10]+t*gy[10])/q
            lod, alpha = self._filtered(planes, q, u, v)
            if not 0 <= alpha <= 1:
                raise QueryError("INVALID_RESULT", "裁切 Alpha 超出 0 至 1")
            limits = self.record["lod_range"]
            if limits is None:
                self.record["lod_range"] = [lod, lod]
            else:
                limits[0], limits[1] = min(limits[0], lod), max(limits[1], lod)
        coverage = alpha*self.opacity
        if not self.blend:
            coverage = float(coverage > self.threshold)
        self.record["tested_fragments"] += 1
        self.record["discarded_fragments"] += coverage == 0.
        self.record["partial_fragments"] += 0. < coverage < 1.
        self.record["coverage_sum"] += coverage
        return coverage

    def keep(self, planes, x, y):
        return self.sample(planes, x, y) > 0.


def bind_cutouts(rules, owners):
    cache, bound = {}, {}
    for uid, slots in rules.items():
        if uid not in owners:
            _invalid("cutouts.uid", "裁切源必须是目标、显式遮挡对象或所选实例的源网格")
        bound[uid] = {slot: Cutout(uid, owners[uid], slot, rule, cache) for slot, rule in slots.items()}
    return bound
