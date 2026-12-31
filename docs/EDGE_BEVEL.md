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

## 在已有修改器栈之前倒角

已有修改器时先用 `bt.modifiers(uid=uid)` 核对顺序与活动项。要在输入网格上先处理选定的边，再由原栈生成最终几何，请显式指定 `stack_position="FIRST"`。省略该值时，选边预检仍会以 `EXISTING_MODIFIERS` 拒绝非空栈。全边倒角保持原来的栈尾行为。

```python
plan = data(bt.plan_bevel(uid=uid, edge_indices=[0], width=0.02,
                          stack_position="FIRST"))
if not plan["ready"]:
    raise RuntimeError(plan["blockers"])

print(plan["change"]["to_index"], plan["stack_size"], plan["render_warnings"])
preview = data(bt.model(plan=plan))
print(preview["downstream_count"], preview["before"], preview["after"])
```

例如原栈是阵列接细分，`edge_indices=[0]` 指定原网格第 0 条边。新修改器插入第 0 位，阵列的每份副本都会包含倒角，细分会进一步改变顶点和外观。不能单独指定某一份阵列副本上的求值边。原栈的身份、设置、相对顺序与活动项会受保护，修改器的数字索引会顺延一位。恢复冲突检查也覆盖原栈。对比最终形状请查看 `before` 与 `after` 的求值读数，并在保留期间按上例复查拓扑。

支持由本地配置驱动的阵列、镜像、细分曲面、实体化、倒角、加权法向、三角化、拆边和置换。已有倒角正在引用的权重名称会被避开。涉及外部对象或纹理、修改器动画、顶点父级、自适应细分和其他未支持修改器时停止。固定末尾、名称冲突等沿用常规建模检查。

若视口和渲染开关不同，或细分级别不一致，`render_warnings` 分别给出 `MODIFIER_VISIBILITY_MISMATCH` 或 `SUBDIVISION_LEVEL_MISMATCH`。仅在倒角之后有这类差异时预检仍可就绪。几何计数取当前视口依赖图，应另行核验最终渲染。

## 插入栈中间或末尾

`stack_position` 接受从 0 到原修改器数量的整数，表示**倒角之前保留多少个修改器**。0 与 `"FIRST"` 的位置相同，原栈长度表示追加。按原栈计数，包括禁用项。下例假定原栈由阵列和置换组成，插到两者之间。把位置改为 2 即可比较先置换再倒角的效果。

```python
plan = data(bt.plan_bevel(uid=uid, edge_indices=[0], width=0.02, stack_position=1))
if not plan["ready"]:
    raise RuntimeError(plan["blockers"])

print(plan["prefix"]["expected_weighted_edges"])
trial = data(bt.model(plan=plan))
print(trial["prefix"], trial["after"], trial["restored"])
```

整数位置的只读计划以 `prefix.copies` 预估选边被复制的份数，`expected_weighted_edges` 是预计有权重的边数。预检阶段 `verified` 为假。执行时如有前置修改器，工具会在当前场景临时链接只保留前置栈的对象副本。它用视口依赖图核对每份几何的顶点块、选边端点和所有二值权重，核验后释放临时对象。结果中的 `prefix.verified` 和 `prefix.weighted_edges` 表示核验结果和实际加权边数。传播不符、权重缺失或目标边退化会以 `PREFIX_MISMATCH` 中止。可用 `keep=True` 与 `restore_model` 进一步复查，冲突保护与上例一致。

| 倒角之前的配置 | 预检 |
|---|---|
| 固定份数的阵列，关闭合并 | 支持。合并或动态数量触发 `PREFIX_ARRAY` |
| 镜像，关闭合并及切割 | 支持。合并或切割触发 `PREFIX_MIRROR` |
| 无外部输入的置换、加权法向 | 支持 |
| 细分、实体化、已有倒角、三角化、拆边 | 启用时触发 `PREFIX_TOPOLOGY`，可考虑把这些修改器放在新倒角之后 |
| 视口和渲染开关不同 | 触发 `PREFIX_VISIBILITY_MISMATCH`。两端均关闭的项不计入选边复制 |

整个栈仍须通过静态依赖检查。若只想调整某份阵列或镜像副本，须先单独规划其几何。这里的选边会作用于所有对应副本。

## 范围与判断

- 要求对象模式与本地可编辑网格。局部倒角始终使用原始边，要求空栈或显式选择插入位置。链接或覆盖数据、网格或形态键动画、自定义法线、蒙皮属性层以及无法核验的属性会阻止操作。
- `edge_indices` 接受由 1 到 4096 个互不重复的非负整数构成的列表或元组。空列表、布尔值、重复项或越界序号会报错。每条目标边需有两个相邻面，端点关联的边长需大于零。可检查 `blockers`、`invalid_edge_count` 及前 10 个 `invalid_edges`。
- `width` 是局部 Blender 单位的偏移。修改器开启重叠限制，`min_incident_length` 是目标边及其端点关联边中的最短长度，只供评估。夹角、邻边和共用端点会影响最终宽度，也可缩短相邻锐边。请同时复查求值拓扑、目标高光和需保留的轮廓。

## 复测

在仓库根目录运行 `python -B -m unittest discover -s tests -p "test_edge_bevel.py"` 可复核离线参数。实机脚本仅接受工厂后台会话和已建好的专用空目录。将下例的 `empty-dir` 替换成该目录。

```shell
blender --background --factory-startup --disable-autoexec --offline-mode --threads 2 --python-exit-code 1 --python tests/blender_edge_bevel.py -- empty-dir
```

脚本用共享立方体比较原始、局部倒角和全边倒角，检查已有权重、非目标锐边、过期计划、写入中断及恢复冲突。它还在同一相机和光照下用 Cycles 分别渲染修改前、保留时和恢复后，输出三个 PNG 及 `receipt.json`。在 Blender 5.1.2 的这组样例中，宽度 0.2、两段倒角的三种几何分别为 6、10 和 54 个面。目标区域高光增强，两条受保护锐边的检查区域及轮廓透明度保持一致，恢复后全图像素与基线相同。

已有栈的独立实测请把命令里的脚本换成 `tests/blender_edge_bevel_stack.py`，并另选专用空目录。此样例在两份阵列与一级简单细分之前给原始立方体的一条边倒角，实际求值面数从 48 增至 72，三角面从 96 增至 144。两份阵列均出现目标高光，受保护锐边与轮廓没有像素差异。恢复后原活动项、修改器栈、共享引用、几何和全图像素都与基线一致。脚本还分别试写其余七种受支持的修改器，并在新倒角仍处于栈尾和已经移到栈首时模拟中断。

指定位置的实测脚本为 `tests/blender_bevel_position.py`。在两份阵列和沿法向置换的样例中，把倒角分别放在位置 1 与 2，输入的 24 条边中均有 2 条对应原始选边。最终都得到 24 个顶点、36 条边和 16 个面，几何指纹却不同。相同机位的两张 192 × 192 渲染图相差 8,897 个像素。恢复后的渲染与基线逐像素一致。另用关闭合并和切割的镜像复核，选边也正确传递至两份几何。
