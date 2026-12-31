# 第十一轮维护 · 用 AO 色差和法线夹角共同选择 UV 排布

需要验证两个缩小层级之间的误差时，请参阅[第十二轮连续 LOD 区间分析](MAINTENANCE_12.md)。

在同一组 128 × 128 图集上，给 AO 留 12 个 RGB8 码值、给法线留 5° 方向偏差。每侧 4 像素时法线不合格，6 像素时 AO 不合格，8 像素时两张图都通过。此时核心面积占 56.25%，比本例零误差方案多 2,160 个核心像素。

本轮扩展 `atlas_mipmaps` 和 `atlas_spacing` 两个离线只读入口。前者定位法线偏差，后者在已烘焙的候选中选布局。不声明法线图时，候选仍按[第十轮的 RAW 规则](MAINTENANCE_10.md)处理。

## 先看一张法线图

传入 RGB8 PNG 的绝对路径和同次烘焙的覆盖回执。需要区分同一物体的不同岛时，用 `data.atlas.island_profile`。只有对象回执时，同物体内的其他岛也会进入参考。

```python
import BlenderTools as bt

def inspect_normal(png, profile, triangles=None, points=()):
    result = bt.atlas_mipmaps(
        path=str(png), profile=profile, levels=[2.5], filters=["TRILINEAR"],
        sample_domain="CONTINUOUS", color_space="NORMAL",
        normal_tolerance_degrees=5, normal_y="POS_Y", receiver_y="POS_Y",
        local_depth=3, triangles=triangles, probes=points, timeout=300)
    if not result["ok"]:
        raise RuntimeError(result["error"])
    report = result["data"]
    for row in report["results"]:
        for key in ("angle", "convention", "received"):
            if key in row:
                a = row[key]
                print(key, a["status"], a["lower_degrees"], a["upper_degrees"])
                print(a["invalid"] or a["worst"])
    return report
```

- `angle` 是完整过滤结果与同归属隔离参考的夹角。两者都先混合两个层级，再解包 XYZ 并归一化。隔离参考剔除其他归属和背景，保留相同过滤位置、同归属的扩边与纹理变化。连续模式仅接受 `ISOLATED`。对原始像素方向的比较仍可用中心模式的 `SOURCE`。
- 已知贴图和接收端约定时，成对传入 `POS_Y` 或 `NEG_Y`。约定相反时，`convention` 单独比较同一过滤向量翻 Y 前后，`received` 比较翻转后的接收方向和原隔离参考。三者分别检查，避免误差碰巧抵消。约定一致时，后两项分别为零和过滤夹角，探针直接返回这两个值。省略约定时只查过滤。
- `probes` 是左下原点的连续像素位置，例如 `[[47.5, 64.5], [47.984375, 64.5]]`。结果在 `samples`，同样列出未归一化颜色和其他岛、其他物体、背景的权重。探针须位于核心格，传入三角形时还要在对应域内。默认检查整个核心像素格。实际投射建议传按归属顺序分组的求值低模 UV 三角形，顶点为 `[u*宽, v*高]`，仅双线性或三线性可用。调用方负责提供完整且对应的剖分。
- `lower_degrees` 来自域内点，`worst` 是已测到的最坏位置。保守上界 `upper_degrees` 所在的 `upper_box` 按左、右、下、上给出，两端可以来自不同区域。`regions` 按归属细分，`limit` 只限制展示。所有方向都无效时没有有效下界。
- `PASS` 要求方向可确定且上界达标。发现超限、缺少参考或方向落入 RGB8 量化不确定范围会返回 `FAIL`，检查 `invalid`。上界仍跨过容限或尚不能排除方向无效时返回 `RISK`，可将 `local_depth` 从默认的 3 提高到 6。即使允许 180° 也不放行未确定的方向。交付时还要核对顶层状态、`file_changed`、`core_changed` 和 `edge_errors`。

### 为什么不能只查几个点

四个像素依次为 (191,63,127)、(192,64,128)、(191,191,191)、(191,191,191)，前三格属于同一件。一级双线性过滤时，两个过滤折点的夹角都是 0°，内部却存在约 19.4712° 的峰。深度 3 时峰值区间约为 19.266° 到 19.961°，两项相近预算都还不能确定。深度 6 后收紧到约 19.465° 至 19.480°，19.4° 会失败，19.5° 可以通过。

[方向求解](../BlenderTools/_atlas_angles.py)沿各层纹素中心切开连续区域。在每个小格内，完整向量与同归属向量共享非负双线性权重。把点积和叉积展开成角点权重的两两乘积，合并对称项。锐角用叉积范数与点积之比限制夹角，钝角取符号一致的叉积分量对负点积的比值下界。长度另行检查，中心化后的 RGB8 向量长度平方必须大于 0.75。方向比较用整数计算到最后的角度换算，浮点结果保留舍入余量。三角形裁剪区的包围盒只用于上界，实测点须属于检查域。每个过滤和层级组合最多访问 200,000 个局部格，超过限制会报错。

## 把两张图一起交给排布选择

在同一基线下用 `plan_uv_pack(optimize=True, image_size=[128, 128], margin_px=p, ...)` 生成几档完整计划。依次在独立副本上执行、烘焙、记录并恢复。保持成员、对象顺序、投射几何、射线参数、AO 采样预算及法线约定一致，只有排布和对应的扩边改变。每个候选保留独立的文件名、回执和低模三角形。可照着[完整投射和恢复样例](../tests/blender_atlas_optimized.py)准备。

```python
import BlenderTools as bt

def layout(ao_path, ao_profile, normal_path, normal_profile, triangles):
    return dict(maps={
        "AO": dict(path=str(ao_path), profile=ao_profile),
        "NORMAL": dict(path=str(normal_path), profile=normal_profile),
    }, triangles=triangles)

def choose(candidates):
    result = bt.atlas_spacing(
        image_size=[128, 128], levels=[2.5], filters=["TRILINEAR"],
        sample_domain="CONTINUOUS", max_error=12, min_coverage=.40,
        normal_maps={"NORMAL": dict(tolerance_degrees=5,
                                    normal_y="POS_Y", receiver_y="POS_Y")},
        candidates=candidates, local_depth=3, timeout=600)
    if not result["ok"]:
        raise RuntimeError(result["error"])
    selection = result["data"]["selection"]
    for row in selection["candidates"]:
        print(row["margin_px"], row["coverage"], row["blockers"])
        for name, item in row["maps"].items():
            print(name, item["limiting"]["upper"], item["unit"])
    return selection
```

`normal_maps` 的键要和每档的 `maps` 名称一致。只检查过滤时可简写成 `{"NORMAL": 5}`。没有指定的图共用 `max_error`，单位是 RAW RGB8 最大单通道绝对偏差。允许 1 到 16 档，每档 1 到 8 图，档内的核心归属、岛映射和扩边必须匹配。工具能核对文件摘要和覆盖，不能从 PNG 推断高模来源、切线系或 Y 约定。

[选择器](../BlenderTools/_atlas_selection.py)只放行文件未变、所有图都通过且达到最低核心占比的布局。先取核心像素数最多的方案，同面积时按各图上界占自身预算的最大比例从低到高排序，最后按输入顺序决定。已通过的零预算项占比记为零。覆盖率按核心像素数除以整张图的像素数计算，扩边不计入面积。

**执行时只用 `selection.index` 对应的原计划。** 顶层 `pack_args` 仍是未读贴图时的 RAW 最坏相位建议。若为 `NO_MATCH`，检查每项的 `blockers`，不得自动放宽容限。若为 `SELECTED`，在原会话核实源未变后，用 `bt.model(plan=plans[selection["index"]], keep=True)` 重放，核对返回的 UV、间距与几何。临时验证请保存成功回执中的 `data.recovery`，在 `finally` 中调用 `bt.restore_model(token=token)` 并检查恢复结果。源已变需重新预检和烘焙。恢复场景不会删除已交付文件。

## 实机结果

Blender 5.1.2，Cycles CPU，双低模向同一高模投射，AO 16 样本、正 Y 切线法线。五组 128 × 128 成图按实际三角形检查显式 LOD 2.5。表内为近似值，判定使用完整精度。

| AO 上限 | 夹角上限 | 合格档数 | 获选每侧边距 | 核心像素 | 核心占比 | AO 峰值 | 过滤夹角峰值 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 7° | 4 | 4 px | 12,544 | 76.56% | 8.106 | 6.512° |
| 20 | 5° | 4 | 6 px | 10,816 | 66.02% | 18.566 | 3.165° |
| 12 | 5° | 3 | 8 px | 9,216 | 56.25% | 0.448 | 0.318° |
| 5 | 0.30° | 2 | 9 px | 8,464 | 51.66% | 3.972 | 0.264° |
| 1 | 0.30° | 1 | 11 px | 7,056 | 43.07% | 0 | 0° |
| 0 | 0° | 1 | 11 px | 7,056 | 43.07% | 0 | 0° |

6 px 时 AO 最差位置混入约 6.25% 的黑色背景，9 px 时也有约 1.56%。边距增大后 UV 缩放与采样落点随之改变，AO 偏差可能回升。不能按边距从小到大假设误差单调下降。

另用两张合成坡向图在 Cycles 节点明确混合第 2 和第 3 层，各渲染 16 个位置。紧排布的探针最大读数 14.118°，同点计算 14.100°，连续全域峰约 14.186°。宽排布过滤偏差为 0°，仅翻转 Y 仍实测到约 76.24° 至 110.82°。32 点过滤角的计算与渲染差不超过 0.053°。角度板用 RGB8 编码，过滤误差通道量程为 30°，另两通道为 180°。

本次十图烘焙执行合计约 19.49 秒。六次联合选择每次复读十图约 3.99 至 4.60 秒，进程峰值约 205 MiB。相同十图离线交替各跑四次，RAW 与联合检查的墙钟中位数约 3.50 和 3.85 秒。硬件与调度会影响耗时。十张 PNG 与上一轮同布局结果逐字节一致，六次选择都重放了原计划并恢复。参阅[复测命令](../tests/README.md)和[独立复核](../tools/review_atlas_joint.py)。

适用范围为明确指定的缩小层级、BOX 预过滤、钳制边界与未压缩 RGB8 数据。只比较给定候选。未覆盖自动选层、连续变化的 LOD、各向异性过滤、引擎压缩、不同切线基及最终光照观感。AO 偏差衡量过滤串色，不衡量路径追踪噪声。
