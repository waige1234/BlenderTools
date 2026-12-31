"""逐件独立烘焙，用宿主返回的覆盖通道合并。第一张临时图只在全部完成后接收合并结果。"""

from array import array
from hashlib import sha256
import re

from . import _bake_copy as copies, _bake_delivery as delivery, _bake_state as state, _projection as projection
from ._core import QueryError, check_time, checked
from ._plans import digest
from ._queries import _host


def recheck(record):
    return digest([projection.recheck(child) for child in checked(record["members"])])


def create(record, plan):
    report = plan["report"]
    members = record["members"] = []
    record["island_counts"] = [(row.get("self_overlap") or {}).get("island_count")
                               for row in report["atlas"]["members"]]
    record["atlas_layer"] = report["atlas"].get("uv_layer")
    for row in checked(report["atlas"]["members"]):
        child = dict(uid=row["uid"], source=row["guard"], atlas_member=True, sources=record["sources"] or [],
                     controls=record.get("controls"),
                     selection=record["selection"], projection_uv=record["projection_uv"],
                     owned={k: [] for k in ("objects", "meshes", "images", "materials", "scenes")})
        members.append(child)
        details = dict(images=report["images"], slots=row["slots"], projection=row["projection"])
        child["copy"] = projection.create(child, dict(report=details))
        if "applied" in child:
            state._require(record.setdefault("applied", child["applied"]) == child["applied"], "CHANGE_MISMATCH")
    return members[0]["copy"]


def _pixels(image):
    data = array("f", [0]) * len(image.pixels)
    image.pixels.foreach_get(data)
    return data


def _packed(value):
    return re.escape(array("f", [value]).tobytes())


# 与 foreach_get 使用同一主机浮点表示。按连续的完整像素合并，不量化透明度。
_ALPHA = re.compile(b"(?:" + _packed(0.) + b"|" + _packed(-0.) + b")+|((?:" + _packed(1.) + b")+)")


def _merge(data, result, owners, index):
    count = 0
    state._require(len(data) == len(result) == len(owners)*4, "ATLAS_SIZE_MISMATCH")
    for base in range(0, len(owners), 16384):
        check_time()
        alpha = data[base*4+3:(base+16384)*4:4].tobytes()
        pos = 0
        while pos < len(alpha):
            run = _ALPHA.match(alpha, pos)
            state._require(run is not None, "ATLAS_AMBIGUOUS_PIXEL")
            pos = run.end()
            if not run.lastindex:
                continue
            start = base+run.start()//data.itemsize
            stop = base+pos//data.itemsize
            if owners.count(0, start, stop) != stop-start:
                i = next(i for i in range(start, stop) if owners[i])
                raise QueryError("ATLAS_PIXEL_CONFLICT", "同一像素有多个写者", pixel=i,
                                 previous=owners[i]-1, current=index)
            owners[start:stop] = bytes([index+1])*(stop-start)
            result[start*4:stop*4] = data[start*4:stop*4]
            count += stop-start
    state._require(count, "ATLAS_EMPTY_MEMBER")
    return count


def invoke(record, bpy, options, operator):
    first = record["members"][0]
    image, = copies.targets(first, bpy)
    width, height = image.size
    owners = bytearray(width * height)
    background = (.5, .5, 1., 1.) if options["type"] == "NORMAL" else (0., 0., 0., 1.)
    result = array("f", background) * len(owners)
    counts = []
    for i, child in enumerate(checked(record["members"])):
        projection.verify(child)
        # NORMAL 的宿主清底会把未覆盖区也写成不透明。只清零自己的空白副本。
        target, = copies.targets(child, bpy)
        target.pixels.foreach_set(array("f", [0]) * len(target.pixels))
        status = projection.invoke(child, bpy, options, operator)
        if status != {"FINISHED"}:
            return status
        projection.verify(child)
        target, = copies.targets(child, bpy)
        state._require(target.is_dirty, "ATLAS_UNWRITTEN_MEMBER")
        data = _pixels(target)
        child["pixel_guard"] = sha256(data).hexdigest()
        count = _merge(data, result, owners, i)
        del data
        counts.append(dict(uid=child["uid"], pixels=count))
    verify(record)
    coverage = dict(members=counts, size=[width, height], uncovered=owners.count(0))
    if record.get("margin_px"):
        from ._atlas_margin import pad_atlas
        coverage["padding"] = pad_atlas(result, owners, width, height, record["margin_px"])
    record["atlas_owners"] = owners
    image.pixels.foreach_set(result)
    del result
    image.update()
    first["pixel_guard"] = sha256(_pixels(image)).hexdigest()
    record["atlas_result"] = coverage
    return {"FINISHED"}


def inspect_stage(record):
    """仅接受与已核验暂存图一致的 PNG。失败时仍处在保存阶段，不产生续交凭据。"""
    from ._atlas_margin import inspect_stage as inspect_edges

    owners = record.pop("atlas_owners")
    image, = record["images"]
    width, height = image["size"]
    path = delivery.checked_atlas_path(record)
    report = inspect_edges(path, owners, None, width, height, record["margin_px"])
    checked_count = record["atlas_result"]["padding"]["padded_pixels"] if record["margin_px"] else 0
    state._require(report["complete"] and report["status"] == "PASS" and not report["contaminated_pixels"]
                   and report["checked_pixels"] == checked_count,
                   "ATLAS_EDGE_CHECK_FAILED")
    delivery.checked_atlas_path(record)
    if record["margin_px"]:
        record["atlas_result"]["edge_check"] = report
    else:
        record["atlas_result"]["profile"] = report["profile"]
    counts = record.get("island_counts", ())
    if counts and (not record.get("atlas_layer") or any(type(n) is not int or n <= 0 for n in counts)):
        record["atlas_result"]["island_check"] = dict(status="INCOMPLETE", complete=False, reason="NO_MANIFEST")
    elif any(n > 1 for n in counts):
        from ._atlas_islands import attach
        attach(record, report["profile"], owners)


def verify(record):
    bpy, _, _ = _host()
    for child in checked(record["members"]):
        if "expected" in child:
            projection.verify(child)
        if "pixel_guard" in child:
            image, = copies.targets(child, bpy)
            state._require(sha256(_pixels(image)).hexdigest() == child["pixel_guard"], "ATLAS_PIXELS_CHANGED")


def restore(record):
    try:
        # 所有成员通过复核之后才清场，避免前一件已删除、后一件才发现冲突。
        verify(record)
    except (Exception, KeyboardInterrupt) as exc:
        raise QueryError("RESTORE_CONFLICT", "图集来源或临时副本改变，保留全部副本待核对",
                         restored=False, recovery_started=False) from exc
    for child in reversed(record["members"]):
        projection.restore(child)
