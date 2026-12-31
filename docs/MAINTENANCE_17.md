# 第十七轮维护 · 各向异性遮罩、裁切覆盖率与自适应选层复核

斜向纹理的屏幕足迹通常一边长、一边短。只用长边决定 MipMap 层级可能模糊窄缝。硬裁切时，像素中心被挡住也可能有一部分光线穿过。现在可以用 `atlas_projection` 分别控制遮罩取样、裁切覆盖率和图集层级复核。默认行为沿用[上一轮](MAINTENANCE_16.md)。

## 读取一个画面

下面以 Panel 为目标，Screen 为遮挡物，二者都使用名为 Atlas 的 UV 层。按当前场景替换对象、图像节点与材质槽。规则显式描述需要模拟的着色条件，工具不会改写材质。屏幕探针原点在左下角。

```python
import bpy
import BlenderTools as bt

objects = bpy.context.view_layer.objects
rule = dict(uid=objects["Screen"].session_uid, slot=0, node="Mask", layer="Atlas",
            mode="CLIP", opacity=0.7, threshold=0.5,
            filter="ANISOTROPIC", anisotropy=4, coverage_grid=4)
request = dict(uid=objects["Panel"].session_uid, layer="Atlas", image_size=[128, 128],
               texture=dict(slot=0, node="Atlas"),
               occluder_uids=[rule["uid"]], cutouts=[rule],
               probes=[[60, 60], [62, 62], [64, 64], [66, 66]], timeout=60)

reply = bt.atlas_projection(**request)
if not reply["ok"]:
    raise RuntimeError(reply["error"])
data = reply["data"]
mask = data["cutouts"][0]
print(mask["lod_range"], mask["taps_range"], mask["tap_count"])
print(mask["center_disagreements"], data["visibility"]["effective_pixels"])
for point in data["samples"]:
    print(point["pixel"], point["weight"])
```

**遮罩过滤。** 选 `ANISOTROPIC` 后在同一条规则中用 `anisotropy` 指定上限 2、4、8 或 16，默认 4。使用遮罩自己的透视校正导数和图像尺寸。层级按短轴和长轴除以上限两者中的较大值估算，沿长轴均匀取样。每个抽头单独寻址并做三线性过滤，再平均 Alpha。上限是预算，实际抽头数取决于足迹。顶层参数 `anisotropy` 单独控制目标图集，传 `maps` 时仍为 1。

**裁切覆盖率。** `coverage_grid` 仅限 `CLIP`，可选 1、2、4、8。默认 1 在中心比较一次。大于 1 时，在以像素中心为中心、宽度 `coverage_width` 为 (0, 1] 像素的正方形内取等距子样本，默认宽度 1。每个子点独立比较 Alpha × opacity 是否严格大于阈值，命中比例作为遮挡率。检查连续透明时改用 `mode="BLEND"`，移除 threshold 和覆盖率参数。

**读数口径。** `center_coverage_sum` 和 `coverage_sum` 为深度比较前的中心覆盖与采样覆盖总量。二者逐片元的差异数记在 `center_disagreements`，包括部分覆盖。抽头总数 `tap_count` 包含中心复核和子网格，不展开双线性内部读取。目标经过前景后的贡献见 `visibility.effective_pixels` 和探针的 `weight`。多个遮罩独立求平均再按深度合成。几何轮廓、深度和图集仍取中心，同一子位置上多个遮罩的相关性未建模。

## 用接收端读数复核

至少选择三个共同可见、图集层级相近的探针。记录同一帧、相机、图集与过滤条件下的设备图集层级和目标贡献。以下函数接收[图集回执](MAINTENANCE_14.md)与[设备探针](MAINTENANCE_16.md)中的 samples 列表，须与 request 的 probes 一一匹配。图集和遮罩的层级不能混用。

```python
def review_lod(request, maps, samples):
    measured = dict(name="Receiver", samples=samples)
    reply = bt.atlas_projection(**request, maps=maps, tolerance=8,
                                normal_tolerance_degrees=5.,
                                device_samples=[measured], adaptive_lod="Receiver")
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    risk = reply["data"]["bleed"]["composite"]
    review = risk["adaptive_review"]
    print(review["knots"], review["uncalibrated_pixels"])
    return risk["failed_pixels"], review["failed_pixels"], review["any_failed_pixels"]
```

- 按模型层级排序，跨度不超过 1/32 层的相邻读数组成一组。设备与模型层差绝对值超过 1 的探针单列为异常。每组至少 3 个有效点，取层级与有符号层差的中位数。实测超限标签 `failed` 不参与拟合。
- 相邻校准点间距不超过半层时线性插值，其他位置只借用 1/16 层内的近邻。任意正贡献层缺少支持时将该像素列为 `NO_CALIBRATION`。图集无可比核心的像素单列。没有可校准的有效样本时复核返回 `NO_SAMPLES`。检查范围和分母后再解释超限数。
- 原始判定保留。复核的 `failed_pixels` 仅计校准层超限。优先避免漏检时看 `any_failed_pixels`，它是原始和校准的逐位置并集。新增和解除预警分别见 `extra_failed_pixels`、`cleared_pixels`。每个有效目标层最多额外读取一次。遮罩层级保持不变。
- 可同时指定 `bleed_offsets=[-0.125, 0.125]`，在 `offset_review` 查看独立的固定偏移并集。设备读数不足时可只做固定偏移复核。两种检查均无法保证覆盖实际驱动的所有过滤误差。

## 实测与选择建议

按[复测步骤](../tests/README.md)运行两类实验。Cycles CPU 在 128 × 128 画面中显式混合预滤波遮罩层，BOX 滤镜宽度 1，256 样本。目标边长分别为 64、48、32 像素。共 12 张图、29,184 个目标位置。可见性用实图灰度至少 128 与模型贡献至少 0.5 对照。

| 每像素遮罩采样 | 平均灰度差 | 峰值差 | 灰度差超过 8 | 可见性漏检 / 误报 |
|---|---:|---:|---:|---:|
| 仅中心 | 27.25 | 253.00 | 12,430 | 526 / 62 |
| 4 × 4 | 3.57 | 38.56 | 4,898 | 55 / 226 |
| 8 × 8 | 1.43 | 15.36 | 485 | 39 / 84 |

D3D11 实验使用 RTX 4080 和 WARP 软件光栅器，只有一张物理显卡。遮罩长短轴比 3.5，旋转 30°。在基础层、最近层、三线性和 AF2、AF4、AF8 下验证 0.35、0.7、1.0 三档混合，以及中心裁切与 4 × 4 覆盖。图集为三线性，AO 容限 8 码值、法线容限 5°。每组预留 16 个校准位置，以下只统计各端剩余的 171,240 个核心位置，跨画面分别计数。完全被挡住的目标无可见风险。

| 设备 | 原始漏检 / 误报 | 固定 ±0.125 并集 | 自适应并集 |
|---|---:|---:|---:|
| RTX 4080 | 3,126 / 28 | 74 / 2,081 | 165 / 179 |
| WARP | 126 / 145 | 6 / 5,130 | 103 / 163 |

中景 AF4 混合系数 0.7 时，硬件 AO 串色峰值 59.86 码值，法线 15.25°，明暗差 48.42 码值。软件路径为 52.86、14.82°、42.68。两端的遮罩实测层级分别为 0.258、0.414，模型为 0.415。设备可能采用不同的抽头布局，尤其在裁切阈值附近仍会分歧。

同一中景 AF4 样例，双图集检查、固定两档和自适应复核的三次调用中位耗时依次为 139、226、194 毫秒。改用 4 × 4 裁切覆盖后，自适应复核约 639 毫秒。建议先用中心检查定位画面，再按需要加密边缘。实测中自适应复核比固定两档产生的误报少，固定两档的漏检更少。跨设备或更换驱动后应重新取样。
