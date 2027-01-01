"""按当前视图层的求值网格读取相机遮挡、材质纹理投影与 LOD。"""

from array import array
from fractions import Fraction
from math import ceil, hypot, isfinite

from ._atlas_calibration import AdaptiveReview, select_device
from ._atlas_address import OffsetReview, address, prepare_maps, ScreenCheck
from ._atlas_blend import Composite, Layers
from ._atlas_cutouts import bind_cutouts, validate_cutouts
from ._atlas_device_readings import compare_devices, validate_devices
from ._atlas_receiver import check_frame, guard
from ._atlas_subpixels import EdgeStudy, validate_edges
from ._atlas_joint_coverage import JointCoverage
from ._atlas_instances import collect_instances, validate_instancers
from ._atlas_mapping import trace_texture, validate_texture
from ._atlas_projection import _axes, _lod, footprint, interpolate, project, spans
from ._core import QueryError, check_time, checked
from ._geometry import mesh_view
from ._materials import resolve
from ._plans import _validate_uid
from ._queries import _host, _invalid, _ref
from ._shaders import _text

_MAX_PIXELS = 8_388_608
_MAX_TRIANGLES = 100_000


def _pixels(triangles, size, blockers=(), layers=None, joint=None):
    w, h = size
    owners = array("i", [-1])*(w*h)
    depths = array("d", [float("inf")])*(w*h) if layers is None else None
    lookup = {}
    visits = 0

    def surfaces():
        for item in triangles:
            yield False, item
        # 先完成目标所有材质槽的自遮挡，再扫描外部几何。
        for item in blockers:
            yield True, item

    for other, triangle in checked(surfaces()):
        index, clip, uv, positions = triangle[:4]
        cut = triangle[4] if len(triangle) > 4 else None
        if not all(isfinite(x) for rows in (clip, uv, positions) for row in rows for x in row):
            raise QueryError("INVALID_RESULT", "投影输入含非有限坐标", triangle=index)
        result = project(clip, uv, size, positions)
        if result is None:
            continue
        poly, planes = result
        if joint:
            joint.add(index, poly, planes, cut)
        surface = tuple(row[:9] for row in planes) if cut else planes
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
                alpha = 1.
                if cut:
                    cx, cy = (Fraction(2*x+1, 2), Fraction(2*y+1, 2)) if exact else (x+.5, y+.5)
                    alpha = cut.sample(planes, cx, cy)
                    if not alpha:
                        continue
                if layers is not None:
                    if not other or owners[k] >= 0:
                        layers.add(k, z, index, alpha)
                        if index >= 0:
                            owners[k] = index
                            lookup[index] = surface
                elif z < depths[k] and (not other or owners[k] != -1):
                    depths[k], owners[k] = z, index
                    if index >= 0:
                        lookup[index] = surface
    return lookup, owners, visits


def _summary(triangles, size, image_size, anisotropy, probes, *, blockers=(), uids=(),
             extension="EXTEND", checker=None, instances=(), blend=False, weights=False, calibration=None,
             joint_grid=1, edge_sampling=None):
    layers = Layers(size[0]*size[1]) if blend else None
    joint = JointCoverage(size, joint_grid) if joint_grid > 1 else None
    if edge_sampling is not None:
        joint.observer = EdgeStudy(size, edge_sampling)
        joint.hints = joint.observer.hints
    lookup, owners, visits = _pixels(triangles, size, blockers, layers, joint)
    composite = Composite(checker) if checker is not None else None
    adaptive = None
    if calibration:
        def probe_lod(pixel):
            x, y = pixel
            k = y*size[0]+x
            index = owners[k]
            if index < 0:
                return None
            if layers is not None:
                visible = layers.resolve(k)[0]
                if not visible:
                    return None
                index = visible[0][0]
            pos = interpolate(lookup[index], x+.5, y+.5)
            return footprint(pos["dx"], pos["dy"], image_size, anisotropy)["lod"]

        adaptive = AdaptiveReview(composite.base, calibration, probe_lod)
    partial = multiple = 0
    effective = unobstructed = 0.
    all_low = all_high = None
    rows = [dict(uid=key) for key in uids] + [dict(uid=i["parent_uid"], **i) for i in instances]
    hidden = [0]*len(rows)
    # 无遮罩或设备参数的旧调用继续返回最小未命中记录。
    missing = {"weight": 0.} if blend or weights else {}
    samples = {p: dict(pixel=list(p), hit=False, **missing) for p in probes}
    last = max(image_size).bit_length()-1
    bins = [0]*(last+1)
    lo = hi = near = far = None
    degenerate = 0
    constant = {}
    for k, index in enumerate(owners):
        if k % 1024 == 0:
            check_time()
        visible = None
        weight = 1.
        if index >= 0 and layers is not None:
            visible, hidden_by, original = layers.resolve(k)
            unobstructed += original
            if visible:
                index = visible[0][0]
                weight = min(1., sum(t[1] for t in visible))
            else:
                index = hidden_by
        if index < 0:
            if index < -1:
                number = -index-2
                hidden[number] += 1
                y, x = divmod(k, size[0])
                if (x, y) in samples:
                    samples[x, y]["occluder_uid"] = rows[number]["uid"]
                    if number >= len(uids):
                        samples[x, y]["instance"] = instances[number-len(uids)]
            continue
        y, x = divmod(k, size[0])
        effective += weight
        partial += weight < 1.-1e-12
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
        record = (x, y) in samples or lo is None or lod < lo["lod"] or lod > hi["lod"]
        extra = []
        if visible and len(visible) > 1:
            multiple += 1
            for other, alpha in visible[1:]:
                more = interpolate(lookup[other], x+.5, y+.5)
                major2, minor2, _, _ = _axes(more["dx"], more["dy"], image_size)
                level = _lod(max(minor2, major2/anisotropy), last)
                all_low = level if all_low is None else min(level, all_low)
                all_high = level if all_high is None else max(level, all_high)
                extra.append((other, alpha, more["uv"], level))
        if record or checker is not None:
            if pos is None:
                pos = interpolate(planes, x+.5, y+.5)
            if checker is not None:
                reading = checker.measure(x, y, pos["uv"], lod)
                readings = [(visible[0][1] if visible else 1., reading)]
                for _, alpha, coords, level in extra:
                    readings.append((alpha, composite.other.measure(x, y, coords, level)))
                reading["composite"] = composite.review(x, y, readings, extra)
                if adaptive:
                    adaptive.review(x, y, reading["composite"], readings, pos["uv"], lod, extra)
            if not record:
                continue
            row = dict(pixel=[x, y], hit=True, triangle=index, weight=weight, **pos,
                       **footprint(pos["dx"], pos["dy"], image_size, anisotropy))
            if extra:
                row["layers"] = [dict(triangle=index, weight=visible[0][1], uv=pos["uv"], lod=lod)]
                row["layers"].extend(dict(triangle=j, weight=f, uv=coords, lod=level)
                                     for j, f, coords, level in extra)
            row["addressed_uv"] = address(pos["uv"], extension)
            if checker is not None:
                row["bleed"] = reading
            if (x, y) in samples:
                samples[x, y] = row
            if lo is None or lod < lo["lod"]:
                lo = row
            if hi is None or lod > hi["lod"]:
                hi = row
    count = sum(bins)
    bleed = checker.result() if checker is not None else None
    if bleed is not None:
        bleed["composite"] = composite.summary()
        if adaptive:
            bleed["composite"]["adaptive_review"] = adaptive.summary()
    bounds = [lo["lod"], hi["lod"]] if count else None
    if multiple:
        bounds = [min(bounds[0], all_low), max(bounds[1], all_high)]
    visibility = dict(effective_pixels=effective, partial_pixels=partial, multilayer_pixels=multiple,
                      unoccluded_effective_pixels=unobstructed if blend else count+sum(hidden),
                      all_layers_lod_range=bounds)
    extras = {}
    if joint:
        extras["joint"] = joint.summarize(probes, image_size, anisotropy, composite, adaptive)
        if joint.observer:
            extras["joint"]["edge_sampling"] = joint.observer.finish(
                joint, probes, image_size, anisotropy, composite)
    return dict(**extras, target_pixels=count+sum(hidden), occluded_pixels=sum(hidden), visibility=visibility,
                occluders=[dict(info, pixels=n) for info, n in zip(rows, hidden)],
                bleed=bleed,
                covered_pixels=count, coverage=count/len(owners), raster_visits=visits,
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


def _mapped(layer, loops, trace):
    uv = [tuple(layer.uv[j].vector) for j in loops]
    if trace:
        uv = [tuple(a*u+b*v+c for a, b, c in trace["matrix"]) for u, v in uv]
    return uv


def _triangles(mesh, layer, view, projection, texture=None, blocker=None, cuts=None):
    layers = {}
    for slot, cut in (cuts or {}).items():
        if cut.trace:
            layers[slot] = mesh.uv_layers.get(cut.layer)
            if layers[slot] is None:
                raise QueryError("UV_LAYER_NOT_FOUND", "裁切图层不可用", layer=cut.layer)
    for i, tri in enumerate(mesh.loop_triangles):
        eye = [view @ mesh.vertices[j].co for j in tri.vertices]
        clip = [tuple(projection @ v.to_4d()) for v in eye]
        slot = mesh.polygons[tri.polygon_index].material_index if texture or cuts else None
        cut = cuts.get(slot) if cuts else None
        if cut and cut.trace:
            mask = _mapped(layers[slot], tri.loops, cut.trace)
            eye = [(*p, *t) for p, t in zip(eye, mask)]
        if blocker is not None:
            yield -2-blocker, clip, [(0., 0.)]*3, eye, cut
        elif texture and slot != texture["slot"]:
            # 未选槽仍写深度，但不把它的表面当作目标。
            yield -1, clip, [(0., 0.)]*3, eye, cut
        else:
            yield i, clip, _mapped(layer, tri.loops, texture), eye, cut


def _blockers(bpy, current, objects, inverse, projection, count, instances, cuts):
    def scan(n, mesh, matrix, source):
        nonlocal count
        check_time()
        mesh.calc_loop_triangles()
        count += len(mesh.loop_triangles)
        if count > _MAX_TRIANGLES:
            raise QueryError("LIMIT_EXCEEDED", "目标和全部遮挡网格超过三角形预算", triangles=count)
        yield from _triangles(mesh, None, inverse @ matrix, projection, blocker=n, cuts=cuts.get(source))

    for n, obj in enumerate(objects):
        with mesh_view(bpy, current, obj, "EVALUATED") as ev:
            yield from scan(n, ev.data, ev.owner.matrix_world, obj.session_uid)
    for n, (owner, matrix, info) in enumerate(instances, len(objects)):
        yield from scan(n, owner.data, matrix, info["source_uid"])


def _pair(key, pair, minimum):
    if (type(pair) not in (list, tuple) or len(pair) != 2
            or any(type(v) is not int or not minimum <= v <= 65536 for v in pair)):
        _invalid(key, "需要两个范围内的整数")
    return tuple(pair)


def atlas_projection(*, uid, layer, image_size, camera_uid=None, anisotropy=1, probes=(), lod_padding=0.,
                     occluder_uids=(), texture=None, extension=None, maps=None, tolerance=0,
                     normal_tolerance_degrees=1., instancer_uids=(), cutouts=(), bleed_offsets=(), device_samples=(),
                     adaptive_lod=None, joint_grid=1, edge_sampling=None):
    """按相机距离、屏幕覆盖与 UV 导数估算纹理 LOD，检查多对象遮挡、材质坐标与可见图集串色。

    默认取场景相机。左下角像素为 [0,0]。distance 为眼空间直线距离，depth 为轴向深度。
    lod_range 与 lod_floor_pixels 按全部覆盖像素中心统计，未命中时范围为空。
    lod_padding 在两端各扩展指定层数，仅用于 trilinear_review。后者可展开传给
    atlas_mipmaps 或 atlas_spacing，仅作钳制三线性参照。未覆盖或不能整除缩小时为 None。
    occluder_uids 指定最多 32 个遮挡网格。instancer_uids 指定最多 32 个实例化器，只取
    它们的网格实例。按最近深度分摊 occluded_pixels，实例另列源 uid 和 persistent_id。
    默认不透明。cutouts 按源对象 uid 与 slot 声明 opacity、threshold 和可选的 node、layer，
    mode 默认 CLIP，保留 Alpha × opacity > threshold。BLEND 按深度累计目标贡献 weight。
    filter 可选 BASE、NEAREST_MIP、TRILINEAR 或 ANISOTROPIC，lod_bias 在 [-2,2]。
    ANISOTROPIC 按遮罩导数长轴取样，规则内 anisotropy 可选 2、4、8、16，默认 4。
    CLIP 的 coverage_grid 可选 1、2、4、8。大于 1 时在 coverage_width 宽的像素区域内
    对遮罩分别裁切再平均。各层覆盖率独立合成，几何、深度和目标纹理仍取像素中心。
    joint_grid 可选 1、2、4、8。大于 1 时另列 joint，各遮罩和几何共用子点，规则内
    coverage_grid 必须为 1。joint.edge_pixels 仅计几何轮廓，partial_pixels 包括遮罩。
    edge_sampling={budget, grid=8, review_grid=2, band=0.25} 开启轮廓加密，要求
    joint_grid 大于 1 且小于 grid。budget 只计补采子点，整像素替换。grid 可选 4、8、16。
    review_grid 可选 0、2、4、8，独立错位复核另计，0 关闭。band 为裁切阈值邻域 [0,1]。
    pattern 默认 GRID。STRATIFIED 要求 joint_grid=2、grid=8，按每轮 16 点分配至多 64 点。
    STACK 要求 joint_grid=2、grid=8。支持至多 16 个可自遮挡三角形，至多两张独立
    BASE 线性重复裁切或透明纹理。receiver_lod 还可按设备名指定 method=HISTORY，
    提供 previous_frame、device、points、pairs（上一帧的差分与实测层级对）。
    传回上一帧 history_context 到 HISTORY 的 context，并指定 history_shot 防止跨镜头复用。
    receiver_normal=TRANSMITTANCE 额外按各子点透射率折算法线风险，保留原角度。
    receiver_baseline 按组给独立设备标定。history_motion 按 distance、degrees 和
    previous（上一帧 camera_pose）检测跳切。可加 zoom_ratio 和上一帧 projection_scale
    作为 previous_scale。motion_causes 区分平移、旋转和变焦，投影变化仍重置历史。
    receiver_margin 为临界复核相对宽度。receiver_kernel 可对实测匹配的接收组指定
    FIXED8_XY 三线性权重，按 1/256 先横后纵分配。不代表各向异性过滤。
    连续变焦返回 zoom_direction 与 zoom_lod_delta，后者仅按水平投影比例估算。
    receiver_lod 的 method=FOOTPRINT 按当前导数沿主轴积分。max_anisotropy 为 2/4/8/16，
    可附 calibration={device, max_anisotropy, samples}。样本为方向角、轴比、长轴 log2
    宽度、有效 LOD。图集主查询仍用 anisotropy=1，独立接收组汇报方向、采样数和标定覆盖。
    FOOTPRINT 可指定 derivatives=QUAD，按当前 2×2 片元组估计局部方向，默认 ANALYTIC。
    local_axes 返回探针方向。response 可指定同设备与过滤上限的 REPEAT 中心纹素响应，
    逐点核对 UV 和相邻差分。已测位置按实测权重积分，其他位置保留预测。
    配合 receiver_margin 给 request_limit=1 至 1024，返回未测临界和超限位置 response_requests。
    receiver_bands 按组覆盖 BASELINE、HISTORY 的临界宽度，未命中时使用 receiver_margin。
    动态遮罩可指定根层 opacity_node，从图像 Alpha 直连的乘法节点读取第二输入。
    LAYERED 同样要求 2/8，支持 1 至 32 个互不重叠的共面连续目标三角形，以及
    最多四个前景四边形，其中至多一个为 BASE 线性重复裁切，其余为常量透明度。
    SURFACE 和 LAYERED 的 receiver_lod 按 receiver_points 组名指定 QUAD 相邻差分，
    或 origin、size、points、levels 实测层级，行从下到上，子点为最快变化维。
    SURFACE 要求 joint_grid=2、grid=8。支持连续凸四边形目标与可选前景平面，轮廓按屏幕
    面积裁剪，目标 UV 与 LOD 逐子点计算。前景仍限 BASE 线性重复硬裁切。
    receiver_points={名称: [[x,y],...]} 可按像素左下角起算的坐标单独复核，等权分布，
    不占主补采预算。receivers 返回各组结果，几何不支持时单列 receiver_status。
    AREA 同样要求 2/8。恒深矩形目标与前方平面四边形遮罩，BASE 线性重复裁切。
    完整内部像素按屏幕透光面积分配 4 至 64 点。area.projective 标记透视分支。
    已积分报警按面积分位点奇偶复核，confirmed_channels 列出两组确认的通道。
    可选 receiver_samples 给每像素接收样本数，AO 需同向确认，法线峰值需预计至少
    一次可见命中，按 priority 和 review 单列，保留原始报警与未积分像素。
    双线性混合项用分片近似。其余像素回退分层。area 单列处理像素、单元、图集点数和回退量。
    可选 visibility_band=[low, high]。按目标贡献将有几何的像素和指定探针分为 LOW、
    BORDERLINE、HIGH。临界区 [low, high) 可供跨帧复核，查询不保存上一帧或改动权重。
    joint.edge_sampling 单列细面候选、加密和复核。主结果按原始 LOD 比较串色。错位差异只作预警。
    visibility 给出有效像素和多层范围。bleed.composite 对 AO 按贡献合成、法线逐层取峰值。
    texture 或裁切节点显式给 dynamic=True
    读取当前帧的求值 Mapping，不切帧。
    texture={slot, node, path} 指定材质槽、图像节点及可选组路径。仅统计此槽在自遮挡后
    的像素。UV 和导数经过材质变换，addressed_uv 为寻址结果。extension 默认跟随节点，
    无节点时默认 EXTEND。maps 可用 ao、normal 指定 path 与 profile，对当前画面核心像素
    做线性 BOX 和三线性串色检查，仅支持 anisotropy=1。tolerance 为 AO 码值容限。
    传 maps 时可选 bleed_offsets，额外复核最多 4 个非零 LOD 偏移，限 [-1,1]。
    bleed.status 仍按原层级判定，offset_review 单列各档及新增超限像素。
    device_samples 最多 8 组，每组给 name 和 samples。读数按 pixel 匹配 probes，提供图集
    lod 和目标 weight。使用 maps 时可附 failed 与合成判定对照。设备读数由调用方提供。
    adaptive_lod 可选一个设备名，按共同可见探针的图集层级偏差局部校准。
    透视画面可传 {device, radius, lod_radius}，按屏幕距离和层差局部校准。
    至少 3 个有效探针，覆盖不足单列。bleed.composite.adaptive_review 保留原判定与复核并集。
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

    if type(occluder_uids) not in (list, tuple) or len(occluder_uids) > 32:
        _invalid("occluder_uids", "最多 32 个遮挡网格")
    uids = tuple(occluder_uids)
    for key in uids:
        _validate_uid("occluder_uids", key)
    if uid in uids or len(set(uids)) != len(uids):
        _invalid("occluder_uids", "不能重复或包含目标本身")
    parents = validate_instancers(instancer_uids)
    if uid in parents:
        _invalid("instancer_uids", "不能包含目标自身")
    rules = validate_cutouts(cutouts)
    if type(joint_grid) is not int or joint_grid not in (1, 2, 4, 8):
        _invalid("joint_grid", "联合覆盖网格须为 1、2、4、8")
    edge_sampling = validate_edges(edge_sampling, joint_grid)
    if edge_sampling and "receiver_kernel" in edge_sampling and not maps:
        _invalid("edge_sampling.receiver_kernel", "定点复核需要图集")
    if edge_sampling and "receiver_margin" in edge_sampling and not maps:
        _invalid("edge_sampling.receiver_margin", "临界风险复核需要图集")
    if edge_sampling and "receiver_normal" in edge_sampling and (type(maps) is not dict or "normal" not in maps):
        _invalid("edge_sampling.receiver_normal", "透射率折算需要法线图集")
    if edge_sampling and "receiver_lod" in edge_sampling and not maps:
        _invalid("edge_sampling.receiver_lod", "接收端选层复核需要图集")
    if joint_grid > 1 and any(r.grid > 1 for slots in rules.values() for r in slots.values()):
        _invalid("joint_grid", "联合采样不能和独立遮罩子采样同时启用")
    spec = validate_texture(texture) if texture is not None else None
    if extension is not None and (type(extension) is not str or extension not in ("REPEAT", "MIRROR", "EXTEND", "CLIP")):
        _invalid("extension", "请选择 REPEAT、MIRROR、EXTEND 或 CLIP")
    if (type(bleed_offsets) not in (tuple, list) or len(bleed_offsets) > 4
            or any(type(v) not in (float, int) or not -1 <= v <= 1 or not v for v in bleed_offsets)
            or len(set(bleed_offsets)) != len(bleed_offsets) or (bleed_offsets and maps is None)):
        _invalid("bleed_offsets", "须提供 maps，偏移必须互异、非零、在 [-1,1] 内且最多 4 个")
    offsets = tuple(bleed_offsets)
    sources = prepare_maps(maps, image_size, anisotropy, tolerance, normal_tolerance_degrees)
    devices = validate_devices(device_samples, probes, image_size, sources)
    calibration = select_device(adaptive_lod, devices, sources)

    def read():
        bpy, scene, current = _host()
        check_frame(edge_sampling, scene.frame_current, scene.frame_subframe)
        obj = resolve(current.objects, uid, "OBJECT")
        if obj.type != "MESH":
            raise QueryError("WRONG_TYPE", "目标必须是网格对象")
        objects = [resolve(current.objects, other, "OBJECT") for other in uids]
        if any(o.type != "MESH" for o in objects):
            raise QueryError("WRONG_TYPE", "遮挡对象必须是网格")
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
                inverse = cam.matrix_world.normalized().inverted()
                view = inverse @ evaluated.owner.matrix_world
            except ValueError as exc:
                raise QueryError("INVALID_RESULT", "相机矩阵不可逆") from exc
            data = evaluated.data
            uv = evaluated.uv_layer(layer)
            data.calc_loop_triangles()
            count = len(data.loop_triangles)
            if count > _MAX_TRIANGLES:
                raise QueryError("LIMIT_EXCEEDED", "超出求值三角形预算", triangles=count)
            trace = trace_texture(evaluated.owner, spec, layer, image_size) if spec else None
            if trace and extension and trace["extension"] != extension:
                _invalid("extension", "寻址方式与材质图像节点不符")
            mode = trace["extension"] if trace else extension or "EXTEND"
            if mode != "REPEAT" and any(getattr(p, "response", None) for p in
                                        (edge_sampling or {}).get("receiver_lod", {}).values()):
                _invalid("edge_sampling.receiver_lod", "实测纹素响应仅支持 REPEAT")
            if sources and trace and trace["interpolation"] != "Linear":
                _invalid("texture", "串色模型仅支持 Linear 图像节点")
            checker = (ScreenCheck(sources, image_size, mode, tolerance, normal_tolerance_degrees)
                       if sources else None)
            if offsets:
                checker = OffsetReview(checker, offsets)
            instances = collect_instances(graph, current, parents) if parents else []
            owners = {uid: evaluated.owner}
            owners.update((o.session_uid, o.evaluated_get(graph)) for o in objects if o.session_uid in rules)
            owners.update((info["source_uid"], owner) for owner, _, info in instances)
            cuts = bind_cutouts(rules, owners)
            sampling, history = guard(edge_sampling, (
                scene.session_uid, current.name, camera.session_uid, camera.data.session_uid,
                cam.data.type, tuple(tuple(row) for row in projection), size, uid, layer, image_size,
                mode, anisotropy, trace["image"] if trace else None),
                [*cam.matrix_world.translation, *cam.matrix_world.to_quaternion()] if edge_sampling
                and "history_motion" in edge_sampling else None, abs(projection[0][0]))
            blockers = _blockers(bpy, current, objects, inverse, projection, count, instances, cuts)
            try:
                stats = _summary(_triangles(data, uv, view, projection, trace, cuts=cuts.get(uid)),
                                 size, image_size,
                                 anisotropy, probes, blockers=blockers, uids=uids,
                                 extension=mode, checker=checker, instances=[i for _, _, i in instances],
                                 weights=bool(cuts or devices),
                                 calibration=calibration, joint_grid=joint_grid, edge_sampling=sampling,
                                 blend=any(c.requires_layers for slots in cuts.values() for c in slots.values()))
            except ArithmeticError as exc:
                raise QueryError("INVALID_RESULT", "无法稳定计算投影") from exc
            finally:
                blockers.close()
            if history:
                stats["joint"]["edge_sampling"].update(history)
            return dict(scene=_ref(scene), view_layer=current.name, frame=scene.frame_current,
                        subframe=scene.frame_subframe, camera=_ref(camera), camera_type=cam.data.type,
                        object=_ref(obj), source="EVALUATED", texture=trace, extension=mode,
                        scope="VIEWPORT_OCCLUDERS" if uids or parents else "VIEWPORT_SINGLE_MESH",
                        devices=compare_devices(devices, stats["samples"]),
                        cutouts=[c.record for slots in cuts.values() for c in slots.values()],
                        layer=layer, triangles=count, size=size, image_size=list(image_size),
                        anisotropy=anisotropy, model="SVD_LIMITED", lod_padding=lod_padding,
                        trilinear_review=_review(stats["lod_range"], image_size, lod_padding), **stats)

    return read
