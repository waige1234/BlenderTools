# 第二轮维护 · 建模、贴图与交付网格复核

本页记录第二轮的能力范围。已有修改器栈、跨对象 UV 及带修改器投射的新增用法见[第三轮维护](MAINTENANCE_03.md)。

倒角之后，原网格可能仍然整洁，新增的短边和退化面却已出现在最终外形上。导出时若又漏掉修改器，收到的三角数还会变回原始值。可以在改动前、预览保留期间和重新导入后分别检查。

| 目的 | 入口与范围 |
|---|---|
| 在几条边上产生高光，保留其他锐边 | [选边倒角](EDGE_BEVEL.md) · `plan_bevel(edge_indices=...)` 使用原始边序号，在独立网格上建权重，要求空修改器栈。省略参数仍为全边倒角。 |
| 查明哪些 UV 岛共用区域 | [UV 重叠检查](UV_OVERLAPS.md) · `uv_overlaps` 按岛对给出见证面。变换计划显式启用 `check_overlaps=True`，用 `allow_pairs` 声明允许的共用关系。 |
| 从高模生成低模法线或环境光遮蔽 | [几何投射](BAKE_PROJECTION.md) · 独立后台的 `plan_bake_execution` 接受 `bake_type="NORMAL"` 或 `"AO"` 及 `source_uids`，目标为静态低模。省略时仍做自身 EMIT。 |
| 按实际交付对象核对面数和倒角结果 | `delivery_check` 同时读原始和求值网格。`asset_check` 保留原始网格质量规则与原有场景范围。 |

## 先确定交付范围

在 Blender 主线程、对象模式下运行。以下例子适用于导出当前可见选中网格的情形。请先检查返回的对象和数据块，再决定是否导出。

```python
import BlenderTools as bt

def inspect_delivery(**options):
    reply = bt.delivery_check(timeout=60, **options)
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    return reply["data"]

report = inspect_delivery(selected_only=True, max_triangles=100_000)
print(report["scope"], report["status"], report["total"], report["totals"])
print(report["flagged_objects"], report["over_budget"])
for row in report["items"]:
    print(row["object"], row["triangle_delta"], row["evaluated_only"])
```

默认检查当前视图层可见的网格。`selected_only=True` 将范围缩至其中已选的网格。交付清单已确定时，请传 `object_uids=[...]`，使用本次会话内的对象 UID，顺序按清单，显式包含的隐藏网格也参与。空清单返回 `EMPTY`。不接受重复 UID、非网格、视图层以外的对象或同时指定 `selected_only=True`。可从 [objects 分页查询](PHASE_ONE.md) 取得对象 UID。

```python
def inspect_manifest(object_uids, budget):
    opts = dict(object_uids=object_uids, max_triangles=budget, limit=20)
    first = page = inspect_delivery(**opts)
    while True:
        if page["report_digest"] != first["report_digest"]:
            raise RuntimeError("分页面数或诊断发生变化，请重新检查")
        for row in page["items"]:
            if any(row["issues"].values()) or row["uncounted_components"]:
                print(row["object"], row["original"], row["evaluated"],
                      row["uncounted_components"])
        if page["next_offset"] is None:
            return first["status"], first["totals"]
        page = inspect_delivery(**opts, offset=page["next_offset"])
```

- 每次调用都扫描完整范围。分页只限制明细，`totals`、`flagged_objects` 及预算判断始终覆盖全部对象。共享原网格只诊断一次，按使用对象逐件累加，各自的修改器分开求值。摘要用于核对同一进程的分页报告，不能证明几何或文件完全相同。
- `epsilon` 默认 0.000001，按对象局部 Blender 单位计算。边长小于等于该值算短边，面面积小于等于其平方、顶点重复或不足三个角算退化。与 [topology](PHASE_TWO.md) 使用同一判据。`sample_limit` 限制每类序号样本，范围 0 至 20。两种来源的序号不能直接互换。`evaluated_only` 表示只在求值后出现的**问题类别**。
- `ok` 表示调用成功。检查发现任一来源有短边、退化面，求值总数超过 `max_triangles` 或与 `expected_triangles` 不符时为 `FAIL`。未触发这些条件为 `PASS`。仅核对面数可传 `topology=False`，这时不会运行拓扑诊断。
- `INCOMPLETE` 表示还有未计入的几何，例如实例或曲线组件。此时和 `EMPTY` 一样，`passed`、`over_budget`、`expected_delta` 为 `None`。若执行失败，请检查外层 `error`，不要当成零面或合格。大模型可分清单调用，分别核对后再汇总。
- 此处仅统计指定网格在当前帧、当前视图层依赖图中的直接网格。它无法推断导出器的可见性规则、渲染级别、另行三角化、合并、曲线转换或集合实例的最终代价。需按实际设置复读。

## 导出后如何核对

先确认原清单完整且检查通过，记下 `totals["evaluated"]["triangles"]`。在独立场景中导入文件，重新收集本次导入的网格对象 UID，不能沿用原会话的 UID。以下函数只读，不触发导入或导出。

```python
def compare_import(imported_uids, expected):
    result = inspect_delivery(object_uids=imported_uids, topology=False,
                              expected_triangles=expected)
    return result["status"], result["totals"]["evaluated"]["triangles"], result["expected_delta"]
```

差值为实测减预期。相等只证明总数一致。若需要逐件一致性，还要核对对象对应关系、位置、外形、材质、UV 和法线。

## Blender 5.1.2 工厂后台对照

两件几何共用一个立方体原网格，其中一件增加两段倒角，另有一个隐藏的辅助网格。按交付清单共两件，原始 24 个三角面，求值 120 个。对照 `asset_check` 的全场景范围为三件。

| 操作 | 结果 |
|---|---|
| 倒角宽度 0.9999998，默认容差 | 原始两类异常均为 0，求值 36 条短边、6 个退化面 |
| 倒角缩到 0.05 | 两类均为 0。预算 119 失败，120 通过 |
| GLB 导出关闭应用修改器 | 复读 24 个三角面，差值 −96，检查失败 |
| GLB、FBX 导出开启应用修改器 | 分别复读 120 个，差值均为 0 |
| 几何节点输出三个立方体实例 | 实现前为 `INCOMPLETE`，实现后为 36 个三角面，核对通过 |
| 恢复并重新打开基线 | 共享关系、对象、选择、修改器和基线文件复核通过 |

这些数值仅描述合成样例。邻接边长、夹角、局部尺度和导出设置都会影响结果。复测方法见[四组实机样例](../tests/README.md)，三项写入能力的前提和恢复步骤见本页顶部链接。
