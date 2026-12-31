# UV 岛间重叠检查

用 `uv_overlaps` 检查同一对象、同一层、不同 UV 岛之间的正面积覆盖。整岛叠放、局部相交、镜像共用和跨块相交都会命中。只接边或接点不会命中。检查使用实际 UV 坐标，负坐标和超出 0–1 的坐标不会被折回到首块。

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

## 明确允许共用，预检整岛移动

确认某两岛确实需要共用贴图后，再将对应的岛号加入 `allow_pairs`。例如岛 0 和岛 2 对应 `[[0, 2]]`，反向写法等价。列表不能重复，未知岛号报 `UV_ISLAND_NOT_FOUND`。允许范围覆盖两岛之间的所有相交面，不区分相交面积。结果中仍保留该对，标记 `allowed=True`。顶层 `allowed` 统计实际命中的允许对数。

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
- 仅对 `ready=True` 的完整计划使用 `bt.model(plan=plan)`。默认预览并恢复。如在独立工作副本中传入 `keep=True`，应保存返回的 `data["recovery"]`，在同一会话用 `bt.restore_model(token=...)` 恢复并复查原始与求值结果。预检不保证修改器产生的新岛也无重叠。

## 能力边界与复测

按 UV 面自身的简单轮廓拆分凹多边形，以整数方向判断排除仅接触的三角形。含非有限值、零面积、自交或无法可靠拆分的面会标为不完整。单次检查对拆分和候选比较共设 2,000,000 个工作量单位，最多记录 50,000 个命中岛对。本工具不检查岛内折叠、不同对象之间的重叠、贴图重复采样或像素留白，也不自动排布。

在仓库根目录执行离线测试。实机脚本只可用于独立工厂后台进程，先准备一个新建的空目录，将命令中的 `uv-test-output` 换成它的路径。脚本会在其中生成合成样例和回执。

```sh
python -B -m unittest discover -s tests -p "test_uv*.py"
blender --background --factory-startup --disable-autoexec --offline-mode --python-exit-code 1 --python tests/blender_uv_overlap.py -- uv-test-output
```

样例的原始层有两个岛，其中一个跨块，没有重叠。阵列求值后出现两对，允许两对后通过。另测编辑模式临时覆盖、只接边、退化保护、合并岛保护、共享副本预览与保留后的恢复。
