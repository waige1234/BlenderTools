# 指定原始边做局部倒角

`plan_bevel` 省略 `edge_indices` 时仍规划全边倒角。传入边序号时，`model` 会复制目标网格，在副本上新建独立的浮点边属性，再给目标对象加一个可编辑的 `WEIGHT` 倒角修改器。选中边权重为 1，其他边为 0。已有的 `bevel_weight_edge` 和同名属性都保留。共享原网格的其他对象继续使用原件。

## 在测试副本上试用

先确认当前视图层、活动对象及模式。以下示例在 Blender 主线程执行，假定已导入 `BlenderTools`。用对象模式下 `obj.data.edges` 的零基序号，按端点核实后替换示例中的 `[0, 7]`。不要套用其他网格、BMesh 或求值结果的边序号。

```python
import BlenderTools as bt


def data(reply):
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    return reply["data"]


scene = data(bt.scene())
uid = scene["active"]["uid"]
plan = data(bt.plan_bevel(uid=uid, edge_indices=[0, 7], width=0.02, segments=2))
if not plan["ready"]:
    raise RuntimeError(plan["blockers"])

print(plan["change"], plan["min_incident_length"])
preview = data(bt.model(plan=plan))
print(preview["before"], preview["after"], preview["restored"])
```

预检只读。默认试写会临时修改场景、核对副本属性并恢复，可能留下文件脏标记。需要复查保留期间的实际几何时，可在同一会话、同一现场执行下段代码。先记录恢复凭据。

```python
kept = data(bt.model(plan=plan, keep=True))
token = kept["recovery"]
print(token, kept["edge_weight"], kept["edge_count"])
try:
    for source in ("ORIGINAL", "EVALUATED"):
        print(source, data(bt.topology(uid=uid, source=source,
                                       fields=["short_edges", "degenerate_faces"])))
finally:
    print(data(bt.restore_model(token=token)))
```

恢复时会核对原件与副本的内容、使用者、对象上下文、修改器和求值结果，移除本次修改器，重新挂回原网格并释放副本。凭据只在当前模块会话有效，成功后失效。恢复前请保留原网格，即使它已没有使用者。不要清除孤立数据或重开文件。出现 `STALE_PLAN` 请重新预检。出现 `RESTORE_CONFLICT` 时先检查现场、错误详情和两份网格，保留外部改动。

## 范围与判断

- 要求对象模式、本地可编辑网格和空修改器栈，以免上游操作改变边与权重的对应关系。链接或覆盖数据、网格或形态键动画、自定义法线、蒙皮属性层以及无法核验的属性会阻止操作。
- `edge_indices` 接受由 1 到 4096 个互不重复的非负整数构成的列表或元组。空列表、布尔值、重复项或越界序号会报错。每条目标边需有两个相邻面，端点关联的边长需大于零。可检查 `blockers`、`invalid_edge_count` 及前 10 个 `invalid_edges`。
- `width` 是局部 Blender 单位的偏移。修改器开启重叠限制，`min_incident_length` 是目标边及其端点关联边中的最短长度，只供评估。夹角、邻边和共用端点会影响最终宽度，也可缩短相邻锐边。请同时复查求值拓扑、目标高光和需保留的轮廓。

## 复测

在仓库根目录运行 `python -B -m unittest discover -s tests -p "test_edge_bevel.py"` 可复核离线参数。实机脚本仅接受工厂后台会话和已建好的专用空目录。将下例的 `empty-dir` 替换成该目录。

```shell
blender --background --factory-startup --disable-autoexec --offline-mode --threads 2 --python-exit-code 1 --python tests/blender_edge_bevel.py -- empty-dir
```

脚本用共享立方体比较原始、局部倒角和全边倒角，检查已有权重、非目标锐边、过期计划、写入中断及恢复冲突。它还在同一相机和光照下用 Cycles 分别渲染修改前、保留时和恢复后，输出三个 PNG 及 `receipt.json`。在 Blender 5.1.2 的这组样例中，宽度 0.2、两段倒角的三种几何分别为 6、10 和 54 个面。目标区域高光增强，两条受保护锐边的检查区域及轮廓透明度保持一致，恢复后全图像素与基线相同。
