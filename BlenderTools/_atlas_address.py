"""可见屏幕像素上的图集归属与颜色误差。整数寻址在每个层级的每个抽头上执行。"""

from copy import copy
from functools import lru_cache
from math import floor
from pathlib import Path

from ._atlas_edges import _scan
from ._atlas_footprint import Line
from ._atlas_taps import Measured
from ._atlas_measure import _angle
from ._atlas_mipmaps import _coverage, _tile_reader, _validate_size
from ._core import QueryError
from ._queries import _invalid


def address(uv, mode):
    """供显示和基础纹素归属使用。导数和采样核使用折回前的坐标。"""
    if mode == "REPEAT":
        return [v % 1 for v in uv]
    if mode == "MIRROR":
        return [1-abs(1-v % 2) for v in uv]
    if mode == "CLIP" and any(v < 0 or v >= 1 for v in uv):
        return None
    return [min(1., max(0., v)) for v in uv]


def _index(x, n, mode):
    if 0 <= x < n:
        return x
    if mode == "REPEAT":
        return x % n
    if mode == "MIRROR":
        x %= 2*n
        return min(x, 2*n-1-x)
    if mode == "EXTEND":
        return min(n-1, max(0, x))
    return None


def prepare_maps(maps, size, anisotropy, tolerance, degrees):
    if type(tolerance) is not int or not 0 <= tolerance <= 255:
        _invalid("tolerance", "需要 0 至 255 的整数")
    if type(degrees) not in (int, float) or not 0 <= degrees <= 180:
        _invalid("normal_tolerance_degrees", "需要 0 至 180 度")
    if maps is None:
        return None
    if type(maps) is not dict or not maps or maps.keys()-{"ao", "normal"}:
        _invalid("maps", "需要 ao 或 normal 的图集与回执")
    if anisotropy != 1:
        _invalid("anisotropy", "屏幕串色检查仅模拟各向同性三线性过滤")
    result = {}
    for kind, pair in maps.items():
        if type(pair) is not dict or set(pair) != {"path", "profile"}:
            _invalid("maps", "每张图均需 path 和 profile")
        path, profile = pair["path"], pair["profile"]
        if type(path) is not str or "\0" in path or not Path(path).is_absolute():
            _invalid("maps", "请提供 PNG 的绝对路径")
        owners, w, h, margin, labels, mapping = _coverage(profile)
        if (w, h) != tuple(size):
            _invalid("maps", "图集回执尺寸与 image_size 不一致")
        if result and (owners != core or labels != tags or margin != edge or mapping != members):
            _invalid("maps", "两张贴图的核心、归属、边距必须一致")
        core, tags, edge, members = owners, labels, margin, mapping
        result[kind] = Path(path), profile["png_sha256"], profile["core_sha256"]
    return core, tags, edge, members, result


def _taps(uv, size, lod, mode):
    """在整数边界两侧分别寻址。CLIP 的域外部分保持透明黑，不重新分配权重。"""
    low = floor(lod)
    blend = lod-low
    for level, weight in ((low, 1-blend), (low+1, blend)):
        if not weight:
            continue
        w, h = (max(1, n >> level) for n in size)
        u, v = uv[0]*w-.5, uv[1]*h-.5
        x, y = floor(u), floor(v)
        fx, fy = u-x, v-y
        for i, a in ((x, 1-fx), (x+1, fx)):
            for j, b in ((y, 1-fy), (y+1, fy)):
                if a and b:
                    across = mode == "REPEAT" and (i//w != floor(uv[0]) or j//h != floor(uv[1]))
                    yield (level, _index(i, w, mode), _index(j, h, mode), weight*a*b, across)


def _fixed_taps(uv, size, lod, mode):
    """两层总权重为 256。逐级分配，余数归另一支，保持常量纹理。"""
    low = floor(lod)
    high = floor((lod-low)*256+.5)
    for level, total in ((low, 256-high), (low+1, high)):
        if not total:
            continue
        w, h = max(1, size[0] >> level), max(1, size[1] >> level)
        x, fx = divmod(floor((uv[0]*w-.5)*256+.5), 256)
        y, fy = divmod(floor((uv[1]*h-.5)*256+.5), 256)
        right = (total*fx+128) >> 8
        for i, count in ((x, total-right), (x+1, right)):
            if count:
                top = (count*fy+128) >> 8
                for j, amount in ((y, count-top), (y+1, top)):
                    if amount:
                        yield level, _index(i, w, mode), _index(j, h, mode), amount/256, False


def _repeat_taps(uv, size, lod):
    # 联合贡献不读跨块标记，直接按层折回，保持原有顺序与权重。
    low = floor(lod)
    blend = lod-low
    for level, weight in ((low, 1-blend), (low+1, blend)):
        if not weight:
            continue
        w, h = max(1, size[0] >> level), max(1, size[1] >> level)
        u, v = uv[0]*w-.5, uv[1]*h-.5
        x, y = floor(u), floor(v)
        fx, fy = u-x, v-y
        for i, a in ((x, 1-fx), (x+1, fx)):
            if a:
                yield level, i % w, y % h, weight*a*(1-fy), False
                if fy:
                    yield level, i % w, (y+1) % h, weight*a*fy, False


def _line_taps(line, size, lod, mode):
    # 以中心归属作隔离参照。先累加所有抽头，最后才做供体归一化和法线解码。
    for point in line.points():
        taps = _repeat_taps(point, size, lod) if mode == "REPEAT" else _taps(point, size, lod, mode)
        for level, i, j, weight, across in taps:
            yield level, i, j, weight/line.count, across


def _reader(pixels, tags, size):
    @lru_cache(maxsize=24)
    def layer(level):
        sx, sy = (min(n, 1 << level) for n in size)
        return _tile_reader(pixels, tags, size[0], sx, sy, False), sx*sy

    return layer


def _sample(reader, tag, taps):
    total, kept = [0.]*3, [0.]*3
    own = foreign = blank = seam = border = 0.
    for level, i, j, weight, across in taps:
        if i is None or j is None:
            border += weight
            continue
        read, area = reader(level)
        factor = weight/area
        for key, sums in read(i, j).items():
            fraction = factor*sums[0]
            if key == tag:
                own += fraction
            elif not key:
                blank += fraction
            else:
                foreign += fraction
                if across:
                    seam += fraction
            for c in range(3):
                value = sums[c+1]*factor
                total[c] += value
                if key == tag:
                    kept[c] += value
    return total, ([v/own for v in kept] if own else None), foreign, blank, seam, border


class ScreenCheck:
    """仅保留统计与最坏点。核心标签为零或中心在 CLIP 域外时单列。"""

    def __init__(self, sources, size, mode, tolerance, degrees):
        owners, self.tags, margin, self.members, inputs = sources
        self.size, self.mode = size, mode
        self.readers, self.hashes = {}, {}
        for name, (path, file_id, core_id) in inputs.items():
            buf = dict(labels=self.tags)
            info = _scan(path, owners, *size, margin, 0, 1, buffers=buf)
            if (info["status"] != "PASS" or info["core_sha256"] != core_id
                    or info["png_sha256"] != file_id):
                raise QueryError("ATLAS_CHANGED", "图像、核心或边距与回执不符", map=name)
            self.hashes[name] = file_id
            self.readers[name] = _reader(buf["pixels"], buf["members"], size)
        self.limits = dict(ao=tolerance, normal=degrees)
        self._reset()

    def _reset(self):
        self.peaks, self.seam_peaks = {}, {}
        self.checked = self.excluded = self.clipped = self.invalid = 0
        self.foreign = self.seam = self.background = self.failed = 0
        self.max_level = -1

    def contribution(self, x, y, uv, lod, kernel=None):
        """只向联合覆盖返回合成必需的 AO 与方向读数，省去各子点的独立峰值统计。"""
        line = uv if isinstance(uv, Line) else None
        measured = uv if isinstance(uv, Measured) else None
        folded = address(uv.center if line or measured else uv, self.mode)
        if folded is None:
            return dict(status="CLIPPED")
        w, h = self.size
        tag = self.tags[min(h-1, floor(folded[1]*h))*w+min(w-1, floor(folded[0]*w))]
        if not tag:
            return dict(status="NON_CORE")
        if lod > self.max_level:
            _validate_size(w, h, [lod])
            self.max_level = lod
        out = {}
        taps = (measured.taps if measured else
                tuple(_line_taps(line, self.size, lod, self.mode)) if line
                else tuple(_fixed_taps(uv, self.size, lod, self.mode)) if kernel == "FIXED8_XY"
                else tuple(_repeat_taps(uv, self.size, lod)) if self.mode == "REPEAT"
                else tuple(_taps(uv, self.size, lod, self.mode)))
        for name, reader in self.readers.items():
            own = red = green = blue = r = g = b = 0.
            normal = name == "normal"
            for level, i, j, weight, _ in taps:
                if i is None or j is None:
                    continue
                read, area = reader(level)
                scale = weight/area
                for key, (count, cr, cg, cb) in read(i, j).items():
                    red += cr*scale
                    if normal:
                        green += cg*scale
                        blue += cb*scale
                    if key == tag:
                        own += count*scale
                        r += cr*scale
                        if normal:
                            g += cg*scale
                            b += cb*scale
            if not own:
                out[name] = dict(error=None)
            elif normal:
                out[name] = dict(error=_angle((red, green, blue), (r/own, g/own, b/own)))
            else:
                out[name] = dict(error=abs(red-r/own), actual=(red,), isolated=(r/own,))
        return dict(out, status="FAIL" if any(val["error"] is None or val["error"] > self.limits[k]+1e-9
                                              for k, val in out.items()) else "PASS")

    def measure(self, x, y, uv, lod):
        folded = address(uv, self.mode)
        if folded is None:
            self.clipped += 1
            return dict(status="CLIPPED")
        w, h = self.size
        i, j = min(w-1, floor(folded[0]*w)), min(h-1, floor(folded[1]*h))
        tag = self.tags[j*w+i]
        if not tag:
            self.excluded += 1
            return dict(status="NON_CORE")
        if lod > self.max_level:
            _validate_size(w, h, [lod])
            self.max_level = lod
        taps = tuple(_taps(uv, self.size, lod, self.mode))
        out = dict(texel=[i, j], label=tag)
        failed = invalid = False
        for name, reader in self.readers.items():
            raw, ref, foreign, blank, seam, border = _sample(reader, tag, taps)
            if ref is None:
                error = None
            elif name == "ao":
                error = abs(raw[0]-ref[0])
            else:
                error = _angle(raw, ref)
            invalid |= error is None
            if error is not None:
                failed |= error > self.limits[name]+1e-9
                for peaks in (self.peaks, self.seam_peaks) if seam > 1e-9 else (self.peaks,):
                    if name not in peaks or peaks[name]["error"] < error:
                        peaks[name] = dict(error=error, pixel=[x, y], uv=uv, texel=[i, j], label=tag,
                                           lod=lod, actual=raw, isolated=ref, seam_foreign=seam)
            out[name] = dict(error=error, actual=raw, isolated=ref)
        self.checked += 1
        self.invalid += invalid
        self.foreign += foreign > 1e-9
        self.seam += seam > 1e-9
        self.background += blank+border > 1e-9
        self.failed += failed or invalid
        return dict(out, status="FAIL" if failed or invalid else "PASS", foreign=foreign,
                    seam_foreign=seam, blank=blank, border=border)

    def result(self):
        status = "FAIL" if self.failed else "PASS" if self.checked else "NO_SAMPLES"
        return dict(status=status, filter="TRILINEAR", extension=self.mode, png_sha256=self.hashes,
                    scope="ISLAND" if self.members is not None else "MEMBER",
                    checked_pixels=self.checked, non_core_pixels=self.excluded, clipped_pixels=self.clipped,
                    foreign_pixels=self.foreign, seam_foreign_pixels=self.seam,
                    background_pixels=self.background, invalid_pixels=self.invalid,
                    failed_pixels=self.failed, peaks=self.peaks, seam_peaks=self.seam_peaks,
                    limits=self.limits)


class OffsetReview:
    """按同一可见像素对照额外的离散层级。共享只读纹素和层级缓存，分开累计结果。"""

    def __init__(self, base, offsets):
        self.base = base
        self.last = max(base.size).bit_length()-1
        self.variants = {}
        for bias in offsets:
            other = copy(base)
            other._reset()
            self.variants[bias] = other
        self.extra = 0

    def measure(self, x, y, uv, lod):
        primary = self.base.measure(x, y, uv, lod)
        failed = []
        self.latest = {}
        for bias, check in self.variants.items():
            shifted = min(self.last, max(0., lod+bias))
            self.latest[bias] = check.measure(x, y, uv, shifted)
            if self.latest[bias]["status"] == "FAIL":
                failed.append(bias)
        if primary["status"] not in ("PASS", "FAIL"):
            return primary
        self.extra += bool(failed) and primary["status"] == "PASS"
        primary["failed_offsets"] = failed
        return primary

    def result(self):
        result = self.base.result()
        result["offset_review"] = dict(
            extra_failed_pixels=self.extra, any_failed_pixels=self.base.failed+self.extra,
            samples=[dict(offset=bias, **check.result()) for bias, check in self.variants.items()])
        return result
