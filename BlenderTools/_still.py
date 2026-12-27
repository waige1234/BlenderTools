"""当前帧的预检、隔离渲染、恢复与文件交付。恢复凭据不持有 RNA。"""

from copy import deepcopy
from secrets import token_hex

from . import _compositor_edit as trees, _compositor_paths as paths, _still_files as files
from ._changes import _exclusive
from ._compositor import available, inspect, linked
from ._core import QueryError, check_time, checked, recovery_scope
from ._plans import _validate_uid, digest
from ._queries import _invalid, _uid
from ._render import cameras, lights, render_settings, world_environment
from ._shader_graph import enabled
from ._shaders import _text


_pending = {}


def _scope(bpy, scene):
    """保护本次取景、灯光、图层和世界配置，不把摘要当作完整场景指纹。"""
    context = bpy.context
    return digest(dict(workspace=_uid(context.workspace), mode=context.mode,
                       selected=sorted(o.session_uid for o in checked(context.selected_objects)),
                       objects=sorted((o.session_uid, _uid(o.data), o.hide_render) for o in checked(scene.objects)),
                       cameras=cameras(limit=100)(), lights=lights(limit=100)(),
                       worlds=[world_environment(layer=v.name, limit=100)() for v in checked(scene.view_layers)],
                       settings=render_settings(limit=100)()))


def _format(fmt):
    return dict(bits=int(fmt.color_depth), channels=3 if fmt.color_mode == "RGB" else 4)


def _expected(graph, layout, active, main):
    names = iter(layout["filenames"])
    expected = {next(names): _format(main)}
    for row in checked(layout["branches"]):
        path = tuple(row["path"])
        node = graph.nodes[path, row["node"]]
        inputs = [s for s in node.inputs if s.bl_idname != "NodeSocketVirtual"]
        if len(inputs) != len(node.file_output_items):
            raise QueryError("UNSAFE_GRAPH", "文件项与输入数量不同")
        for socket, item in zip(inputs, node.file_output_items):
            name = next(names)
            fmt = item.format if item.override_node_format else node.format
            if active and available(graph, path, node) and enabled(socket) and linked(graph, path, socket):
                if fmt.color_mode not in {"RGB", "RGBA"}:
                    raise QueryError("UNSAFE_OUTPUT", "文件分支须为 RGB 或 RGBA")
                expected[name] = _format(fmt)
    return expected


def _inspect(args, *, allow_existing=False):
    bpy, scene, graph, info = inspect(args["scene_uid"], 8)
    if not info["current"]:
        raise QueryError("IDENTITY_MISMATCH", "仅允许当前场景")
    r = scene.render
    active = bool(scene.compositing_node_group and r.use_compositing)
    if scene.compositing_node_group:
        if active:
            trees._safe(graph, info)
        elif graph.warnings:
            raise QueryError("UNSAFE_GRAPH", "停用的合成树仍需能完整核对输出路径")
    if "CHECK_SEQUENCER" in info["risks"]:
        raise QueryError("UNSAFE_GRAPH", "不支持序列编辑器参与的静帧")
    settings = render_settings(limit=100)()
    if (not scene.camera or scene.camera.type != "CAMERA" or not scene.camera.data
            or scene.camera.data.is_missing or not any(v.use for v in scene.view_layers)):
        raise QueryError("NO_RENDER_SOURCE", "需要有效场景相机与可用视图层")
    if (r.use_border or r.use_single_layer or r.image_settings.color_mode not in {"RGB", "RGBA"}
            or r.use_render_cache or r.use_persistent_data or scene.frame_subframe):
        raise QueryError("UNSUPPORTED_RENDER", "仅支持整帧、无边界裁切和渲染缓存的 RGB 或 RGBA 设置")
    if settings["total"] > 100 or any(q(limit=1)()["total"] > 100 for q in (cameras, lights)):
        raise QueryError("RENDER_LIMIT", "相机、灯光、视图层分别最多 100 个")
    layout = paths.layout(bpy, scene, graph, args["output_dir"], allow_existing=allow_existing)
    formats = _expected(graph, layout, active, r.image_settings)
    originals = sorted({_uid(t) for t in graph.trees.values()})
    copies = trees._branches(graph, (), layout) if graph.trees else []
    blockers = []
    if not bpy.app.background or bpy.data.filepath:
        blockers.append("UNSAVED_BACKGROUND_REQUIRED")
    if r.engine != "CYCLES" or scene.cycles.device != "CPU":
        blockers.append("CPU_CYCLES_REQUIRED")
    if bpy.context.mode != "OBJECT" or bpy.app.is_job_running("RENDER") or not bpy.ops.render.render.poll():
        blockers.append("RENDER_CONTEXT")
    size = settings["resolution_full"]
    if size[0]*size[1]*len(formats) > 64_000_000:
        blockers.append("PIXEL_BUDGET")
    plan = dict(args=args, ready=not blockers, blockers=blockers, frame=scene.frame_current,
                camera=settings["camera"], tree_uid=_uid(scene.compositing_node_group), size=size,
                engine=r.engine, sampling=settings["sampling"], compositing=active, copies=copies,
                output=layout, expected=list(formats), formats=formats, originals=originals, guard=trees._guard(originals),
                scope=_scope(bpy, scene), source_risks=settings["risks"])
    return plan, bpy, scene, graph


def plan_render_still(*, scene_uid, output_dir):
    """只读预检当前场景当前整帧。output_dir 必须是现有本地父目录下未占用的绝对目录。

    ready 与 blockers 表示后台执行条件。使用独立未保存后台、对象模式、CPU Cycles、单视图全幅 PNG。
    expected 列出预计生成的主图及合成分支，output.filenames 还包含未接线项。预检不建目录或渲染。
    """
    _validate_uid("scene_uid", scene_uid)
    _text("output_dir", output_dir)
    args = dict(scene_uid=scene_uid, output_dir=output_dir)
    return lambda: _inspect(args)[0]


def _recover(record):
    if "expected" in record:
        try:
            same = trees._guard(record["originals"], record["copies"]) == record["expected"]
        except Exception:
            same = False
        if not same:
            raise QueryError("RESTORE_CONFLICT", "场景、原树或副本已改变，未覆盖外部变化",
                             restored=False, recovery_started=False)
    try:
        trees._restore_tree(record)
    except (Exception, KeyboardInterrupt) as error:
        raise QueryError("RESTORE_FAILED", "无法确认已恢复原合成树和输出路径，请核实现场",
                         restored=False, recovery_started=True) from error


def restore_still(*, token):
    """只处理 render_still 遇到恢复冲突时返回的 recovery。限原进程与模块。只恢复现场，不重渲或交付文件。"""
    _text("token", token)

    def restore():
        with _exclusive():
            return _restore_pending(token)
    return restore


def _restore_pending(token):
    if token not in _pending:
        raise QueryError("UNKNOWN_RECOVERY", "恢复凭据不存在或已用过")
    record = _pending[token]
    check_time()
    with recovery_scope():
        _recover(record)
        del _pending[token]
        retained = files.release_empty(record["layout"], record["stamp"])
        return dict(restored=True, staging=record["layout"]["directory"] if retained else None)


def _invoke(bpy):
    return bpy.ops.render.render(write_still=True)


def _run(plan, bpy, scene, graph, record):
    layout = record["layout"]
    root = None
    if plan["copies"]:
        copies = trees._copy_outputs(graph, plan, record)
        root = trees._verify_copies(graph, copies)
    check_time()
    with recovery_scope():
        record["bound"] = True
        if root:
            scene.compositing_node_group = root
        scene.render.filepath = layout["main"]
        record["expected"] = trees._guard(record["originals"], record["copies"])
    trees._refresh()
    if trees._guard(record["originals"], record["copies"]) != record["expected"]:
        raise QueryError("CHANGE_MISMATCH", "渲染前场景已改变")
    if (scene.render.filepath != layout["main"] or (root and scene.compositing_node_group != root)
            or any(trees._group(bpy, uid).users != 1 for uid in record["copies"])):
        raise QueryError("CHANGE_MISMATCH", "合成树或主图路径不符")
    for row in checked(layout["branches"]):
        node = copies[tuple(row["path"])].nodes[row["node"]]
        if node.directory != layout["directory"] or node.file_name != row["prefix"]:
            raise QueryError("CHANGE_MISMATCH", "文件分支未完全隔离")
    if not bpy.ops.render.render.poll() or bpy.app.is_job_running("RENDER"):
        raise QueryError("RENDER_CONTEXT", "宿主当前不能开始渲染")
    folder = paths.verify(layout, record["stamp"])
    if any(folder.iterdir()):
        raise QueryError("UNSAFE_OUTPUT", "暂存目录被占用")
    check_time()
    record["started"] = True
    status = _invoke(bpy)
    if "CANCELLED" in status:
        raise QueryError("CANCELLED", "渲染已取消")
    if status != {"FINISHED"}:
        raise QueryError("RENDER_FAILED", "操作符未正常完成")
    check_time()


def _execute(supplied):
    plan, bpy, scene, graph = _inspect(supplied["args"])
    if digest(plan) != digest(supplied):
        raise QueryError("STALE_PLAN", "现场或计划已变，请重新预检")
    if not plan["ready"]:
        raise QueryError("RENDER_BLOCKED", "不满足独立后台渲染条件", blockers=plan["blockers"])
    record = dict(spec=dict(tree_uid=plan["tree_uid"]), copies=[], bound=False, started=False,
                  originals=plan["originals"], before=plan["guard"], filepath=scene.render.filepath)
    check_time()
    layout, stamp = files.reserve(plan["output"])
    record.update(layout=layout, stamp=stamp)
    error = None
    try:
        _run(plan, bpy, scene, graph, record)
    except (Exception, KeyboardInterrupt) as exc:
        error = exc
    finally:
        with recovery_scope():
            try:
                _recover(record)
            except QueryError as failure:
                if failure.code == "RESTORE_CONFLICT":
                    token = token_hex(16)
                    _pending[token] = record
                    failure.details["recovery"] = token
                failure.details.update(staging=layout["directory"], started=record["started"])
                raise
    phase = "RENDER"
    try:
        if error is not None:
            raise error
        phase = "VERIFY"
        if _scope(bpy, scene) != plan["scope"]:
            raise QueryError("SCENE_CHANGED", "输出设置已恢复，但被检查的场景内容有变化")
        images = files.verify(layout, stamp, plan["expected"], plan["size"])
        for image in images:
            if {k: image[k] for k in ("bits", "channels")} != plan["formats"][image["file"]]:
                raise QueryError("OUTPUT_MISMATCH", "实际 PNG 通道数或位深与预检不符")
        check_time()
        phase = "DELIVER"
        with recovery_scope():
            final_stamp = files.deliver(plan["output"], layout, stamp, images)
            confirmed = files.verify(plan["output"], final_stamp, plan["expected"], plan["size"])
            if images != confirmed:
                raise QueryError("OUTPUT_MISMATCH", "交付前后文件不一致")
        return dict(restored=True, frame=plan["frame"], scene_uid=plan["args"]["scene_uid"],
                    directory=plan["output"]["directory"], copies=len(record["copies"]), files=confirmed)
    except (Exception, KeyboardInterrupt) as exc:
        with recovery_scope():
            retained = files.release_empty(layout, stamp)
        code = exc.code if isinstance(exc, QueryError) else (
            "CANCELLED" if isinstance(exc, KeyboardInterrupt) else
            "RENDER_FAILED" if phase == "RENDER" else "OUTPUT_FAILED")
        raise QueryError(code, "单帧任务未完成，原合成树和主输出设置已恢复，重试前请核对文件",
                         restored=True, started=record["started"], phase=phase,
                         staging=layout["directory"] if retained else None,
                         directory=plan["output"]["directory"]) from exc


def render_still(*, plan):
    """执行 plan_render_still 的完整 data。仅独立未保存后台 CPU Cycles。会更新 Render Result。

    独占暂存目录，在临时合成树上隔离文件分支，自动恢复场景后校验 PNG 并交付到新目录。
    取消、失败或超时不自动重发。检查 error.details 的 started、restored、staging 与 recovery。
    timeout 无法抢占同步宿主渲染。仅恢复冲突时用 restore_still，不删除已写出的文件。
    """
    if type(plan) is not dict or type(plan.get("args")) is not dict or set(plan["args"]) != {"scene_uid", "output_dir"}:
        _invalid("plan", "须提供完整单帧预检 data")
    plan_render_still(**plan["args"])
    try:
        digest(plan)
        supplied = deepcopy(plan)
    except (ValueError, TypeError, RecursionError, OverflowError):
        _invalid("plan", "计划须为有限 JSON 数据")

    def execute():
        with _exclusive():
            return _execute(supplied)
    return execute
