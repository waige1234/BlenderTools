"""从 UV 岛包围盒检查像素空间，再按实际样本的八邻域扩展图集边距。"""

from array import array

from ._core import QueryError, check_time, checked


def inspect_margin(ids, layer, source, size, margin_px):
    """预检时采用保守包围盒，实际栅格仍在合并时单独复核。"""
    from ._queries import _host
    from ._uv import inspect_uv
    from ._uv_overlap import _entries
    from ._uv_pack_layout import pixel_clearance

    boxes = {}
    bpy, scene, view_layer = _host()
    issues = []
    for row, geo in _entries(bpy, scene, view_layer, ids, source, layer):
        if row["issues"] or geo is None:
            issues.append(row["uid"])
            continue
        groups = {}
        inspect_uv(geo, 1e-6, 1, groups=groups)
        if not groups or sum(map(len, groups.values())) != len(geo.faces):
            issues.append(row["uid"])
            continue
        starts = [0]
        for vertices in checked(geo.faces):
            starts.append(starts[-1]+len(vertices))
        for island, faces in checked(groups.items()):
            x0 = y0 = float("inf")
            x1 = y1 = float("-inf")
            for face in checked(faces):
                for i in range(starts[face], starts[face+1]):
                    x, y = geo.uv[i]
                    x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
            boxes[row["uid"], island] = (x0, y0, x1, y1)

    report = pixel_clearance(boxes, set(), size, margin_px)
    if issues or not report["complete"]:
        report.update(complete=False, status="INCOMPLETE", blockers=["ATLAS_MARGIN_INCOMPLETE"],
                      invalid_uids=issues, min_gap_px=None, min_border_px=None, conflict_total=None)
    else:
        report["blockers"] = ["ATLAS_MARGIN_CONFLICT"] if report["conflict_total"] else []
    return dict(report, size=list(size), margin_px=margin_px, island_count=len(boxes))


def donors(owners, width, height, radius):
    """多源广度优先搜索。按行从下往上、从左往右播种，同距离时先到的样本保留。"""
    size = len(owners)
    if (size != width*height or not 1 <= size <= 1048576 or min(width, height) < 1
            or not 0 <= radius <= 64 or not 2 <= max(owners) <= 16
            or set(owners)-{0} != set(range(1, max(owners)+1))):
        raise QueryError("ATLAS_INVALID_COVERAGE", "图集像素归属清单不完整")
    donor = array("i", [-1])*size
    distance = bytearray(size)
    queue = array("I")
    for i, owner in enumerate(owners):
        if not i % 8192:
            check_time()
        if owner:
            y, x = divmod(i, width)
            if min(x, y, width-1-x, height-1-y) < radius:
                raise QueryError("ATLAS_MARGIN_BORDER", "实际覆盖像素离边界过近",
                                 member=owner-1, x=x, y=y, margin_px=radius)
            donor[i] = i
            queue.append(i)

    # 两个波前相遇时，若最短链长不超过 2p，至少有一个像素被两侧共同要求。
    head = 0
    while head < len(queue):
        if not head % 4096:
            check_time()
        i = queue[head]
        head += 1
        depth = distance[i]
        if depth == radius:
            break
        seed = donor[i]
        owner = owners[seed]
        # 边界已在播种时核实，深度小于 radius 的样本不会越过图像边界。
        for j in (i-width-1, i-width, i-width+1, i-1, i+1, i+width-1, i+width, i+width+1):
            previous = donor[j]
            if previous == -1:
                donor[j] = seed
                distance[j] = depth+1
                queue.append(j)
            elif owners[previous] != owner and depth+1+distance[j] <= 2*radius:
                raise QueryError("ATLAS_MARGIN_COLLISION", "两个对象的实际像素边距相交",
                                 members=[owner-1, owners[previous]-1], x=j % width, y=j//width)
    return donor


def pad_atlas(result, owners, width, height, margin_px):
    """只有所有权核查通过后才写合并缓冲。只复制原始样本，永不重写核心。"""
    donor = donors(owners, width, height, margin_px)
    if len(result) != 4*len(donor):
        raise QueryError("ATLAS_SIZE_MISMATCH", "合并缓冲尺寸不符")
    counts = [0]*max(owners)
    missing = 0
    for i, source in enumerate(donor):
        if not i % 8192:
            check_time()
        if source < 0:
            missing += 1
        elif not owners[i]:
            result[i*4:i*4+4] = result[source*4:source*4+4]
            counts[owners[source]-1] += 1
    return dict(size=[width, height], margin_px=margin_px, padded_pixels=sum(counts), remaining=missing,
                members=[dict(index=i, padded_pixels=n) for i, n in enumerate(counts)])


def inspect_stage(path, owners, result, width, height, margin_px):
    """暂存文件是最终量化后的 RGB8，以其中的实际供体颜色作为基准。"""
    from ._atlas_edges import inspect_stage as verify

    return verify(path, owners, width, height, margin_px)
