# 第十二轮维护 · 连续 LOD 的串色检查与跨层 UV 排布

在同一张烘焙法线图的同一个位置，LOD 3 和 4 的过滤偏差分别为 9.345° 和 9.337°，都低于 9.38°。LOD 3.5 却达到 9.405°。只检查两端会漏掉这里的超限。

`continuous_lod=True` 让工具同时覆盖连续 UV 位置和连续缩小层级。它适用于明确给出层级范围、使用三线性过滤的图集。默认值为 `False`，保留[第十一轮](MAINTENANCE_11.md)按离散层级检查的用法。

## 检查一张实际成图

```python
import BlenderTools as bt

def check_range(png, profile, triangles, normal=False, probes=()):
    limits = (dict(color_space="NORMAL", normal_tolerance_degrees=2.1,
                   normal_y="POS_Y", receiver_y="POS_Y")
              if normal else dict(color_space="RAW", tolerance=16))
    reply = bt.atlas_mipmaps(
        path=str(png), profile=profile, triangles=triangles,
        levels=[2.5, 3.25], filters=["TRILINEAR"],
        sample_domain="CONTINUOUS", continuous_lod=True,
        local_depth=3, probes=probes, timeout=300, **limits)
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    report = reply["data"]
    for segment in report["results"]:
        print(segment["level_range"], segment["status"])
        for key in ("local", "angle", "convention", "received"):
            if key in segment:
                metric = segment[key]
                print(key, metric.get("invalid") or metric["worst"])
                print(metric["upper_box"], metric["upper_level_range"])
    return report
```

- `png` 使用 RGB8 PNG 绝对路径，`profile` 为同次烘焙覆盖回执。需要区分同一件的不同岛时使用 `data.atlas.island_profile`。基本回执只区分对象。
- `levels` 至少两个不同数值。最小值到最大值之间全部检查，自动在每个整数层和额外输入层级切开。示例的 `breakpoints` 是 `[2.5, 3, 3.25]`，对应两个闭区间。需要两段互不相连的范围时请分开调用。若只想检查几个离散层级，省略新选项即可。
- `triangles=None` 检查所有核心像素格。实际投射优先传入按归属顺序分组的求值低模 UV 三角形，每个顶点为图像左下角起算的 `[u*宽, v*高]`。调用者需确保剖分完整、成员顺序一致。
- 区间模式的 `probes` 最多 64 项，每项为 `[x, y, lod]`。传入三角形时按精确位置判定归属，即使所在像素中心落在岛外也能检查。落在两个不同归属的共边或未命中会报错。共享层级边界的探针仅列在较高一段，末端列入最后一段。探针无需覆盖全域，省略时仍搜索内部峰值。
- RAW 在 `local` 中返回码值差的 `lower`、`upper`，法线在 `angle` 中返回 `lower_degrees`、`upper_degrees`。后者基于同归属隔离参考 `ISOLATED`。贴图与接收端的绿色通道约定相反时，还会单列仅翻 Y 的 `convention` 与翻转后相对隔离参考的 `received`。三项分别受角度预算约束。
- `worst.position` 和 `worst.level` 为已观测的最差位置和层级。上界来自 `upper_box` 与 `upper_level_range` 覆盖的区域，两端不一定同处。发现无效方向可查 `invalid`，缺少参考看 `missing_reference` 和 `weight_worst`。
- `ok` 表示调用是否完成。验收看 `data.status` 及文件变化标记。上界与方向均可确认且达标才是 `PASS`。发现超限、无效方向或缺失参考是 `FAIL`。仍不能确定为 `RISK`，可增加 `local_depth`（默认 3，允许 0 至 6）或指定更多分段位置。每段最多访问 200,000 个局部格。超出预算或超时会报错。

## 先预留间距，再比较多张成图

没有成图时，可以先在 Blender 中计算最坏色差下的间距。下面以 128 × 128 图集、LOD 1.75 到 2.5、RAW 预算 8 为例，每侧预留 9 px。

```python
import BlenderTools as bt

def plan_range(ids):
    return bt.plan_uv_pack(
        object_uids=ids, layer="Atlas", image_size=[128, 128],
        optimize=True, levels=[1.75, 2.5], max_error=8,
        continuous_lod=True, timeout=180)
```

也可用 `margin_px` 显式准备若干候选，省略层级与预算相关参数。每档在同一基线上预检，保留临时 UV，向独立文件烘焙，记录成图、回执与实际 UV，再恢复。成员、几何、射线、采样和切线约定保持一致。[准备候选与恢复](../tests/blender_atlas_optimized.py)和[本轮预算](../tests/blender_atlas_lod.py)给出了完整样例。

```python
import BlenderTools as bt

def choose(trials):
    # trials 与原始预检计划一一对应，每档都提供两张图及同一份实际三角形。
    candidates = [
        dict(maps={
            "AO": dict(path=str(t["ao"]), profile=t["ao_profile"]),
            "NORMAL": dict(path=str(t["normal"]), profile=t["normal_profile"]),
        }, triangles=t["triangles"])
        for t in trials
    ]
    result = bt.atlas_spacing(
        image_size=[128, 128], levels=[2.5, 3.25], filters=["TRILINEAR"],
        sample_domain="CONTINUOUS", continuous_lod=True,
        max_error=16, min_coverage=.40, normal_maps={"NORMAL": 2.1},
        candidates=candidates, timeout=600)
    if not result["ok"]:
        raise RuntimeError(result["error"])
    choice = result["data"]["selection"]
    for trial in choice["candidates"]:
        print(trial["margin_px"], trial["coverage"], trial["blockers"])
        for name, item in trial["maps"].items():
            print(name, item["unit"], item["limiting"], item["intervals"])
    return choice
```

`normal_maps` 按贴图名设置角度，未指定的图使用 RAW 码值预算。也可同时给出两端 Y 约定，见[角度检查](MAINTENANCE_11.md)。每张图的 `intervals` 保留各段的指标，`limiting` 为上界最不利的一项。只有各段全部通过、文件未变且核心占比达标才参与排序。优先核心面积，其次比较各项对其限额的最大占用比例，最后按原顺序决定。

**仅在 `selection.status == "SELECTED"` 时重放原始计划。** 取 `selection.index` 对应的计划，重新核准源状态并调用 `bt.model`。临时保留时保存成功返回的恢复令牌，验证后在 `finally` 中调用 `bt.restore_model` 并检查结果。无解时 `index` 和 `bake_args` 为空，不能自动回退到其他布局。顶层 `pack_args` 是最坏相位的 RAW 建议，无法替代候选成图的方向验收。

## 为什么要同时检查位置和层级

在相邻整数层之间，每个固定位置的混入权重随 LOD 线性变化。这使原始间距估计与固定覆盖预检只需检查分段端点。成图的同归属颜色需要除以本归属权重，法线还要进行方向归一化。这些运算可能在中间产生新的峰值。

[区间计算](../BlenderTools/_atlas_lod.py)按细层、粗层的纹素中心切开 UV 域。每个小区域的完整颜色、本归属颜色贡献和权重共享八个角的非负三线性基。先混合贡献与权重，再使用[颜色系数界](../BlenderTools/_atlas_local.py)和[方向系数界](../BlenderTools/_atlas_angles.py)限制整个区域。三角形边界实际裁剪，域外角点仅用于上界。对仍可能影响结论的区域继续细分。没有变化的轴可跳过，额外提供的探针只补充实测证据。

一个可单独复测的 2 × 2 例子是上下两行分别归属两件，每行左黑右白。两端的实际颜色都与同归属参考一致，内部误差却可达约 21.876 个码值。给定 20 的预算，只查两端会通过，区间检查无需指定探针即可判定失败。[测试代码](../tests/test_atlas_lod.py)还包括双端都有效、混合中途法线消失的情形。

## 实机验收

Blender 5.1.2，Cycles CPU。构造的 4 × 1 贴图与其 2 × 1 缩小层在材质节点显式混合。每图检查 12 个层级和两个位置。下表只对应主探针 (2.5, 0.5)。

| 项目 | 两端实测 | 峰值所在 LOD | 理论峰值 | 实测峰值 |
|---|---:|---:|---:|---:|
| AO 码值差 | 0 / 0 | 0.55848 | 11.9302 | 11.9216 |
| 法线夹角 | 0.06275° / 0° | 0.65345 | 6.9455° | 6.9647° |

理论两端误差均为零。法线近端实测保留一档角度读数，误差板的 0 到 16° 量程按 RGB8 编码。另一个位置的 24 项对照实测均为零。

实际投射沿用双低模、带凹槽的高模和 128 × 128 图集，AO 16 样本、切线法线正 Y。五组布局均按实际三角形复读。下表每行的两个峰值取该档所有层级和位置的上界，显示值已四舍五入。

| LOD 区间 | AO 上限 | 方向上限 | 合格档数 | 获选每侧边距 | 核心像素 | 面积占比 | AO 峰 | 法线峰 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1.75–2.5 | 40 | 10° | 5 | 4 px | 12,544 | 76.56% | 8.106 | 6.512° |
| 2–3 | 40 | 10° | 4 | 6 px | 10,816 | 66.02% | 37.131 | 6.502° |
| 2.5–3.25 | 40 | 10° | 3 | 8 px | 9,216 | 56.25% | 3.407 | 2.518° |
| 2.5–3.25 | 16 | 2.1° | 2 | 9 px | 8,464 | 51.66% | 14.175 | 1.877° |
| 2.5–3.25 | 12 | 1.5° | 1 | 11 px | 7,056 | 43.07% | 11.526 | 1.177° |
| 2.5–3.25 | 5 | 2.1° | 0 | 未执行 | — | — | — | — |

本组布局的全域最大值在高端点或多个位置并列。局部仍有两端看不到的峰。4 px 档的 (64, 110.5) 在 2.5、3、3.25 层的 AO 色差为 7.079、15.224、6.502。这个点在真实岛内，所在像素中心在岛外。开头的法线样例来自同档的 (72.5, 20)。

十张成图与上轮同布局文件逐字节一致。五次重放都核对了 UV、几何及恢复，无解档未写入。以同十图和 2.5–3.25 区间交替各测四次，两个离散端点的墙钟中位数约 3.77 秒，连续复核约 5.72 秒。区间跨度、低层纹素密度、三角形数量和机器调度都会影响时间。[复测步骤](../tests/README.md) · [独立读数检查](../tools/review_atlas_lod.py)

范围限于显式 LOD、BOX 缩小、双线性层内过滤、层间线性混合、钳制边界与未压缩 RGB8。未测自动选层、不同视距与屏幕导数的对应关系、各向异性、重复寻址或引擎压缩。选优范围是输入的可比候选。

后续的[相机投影与显卡复测](MAINTENANCE_13.md)演示如何从当前画面得到复核区间，并单独实测各向异性过滤与块压缩。
