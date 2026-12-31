# 跨对象 UV 图集排布

`plan_uv_pack` 将多个网格同名 UV 层的岛排入一个 0–1 图块。它先锁定需要保留位置的岛，再为可移动的岛寻找空位。适合把一批静态网格的已有展开结果整理到同一张贴图。不会展开网格、生成贴图或修改材质。

## 确认范围和保护关系

在 Blender 主线程的对象模式下，用 `bt.objects` 取得当前视图层中 2–100 件本地网格的对象 UID。只加入使用这张图集的对象。按指定清单处理，隐藏对象也会参与。共用一个原始网格的对象各自占用图集位置。先用 [UV 重叠检查](UV_OVERLAPS.md) 确认共用意图，用 `bt.uv_islands` 核对指定原始层的岛号与固定面角。

```python
import BlenderTools as bt

def data(reply):
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    return reply["data"]

def inspect_layout(uids, layer, allow_pairs=()):
    plan = data(bt.plan_uv_pack(object_uids=uids, layer=layer, margin=8/2048,
                                allow_pairs=allow_pairs, limit=10, timeout=60))
    print(plan["status"], plan["blockers"], plan["protected"])
    print(plan["changed_objects"], plan["changed_loops"], plan["scale"])
    print(plan["overlap_before"], plan["overlap_after"])
    return plan
```

- `layer` 必须是每个对象上都存在的同名原始 UV 层。`epsilon` 默认 0.000001，决定岛连通性，与 `uv_islands` 一致。
- 任一面角被固定时，所在整岛保留原坐标。明确允许叠放的岛也保持原位。若已确认对象 A 的岛 0 与对象 B 的岛 3 应共用，可传 `allow_pairs=[[[uid_a, 0], [uid_b, 3]]]`。同对象两个不同岛也可配对。每对必须实际重叠，列表不可重复，最多 100 对。三岛相互覆盖需逐对声明。
- `margin` 为可移动岛包围盒与其他岛包围盒及图块边界的最小 UV 间距，默认 0.01，取值从 0 到小于 0.5。例如 2048 像素方图上 8 像素为 `8/2048`。固定区域之间及其与图块边界可以小于此间距，仍须处在图块内且不能有未许可的正面积重叠。烘焙外扩像素需要单独预留。
- 可移动岛只做平移和统一等比缩小。先尝试保持原尺寸，从长边较大的岛开始放置，每件取可用的最低空位，同高时取最左侧。无解时按 0.85 倍缩小重试，最多尝试 20 轮。预留单精度写回空间，再复核实际面角、间距、岛分区、断边与有向面积。仅使用轴对齐包围盒，不旋转、不填入凹形内部，也不保证达到最密排布。
- `overlap_before` 与 `overlap_after` 同时检查各对象内部的不同岛和对象间的岛对。每个端点都是 `[对象 UID, 岛号]`。`protected`、`placements` 仅展示前 `limit` 个样本，`protected_total` 和 `placement_total` 反映对应总数。计划保留当前对象、共享关系、活跃帧、修改器和数据指纹。

| 计划结果 | 如何处理 |
| --- | --- |
| `READY` | 核对对象、保护范围、移动前后读数和缩小比例。可用整个 `data` 预览。 |
| `NO_CHANGE` | 图集已符合约束，无需执行。 |
| `BLOCKED` | 先看 `blockers`。不执行部分排布。缺少 UV、退化、无法验证、未支持的属性和数据依赖均可能阻止写入。 |
| `PROTECTED_OVERLAP`、`PROTECTED_OUTSIDE_TILE` | 检查原位保护区域的冲突或越界。仅在明确需要共用时声明岛对。 |
| `NO_SPACE`、`PACK_BUDGET_EXHAUSTED` | 指定间距下找不到空位，或已用完布局工作量预算。可复查固定区域、间距和图集成员。 |
| `ALLOW_PAIR_NOT_OVERLAPPING` | 许可列表中至少有一对没有实际覆盖，请重新确认源层和岛号。 |

## 预览、临时保留与恢复

请先保存独立的工作副本。预览也会实际挂接副本，可能使文件标脏。只有 `ready=True` 的完整计划能执行。外部改动后重新预检。

```python
def preview(plan):
    if not plan["ready"]:
        raise ValueError(plan["status"])
    report = data(bt.model(plan=plan, timeout=60))
    print(report["restored"], report["after"], report["evaluated_after"])

def inspect_retained(plan):
    kept = data(bt.model(plan=plan, keep=True, timeout=60))
    token = kept["recovery"]
    try:
        print(kept["copies"], kept["attributes_verified"], kept["geometry_changed"])
        print(kept["evaluated_before"], kept["evaluated_after"])
    finally:
        print(data(bt.restore_model(token=token, timeout=60)))
```

每个发生移动的对象获得独立网格副本，其他使用者保留原始网格。副本须先逐个核对其他 UV 层、固定状态、形态键、材质引用与其他受支持属性，再统一切换并检查求值几何。默认预览后恢复。保留时请妥善记录唯一的 `recovery`，保留原始数据，即使它暂时没有使用者。回到同一进程、模块、文件、帧和视图层恢复。恢复前会核对整批对象、共享使用者、源和副本。遇到外部修改先检查现场，避免强行覆盖。恢复凭据成功使用后失效，不跨重开、撤销或模块重载。

### 排布或恢复中断后

- 默认预览若在恢复时失败，先读取 `reply["error"]["details"]`。仅当 `retryable=True` 且有 `recovery` 时，工具已核实整批仍挂接排布后的副本，原始与求值读数保持一致。保存此凭据，核对 `copy_uids` 和现场后再调用 `bt.restore_model(token=details["recovery"])`。不要重新执行排布。
- 显式恢复失败时原凭据仍保留。若实际状态与预检不符，先核对原始引用、源数据、当前副本和共享使用者。预览没有给出可重试凭据时，也须检查现场并保留独立备份。
- 若在准备副本时中断，每个尚未挂接的副本单独核对。只有身份正确、没有使用者、待改面角仍是原值或本次计划的精确值，且其他属性都与原始快照一致时才清理。出现在 `copy_uids` 里的未确认副本需要人工核查，不能当作无用数据直接删除。

`before` 和 `after` 反映原始图集。`evaluated_before` 与 `evaluated_after` 单独报告当前视口依赖图中的跨对象重叠。修改器可能改变岛号，因此求值报告列出全部跨对象命中，不自动套用原始岛的许可列表。还须逐件核对修改器产生的对象内部重叠与实际渲染设置。检查范围不含同一岛内部的折叠、材质节点的额外坐标变换或渲染器使用的重复采样。

## 复测

在仓库根目录执行。后台脚本仅用于工厂启动的独立实例，事先为其新建空目录并替换命令末尾的 `pack-output`。目录中会生成合成基线和回执。

```sh
python -B -m unittest discover -s tests -p "test_uv*.py"
blender --background --factory-startup --disable-autoexec --offline-mode --python-exit-code 1 --python tests/blender_uv_pack.py -- pack-output
```

Blender 5.1.2 工厂后台样例中，两件目标物和一件清单外的物体共用原网格。两个目标各有一个带固定面角的岛和一个明确允许共用的岛。四个保护岛位置不变，其余两岛按 0.52200625 倍缩小并平移，共改动八个面角。

| 检查范围 | 排布前 | 保留副本时 | 恢复后 |
| --- | ---: | ---: | ---: |
| 原始层跨对象重叠 | 7 对 | 2 对，均已许可 | 7 对 |
| 视口求值跨对象重叠 | 14 对 | 4 对，含阵列复制 | 14 对 |

检查同时核对了其他 UV 层、固定标记、形态键、权重和清单外的原始网格。故意改变副本或共享原件时，恢复会在切换任何对象前停止。模拟第二件对象挂接或恢复失败时，第一件回到本次调用前的状态。再次核对后整批恢复成功，重新打开基线文件仍为原来的共享关系与七对原始跨对象重叠。
