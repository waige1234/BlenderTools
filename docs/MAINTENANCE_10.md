# 第十轮维护 · 非恒色纹理的局部误差与 UV 排布选优

需要把法线按夹角验收时，参阅[第十一轮的连续方向分析与联合排布](MAINTENANCE_11.md)。

一条 UV 边界在同一个连续位置混入了相同权重的外部样本。渐变图在 Cycles 采样板上偏了 29 个色阶，棋盘图只偏了 5 个。要决定这条边界能否接受，需要看过滤后实际混入的颜色。

本轮扩展三个已有入口。默认调用保持[第九轮](MAINTENANCE_09.md)的行为。新增误差预算均指 **RAW RGB8 任一通道相对同归属过滤参考的最大绝对偏差**。法线贴图的通道误差不能替代方向误差。

## 先检查实际图集

```python
import BlenderTools as bt

def inspect(png, profile, triangles=None):
    reply = bt.atlas_mipmaps(
        path=str(png), profile=profile, levels=[2.5], filters=["TRILINEAR"],
        sample_domain="CONTINUOUS", local_depth=3, tolerance=8,
        triangles=triangles, limit=5, timeout=180)
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    report = reply["data"]
    for row in report["results"]:
        if "local" in row:
            region = row["local"]
            print(row["status"], region["lower"], region["upper"], region["worst"])
        else:
            print(row["status"], row["max_error"], row["missing_reference"])
    return report
```

`png` 是 RGB8 PNG 的绝对路径，`profile` 来自同一次烘焙。多岛优先使用 `data.atlas.island_profile`。基本回执只区分对象。复核成图还应查看总状态、`file_changed`、`core_changed` 和 `edge_errors`。

- 不传 `triangles` 时检查每个核心像素的整个方格。要覆盖真实斜边和细角，可传按对应归属顺序分组的全部三角形，左下为原点，顶点坐标为 `[u*宽, v*高]`。投射时使用实际烘焙低模的面角剖分。三角形仅支持双线性或三线性。覆盖相交检查不能证明调用者提供的剖分完整。
- `local_depth` 取 0 至 6，省略时不做非恒色局部细分。0 仍检查基础过滤分区。恒色归属继续使用原有解析峰值，缺少同归属参考则直接失败。非恒色时看 `local` 的上下界，原有 `error_bound` 仍为全对比度估计。
- `lower` 来自实际位置，`worst` 给出该点、完整颜色、隔离参考和混入来源。`upper` 覆盖整个检查域。`regions` 按上界排列，含各归属的最坏点和 `upper_box`（左、右、下、上，单位为原图像素）。两端可能在不同位置。`limit` 只控制返回的归属数。
- 只在上界不超过预算时确认通过。实际观测超限即失败。区间跨过预算且未观测到超限返回 `RISK`，可以加深细分。按未舍入的有理数判定，显示值向外取整到浮点数。每层每种过滤器最多检查 200000 个局部格，超出会报错。不能把中断或报错当作通过。

### 为什么要计算两端

考虑红色通道依次为 0、0、255、255 的四像素条带，前三格属于第一件。一级双线性过滤后，第一件的误差峰值约为 43.751，出现在两个过滤折点之间。只取折点和中点最高得到 42.5。在容限 44 下，细分到第 3 层仍无法确认，第 6 层将范围收紧到 43.741 至 43.762 附近，可以确认通过。容限 43 则已观测到超限。

实现将区域按一个或两个缩小层的纹素中心分开。每个区域内，实际颜色 A、本归属权重 W 和本归属颜色贡献 K 都是双线性函数。先混合两层再归一化，同归属参考为 K/W。将有符号误差写成 (A×W−K)/W，展开为角点权重的乘积，合并对称项，用系数比的极值给出保守界。对仍可能改变峰值或结论的区域继续分割。三角形边界经裁剪，只有域内点能作为实测下界。详见[局部求解代码](../BlenderTools/_atlas_local.py)。

## 怎样安排 UV

**还没有成图时**，在 Blender 对象模式传入当前两个或更多网格对象的 UID。下例按核心格最坏相位保留每侧 9 像素、岛间 18 像素，再细搜等比缩放。

```python
import BlenderTools as bt

def plan_from_budget(ids):
    return bt.plan_uv_pack(
        object_uids=ids, layer="Atlas", image_size=[128, 128],
        optimize=True, levels=[2.5], max_error=8, timeout=180)
```

也可以用 `margin_px=8` 代替 `levels` 和 `max_error` 来创建特定边距的试验方案。`optimize=True` 仅用于像素模式。沿用原来的装箱顺序、等比缩小及整岛平移规则，在成功缩放与上一档之间最多细搜 12 次，保留已放下的较大尺寸。对固定面角、有意共用区域、岛内重叠和浮点写回仍执行原有保护。已满足约束的布局可以返回 `NO_CHANGE`。这是确定性搜索，不能保证全局最优。

**已有多档烘焙结果时**，将每一档的完整计划与成图一一对应。对每档先做预检，保留临时副本，烘焙到独立文件，记录实际覆盖与三角形，随后恢复同一基线。用下列方式选出最大合格面积。

```python
import BlenderTools as bt

def trial(ao_path, ao_profile, normal_path, normal_profile, triangles):
    return dict(triangles=triangles, maps={
        "AO": dict(path=str(ao_path), profile=ao_profile),
        "NORMAL": dict(path=str(normal_path), profile=normal_profile),
    })

def choose(plans, candidates, budget=8):
    if len(plans) != len(candidates):
        raise ValueError("计划与候选必须一一对应")
    reply = bt.atlas_spacing(
        image_size=[128, 128], levels=[2.5], max_error=budget,
        sample_domain="CONTINUOUS", candidates=candidates,
        local_depth=3, min_coverage=0.5, timeout=600)
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    selection = reply["data"]["selection"]
    if selection["status"] != "SELECTED":
        return None, selection
    return plans[selection["index"]], selection
```

- 输入 1 至 16 个候选，每档 1 至 8 张同布局贴图。各档须使用相同的贴图名、成员、岛映射与采样域。同档的核心覆盖和扩边须一致。保持几何、贴图用途、投射设置和采样预算可比，工具无法仅凭 PNG 验证这些来源条件。
- 仅从所有贴图均通过、文件未变且核心占比达到 `min_coverage` 的布局中选择。按核心像素数降序、最大误差上界升序、原清单顺序排序。面积门槛范围为 0 至 1。无解时 `selection.status` 为 `NO_MATCH`，`index` 为空。外层 `pack_args` 仍是新排布的通用建议，不能用它代替获选计划。
- 选择只读指定的 PNG。不要把选出的扩边套在另一个布局上。将选择返回的原始完整计划交给 `bt.model(plan=plan)` 预览。需要保留时用 `keep=True`，在同一模块用 `bt.restore_model(token=reply["data"]["recovery"])` 恢复。场景或文件改变后要重新核查。完整实机流程见[重放样例](../tests/blender_atlas_optimized.py)。

## 实机对照

Windows Blender 5.1.2，独立工厂后台 CPU Cycles。128² 图集，三线性 2.5 级，BOX 缩小，边界钳制。核心占比不计扩边。

**非恒色采样板**使用两张构造的 RGB8 图，每张 16 个连续位置，分别渲染完整颜色与同归属隔离参考。32 个位置中，渐变和棋盘的实测峰值分别为 52 和 23。独立计算的色差与渲染板最大相差 0.95 以内。整片核心格的峰值分别为 58.102 和 28.954，说明有限探针可能漏掉边界。容限 32 时，棋盘图从原先的风险待查变为可确认通过。

**实际高低模投射**使用同一对低模和带倒角的高模凹槽。每档独立烘焙 AO 16 次采样和切线法线正 Y。误差来自实际 PNG 和烘焙低模三角形。各列按显示精度四舍五入。

| 每侧扩边 | 原方法核心像素 | 细搜后核心像素 | 细搜后占比 | AO 峰值 | 法线通道峰值 |
|---:|---:|---:|---:|---:|---:|
| 4 px | 10404 | 12544 | 76.56% | 8.106 | 14.947 |
| 6 px | 9801 | 10816 | 66.02% | 18.566 | 7.723 |
| 8 px | 9025 | 9216 | 56.25% | 0.448 | 0.716 |
| 9 px | 6241 | 8464 | 51.66% | 3.972 | 0.569 |
| 11 px | 5929 | 7056 | 43.07% | 0 | 0 |

重排会改变位置、相位和投射栅格。表中的误差没有随扩边单调变化，不能用固定布局的单调搜索替代多档复烤。在容限 8 下，6 px 的法线通道合格，AO 超限。两图共同选择 8 px。在容限 0、8、16 下，获选面积分别是 7056、9216、12544 像素。

**开销与恢复。** 在最终一次独立后台中，对五档共十张图重新解码、分析实际三角形并选优，每个预算墙钟 4.57 至 4.68 秒，进程 CPU 3.72 至 3.94 秒。五轮预检、预览和保留合计 0.32 秒，十次烘焙调用合计 3.59 秒，该进程峰值约 204 MiB。另两次独立运行受磁盘和调度影响，十次烘焙合计分别耗时 92.21 和 49.77 秒，不能由此推断加速。两次细搜后的十张 PNG 分别逐字节一致。三档容限均重放了原预检计划，逐件比较实际坐标并恢复。额外试烤会增加成本，已有可信成图时可直接离线复核。

[复测命令](../tests/README.md)会启动独立工厂进程并保留证据。PNG 色阶预算没有涵盖感知色差、法线方向、自动选级、各向异性、压缩、环绕或跨块过滤。可另用[法线中心模式](MAINTENANCE_08.md)检查方向和通道约定。
