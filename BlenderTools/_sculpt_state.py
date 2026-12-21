"""不访问网格元素即可判定的雕刻状态。全文件检查所有者，截断只用于返回。"""

from ._core import checked


MULTIRES_SETTINGS = ("levels", "sculpt_levels", "render_levels", "total_levels",
                     "is_external", "use_sculpt_base_mesh")


def owner_state(bpy, mesh, limit):
    owners, dynamic, multires = [], [], []
    other_mode = False
    for owner in checked(bpy.data.objects):
        if owner.data != mesh:
            continue
        uid = owner.session_uid
        owners.append(uid)
        other_mode |= owner.mode != "OBJECT"
        if owner.use_dynamic_topology_sculpting:
            dynamic.append(uid)
        if any(mod.type == "MULTIRES" for mod in checked(owner.modifiers)):
            multires.append(uid)
    blockers = [key for key, present in (("DYNTOPO", dynamic), ("MULTIRES", multires),
                                        ("OWNER_MODE", other_mode)) if present]
    return dict(users=mesh.users, shared=len(owners) > 1, owner_total=len(owners),
                owner_uids=sorted(owners)[:limit], owners_truncated=len(owners) > limit,
                dyntopo_owner_count=len(dynamic), dyntopo_owner_uids=sorted(dynamic)[:limit],
                multires_owner_count=len(multires), multires_owner_uids=sorted(multires)[:limit],
                blockers=blockers)


def inspect_state(bpy, obj, limit):
    state = owner_state(bpy, obj.data, limit)
    rows = []
    count = 0
    for index, mod in enumerate(checked(obj.modifiers)):
        if mod.type != "MULTIRES":
            continue
        count += 1
        if count <= limit:
            rows.append({"index": index, "name": mod.name, "show_viewport": mod.show_viewport,
                         "show_render": mod.show_render,
                         **{key: getattr(mod, key) for key in MULTIRES_SETTINGS}})
    return dict(state, dyntopo=obj.use_dynamic_topology_sculpting, multires=rows,
                multires_total=count, multires_truncated=count > limit)
