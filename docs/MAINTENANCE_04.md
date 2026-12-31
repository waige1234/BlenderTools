# 第四轮维护 · 指定倒角位置、排布 UV 和共用图集

更新后的图集预检会检查岛内自重叠。按分辨率排布、扩展边缘与减小串色风险见[第五轮维护](MAINTENANCE_05.md)。以下记录第四轮的接口和实测结果。

要让两个模型共用一张贴图，先确定哪些原始边应该倒角，再决定哪些 UV 可以移动。排布和烘焙分别预检。烘焙完成后，整组 UV 可以撤回，已交付的图像仍然保留。

| 操作 | 入口 | 执行前需要确认 |
|---|---|---|
| [在栈中插入倒角](EDGE_BEVEL.md) | `plan_bevel(edge_indices=..., stack_position=...)` | 用原始边号。位置从 0 开始，等于栈长度时追加。看 `prefix`、`blockers` 和 `render_warnings` |
| [跨对象排布](UV_PACK.md) | `plan_uv_pack(object_uids=..., layer=...)` | 同名原始 UV 层，目标为单块 [0, 1]。明确允许的重叠对。只执行 `ready=True` 的计划 |
| [共用图集](ATLAS_BAKE.md) | `plan_bake_execution(object_uids=..., ...)` | 2 到 16 个低模共用同一目标图像，使用独立后台、CPU Cycles 和未占用的 RGB8 PNG 路径 |

## 两件低模共用一张切线法线图

以下函数在 Blender 主线程调用。准备未保存的独立后台场景，两件低模的活动图像节点指向同一张已加载的图，UV 层均名为 Atlas。第一件低模活动，只选第一件或全选这两件。高模另列。投射距离和挤出量应按样例的实际尺寸设置。

```python
import BlenderTools as bt


def project(ids, high, directory):
    def data(reply):
        if not reply["ok"]:
            raise RuntimeError(reply["error"])
        return reply["data"]

    layout = data(bt.plan_uv_pack(object_uids=ids, layer="Atlas", margin=0.03125))
    if not layout["ready"] and layout["status"] != "NO_CHANGE":
        return layout
    token = None
    if layout["ready"]:
        token = data(bt.model(plan=layout, keep=True, timeout=60))["recovery"]
    request = bt.plan_bake_execution(
        object_uids=ids, source_uids=high, uv_layer="Atlas",
        bake_type="NORMAL", geometry_source="EVALUATED",
        cage_extrusion=0.5, max_ray_distance=1.0,
        output_dir=str(directory), filenames=["atlas.png"], timeout=90)
    if not request["ok"] or not request["data"]["ready"]:
        return {"uv_token": token, "preflight": request}
    result = bt.bake(plan=request["data"], timeout=120)
    return {"uv_token": token, "bake": result}
```

检查返回的 `bake` 回执和贴图。遇到未收尾的烘焙，先处理 `error.details` 中的恢复或继续交付凭据，保持当前排布。烘焙已收尾或预检未通过且决定放弃时，传非空的 `uv_token` 给 `bt.restore_model(token=...)`。需要继续在场景中用这张图时，保留对应的排布。恢复旧 UV 后，图像文件仍在，但映射会回到原来位置。

## 保护边界

- 倒角前置栈只接受可核验的修改器组合。执行会在临时对象上检查每份几何的权重和原始端点，失败时停止。后续修改器仍可能改变显示结果。普通 `EVALUATED` 查询读取视口依赖图。
- 固定一个面角会保护整座岛。允许共用的岛对必须确有重叠，两端原位保留。移动的岛只平移和等比缩小。规划采用包围盒，可能保留空隙。原始排布合规后，修改器仍可能产生新重叠。
- 图集烘焙会拒绝已知岛间重叠，即便排布时允许共用。每件分别烘焙，按实际覆盖合并，像素归属冲突时停止交付。岛内自重叠需另查。这个流程不提供跨对象遮挡的联合 AO 求解。

## 实机对照

Windows，Blender 5.1.2，构建 `ec6e62d40fa9`。在独立工厂后台创建合成样例。下面是这次测到的数值，其他模型和其他 Blender 构建需分别验证。

| 样例 | 实测变化 | 恢复与保护 |
|---|---|---|
| 阵列加位移，指定同一条原始边 | 在两者之间或栈尾插入倒角，均为 24 条输入边中 2 条带权重，求值面数均从 12 增到 16。两种顺序在 192 × 192 图像上相差 8,897 像素 | 未选共享网格保持原样。撤回后原栈、活动项、拓扑及图像恢复 |
| 细分级别与可见性 | 视口恒为 48 个三角形。渲染分别为 48、192、12、48 个，相对第一张图改变 0、4,588、12,775、0 个像素 | 独立脚本在渲染过程中从 `RENDER` 依赖图读取，结束后移除回调 |
| 共享网格、固定面角与允许重叠 | 原始跨对象重叠 7 → 2 对，剩余两对均获许可。带阵列的视口结果 14 → 4 对。移动 8 个面角 | 4 座保护岛不动，其他层和未选使用者不变。重开文件恢复基线 |
| 两个目标烘到一张 32 × 32 贴图 | EMIT、NORMAL、AO 各自实测 448 + 448 个像素。发光图左红右绿，法线斜率相反，AO 在靠近遮挡处变暗 | 中间 128 个像素未被两件写入。外改第二件时停止，解除冲突后恢复 |
| 排布后再投射 | 原始和视口检查从 FAIL 到 PASS。两个区域各 144 个像素，中心 RGB 分别为 (91, 128, 250) 和 (164, 128, 250) | 撤回整组排布后恢复原有重叠，原图和文件摘要不变 |

测试还模拟了预览恢复到第二个对象时失败。在整批仍处于可验证的保留状态时，`error.details.recovery` 给出可重试的恢复凭据。中断写入后，能确认为本次写入的独立副本会回收，发现额外修改的副本会保留供检查。

在该构建上，NORMAL 的默认清底会把未覆盖区域也标成不透明。图集路径改为逐件清零空白临时图并关闭宿主清底。实机半幅对照由错误的 1,024 个覆盖像素回到 512 个。单目标调用保留原来的清底策略。

见[五组复测命令](../tests/README.md)。独立复核会重新解码 PNG，按 Blender 左下角像素坐标换算行号，再比较两种法线方向、发光分区和 AO 数据。
