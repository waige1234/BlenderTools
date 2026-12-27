"""单视口临时取景。只写 SpaceView3D 和 RegionView3D，不写场景时间或相机数据。"""

from copy import deepcopy
from math import isclose
from secrets import token_hex

from ._changes import _exclusive
from ._core import QueryError, check_time, checked, recovery_scope
from ._materials import resolve
from ._plans import _validate_uid, digest
from ._queries import _host, _invalid, _uid
from ._sequence_plan import markers
from ._shaders import _text
from ._viewports import _areas, _camera, _settings, _view


_pending = {}


def _number(name, value, low, high):
    if type(value) not in (float, int) or not low <= value <= high:
        _invalid(name, f"需要 {low} 至 {high} 的有限数")
    return float(value)


def _vector(name, values, length, bound):
    if type(values) not in (list, tuple) or len(values) != length:
        _invalid(name, f"需要 {length} 个分量")
    return [_number(name, v, -bound, bound) for v in values]


def _find(view_id):
    bpy, scene, layer = _host()
    if bpy.app.background or not bpy.context.window:
        raise QueryError("NO_VIEWPORT", "需要交互窗口")
    item = next((row for row in _areas(bpy) if row[0] == view_id), None)
    if not item:
        raise QueryError("NO_VIEWPORT", "视口已关闭、已切换或身份不符")
    return bpy, scene, layer, item


def _context(bpy, scene, layer, item, cameras):
    ctx = bpy.context
    screen = ctx.window.screen
    _, _, area, space = item
    if (ctx.mode != "OBJECT" or screen.is_animation_playing or bpy.app.is_job_running("RENDER")
            or ctx.window.scene != scene or ctx.window.view_layer != layer):
        raise QueryError("VIEW_BUSY", "需要当前窗口对象模式，先停止播放或渲染")
    view = _view(scene, item)
    if view["risks"]:
        raise QueryError("UNSAFE_VIEW", "请先核对视口锁定、局部视图、四分视图或相机", risks=view["risks"])
    r = scene.render
    return digest((bpy.data.filepath, _uid(scene), _uid(screen), _uid(ctx.workspace), layer.name,
                   _uid(layer.objects.active), sorted(o.session_uid for o in checked(ctx.selected_objects)),
                   scene.frame_current, scene.frame_subframe, markers(scene), _uid(scene.camera),
                   r.resolution_x, r.resolution_y, r.resolution_percentage, r.pixel_aspect_x, r.pixel_aspect_y,
                   area.width, area.height, space.region_3d.as_pointer(), view["clip"], view["shading"],
                   [_camera(resolve(scene.objects, uid, "CAMERA")) for uid in cameras]))


def _inspect(args):
    bpy, scene, layer, item = _find(args["view_id"])
    space = item[3]
    target = args["camera_uid"] if args["mode"] == "LOCAL" else _uid(scene.camera)
    cameras = sorted({x for x in (target, _uid(space.camera), _uid(scene.camera)) if x is not None})
    guard = _context(bpy, scene, layer, item, cameras)
    before = _settings(space, space.region_3d)
    after = deepcopy(before)
    camera = None
    if args["mode"] in ("SCENE", "LOCAL"):
        camera = _camera(resolve(scene.objects, target, "CAMERA")) if target else None
        if not camera or not camera["valid"] or camera["projection"] not in ("PERSP", "ORTHO"):
            raise QueryError("NO_VIEW_CAMERA", "需要当前场景的透视或正交相机")
        after.update(mode="CAMERA", local=args["mode"] == "LOCAL", camera_uid=target)
    else:
        after["mode"] = args["mode"]
    for name in ("zoom", "offset", "lens", "distance", "location"):
        if args[name] is not None:
            after[name] = args[name]
    return dict(args=args, guard=guard, viewport_render_uid=after["camera_uid"],
                local_render_override=bool(after["local"] and after["camera_uid"] is not None
                                           and after["camera_uid"] != _uid(scene.camera)),
                scene_uid=_uid(scene), frame=scene.frame_current, cameras=cameras,
                render_camera=_camera(scene.camera), target_camera=camera, before=before, after=after)


def plan_viewport(*, view_id, mode, camera_uid=None, zoom=None, offset=None, lens=None, distance=None, location=None):
    """只读预检一个当前窗口视口。SCENE 跟随场景，LOCAL 需 camera_uid。相机取景可指定 zoom 和二维 offset。

    PERSP、ORTHO 为自由视图，可指定镜头毫米数 lens、距离 distance 和三维中心 location。
    不切帧，不改物体或场景相机。局部绑定可能改变从该区域调用渲染的相机，检查 local_render_override。
    仅对象模式、未锁定的普通单视图。计划限原窗口与原会话。
    """
    _text("view_id", view_id)
    if mode not in ("SCENE", "LOCAL", "PERSP", "ORTHO"):
        _invalid("mode", "请选择 SCENE、LOCAL、PERSP 或 ORTHO")
    if mode == "LOCAL":
        _validate_uid("camera_uid", camera_uid)
    elif camera_uid is not None:
        _invalid("camera_uid", "只有 LOCAL 需要相机 UID")
    if mode in ("LOCAL", "SCENE"):
        if any(v is not None for v in (lens, distance, location)):
            _invalid("mode", "相机视图仅接受缩放和偏移")
    elif zoom is not None or offset is not None:
        _invalid("mode", "自由视图不接受相机缩放或偏移")
    args = dict(view_id=view_id, mode=mode, camera_uid=camera_uid,
                zoom=None if zoom is None else _number("zoom", zoom, -30, 600),
                offset=None if offset is None else _vector("offset", offset, 2, 1),
                lens=None if lens is None else _number("lens", lens, 1, 250),
                distance=None if distance is None else _number("distance", distance, .0001, 1e6),
                location=None if location is None else _vector("location", location, 3, 1e6))
    return lambda: _inspect(args)


def _matches(actual, expected):
    # 相机视图在重绘时由宿主同步旋转。退出时必须显式恢复自由视角。
    for key, value in expected.items():
        if key == "rotation" and expected["mode"] == "CAMERA":
            continue
        if key in ("local", "mode", "camera_uid"):
            if actual[key] != value:
                return False
        else:
            left, right = (actual[key], value) if isinstance(value, list) else ([actual[key]], [value])
            if not all(isclose(a, b, rel_tol=2e-7, abs_tol=1e-7) for a, b in zip(left, right, strict=True)):
                return False
    return True


def _set(scene, item, settings):
    _, _, area, space = item
    region = space.region_3d
    camera = resolve(scene.objects, settings["camera_uid"], "CAMERA") if settings["camera_uid"] else None
    if space.use_local_camera != settings["local"]:
        space.use_local_camera = settings["local"]
    # 写未解锁的 space.camera 可能连带修改场景相机。跟随场景时仅解除局部绑定。
    if settings["local"] and space.camera != camera:
        space.camera = camera
    region.view_perspective = settings["mode"]
    space.lens = settings["lens"]
    region.view_distance = settings["distance"]
    region.view_location = settings["location"]
    region.view_camera_zoom = settings["zoom"]
    region.view_camera_offset = settings["offset"]
    if list(region.view_rotation) != settings["rotation"]:
        region.view_rotation = settings["rotation"]
    area.tag_redraw()


def _verify(plan, key):
    bpy, scene, layer, item = _find(plan["args"]["view_id"])
    space = item[3]
    if (_context(bpy, scene, layer, item, plan["cameras"]) != plan["guard"]
            or not _matches(_settings(space, space.region_3d), plan[key])):
        raise QueryError("CHANGE_MISMATCH", "视口或场景与预期不符")
    return scene, item


def _restore(plan, scene, item):
    try:
        _set(scene, item, plan["before"])
        _verify(plan, "before")
    except (Exception, KeyboardInterrupt) as error:
        raise QueryError("RESTORE_FAILED", "已尝试恢复，请核对视口和相机", restored=False) from error


def apply_viewport(*, plan):
    """应用 plan_viewport 的完整 data，返回 recovery。只调整视口，需显式 restore_viewport。重绘后检查实际效果。"""
    if type(plan) is not dict or type(plan.get("args")) is not dict:
        _invalid("plan", "需要完整取景预检")
    try:
        digest(plan)
        supplied = deepcopy(plan)
        inspect = plan_viewport(**supplied["args"])
    except (TypeError, ValueError, RecursionError, OverflowError):
        _invalid("plan", "需要有效的 JSON 预检")

    def run():
        with _exclusive():
            fresh = inspect()
            if fresh != supplied:
                raise QueryError("STALE_PLAN", "视口、场景或计划已变，请重新预检")
            key = fresh["args"]["view_id"]
            if any(p["args"]["view_id"] == key for p in _pending.values()):
                raise QueryError("BUSY", "同一视口已有待恢复调整")
            _, scene, _, item = _find(key)
            token = token_hex(16)
            check_time()
            try:
                _set(scene, item, fresh["after"])
                _verify(fresh, "after")
                fresh["after"] = _settings(item[3], item[3].region_3d)
                check_time()
            except (Exception, KeyboardInterrupt) as error:
                with recovery_scope():
                    _restore(fresh, scene, item)
                raise QueryError(error.code if isinstance(error, QueryError) else
                                 "CANCELLED" if isinstance(error, KeyboardInterrupt) else "VIEW_FAILED",
                                 "取景未完成，已恢复", restored=True) from error
            _pending[token] = fresh
            return dict(view_id=key, recovery=token, settings=deepcopy(fresh["after"]))
    return run


def restore_viewport(*, token):
    """在原窗口与原模块恢复临时取景。帧、标记、取景或相机发生外部变化时保留冲突和凭据。"""
    _text("token", token)

    def run():
        with _exclusive():
            if token not in _pending:
                raise QueryError("UNKNOWN_RECOVERY", "恢复凭据不存在或已用过")
            plan = _pending[token]
            check_time()
            with recovery_scope():
                try:
                    scene, item = _verify(plan, "after")
                except Exception as error:
                    raise QueryError("RESTORE_CONFLICT", "现场已改变，未覆盖外部操作", restored=False) from error
                _restore(plan, scene, item)
                del _pending[token]
                return dict(restored=True, view_id=plan["args"]["view_id"])
    return run
