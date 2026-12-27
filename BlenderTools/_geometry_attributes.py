"""区分原网格、求值组件和实例数据的属性域。"""

from collections import Counter
from math import isfinite

from ._core import QueryError, checked
from ._geometry import mesh_view
from ._geometry_nodes import _value
from ._geometry_result import evaluated, follow, validate_path
from ._materials import paging
from ._plans import _validate_uid
from ._queries import _host, _identity, _invalid, _page, _target, _text


COMPONENTS = ("MESH", "INSTANCES", "POINTCLOUD", "CURVES")
DOMAINS = ("POINT", "EDGE", "FACE", "CORNER", "INSTANCE", "CURVE")
_NUMERIC = {"INT", "INT8", "FLOAT", "BOOLEAN"}
_VALUES = dict(FLOAT_VECTOR="vector", FLOAT2="vector", FLOAT_COLOR="color", BYTE_COLOR="color",
               QUATERNION="value", FLOAT4X4="value", INT32_2D="value", INT16_2D="value", STRING="value")


def _describe(attribute, domain, sample_offset, sample_limit):
    values = attribute.data
    kind = attribute.data_type
    key = "value" if kind in _NUMERIC else _VALUES.get(kind)
    # 实例适配点云的 position 不是实例位置。实例位移只从 instance_transform 取。
    if domain == "INSTANCE" and attribute.name == "position":
        key = None
    row = dict(name=attribute.name, domain=domain, storage_domain=attribute.domain,
               data_type=kind, count=len(values), internal=attribute.is_internal, samples=None, stats=None)
    if key is not None:
        end = min(len(values), sample_offset+sample_limit)
        row.update(samples=[_value(getattr(values[i], key)) for i in checked(range(sample_offset, end))],
                   next_sample_offset=end if end < len(values) and sample_limit else None)
    if kind in _NUMERIC and len(values):
        low = high = None
        total = 0
        for item in checked(values):
            value = item.value
            if not isfinite(value):
                raise QueryError("INVALID_RESULT", "标量属性包含非有限值", attribute=attribute.name)
            low = value if low is None else min(low, value)
            high = value if high is None else max(high, value)
            total += value
        row["stats"] = dict(min=low, max=high, mean=total/len(values))
    return row


def geometry_attributes(*, uid, source="EVALUATED", component="MESH", reference_path=(),
                        attribute=None, domain=None, include_internal=False, offset=0, limit=20,
                        sample_offset=0, sample_limit=4):
    """按名称、组件和域分页检查属性。ORIGINAL 仅读原网格，EVALUATED 读取整栈最终几何。

    reference_path 按实例引用索引进入几何集合。实例域记 INSTANCE，适配点云实际存储域另列。
    标量统计覆盖当前行全部元素，样本每行最多 16。可指定名称读取内部属性，未知类型只报元数据。
    """
    _validate_uid("uid", uid)
    paging(offset, limit)
    path = validate_path(reference_path)
    _text("attribute", attribute)
    if type(source) is not str or source not in ("ORIGINAL", "EVALUATED"):
        _invalid("source", "需要 ORIGINAL 或 EVALUATED")
    if type(component) is not str or component not in COMPONENTS:
        _invalid("component", "未知几何组件")
    if source == "ORIGINAL" and (path or component != "MESH"):
        _invalid("source", "原始来源仅支持根网格")
    if domain is not None and (type(domain) is not str or domain not in DOMAINS):
        _invalid("domain", "未知属性域")
    if type(include_internal) is not bool:
        _invalid("include_internal", "需要布尔值")
    if type(sample_offset) is not int or sample_offset < 0:
        _invalid("sample_offset", "需要非负整数")
    if type(sample_limit) is not int or not 0 <= sample_limit <= 16:
        _invalid("sample_limit", "样本数量限 0 至 16")

    def scan(data, context):
        rows = []
        counts = Counter()
        if data is not None:
            for attr in checked(data.attributes):
                logical = "INSTANCE" if component == "INSTANCES" else attr.domain
                if (attribute is not None and attr.name != attribute or
                        domain is not None and logical != domain or
                        attribute is None and not include_internal and attr.is_internal):
                    continue
                counts[logical] += 1
                rows.append((attr, logical))
        rows.sort(key=lambda row: (row[1], row[0].name))
        page = _page(rows, offset, limit, lambda pair: _describe(*pair, sample_offset, sample_limit))
        return dict(context, **page, source=source, component=component, present=data is not None,
                    reference_path=list(path), domains=dict(counts), sample_offset=sample_offset,
                    sample_limit=sample_limit)

    def read():
        if source == "ORIGINAL":
            bpy, scene, layer = _host()
            obj = _target(scene, layer, None, uid)
            with mesh_view(bpy, layer, obj, source) as view:
                return scan(view.data, dict(object=_identity(obj), frame=scene.frame_current,
                                            subframe=scene.frame_subframe))
        bpy, _, _, root, context = evaluated(uid)
        tree = follow(bpy, root, path)
        data = tree.instances_pointcloud() if component == "INSTANCES" else getattr(tree, component.lower())
        return scan(data, context)
    return read
