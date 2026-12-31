"""独立烘焙计划与签名。跨调用只保存普通值，重新按 UID 核准宿主对象。"""

from array import array
from hashlib import sha256
import os
from pathlib import Path
import sys

from . import _bake, _material_state as materials
from ._core import QueryError, checked
from ._materials import resolve
from ._plans import _geometry_id, digest
from ._queries import _host, _invalid, _uid
from ._shaders import _text
from ._textures import file_hash, inspect_image


def _require(ok, code="UNSUPPORTED_BAKE"):
    if not ok:
        raise QueryError(code, "独立烘焙的来源、设置或身份不符合要求")


def _mesh_content(mesh):
    values = []
    for layer in checked(mesh.uv_layers):
        uv = array("f", [0])*len(layer.uv)*2
        if uv:
            layer.uv.foreach_get("vector", uv)
        values.append((layer.name, layer.active, layer.active_render, sha256(uv).hexdigest()))
    return _geometry_id(mesh), values


def _mesh(mesh):
    return (_uid(mesh), mesh.name, mesh.users, *_mesh_content(mesh), [_uid(m) for m in mesh.materials])


def _object(obj):
    return (_uid(obj), obj.name, obj.users, obj.active_material_index,
            [list(v) for v in obj.matrix_world], obj.hide_render,
            [(s.link, _uid(s.material)) for s in obj.material_slots], _mesh(obj.data))


def _image(bpy, image, budget):
    materials.local(image)
    _require(image.has_data and not getattr(image, "animation_data", None) and not image.asset_data and
             image.source in ("GENERATED", "FILE") and not image.use_multiview
             and image.type in ("UV_TEST", "IMAGE"), "UNSUPPORTED_BAKE_IMAGE")
    px = _bake._pixels(image, list(image.size), budget)
    _require(px["status"] in ("UNIFORM", "VARIED"), "BAKE_PIXEL_LIMIT")
    raw = None
    if image.source == "FILE":
        if image.packed_file:
            raw = inspect_image(bpy, image)["sha256"]
        else:
            path = Path(bpy.path.abspath(image.filepath, library=image.library))
            _require(path.is_absolute() and path.is_file() and not path.is_symlink(), "IMAGE_UNAVAILABLE")
            raw = file_hash(path)
    return (_uid(image), image.name, image.source, image.filepath, image.is_dirty, image.is_float,
            list(image.size), image.colorspace_settings.name, image.alpha_mode, px["sha256"], raw)


def _material(mat):
    tree = mat.node_tree
    return (materials._stamp(mat), materials._tree(tree), tree.nodes.active.name if tree.nodes.active else None)


def source(uid, *, evaluated=False, atlas=False):
    bpy, scene, layer = _host()
    obj = resolve(scene.objects, uid, "OBJECT")
    for block in (scene, obj, obj.data):
        materials.local(block)
    _require(obj.type == "MESH" and not obj.data.is_editmode and not obj.data.shape_keys
             and (evaluated or not obj.modifiers) and not obj.constraints and not obj.parent and not obj.animation_data
             and not obj.data.animation_data and len(obj.users_scene) == 1)
    mats, images = {}, {}
    budget = _bake.pixel_budget(atlas)
    for slot in checked(obj.material_slots):
        mat = slot.material
        _require(mat is not None)
        if _uid(mat) in mats:
            continue
        graph = materials.graph(mat)
        _require(len(graph.trees) == 1 and not any(node.type == "GROUP" for node in graph.nodes.values()),
                 "UNSUPPORTED_BAKE_GROUP")
        mats[_uid(mat)] = _material(mat)
        for node in checked(mat.node_tree.nodes):
            if node.type in ("TEX_IMAGE", "TEX_ENVIRONMENT") and node.image:
                image = node.image
                if _uid(image) not in images:
                    images[_uid(image)] = _image(bpy, image, budget)
    r, view = scene.render, scene.view_settings
    _require(not view.use_curve_mapping and not r.use_multiview, "UNSUPPORTED_BAKE_COLOR")
    settings = (r.filepath, r.engine, r.image_settings.file_format, r.image_settings.color_mode,
                r.image_settings.color_depth, r.dither_intensity, view.view_transform, view.look,
                view.exposure, view.gamma, scene.display_settings.display_device,
                scene.cycles.samples, scene.cycles.device,
                r.bake.use_clear, r.bake.target, r.bake.save_mode, r.bake.use_selected_to_active, r.bake.margin)
    return digest((os.getpid(), bpy.data.filepath, _uid(scene), _uid(bpy.context.workspace), layer.name,
                   bpy.context.mode, scene.frame_current, scene.frame_subframe, _uid(scene.camera),
                   _object(obj), mats, images, settings))


def selection():
    bpy, _, layer = _host()
    return [_uid(layer.objects.active), sorted(_uid(x) for x in checked(bpy.context.selected_objects))]


def plan_bake_execution(*, object_uid=None, output_dir, uv_layer=None, filenames=None, interactive=False,
                        bake_type="EMIT", source_uids=None, cage_extrusion=0., max_ray_distance=0.,
                        geometry_source="ORIGINAL", object_uids=None, margin_px=0, normal_y=None, ao_samples=None):
    """先做 plan_bake，再核对源图缓冲、磁盘或打包内容、材质树、UV、几何与设备。只读，不预留输出。

    默认独立未保存后台。interactive=True 仅用于独立工厂窗口的原生异步任务，须调用 finish_bake。
    静态本地网格、根层目标材质树、CPU Cycles、RGB8 PNG。默认自身 EMIT。后台可用 NORMAL
    切线法线或 AO 几何投射。仅选活动低模，另给 1 至 32 个高模 source_uids。笼外扩及射线距离
    为非负 BU，max_ray_distance=0 不限距离。高模仅取几何。命中和遮蔽质量须另核对。
    NORMAL 的 normal_y 可选 POS_Y（默认）或 NEG_Y，分别按正、负 Y 写入绿色通道。
    AO 的 ao_samples 可选 1 至 4096 的整数，仅覆盖临时场景采样数。省略时沿用原场景采样数。
    默认 ORIGINAL 禁止修改器。仅投射可显式用 EVALUATED，在当前帧冻结高低模的视口网格。
    限视口和渲染设置一致的静态局部栈。检查求值 UV、岛间重叠和材质归属，拒绝实例。

    图集用 object_uids 代替 object_uid。后台 2 至 16 个低模共用同一目标图与同名 UV 层，
    首项活动，仅选首项或全选清单。支持共用高模的 NORMAL、AO，或原始网格常量发光 EMIT。
    输出单张 RGB8 PNG，拒绝越界、岛内、岛间及跨对象的正面积重叠。
    margin_px 为 0 至 64 的整数，仅图集可设正边距。按图像宽高核对间距，临界和冲突的包围盒再查轮廓。
    执行时用实际像素归属填充，复读图像后才交付。零边距返回 atlas.profile，
    正边距返回 atlas.edge_check.profile，均可供 atlas_mipmaps 复核。
    多对象图集每件依赖的图像合计最多 4,194,304 像素。大图请增加 timeout。
    逐岛归属在实际烘焙后尝试核对，只有成功生成的 atlas.island_profile 可以区分同对象不同岛。
    """
    if type(margin_px) is not int or not 0 <= margin_px <= 64 or (margin_px and object_uids is None):
        _invalid("margin_px", "需要 0 至 64 的整数，正边距仅适用于多对象图集")
    options = dict(object_uid=object_uid, output_dir=output_dir, uv_layer=uv_layer, filenames=filenames,
                   interactive=interactive, bake_type=bake_type, source_uids=source_uids,
                   cage_extrusion=cage_extrusion, max_ray_distance=max_ray_distance, geometry_source=geometry_source,
                   normal_y=normal_y, ao_samples=ao_samples)
    if object_uids is not None:
        from . import _atlas_plan
        return _atlas_plan.plan(object_uids=object_uids, margin_px=margin_px, **options)
    return _single_plan(**options)


def _single_plan(*, object_uid, output_dir, uv_layer, filenames, interactive, bake_type, source_uids,
                 cage_extrusion, max_ray_distance, geometry_source, atlas_member=False, normal_y=None, ao_samples=None):
    _text("output_dir", output_dir)
    if type(interactive) is not bool:
        _invalid("interactive", "需要布尔值")
    inspect = _bake.plan_bake(object_uid=object_uid, uv_layer=uv_layer, output_dir=output_dir,
                              filenames=filenames, inspect_pixels=True)
    args = dict(object_uid=object_uid, output_dir=output_dir, uv_layer=uv_layer,
                filenames=list(filenames) if filenames is not None else None, interactive=interactive)

    from . import _projection
    projection = _projection.request(object_uid, bake_type, source_uids, cage_extrusion, max_ray_distance,
                                     geometry_source, normal_y=normal_y, ao_samples=ao_samples)
    args.update(projection)

    def read():
        info = inspect(atlas=True) if atlas_member else inspect()
        bpy, scene, _ = _host()
        blockers = set(info["blockers"])
        if atlas_member:
            # 图集按清单一次性核准活动对象与选区，不逐件切换。
            blockers.discard("ACTIVE_SELECTION")
        if projection:
            _projection.describe(info, args, blockers)
        if bpy.data.filepath or bpy.app.background == interactive:
            blockers.add("ISOLATED_SESSION_REQUIRED")
        flags = sys.argv[:sys.argv.index("--")] if "--" in sys.argv else sys.argv
        if interactive and ("--factory-startup" not in flags
                            or not bpy.context.window or bpy.context.screen.is_animation_playing):
            blockers.add("FACTORY_WINDOW_REQUIRED")
        fmt = scene.render.image_settings
        if fmt.file_format != "PNG" or fmt.color_mode != "RGB" or fmt.color_depth != "8":
            blockers.add("RGB8_PNG_REQUIRED")
        if any(not row["size"] or row["pixels"]["status"] not in ("UNIFORM", "VARIED")
               for row in info["images"]):
            blockers.add("UNVERIFIED_BAKE_PIXELS")
        if any(row["faces"] == 0 for row in info["slots"]["items"]):
            blockers.add("UNUSED_SLOT")
        guard = None
        if not blockers:
            try:
                uv = info["uv"]["target"] if geometry_source == "EVALUATED" else None
                guard = _projection.signature(object_uid, args.get("source_uids"), uv, info, atlas=atlas_member,
                                              controls=_projection.controls(args))
            except QueryError as error:
                if error.code == "TIMEOUT":
                    raise
                blockers.add(error.code)
        if projection:
            info.update(ready=not blockers, blockers=sorted(blockers))
        return dict(args=args, ready=not blockers, blockers=sorted(blockers), guard=guard, report=info)
    return read
