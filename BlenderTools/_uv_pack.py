"""多对象单块图集排布的只读入口。"""

from dataclasses import dataclass

from ._queries import _epsilon, _invalid, _text
from ._uv_overlap import _allow_pairs, _object_ids


@dataclass
class UVPackPlan:
    spec: dict

    def __call__(self):
        from ._uv_pack_edit import assess

        return assess(self.spec)[0]


def plan_uv_pack(*, object_uids, layer, margin=0.01, allow_pairs=(), epsilon=1e-6, limit=10):
    """预检 2 至 100 个网格对象同名原始层的整岛排布，目标为 [0, 1] 单块。

    含固定面角的整岛、allow_pairs 如 [[[uid_a, 0], [uid_b, 2]]] 指定的两端均留在原位。
    可移动岛仅平移和等比缩小，margin 为与块边界、其他岛包围盒的最小 UV 间距。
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
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "需要 1 至 100 的整数")
    if type(allow_pairs) not in (list, tuple) or len(allow_pairs) > 100:
        _invalid("allow_pairs", "排布计划最多允许 100 对")
    allowed = _allow_pairs(allow_pairs, ids, allow_within=True)
    return UVPackPlan(dict(action="UV_PACK", object_uids=sorted(ids), layer=layer,
                           margin=float(margin), epsilon=_epsilon(epsilon), limit=limit,
                           allow_pairs=[[list(i), list(j)] for i, j in sorted(allowed)]))


def execute(request, supplied, keep, pending):
    from ._uv_pack_edit import execute as run

    return run(request, supplied, keep, pending)


def restore(record):
    from ._uv_pack_edit import restore as undo

    return undo(record)
