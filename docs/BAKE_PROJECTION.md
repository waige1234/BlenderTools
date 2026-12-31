# 从高模烘焙切线法线与环境光遮蔽

`plan_bake_execution` 支持两种高模到低模的几何投射。选 `NORMAL` 输出切线空间法线（+X、+Y、+Z），选 `AO` 输出环境光遮蔽。省略 `bake_type` 仍做[自身发光烘焙](PHASE_SEVEN_BAKE_EXECUTION.md)。单独调用 `plan_bake` 只预检自身发光烘焙。

## 准备独立后台

- 在未保存的 Blender 后台副本中使用 CPU Cycles、图像纹理目标、内部烘焙和 RGB 8 位 PNG。对象模式下仅选择低模并设为活动对象，另按 `session_uid` 指定同场景的 1 至 32 个高模。高模即使隐藏也按显式清单复制。检查世界位置与尺寸，修改变换后先让视图层完成更新。
- 使用本地静态网格，须有面，世界变换行列式须为正。排除父级、修改器、约束、动画、形态键、实例和刚体。需要求值结果时，先在独立副本准备相应的静态网格。
- 低模须可渲染，有有效的 UV，所有材质槽都有面使用。各根层材质树中将已加载的普通图像纹理节点设为活动目标，避免将目标接入着色链。每种目标图像身份决定一张新图的尺寸和槽位归属。限文件或生成图，低模材质图像合计最多 4,194,304 个浮点分量。原有像素不参与投射，也不被覆盖。
- 输出目录须已存在且由调用方控制。文件名按目标图像首次出现的顺序给出，每张一个未占用的新文件名。下例为单张目标，`low_uid`、`high_uid`、`folder` 分别来自当前会话的低模、高模与独立输出目录。

```python
import BlenderTools as bt

reply = bt.plan_bake_execution(
    object_uid=low_uid, source_uids=[high_uid], uv_layer="Atlas",
    output_dir=str(folder), filenames=["normal.png"], bake_type="NORMAL",
    cage_extrusion=0.5, max_ray_distance=1.0, timeout=60,
)
if not reply["ok"]:
    raise RuntimeError(reply["error"])
plan = reply["data"]
print(plan["ready"], plan["blockers"], plan["report"]["projection"])
print(plan["report"]["bake_options"], plan["report"]["warnings"])
```

`cage_extrusion` 是低模表面向外的射线起点偏移，`max_ray_distance` 控制投射搜索距离，0 表示不限距离。两者均用 Blender 单位，允许 0 至 1,000,000。示例数值适用于下方一单位宽的合成样本，实际应按模型间距设置。距离过短可能漏投，过大可能命中邻近表面。暂不支持自定义笼对象。

核对来源、射线参数、UV 和输出后，再在同一会话执行。需要 AO 时改用 `bake_type="AO"` 和新文件名重新预检。

```python
if plan["ready"]:
    result = bt.bake(plan=plan, timeout=120)
    if result["ok"]:
        print(result["data"]["delivered"], result["data"]["restored"])
    else:
        print(result["error"])
```

## 输出与恢复

- 执行时新建临时场景，仅复制低模和指定高模。高模只保留网格几何，忽略材质、法线贴图与着色器置换。AO 由 Cycles 在投射命中处计算，遮挡几何限于隔离场景，沿用原场景采样数。原场景中未列出的遮挡物不会加入。射线搜索距离不代表 AO 的遮蔽半径。
- 在低模副本上用新材质、新图像执行 Selected to Active，边距为 0。关闭抖动，用 Raw 保存 RGB8 PNG，使用时按 Non-Color 数据读取。检查 UV 重叠、接缝、背面、错投和漏投。预检不逐像素判定命中，`ray_hits_verified` 和 `uv_overlap_checked` 均为假。保存成功也可能得到平坦图。
- 执行前复核计划，来源过期或输出已被占用时拒绝写入。先暂存，再复核并清理副本后交付。若 `RESTORE_CONFLICT`，先检查外部改动。冲突经确认解除后可用错误详情中的 `recovery` 调用 `bt.restore_bake(token=...)`，只清场。部分交付按错误详情的 `resume` 调用 `bt.resume_bake(token=...)`。凭据仅限原会话。勿重发超时写入。
- 投射仅支持后台同步。超时不能抢占正在执行的宿主操作。进程中断、并发编辑临时图像像素及恢复中再次失败不保证自动恢复。

## 实机复核

在仓库根目录执行，末尾参数替换为已建好的专用空目录。

```text
blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_projection.py -- <empty-directory>
```

Blender 5.1.2，CPU Cycles，32 次采样。在 1 × 1 低模平面上，分别用平面与凹槽高模烘焙并读回 32 × 32 PNG。保持另一高模留在原场景，检查未列入清单的物体是否影响结果。

| 读回项目 | 平面高模 | 凹槽高模 | 变化像素 |
| --- | --- | --- | --- |
| 切线法线 RGB | (128, 128, 255) | 两侧斜面 (218, 128, 218) 和 (37, 128, 218) | 512 / 1024 |
| AO 灰度 | 255 | 中心行凹槽样点 135，外侧 255 | 512 / 1024 |

AO 是采样结果，测试判断明暗差异。将两个高模都列入来源，较靠近射线起点的平面覆盖凹槽，法线图与单独平面逐像素相同。测试还检查源高模顶点与变换变化、已占用路径、实际烘焙后注入外部冲突、解除冲突后的恢复、重复凭据拒绝及模拟取消。输出 `receipt.json` 记录本轮读数。
