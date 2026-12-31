"""显式的硬裁切策略。逐片元检测，不重写材质或推断任意着色图。"""

from array import array
from math import floor, isfinite

from ._atlas_address import _index
from ._atlas_mapping import trace_mask, validate_texture
from ._core import QueryError, check_time
from ._plans import _validate_uid
from ._queries import _invalid
from ._shaders import _text


def validate_cutouts(rows):
    if type(rows) not in (list, tuple) or len(rows) > 64:
        _invalid("cutouts", "最多 64 个源对象与材质槽组合")
    rules = {}
    for row in rows:
        if (type(row) is not dict or not {"uid", "slot"} <= row.keys()
                or row.keys()-{"uid", "slot", "opacity", "threshold", "layer", "node", "path", "dynamic"}):
            _invalid("cutouts", "需要源对象 uid、slot 及裁切参数")
        uid, slot = row["uid"], row["slot"]
        _validate_uid("cutouts.uid", uid)
        if type(slot) is not int or slot < 0 or slot in rules.get(uid, {}):
            _invalid("cutouts.slot", "需要非负整数，每个源对象的同一材质槽只能声明一次")
        opacity, threshold = row.get("opacity", 1.), row.get("threshold", .5)
        if any(type(n) not in (float, int) or not 0 <= n <= 1 for n in (opacity, threshold)):
            _invalid("cutouts", "opacity 和 threshold 必须在 0 至 1 之间")
        layer = row.get("layer")
        spec = None
        if "node" in row:
            _text("cutouts.layer", layer)
            spec = validate_texture({k: row[k] for k in ("slot", "node", "path", "dynamic") if k in row})
        elif "opacity" not in row or row.keys() & {"layer", "path", "dynamic"}:
            _invalid("cutouts", "常量裁切只给 opacity 和可选 threshold，贴图裁切需要 node 和 layer")
        rules.setdefault(uid, {})[slot] = (opacity, threshold, layer, spec)
    return rules


def _sample(alpha, w, h, u, v, mode, linear):
    if not (isfinite(u) and isfinite(v)):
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
        if n + sum(len(buf) for buf in cache.values()) > 8_388_608:
            raise QueryError("LIMIT_EXCEEDED", "独立裁切图像合计超过 8388608 像素")
        rgba = array("f", [0.])*(4*n)
        image.pixels.foreach_get(rgba)
        check_time()
        cache[uid] = rgba[3::4]
    return cache[uid]


class Cutout:
    def __init__(self, uid, owner, slot, rule, cache):
        self.opacity, self.threshold, self.layer, spec = rule
        if slot >= len(owner.material_slots):
            raise QueryError("NOT_FOUND", "裁切材质槽不存在", uid=uid, slot=slot)
        self.trace = None
        if spec is not None:
            self.trace, image = trace_mask(owner, spec, self.layer)
            if self.trace["interpolation"] not in ("Closest", "Linear"):
                raise QueryError("UNSUPPORTED", "裁切图像仅支持 Closest 或 Linear")
            self.linear = self.trace["interpolation"] == "Linear"
            self.mode = self.trace["extension"]
            self.alpha = _plane(image, cache)
            self.w, self.h = image.size
        self.record = dict(uid=uid, slot=slot, opacity=self.opacity, threshold=self.threshold,
                           texture=self.trace, tested_fragments=0, discarded_fragments=0)

    def keep(self, planes, x, y):
        alpha = 1.
        if self.trace:
            # 最后两列是独立掩码的 UV / W，与目标图集坐标分开做透视校正。
            a, gx, gy = planes
            s, t = x-a[0], y-a[1]
            q = a[3]+s*gx[3]+t*gy[3]
            if q <= 0:
                raise ArithmeticError("裁切深度无效")
            u = float((a[9]+s*gx[9]+t*gy[9])/q)
            v = float((a[10]+s*gx[10]+t*gy[10])/q)
            alpha = _sample(self.alpha, self.w, self.h, u, v, self.mode, self.linear)
            if not 0 <= alpha <= 1:
                raise QueryError("INVALID_RESULT", "裁切 Alpha 超出 0 至 1")
        self.record["tested_fragments"] += 1
        if alpha*self.opacity > self.threshold:
            return True
        self.record["discarded_fragments"] += 1
        return False


def bind_cutouts(rules, owners):
    cache, bound = {}, {}
    for uid, slots in rules.items():
        if uid not in owners:
            _invalid("cutouts.uid", "裁切源必须是目标、显式遮挡对象或所选实例的源网格")
        bound[uid] = {slot: Cutout(uid, owners[uid], slot, rule, cache) for slot, rule in slots.items()}
    return bound
