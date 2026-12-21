"""本机交换入口及受控选项。只查询已注册算子，不启用扩展，也不调用读写操作。"""

from math import floor

from ._core import checked
from ._keyframe_values import _single
from ._queries import _host, _invalid


FORMATS = ("FBX", "GLTF", "GLB", "USD")
SCOPES = ("SELECTED", "HIERARCHY", "VIEW_LAYER")
AXES = ("X", "Y", "Z", "-X", "-Y", "-Z")
_OPS = {"FBX": ("export_scene.fbx", "import_scene.fbx", "wm.fbx_import"),
        "GLTF": ("export_scene.gltf", "import_scene.gltf"),
        "GLB": ("export_scene.gltf", "import_scene.gltf"),
        "USD": ("wm.usd_export", "wm.usd_import")}
_SUFFIX = {"FBX": ".fbx", "GLTF": ".gltf", "GLB": ".glb", "USD": ".usda"}


def validate_format(fmt):
    if type(fmt) is not str or fmt not in FORMATS:
        _invalid("format", "请选择 FBX、GLTF、GLB 或 USD")


def profile(fmt, animation=True, step=1, forward=None, up=None, *, gltf_native_axes=False,
            gltf_split_objects=False):
    validate_format(fmt)
    if type(animation) is not bool:
        _invalid("animation", "须为布尔值")
    if fmt == "FBX":
        if type(step) not in (int, float) or not .01 <= step <= 100:
            _invalid("sample_step", "FBX 步长为 0.01 至 100 帧")
    elif type(step) is not int or not 1 <= step <= 120:
        _invalid("sample_step", "须为 1 至 120 的整数帧")
    if (forward is None) != (up is None):
        _invalid("axis_forward", "前向与上轴须同时指定")
    if type(gltf_native_axes) is not bool or gltf_native_axes and fmt not in ("GLTF", "GLB"):
        _invalid("gltf_native_axes", "保留源轴仅供 GLTF 和 GLB 对照，须为布尔值")
    if type(gltf_split_objects) is not bool or gltf_split_objects and (
            fmt not in ("GLTF", "GLB") or not animation):
        _invalid("gltf_split_objects", "按对象拆分仅供 GLTF 和 GLB 动画，须为布尔值")
    if forward is None:
        forward, up = ("Y", "Z") if fmt == "USD" or gltf_native_axes else ("-Z", "Y")
    if any(type(a) is not str or a not in AXES for a in (forward, up)) or forward[-1] == up[-1]:
        _invalid("axis_forward", "前向与上轴须为两条不同的有向坐标轴")
    issues = []
    if fmt == "FBX":
        options = dict(use_selection=True, axis_forward=forward, axis_up=up, global_scale=1.,
                       apply_unit_scale=True, apply_scale_options="FBX_SCALE_UNITS",
                       primary_bone_axis="Y", secondary_bone_axis="X", add_leaf_bones=False,
                       use_armature_deform_only=False, bake_anim=animation, bake_anim_step=float(step),
                       path_mode="COPY", embed_textures=False,
                       bake_anim_use_nla_strips=False, bake_anim_use_all_actions=False,
                       bake_anim_force_startend_keying=True, bake_anim_simplify_factor=0.)
        units = "APPLY_SCENE_UNITS"
    elif fmt == "USD":
        if animation and step != 1:
            issues.append("USD_STEP_UNSUPPORTED")
        options = dict(selected_objects_only=True, export_animation=animation, export_meshes=True,
                       export_armatures=True, only_deform_bones=False, export_shapekeys=True,
                       export_uvmaps=True, convert_scene_units="METERS", convert_world_material=False,
                       export_materials=True, generate_preview_surface=True, relative_paths=True,
                       export_textures_mode="NEW", overwrite_textures=False,
                       convert_orientation=(forward, up) != ("Y", "Z"))
        if options["convert_orientation"]:
            options.update(export_global_forward_selection=forward.replace("-", "NEGATIVE_"),
                           export_global_up_selection=up.replace("-", "NEGATIVE_"))
        units = "STAGE_METERS"
    else:
        # +Y 前、+Z 上的源坐标分别映射到 -Z 和 +Y。不是任意轴枚举。
        if (forward, up) != (("Y", "Z") if gltf_native_axes else ("-Z", "Y")):
            issues.append("GLTF_AXES_UNSUPPORTED")
        options = dict(use_selection=True, export_format="GLB" if fmt == "GLB" else "GLTF_SEPARATE",
                       export_yup=not gltf_native_axes, export_animations=animation, export_animation_mode="SCENE",
                       export_anim_scene_split_object=gltf_split_objects,
                       export_materials="EXPORT", export_image_format="AUTO", export_morph_animation=animation,
                       export_frame_range=True, export_frame_step=step, export_force_sampling=True,
                       export_optimize_animation_size=False, export_anim_slide_to_zero=False,
                       export_skins=True, export_all_influences=True, export_leaf_bone=False,
                       export_morph=True, export_texcoords=True, export_apply=False)
        units = "GLTF_METERS"
    return dict(format=fmt, extension=_SUFFIX[fmt], sidecars=fmt == "GLTF",
                check_external_resources=True, source_forward="Y", source_up="Z",
                forward=forward, up=up, units=units, options=options, blockers=issues)


def _operator(bpy, name, options=None):
    area, key = name.split(".")
    row = dict(name=name, registered=False, poll=False, missing=[], incompatible=[], dynamic=[])
    try:
        op = getattr(getattr(bpy.ops, area), key)
        properties = op.get_rna_type().properties
        row["registered"] = True
        row["poll"] = bool(op.poll())
    except (AttributeError, RuntimeError):
        return row
    if properties.get("anim_offset") is not None:
        row["anim_offset_default"] = properties["anim_offset"].default
    for field, value in checked((options or {}).items()):
        p = properties.get(field)
        if p is None:
            row["missing"].append(field)
        elif type(value) is not {"BOOLEAN": bool, "INT": int, "FLOAT": float, "ENUM": str}.get(p.type):
            row["incompatible"].append(field)
        elif p.type == "ENUM":
            choices = {x.identifier for x in p.enum_items}
            if not choices:
                row["dynamic"].append(field)
            elif value not in choices:
                row["incompatible"].append(field)
        elif p.type in ("INT", "FLOAT") and not p.hard_min <= value <= p.hard_max:
            row["incompatible"].append(field)
    return row


def inspect_format(bpy, settings):
    export, *imports = _OPS[settings["format"]]
    writer = _operator(bpy, export, settings["options"])
    readers = [_operator(bpy, name) for name in imports]
    blockers = list(settings["blockers"])
    if not writer["registered"]:
        blockers.append("EXPORTER_UNAVAILABLE")
    elif not writer["poll"]:
        blockers.append("EXPORT_CONTEXT")
    if writer["missing"] or writer["incompatible"]:
        blockers.append("EXPORT_OPTIONS")
    return dict(settings, exporter=writer, importers=readers, blockers=blockers)


def exchange_formats(*, format=None):
    """列出 FBX、GLTF、GLB、USD 输入输出入口及默认预检选项。不会执行导入、导出或启用插件。

    format 省略时列出全部。registered 与 poll 只说明当前注册及上下文。dynamic 表示运行期枚举，
    不能从静态 RNA 确认。GLTF 为分离式 .gltf，GLB 为二进制，USD 样本使用 .usda。
    """
    if format is not None:
        validate_format(format)
    formats = FORMATS if format is None else (format,)

    def read():
        bpy, _, _ = _host()
        return dict(version=bpy.app.version_string, background=bpy.app.background,
                    items=[inspect_format(bpy, profile(fmt)) for fmt in checked(formats)])
    return read


def sampling(start, end, step, fps, base, animation):
    """目标时间格。末端不在格上时单独提示，不能假设各导出器都会补尾键。"""
    if type(start) is not int or type(end) is not int or end < start:
        _invalid("start", "起止须为有序整数帧")
    count = floor((end-start)/step+1e-8)+1 if animation else 0
    last = start+(count-1)*step if count else None
    return dict(start=start, end=end, step=step, count=count, last=last,
                end_on_grid=abs(last-end) < 1e-7 if count else None, fps=fps, fps_base=base,
                fps_effective=fps/base, duration_seconds=(end-start)*base/fps if count else 0.,
                sample_hz=fps/(base*step) if count else None)


def on_grid(t, grid):
    # 宿主以单精度保存键时刻。步长单位上的固定误差会把 11.1 等合法时刻判到网格外。
    i = floor((t-grid["start"])/grid["step"]+.5)
    return 0 <= i < grid["count"] and _single(t) == _single(grid["start"]+i*grid["step"])
