"""合成主结果、文件输出槽与路径风险。只查配置和可选文件元数据。"""

from collections import Counter
import os
import re

from ._compositor import available, inspect, options
from ._core import checked
from ._exchange_materials import _basename, _file_status
from ._queries import _invalid, _page
from ._shader_graph import endpoint, pin


_EXTENSIONS = {"PNG": ".png", "JPEG": ".jpg", "BMP": ".bmp", "TIFF": ".tif", "TARGA": ".tga",
               "OPEN_EXR": ".exr", "OPEN_EXR_MULTILAYER": ".exr", "WEBP": ".webp"}


def _item_name(base, item, fmt, multilayer, frame):
    """普通单视图文件名。复杂模板留给宿主，不生成虚假绝对路径。"""
    extension = _EXTENSIONS.get(fmt)
    suffix = "" if multilayer else item
    if (not extension or not (base or suffix) or frame < 0 or re.search(r"[{}<>/\\]", base+suffix)
            or "#" in suffix or len(re.findall("#+", base)) > 1):
        return None
    prefix = re.sub("#+", lambda m: str(frame).zfill(len(m[0])), base)
    return prefix+suffix+extension


def _path(bpy, owner, raw, include, check):
    """状态与展开独立。未保存的 // 路径不得落到当前工作目录。"""
    unknown = not raw or any(c in raw for c in "{}<>")
    status = "UNRESOLVED" if unknown else _file_status(bpy, owner, raw, check)
    absolute = None
    if status not in ("UNRESOLVED", "UNSAVED_RELATIVE", "NO_PATH"):
        value = bpy.path.abspath(raw, library=owner.library)
        if os.path.isabs(value):
            absolute = os.path.normpath(value)
    return dict(file=_basename(raw or ""), status=status, path=absolute if include else None,
                relative=bool(raw and raw.startswith("//"))), os.path.normcase(absolute) if absolute else None


def _main(bpy, scene, include, check):
    render = scene.render
    raw = render.filepath
    still = raw
    if not raw or raw.endswith(("/", "\\")) or render.use_multiview:
        still = None
    elif render.use_file_extension and not raw.lower().endswith(render.file_extension.lower()):
        still = raw+render.file_extension
    info, key = _path(bpy, scene, still, include, check)
    # frame_path 是宿主动画帧路径，不能用于推断 write_still 的实际文件名。
    animation = None
    if raw and not render.use_multiview and not (raw.startswith("//") and not bpy.data.filepath):
        animation = render.frame_path(frame=scene.frame_current)
    return dict(configured=raw if include else _basename(raw), still=info,
                frame_path=animation if include else _basename(animation or ""),
                format=render.image_settings.file_format, use_extension=render.use_file_extension,
                multiview=render.use_multiview), key


def _file(bpy, scene, graph, path, node, item, include, check):
    multi = node.format.media_type == "MULTI_LAYER_IMAGE"
    override = bool(item and not multi and item.override_node_format)
    fmt = item.format if override else node.format
    filename = None
    if item and not scene.render.use_multiview and "#" not in node.directory:
        filename = _item_name(node.file_name, item.name, fmt.file_format, multi, scene.frame_current)
    raw = os.path.join(node.directory, filename) if filename and node.directory else None
    destination, key = _path(bpy, graph.trees[path], raw, include, check)
    return dict(directory=node.directory if include else None, base=_basename(node.file_name),
                item=item.name if item else None, override=override, multilayer=multi,
                format=fmt.file_format, color_mode=fmt.color_mode, color_depth=fmt.color_depth,
                save_as_render=item.save_as_render if override else node.save_as_render,
                destination=destination), key


def compositor_outputs(*, scene_uid=None, include_paths=False, check_files=False, max_depth=8, offset=0, limit=20):
    """检查根结果、查看器和文件输出项。主静帧候选与宿主动画帧路径在 render 中单列。

    默认只显示文件名。include_paths 返回完整路径，check_files 仅查询元数据。候选限常规单视图名称。
    candidate 表示配置可用，不保证实际执行。冲突仅比较可解析的同次静帧候选，未执行渲染或写入。
    """
    options(scene_uid, max_depth, offset, limit)
    for key, value in (("include_paths", include_paths), ("check_files", check_files)):
        if type(value) is not bool:
            _invalid(key, "需要布尔值")

    def read():
        bpy, scene, graph, context = inspect(scene_uid, max_depth)
        render, main_key = _main(bpy, scene, include_paths, check_files)
        rows, files, targets = [], [], Counter()
        if main_key:
            targets[main_key] += 1
        for (path, name), node in checked(graph.nodes.items()):
            if node.type == "GROUP_OUTPUT" and not path:
                kind = "RESULT"
            elif node.type in ("OUTPUT_FILE", "VIEWER"):
                kind = node.type
            else:
                continue
            sockets = [s for s in checked(node.inputs) if s.bl_idname != "NodeSocketVirtual"]
            items = list(node.file_output_items) if kind == "OUTPUT_FILE" else []
            count = max(len(items), len(sockets), 1)
            for index in checked(range(count)):
                sock = sockets[index] if index < len(sockets) else None
                item = items[index] if index < len(items) else None
                primary = sock is not None and pin(path, sock) in graph.seeds
                peers = graph.peers.get(pin(path, sock), ()) if sock else ()
                source = next((endpoint(other, peer) for edge, state, other, peer in checked(peers)
                               if edge == "LINK" and state == "CONNECTED"), None)
                connected = source is not None
                active = available(graph, path, node)
                candidate = bool(context["use_compositing"] and active and connected and
                                 (primary or kind == "OUTPUT_FILE" and item is not None))
                row = dict(kind=kind, path=list(path), node=name, index=index, mute=node.mute, available=active,
                           identifier=sock.identifier if sock else None, socket=sock.name if sock else None,
                           primary=primary, connected=connected, source=source, candidate=candidate)
                if kind == "OUTPUT_FILE":
                    extra, key = _file(bpy, scene, graph, path, node, item, include_paths, check_files)
                    row.update(extra)
                    # 多层 EXR 的同一节点多通道共用同一个文件。
                    writer = (path, name, None if row["multilayer"] else index)
                    files.append((row, key, writer))
                rows.append(row)
        writers = {(key, writer) for row, key, writer in files if key and row["candidate"]}
        targets.update(key for key, _ in writers)
        for row, key, _ in files:
            row["collision"] = bool(row["candidate"] and key and targets[key] > 1)
        render["collision"] = bool(main_key and targets[main_key] > 1)
        return dict(context, **_page(rows, offset, limit, lambda x: x), render=render,
                    file_items=sum(r["item"] is not None for r, _, _ in files),
                    file_candidates=sum(r["candidate"] for r, _, _ in files),
                    unresolved=sum(r["candidate"] and not k for r, k, _ in files),
                    collisions=sum(n > 1 for n in targets.values()), include_paths=include_paths, check_files=check_files)
    return read
