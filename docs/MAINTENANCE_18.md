# 第十八轮维护 · 联合遮罩、轮廓覆盖与透视选层

两层网孔完全对齐，每层各透过一半光线，穿过两层的光仍有一半。把两个平均透光率相乘只会得到四分之一。现在可以用 `atlas_projection` 把目标和前景投到同一子像素网格，在每个位置分别求深度、遮罩与透光量，再对整像素求平均。旧调用和[逐层遮罩检查](MAINTENANCE_17.md)仍可使用。

## 同时检查轮廓和两层遮罩

下例的 Panel 是目标，Front 和 Back 为两层前景。请先核准求值对象、材质槽、UV、图像纹理节点与实际阈值。规则按源对象 UID 和材质槽匹配。相机使用当前场景的渲染相机。视图层、求值与实例范围沿用[实例检查](MAINTENANCE_15.md)。

```python
import bpy
import BlenderTools as bt

objects = bpy.context.view_layer.objects
front = [objects[name].session_uid for name in ("Front", "Back")]
rules = [dict(uid=uid, slot=0, layer="Atlas", node="Mask",
              filter="ANISOTROPIC", anisotropy=4,
              mode="CLIP", threshold=0.5, opacity=0.7) for uid in front]
request = dict(uid=objects["Panel"].session_uid, layer="Atlas",
               image_size=[128, 128], texture=dict(slot=0, node="Atlas"),
               occluder_uids=front, cutouts=rules, joint_grid=4,
               probes=[[60, 60], [64, 60], [60, 64], [64, 64]], timeout=90)
reply = bt.atlas_projection(**request)
if not reply["ok"]:
    raise RuntimeError(reply["error"])
view = reply["data"]
joint = view["joint"]
print(view["covered_pixels"], joint["covered_pixels"])
print(joint["edge_pixels"], joint["effective_pixels"])
for sample in joint["samples"]:
    print(sample["pixel"], sample["geometry"], sample["weight"])
```

- 顶层 `joint_grid` 默认 1，保留原有输出。2、4、8 分别在每像素取 4、16、64 个共同位置，另列 `joint`。此时每条规则的 `coverage_grid` 必须为 1。要比较逐层方法，请单独调用一次，去掉 `joint_grid`，仅给需要裁切的规则加 `coverage_grid`。
- 规则可混用 `CLIP` 和 `BLEND`。连续混合不传 threshold。每个子点以半开区间分配共享边，按深度排序，等深时沿用原三角形顺序。UV 和导数在各子点按透视重新计算，足迹仍以一个完整屏幕像素为单位。
- `geometry_pixels` 统计至少一个子点落入目标几何的像素，`edge_pixels` 统计仅部分子点落入的像素。探针的 `geometry` 是遮罩与遮挡前的目标几何覆盖比例。轮廓可以落在中心没有命中的像素。
- `weight` 是遮挡和透明度生效后的目标贡献。`covered_pixels` 计正贡献像素，`partial_pixels` 计部分贡献像素，`effective_pixels` 是贡献合计。这些指标在 `joint` 内与顶层中心读数分开。
- 按子行扫描，前方完全不透明时跳过后方片元。同一子点的图像、寻址、过滤、坐标与导数完全相符时复用 Alpha，透明系数与阈值仍分别计算。`skipped_fragments`、`reused_samples` 和 `tap_count` 分别报告跳过的片元、复用的遮罩样本和实际抽头。联合访问上限为 67,108,864 个子样本片元，每个涉及目标的子位置最多 64 层。超限或超时会返回错误。

## 在斜面上校准图集层级

提供[同一布局的图集回执](MAINTENANCE_14.md)与[屏幕探针实测](MAINTENANCE_16.md)。在倾斜表面上分散放置探针，覆盖近端、远端和两侧。每组设备最多 32 个探针，坐标原点在左下角。下面的函数接收上一例的 request，samples 必须与 probes 逐一匹配。设备的 lod 和 weight 取自像素中心。校准使用图集层级，遮罩的各向异性过滤独立设置。

```python
def local_review(request, maps, samples):
    calibration = dict(device="Receiver", radius=16, lod_radius=0.5)
    reply = bt.atlas_projection(**request, maps=maps, tolerance=8,
                                normal_tolerance_degrees=5.,
                                device_samples=[dict(name="Receiver", samples=samples)],
                                adaptive_lod=calibration, bleed_offsets=[-0.125, 0.125])
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    risk = reply["data"]["joint"]["bleed"]
    review = risk["adaptive_review"]
    print(review["local"], review["uncalibrated_pixels"])
    return risk["failed_pixels"], review["any_failed_pixels"]
```

`adaptive_lod` 传设备名时仍按层级分组。传字典时，`radius` 为屏幕半径，默认 16 像素，范围 1 至 65,536。`lod_radius` 是允许的模型层级邻域，默认 0.5 层，范围 (0, 1]。只取共同可见且层差绝对值不超过 1 的探针。按空间距离和层级差加权，拟合局部层级偏差，层级过于集中时退回加权平均。去除离群值后不足 3 个邻点、或超出可用层级范围过远时不做校准。先看 `uncalibrated_pixels` 和 `local` 的支持范围。

`joint.bleed` 把各子点和各层的 AO 有符号误差按贡献累加，对整像素取绝对值。法线角度按正贡献层取峰值。任何可见贡献缺少独立核心时整像素计入 `no_reference_pixels`。校准和固定偏移分别与同一原始判定取并集。中心位置的 `bleed.composite` 和 `devices` 仍作独立参照。没有实测时可只传 `bleed_offsets`。

## 选择采样与复核方式

[实机复测](../tests/README.md)使用两套独立实验。Cycles CPU 以 BOX 宽度 1、256 样本渲染 12 张图，预滤波层由材质显式混合。每张图在目标标称方框外多取一圈，共 30,512 个位置。模型贡献至少 0.5 与成图灰度至少 128 视为可见。

| 方法 | 平均灰度差 | 峰值差 | 可见性漏检 / 误报 |
|---|---:|---:|---:|
| 中心 | 24.29 | 251.00 | 422 / 359 |
| 逐层 4 × 4 | 10.80 | 112.00 | 1,305 / 127 |
| 联合 4 × 4 | 3.09 | 38.56 | 45 / 208 |

在中景同相遮罩上，逐层与联合的平均差为 16.52 和 3.16 码值。仅移动几何轮廓时为 4.89 和 0.39。单层、边界对齐的对照中两种方法都是 3.16。建议在多层相关区域和细轮廓优先开启联合采样。

D3D11 硬件和 WARP 软件路径分别测三种视距、三线性与 AF4 遮罩，以及同相裁切、错位裁切和连续混合。每组使用中心加 2 × 2 个共同位置，透视斜面上预留 32 个中心探针。下表剔除这些探针，只统计中心和四个子点都在核心的像素，每端共 30,054 个位置。AO 超过 8 码值或法线夹角超过 5° 为可见风险。各栏均为漏检 / 误报，后三栏包含联合原始预警。

| 路径 | 中心 | 联合原始 | 固定 ±0.125 | 按层级分组 | 局部校准 |
|---|---:|---:|---:|---:|---:|
| RTX 4080 | 1,006 / 12 | 194 / 5 | 28 / 140 | 82 / 23 | 53 / 25 |
| WARP | 814 / 32 | 16 / 39 | 1 / 325 | 9 / 39 | 9 / 40 |

RTX 4080 同相裁切的平均透光比例误差从逐层 6.07% 降到联合 1.20%。中景三线性同相裁切时，AO 与法线方向峰值为 28.09 码值和 14.71°，错位时为 23.35 码值和 14.71°。未覆盖全部过滤器和硬件组合，WARP 为软件光栅器。本轮只实测了一张物理显卡。

在相同的 18 组 Blender 透视样例中，启用重复读取复用与不透明层提前停止后，联合遮罩实际抽头总量从 734,202 降至 573,712。中景 AF4 同相裁切从 62,434 降至 31,217。连续透明且坐标错开的两层都需要完整采样，不能按同相结果预估耗时。先用 2 × 2 定位，再按需要在小画面复核 4 × 4 或 8 × 8。规则网格仍可能错过比子样本间距更窄的几何或透明孔。
