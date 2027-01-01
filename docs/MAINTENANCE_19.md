# 第十九轮维护 · 亚像素细面、轮廓加密与错位复核

规则采样可能完全错过一条比像素窄的缝。现在可以先用 [联合采样](MAINTENANCE_18.md) 查整个目标，再把额外预算用于投影细面、轮廓和接近透明裁切阈值的区域。另一次错位采样覆盖整幅投影，便于发现没有入选的区域。全部检查只读。

## 调用

下例以求值对象 Panel 为目标，前方有一层名为 Screen 的遮罩。请用实际 UV 层、图像尺寸、槽位和纹理节点。使用当前场景渲染相机，探针坐标从左下角起算。

```python
import bpy
import BlenderTools as bt

objects = bpy.context.view_layer.objects
screen = objects["Screen"].session_uid
args = dict(
    uid=objects["Panel"].session_uid, layer="Atlas", image_size=[128, 128],
    occluder_uids=[screen], probes=[[64, 64]],
    cutouts=[dict(uid=screen, slot=0, layer="Atlas", node="Mask",
                  mode="CLIP", threshold=0.56, filter="BASE", opacity=1.)],
    joint_grid=2, edge_sampling=dict(budget=32768, grid=8, review_grid=2, band=.36),
    timeout=90,
)
reply = bt.atlas_projection(**args)
if not reply["ok"]:
    raise RuntimeError(reply["error"])
joint = reply["data"]["joint"]
study = joint["edge_sampling"]
print(study["thin_targets"], study["thin_others"], study["thin_faces"])
print(study["candidates"], study["refined_pixels"], study["used"])
print(joint["effective_pixels"], study["refined"]["effective_pixels"])
print(study["comparison"], study["refined"]["samples"])
```

去掉 `edge_sampling` 即可恢复原有查询。只有细面时可省略遮罩和遮挡对象。需要 AO 与法线风险时，沿用[图集和隔离参考](MAINTENANCE_14.md)的 `maps`、`tolerance`、`normal_tolerance_degrees` 及目标纹理参数。

| 参数 | 含义 |
|---|---|
| `joint_grid` | 初始网格 2、4、8。各遮罩的 `coverage_grid` 保持 1 |
| `budget` | 必填，0 至 16,777,216 个额外子点。初始网格、中心检查和错位复核另计开销。0 仍可查看候选 |
| `grid` | 加密网格 4、8、16，默认 8，必须大于初始网格。上例最多重算 512 个像素，每个用 64 点整体替换原来的 4 点 |
| `band` | 非饱和纹理 Alpha 乘透明系数后与裁切阈值的最大距离。范围 [0,1]，默认 0.25 |
| `review_grid` | 2、4、8，默认 2。0 关闭独立复核，省略 `review` 和 `comparison` |

## 解读结果

1. `thin_targets` 与 `thin_others` 按相机裁剪后凸面最小投影宽度小于 1 像素计数。后者包括遮挡物和非目标槽。前 16 条 `thin_faces` 记录屏幕范围、宽度、投影顺序和内部索引。三角剖分和视锥裁剪也会产生细面，数量不能直接当作缺陷数。
2. 细面优先，其次是穿过像素的边、部分几何覆盖和子点贡献变化，最后按阈值距离排序。同级按固定空间散列分配。非细面共用边和贴近同一条像素线、加密点仍无法落入的缝会跳过。查看 `candidates`、`used`、`extra_taps`、`extra_visits` 和探针的 `candidate`、`refined`。子点预算、片元访问和过滤抽头是不同单位。
3. `refined` 给出整幅加密后统计。`recovered_geometry`、`lost_geometry` 比较两次几何命中。遮挡后的实际贡献另看 `weight`。图集复核按原始 LOD 计算，AO 有符号加权，法线取可见方向峰值，缺少参考单列。原有偏移与设备校准仍在 `joint.bleed` 下。
4. `review` 在交替子行内分别使用 (0.76, 0.72)、(0.24, 0.28) 的格内位置，独立重做几何、透明度和图集取样。它不参与候选、预算或主结果。`comparison` 给出最大贡献差及位置、未加密区差异数和两侧独有的命中与超限。这里只要贡献大于零就算命中。两侧分歧是复测线索，定性漏检和误报还需独立成图或设备参照。
5. 每组候选或覆盖最多 262,144 像素，轮廓边界累计访问上限 4,194,304，单次网格扫描沿用联合覆盖的片元上限。完全饱和的遮罩子点之间仍可能藏有小孔，细于网格间距的轮廓可能在多次检查中同时落空。

## 实机对照

[复测脚本](../tests/README.md)在 Blender 5.1.2 工厂后台用 CPU Cycles、512 样本、BOX 宽 1 渲染 12 张 128×128 灰度图。视距 4、5.333、8 对应标称边长 64、48、32 像素。128² 基础层经双线性过滤，周期孔宽分别为 0.48、1.12、1.76 纹素，投影孔宽 0.12 至 0.88 像素。另有三张无前景的竖向细带，宽 0.128 至 0.256 像素。

以标称边长 S 计，四组查询都另做一次 2×2 错位复核。有限预算的初始和新增子点合计上限与均匀 4×4 相同。下表覆盖 29,696 个位置，按整像素贡献折算灰度。低亮度检出以 16 码值为界，过半判定以实测灰度 ≥ 128、模型贡献 ≥ 0.5 为界。

| 主采样 | 平均绝对灰度差 | 低亮度漏检 / 误报 | 过半判定分歧 | 遮罩抽头，不含中心和复核 |
|---|---:|---:|---:|---:|
| 2×2 | 5.727 | 1,008 / 0 | 1,184 | 89,088 |
| 均匀 4×4 | 2.174 | 288 / 0 | 640 | 356,352 |
| 2×2 + 局部 8×8，预算 12 S² | 1.440 | 0 / 0 | 192 | 297,984 |
| 2×2 + 局部 8×8，预算 64 S² | 1.133 | 0 / 0 | 0 | 310,272 |

近中景的 112 个细带像素都被初始网格漏掉，加密后均命中。远景最宽孔的平均差从 3.714 增至 4.255，增加采样仍可能与周期图案对齐。相同预算上限下，局部采样节约抽头，但选点、重新扫描和图集读取还有开销。请按实际调用耗时选择。

另以 D3D11 独立 12×12 位移绘制九组窄孔，检查实际 AO、着色亮度及法线方向。每条路径取 13,377 个设备参考子点均有核心归属的像素。AO 超过 8 码值或可见方向峰值超过 5° 记为风险。表中是漏检 / 误报。

| 设备路径 | 实测超限 | 2×2 | 均匀 4×4 | 有限补采 | 全部候选补采 |
|---|---:|---:|---:|---:|---:|
| RTX 4080 | 130 | 48 / 7 | 61 / 2 | 36 / 1 | 36 / 0 |
| WARP 软件 | 103 | 26 / 12 | 36 / 4 | 13 / 5 | 13 / 4 |

硬件中景最宽孔的 AO 峰值为 31.29 码值，法线偏差为 9.44°。中景中等孔宽的风险漏检从 7 处增至 10 处。单张显卡与软件路径、有限位移和指定图集的结果只适用于本组样例。
