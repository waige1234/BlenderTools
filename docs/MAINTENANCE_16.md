# 第十六轮维护 · 透明遮罩缩小过滤、混合与设备选层

镂空栅栏缩小后，远处的孔洞可能消失。半透明前景会减弱背后图集的 AO 串色，但不会按相同比例改变法线的方向。可以用 `atlas_projection` 检查当前画面，把设备读数和相同位置的模型结果对齐。沿用[实例、动态坐标和硬裁切](MAINTENANCE_15.md)的对象模式与依赖图限制。

## 在当前帧检查透明层

示例中 Panel 为目标，Screen 是前方网格。先核准对象、求值材质槽、UV 与节点名。图集采用 128 × 128，遮罩使用自身图像的尺寸和变换。

```python
import bpy
import BlenderTools as bt

objects = bpy.context.view_layer.objects
target, screen = objects["Panel"], objects["Screen"]
mask = dict(uid=screen.session_uid, slot=0, node="Mask", layer="Atlas",
            mode="BLEND", filter="TRILINEAR", opacity=0.7)
request = dict(uid=target.session_uid, layer="Atlas", image_size=[128, 128],
               texture=dict(slot=0, node="Atlas", dynamic=True),
               occluder_uids=[screen.session_uid], cutouts=[mask],
               probes=[[60, 60], [64, 64]], timeout=60)
reply = bt.atlas_projection(**request)
if not reply["ok"]:
    raise RuntimeError(reply["error"])
view = reply["data"]
print(view["cutouts"][0]["lod_range"], view["lod_range"])
print(view["covered_pixels"], view["visibility"])
for row in view["samples"]:
    print(row["pixel"], row["weight"])
```

每个 `cutouts` 规则按网格源对象 UID 和槽号匹配。对集合或几何节点的实例使用 `source_uid`。目标也允许裁切或混合。规则是显式的预估条件，需与着色节点的实际连接对照。读数不修改节点、渲染设置、场景帧或文件。

| 参数 | 选择与含义 |
|---|---|
| `mode="CLIP"` | 默认硬裁切。仅保留 Alpha × opacity 严格大于 threshold 的片元。默认阈值 0.5。 |
| `mode="BLEND"` | 按 Alpha × opacity 连续混合，不接受 threshold。省略图像节点时用常量 opacity。 |
| `filter="BASE"` | 默认只看基础层，按节点的 Closest 或 Linear 取样。 |
| `filter="NEAREST_MIP"` | 取最近一级 MipMap，半层进一，层内双线性。 |
| `filter="TRILINEAR"` | 对每层的四个抽头独立寻址，再按层级小数部分混合。 |
| `lod_bias` | 遮罩层级偏移 −2 至 2，默认 0。在层级钳制前生效。基础层只允许 0。 |

遮罩按自己的透视校正 UV 导数、宽高和纹素足迹长轴估算层级。先算导数，再重复、镜像、钳制或取透明边界。缩小时从 Alpha 构建线性 BOX 链，构建到实际需要的层级，每一步要求非单纹素的轴都能精确减半。同次查询共用相同图像的金字塔。图像加载、图层、映射与身份要求见[节点坐标来源](MAINTENANCE_14.md)。遮罩过滤与图集过滤相互独立，`anisotropy` 不设置遮罩的过滤倍率。

## 区分可见、贡献和误差

- `tested_fragments`、`partial_fragments`、`coverage_sum` 和遮罩的 `lod_range` 在比较深度前统计。离屏或没有检测到贴图时可能没有层级。常量规则没有层级。
- `target_pixels` 是目标自身裁切和遮挡后、外部遮挡前的像素数。`covered_pixels` 是最终有正贡献的像素数。`occluded_pixels` 只计完全遮挡。部分透光不计作全遮挡。
- `visibility.effective_pixels` 把各位置的目标贡献相加，`unoccluded_effective_pixels` 为去掉外部遮挡后的同一指标。单层目标后面即使还有遮挡物，也不会扣减目标贡献。举例来说，两个不透明度分别为 0.2、0.25 的前层会留下 0.8 × 0.75 = 0.6 的目标贡献。
- `partial_pixels` 和 `multilayer_pixels` 分别记录部分贡献和多层目标。带遮罩或设备对照的探针给出 `weight`。多层目标还列出 `layers`，按由近到远的贡献记录三角形、UV 和层级。常规 LOD 范围、直方图与 `bleed` 仍按最近的可见目标层统计。全部实际贡献层的范围在 `visibility.all_layers_lod_range`。
- 混合按深度排序，等深时沿用请求和三角形顺序。连续透明时最多保留 8,388,608 个片元，每个目标像素最多 64 层。超限时拒绝，不截断为部分成功。

传入[同布局的 AO 与法线图集](MAINTENANCE_14.md)后，`bleed.composite` 使用同一前景下的隔离参考。AO 先按每层的实际贡献合成有符号差值，再取绝对值。法线按各正贡献层的最大夹角判定，不给角度乘透明度。任何贡献层缺少可比核心或方向不可靠时，该位置计入 `no_reference_pixels`。没有可比点返回 `NO_SAMPLES`。启用 `bleed_offsets` 后，合成结果也有独立的 `offset_review`，只扰动图集层级，遮罩层级保持不变。

## 读入其他设备的同位置实测

查询本身不访问显卡。调用方最多提供 8 组设备和 32 个唯一探针。每组须覆盖全部探针，按左下角为原点的整数屏幕位置匹配。示例数字只演示格式，实际使用时应替换成同一相机、帧、图集、坐标、过滤和透明规则下的实测值。

```python
device = dict(name="Receiver", samples=[
    dict(pixel=[60, 60], lod=3.25, weight=0.7),
    dict(pixel=[64, 64], lod=None, weight=0.0),
])
measured = bt.atlas_projection(**request, device_samples=[device])
if not measured["ok"]:
    raise RuntimeError(measured["error"])
for item in measured["data"]["devices"]:
    print(item["name"], item["lod"], item["weight"], item["classification"])
```

`lod` 填图集层级，`weight` 填目标贡献。完全不可见时可给空层级。偏差取设备减模型。权重偏差按全部点计算，层级只比较共同可见的点。给出 `maps` 时可在读数中附布尔值 `failed`，表示该位置在相同容限下是否实测超限。`classification` 统计与合成判定对照的漏检、误报、真阳性、真阴性。没有共同可见性、缺少隔离参照、未报告超限分别列为 unmatched、no_reference、unreported。比较设备前先看各自的有效分母和 `mismatch_pixels`。

## 实机覆盖与剩余误差

[复测步骤](../tests/README.md)包含两组独立验证。Cycles CPU 使用真实材质节点显式混合预滤波层，检查 14 张画面的透光量与恢复。两条 D3D11 路径使用同一段着色器和原生隐式导数，测量实际层级、颜色、法线和明暗。硬件为 RTX 4080，另一条为 WARP 软件光栅器。本次只覆盖一张物理显卡。

**Cycles** 在 128 × 128 画面中，目标边长分别为 64、48、32 像素。混合样例中，预测与实际成图的最大灰度差为 1.84 码值。硬裁切样例有 37 个像素中心距阈值不超过 1/255，采样覆盖使最大灰度差达到 104 码值，敏感区外最大差为 4，按灰度 128 划分的可见判定全部一致。像素中心模型不能保证抗锯齿边缘的灰度准确。

**设备选层** 在中景、遮罩不透明度系数 0.7、双图三线性时，自动估算图集 3.624 层、遮罩 1.737 层。两端使用同一批 1,793 个有效核心点。AO 为码值，法线为度。

| 设备 | 实测图集层级 | 实测遮罩层级 | AO 峰值 | 法线峰值 | 实测超限 | 漏检 / 误报 |
|---|---:|---:|---:|---:|---:|---:|
| RTX 4080 | 3.703 | 1.789 | 51.33 | 15.25° | 312 | 32 / 0 |
| WARP | 3.625 | 1.738 | 45.74 | 14.82° | 282 | 2 / 0 |

对三种视距、三档连续透明和一档硬裁切的三线性样例，每条路径合计 23,024 个屏幕核心位置。AO 容限 8 码值，法线容限 5°。下表采用全屏风险计数，明确被遮住的位置视为没有可见风险，包含可见性不一致。设备报告另列双方共同可见点的结果。

| 对照方式 | RTX 4080 漏检 / 误报 | WARP 漏检 / 误报 |
|---|---:|---:|
| 自动估算 | 416 / 3 | 12 / 4 |
| 额外复核图集 ±0.125 层，按位置取并集 | 7 / 272 | 0 / 670 |
| 只用实测图集层级复算 | 15 / 17 | 9 / 7 |
| 同时用实测图集和遮罩层级复算 | 9 / 18 | 9 / 6 |

实测层级复算用于区分选层与过滤误差，需要先读回设备标尺。加测偏移降低了这一批样例的漏检，也增加了误报，不建议把同一个偏移当作所有设备的固定校正值。中景三线性样例的投影、加入双图集与设备对照、再加两档偏移，三次调用中位耗时为 19.89、121.72、211.55 毫秒。

遮罩 AF4 是额外的压力测试，和各向同性三线性估算对照。单个层级读数不能描述所有各向异性抽头。通用半透明材质求值、折射和体积散射、运动模糊、透明排序策略差异及跨显卡保证不在本次范围。
