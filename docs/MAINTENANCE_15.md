# 第十五轮维护 · 透明裁切、实例遮挡与动画坐标

相机透过栅栏看一张图集，栅栏的透明孔是否会挡住接缝？哪些实例贡献了遮挡？材质动画到两帧之间时，AO 或法线会不会串色？在[遮挡与材质坐标](MAINTENANCE_14.md)的基础上，`atlas_projection` 可以一次回答这些问题。查询只读，使用当前帧和子帧，不切换时间、不渲染、不改场景。

## 从已有场景读取

示例假设目标 Panel 在材质槽 0 使用 Atlas 图像，两个集合实例引用同一栅栏网格。先用 `bt.objects`、`bt.material_slots` 和 `bt.shader_sockets` 确认对象、插口和图像。按实际名称、UV 层、图像分辨率和节点名替换示例。调用时使用 Blender 对象模式。

```python
import bpy
import BlenderTools as bt

objects = bpy.context.view_layer.objects
request = dict(
    uid=objects["Panel"].session_uid, layer="Atlas", image_size=[128, 128],
    texture=dict(slot=0, node="Atlas", dynamic=True),
    instancer_uids=[objects[k].session_uid for k in ("Fence A", "Fence B")],
    probes=[[48, 50], [76, 45]], timeout=60,
)
# 第一次只核对实例归属。未声明裁切时按不透明处理。
baseline = bt.atlas_projection(**request)
if not baseline["ok"]:
    raise RuntimeError(baseline["error"])
rows = baseline["data"]["occluders"]
print(rows)
sources = {row["source_uid"] for row in rows}
if len(sources) != 1:
    raise ValueError("请逐个确认实例源和材质槽")
request["cutouts"] = [dict(
    uid=next(iter(sources)), slot=0, node="Cutout", layer="Atlas",
    opacity=0.7, threshold=0.5,
)]
reply = bt.atlas_projection(**request)
if not reply["ok"]:
    raise RuntimeError(reply["error"])
view = reply["data"]
print(view["frame"], view["subframe"], view["texture"]["animation"])
print(view["texture"]["matrix"], view["lod_range"])
print(view["target_pixels"], view["covered_pixels"], view["occluders"])
print(view["cutouts"], view["samples"])
```

### 三种身份

- `uid` 选择一个实际网格目标。目标可裁切，也可只统计某个材质槽。未选槽的实心部分仍可挡住目标。裁切在深度测试之前执行，透过孔洞可以看到后层。
- `occluder_uids` 继续选择普通遮挡网格。`instancer_uids` 只展开指定宿主的可见网格实例。几何节点宿主若还有普通几何，按需另外列入 `occluder_uids`。实例支持集合空物体和可回溯网格源的几何节点宿主。当前视口依赖图中最多扫描 100,000 行，最多指定 32 个宿主、展开 256 个实例。所有三角形仍共用 100,000 个的预算。
- 实例行中 `parent_uid` 是宿主，`source_uid` 是网格源**对象**，`persistent_id` 区分同一宿主的多个实例。探针的 `instance` 给出最近挡住它的实例。换帧、重建几何或重开文件后应重新查询。源网格无需直接链接到场景。无法核实源、宿主没有可见实例或选中不支持的实例类型时会拒绝。

### 如何声明透明孔

`cutouts` 按源对象 UID 和材质槽号匹配，最多 64 条，同源实例共用同一条规则。每个片元只在 **Alpha × opacity > threshold** 时保留，等于阈值时丢弃。参数取 0 至 1。规则需与实际材质一致，工具不会自动推断任意着色图中的混合关系。

- 常量模式给 `uid`、`slot`、`opacity`，可加 `threshold`，此时 Alpha 为 1。
- 贴图模式再给 `node` 和 `layer`，允许可选组路径 `path` 和 `dynamic`。默认 opacity 为 1，threshold 为 0.5。使用已加载 RGBA 图像的 Alpha，独立追踪遮罩 UV，与图集坐标分别做透视校正。独立遮罩图合计最多 8,388,608 像素。
- 支持 Closest 和 Linear 基础层采样及节点的 REPEAT、MIRROR、EXTEND、CLIP。暂不模拟透明混合、抖动、抗锯齿覆盖率或遮罩 MipMap。远处细孔和阈值附近应核对接收端。
- `tested_fragments`、`discarded_fragments` 记录深度比较前的片元。相同位置的多个面会分别计数。唯一可见像素数看 `covered_pixels`，遮挡归属看 `occluders`。全遮时没有 LOD，有图集检查时返回 `NO_SAMPLES`。

### 当前时刻的动态坐标

`texture.dynamic=True` 与每条裁切规则的 `dynamic` 分开开启。沿 UV、转接、组接口和 POINT Mapping 追踪已求值的变换参数。读取依赖图的当前值，按材质和节点树列出动作、驱动和 NLA 轨道概况。动画记录说明数据块存在动画，不代表每条曲线都参与了当前插口。默认仍拒绝涉及动画的坐标链。变换参数有接线、无效驱动、无法确认求值身份、程序纹理及图像序列均不在本次范围。

查询不主动执行驱动、求解动画或切帧。需要抽查多个时刻时，由调用方在隔离副本切帧并更新视图层，每次重新取回结果。请记录原始帧与子帧，结束时恢复两者并复读。对重复寻址，先计算连续坐标导数，再折回采样位置。

## 对照自动选层和串色

沿用[上一轮的双图集参数](MAINTENANCE_14.md)，`maps` 中的 AO 和法线图应采用相同的布局、方向约定与覆盖回执。示例中的 `maps` 已由调用方准备好。

```python
checked = bt.atlas_projection(
    **request, maps=maps, tolerance=8, normal_tolerance_degrees=5,
    bleed_offsets=[-0.125, 0.125],
)
if not checked["ok"]:
    raise RuntimeError(checked["error"])
bleed = checked["data"]["bleed"]
print(bleed["status"], bleed["checked_pixels"], bleed["failed_pixels"])
review = bleed["offset_review"]
print(review["extra_failed_pixels"], review["any_failed_pixels"])
for row in review["samples"]:
    print(row["offset"], row["failed_pixels"], row["peaks"])
```

自动层级根据 UV 导数的主轴估算。图集检查仍限各向同性三线性过滤。可用 `bleed_offsets` 指定最多 4 个互异的非零偏移，范围为 −1 至 1 层。每个偏移加到各像素的原估算上并限制在有效层级内。各档复用相同的核心、采样位置和图像缓存。原 `bleed.status` 及 `failed_pixels` 保持原义，新增与合并超限数按像素去重。探针的 `bleed.failed_offsets` 列出额外超限的偏移。该方法只检查离散点，不能证明区间内全部合格。`lod_padding` 仍只影响交给连续检查的层级区间。

## 实机对照

[复测步骤](../tests/README.md)使用 128 × 128 画面、4 × 4 浮点 Alpha 和同一套双目标烘焙图集。Cycles CPU 用渐变及覆盖通道核对实际成图。独立 OpenGL 实例化测试在显卡上执行透明裁切、隐式选层及过滤，用实际纹理与隔离参考分别测 AO、切线法线和明暗。两端使用相同的几何与坐标设置。以下为一台设备的实测，不是跨设备保证。

| 当前设置 | 可见像素 | 核心像素 | 自动估算 LOD | 显卡 AO 峰值（码值） | 法线峰值 |
|---|---:|---:|---:|---:|---:|
| 单实例，opacity 0.4，第 3 帧 | 4096 | 3136 | 4.000 | 89.51 | 13.24° |
| 单实例，opacity 0.7，第 3 帧 | 3712 | 2800 | 4.000 | 89.51 | 13.24° |
| 单实例，opacity 1，第 3 帧 | 3328 | 2464 | 4.000 | 89.51 | 13.24° |
| 分散实例，第 3 帧 | 2560 | 1904 | 4.000 | 89.51 | 13.24° |
| 重叠实例，第 1 帧 | 2656 | 1968 | 1.000 | 0.00 | 0.00° |
| 重叠实例，第 2 帧 | 2656 | 2142 | 1.322 | 0.00 | 0.00° |
| 重叠实例，第 2.5 帧 | 2656 | 2160 | 3.209 | 26.83 | 13.22° |
| 重叠实例，第 3 帧 | 2656 | 1988 | 4.000 | 89.51 | 13.24° |
| 仅目标裁切，第 3 帧 | 2048 | 1568 | 4.000 | 89.51 | 13.24° |

在 1× 过滤、AO 容限 8 码值和法线容限 5° 时，第 2.5 帧显卡实际选层 3.281，共 192 个核心点超限。原估算检出 163 个。加测上下各 0.125 层后，合并检出 211 个，覆盖全部实测超限点，另有 19 个预警。偏移复核增加耗时和误报，建议先看原层级，再复查接近容限或随动画快速变化的画面。透明孔、实例排列和时间变化会改变可见样本集合，比较超限数量时要保留有效点总数。

上述子帧在同一台机器上重复三次，投影查询、加上双图集检查、再加两档复核的中位耗时分别为 11.30、103.42、192.96 毫秒。计时包括文件读取与核验。首尾帧重访、遮挡顺序交换、目标透明孔和全遮情况均已复核。单帧渲染工具仍限整帧，2.5 帧图像仅在独立工厂样例中用 Blender 原生渲染验证。
