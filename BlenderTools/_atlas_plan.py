"""同图集的写者清单。每个低模独立预检，然后用同一 UV 来源核对交叉覆盖。"""

from . import _bake_state as state, _projection as projection
from ._core import checked, QueryError
from ._materials import resolve
from ._plans import _validate_uid, digest
from ._queries import _host, _invalid
from ._uv_overlap import uv_overlaps


def _emission(obj):
    # 只接受根层常量发光，避免透明混合或依赖邻近对象的着色影响覆盖判断。
    for slot in checked(obj.material_slots):
        mat = slot.material
        tree = mat.node_tree
        output = tree.get_output_node("CYCLES")
        links = output.inputs["Surface"].links if output else ()
        if len(links) != 1 or links[0].from_node.type != "EMISSION":
            return False
        shader = links[0].from_node
        if (mat.animation_data or tree.animation_data or any(s.is_linked for s in shader.inputs)
                or any(s.is_linked for s in output.inputs if s.name != "Surface")):
            return False
    return True


def _member(plan, geometry_source):
    info = plan["report"]
    uid = plan["args"]["object_uid"]
    blockers = set(plan["blockers"])
    uv = info["uv"]["target"] if info["uv"] else None
    overlap = self_overlap = None
    if not blockers:
        if info["bake_type"] == "EMIT":
            _, scene, _ = _host()
            obj = resolve(scene.objects, uid, "OBJECT")
            try:
                projection._static(obj)
            except QueryError as exc:
                if exc.code == "TIMEOUT":
                    raise
                blockers.add(exc.code)
            if not _emission(obj):
                blockers.add("ATLAS_CONSTANT_EMISSION_REQUIRED")
        if geometry_source == "EVALUATED":
            overlap = info["projection"]["uv_overlap"]
        else:
            overlap = uv_overlaps(uid=uid, source=geometry_source, layer=uv, limit=5)()
        if not overlap["complete"]:
            blockers.add("ATLAS_UV_INCOMPLETE")
        if overlap["known_total"]:
            blockers.add("ATLAS_ISLAND_OVERLAP")
        from ._uv_self_overlap import uv_self_overlaps
        self_overlap = uv_self_overlaps(uid=uid, source=geometry_source, layer=uv, limit=5)()
        if not self_overlap["complete"]:
            blockers.add("ATLAS_SELF_INCOMPLETE")
        if self_overlap["known_total"]:
            blockers.add("ATLAS_SELF_OVERLAP")
    return dict(uid=uid, guard=plan["guard"], uv=uv, slots=info["slots"], overlap=overlap,
                self_overlap=self_overlap, projection=info.get("projection"),
                image_uids=[i["uid"] for i in info["images"]],
                blockers=sorted(blockers), warnings=info["warnings"])


def plan(*, object_uid, object_uids, geometry_source, margin_px, **options):
    if object_uid is not None or type(object_uids) not in (list, tuple) or not 2 <= len(object_uids) <= 16:
        _invalid("object_uids", "需要 2 至 16 个低模 UID，与 object_uid 互斥")
    ids = list(object_uids)
    for uid in ids:
        _validate_uid("object_uids", uid)
    if len(set(ids)) != len(ids):
        _invalid("object_uids", "图集对象重复")
    readers = [state._single_plan(object_uid=uid, atlas_member=True,
                                  geometry_source=geometry_source, **options) for uid in ids]

    def read():
        bpy, _, _ = _host()
        plans = [fn() for fn in checked(readers)]
        members = [_member(p, geometry_source) for p in checked(plans)]
        args = dict(plans[0]["args"], object_uids=ids)
        del args["object_uid"]
        if margin_px:
            args["margin_px"] = margin_px
        base = plans[0]["report"]
        blockers = {code for row in members for code in row["blockers"]}
        if not bpy.app.background or args["interactive"]:
            blockers.add("BACKGROUND_ATLAS_REQUIRED")
        active, selected = state.selection()
        if active != ids[0] or selected not in ([active], sorted(ids)):
            blockers.add("ACTIVE_SELECTION")
        images = members[0]["image_uids"]
        if len(images) != 1 or any(row["image_uids"] != images for row in members):
            blockers.add("ATLAS_IMAGE_MISMATCH")
        layer = members[0]["uv"]
        if not layer or any(row["uv"] != layer for row in members):
            blockers.add("ATLAS_UV_MISMATCH")
        cross = None
        if not blockers:
            cross = uv_overlaps(object_uids=ids, source=geometry_source, layer=layer, limit=5)()
            if not cross["complete"]:
                blockers.add("ATLAS_UV_INCOMPLETE")
            if cross["known_total"]:
                blockers.add("ATLAS_CROSS_OVERLAP")
        margin = None
        if margin_px and not blockers:
            from ._atlas_margin import inspect_margin
            margin = inspect_margin(ids, layer, geometry_source, base["images"][0]["size"], margin_px)
            blockers.update(margin["blockers"])
            if not margin["complete"]:
                blockers.add("ATLAS_MARGIN_INCOMPLETE")
        checked_self = all(m["self_overlap"] and m["self_overlap"]["complete"] for m in members)
        atlas = dict(object_uids=ids, geometry_source=geometry_source, members=members,
                     uv_layer=layer, cross_uv=cross, overlap_policy="REJECT", margin=margin_px,
                     margin_px=margin_px, margin_check=margin, island_self_overlap_checked=checked_self)
        info = dict(atlas=atlas, scope="ISOLATED_ATLAS", in_place_allowed=False,
                    bake_type=base["bake_type"], bake_options=dict(base["bake_options"], use_clear=False),
                    scene=base["scene"], context=base["context"], output=base["output"],
                    images=base["images"], uv_overlap_checked=bool(cross and cross["complete"]),
                    ready=not blockers, blockers=sorted(blockers),
                    warnings=sorted({code for row in members for code in row["warnings"]}))
        guard = digest([row["guard"] for row in members]) if not blockers else None
        return dict(args=args, ready=not blockers, blockers=sorted(blockers), guard=guard, report=info)
    return read
