"""网格形态键的相对关系与局部坐标差。读取滑块求值时才访问依赖图。"""

from math import hypot, isfinite

from ._bindings import binding_info, resolve_mesh
from ._core import QueryError, checked, check_time
from ._queries import _mesh_options, _page, _text, _uid


SHAPE_DEFAULT_FIELDS = (
    "index", "name", "is_basis", "relative_key", "depth", "status", "dependent_total",
    "value", "slider_min", "slider_max", "mute", "lock_shape", "vertex_group",
    "mask_exists", "interpolation", "frame",
)
_DELTA_FIELDS = ("changed_count", "max_delta", "samples", "samples_truncated")
SHAPE_FIELDS = SHAPE_DEFAULT_FIELDS + (
    "chain", "chain_total", "chain_truncated", "dependents", "dependents_truncated",
    "evaluated_value", "delta_reference",
) + _DELTA_FIELDS


def _resolve_path(rows, name):
    # 只记深度，按需取本页的链样本。长链不用递归，也不为所有节点复制整条祖先链。
    path = {}
    while rows[name]["status"] is None:
        check_time()
        if name in path:
            for node, index in checked(path.items()):
                rows[node]["status"] = "CYCLE" if index >= path[name] else "INVALID_ANCESTOR"
            return
        path[name] = len(path)
        name = rows[name]["relative_key"]
    level = rows[name]["depth"]
    for node in checked(reversed(path)):
        if level is None:
            rows[node]["status"] = "INVALID_ANCESTOR"
        else:
            level += 1
            rows[node].update(depth=level, status="OK")


def relations(keys):
    """按名称保留完整直接父子关系，排除基形的自身引用。绝对键不使用相对关系。"""
    blocks = {k.name: k for k in checked(keys.key_blocks)}
    if len(blocks) != len(keys.key_blocks):
        raise QueryError("INVALID_HIERARCHY", "形态键名称重复，无法确认相对关系")
    rows = {name: dict(relative_key=None, dependents=[], depth=None, status=None)
            for name in checked(blocks)}
    basis = keys.reference_key
    for name, block in checked(blocks.items()):
        row = rows[name]
        if basis is None or blocks.get(basis.name) != basis:
            row["status"] = "INVALID_REFERENCE"
            continue
        if not keys.use_relative:
            row["status"] = "OK"
            continue
        parent = block.relative_key
        if block == basis and (parent is None or parent == basis):
            row.update(depth=0, status="OK")
        elif parent is None:
            row["status"] = "MISSING_PARENT"
        else:
            row["relative_key"] = parent.name
            if blocks.get(parent.name) != parent:
                row["status"] = "MISSING_PARENT"
            else:
                rows[parent.name]["dependents"].append(name)
                if block == basis:
                    row["status"] = "INVALID_REFERENCE"
    for name, row in checked(rows.items()):
        if row["status"] is None:
            _resolve_path(rows, name)
    return rows


def _evaluated(bpy, layer, obj, keys):
    if not any(o == obj for o in checked(layer.objects)):
        raise QueryError("NOT_IN_VIEW_LAYER", "滑块求值需要当前视图层内的网格")
    evaluated = keys.evaluated_get(bpy.context.evaluated_depsgraph_get())
    if not evaluated.is_evaluated or evaluated.original != keys:
        raise QueryError("EVALUATION_UNAVAILABLE", "无法核准求值形态键身份")
    return evaluated.key_blocks


def _deltas(block, reference, size, limit, include_samples):
    if reference is None:
        return dict.fromkeys(_DELTA_FIELDS)
    if len(block.data) != size or len(reference.data) != size:
        raise QueryError("INVALID_GEOMETRY", "形态键与网格顶点数不一致", key=block.name)
    count, peak, samples = 0, 0.0, []
    points = zip(block.data, reference.data, strict=True)
    for index, (point, base) in enumerate(checked(points)):
        delta = [a - b for a, b in zip(point.co, base.co, strict=True)]
        distance = hypot(*delta)
        if not isfinite(distance):
            raise QueryError("INVALID_GEOMETRY", "形态偏移含非有限值", key=block.name, vertex=index)
        if distance:
            count += 1
            peak = max(peak, distance)
            if include_samples and len(samples) < limit:
                samples.append(dict(vertex=index, delta=delta, distance=distance))
    return dict(changed_count=count, max_delta=peak, samples=samples, samples_truncated=count > limit)


def _describe(i, block, basis, obj, rows, evaluated, fields, limit):
    info = rows[block.name]
    depth = info["depth"]
    children = info["dependents"]
    parent = info["relative_key"]
    ref = (block.relative_key if parent else basis) if info["status"] == "OK" else None
    values = dict(info, index=i, is_basis=block == basis, dependent_total=len(children),
                  dependents=children[:limit], dependents_truncated=len(children) > limit,
                  chain_total=depth, chain_truncated=depth > limit if depth is not None else None,
                  delta_reference=ref.name if ref else None)
    if "chain" in fields:
        chain = []
        if depth is not None:
            while parent is not None and len(chain) < limit:
                chain.append(parent)
                parent = rows[parent]["relative_key"]
        values["chain"] = chain if depth is not None else None
    if "mask_exists" in fields:
        mask = block.vertex_group
        values["mask_exists"] = obj.vertex_groups.get(mask) is not None if mask else None
    if "evaluated_value" in fields:
        final = evaluated.get(block.name)
        if final is None:
            raise QueryError("EVALUATION_MISMATCH", "求值数据缺少指定形态键", key=block.name)
        values["evaluated_value"] = final.value
    if any(k in fields for k in _DELTA_FIELDS):
        values.update(_deltas(block, ref, len(obj.data.vertices), limit, "samples" in fields))
    return {k: values[k] if k in values else getattr(block, k) for k in fields}


def shape_keys(*, name=None, uid=None, key=None, offset=0, limit=10, fields=None):
    """按原始网格的键顺序分页检查形态键。key 精确匹配键名，index 保留原序号。

    value 为原始 RNA 读数，evaluated_value 另查当前层依赖图。基形深度为 0，chain 从
    直接父键到基形，dependents 为直接子键。绝对键的相对链和深度为空。changed_count、
    max_delta、samples 比较当前键与直接父键的原始局部坐标，绝对键和基形以基形为参照。
    偏移单位 BU，不套用滑块、遮罩或骨架。异常链不推算偏移。limit 同时限制嵌套样例。
    """
    _text("key", key)
    fields = _mesh_options("shape_keys", name, uid, "ORIGINAL", limit, fields, offset)
    for item, extra in (("chain", ("chain_total", "chain_truncated")),
                        ("dependents", ("dependent_total", "dependents_truncated")),
                        ("samples", ("changed_count", "samples_truncated"))):
        if item in fields:
            fields += tuple(k for k in extra if k not in fields)

    def read():
        bpy, scene, layer, obj = resolve_mesh(name, uid)
        keys = obj.data.shape_keys
        rows = relations(keys) if keys else {}
        basis = keys.reference_key if keys else None
        blocks = keys.key_blocks if keys else ()
        matches = [(i, k) for i, k in enumerate(checked(blocks)) if key is None or key == k.name]
        if key is not None and not matches:
            raise QueryError("SHAPE_KEY_NOT_FOUND", "网格中没有指定形态键", key=key)
        evaluated = None
        if "evaluated_value" in fields and offset < len(matches):
            evaluated = _evaluated(bpy, layer, obj, keys)
        page = _page(matches, offset, limit,
                     lambda pair: _describe(*pair, basis, obj, rows, evaluated, fields, limit))
        active = obj.active_shape_key
        return dict(binding_info(bpy, scene, obj, limit), key_uid=_uid(keys), key_total=len(blocks),
                    basis=basis.name if basis else None, use_relative=keys.use_relative if keys else None,
                    eval_time=keys.eval_time if keys else None, active_key=active.name if active else None,
                    show_only_shape_key=obj.show_only_shape_key,
                    invalid_total=sum(row["status"] != "OK" for row in checked(rows.values())), **page)

    return read
