# 第二十轮维护 · 周期窄孔、斜向与交叉细缝

一张规则网格上的多个子点可能恰好落在同一条斜线上。远处的细缝会周期性地忽明忽暗。现在可对同一个像素使用更分散的子点，并让相邻像素改变取样方向。原来的 [GRID 方案](MAINTENANCE_19.md) 仍为默认值。

## 如何调用

把下面的选项加到 `atlas_projection`。示例以当前视图层的 Panel 为目标，Screen 为前景。请核对对象、槽位、UV、纹理节点、阈值和相机。

```python
import bpy
import BlenderTools as bt

objects = bpy.context.view_layer.objects
screen = objects["Screen"].session_uid
args = dict(
    uid=objects["Panel"].session_uid, layer="Atlas", image_size=[128, 128],
    occluder_uids=[screen], probes=[[64, 64]],
    cutouts=[dict(uid=screen, slot=0, layer="Atlas", node="Mask",
                  mode="CLIP", threshold=.24, opacity=1., filter="BASE")],
    joint_grid=2, timeout=90,
)

for mode in ("GRID", "STRATIFIED"):
    opts = dict(pattern=mode, budget=27648, grid=8, review_grid=2, band=.36)
    reply = bt.atlas_projection(**args, edge_sampling=opts)
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    result = reply["data"]["joint"]["edge_sampling"]
    print(mode, result["candidates"], result["used"], result["refined"]["samples"])
    print(result.get("allocation"), result["comparison"])
```

- **预算**　分层模式需要 `joint_grid=2`、`grid=8`。先按优先级给每个入选像素 16 点，再逐轮增加，上限为 64 点。不满 16 点的余量保留。初始网格和错位复核另计。上例 27,648 点最多覆盖 1,728 个 16 点像素，或 432 个 64 点像素。查看 `used` 和 `allocation` 核对实际开销。
- **选点**　细面、轮廓、贡献变化与裁切阈值仍按前一轮排序。在 BASE、Linear、REPEAT 的纹理裁切上，还会检查屏幕像素四角的 UV 范围。覆盖的纹素存在阈值两侧的取值时，即使粗网格全部落在饱和区也可入选。外包框超过 64 个纹素或角点倒数深度无效时保守入选。`footprint_candidates` 统计这种提示。它可能高估孔的实际范围。
- **分布**　每批 16 点覆盖 4×4 分区。按该像素获得的实际点数，横纵轴各分为 16、32、48 或 64 个等宽区间，每个区间恰好一个样本。按像素坐标交换轴与镜像，结果可重复。预算变动会重新定位子点，不能假设更大预算一定更准。
- **复核**　`refined.samples` 中的 `points` 是该探针的补采数量。加密点整体替换原像素估计。错位网格继续独立计算，结果不参与选点。查看 `comparison.unrefined_changes`、`review_only_hits`、`review_only_failures`，再对照成图。使用 [图集与参考](MAINTENANCE_14.md) 时，AO 按有符号差和贡献合成，方向取正贡献样本峰值，缺参考单列。
- **范围**　沿用前一轮的像素、访问与超时限制。分层扫描单行最多存储 1,048,576 项面归属。仅恒深、不透明目标与前方单一 BASE 裁切满足专用路径时跳过重复深度排序，其他组合仍逐点求深度。快速图集计算只保留合成所需的通道和权重。

## 实机结果

[复测方法](../tests/README.md)使用 Blender 5.1.2 工厂后台。CPU Cycles、512 样本、BOX 宽 1、128×128。视距 4、5.333、8，标称边长 S 为 64、48、32。每档包含三种轴向周期孔宽和四种细缝设置。四种设置为 45°、30° 单方向和 45°、−30° 旋转后的正交交叉。采用线性过滤的 128² 基础层。中心距 16 纹素，轴向孔宽 0.48、1.12、1.76 纹素，斜缝和交叉缝用最窄的一档。

21 张图共 51,968 个位置。低亮度可见性以 16 码值为界，过半以实际灰度 ≥ 128 和模型贡献 ≥ 0.5 为界。相同预算指上限相同，实际使用量可不同。所有方案另做 2×2 错位复核。

| 方案 | 补采点合计 | 平均灰度差 | 低亮度漏检 / 误报 | 过半分歧 |
|---|---:|---:|---:|---:|
| 仅 2×2 | 0 | 7.478 | 3,481 / 0 | 1,994 |
| GRID，4 S² | 207,872 | 5.714 | 3,087 / 0 | 1,277 |
| STRATIFIED，4 S² | 207,872 | 2.778 | 2,071 / 20 | 49 |
| GRID，12 S² | 553,280 | 2.752 | 1,795 / 4 | 231 |
| STRATIFIED，12 S² | 614,400 | 1.677 | 833 / 107 | 35 |

中景 45° 交叉缝在 12 S² 下，漏检从 312 降至 79，误报从 0 增到 2。中景 45° 单向缝反而从 0 增到 26 处漏检。优先保留细缝时可先用分层模式，已知方向的规则图案宜同时对照 GRID。

另用 D3D11 独立绘制 12×12 子位置，比较实际 AO、法线与隔离供体。每端 31,213 个满足设备参考要求的位置中，另有 5 个位置缺少至少一种模型的参考。下表统一在剩余 31,208 个位置统计。AO 超过 8 码值或法线方向超过 5° 记为风险。各栏为漏检 / 误报。

| 路径 | 实测超限 | 仅 2×2 | GRID 4 S² | 分层 4 S² | GRID 12 S² | 分层 12 S² |
|---|---:|---:|---:|---:|---:|---:|
| RTX 4080 | 577 | 421 / 19 | 383 / 11 | 323 / 6 | 285 / 1 | 231 / 15 |
| WARP 软件 | 502 | 357 / 30 | 315 / 18 | 257 / 15 | 214 / 5 | 168 / 27 |

硬件中景 45° 交叉缝的 AO 峰值为 11.37 码值、法线偏差为 14.94°、明暗峰值差为 11.47 码值。仅测试了一张物理显卡。图集误报与灰度误报来自两种独立实验。

同机相同样例下，12 S² 的 21 次完整查询合计，第十九轮 GRID 约 8.83 秒，优化后 GRID 约 5.73 秒，分层约 5.83 秒。计时包含初始检查、图集和独立复核，不含启动和渲染。不同投影与遮罩未必适用所有优化，实际耗时会随负载变化。
