# 从高模烘焙切线法线与环境光遮蔽

`plan_bake_execution` 支持两种高模到低模的几何投射。选 `NORMAL` 输出切线空间法线（+X、+Y、+Z），选 `AO` 输出环境光遮蔽。省略 `bake_type` 仍做[自身发光烘焙](PHASE_SEVEN_BAKE_EXECUTION.md)。单独调用 `plan_bake` 只预检自身发光烘焙。

## 准备独立后台

- 在未保存的 Blender 后台副本中使用 CPU Cycles、图像纹理目标、内部烘焙和 RGB 8 位 PNG。对象模式下仅选择低模并设为活动对象，另按 `session_uid` 指定同场景的 1 至 32 个高模。仅原始模式允许隐藏高模。检查世界位置与尺寸，修改变换后先让视图层完成更新。
- 使用本地静态网格，须有面，世界变换行列式须为正。排除父级、约束、动画、形态键、实例和刚体。默认 `geometry_source="ORIGINAL"` 拒绝带修改器的对象。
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

## 保留高低模上的修改器

在上例的 `plan_bake_execution` 中显式传入 `geometry_source="EVALUATED"`。仅 `NORMAL` 和 `AO` 支持这个选项，低模与列出的每个高模都按当前帧和视图层求值。工具在临时场景使用核准后的静态网格，不会应用或移除原件上的修改器。

| 核查项 | 处理方式 |
| --- | --- |
| 静态栈 | 支持 `ARRAY`、`BEVEL`、`DISPLACE`、`EDGE_SPLIT`、`MIRROR`、`SOLIDIFY`、`SUBSURF`、`TRIANGULATE` 和 `WEIGHTED_NORMAL`。拒绝依赖外部对象或纹理的配置、几何节点、实例及其他非网格组件。 |
| 求值范围 | 所有清单对象都应在当前视图层可见、可渲染。拒绝场景简化、修改器视口与渲染开关不同、细分级别不同以及自适应细分。两端都关闭的修改器保留在原栈中。 |
| 低模 UV | 原始层与同名求值层都要有效，检查退化、越界与非有限坐标。对求值层的不同岛做正面积重叠检查，重叠或无法完整检查时阻断。即使使用不同输出图，也按整层检查。岛内自重叠和逐像素命中仍需复查。 |
| 低模材质 | 核对求值前后的槽数量、链接方式和材质身份。原始、求值网格的每个槽都应有面使用。新面依据求值后的材质索引选择目标。 |
| 外部变化 | 核对修改器身份、顺序、配置、顶点组和权重、标量属性、网格几何、UV、面槽和面角法线。只读预检释放临时求值网格。执行时再检查冻结副本与预检内容是否相同。 |

检查 `plan["report"]["projection"]["evaluated"]` 中的 `original`、`evaluated` 计数和 `modifiers` 列表。第一项为低模，`uv` 是指定层，`slot_faces` 按槽统计求值面数，其余项按高模 UID 排序。`report.uv` 与 `report.slots` 仍描述低模原件。`projection.uv_overlap` 描述求值岛重叠检查。求值取自视口依赖图，未单独运行渲染依赖图做等价对照，所以 `render_equivalence_verified` 为假。

## 输出与恢复

- 执行时新建临时场景，仅复制低模和指定高模。高模只保留网格几何，忽略材质、法线贴图与着色器置换。AO 由 Cycles 在投射命中处计算，遮挡几何限于隔离场景，沿用原场景采样数。原场景中未列出的遮挡物不会加入。射线搜索距离不代表 AO 的遮蔽半径。
- 在低模副本上用新材质、新图像执行 Selected to Active，边距为 0。关闭抖动，用 Raw 保存 RGB8 PNG，使用时按 Non-Color 数据读取。检查 UV 重叠、接缝、背面、错投和漏投。预检不逐像素判定命中，`ray_hits_verified` 为假。原始模式的 `uv_overlap_checked` 也为假。保存成功也可能得到平坦图。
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

### 带修改器的对照

把上面的脚本换成 `tests/blender_projection_modifiers.py`，另用专用空目录。实测低模阵列用 `offset_u=0.5` 分开两份 UV，三角数从 2 增至 4，求值后的两面仍归原槽。高模凹槽中心边采用权重倒角，三角数从 8 增至 20。计数与独立的 `mesh(source="EVALUATED")` 查询一致。

| 对照条件 | 法线图变化像素 | AO 变化像素 |
| --- | --- | --- |
| 只关闭高模倒角 | 192 / 1024 | 192 / 1024 |
| 只关闭低模阵列 | 256 / 1024 | 512 / 1024 |

同时启用时，凹槽中线两侧的法线像素分别为 (144, 128, 254) 和 (111, 128, 254)，该行两处 AO 均为 207。脚本用 Blender 解码，另用独立解码器对照六张 PNG，变化像素数一致。

视口与渲染开关不同、细分等级不同、外部对象引用、顶点实例、求值 UV 重叠或越界均被阻断。改变低模阵列数量、高模倒角宽度或边权重后，旧计划失效。实际烘焙后另行修改原倒角宽度，工具保留该改动并中止交付。恢复原宽度后用凭据清场，核对选区、输入、图像、数据块身份和用户数，重复使用同一凭据被拒绝。
