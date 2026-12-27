"""当前窗口的视口读数。区分当前场景、时间标记与空间实际使用的相机。"""

import os

from ._core import QueryError, checked
from ._plans import digest
from ._queries import _host, _invalid, _page, _ref, _uid
from ._render import _validate
from ._sequence_plan import _marker, markers


def _camera(obj):
    if obj is None:
        return None
    data = obj.data
    valid = obj.type == "CAMERA" and data is not None and not data.is_missing
    result = dict(_ref(obj), data=_ref(data), valid=valid)
    if valid:
        result.update(projection=data.type, lens=data.lens, scale=data.ortho_scale,
                      shift=[data.shift_x, data.shift_y], clip=[data.clip_start, data.clip_end],
                      users=data.users, matrix=[list(row) for row in obj.matrix_world])
    return result


def _screen(bpy):
    window = bpy.context.window
    return window.screen if window and not bpy.app.background else None


def _areas(bpy):
    screen = _screen(bpy)
    if screen:
        for i, area in enumerate(checked(screen.areas)):
            if area.type == "VIEW_3D":
                space = area.spaces.active
                identity = [obj.as_pointer() for obj in (bpy.context.window, screen, area, space)]
                yield digest((os.getpid(), identity)), i, area, space


def _settings(space, region):
    return dict(mode=region.view_perspective, local=space.use_local_camera, camera_uid=_uid(space.camera),
                lens=space.lens, zoom=region.view_camera_zoom, offset=list(region.view_camera_offset),
                location=list(region.view_location), distance=region.view_distance,
                rotation=list(region.view_rotation))


def _view(scene, item):
    key, index, area, space = item
    region = space.region_3d
    settings = _settings(space, region) if region else None
    bound = space.camera if space.use_local_camera else scene.camera
    looking = region is not None and region.view_perspective == "CAMERA"
    risks = []
    if not region:
        risks.append("NO_REGION")
    if space.region_quadviews:
        risks.append("QUAD_VIEW")
    if space.local_view:
        risks.append("LOCAL_VIEW")
    if space.lock_camera or space.lock_object or space.lock_cursor or (region and region.lock_rotation):
        risks.append("VIEW_LOCKED")
    if not space.use_local_camera and space.camera != scene.camera:
        risks.append("CAMERA_NOT_SYNCED")
    if looking and (not bound or bound.type != "CAMERA" or not bound.data or bound.data.is_missing):
        risks.append("NO_VIEW_CAMERA")
    # 在实测构建，3D 区域内的静帧调用即使显式 use_viewport=False 也可能用局部相机。
    window_regions = [[r.width, r.height] for r in area.regions if r.type == "WINDOW"]
    return dict(view_id=key, area=index, regions=window_regions, size=[area.width, area.height], shading=space.shading.type,
                settings=settings, clip=[space.clip_start, space.clip_end],
                local_view=bool(space.local_view), quad_views=len(space.region_quadviews),
                lock_camera=space.lock_camera, lock_object=_ref(space.lock_object), lock_cursor=space.lock_cursor,
                space_camera=_ref(space.camera), bound_camera=_camera(bound),
                viewport_render_camera=_ref(bound) if "CAMERA_NOT_SYNCED" not in risks else None,
                local_render_override=bool(space.use_local_camera and space.camera and space.camera != scene.camera),
                viewing_camera=_ref(bound) if looking else None,
                matches_render=bound == scene.camera if looking and bound and scene.camera else None,
                risks=risks)


def _prediction(scene, frame):
    try:
        bindings = markers(scene)
    except QueryError as error:
        if error.code != "AMBIGUOUS_CAMERA":
            raise
        return dict(frame=frame, camera=None, marker=None, conflict=error.details)
    binding = _marker(bindings, frame)
    return dict(frame=frame, marker=binding, camera=binding["camera"] if binding else _ref(scene.camera),
                conflict=None)


def viewports(*, frame=None, offset=0, limit=10):
    """只读分页检查当前窗口 3D 视口、局部相机、场景渲染相机与活动对象。后台只报场景，视口为空。

    frame 仅预测整帧相机标记，不切帧。bound_camera 是绑定，viewing_camera 只在相机视图中有值。
    render_camera 是场景相机。viewport_render_camera 是从该 3D 区域执行静帧渲染时的相机候选。
    局部绑定在自由视图中也可能改变成片，不能只看 use_viewport。settings 中的 lens 为自由视图镜头。
    四分视图只报相机区。view_id 仅在本次窗口与空间仍有效时使用。
    """
    _validate(None, offset, limit)
    if frame is not None and (type(frame) is not int or not -1048574 <= frame <= 1048574):
        _invalid("frame", "需要有效整数帧号")

    def read():
        bpy, scene, layer = _host()
        screen = _screen(bpy)
        rows = list(_areas(bpy))
        return dict(_page(rows, offset, limit, lambda x: _view(scene, x)),
                    background=bpy.app.background, screen=_ref(screen),
                    workspace=_ref(bpy.context.workspace) if screen else None, scene=_ref(scene),
                    layer=layer.name, active_object=_ref(layer.objects.active),
                    frame=scene.frame_current, subframe=scene.frame_subframe, render_camera=_camera(scene.camera),
                    prediction=_prediction(scene, frame if frame is not None else scene.frame_current))
    return read
