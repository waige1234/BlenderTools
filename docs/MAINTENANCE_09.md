# 第九轮维护 · 用串色容限选择 UV 岛间距

涉及非恒色图集或多个候选布局时，可继续使用[第十轮的局部误差分析和排布选优](MAINTENANCE_10.md)。

同一张 128² 图集，固定一个梯形，把另一个凹 L 岛放进剩余区域。在三线性 2.5 级，把容限从 0 放宽到 8，建议岛间距由 22 降为 18 像素。实烤核心覆盖从 30.45% 增至 35.03%，在真实 UV 三角形上复读的最大单通道误差为 3.98。

这里的容限指 **RAW RGB8 中任意一个通道允许的最大绝对偏差**。参考色来自同一位置、同一过滤器，只保留本归属样本并将其权重重新归一化。空白导致的变暗、同对象其他岛和其他对象的颜色都会占用预算。这个数值不能换算法线角度或感知色差。

## 排布前先算间距

普通 Python 可运行。两个查询都只读，省略新增参数会保持[原有的中心采样行为](MAINTENANCE_08.md)。

```python
import BlenderTools as bt

options = dict(levels=[2.5], filters=["TRILINEAR"], sample_domain="CONTINUOUS")
answer = bt.atlas_spacing(image_size=[128, 128], max_error=8, **options)
if not answer["ok"]:
    raise RuntimeError(answer["error"])
plan = answer["data"]
if not plan["feasible"]:
    raise ValueError(plan["blockers"])
print(plan["gap_px"], plan["pack_args"], plan["bake_args"])
# 18 {'image_size': [128, 128], 'margin_px': 9} {'margin_px': 9}
```

在 Blender 里将 `**plan["pack_args"]` 展开给 `plan_uv_pack`，将 `**plan["bake_args"]` 展开给 `plan_bake_execution`。每次先查 `ready`。可先用 `model` 预览排布，要复烤时再保留独立副本，凭 `restore_model` 恢复。完整调用及核对见[实机样例](../tests/blender_atlas_adaptive.py)。

- `max_error` 接受 0 至 255 的整数。多级、多过滤器取最严格的一项。每侧扩边和块边留白为 p，岛间留 2p。按 BOX 缩小、CLAMP 边界、八邻域供体计算。小数层级只接受 TRILINEAR。
- `CENTER` 只保护核心像素中心。`CONTINUOUS` 默认保护每个核心像素的整个方格。NEAREST 在格边按格内侧取值。LOD 0 双线性时两种域的零误差建议可能分别为 0 和 1 像素。
- 每项 `error_bound` 为 255 乘以最大非本归属权重，再向上取整。原图相位变化、两级的共享坐标以及两轴的组合都计入。可看 `previous_error_bound` 理解减少 1 像素的代价。`center_strict_px`、`center_reach_px` 仅作原中心零误差对照。
- `feasible` 只检查 64 像素扩边上限和放下两个单像素核心的必要空间。超出上限时报告在 64 处的界，执行参数为空。几何能否放下、固定面角、允许重叠区、真实烘焙覆盖与文件冲突仍由对应预检和执行核对。

## 排布后核对真实轮廓

保留同次烘焙返回的 `data.atlas.island_profile`。若仅有 `edge_check.profile` 或零边距的 `profile`，只能区分对象，同一对象的两个岛会算成一个归属。

```python
import BlenderTools as bt

def verify(path, profile, triangles=None, probes=(), budget=8):
    settings = dict(profile=profile, triangles=triangles, levels=[2.5],
                    filters=["TRILINEAR"], sample_domain="CONTINUOUS", timeout=180)
    proposed = bt.atlas_spacing(image_size=profile["size"], max_error=budget, **settings)
    measured = bt.atlas_mipmaps(path=str(path), probes=probes, tolerance=budget, **settings)
    for result in (proposed, measured):
        if not result["ok"]:
            raise RuntimeError(result["error"])
    return proposed["data"]["fixed"], measured["data"]
```

`path` 用接收的 RGB8 PNG 绝对路径。一个包含两个归属的三角形参数形如
`[[[[1,1],[3,1],[1,3]]], [[[5,5],[7,5],[5,7]]]]`。实际使用时须传入完整的剖分。

1. 不传 `triangles` 时复核核心格。细长斜角可能伸出已烘焙核心格。要覆盖这些位置，请按实际烘焙低模的面角剖分传入全套三角形。坐标按 `[u*宽, v*高]` 计算，原点在左下。基础回执按成员顺序分组，岛回执按 `islands.mapping` 顺序分组。支持双线性或三线性，共至多 100000 个三角形。检查核心格与对应三角形有正面积相交、没有跨入其他归属核心。回执不能证明所传剖分与原件相同，需保留原始完整数据。
2. `fixed` 按当前布局搜索可用的最小整数扩边。看 `minimum_margin_px`、`current`、`selected` 和可用时的 `previous`。`COVERED` 表示已满足，`EXPAND` 要增加扩边，`REDUCE` 表示当前扩边存在冲突且缩小后可行，`REPACK` 表示无法在本布局达标。固定布局和新排布两套结论分开。只有位置不变时才可尝试 `fixed.bake_args`，仍要重做烘焙预检并用新回执检查。缩小扩边本身不会增加核心面积。
3. 复读时 `probes` 接受核心格内的实际位置，像素中心为 `[i+0.5,j+0.5]`。有三角形时还须在对应三角形内或边上。最多 64 点，展开至所有层级和过滤器后最多 256 项。原中心模式继续使用整数 `points`。
4. 查看总状态和各行。不同归属各自恒色时，在过滤折点、三角形边界及斜边二次函数的内部极值处求解。`max_error` 是量化前的连续峰值，`error_ceiling` 使用精确值向上取整。`max_foreign_weight`、`max_same_object_weight`、`max_background_weight` 分别取峰，出现位置可能不同，不能直接相加。
5. 同一归属内部有颜色变化时，连续色差峰值留空。权重界足够小时可判 `PASS`，已见超限、缺少同归属参考、核心改变或扩边污染会判 `FAIL`。其余为 `RISK`，需要进一步核查。另看 `file_changed`。调用失败或超时不能当作达标。

## 实烤与反例

Blender 5.1.2，独立工厂后台，CPU Cycles，单块 RAW RGB8，显式三线性 2.5 级。固定岛一直有 3081 个核心像素。表中覆盖率以烘焙核心除以整图 16384 像素，排除扩边。每行都重新排布，两列峰值分别是原有中心整数结果与直接对烘焙 PNG 和实际面角三角形计算的连续值。

| 容限 | 每侧 / 岛间 px | 移动岛缩放 | 核心像素 | 覆盖率 | 中心峰值 | 连续峰值 | 固定后最小扩边及峰值 | 再减 1 px 的峰值 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 | 11 / 22 | 0.7225 | 4989 | 30.45% | 0 | 0 | 11 px，0 | 3.95 |
| 8 | 9 / 18 | 0.85 | 5739 | 35.03% | 2 | 3.98 | 8 px，5.98 | 15.44 |
| 32 | 7 / 14 | 1 | 6739 | 41.13% | 16 | 19.18 | 6 px，31.63 | 43.33 |

固定后两列均用相同 UV 实烤。减少扩边可能减少邻岛颜色，同时让空白渗入更多。容限 32 那一行，扩边从 7 减到 5 像素，跨对象峰值从 7.97 降至 3.98，背景引起的偏差却从 19.18 增至 43.33。预览、保留副本、八次烘焙与原件恢复均核对了 UV、固定状态、选择、原图、材质和数据块引用。

另用两张梯形图集验证 64 个位置。将实际缩小的 32²、16² 纹理在 Cycles 节点中等权混合。每侧 4 像素、间距 9 像素时，沿 y=64.5 从 x=47.5 移到 47.984375，实测绿色依次为 21、22、24、24。中心和核心格的理论外来峰值为 20.918 和 23.906。每侧 12 像素、间距 25 像素的对照均为 0。两项设置同时改变，不能单独归因。64 点实测与离线模型最大差 0.468 以内，主图和渲染设置恢复通过。

## 成本与边界

同组 128² 图，预热后各做五组计时。全局建议每组 200 次，单次墙钟中位数约 0.05 毫秒。固定覆盖搜索约 36 毫秒，指定实际三角形后约 130 至 147 毫秒。PNG 中心复读约 77 至 150 毫秒，连续三角形复读约 153 至 228 毫秒。连续采样板进程峰值约 182 MiB。墙钟包含文件读取和调度波动，不能据此推断其他设备的速度。大图及大量三角形可增加 `timeout`。

[复测命令](../tests/README.md)包含只读重查。上述结论只覆盖显式层级、RAW、钳制和已测图集。未实测引擎自动选级、各向异性、环绕、压缩或跨块过滤。需要颜色空间对照、法线方向误差时继续使用[中心模式](MAINTENANCE_07.md)。
