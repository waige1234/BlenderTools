# UV 岛间重叠检查

用 `uv_overlaps` 检查 UV 岛之间的正面积覆盖。默认比较一个网格同层内的不同岛，传 `object_uids` 后仅比较不同对象之间的岛。整岛叠放、局部相交、镜像共用和跨块相交都会命中。只接边或接点不会命中。检查使用实际 UV 坐标，负坐标和超出 0–1 的坐标不会被折回到首块。

## 先看原始层，再看修改器求值

在 Blender 对象模式下激活目标网格。省略 `layer` 时采用活动 UV 层。若想检查特定的渲染层，请明确传入它的名称。

```python
import BlenderTools as bt

def read(reply):
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    return reply["data"]

base = read(bt.uv_overlaps())
print(base["layer"], base["status"], base["unexpected"], base["items"])

if base["layer"] is not None:
    result = read(bt.uv_overlaps(uid=base["uid"], layer=base["layer"],
                                source="EVALUATED", limit=5))
    print(result["status"], result["unexpected"], result["items"])
```

`ORIGINAL` 和 `EVALUATED` 需要对象模式。正在编辑时可用 `source="EDIT"` 读取 BMesh，序号按当次迭代顺序。检查覆盖全部面，不会切换模式或改变选择。岛号是岛内最小面号，对应同来源、同层、同 `epsilon` 的 `uv_islands`。换来源、帧、拓扑或 UV 连通关系后要重新确认。默认 `epsilon=1e-6` 用于判断共边两端是否连通，不会忽略细小正面积的覆盖。

| 返回值 | 含义 |
| --- | --- |
| `status="PASS"` | 检查完整，没有未获允许的岛对。 |
| `status="FAIL"` | 检查完整，存在未获允许的岛对。调用仍可返回 `ok=True`。 |
| `status="EMPTY"` | 该层没有面。 |
| `status="NO_UV"` | 未找到活动层。明确指定的层不存在时返回错误 `UV_LAYER_NOT_FOUND`。 |
| `status="INCOMPLETE"` | 有无法判定的面或达到工作量上限。检查 `invalid_faces` 和 `budget_exhausted`。 |

`complete=False` 时，`total`、`allowed`、`unexpected` 均为 `None`。`known_total` 与 `known_unexpected` 只是已经确认的下界。即使两者都为 0，也不能判为通过。

每个命中的岛对只计一次，`items` 先列未获允许的对。`islands` 为两岛编号，`faces` 按同样顺序给出一对确实相交的面。`limit` 为 1–100，默认 10，只限制回传。保持条件不变，将 `next_offset` 传给下次的 `offset` 翻页，直到它为 `None`。

## 查同一张贴图上的多个对象

先用 `bt.objects` 取得本次会话内要共用贴图的对象 UID。请按实际共用关系列出对象，工具不会猜测材质、节点或图像是否相同。同名 UV 层也不一定用于同一张贴图。

```python
def inspect_atlas(object_uids, layer, source="ORIGINAL", allow_pairs=()):
    options = dict(object_uids=object_uids, layer=layer, source=source,
                   allow_pairs=allow_pairs, limit=10, timeout=60)
    first = page = read(bt.uv_overlaps(**options))
    print(first["objects"], first["status"], first["unexpected"])
    while True:
        if page["report_digest"] != first["report_digest"]:
            raise RuntimeError("分页期间报告发生变化，请重新检查")
        for row in page["items"]:
            print(row["islands"], row["faces"], row["allowed"])
        if page["next_offset"] is None:
            return first["status"]
        page = read(bt.uv_overlaps(**options, offset=page["next_offset"]))
```

- `object_uids` 需要 2–100 个不同的当前视图层网格对象 UID，包括明确列出的隐藏对象。不可同时传 `name` 或 `uid`。只在对象模式使用 `ORIGINAL` 与 `EVALUATED`。同一网格由几个对象使用就分别检查几次，各自的修改器独立求值。若还要查每个对象内部的重叠，请另外逐个调用单对象查询。
- 给定 `layer="UVMap"` 时，在每件对象上按名称找层，不要求层序号一致。`layer=None` 取各自活动层，即使名称不同仍按同一张贴图的坐标比较。顶层 `layer` 为指定层名，或所有对象一致的活动层名，否则为 `None`。查看 `objects` 中每个对象的 `uid`、原始网格 `data_uid`、实际 `layer`、`island_count` 和 `issues`。跨对象默认额外返回 `objects` 和 `report_digest`，`scope="CROSS_OBJECTS"`。
- 例如 `islands=[[41, 0], [52, 3]]`、`faces=[1, 4]` 表示对象 41 的岛 0 中的面 1 与对象 52 的岛 3 中的面 4 相交。确认该岛对可以共用时，传 `allow_pairs=[[[41, 0], [52, 3]]]`。只允许清单中的不同对象，不接受单独的岛号。不要直接复制示例里的 UID。换到求值来源须复核岛号，修改器可能引入新的岛。
- 任何对象缺少指定层、没有活动层、包含无效面，或求值后有未实现实例等未计入的组件，都会使整份报告为 `INCOMPLETE`。缺层可从 `issues` 中的 `UV_LAYER_NOT_FOUND` 或 `NO_UV` 定位。顶层 `invalid_faces.indices` 为 `[对象 UID, 面号]` 列表。仍可查看有效对象间的见证面。若允许列表引用了查不到的岛号，返回 `UV_ISLAND_NOT_FOUND`。能确认完整但不足两件对象有岛时返回 `EMPTY`。
- 每次查询重新检查整个清单，分页仅限制岛对与无效面证据。对象表按输入顺序列出。摘要对比同一会话中各页的对象信息和重叠报告，不保证 UV 坐标或文件完全相同。

## 明确允许共用，预检整岛移动

单对象查询和变换计划使用单层岛号。确认某两岛确实需要共用贴图后，再将对应的岛号加入 `allow_pairs`。例如岛 0 和岛 2 对应 `[[0, 2]]`，反向写法等价。列表不能重复，未知岛号报 `UV_ISLAND_NOT_FOUND`。允许范围覆盖两岛之间的所有相交面，不区分相交面积。结果中仍保留该对，标记 `allowed=True`。顶层 `allowed` 统计实际命中的允许对数。

以下函数先检查原始层，再按写回 Blender 的单精度坐标预检移动。示例只生成计划。

```python
def inspect_move(uid, layer, island, translation, allow_pairs=()):
    options = dict(uid=uid, layer=layer, allow_pairs=allow_pairs)
    before = read(bt.uv_overlaps(**options))
    plan = read(bt.plan_uv_transform(**options, islands=[island],
                                     translate=translation, check_overlaps=True))
    print(before["status"], plan["overlap_after"], plan["conflicts"])
    return plan
```

- `check_overlaps` 默认关闭，保留旧计划的行为。传入非空允许列表时必须启用。查询最多接受 50,000 对，变换计划最多接受 100 对。
- 启用后检查整个原始层。可移动岛来消除已有重叠。移动后任何未获允许的重叠都会阻止执行，包括未移动岛之间的残留。查看 `conflicts.overlap_islands`。
- 原始或拟写入状态检查不完整时，`overlap_incomplete` 阻止写入。断边或分岛发生变化时，`overlap_partition_changed` 阻止沿用旧岛号，此时 `overlap_after=None`。固定面角、退化和属性保护继续生效。
- 仅对 `ready=True` 的完整计划使用 `bt.model(plan=plan)`。默认预览并恢复。如在独立工作副本中传入 `keep=True`，应保存返回的 `data["recovery"]`，在同一会话用 `bt.restore_model(token=...)` 恢复并复查原始与求值结果。预检只保护当前对象的原始层。若与其他对象共用贴图，请在保留副本期间和恢复后分别用相同的对象清单复查跨对象原始与求值结果。

## 能力边界与复测

按 UV 面自身的简单轮廓拆分凹多边形，以整数方向判断排除仅接触的三角形。含非有限值、零面积、自交或无法可靠拆分的面会标为不完整。单次检查对所有对象的拆分和候选比较共设 2,000,000 个工作量单位，最多记录 50,000 个命中岛对。本工具检查岛间覆盖。单岛内部另用 [uv_self_overlaps](UV_SELF_OVERLAP.md)，按贴图分辨率保护留白和复核烘焙边缘见[第五轮维护](MAINTENANCE_05.md)。

在仓库根目录执行离线测试。实机脚本只可用于独立工厂后台进程，为两条 Blender 命令分别准备新建空目录，用各自的路径替换末尾的目录名。脚本会在其中生成合成样例和回执。

```sh
python -B -m unittest discover -s tests -p "test_uv*.py"
blender --background --factory-startup --disable-autoexec --offline-mode --python-exit-code 1 --python tests/blender_uv_overlap.py -- uv-test-output
blender --background --factory-startup --disable-autoexec --offline-mode --python-exit-code 1 --python tests/blender_uv_overlap_cross.py -- uv-cross-output
```

样例的原始层有两个岛，其中一个跨块，没有重叠。阵列求值后出现两对，允许两对后通过。另测编辑模式临时覆盖、只接边、退化保护、合并岛保护、共享副本预览与保留后的恢复。

跨对象样例在 Blender 5.1.2 工厂后台使用两个共用原始网格的对象，其中一件带两份阵列。两个对象各自的内部重叠不计入下表。

| 状态 | 跨对象原始岛对 | 跨对象求值岛对 |
| --- | ---: | ---: |
| 变换前或预览恢复后 | 2 | 4 |
| 在独立副本上把第一岛移至仅接边 | 1 | 2 |
| 恢复共享网格并重新打开基线 | 2 | 4 |

只允许原始的两对时，求值后新增的两对仍需复查。另一个对照对象改用不同活动层后，按活动层检查为 0 对，指定共同的 `Offset` 层为 2 对。加入缺层对象、退化面或未实现的实例时，检查均为 `INCOMPLETE`。
