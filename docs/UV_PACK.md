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
    plan = data(bt.plan_uv_pack(object_uids=uids, layer=layer, margin=0.01,
                                allow_pairs=allow_pairs, limit=10, timeout=60))
    print(plan["status"], plan["blockers"], plan["protected"])
    print(plan["changed_objects"], plan["changed_loops"], plan["scale"])
    print(plan["overlap_before"], plan["overlap_after"])
    return plan
```

- `layer` 必须是每个对象上都存在的同名原始 UV 层。`epsilon` 默认 0.000001，决定岛连通性，与 `uv_islands` 一致。
- 任一面角被固定时，所在整岛保留原坐标。明确允许叠放的岛也保持原位。若已确认对象 A 的岛 0 与对象 B 的岛 3 应共用，可传 `allow_pairs=[[[uid_a, 0], [uid_b, 3]]]`。同对象两个不同岛也可配对。每对必须实际重叠，列表不可重复，最多 100 对。三岛相互覆盖需逐对声明。
- `margin` 为可移动岛包围盒与其他岛包围盒及图块边界的最小 UV 间距，默认 0.01，取值从 0 到小于 0.5。固定区域之间及其与图块边界可以小于此间距，仍须处在图块内且不能有未许可的正面积重叠。需要为烘焙外扩留空间时，可改用下文的像素模式。
- 可移动岛只做平移和统一等比缩小。先尝试保持原尺寸，从长边较大的岛开始放置，每件取可用的最低空位，同高时取最左侧。无解时按 0.85 倍缩小重试，最多尝试 20 轮。预留单精度写回空间，再复核实际面角、间距、岛分区、断边与有向面积。寻找新位置时仍使用轴对齐包围盒，不旋转、不填入凹形内部，也不保证达到最密排布。
- `overlap_before` 与 `overlap_after` 同时检查各对象内部的不同岛和对象间的岛对。每个端点都是 `[对象 UID, 岛号]`。`protected`、`placements` 仅展示前 `limit` 个样本，`protected_total` 和 `placement_total` 反映对应总数。计划保留当前对象、共享关系、活跃帧、修改器和数据指纹。
- 两种间距模式都检查原始层同一岛内的面重叠及单面折叠。按 Blender 实际面角三角剖分判断，单纯接边不算覆盖。`self_before` 和 `self_after` 提供 `complete`、`total`、`known_total`、`items` 和 `incomplete_uids`。如果有自重叠，请先修正展开。许可列表只用于不同岛。

## 按贴图像素预留外扩空间

同时传入 `image_size=[宽, 高]` 和 `margin_px=p`。宽、高为正整数，总像素数不超过 4,194,304，例如 2048 × 2048 或 4096 × 1024。每侧外扩量 `p` 为 0 至 64 的整数。像素模式取代默认 UV 间距，不能再传自定义的 `margin`。请传实际图集尺寸，本工具不会读取图像或推断使用哪张贴图。

```python
def inspect_pixels(uids, layer, allow_pairs=()):
    plan = data(bt.plan_uv_pack(object_uids=uids, layer=layer, image_size=[1024, 512],
                                margin_px=4, allow_pairs=allow_pairs, timeout=60))
    print(plan["status"], plan["blockers"], plan["border_uv"], plan["gap_uv"])
    print(plan["pixel_before"], plan["pixel_after"])
    return plan
```

- 岛到块边至少留 `p` 像素，相邻两岛为两侧留出至少 `2p` 像素。固定岛也参与。许可对只免除彼此的间距要求，仍须满足到边界和其他岛的间距。
- 对 1024 × 512 的图集，每侧 4 像素对应 U、V 边距 `[4/1024, 4/512]`，两岛的间距为 `[8/1024, 8/512]`。0 像素仍须在单块内且不能有未许可重叠。
- 查看 `pixel_before` 和 `pixel_after` 的 `min_border_px`、`min_gap_px`、`conflict_total`、`protected_conflicts` 和 `conflicts`。没有需要比较的岛对时 `min_gap_px` 为空。报告优先列出无法移动的冲突岛。只有 `complete=True` 时才可使用最小值和总数。计划未能生成排布时，拟写入报告可以为空。
- 保留副本前会按实际写入坐标重新测量，恢复时再对照基线。更换贴图尺寸、外扩量或修改器后需要重新检查。烘焙前仍须核对接收对象、目标图像与求值来源。

### 斜边的包围盒相交时

当 `p > 0` 时，排布与共用图集烘焙先用轴对齐包围盒筛选。若盒间距小于或等于 `2p`，再按实际面轮廓复核。算法先将 U、V 分别乘以图像宽、高，然后计算两片区域的最小切比雪夫距离，即两点的水平间距和垂直间距中较大的那一项，取所有点对中的最小值。这样与上下左右及四个对角方向等步长的八邻域外扩一致。

对斜边或凹形轮廓，即使包围盒交叠，轮廓间距达到 `2p` 也能通过。检查使用三角形区域和整数投影，低于阈值的距离不会因显示舍入而放行。超过预算或无法确认轮廓时，报告为 `INCOMPLETE`。此步骤只验证连续 UV 几何。实际烘焙还会检查栅格上的像素归属、外扩冲突和交付图像。

| 字段 | 如何读取 |
| --- | --- |
| `distance_metric` | `CHEBYSHEV` 表示按八邻域间距判定。 |
| `box_min_gap_px` | 仅用包围盒得到的最小间距。盒相交时为 0。 |
| `min_gap_px` | 复核后的保守最小值。已由包围盒证明安全的岛对保留间距下界。 |
| `refined_pairs` | 实际按轮廓复核的岛对数，含刚好位于临界值的岛对。 |
| `cleared_pairs` | 包围盒显示不足、按轮廓复核后满足间距的岛对数。 |

| 计划结果 | 如何处理 |
| --- | --- |
| `READY` | 核对对象、保护范围、移动前后读数和缩小比例。可用整个 `data` 预览。 |
| `NO_CHANGE` | 图集已符合约束，无需执行。 |
| `BLOCKED` | 先看 `blockers`。不执行部分排布。缺少 UV、退化、无法验证、未支持的属性和数据依赖均可能阻止写入。 |
| `PROTECTED_OVERLAP`、`PROTECTED_OUTSIDE_TILE` | 检查原位保护区域的冲突或越界。仅在明确需要共用时声明岛对。 |
| `PROTECTED_MARGIN` | 固定岛或许可共用区域的间距不够。查看 `pixel_before.conflicts`，其中 `BORDER` 指块边，`GAP` 指岛间。 |
| `SELF_OVERLAP`、`SELF_OVERLAP_INCOMPLETE` | 岛内重叠或检查不完整。核对 `self_before`、`self_after` 及相应对象的 `uv_self_overlaps`。 |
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

`before` 和 `after` 反映原始图集。`evaluated_before` 与 `evaluated_after` 单独报告当前视口依赖图中的跨对象重叠。修改器可能改变岛号，因此求值报告列出全部跨对象命中，不自动套用原始岛的许可列表。还须逐件核对修改器产生的对象内部重叠与实际渲染设置。检查范围不含材质节点的额外坐标变换或渲染器使用的重复采样。

## 复测

在仓库根目录执行。后台脚本仅用于工厂启动的独立实例。分别新建三个空目录并替换命令末尾的路径。各目录会生成合成样例的验证回执。

```sh
python -B -m unittest discover -s tests -p "test_uv*.py"
blender --background --factory-startup --disable-autoexec --offline-mode --python-exit-code 1 --python tests/blender_uv_pack.py -- pack-output
blender --background --factory-startup --disable-autoexec --offline-mode --python-exit-code 1 --python tests/blender_uv_pixel_pack.py -- pixel-pack-output
blender --background --factory-startup --disable-autoexec --offline-mode --python-exit-code 1 --python tests/blender_uv_sloped.py -- sloped-output
```

Blender 5.1.2 工厂后台样例中，两件目标物和一件清单外的物体共用原网格。两个目标各有一个带固定面角的岛和一个明确允许共用的岛。四个保护岛位置不变，其余两岛按 0.52200625 倍缩小并平移，共改动八个面角。

| 检查范围 | 排布前 | 保留副本时 | 恢复后 |
| --- | ---: | ---: | ---: |
| 原始层跨对象重叠 | 7 对 | 2 对，均已许可 | 7 对 |
| 视口求值跨对象重叠 | 14 对 | 4 对，含阵列复制 | 14 对 |

检查同时核对了其他 UV 层、固定标记、形态键、权重和清单外的原始网格。故意改变副本或共享原件时，恢复会在切换任何对象前停止。模拟第二件对象挂接或恢复失败时，第一件回到本次调用前的状态。再次核对后整批恢复成功，重新打开基线文件仍为原来的共享关系与七对原始跨对象重叠。

像素模式另用两件共享网格、四个保护岛和两个可移动岛复测。在 Blender 5.1.2 中保留排布副本后，直接读取各面角坐标并换算为图像像素，测量值与报告一致。下表保留五位小数。

| 贴图宽 × 高 | 每侧预留 | 实测最小块边距 | 实测最小岛间距 |
| --- | ---: | ---: | ---: |
| 64 × 32 | 2 | 2.00002 | 4.00000 |
| 64 × 128 | 2 | 2.00003 | 4.00000 |
| 128 × 64 | 3 | 3.00003 | 6.00003 |
| 128 × 32 | 4 | 4.00000 | 8.00000 |

把第一组尺寸换为 32 × 64 时，固定岛的横向空隙从 4 像素变为 2 像素，低于两侧合计所需的 4 像素。改用 128 × 16、每侧 3 像素时，固定岛距块边仅 2 像素。这两种排布均被阻止。另测同岛两面折回重叠、三角形退化、预览恢复、保留后恢复和文件重开。

斜边样例使用两个固定三角岛，斜边分别在 `u + v = 7/8` 和 `u + v = 9/8`。包围盒间距均为 0，实际间距为 `宽 × 高 / (4 × (宽 + 高))`。两件对象无须移动时，排布返回 `NO_CHANGE`。

| 贴图宽 × 高 | 每侧预留 | 轮廓间距 | 排布和烘焙预检 |
| --- | ---: | ---: | --- |
| 32 × 32 | 3 | 4 | 阻止 |
| 64 × 32 | 3 | 5.33333 | 阻止 |
| 64 × 32 | 2 | 5.33333 | 通过 |
| 64 × 64 | 3 | 8 | 通过 |

在 Blender 5.1.2 工厂后台，64 × 64 样例经 Cycles 发光烘焙生成 `sloped.png` 和 `sloped.profile.json`。复读 1,020 个边距像素，未检出串色。另加入一件压住固定岛的网格后，排布仅移动第三件，预览和保留后恢复均回到基线。
