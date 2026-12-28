"""当前构建的只读接口探测，分开报告注册、属性、上下文和动态选项。"""

from ._core import checked
from ._exchange_formats import exchange_formats, _operator
from ._queries import _host


# 仅列实际实现依赖的代表性接口。字段类型正确不代表调用一定成功。
RNA = {
    "ID": {"session_uid": "INT", "users": "INT"},
    "Scene": {"frame_current": "INT", "frame_subframe": "FLOAT", "camera": "POINTER",
              "compositing_node_group": "POINTER"},
    "Object": {"data": "POINTER", "modifiers": "COLLECTION", "mode": "ENUM"},
    "Mesh": {"vertices": "COLLECTION", "uv_layers": "COLLECTION", "attributes": "COLLECTION"},
    "Armature": {"bones": "COLLECTION", "collections": "COLLECTION"},
    "PoseBone": {"matrix": "FLOAT", "constraints": "COLLECTION"},
    "Action": {"slots": "COLLECTION", "layers": "COLLECTION"},
    "AnimData": {"action_slot": "POINTER", "nla_tracks": "COLLECTION"},
    "ActionKeyframeStrip": {"channelbags": "COLLECTION"},
    "FCurve": {"keyframe_points": "COLLECTION"},
    "NlaStrip": {"action_slot": "POINTER", "scale": "FLOAT", "use_reverse": "BOOLEAN"},
    "Material": {"node_tree": "POINTER"},
    "NodeSocket": {"identifier": "STRING", "is_linked": "BOOLEAN"},
    "NodesModifier": {"node_group": "POINTER"},
    "Image": {"tiles": "COLLECTION"},
    "RenderSettings": {"fps": "INT", "fps_base": "FLOAT", "engine": "ENUM"},
    "SpaceView3D": {"camera": "POINTER", "use_local_camera": "BOOLEAN"},
    "PointCache": {"is_baked": "BOOLEAN", "use_disk_cache": "BOOLEAN", "index": "INT"},
}
OPERATORS = {
    "object.mode_set": {"mode": "EDIT"},
    "object.bake": {"type": "EMIT"},
    "render.render": {"write_still": False},
    "wm.save_as_mainfile": {"copy": True},
    "wm.open_mainfile": {"load_ui": False, "use_scripts": False},
    "ptcache.bake": {"bake": True},
}


def _fields(types):
    missing, incompatible = [], []
    for name, fields in checked(RNA.items()):
        cls = getattr(types, name, None)
        for field, expected in fields.items():
            prop = cls.bl_rna.properties.get(field) if cls else None
            if prop is None:
                missing.append(name+"."+field)
            elif prop.type != expected:
                incompatible.append(dict(path=name+"."+field, expected=expected, actual=prop.type))
    return dict(total=sum(map(len, RNA.values())), missing=missing, incompatible=incompatible)


def compatibility():
    """只读核对当前 Blender 构建、代表性 RNA 字段、操作符及四格式注册状态。

    reference_match 仅比较版本与构建。missing / incompatible 为静态差异，poll 只取当前上下文。
    dynamic 需在实际调用中复核。不会切换模式、执行操作符、写文件或判断整个版本兼容。
    """

    def read():
        bpy, _, _ = _host()
        build = bpy.app.build_hash.decode("ascii", errors="replace")
        rows = [_operator(bpy, k, v) for k, v in checked(OPERATORS.items())]
        formats = []
        seen = {row["name"] for row in rows}
        for fmt in exchange_formats()()["items"]:
            formats.append(dict(format=fmt["format"], blockers=fmt["blockers"],
                                dynamic=fmt["exporter"]["dynamic"]))
            for op in [fmt["exporter"], *fmt["importers"]]:
                if op["name"] not in seen:
                    rows.append(op)
                    seen.add(op["name"])
        return dict(version=bpy.app.version_string, build=build, background=bpy.app.background,
                    reference_match=tuple(bpy.app.version) == (5, 1, 2) and build == "ec6e62d40fa9",
                    mode=bpy.context.mode, rna=_fields(bpy.types), operators=rows, formats=formats,
                    unavailable=[r["name"] for r in rows if not r["registered"]],
                    context_blocked=[r["name"] for r in rows if r["registered"] and not r["poll"]])
    return read
