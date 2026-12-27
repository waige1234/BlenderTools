"""场景渲染配置与来源。只查当前保存的 RNA 值，不切帧、不强制刷新依赖图。"""

from math import sqrt

from ._compositor_outputs import compositor_outputs
from ._core import QueryError, checked
from ._exchange_materials import _image_info
from ._materials import describe, resolve
from ._plans import _validate_uid
from ._queries import _host, _identity, _invalid, _ordered, _page, _ref, _uid
from ._shader_graph import Graph
from ._shaders import _options, _text


def _validate(scene_uid, offset, limit, *, depth=8, layer=None, **flags):
    if scene_uid is not None:
        _validate_uid("scene_uid", scene_uid)
    _options(offset, limit, depth)
    if layer is not None:
        _text("layer", layer)
    for name, value in flags.items():
        if type(value) is not bool:
            _invalid(name, "需要布尔值")


def _context(scene_uid, layer_name=None):
    bpy, current, active = _host()
    scene = current if scene_uid is None else resolve(bpy.data.scenes, scene_uid, "SCENE")
    layer = active if scene == current else None
    if layer_name is not None:
        layer = scene.view_layers.get(layer_name)
        if layer is None:
            raise QueryError("NOT_FOUND", "场景中没有指定视图层")
    context = dict(scene=_ref(scene), current=scene == current, frame=scene.frame_current,
                   subframe=scene.frame_subframe, layer=layer.name if layer else None,
                   active_layer=active.name if scene == current else None, engine=scene.render.engine)
    return bpy, scene, layer, context


def _object(obj, members):
    matrix = obj.matrix_world
    direction = [-matrix[i][2] for i in range(3)]
    length = sqrt(sum(v*v for v in direction))
    return dict(_identity(obj), users=obj.data.users, scenes=len(obj.users_scene),
                hide_render=obj.hide_render, hide_viewport=obj.hide_viewport,
                in_layer=obj.session_uid in members if members is not None else None,
                constraints=len(obj.constraints), animated=bool(obj.animation_data or obj.data.animation_data),
                world_matrix=[list(row) for row in matrix], position=list(matrix.translation),
                negative_z=[v/length for v in direction] if length else None)


def _camera_view(bpy, current):
    if bpy.app.background or not current or bpy.context.window is None:
        return None
    screen = bpy.context.window.screen
    views = []
    for i, area in enumerate(checked(screen.areas)):
        if area.type == "VIEW_3D":
            space = area.spaces.active
            views.append(dict(area=i, local=space.use_local_camera, camera=_ref(space.camera),
                              perspective=space.region_3d.view_perspective if space.region_3d else None,
                              lens=space.lens, clip=[space.clip_start, space.clip_end]))
    return dict(screen=screen.name, views=views[:16], total=len(views))


def cameras(*, scene_uid=None, offset=0, limit=20):
    """分页检查场景原始相机、投影、镜头、裁剪、景深和世界矩阵。距离为场景单位，镜头和传感器用毫米。

    render_camera 取 scene.camera，active_object 取当前视图层。viewport 只查当前交互窗口至多 16 个视口。
    标记仅报告最近已到达的绑定帧和下一帧，不改帧。view_frame 为局部平面四角，非像素或世界边界。
    """
    _validate(scene_uid, offset, limit)

    def read():
        bpy, scene, layer, context = _context(scene_uid)
        objects = _ordered(o for o in checked(scene.objects) if o.type == "CAMERA")
        members = {o.session_uid for o in checked(layer.objects) if o.type == "CAMERA"} if layer else None
        markers = sorted((m.frame, m.name, _uid(m.camera)) for m in checked(scene.timeline_markers) if m.camera)
        previous = [m for m in markers if m[0] <= scene.frame_current]
        upcoming = markers[len(previous):]

        def row(obj):
            data = obj.data
            dof = data.dof
            frame = data.view_frame(scene=scene) if data.type in ("ORTHO", "PERSP") else None
            return dict(_object(obj, members), render_camera=obj == scene.camera, projection=data.type,
                        lens=data.lens, sensor=[data.sensor_width, data.sensor_height], sensor_fit=data.sensor_fit,
                        ortho_scale=data.ortho_scale, shift=[data.shift_x, data.shift_y],
                        clip=[data.clip_start, data.clip_end], view_frame=[list(v) for v in frame] if frame else None,
                        dof=dict(enabled=dof.use_dof, focus=_ref(dof.focus_object), bone=dof.focus_subtarget,
                                 distance=dof.focus_distance, fstop=dof.aperture_fstop))

        return dict(context, **_page(objects, offset, limit, row), render_camera=_ref(scene.camera),
                    active_object=_ref(layer.objects.active) if layer else None,
                    viewport=_camera_view(bpy, context["current"]), marker_count=len(markers),
                    previous_marker=list(previous[-1]) if previous else None,
                    next_marker=list(upcoming[0]) if upcoming else None)
    return read


def _render_members(layer, kind="LIGHT"):
    if layer is None:
        return None
    stack = [layer.layer_collection]
    members = set()
    while stack:
        group = stack.pop()
        if group.exclude or group.collection.hide_render:
            continue
        members.update(obj.session_uid for obj in checked(group.collection.objects) if obj.type == kind)
        stack.extend(checked(group.children))
    return members


def lights(*, scene_uid=None, layer=None, offset=0, limit=20):
    """分页检查原始灯光对象、共享数据、能量、颜色、曝光、阴影及各灯型尺寸。角度单位为弧度。

    layer 省略时只对当前场景取活动层。collection_enabled 检查至少一条未排除且允许渲染的集合路径。
    不展开实例。对象开关、集合路径和能量均不能单独证明最终照明贡献。太阳与其他灯型的 energy 不可直接比较。
    """
    _validate(scene_uid, offset, limit, layer=layer)

    def read():
        _, scene, selected, context = _context(scene_uid, layer)
        objects = _ordered(o for o in checked(scene.objects) if o.type == "LIGHT")
        members = _render_members(selected)
        in_layer = {o.session_uid for o in checked(selected.objects) if o.type == "LIGHT"} if selected else None

        def row(obj):
            data = obj.data
            fields = ("angle", "shadow_soft_size", "spot_size", "spot_blend", "shape", "size", "size_y", "spread")
            return dict(_object(obj, in_layer), type=data.type, energy=data.energy, exposure=data.exposure,
                        color=list(data.color), use_temperature=data.use_temperature, temperature=data.temperature,
                        normalize=getattr(data, "normalize", None), use_shadow=data.use_shadow,
                        diffuse=data.diffuse_factor, specular=data.specular_factor, nodes=_ref(data.node_tree),
                        collection_enabled=obj.session_uid in members if members is not None else None,
                        parameters={k: getattr(data, k) for k in fields if hasattr(data, k)})

        return dict(context, **_page(objects, offset, limit, row), layer_enabled=selected.use if selected else None)
    return read


def _input(node, name):
    sock = node.inputs.get(name)
    if sock is None:
        return None
    value = sock.default_value
    return dict(default=value if isinstance(value, (int, float)) else list(value), linked=sock.is_linked)


def _target(engine):
    return "CYCLES" if engine == "CYCLES" else "EEVEE" if engine.startswith("BLENDER_EEVEE") else "ALL"


def world_environment(*, scene_uid=None, layer=None, check_files=False, max_depth=8, offset=0, limit=20):
    """检查场景世界与指定视图层覆盖。当前场景默认活动层，非当前场景默认只读场景世界。

    分页列出背景、环境贴图、天空及世界输出的实例路径和结构可达性。linked 时 default 只代表保存值。
    check_files 可查图像元数据，不加载图像。没有世界时返回空页。工作台及第三方引擎仅报告通用连接。
    """
    _validate(scene_uid, offset, limit, layer=layer, check_files=check_files, depth=max_depth)

    def read():
        bpy, scene, selected, context = _context(scene_uid, layer)
        override = selected.world_override if selected else None
        world = override or scene.world
        tree = world.node_tree if world else None
        target = _target(scene.render.engine)
        graph = Graph(tree, max_depth, target, shader_output="OUTPUT_WORLD") if tree else None
        nodes = [(path, n) for (path, _), n in checked(graph.nodes.items())
                 if n.type in {"BACKGROUND", "TEX_ENVIRONMENT", "TEX_SKY", "OUTPUT_WORLD"}] if graph else []

        def row(item):
            path, node = item
            info = dict(path=list(path), name=node.name, type=node.type, mute=node.mute,
                        tree=_ref(graph.trees[path]), connection=graph.status(path, [*node.inputs, *node.outputs]))
            if node.type == "BACKGROUND":
                info.update(color=_input(node, "Color"), strength=_input(node, "Strength"))
            elif node.type == "TEX_ENVIRONMENT":
                image = node.image
                info.update(projection=node.projection,
                            image=_image_info(bpy, image, check_files, 0, 5) if image else None)
            elif node.type == "TEX_SKY":
                info.update(sky_type=node.sky_type)
            else:
                info.update(active=node.is_active_output, target=node.target)
            return info

        return dict(context, **_page(nodes, offset, limit, row), scene_world=describe(scene.world),
                    override=describe(override), world=describe(world), color=list(world.color) if world else None,
                    layer_enabled=selected.use if selected else None, film_transparent=scene.render.film_transparent,
                    target=target, graph=graph.summary() if graph else None, check_files=check_files)
    return read


def _sampling(scene):
    engine = scene.render.engine
    if engine == "CYCLES" and hasattr(scene, "cycles"):
        c = scene.cycles
        return dict(samples=c.samples, preview=c.preview_samples, adaptive=c.use_adaptive_sampling,
                    threshold=c.adaptive_threshold, denoise=c.use_denoising, device=c.device, seed=c.seed)
    if engine.startswith("BLENDER_EEVEE") and hasattr(scene, "eevee"):
        return dict(samples=scene.eevee.taa_render_samples, preview=scene.eevee.taa_samples)
    return None


def render_settings(*, scene_uid=None, include_paths=False, check_files=False, offset=0, limit=20):
    """只读检查相机、引擎、采样、色彩管理、帧区间、输出路径及分页视图层覆盖。

    resolution_full 为百分比缩放后的整帧尺寸，未扣除边界裁切。still 与 frame_path 分别为静帧候选和动画路径。
    默认隐藏完整路径。check_files 仅查元数据。risks 是配置提示，不授予写入许可。合成文件分支详见 compositor_outputs。
    """
    _validate(scene_uid, offset, limit, include_paths=include_paths, check_files=check_files)

    def read():
        _, scene, _, context = _context(scene_uid)
        r, v = scene.render, scene.view_settings
        image = r.image_settings
        output = compositor_outputs(scene_uid=scene_uid, include_paths=include_paths,
                                    check_files=check_files, limit=1)()
        main = output["render"]
        layers = list(scene.view_layers)
        risks = set(output["risks"])
        if not scene.camera or scene.camera.type != "CAMERA":
            risks.add("NO_CAMERA")
        if not any(x.use for x in layers):
            risks.add("NO_ENABLED_LAYER")
        if main["still"]["status"] not in {"MISSING", "UNCHECKED"}:
            risks.add("CHECK_STILL_PATH")
        if output["collisions"] or output["unresolved"] or output["file_candidates"]:
            risks.add("CHECK_FILE_OUTPUTS")
        if r.use_compositing and scene.compositing_node_group and not output["graph"]["complete"]:
            risks.add("CHECK_COMPOSITOR")
        if image.color_management == "OVERRIDE":
            risks.add("OUTPUT_COLOR_OVERRIDE")
        if r.is_movie_format:
            risks.add("MOVIE_OUTPUT")

        def row(layer):
            return dict(name=layer.name, enabled=layer.use, samples=layer.samples,
                        world_override=_ref(layer.world_override), material_override=_ref(layer.material_override))

        return dict(context, **_page(layers, offset, limit, row), camera=_ref(scene.camera), world=_ref(scene.world),
                    resolution=[r.resolution_x, r.resolution_y], percentage=r.resolution_percentage,
                    resolution_full=[max(1, x*r.resolution_percentage//100) for x in (r.resolution_x, r.resolution_y)],
                    pixel_aspect=[r.pixel_aspect_x, r.pixel_aspect_y], border=r.use_border, crop=r.use_crop_to_border,
                    bounds=[r.border_min_x, r.border_min_y, r.border_max_x, r.border_max_y],
                    frame_range=[scene.frame_start, scene.frame_end, scene.frame_step], fps=r.fps/r.fps_base,
                    transparent=r.film_transparent, motion_blur=r.use_motion_blur, sampling=_sampling(scene),
                    color=dict(display=scene.display_settings.display_device, transform=v.view_transform,
                               look=v.look, exposure=v.exposure, gamma=v.gamma, curves=v.use_curve_mapping,
                               white_balance=v.use_white_balance, output=image.color_management),
                    output_color=(dict(transform=image.view_settings.view_transform, look=image.view_settings.look,
                                       exposure=image.view_settings.exposure, gamma=image.view_settings.gamma)
                                  if image.color_management == "OVERRIDE" else None),
                    mode=image.color_mode, depth=image.color_depth, overwrite=r.use_overwrite,
                    placeholder=r.use_placeholder, output=main, check_files=check_files,
                    compositor=output["tree"], compositing=r.use_compositing, sequencer=r.use_sequencer,
                    single_layer=r.use_single_layer, file_candidates=output["file_candidates"], risks=sorted(risks))
    return read
