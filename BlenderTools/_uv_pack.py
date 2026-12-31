"""多对象单块图集排布的只读入口。"""

from dataclasses import dataclass

from ._atlas_limits import MAX_PIXELS
from ._queries import _epsilon, _invalid, _text
from ._uv_overlap import _allow_pairs, _object_ids


@dataclass
class UVPackPlan:
    spec: dict

    def __call__(self):
        from ._uv_pack_edit import assess

        return assess(self.spec)[0]


def plan_uv_pack(*, object_uids, layer, margin=0.01, allow_pairs=(), epsilon=1e-6, limit=10,
                 image_size=None, margin_px=None):
    """预检 2 至 100 个网格对象同名原始层的整岛排布，目标为 [0, 1] 单块。

    含固定面角的整岛、allow_pairs 如 [[[uid_a, 0], [uid_b, 2]]] 指定的两端均留在原位。
    可移动岛仅平移和等比缩小，margin 为与块边界、其他岛包围盒的最小 UV 间距。
    可先用离线 atlas_spacing 按目标 MipMap 层级计算 pack_args。
    同时传 image_size=[宽, 高] 和 margin_px=0 至 64 时改按像素计算，块边至少 p，
    非许可岛间至少 2p，包含固定岛。像素模式对疑似相交的边距复核八邻域轮廓距离。
    所有模式阻止岛内自重叠和无法核实的排布。
    同时检查对象内与对象间的岛对。仅 ready=True 的完整 data 可交给 model。
    默认预览全部副本后恢复。keep=True 时用同一个 recovery 交给 restore_model。
    """
    ids = _object_ids(object_uids, None, None, "ORIGINAL")
    if ids is None:
        _invalid("object_uids", "必须提供对象清单")
    _text("layer", layer)
    if layer is None:
        _invalid("layer", "必须明确指定原始 UV 层")
    if type(margin) not in (int, float) or not 0 <= margin < 0.5:
        _invalid("margin", "需要 [0, 0.5) 范围内的有限 UV 间距")
    options = {}
    if image_size is not None or margin_px is not None:
        if (type(image_size) not in (tuple, list) or len(image_size) != 2
                or any(type(i) is not int or not 1 <= i <= MAX_PIXELS for i in image_size)
                or image_size[0] * image_size[1] > MAX_PIXELS):
            _invalid("image_size", f"需要正整数 [宽, 高]，像素总数不超过 {MAX_PIXELS}")
        if type(margin_px) is not int or not 0 <= margin_px <= 64:
            _invalid("margin_px", "需要 0 至 64 的整数像素")
        if margin != 0.01:
            _invalid("margin", "像素边距替代默认 UV 间距，不可同时指定自定义 margin")
        options.update(image_size=list(image_size), margin_px=margin_px)
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "需要 1 至 100 的整数")
    if type(allow_pairs) not in (list, tuple) or len(allow_pairs) > 100:
        _invalid("allow_pairs", "排布计划最多允许 100 对")
    allowed = _allow_pairs(allow_pairs, ids, allow_within=True)
    return UVPackPlan(dict(action="UV_PACK", object_uids=sorted(ids), layer=layer,
                           margin=float(margin), epsilon=_epsilon(epsilon), limit=limit,
                           allow_pairs=[[list(i), list(j)] for i, j in sorted(allowed)], **options))


def execute(request, supplied, keep, pending):
    from ._uv_pack_edit import execute as run

    return run(request, supplied, keep, pending)


def restore(record):
    from ._uv_pack_edit import restore as undo

    return undo(record)
