"""按当前视图层的求值网格读取单对象相机投影及纹理 LOD。"""

from array import array
from fractions import Fraction
from math import ceil, hypot, isfinite

from ._atlas_projection import _axes, _lod, footprint, interpolate, project, spans
from ._core import QueryError, check_time, checked
from ._geometry import mesh_view
from ._materials import resolve
from ._plans import _validate_uid
from ._queries import _host, _invalid, _ref
from ._shaders import _text

_MAX_PIXELS = 8_388_608
_MAX_TRIANGLES = 100_000


def _pixels(triangles, size):
    w, h = size
    owners = array("i", [-1])*(w*h)
    depths = array("d", [float("inf")])*(w*h)
    lookup = {}
    visits = 0
    for index, clip, uv, positions in checked(triangles):
        if not all(isfinite(x) for rows in (clip, uv, positions) for row in rows for x in row):
            raise QueryError("INVALID_RESULT", "投影输入含非有限坐标", triangle=index)
        result = project(clip, uv, size, positions)
        if result is None:
            continue
        poly, planes = result
        a, gx, gy = planes
        for y, start, end in checked(spans(poly, size)):
            visits += end-start
            if visits > 8*_MAX_PIXELS:
                raise QueryError("LIMIT_EXCEEDED", "投影像素累计访问过多", visits=visits)
            exact = isinstance(a[0], Fraction)
            base = a[2]+((Fraction(2*y+1, 2) if exact else y+.5)-a[1])*gy[2]
            for x in range(start, end):
                k = y*w+x
                z = float(base+((Fraction(2*x+1, 2) if exact else x+.5)-a[0])*gx[2])
                if z < depths[k]:
                    depths[k], owners[k] = z, index
                    lookup[index] = planes
    return lookup, owners, visits


def _summary(triangles, size, image_size, anisotropy, probes):
    lookup, owners, visits = _pixels(triangles, size)
    samples = {p: dict(pixel=list(p), hit=False) for p in probes}
    last = max(image_size).bit_length()-1
    bins = [0]*(last+1)
    lo = hi = near = far = None
    degenerate = 0
    constant = {}
    for k, index in enumerate(owners):
        if k % 1024 == 0:
            check_time()
        if index < 0:
            continue
        y, x = divmod(k, size[0])
        planes = lookup[index]
        if index in constant:
            # 只有倒数深度在整个面上恒定时，才可复用导数和层级。
            lod, minor = constant[index]
            a, gx, gy = planes
            s, t = x+.5-a[0], y+.5-a[1]
            dist = hypot(a[6]+gx[6]*s+gy[6]*t, a[7]+gx[7]*s+gy[7]*t, a[8]+gx[8]*s+gy[8]*t)/a[3]
            pos = None
        else:
            pos = interpolate(planes, x+.5, y+.5)
            major, minor, _, _ = _axes(pos["dx"], pos["dy"], image_size)
            lod = _lod(max(minor, major/anisotropy), last)
            dist = pos["distance"]
            if planes[1][3] == planes[2][3] == 0 and not isinstance(planes[0][0], Fraction):
                constant[index] = lod, minor
        bins[int(lod)] += 1
        degenerate += minor == 0.
        near = dist if near is None else min(near, dist)
        far = dist if far is None else max(far, dist)
        if (x, y) in samples or lo is None or lod < lo["lod"] or lod > hi["lod"]:
            if pos is None:
                pos = interpolate(planes, x+.5, y+.5)
            row = dict(pixel=[x, y], hit=True, triangle=index, **pos,
                       **footprint(pos["dx"], pos["dy"], image_size, anisotropy))
            if (x, y) in samples:
                samples[x, y] = row
            if lo is None or lod < lo["lod"]:
                lo = row
            if hi is None or lod > hi["lod"]:
                hi = row
    count = sum(bins)
    return dict(covered_pixels=count, coverage=count/len(owners), raster_visits=visits,
                lod_range=[lo["lod"], hi["lod"]] if count else None, lod_floor_pixels=bins,
                distance_range=[near, far] if count else None, degenerate_pixels=degenerate,
                minimum=lo, maximum=hi, samples=[samples[p] for p in probes])


def _review(lod_range, image_size, padding):
    """可直接传给连续三线性检查的参数。只按层级复核，不模拟多抽头过滤。"""
    if lod_range is None:
        return None
    low = max(0., lod_range[0]-padding)
    high = min(float(max(image_size).bit_length()-1), lod_range[1]+padding)
    for n in image_size:
        for _ in range(ceil(high)):
            if n > 1 and n % 2:
                return None
            n = max(1, n//2)
    return dict(levels=[low, high] if high > low else [low], continuous_lod=high > low,
                filters=["TRILINEAR"], sample_domain="CONTINUOUS")


def _triangles(mesh, layer, view, projection):
    for i, tri in enumerate(mesh.loop_triangles):
        eye = [view @ mesh.vertices[j].co for j in tri.vertices]
        clip = [tuple(projection @ v.to_4d()) for v in eye]
        uv = [tuple(layer.uv[j].vector) for j in tri.loops]
        yield i, clip, uv, eye


def _pair(key, pair, minimum):
    if (type(pair) not in (list, tuple) or len(pair) != 2
            or any(type(v) is not int or not minimum <= v <= 65536 for v in pair)):
        _invalid(key, "需要两个范围内的整数")
    return tuple(pair)


def atlas_projection(*, uid, layer, image_size, camera_uid=None, anisotropy=1, probes=(), lod_padding=0.):
    """按相机距离、屏幕覆盖与 UV 导数估算纹理 LOD，统计单个求值网格的前层像素。

    默认取场景相机。左下角像素为 [0,0]。distance 为眼空间直线距离，depth 为轴向深度。
    lod_range 与 lod_floor_pixels 按全部覆盖像素中心统计，未命中时范围为空。
    lod_padding 在两端各扩展指定层数，仅用于 trilinear_review。后者可展开传给
    atlas_mipmaps 或 atlas_spacing，作为三线性参照。无覆盖或不能整除缩小时为 None。
    """
    _validate_uid("uid", uid)
    _text("layer", layer)
    if camera_uid is not None:
        _validate_uid("camera_uid", camera_uid)
    image_size = _pair("image_size", image_size, 1)
    if type(anisotropy) is not int or anisotropy not in (1, 2, 4, 8, 16):
        _invalid("anisotropy", "请选择 1、2、4、8 或 16")
    if type(probes) not in (list, tuple) or len(probes) > 32:
        _invalid("probes", "最多支持 32 个屏幕像素")
    if type(lod_padding) not in (int, float) or not 0 <= lod_padding <= 16:
        _invalid("lod_padding", "需要 0 至 16 的有限数")
    probes = tuple(_pair("probes", p, 0) for p in probes)

    def read():
        bpy, scene, current = _host()
        obj = resolve(current.objects, uid, "OBJECT")
        if obj.type != "MESH":
            raise QueryError("WRONG_TYPE", "目标必须是网格对象")
        camera = scene.camera if camera_uid is None else resolve(current.objects, camera_uid, "OBJECT")
        if camera is None or camera.type != "CAMERA" or camera.name not in current.objects:
            raise QueryError("NO_CAMERA", "需要当前视图层中的相机")
        r = scene.render
        size = [v*r.resolution_percentage//100 for v in (r.resolution_x, r.resolution_y)]
        w, h = size
        if not w*h or w*h > _MAX_PIXELS or max(size) > 65536:
            raise QueryError("LIMIT_EXCEEDED", "分辨率超出投影预算", size=size)
        if any(x >= w or y >= h for x, y in probes):
            _invalid("probes", "像素坐标超出当前输出分辨率")
        if r.use_border or r.use_multiview:
            raise QueryError("UNSUPPORTED", "仅支持无渲染边界的单视图")
        with mesh_view(bpy, current, obj, "EVALUATED") as evaluated:
            graph = bpy.context.evaluated_depsgraph_get()
            cam = camera.evaluated_get(graph)
            if not cam.is_evaluated or cam.original != camera or cam.data.type not in ("PERSP", "ORTHO"):
                raise QueryError("UNSUPPORTED", "需要可求值的透视或正交相机")
            projection = cam.calc_matrix_camera(graph, x=w, y=h,
                                                scale_x=r.pixel_aspect_x, scale_y=r.pixel_aspect_y)
            try:
                view = cam.matrix_world.normalized().inverted() @ evaluated.owner.matrix_world
            except ValueError as exc:
                raise QueryError("INVALID_RESULT", "相机矩阵不可逆") from exc
            data = evaluated.data
            uv = evaluated.uv_layer(layer)
            data.calc_loop_triangles()
            count = len(data.loop_triangles)
            if count > _MAX_TRIANGLES:
                raise QueryError("LIMIT_EXCEEDED", "超出求值三角形预算", triangles=count)
            try:
                stats = _summary(_triangles(data, uv, view, projection), size, image_size, anisotropy, probes)
            except ArithmeticError as exc:
                raise QueryError("INVALID_RESULT", "无法稳定计算投影") from exc
            return dict(scene=_ref(scene), view_layer=current.name, frame=scene.frame_current,
                        subframe=scene.frame_subframe, camera=_ref(camera), camera_type=cam.data.type,
                        object=_ref(obj), source="EVALUATED", scope="VIEWPORT_SINGLE_MESH",
                        layer=layer, triangles=count, size=size, image_size=list(image_size),
                        anisotropy=anisotropy, model="SVD_LIMITED", lod_padding=lod_padding,
                        trilinear_review=_review(stats["lod_range"], image_size, lod_padding), **stats)

    return read
