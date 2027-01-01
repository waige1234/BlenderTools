"""显式硬裁切或 Alpha 混合。按遮罩自己的导数采样，不改材质。"""

from array import array
from fractions import Fraction
from math import atan2, ceil, cos, floor, fsum, isfinite, sin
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
    anisotropy: int
    grid: int
    width: float
    spec: object


class _AnimatedMask(NamedTuple):
    texture: object
    opacity_node: str


def validate_cutouts(rows):
    if type(rows) not in (list, tuple) or len(rows) > 64:
        _invalid("cutouts", "最多 64 个源对象与材质槽组合")
    rules = {}
    for row in rows:
        if (type(row) is not dict or not {"uid", "slot"} <= row.keys()
                or row.keys()-{"uid", "slot", "opacity", "threshold", "layer", "node", "path", "dynamic", "opacity_node",
                              "mode", "filter", "lod_bias", "anisotropy", "coverage_grid", "coverage_width"}):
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
        if type(filtering) is not str or filtering not in ("BASE", "NEAREST_MIP", "TRILINEAR", "ANISOTROPIC"):
            _invalid("cutouts.filter", "仅支持 BASE、NEAREST_MIP、TRILINEAR 或 ANISOTROPIC")
        limit = row.get("anisotropy", 4 if filtering == "ANISOTROPIC" else 1)
        if filtering == "ANISOTROPIC":
            if type(limit) is not int or limit not in (2, 4, 8, 16):
                _invalid("cutouts.anisotropy", "遮罩各向异性倍率应为 2、4、8 或 16")
        elif "anisotropy" in row:
            _invalid("cutouts.anisotropy", "仅 ANISOTROPIC 接受倍率")
        grid, width = row.get("coverage_grid", 1), row.get("coverage_width", 1.)
        if mode != "CLIP" and row.keys() & {"coverage_grid", "coverage_width"}:
            _invalid("cutouts", "仅 CLIP 接受裁切覆盖采样")
        if type(grid) is not int or grid not in (1, 2, 4, 8):
            _invalid("cutouts.coverage_grid", "裁切覆盖格数应为 1、2、4 或 8")
        if type(width) not in (float, int) or not 0 < width <= 1 or (grid == 1 and width != 1):
            _invalid("cutouts.coverage_width", "覆盖采样宽度须在 (0, 1] 内，单点时只能为 1")
        if type(bias) not in (int, float) or not -2 <= bias <= 2 or (bias and filtering == "BASE"):
            _invalid("cutouts.lod_bias", "需要 -2 至 2 的数值，基础层不能使用非零偏移")
        layer = row.get("layer")
        spec = None
        if "node" in row:
            _text("cutouts.layer", layer)
            spec = validate_texture({k: row[k] for k in ("slot", "node", "path", "dynamic") if k in row})
        elif "opacity" not in row or row.keys() & {"layer", "path", "dynamic"} or filtering != "BASE":
            _invalid("cutouts", "常量遮罩需要 opacity，贴图及缩小过滤需要 node 和 layer")
        gain = row.get("opacity_node")
        if "opacity_node" in row:
            _text("cutouts.opacity_node", gain)
            if not spec or spec.path or not spec.dynamic or "opacity" in row:
                _invalid("cutouts.opacity_node", "需要根层动态图像节点，不能同时指定固定 opacity")
            spec = _AnimatedMask(spec, gain)
        rules.setdefault(uid, {})[slot] = _Rule(opacity, threshold, layer, filtering, bias, limit, grid, width, spec)
    return rules


def _sample(alpha, w, h, u, v, mode, linear):
    if not (isfinite(u*w) and isfinite(v*h)):
        raise QueryError("INVALID_RESULT", "裁切坐标无效")

    # 长轴抽头与子样本都可能跨缝，重复寻址只需计算两列和两行。
    if linear and mode == "REPEAT":
        x, y = u*w-.5, v*h-.5
        i, j = floor(x), floor(y)
        a, b = x-i, y-j
        left, right = i % w, (i+1) % w
        bottom, top = j % h*w, (j+1) % h*w
        return ((1-b)*((1-a)*alpha[bottom+left]+a*alpha[bottom+right])
                + b*((1-a)*alpha[top+left]+a*alpha[top+right]))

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


_CENTER = ((0., 0.),)


def _aniso_kernel(dx, dy, image_size, anisotropy=4, lod_bias=0.):
    """独立遮罩的导数单位为 UV / 像素。返回层级和沿主轴等距分布的 UV 偏移。"""
    if not all(map(isfinite, (*dx, *dy))):
        raise QueryError("INVALID_RESULT", "遮罩导数无效")
    major, minor, diff, cross = _axes(dx, dy, image_size)
    if not (isfinite(major) and isfinite(minor)):
        raise QueryError("INVALID_RESULT", "遮罩足迹无效")
    width = max(minor, major/anisotropy)
    lod = _lod(width*2**lod_bias, max(image_size).bit_length()-1)
    # 偏移只影响层级。放大时不为小于一个纹素的宽度额外布点。
    count = min(anisotropy, max(1, ceil(major/max(1., width)-1e-7)))
    if count == 1:
        return lod, _CENTER
    if cross:
        angle = atan2(cross, diff)/2
        x, y = cos(angle), sin(angle)
    else:
        x, y = (1., 0.) if diff >= 0 else (0., 1.)
    du, dv = x*major/image_size[0], y*major/image_size[1]
    offsets = tuple((s*du, s*dv) for i in range(count) for s in [((2*i+1)-count)/(2*count)])
    return lod, offsets


def _aniso_sample(levels, image_size, u, v, extension, kernel):
    """每个抽头独立寻址和三线性过滤。levels 为逐层行优先的一维 Alpha 数组。"""
    lod, taps = kernel
    level = floor(lod)
    w, h = max(1, image_size[0] >> level), max(1, image_size[1] >> level)

    def read(s, t):
        alpha = _sample(levels[level], w, h, s, t, extension, True)
        if level != lod:
            high = _sample(levels[level+1], max(1, w//2), max(1, h//2), s, t, extension, True)
            alpha += (high-alpha)*(lod-level)
        if not 0 <= alpha <= 1:
            raise QueryError("INVALID_RESULT", "遮罩 Alpha 超出 0 至 1")
        return alpha

    if taps is _CENTER:
        return read(u, v)
    return fsum(read(u+du, v+dv) for du, dv in taps)/len(taps)


def _gain(tree, texture, name):
    node = tree.nodes.get(name)
    if node is None or node.type != "MATH" or node.operation != "MULTIPLY" or node.mute:
        raise QueryError("UNSUPPORTED", "遮罩强度需要未静音的乘法节点", node=name)
    alpha, gain = node.inputs[:2]
    links = list(alpha.links)
    if (len(links) != 1 or not links[0].is_valid or links[0].is_muted or gain.is_linked
            or links[0].from_node.name != texture or links[0].from_socket.identifier != "Alpha"):
        raise QueryError("UNSUPPORTED", "要求指定图像 Alpha 直连第一输入，第二输入为未连接的强度")
    value = gain.default_value
    if not 0 <= value <= 1:
        raise QueryError("INVALID_RESULT", "当前帧遮罩强度超出 0 至 1")
    return value


class Cutout:
    def __init__(self, uid, owner, slot, rule, cache):
        if len(rule) == 4:
            rule = (*rule[:3], "BASE", 0., rule[-1])
        if len(rule) == 6:
            rule = _Rule(*rule[:-1], 1, 1, 1., rule[-1])
        (self.opacity, self.threshold, self.layer, self.filter, self.bias,
         self.anisotropy, grid, width, spec) = rule
        gain = None
        if isinstance(spec, _AnimatedMask):
            spec, gain = spec
        self.blend = self.threshold is None
        self.requires_layers = self.blend or grid > 1
        self.offsets = tuple(width*((i+.5)/grid-.5) for i in range(grid)) if grid > 1 else ()
        self._last_planes = None
        if slot >= len(owner.material_slots):
            raise QueryError("NOT_FOUND", "裁切材质槽不存在", uid=uid, slot=slot)
        self.trace = None
        if spec is not None:
            self.trace, image = trace_mask(owner, spec, self.layer)
            if gain:
                tree = owner.material_slots[slot].material.node_tree
                self.opacity = _gain(tree, spec.node, gain)
                self.trace["opacity_node"] = gain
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
                           lod_range=None, partial_fragments=0, coverage_sum=0.,
                           anisotropy=self.anisotropy, taps_range=None, tap_count=0,
                           coverage_grid=grid, coverage_width=width, center_disagreements=0, center_coverage_sum=0.)

    @staticmethod
    def _derivatives(gx, gy, q, u, v):
        dx = float((gx[9]-gx[3]*u)/q), float((gx[10]-gx[3]*v)/q)
        dy = float((gy[9]-gy[3]*u)/q), float((gy[10]-gy[3]*v)/q)
        return dx, dy

    def _kernel(self, planes, q, u, v, derivatives):
        if self._last_planes is planes:
            return self._last_kernel
        _, gx, gy = planes
        dx, dy = derivatives or self._derivatives(gx, gy, q, u, v)
        lod, taps = _aniso_kernel(dx, dy, (self.w, self.h), self.anisotropy, self.bias)
        if self.filter == "NEAREST_MIP":
            lod = float(floor(lod+.5))
        while len(self.chain) <= ceil(lod):
            last = len(self.chain)-1
            self.chain.append(_reduce(self.chain[-1], max(1, self.w >> last), max(1, self.h >> last)))
        if gx[3] == gy[3] == 0:
            self._last_planes, self._last_kernel = planes, (lod, taps)
        return lod, taps

    def _alpha(self, planes, s, t, cache=None):
        # 最后两列是独立遮罩的 UV / W。每个位置都先除以自己的倒数深度。
        a, gx, gy = planes
        q = a[3]+s*gx[3]+t*gy[3]
        if q <= 0:
            raise QueryError("INVALID_RESULT", "遮罩采样位置的倒数深度无效")
        u = (a[9]+s*gx[9]+t*gy[9])/q
        v = (a[10]+s*gx[10]+t*gy[10])/q
        basic = self.filter == "BASE"
        derivatives = None
        if cache is not None:
            # 同一子点、相同坐标与导数才复用抽头。透明系数与裁切阈值在复用后应用。
            if not basic:
                derivatives = self._derivatives(gx, gy, q, u, v)
            key = (id(self.chain), self.mode, self.linear, self.filter, self.anisotropy, self.bias,
                   float(u), float(v), derivatives)
            if key in cache:
                return cache[key]*self.opacity
        lod, taps = (0., _CENTER) if basic else self._kernel(planes, q, u, v, derivatives)
        if basic:
            alpha = _sample(self.alpha, self.w, self.h, float(u), float(v), self.mode, self.linear)
            if not 0 <= alpha <= 1:
                raise QueryError("INVALID_RESULT", "裁切 Alpha 超出 0 至 1")
        else:
            alpha = _aniso_sample(self.chain, (self.w, self.h), float(u), float(v), self.mode, (lod, taps))
        count = len(taps)
        if cache is not None:
            cache[key] = alpha
        self.record["tap_count"] += count
        if cache is not None:
            return alpha*self.opacity
        for field, value in (("lod_range", lod), ("taps_range", count)):
            limits = self.record[field]
            if limits is None:
                self.record[field] = [value, value]
            elif value < limits[0]:
                limits[0] = value
            elif value > limits[1]:
                limits[1] = value
        return alpha*self.opacity

    def sample(self, planes, x, y):
        """CLIP 子采样逐点判阈值后求平均。只检查遮罩，沿用像素中心的几何归属。"""
        center = self.opacity
        if self.trace:
            s, t = x-planes[0][0], y-planes[0][1]
            if self.anisotropy > 1 or self.offsets:
                check_time()
            center = self._alpha(planes, s, t)
        if not self.blend:
            center = float(center > self.threshold)
        coverage = center
        if self.trace and self.offsets:
            offsets = self.offsets
            if isinstance(s, Fraction):
                offsets = tuple(map(Fraction, offsets))
            hits = 0
            for dy in offsets:
                check_time()
                for dx in offsets:
                    hits += self._alpha(planes, s+dx, t+dy) > self.threshold
            coverage = hits/len(offsets)**2
        self.record["center_coverage_sum"] += center
        self.record["center_disagreements"] += coverage != center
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
