"""按实际归属比较图集采样。颜色空间转换先于过滤，方向比较先于 RGB8 量化。"""

from math import atan2, degrees, floor, sqrt


def _decode(code):
    v = code/255
    return v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4


_LINEAR = tuple(_decode(i) for i in range(256))


def _encode(value):
    v = 12.92*value if value <= .0031308 else 1.055*value**(1/2.4)-.055
    return min(255, max(0, floor(255*v+.5)))


def _rgb(sums, count, srgb):
    if srgb:
        return [_encode(sums[j]/count) for j in (3, 4, 5)]
    return [floor(sums[j]/count+.5) for j in range(3)]


def _angle(a, b):
    """以未量化的编码值解包 XYZ。长度不超过单次 8 位量化的最大不确定度时方向不可靠。"""
    x, y, z = (v-127.5 for v in a)
    u, v, w = (t-127.5 for t in b)
    if min(x*x+y*y+z*z, u*u+v*v+w*w) <= .75:
        return None
    sine = sqrt((y*w-z*v)**2+(z*u-x*w)**2+(x*v-y*u)**2)
    return degrees(atan2(sine, x*u+y*v+z*w))


def _error(a, b):
    return max(abs(x-y) for x, y in zip(a, b))


class Measure:
    def __init__(self, options, items, mapping, pixels, width):
        self.options = options
        self.items = items
        self.mapping = mapping
        self.pixels = pixels
        self.width = width
        self.linear = options["color_space"] == "SRGB" or options["compare_color_spaces"]
        self.normal = options["color_space"] == "NORMAL"
        self.source = options["normal_reference"] == "SOURCE"
        self.convention = "normal_y" in options
        self.interior = self.source or options["compare_color_spaces"] or self.convention
        self.limit = options["limit"]
        self.num_items = 0

    def row(self, level, mode, w, h, core):
        result = dict(level=level, filter=mode, size=[w, h], checked_pixels=core,
                      risk_pixels=0, foreign_pixels=0, background_pixels=0, contaminated_pixels=0,
                      max_foreign_weight=0.0, max_background_weight=0.0, max_error=0, worst=None)
        if self.mapping:
            result.update(same_object_pixels=0, max_same_object_weight=0.0, pairs={})
        if self.normal:
            result.update(max_angle_degrees=0., invalid_normals=0, angle_worst=None, rgb_error_pixels=0)
        if self.convention:
            result.update(convention_error_pixels=0, max_convention_degrees=0.,
                          invalid_conventions=0, convention_worst=None)
        if self.options["compare_color_spaces"]:
            result.update(max_space_error=0, space_error_pixels=0, space_worst=None)
        if self.options["points"]:
            result["samples"] = []
        return result

    def resolve(self, tag):
        if self.mapping:
            member, island = self.mapping[tag-1]
            return member-1, island
        return tag-1, None

    def probe(self, row, taps, owner, x, y, *, sample_only=False):
        member, island = self.resolve(owner)
        counts = own = blank = same = 0
        rgb, own_rgb = [0]*6, [0]*6
        foreign, siblings = set(), set()
        for colors, weight in taps:
            for label, values in colors.items():
                size = weight*values[0]
                counts += size
                if label == owner:
                    own += size
                elif not label:
                    blank += size
                else:
                    other, other_island = self.resolve(label)
                    if other == member:
                        siblings.add(other_island)
                        same += size
                    else:
                        foreign.add(other)
                for j in range(len(values)-1):
                    v = weight*values[j+1]
                    rgb[j] += v
                    if label == owner:
                        own_rgb[j] += v
        risk = bool(foreign or siblings or blank)
        if not (risk or sample_only or self.interior):
            return
        srgb = self.options["color_space"] == "SRGB"
        actual, expected = _rgb(rgb, counts, srgb), _rgb(own_rgb, own, srgb)
        error = _error(actual, expected)
        cross = max(0, counts-own-blank-same) if foreign else 0
        sample = dict(level=row["level"], filter=row["filter"], pixel=[x, y], member=member,
                      foreign_members=sorted(foreign), foreign_weight=cross/counts, background_weight=blank/counts,
                      actual=actual, owner_only=expected, max_error=error)
        if self.mapping:
            sample.update(island=island, other_islands=sorted(siblings), same_object_weight=same/counts)
        fail = error > self.options["tolerance"]
        if self.options["compare_color_spaces"]:
            raw, converted = _rgb(rgb, counts, False), _rgb(rgb, counts, True)
            space_error = _error(raw, converted)
            sample.update(raw=raw, srgb=converted, space_error=space_error)
        if self.normal:
            value = [rgb[j]/counts for j in range(3)]
            isolated = [own_rgb[j]/own for j in range(3)]
            start = 3*(x+y*self.width)
            source = list(self.pixels[start:start+3])
            angle = _angle(value, source if self.source else isolated)
            sample.update(angle_degrees=angle, source=source)
            fail = angle is None or angle > self.options["normal_tolerance_degrees"]
        if self.convention:
            # 用同一个过滤向量分别解码，单独隔离接收端符号与贴图约定的差异。
            x0, y0, z0 = value
            y1 = 255-y0 if self.options["normal_y"] != self.options["receiver_y"] else y0
            delta = _angle(value, (x0, y1, z0))
            sample["convention_degrees"] = delta
            if not sample_only:
                row["convention_error_pixels"] += delta is None or delta > self.options["normal_tolerance_degrees"]
                if delta is None:
                    if not row["invalid_conventions"]:
                        row["convention_worst"] = sample
                    row["invalid_conventions"] += 1
                elif delta > row["max_convention_degrees"]:
                    row["max_convention_degrees"] = delta
                    if not row["invalid_conventions"]:
                        row["convention_worst"] = sample
        if sample_only:
            return sample

        if self.mapping:
            row["same_object_pixels"] += bool(siblings)
            row["max_same_object_weight"] = max(row["max_same_object_weight"], same/counts)
            for other in siblings:
                key = (member, island, other)
                pairs = row["pairs"]
                if key not in pairs:
                    pairs[key] = dict(member=member, island=island, other_island=other, pixels=0, pixel=[x, y])
                pairs[key]["pixels"] += 1
        if self.normal:
            row["rgb_error_pixels"] += error > self.options["tolerance"]
            row["invalid_normals"] += angle is None
            if angle is None or angle > row["max_angle_degrees"]:
                if not row["invalid_normals"] or row["invalid_normals"] == 1 and angle is None:
                    row["angle_worst"] = sample
                if angle is not None:
                    row["max_angle_degrees"] = angle
        if self.options["compare_color_spaces"]:
            row["space_error_pixels"] += space_error > self.options["tolerance"]
            if space_error > row["max_space_error"]:
                row.update(max_space_error=space_error, space_worst=sample)
        row["risk_pixels"] += risk
        row["foreign_pixels"] += bool(foreign)
        row["background_pixels"] += bool(blank)
        row["contaminated_pixels"] += fail
        row["max_foreign_weight"] = max(row["max_foreign_weight"], cross/counts)
        row["max_background_weight"] = max(row["max_background_weight"], blank/counts)
        if risk and (row["worst"] is None or error > row["max_error"]):
            row.update(worst=sample, max_error=error)
        if risk or fail:
            self.num_items += 1
            if len(self.items) < self.limit:
                self.items.append(sample)

    def finish(self, row):
        if self.mapping:
            pairs = row.pop("pairs")
            keys = sorted(pairs, key=lambda k: (-pairs[k]["pixels"], k))
            row.update(island_pairs=[pairs[k] for k in keys[:self.limit]], pair_count=len(keys),
                       pairs_truncated=len(keys) > self.limit)
        warning = row["risk_pixels"] or row.get("space_error_pixels")
        failed = row["contaminated_pixels"] or row.get("convention_error_pixels")
        row["status"] = "FAIL" if failed else "RISK" if warning else "PASS"
