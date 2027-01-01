# BlenderTools 查询、建模与恢复

[下载与第一次运行](../README.md) · [English](../docs/README_EN.md) · [GPL-3.0-or-later](../LICENSE)

## 离线发现与加载

在含本包的仓库根目录或解压 `runtime.zip` 后的父目录（可直接看到 `BlenderTools/__init__.py`）运行普通 Python。不需要安装 `bpy`。内部审计生成的运行包仅含代码。公开下载请使用包含许可、文档和示例的完整仓库 ZIP。

```python
import BlenderTools as bt
print(bt.catalog())             # 签名及 read_only 标记
print(bt.catalog("mesh"))       # 名称或说明包含指定文字
print(bt.help("objects"))       # 条件、字段、默认字段、枚举、示例
```

也可用 `python -B -X utf8 -m BlenderTools help mesh`。`catalog` 和 `help` 标明 `read_only`。帮助中 `batch=True` 的示例可以放入批量请求。示例中的对象 UID、动作 UID 和槽句柄需分别换成本次实查值。需要宿主的查询在普通 Python 中返回 `NO_HOST`，不会启动软件。`help` 标明 `offline=True` 的缓存包入口可直接在普通 Python 主线程运行。

在 Blender 中首次使用，先核准当前实例、工作文件与可信源码目录。若仓库根目录不在模块搜索路径，可在当前 Blender Python 会话临时加载。替换示例路径为含内层 `BlenderTools` 文件夹的**仓库根目录或解压目录**。已加载同名模块时先核对来源，升级后使用干净会话重新验证。

```python
from pathlib import Path
import sys

root = Path("/path/to/checkout").resolve(strict=True)
entry = root / "BlenderTools" / "__init__.py"
if not entry.is_file():
    raise FileNotFoundError(entry)
sys.path.insert(0, str(root))
try:
    import BlenderTools as bt
finally:
    sys.path.pop(0)
if not entry.samefile(bt.__file__):
    raise RuntimeError("已加载其他同名包")
result = bt.scene()
```

模块在当前进程缓存，示例不改启动文件。开发期间新加文件若已存在却无法导入，先核对包路径、已加载子模块和该目录的导入缓存。刷新查找器只能重新发现文件，已加载的源码应在干净会话复测。通过 Blender MCP 使用时先查已有专用摘要，需补查时再用 `execute_blender_code`。每次独立请求重新 `import BlenderTools as bt`，将字典赋给 `result`，多项结果用字典包装。

## 最短只读示例

先按上文加载并确认来源。在 Blender 主线程中，单查场景可直接使用 `bt.scene()`。下面的三项示例用工厂场景、对象模式和活动网格验证过。检查每个返回的 `ok` 后再读取 `data`。

```python
import BlenderTools as bt
scene = bt.scene()
objects = bt.objects()
mesh = bt.mesh()
```

通过 MCP 一次取回三项时可写成下面两行。批量结果带有索引、工具名和执行状态，按 `results` 逐条查看。没有活动网格时应先查对象，避免为查询改变选区。

```python
import BlenderTools as bt
result = bt.batch([{"tool": "scene"}, {"tool": "objects"}, {"tool": "mesh"}])
```

[实测与范围](../docs/PHASE_TEN_DELIVERY.md)同时比较了同一请求内的直接查询、分开发送与批量查询。运行包无需安装为扩展。

## 工作流与版本复核

全部 37 个只读预检都可离线查询[执行与恢复路径](../docs/MAINTENANCE_01.md)。30 个提供 `execute` 与 `restore`，另 7 个只出报告，两项均为 `None`。用 `bt.help("plan_weld")` 或 `python -B -X utf8 -m BlenderTools help plan_weld` 查看。旧版缺字段时应回查该版本的工作流。

`restore_from` 从执行返回的最外层定位凭据，`restore_arg` 是恢复工具的关键字参数。注意区分 `data.recovery`、`data.token`、`data.receipt` 和冲突时才可能提供的 `error.details.recovery`。先读 `recovery_notes` 及执行工具的帮助，确认目标、模式、影响范围、阻止原因和附加参数。拿到执行入口不代表计划就绪。禁止自动派发写入、重放超时请求或跨会话复用凭据。

## 兼容性审计

在 Blender 主线程运行 `bt.compatibility()`，当前场景需要有视图层。查询不切换模式，不启用插件，不执行操作符。可放在只读 `batch` 中。

```python
import BlenderTools as bt

reply = bt.compatibility()
if reply["ok"]:
    host = reply["data"]
    print(host["version"], host["build"], host["background"], host["mode"])
    print(host["rna"], host["unavailable"], host["context_blocked"])
    for op in host["operators"]:
        if op["missing"] or op["incompatible"] or op["dynamic"]:
            print(op["name"], op["missing"], op["incompatible"], op["dynamic"])
else:
    print(reply["error"])
```

- `reference_match` 仅比较版本号及构建哈希。当前拿 Blender 5.1.2 的已测构建作对照。其他版本需重新验证。
- `rna` 检查代表性字段是否存在及其类型。`operators` 核对注册、当前 `poll()` 和部分参数。`formats` 分别保留四格式的阻止原因与动态选项，GLTF、GLB 共用操作符。
- 缺失和类型不符应先定位构建差异。上下文受限时核准活动对象、模式及缓存归属。动态枚举与实际写入效果需在独立样例核查。相机活动时即使 `mode_set.poll()` 通过，进入编辑模式仍可能失败。

普通 Python 使用[审计命令](../tests/README.md#第十阶段兼容性审计)核对目录、签名、帮助、示例、读写边界和任务白名单。[实测记录](../docs/PHASE_TEN_COMPATIBILITY.md)区分声明核对、示例拒绝、实际读数和未运行项目。

### 只读模板与写入证据

普通 Python 在项目根目录执行 `python -B -X utf8 tools/run_coverage.py --requirements`，按入口名查看真实输入来源、验证场景和写入保护范围。该清单不连接 Blender。实际执行及证据复核见[专项运行器](../tests/README.md#第十阶段专项覆盖)和[实机结果](../docs/PHASE_TEN_COVERAGE.md)。

帮助示例中的数字标识、路径、清单、交接记录和凭据只用于说明参数形式。现场先从对应查询或上一步返回值取得依赖。检查预检的 `ready`、`blockers` 和业务状态，再决定是否执行。窗口作业、部分交付、恢复冲突及只读任务的收尾方式不同。

## 自动回归

`quality_regression` 在当前场景只读重跑三类质量检查。默认按资产、角色、动画顺序各查一次，均预期 `PASS`。静态资产可只选所需项目。需要构造样例、改动后还原、重开文件或启动独立窗口时，用[独立运行器](../tests/README.md#第九阶段自动回归)。

```python
import BlenderTools as bt

cases = [
    {"tool": "asset_check", "args": {"rules": {"max_triangles": 5000}}},
    {"tool": "rig_check", "expect": "FAIL", "violations": {"weights": 2}},
    {"tool": "animation_check", "expect": "EMPTY"},
]
reply = bt.quality_regression(cases=cases)
if reply["ok"]:
    print(reply["data"]["status"], reply["data"]["mismatches"])
else:
    print(reply["error"])
```

此例用于带两条权重违规且无动画的负样例。每次传 1 至 32 项，`args` 沿用原检查参数。显式指定的规则组按全范围违规条数精确比较，未列出的组仍参与原检查的总体结论。分页只限制原检查明细。用 `bt.help("rig_check")["rule_groups"]` 等查询组名。

- `MATCH` 表示每项都符合预期，包括预期的 `FAIL` 或 `EMPTY`。`MISMATCH` 仍返回全部项目，`mismatches` 和 `index` 从零起算。可按 `items` 中的实际结论、违规计数、`differing_groups` 和报告摘要定位，再单查原工具读取明细。
- 参数在首项读取前统一预检。执行中对象缺失等错误会中止本次调用，查看 `error.code` 及 `error.details.case_index`。不要把查询失败计为负样例命中。
- 如需在用例之间取消并保留已完成结果，将每项拆成一步，按[异步只读任务](#异步只读任务)推进、核查和释放。一次组合查询只算一个任务步骤。

```python
steps = [{"tool": "quality_regression", "args": {"cases": [case]}} for case in cases]
started = bt.start_task(run_id="quality_suite_1", steps=steps, deadline_seconds=30)
```

## 动画质量与交换约束检查

`animation_check` 按当前场景起止帧，检查动作归属、实际绑定槽、F-Curve、NLA 和指定交换方案的时间风险。默认 FBX，支持 GLTF、GLB、USD。仅读取 Blender 中的配置和原始曲线，不切帧、不创建通道、不调用导出器。可通过 `python -B -X utf8 -m BlenderTools help animation_check` 离线查看 39 条规则。

```python
import BlenderTools as bt

step = {"tool": "animation_check", "args": {
    "format": "FBX", "sample_step": 0.5, "receiver_fps": 48,
    "rules": {"min_sample_hz": 30, "max_samples": 8000,
              "max_receiver_collisions": 0, "max_receiver_off_grid": 0},
    "limit": 10, "sample_limit": 5,
}}
reply = bt.call(step["tool"], **step["args"])
if reply["ok"]:
    report = reply["data"]
    print(report["status"], report["failures"], report["blockers"])
    for row in report["items"]:
        print(row["owner"]["name"], row["slot"], row["mapping"], row["reason"], row["examples"])
else:
    print(reply["error"]["code"])
```

默认扫描场景内对象及其数据、形态键 ID。传对象 `uid` 可限定范围，`owner` 可选 OBJECT、DATA、SHAPE_KEYS。共享数据按实际 ID 去重。每个活动动作或 NLA 动作条带各占一行，同一槽被不同条带引用时曲线和键按引用分别统计。动作、槽、共享槽按范围内唯一身份计数。没有引用的动作和槽不主动展开，可另查 `actions`、`action_slots`、`action_bindings`。

`rules` 用扁平字典覆盖默认值。`None` 关闭该项，至少保留一项。数量阈值为非负整数，最低采样频率为正数，达到边界即通过。括号内为默认阈值，其余按需启用。

| 组 | 规则 |
|---|---|
| ownership | `min_bindings`（1）、`max_actions`、`max_multi_slot_actions`、`max_shared_slots`（多个归属 ID 引用同一动作槽）、`max_unassigned`（0）、`max_slot_mismatch`（0，槽目标类型和归属 ID 类型不符）、`max_empty_slots`（0）、`max_drivers`、`max_tweak`（0）。 |
| curves | `min_curves`（1）、`max_curves`、`max_keys`、`max_invalid_curves`（0，结合有效标志、路径解析及分量范围）、`max_empty_curves`（0）、`max_muted_curves`、`max_modified_curves`、`max_sampled_curves`、`max_unordered_keys`（0，键时刻非递增）、`max_nonlinear_keys`（非 LINEAR 插值标记）。 |
| nla | `max_strips`、`max_disabled`、`max_reverse`、`max_scaled`、`max_repeated`（repeat 不为 1）、`max_animated_influence`、`max_unknown_mapping`（0）、`max_complex_owners`（0，含复杂或无动作条带等）。 |
| sampling | `min_in_range`（1，范围内映射次数）、`max_off_grid`（0，导出网格外）、`max_outside`（场景区间外）、`max_unreached_keys`（条带裁切或未到达的动作键）、`max_receiver_off_grid`（接收非整数帧）、`max_receiver_collisions`（同一绑定同一曲线取整后冲突）。 |
| exchange | `max_format_blockers`（0，包含导出入口、选项、上下文及场景重映射问题）、`min_sample_hz`、`max_samples`、`max_end_off_grid`（0，未落到末帧）、`max_receiver_grid_risk`、`max_frame_precision_risk`。后三项取 0 或 1。 |

- `sample_step` 按场景帧计，FBX 支持 0.01 至 100，其他格式为 1 至 120 的整数，当前 USD 方案仅支持 1。可成对指定 `axis_forward` 与 `axis_up`。检查已注册入口及其选项，完整导出范围、部件及材质另查 `plan_export`。
- 普通顶层条带按缩放、重复和反向反算，内部循环接点归下一周期。按键在场景中的每一次出现计数。关闭的条带、静音或无效曲线以及无法反算的键计入 `skipped_keys`。不展开采样点、驱动器或曲线修改器生成的运动，不推断最终混合。嵌套、动画时间、微调和场景重映射不会被当成普通线性时间。
- 接收时钟默认沿用源有效帧率，也可按 `receiver_fps=30, receiver_fps_base=1.001` 指定。以场景起点为零，偏离整数超过 1e-5 接收帧计为非整数。按最近帧、半帧向上估算冲突，每次额外命中计一次。样本含场景帧及 `conflicts_with_scene_frame`。接收网格风险复用片段校时的帧范围与键距保护，源端精度风险按帧绝对值与单精度步长估算。接收软件可能保留子帧。
- `offset`、`limit` 控制绑定分页，`sample_limit`（1 至 100）限制每个绑定的曲线、关联对象和风险示例。每次重算全范围。合页先比较 `report_digest`，摘要包含样本外的原始关键帧与手柄，未覆盖全部驱动及修改器参数。大量重复可能耗时，可按对象缩小范围。
- 无 UID 且无动画归属时，若交换约束通过则为 `EMPTY`。指定对象无动画会检查最低数量。`bt.batch([step])` 或 `bt.start_task(run_id=..., steps=[step])` 的执行成功允许检查返回 `FAIL`。无效参数预检拒绝，找不到对象属执行错误。见[实机对照](../docs/PHASE_NINE_ANIMATION_CHECK.md)。

## 角色质量检查

`bt.rig_check()` 在当前场景读取全部原始网格和静止骨架，包括隐藏对象。默认要求每个网格恰有一个骨架修改器。混合场景请指定角色网格对象的 `uid`，会同时检查场景内的修改器目标骨架，多个修改器指向同一骨架时层级只查一次。传骨架对象 UID 只检查该骨架，不反查网格。建议在对象模式运行。用 `python -B -X utf8 -m BlenderTools help rig_check` 查看 21 条规则的分组与默认值。

```python
import BlenderTools as bt

step = {"tool": "rig_check", "args": {
    "rules": {"unit_system": "METRIC", "unit_scale": 0.01, "root_name": "Root",
              "max_depth": 64, "max_viewport_disabled": 0, "max_render_disabled": 0},
    "max_influences": 4, "tolerance": 1e-5, "sample_limit": 5,
}}
reply = bt.call(step["tool"], **step["args"])
if not reply["ok"]:
    print(reply["error"]["code"])
else:
    report = reply["data"]
    print(report["status"], report["units"], report["violations"])
    for row in report["items"]:
        print(row["object"]["name"], row["passed"], row["failures"])
        for binding in row.get("bindings", []):
            weights = binding["weights"]
            if weights is not None:
                print(binding["name"], weights["failures"], weights["issues"])
```

`rules` 为扁平字典，按键覆盖，`None` 停用，至少启用一项。数量规则为非负整数，等于上下限合格。下表括号内是默认阈值，其余需显式开启。示例中的单位与根名由目标项目决定。

| 组 | 判定 |
|---|---|
| units | 每个场景只判一次。`unit_system` 精确匹配 METRIC、IMPERIAL 或 NONE。`unit_scale` 期望正数，对照 `scale_length`，绝对容差 `scale_tolerance` 默认 1e-6。不换算物理尺寸。 |
| hierarchy | `min_roots`（1）、`max_roots`（1）、`root_name`（要求唯一且同名）、`min_deform_bones`（1）、`max_bones`、`max_depth`。根深度为 0，辅助骨也计入总骨数与深度。 |
| binding | `min_vertices`（1）、`min_bindings`（1）、`max_bindings`（1）、`max_unavailable`（0，缺失或无效目标）、`max_external`（0，目标在场景外）、`max_viewport_disabled`、`max_render_disabled`、`max_groups_disabled`（0）、`max_missing_masks`（0，仅检查存有名称但组不存在的遮罩）。父级不算修改器。 |
| weights | 逐修改器限制 `max_unbound`（0）、`max_sum_anomalies`（0）、`max_over_limit`（0）三类问题顶点数。`max_unmatched_groups` 限制无同名骨的组数，可能包含遮罩或空组。 |

- `max_influences` 限制单点影响数，默认 4。`tolerance` 是权重和相对 1 的绝对容差，默认 1e-5，范围 [0,1)。仅同名变形骨的正权重参与，含锁定组。未绑定点不计和异常。和异常与超限可重叠，`metrics.affected` 为三类顶点的并集大小。
- 权重使用原始存储值。即使视口、渲染或顶点组开关关闭，仍按可读目标分别检查。无目标时 `weights=None`，不生成虚假的零计数。层级限当前场景，场景外可读目标仍可用于权重分类。用 `weights(uid=..., modifier=..., issue="ANY")` 查看更多原始点号。
- `items` 以对象名、UID 排序，`offset` 和 `limit` 控制对象分页。`sample_limit`（1 至 100）限制根名、各对象的修改器列表及每类点号。即使截断也检查全范围。网格行的 `failures` 是绑定规则，`weight_violations` 汇总各修改器的权重违规条数，明细见 `bindings[i].weights.failures`。报告摘要含配置、骨骼父子关系、组名、锁、原始权重及各绑定读数。每页重新扫描，合并前核对摘要。
- 通过 `bt.batch([step])` 或 `bt.start_task(run_id=..., steps=[step])` 调用。查任务状态后再读每个检查的 `status`。任何单位或对象违规都返回 `FAIL`，仅单位违规时 `failed_objects` 为 0。无适用对象规则且无单位违规时为 `EMPTY`，场景单位是否通过另见 `units.passed`。没有执行对应规则的 `passed` 为 null。缺 UID、模式冲突等返回执行错误。详见[实机验收](../docs/PHASE_NINE_RIG_CHECK.md)。

## 游戏资产质量检查

`bt.asset_check()` 在对象模式检查当前场景的原始网格，包括隐藏对象和当前视图层外的对象。传 `uid` 时只检查该对象。共享使用者始终在全文件统计。查询无需选中或激活目标，不创建 UV 或材质，不修复资产。可用 `python -B -X utf8 -m BlenderTools help asset_check` 离线查看分组及默认值。

```python
import BlenderTools as bt

rules = {"max_triangles": 5000, "max_slots": 4, "max_outside_loops": 0,
         "max_mesh_objects": 1, "max_material_objects": None}
step = {"tool": "asset_check", "args": {"rules": rules, "uv_layer": "GameUV", "limit": 10}}
reply = bt.call(step["tool"], **step["args"])
if not reply["ok"]:
    print(reply["error"]["code"])
else:
    report = reply["data"]
    print(report["status"], report["failed_objects"], report["violations"])
    for row in report["items"]:
        if not row["passed"]:
            print(row["object"]["uid"], row["failures"])
```

`rules` 是扁平字典。省略的键沿用默认值，显式 `None` 停用对应规则。阈值是 0 到 2⁵³−1 的整数，等于上下限时合格。至少保留一项无需 UV 层即可判断的规则。以下按单对象计数，括号内为默认值。未列默认值的规则只报告读数，需显式设置阈值。

| 类别 | 规则和读数 |
|---|---|
| 几何 | `min_faces`（1）、`max_vertices`、`max_triangles`、`max_ngons`（超过四角的面）、`max_isolated_vertices`（0）、`max_wire_edges`（0）、`max_degenerate_faces`（0）、`max_non_manifold_edges`（含开放边界）。三角形取原网格实际三角化数量。 |
| UV | `max_missing_uv`（0，缺层计 1）、`max_uv_layers`、`max_nonfinite_loops`（0）、`max_zero_area_faces`（0）、`max_outside_loops`（严格超出 [0,1] 的有限面角）。默认检查活动层，可按名称指定。缺层时后三项读数为 null，启用的对应规则进入 `skipped`。 |
| 材质 | `max_slots`、`max_empty_slots`（0，含未分配面的空槽）、`max_unassigned_faces`（0，槽号无效或实际槽为空的面）。同一面可能同时触发空槽和未分配两条规则。 |
| 共享 | `max_mesh_objects` 按共享该网格的不同对象计。`max_material_objects` 取各有效材质对应对象数的最大值，无材质为 0。包括自身和场景外对象，同一对象重复引用只计一次。被对象槽覆盖的底层材质不计为有效使用。 |

- `epsilon` 默认 1e-6。退化面积阈值为其平方，几何按对象局部单位，UV 按 UV 单位。详细序号按对象 UID 调 `topology`、`uv`、`material_slots` 或按材质 UID 调 `material_users`。
- `status` 为全范围的 `PASS`、`FAIL` 或 `EMPTY`。无网格时 `passed=None`。零面的网格仍接受检查。每条违规含组名、规则、实测值、阈值。`violations` 按触发的对象和规则组合计数。
- 按对象名、UID 排序。每次查询重读全范围，按 `offset`、`limit`（1 至 100）返回明细。续页看 `next_offset`，合并前比较 `report_digest`。摘要覆盖配置、整份报告、槽位引用和各槽分配面数。坐标、贴图或着色内容的变化未必改变报告。
- `bt.batch([step])` 和 `bt.start_task(run_id=..., steps=[step])` 均可用。任务 `SUCCEEDED` 后仍要逐项核对 `task_result` 中的 `items[i]["data"]["status"]`。资产违规不会中断后续步骤。大场景可按 UID 拆成多步以便取消，单次场景检查不按页让出主循环。见[实机对照](../docs/PHASE_NINE_ASSETS.md)。

## 异步只读任务

在同一个 Blender 进程、同一包实例的主线程中提交。调用前自定本次唯一的 `run_id`，例如用 `uuid`，连接中断后可直接按此标识核查。窗口定时器每轮最多执行一项，后台按需单步推进。不要在窗口中循环等待状态。

```python
import uuid
import BlenderTools as bt

run_id = uuid.uuid4().hex
steps = [
    {"tool": "scene", "args": {"fields": ["scene", "mode", "frame"]}},
    {"tool": "objects", "args": {"limit": 10}},
    {"tool": "simulation_caches", "args": {"limit": 10}},
]
submitted = bt.start_task(run_id=run_id, steps=steps, deadline_seconds=60)
```

后续请求可分开执行。后台若希望连续推进，由调用者在各次单步调用之间决定是否继续。窗口中请让出主循环。

```python
def poll(run_id):
    reply = bt.task_status(run_id=run_id)
    if not reply["ok"]:
        return reply
    state = reply["data"]
    if state["terminal"]:
        return bt.task_result(run_id=run_id, offset=0, limit=5)
    if state["dispatch"] == "MANUAL":
        return bt.advance_task(run_id=run_id)
    return reply
```

| 入口 | 约定 |
|---|---|
| `start_task` | 查看 `bt.help("start_task")["allowed_steps"]`。1 至 32 步，参数总计最多 64 KiB。拒绝写入、任意代码和嵌套任务。相同标识、参数和预算返回原有状态，修改请求报 `TASK_ID_CONFLICT`。 |
| `task_status` | 只读。看 `state`、`terminal`、`completed`、`total`、`progress`、`elapsed`、`error`、从零开始的 `failed_index`。调用 `ok` 仅表示成功取得回执。 |
| `advance_task` | 后台一步，窗口自动调度时返回 `AUTO_TASK`。每步前后核对文件、窗口、场景、视图层、帧、模式、活动对象和选区。运行期间重开文件会失效。 |
| `cancel_task` | 步骤之间停止后续查询。终态不变，已完成部分仍可读。不能中断原生渲染、烘焙或当前正在阻塞的宿主调用。 |
| `task_result` | 校验历史摘要，分页返回完成项。`complete` 要求全部成功。默认不重新执行。显式 `recheck=True` 在同一上下文同步重读本页，`matches` 只比较本页请求字段，未重读或空页为 null。 |
| `release_task` | 检查并保存所需结果后释放终态记录。该标识在当前模块仍不可复用。 |

- `deadline_seconds` 从任务登记开始，包含步骤间等待，最长 3600 秒。后台未推进时 `deadline_reached=True`，再次推进或取消会结算超时。接口 `timeout` 仅约束当次调用，在推进中触发也会停止任务。连接超时后先查状态。
- 一个模块最多一个活动任务、32 份未释放记录，每任务累计结果上限 1 MiB。保存的数据来自不同时间，不保证整个场景在所有步骤间不变。仅状态与结果可以加入只读 `batch`，其他四项改变任务记录，不写场景或文件。
- 运行标识限 1 至 64 位 ASCII 字母、数字、短横线、下划线。进程退出或模块被重新加载后无法用原标识恢复。见[状态与实机对照](../docs/PHASE_NINE_TASKS.md)。

## 查询

各短入口与 `bt.call("工具名", **参数)` 共用签名和预检。成功时读取 `reply["data"]`，失败时检查 `reply["error"]["code"]` 和 `message`。输入使用关键字。完整字段清单以 `bt.help` 为准。所有 `read_only=False` 入口都可能写入，请单独调用，先看对应预检和恢复说明。

```python
result = bt.scene(fields=["layer", "mode", "active", "selected", "frame", "fps_effective"])
```

**场景**　文件、场景、当前视图层的对象数分别为 `file_objects`、`scene_objects`、`layer_objects`。`types` 按场景计数。活动对象可为 `None`，与选区分开。请求 `selected` 自动带总数和截断标记，继续读取用 `objects(selected=True)`。帧率为 `fps / fps_base`，另报子帧、单位及长度比例。`file_id` 是文件路径字符串的 SHA-256，未保存时为 `None`，无法区分同路径的不同内容。

```python
page = bt.call("objects", scope="SCENE", type="MESH", limit=5,
               fields=["name", "uid", "data_uid", "in_view_layer", "collections"])
if page["ok"]:
    offset = page["data"]["next_offset"]
    if offset is not None:
        page = bt.objects(scope="SCENE", type="MESH", offset=offset, limit=5,
                          fields=["name", "uid", "data_uid", "in_view_layer", "collections"])
result = page
```

**对象**　默认 `VIEW_LAYER`，也可查 `SCENE`。按名称和会话 UID 排序，按对象去重。`name` 忽略大小写匹配子串，`type` 用完整大写枚举，`collection` 精确匹配当前场景的直接所属集合。跨库同名集合报歧义。`selected` 和 `visible` 接收布尔值。层外对象的选中、可见、`hide_get` 为 `None`，不会命中布尔过滤。全局 `hide_viewport` 另列。请求 `collections` 时最多列全文件 10 个直接集合并附总数和截断标记。

分页从 `offset=0` 开始，`limit` 默认 20，范围 1 至 100。`total` 为全部命中数，`items` 是本页，`truncated` 表示后面还有结果，末页 `next_offset=None`。各页独立读当前状态，重命名或增删对象后应从头查询。限制页长只控制返回，统计与排序仍需遍历命中对象。

```python
result = bt.mesh()  # 不传标识时读取当前活动对象
```

## 形态键、相对关系与驱动

`shape_keys` 与 `shape_drivers` 都以原始网格对象为入口。用 `uid` 或 `name` 定位对象，`key` 精确匹配形态键名。未指定 `key` 时，无形态键的网格返回空页。两项查询都支持 `offset`、`limit` 和 `fields`，不创建 Key、动画数据或驱动。

```python
import BlenderTools as bt

def inspect_shape(uid, key):
    return bt.batch([
        {"tool": "shape_keys", "args": {
            "uid": uid, "key": key, "limit": 5,
            "fields": ["name", "relative_key", "chain", "dependents", "status", "value",
                       "evaluated_value", "vertex_group", "mask_exists", "lock_shape",
                       "delta_reference", "changed_count", "max_delta", "samples"]}},
        {"tool": "shape_drivers", "args": {"uid": uid, "key": key, "limit": 5}},
    ])
```

- `key_uid` 是共享的 Key 数据块身份。`basis`、`active_key`、`show_only_shape_key` 与当前检查的键分开记录。`chain` 从直接父键排到基形，`dependents` 只列直接子键。链异常看 `invalid_total` 和行内 `status`。绝对键不推断相对关系，另查 `eval_time`、`frame` 和 `interpolation`。
- `changed_count`、`max_delta` 和 `samples` 按存储坐标与直接父键的局部差值计算，绝对键相对基形。单位 BU。`value` 是原始 RNA 当前读数，也可能已经受到驱动影响。`evaluated_value` 显式读取当前视图层求值后的滑块。最终顶点位移还受遮罩、其他形态键和修改器影响。
- `INCOMING` 记录 Key 自身的驱动，`OUTGOING` 记录其他数据块的驱动变量直接引用该 Key。全量计数含静音、无效和不能归到单键的路径，按曲线去重。指定 `key` 时筛选相关读写路径。`variables` 可查目标 ID、数据路径、骨名和变换空间，`missing_targets` 检查缺失 ID 或骨。仅显式请求 `expression` 时返回表达式文本。查询不会执行表达式或任意属性路径，也不追踪间接引用。
- `animation` 独立报告当前动作、绑定槽的曲线以及 NLA 轨道和条带。`limit` 同时限制嵌套样例，完整数量另列。驱动列表为空仍需检查动画和外部依赖。

## 局部形态键编辑

```python
import BlenderTools as bt

def offset_detail(uid, key, vertices):
    return bt.plan_shape_edit(uid=uid, key=key, indices=vertices, delta=[0, 0, 0.1], limit=5)
```

对象模式下给一个相对叶键的指定点增加局部 XYZ 偏移。`indices` 为 1 至 10000 个互异的原始网格点号。按单精度写入的结果判断变化。`changes` 列出有限的前后坐标和 `mask_weight`，`changed_count` 统计实际变化的点。增量不预乘滑块或遮罩，`zero_mask_count` 统计有存储变化的零遮罩点。

仅支持无修改器或单一线性骨架修改器。保护基形、绝对键、锁定键、仍有相对子键的键、失效关系、缺失的目标遮罩及固定显示状态。网格或 Key 带动画数据、Key 被外部引用时禁止执行。`BLOCKED` 查看 `blockers` 及 `drivers`，`NO_CHANGE` 不生成副本。

仅将 `ready=True` 的完整 `data` 交给[写入与恢复流程](#显式写入与恢复)。`model` 在独立 Mesh 和 Key 上变更，原件留给其他使用者。核对 `key_uid`、`copy_key_uid`、`attributes_verified`、`before` 和 `after` 中的 `world_samples`、`control_id`。仅改零遮罩点时 `geometry_changed` 可为假。恢复前保留原件和副本，检查引用、形态数据、遮罩、姿势及实际求值。见[实机对照](../docs/PHASE_THREE_SHAPE.md)。

## 骨架绑定与蒙皮权重

先用 `objects(type="MESH")` 确认网格对象 UID，再用 `bindings` 定位实际的骨架修改器。父子关系、数据共享和修改器目标各自报告。`bindings` 返回完整栈内的 `index`，`total` 仅计 ARMATURE 修改器。`available` 表示可读取目标的静止骨。核对 `show_viewport`、`use_vertex_groups`、`use_bone_envelopes`、`vertex_group`、`pose_position` 后再判断需要验证的效果。

```python
import BlenderTools as bt

def inspect_skin(uid, modifier, armature_uid):
    binding = dict(uid=uid, modifier=modifier, armature_uid=armature_uid)
    return bt.batch([
        {"tool": "weight_groups", "args": dict(binding, kind="UNMATCHED", limit=8)},
        {"tool": "weight_groups", "args": dict(binding, locked=True, limit=8)},
        {"tool": "weights", "args": dict(binding, issue="ANY", max_influences=4,
            tolerance=1e-5, limit=8, fields=["index", "issues", "influences",
                                          "weight_sum", "locked_sum", "entries", "preview"])},
    ])
```

`uid` 始终指网格对象，`armature_uid` 指修改器的目标骨架对象。可用 `bt.bindings(uid=uid)` 的 `items` 查 `name` 和 `object.uid`。只有一个候选时可以省略后两项。禁用的修改器也算候选。同一骨架被引用多次时须提供精确修改器名。没有修改器时 `bindings` 返回空页，两个权重入口返回 `NO_BINDING`。修改器没有目标时先核对 `status`。

- `weight_groups` 按组序号分页。`kind` 分为 `DEFORM` 同名变形骨、`AUXILIARY` 同名非变形骨和 `UNMATCHED` 无同名骨。无对应骨的组可能用于形态键、修改器遮罩或其他用途，`mask` 单列是否为当前修改器的遮罩组。`locked=True` 可筛选全部锁定组。`assignments` 包含显式零权重，`positive` 只计正值，`vertices` 为正权重点号样本。
- `weights` 按原始顶点号分页。`weight_sum` 和 `influences` 只计严格大于 0 的变形骨权重，`locked_sum` 只计其中的锁定部分。`entries` 列出原始条目，包括显式零值和非变形组。`max_influences` 默认 4，可按项目调整。`tolerance` 是相对目标值 1 的绝对容差，范围为 [0, 1)。
- `issue` 省略时返回全部点。`UNBOUND` 表示没有正变形权重，`SUM` 表示已绑定且权重和偏差大于容差，`OVER_LIMIT` 表示影响数超过上限。`ANY` 取上述三类并集。另可用 `LOCKED`、`UNMATCHED`、`AUXILIARY` 筛选具有对应正权重的点。顶层 `unbound`、`sum_anomalies`、`over_limit` 始终按全网格统计，`affected` 为并集大小。`total` 和 `next_offset` 用于当前筛选分页。
- 在 `fields` 中加入 `preview` 可试算单点归一化。保留锁定权重，将剩余额度按原比例分配给已有的未锁定正变形权重，并核对单精度结果。已满足条件为 `NO_CHANGE`，可调整为 `READY`。无法满足锁定、影响上限或精度要求时为 `BLOCKED`，详见 `blockers`。不会为未绑定点猜测骨骼。`changes`、`entries`、证据索引和每页行数各受 `limit` 限制，统计与试算使用完整数据。

三个入口只读，支持对象、姿势或权重绘制上下文的原始网格，不切换模式。预览没有写入凭据，不能交给 `model`。权重诊断始终检查存储的组权重，禁用、包络、遮罩、前置修改器等不会改变统计。实际形变须另查依赖图。[多骨混合与锁定组验收](../docs/PHASE_THREE_SKIN.md)。

## 精确权重编辑与归一化

先用 `bindings` 核对网格对象、修改器与骨架对象的身份，用 `weights` 查原始点号、组名、锁和现有记录。以下两个函数仅做预检，各自返回一份独立计划。

```python
import BlenderTools as bt

def exact(uid, modifier, armature_uid, vertex, group, weight):
    return bt.plan_weight_edit(uid=uid, modifier=modifier, armature_uid=armature_uid,
                               indices=[vertex], operation="SET", values={group: weight})

def normalize(uid, modifier, armature_uid, vertices):
    return bt.plan_weight_edit(uid=uid, modifier=modifier, armature_uid=armature_uid,
                               indices=vertices, operation="NORMALIZE", max_influences=4)
```

- `indices` 需要 1 至 10000 个互异的零基原始点号。`SET` 向每个点写入同一份组名到绝对权重的映射，允许一次指定多个组。值在 0 到 1 之间，预检显示实际可写的单精度值。仅修改已存在的变形组记录，可写显式零，禁止新增记录、触碰锁定组或使顶点失去全部变形影响。其余组保持原值，总和可能偏离 1。
- `NORMALIZE` 不传 `values`。保留锁定项，按比例分配剩余额度。默认和容差 `1e-5`，默认正影响上限 4。未绑定、超限、无可调项且和异常、剩余额度不足或舍入后无法满足要求都会阻止整批。锁定组的存储值不变时，实际混合比例仍可能改变。
- 对象模式，当前层内仅有一个线性骨架修改器的目标网格，骨架显示姿势。禁用视口、包络、保体积、分段变形骨、其他修改器、绝对形态键和网格或形态键动画均不支持。保护修改器遮罩和每个形态键的 `vertex_group`，包括静音和零滑块。`shape_mask_hits` 报告冲突。`limit` 限制样例，未返回的变化同样参与检查。
- `BLOCKED` 查 `blockers`、`blocked_groups` 和 `blocked_vertices`。`NO_CHANGE` 不生成可执行操作。仅当 `ok` 和 `data.ready` 成立时，核对 `samples`、`changes`、`changed_count`（点数）和 `change_total`（记录数），再按下文的[写入与恢复流程](#显式写入与恢复)传完整 `data`。先后执行两次需重新预检。
- `model` 仅将目标切换到独立网格和形态键。`attributes_verified` 表示副本已按完整预期核对。`before` 和 `after` 含变更点的 `world_samples`、其他全部点的 `control_id` 和全网格 `geometry_id`。`geometry_changed` 为假时也可能已经写入权重。恢复时须保留原件及副本，检查两侧引用、组锁、形态键、骨架姿势及求值。出现冲突先查外部改动。见[实机对照](../docs/PHASE_THREE_WEIGHT_EDIT.md)。

## 动作绑定与动画检查

先核准场景、帧和活动对象。以下调用只读，不切换帧，不创建 AnimData、槽、通道包、曲线或键。对象身份可用 `name`、`uid` 指定，不填时取当前活动对象。`owner` 选择 `OBJECT`、`DATA` 或 `SHAPE_KEYS`。骨骼姿势通常在骨架对象上，形态键动画归属于 Key。两个共享网格的对象可能指向同一个 Key。

```python
import BlenderTools as bt

def read(reply):
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    return reply["data"]

info = read(bt.animation(owner="OBJECT"))
print(info["owner"], info["slot_status"], info["frame"], info["subframe"])
print(read(bt.actions(limit=5)))
print(read(bt.nla_tracks(uid=info["object"]["uid"])))
print(read(bt.nla_strips(uid=info["object"]["uid"], limit=5)))
if info["slot_status"] == "BOUND":
    aid = info["action"]["uid"]
    selector = dict(action_uid=aid, slot_handle=info["slot"]["handle"])
    print(read(bt.action_slots(action_uid=aid)))
    print(read(bt.action_bindings(**selector)))
    curves = read(bt.fcurves(**selector, frames=[2.25, 2.5, 4], limit=5))
    if curves["items"]:
        row = curves["items"][0]
        print(row["data_path"], row["array_index"], row["samples"])
        identity = {k: row[k] for k in ("data_path", "array_index", "layer_index", "strip_index")}
        print(read(bt.keyframes(**selector, **identity, limit=5)))
```

| 入口 | 判断方法 |
|---|---|
| `animation` | `NO_OWNER` 表示缺少对应数据块，`NO_ANIMATION` 表示未建动画数据，`NO_ACTION` 表示无当前动作，仍可能有 NLA 和驱动。`UNASSIGNED` 表示动作未绑定槽，`BOUND` 才有当前槽。`curve_total` 只计当前槽。`drivers` 为限量的直接驱动摘要。 |
| `actions` | 当前文件内按动作名及 UID 排序，可含未使用的动作。这里的 `uid` 是动作 UID。`users` 为宿主计数，`owner_total` 是直接引用的动画 ID 数，`binding_total` 是绑定次数。`frame_range` 与 `curve_frame_range` 分别看动作使用区间和曲线区间。 |
| `action_slots`、`action_bindings` | 前者含空槽，`index` 为存储顺序，`handle` 仅在当前动作内有效。后者按 `ACTIVE` 和 `NLA` 每次直接引用列一行，含静音条带，不计动作约束或微调暂存。界面活动槽、历史标识和用户数都不足以确定当前绑定。 |
| `fcurves`、`keyframes` | 按动作、槽、层、条带、RNA 路径及数组分量定位。跨槽同路径可以多条，查键须给出槽、完整路径和数组分量。跨层或条带不唯一会返回 `AMBIGUOUS_FCURVE`。键坐标、左右手柄及插值与采样点分列。`frames` 接受 1 至 100 个有限动作帧，按传入顺序采样，可含小数和重复。 |
| `nla_tracks`、`nla_strips` | `track_index` 从零开始，`path` 按嵌套层级列出条带序号。顶层动作来自 AnimData，行内动作和槽属于条带。分开看场景区间、动作区间、缩放、重复、反向、混合、静音、独奏和动画时间。`fields=["fcurves"]` 预览条带控制曲线，动作曲线另查。 |

`limit` 为 1 至 100，分页按 `next_offset` 继续。换文件、重开、撤销或调整顺序后重新定位。形态键驱动的直接输入与读取者另见 `shape_drivers`。八项入口均支持 `fields`、`bt.help`、`bt.call` 与 `bt.batch`。

**对照求值**　`fcurves` 的 `time_basis="ACTION"` 表示直接采样曲线。条带的 `influence`、`strip_time` 是原始字段，不能单独推出当前贡献。需要最终姿势时，在已核准的当前场景帧调用 `bt.pose_bones(uid=rig_uid, bone="Root", space="WORLD", fields=["evaluated_basis", "matrix", "head", "tail"])`。`evaluated_basis` 保持通道基矩阵的含义，`matrix`、`head`、`tail` 按指定空间读取约束后的结果。见[多槽与条带对照](../docs/PHASE_FOUR_ANIMATION.md)。

## 关键帧区间复制与移动

`plan_keyframe_edit` 只读预检同一对象、同一活动动作槽内的已有变换通道。`uid` 是场景对象 UID，`action_uid` 是当前绑定的动作 UID，`slot_handle` 取实际绑定槽。`channels` 传 1 至 100 个精确的 RNA 路径与数组分量。可从 `fcurves` 返回的行取值。同一通道不可重复，任一通道受阻就不执行整批。

下面在已核准的活动骨架上预检根骨 Z 欧拉旋转，将动作区间 [2, 2.5] 移到 [2.25, 2.75]。示例本身不会执行写入。骨名、路径和时间须按实查替换。

```python
import BlenderTools as bt

binding = bt.animation()
if binding["ok"] and binding["data"]["slot_status"] == "BOUND":
    info = binding["data"]
    request = bt.plan_keyframe_edit(
        uid=info["object"]["uid"], action_uid=info["action"]["uid"],
        slot_handle=info["slot"]["handle"], operation="MOVE",
        channels=[{"data_path": 'pose.bones["Root"].rotation_euler', "array_index": 2}],
        start=2, end=2.5, destination=2.25, include_start=True, include_end=True, limit=5,
    )
    print(request)
```

| 预检结果 | 判定方法 |
|---|---|
| `status` | `READY` 才可执行。零平移或所有通道都没选中键时为 `NO_CHANGE`。`BLOCKED` 查看 `blockers` 和各通道冲突。无当前动作、错槽、缺曲线等身份错误直接看 `error.code`。 |
| `channels` | `source_total` 是选中键数，`changes` 预览原帧与新帧。`relation` 区分相同、相邻、重叠、分离。`limit` 限制每条曲线的样例及骨端等回传，所有键均参与判定。 |
| `conflicts` | `EXACT` 同帧、`NEAR` 近碰撞、`OCCUPIED` 区间内有其他保留键。`endpoint` 标记占用键在目标端点，`target_endpoint` 标记候选键在目标端点。冲突时的 `changes` 仅是候选。 |

- 时间单位为动作帧，`destination` 对齐 `start`。默认 `COPY` 和闭区间，可独立排除起点或终点，目标沿用相同端点规则。单帧需双端包含。只平移已有键，不插入边界采样。先冻结整个源区间，`MOVE` 排除将移出的键后再判冲突，可复用原帧。`COPY` 拒绝内部重叠。任一保留键落在目标区间内就阻止。新键之间、新键与保留键的保护距离为 0.0001 帧，含等号。单精度折叠和过大舍入偏差也会阻止。
- 支持对象或姿势骨的 `location`、当前 `rotation_euler`、`scale`。保留插值、缓动、键类型与选择，平移左右手柄。自由手柄按存储值核准，自动、向量与对齐手柄允许宿主重算。相邻区间的插值也可能变化。限本地单层单关键帧片段，目标无 NLA、驱动或时间重映射。显式循环、手动范围、曲线修改器、采样点、资产、动作标记和自定义动作属性等保守阻止。约束可以传递实际姿势变化。
- **执行有写入**。核准副本与范围后，把 `request["data"]` 完整交给 `bt.model(plan=...)`。默认预演会实际挂接副本再恢复，可能标脏。`keep=True` 保留副本，记录 `copy_action_uid` 和 `recovery`。原动作即便暂时零使用者也必须保留。核对 `protected_verified`、`before`、`after`、`curves`、`bones` 及 `pose_changed`。`times` 是曲线采样帧，姿势只测当前场景帧。对其他时刻须在单独获准的台架切帧复读。
- **恢复**。回到执行时的文件、视图层、模式、选择、帧和子帧，调用 `bt.restore_model(token=...)`，多步逆序。发生冲突先核对外部变化。预演逆操作中断时检查 `error.details.recovery` 和 `source_reattached`。禁止盲目重发。凭据仅限当前模块会话，不能跨重开、卸载或清理原件使用。详见[实机证据](../docs/PHASE_FOUR_KEYFRAME_EDIT.md)。

## 条带时间映射与混合贡献

先从 `nla_tracks`、`nla_strips` 确认对象、轨道与顶层条带。以下示例针对[双轨台架](../docs/PHASE_FOUR_NLA_EDIT.md)中名为 Root 的姿势骨。只读查询不切帧。先核对所属对象与绑定，再决定是否执行计划。

```python
import BlenderTools as bt


def inspect_strip(uid, track_index, strip_index):
    target = dict(uid=uid, track_index=track_index, strip_index=strip_index)
    frames = [14, 15.25, 18, 22, 30]
    timing = bt.nla_time(**target, frames=frames, action_frame=3, limit=5)
    if not timing["ok"]:
        return timing
    strip = timing["data"]
    mix = bt.nla_contributions(uid=uid, data_path='pose.bones["Root"].location',
                               array_index=0, frames=frames)
    print(strip["items"], strip["inverse"], mix)
    if not strip["strip_action"] or not strip["strip_slot"]:
        return timing
    return bt.plan_nla_edit(**target, action_uid=strip["strip_action"]["uid"],
                            slot_handle=strip["strip_slot"]["handle"],
                            scale=2, repeat=2, use_reverse=True, influence=0.5)
```

- `nla_time` 支持 `OBJECT`、`DATA` 和 `SHAPE_KEYS`。`frames` 为 1 至 100 个场景帧，可含子帧，默认当前帧。`cycle` 从零开始，`region` 和 `held` 表示相对本条带的位置及延伸取样。静音条带仍有时间映射。`action_frame` 另查区间内所有对应的场景时刻，`inverse.status` 为 `NONE`、`UNIQUE`、`MULTIPLE` 或 `UNSUPPORTED`。`offset` 和 `limit` 只分页逆查结果，区间外保持不计。动画时间只正查。
- `nla_contributions` 针对对象或姿势骨的位置、欧拉旋转、缩放单分量。按轨道顺序列有效层，`weight` 为实际使用的权重，`delta` 为该层混合前后差，`final_delta` 表示略去该层混合时预测终值会减少多少。后续替换或相乘可改变下层影响。`limit` 只截断明细。`base_value` 可指定假设底值，默认位置和欧拉为 0，缩放为 1。`supported=False` 时检查 `reasons`。`predicted` 是通道预测，`actual` 只取当前场景时刻的求值分量。约束后的骨端另用 `pose_bones(space="WORLD", ...)` 检查。
- `plan_nla_edit` 的索引从零开始。`scale` 在 0.0001 至 1000 之间，`repeat` 在 0.1 至 1000 之间，`use_reverse` 和 `mute` 为布尔值。`influence` 在 0 至 1 之间，要求已启用且仅含一个可写键的恒定外推控制曲线。至少指定一项绝对值。预检会拒绝推移邻条、锁定、驱动、独奏、活动动作叠加、过渡、淡入淡出、动画时间及复杂控制等情况。检查 `status`、`blockers`、`changes` 和 `proposed`。只执行 `READY` 计划。
- **仅在已获准的副本中执行**。`bt.model(plan=request["data"])` 会临时写入、求值并恢复，仍可能标脏文件。`keep=True` 保留修改，须保存返回的 `data.recovery`。只调整目标条带，动作本身及共享槽不写入。`pose_changed` 只比较当前帧的世界矩阵和骨端，重复次数变化可能只在其他帧生效。
- 同一模块会话中，回到执行时的文件、帧、子帧、模式和选择，按同一对象的保留顺序逆序调用 `bt.restore_model(token=...)`。恢复会核对条带、动作、引用和求值，外部变化导致冲突时先检查现场。预演或写入补偿中断时查看 `error.details.recovery`，不要重放写入。成功后凭据失效，重开文件或卸载模块不保留凭据。

## 跨角色重定向预检

先用 `objects(type="ARMATURE")` 核实两个对象 UID，再用 `armature` 对照精确骨名。以下示例对应[实机台架](../docs/PHASE_FOUR_RETARGET.md)。以源角色的 Child 骨尾作为指定支撑点，取两个角色当前的实际动画做对照。两个入口均可用 `batch`，不会切帧、切换模式、建立动作或修改绑定。

```python
import BlenderTools as bt


def start_check(source_uid, target_uid):
    args = dict(source_uid=source_uid, target_uid=target_uid, root="Root",
                mapping=[dict(source="Root", target="Base"),
                         dict(source="Child", target="Tip")],
                supports=[dict(bone="Child", point="TAIL")], scale_bone="Child")
    plan = bt.plan_retarget(**args)
    if not plan["ok"]:
        raise ValueError(plan["error"])
    report = plan["data"]
    print(report["items"], report["warnings"], report["blockers"])
    if not report["ready"]:
        raise ValueError(report["blockers"])
    result = bt.retarget_motion(**args)
    if not result["ok"]:
        raise ValueError(result["error"])
    return args, result["data"]["sample"]


def compare_now(args, reference):
    result = bt.retarget_motion(**args, reference=reference, tolerance=0.00002)
    if not result["ok"]:
        raise ValueError(result["error"])
    return result["data"]["comparison"]
```

在支撑起始时刻调用 `args, reference = start_check(source_uid, target_uid)`。时间线到达其他待测帧或子帧后，用同一参考样本调用 `compare_now(args, reference)`。若逐次替换参考样本，得到的是相邻两次的变化。判断一个支撑区间要保留区间起点，检查中间峰值及键间时刻。

**结构和比例**

- 需要同一视图层内的两个不同骨架对象，处于对象或姿势模式。`root`、`scale_bone` 及支撑骨名都指源骨。省略 `mapping` 时逐根精确同名匹配，不猜测前后缀或左右侧。显式映射允许省略无关分支。`source_coverage` 和 `target_coverage` 只计存在且一对一的对应。`valid_total` 另计结构有效项。
- `offset`、`limit` 对 `items` 和 `unmapped_source`、`unmapped_target` 各自分页。查看每项及全局 `blockers`、`warnings`，还可单看 `source` 和 `target` 的对象身份、共享关系、动作槽、轨道及驱动数量。根不在顶层、缺骨、重复、父链缺口、错误父级、连接不一致或无效支撑会阻止对照。参考姿势不同、比例不统一、共享数据、约束及驱动等需人工复核。
- 距离使用 Blender 单位。`ratio` 是骨架空间中目标骨长除以源骨长。`scale` 默认取有效对应的中位数，也可用 `scale_bone` 指定单骨依据。`world_scale` 再乘两端的对象世界缩放比。`direction_angle_deg` 比较骨架空间头尾方向，`rest_angle_deg` 比较相对父骨的静止旋转基，包含绕轴差异。`rest_offset` 检查根起点或非连接子骨的父骨局部偏移。
- `READY` 只表示可以测量。没有动作时也能核对静止骨架，动作是否覆盖指定骨骼可另查 `animation`、`fcurves`、`nla_strips`。此预检不交给 `model`，不会生成或烘焙目标动画。

**根运动与支撑点**

- `comparison.root` 把两端相对各自参考位置的世界位移分成对象带动量 `*_carried_delta` 与骨骼自身残差 `*_pose_delta`。按参考时刻两对象的坐标轴和长度比例换算 `expected_delta`。`error` 是目标实测与预期的距离，`angle_error_deg` 是转角误差，需另定角度容差。对象或根骨世界基存在镜像、奇异、剪切或非均匀缩放时停止对照。
- 可传入最多 32 个 `HEAD` 或 `TAIL` 支撑点。`source_drift` 和 `target_drift` 为三维漂移距离，`*_horizontal` 为世界 XY 距离，`*_dz` 为有符号高度变化。`tolerance` 默认为 0.0001。源点在容差内时，`TARGET_DRIFT` 表示目标超限，`PLANTED` 表示两端均在容差内。`SOURCE_MOVED` 说明源点也移动了。这些标记由指定点的位置得出，不能判断地面接触力。
- `reference` 使用完整的 `data.sample`。换对象、骨架、静止结构、动作绑定、映射、帧率或场景后重新取样。样本只用于当前文件会话，不冻结所有关键帧、控制器和外部约束。编辑动画或依赖后应重新采集。检查 `REFERENCE_MISMATCH`、`BLOCKED` 和 `INVALID_ARGUMENT`，不要拼接不同样本的字段。

## 跨角色动画传递

在[结构预检](#跨角色重定向预检)通过后，用 `animation(owner="OBJECT", uid=...)` 复核双方当前动作 UID 和实际绑定槽句柄。分别用 `fcurves`、`keyframes` 查看原曲线和时间范围。槽句柄只在所属动作内有意义。

**替换范围**　传递会复制目标原动作，保留它的槽和其他使用者。`REPLACE_CURVES` 会替换副本中列为 `changed` 的整条曲线，**包括源时间范围外的目标旧键**。同一向量按整组处理，未写键的源分量按零参与换算，补偿可能改变其他轴。缺少必要目标轴时会阻止执行，不建新曲线。请逐页核对 `channels` 的路径、分量、原范围、键数和新值范围。`offset`、`limit` 仅控制显示，`changed_count`、`replaced_keys` 和 `written_keys` 始终统计完整计划。

```python
import BlenderTools as bt


def review_transfer(args, source_action_uid, source_slot_handle,
                    target_action_uid, target_slot_handle):
    # args 取自上面 start_check 的第一个返回值。
    params = dict(args, source_action_uid=source_action_uid, source_slot_handle=source_slot_handle,
                  target_action_uid=target_action_uid, target_slot_handle=target_slot_handle)
    offset = 0
    first = None
    while offset is not None:
        response = bt.plan_retarget_transfer(**params, offset=offset, limit=20)
        if not response["ok"]:
            raise ValueError(response["error"])
        page = response["data"]
        print(page["status"], page["warnings"], page["blockers"], page["channels"])
        if not page["ready"]:
            return None
        if first is None:
            first = page
        elif page["change_id"] != first["change_id"] or page["before"]["curve_id"] != first["before"]["curve_id"]:
            raise RuntimeError("现场已变，请重新核对")
        offset = page["next_offset"]
    print(first["frame_range"], first["root_scale"], first["replaced_keys"], first["written_keys"])
    return first
```

- 默认 `compensate_rest=True`。根骨用骨架空间，子骨用相对直接父骨的静止基。在每个源键上将源旋转转换到目标局部空间，再取连续的 XYZ 欧拉解。根位置也按静止基换轴，按骨架空间长度比缩放一次。`root_scale` 指定正比例时覆盖默认值。对照组可关闭补偿，或另设 `root_scale=1`。注意 `retarget_motion` 仍按骨长基准测量。
- 仅支持两个不同的本地活动动作、普通单层单片段、根位置与映射骨 XYZ 旋转。源曲线至少两个 LINEAR 键，时刻逐一相同。曲线须常量外推。拒绝目标锁定、缺失分量上的非零静态值、非标准继承、变换缩放、对象父级、约束、驱动和 NLA。原槽外的键、插值与手柄随目标动作复制，原件保持不变。
- 只把已核准的完整 `READY` 计划交给 `bt.model(plan=plan)`。这是写入预演，默认恢复。`NO_CHANGE` 无需执行，`BLOCKED` 看阻止码，`STALE_PLAN` 需要重查。检查 `before`、`after` 内的 `source_world`、`target_world`、`curves` 和 `pose_id`。`pose_changed` 只说明当前帧的求值差异。
- 在授权的临时副本里用 `bt.model(plan=plan, keep=True)` 保留切换，立即保管返回的 `data.recovery`。记录 `copy_action_uid`，以新绑定重新取 `retarget_motion` 的参考样本，另测支撑区间的键与键间。返回执行时的帧、子帧、模式和选区，调用 `bt.restore_model(token=token)`。恢复会核对双方原动作、绑定与副本，挂回原件并复核基线后才移除独占副本。冲突时保留凭据和现场，不重放写入。预演恢复中断时也要检查 `error.details` 中的 `recovery`。
- 凭据只在当前进程、文件和模块会话内有效。重开、卸载、撤销前先恢复。目标原动作若失去最后一个用户，保存再重开可能丢失原动作。另存验收用独立文件，不依赖凭据跨文件恢复。

见[三种传递方案与键间误差](../docs/PHASE_FOUR_RETARGET_TRANSFER.md)。

## 支撑点漂移修正

要让单个支撑点在指定区间停留在起点，用 `PLANT`。若希望保留源角色的自然移动，只去掉目标额外偏差，用 `MATCH_SOURCE`。先用[重定向预检](#跨角色重定向预检)确认映射和支撑区间，再核对两端的活动动作与槽。传递后再次预检时，目标动作 UID 应为当前绑定的副本 UID。

```python
import BlenderTools as bt


def support_plan(pair, source_action_uid, source_slot_handle, target_action_uid, target_slot_handle):
    # pair 取 start_check 的第一个返回值，需且仅需一个支撑点。
    params = dict(pair, source_action_uid=source_action_uid, source_slot_handle=source_slot_handle,
                  target_action_uid=target_action_uid, target_slot_handle=target_slot_handle,
                  start=1, end=9, mode="PLANT", subdivisions=2, max_correction=0.05,
                  tolerance=0.00002, limit=20)
    first = None
    offset = 0
    while offset is not None:
        reply = bt.plan_support_edit(**params, offset=offset)
        if not reply["ok"]:
            raise ValueError(reply["error"])
        page = reply["data"]
        if not page["ready"]:
            print(page["status"], page["blockers"], page.get("anchor_conflicts"))
            return None
        if first is None:
            first = page
        elif page["change_id"] != first["change_id"]:
            raise RuntimeError("动作或计划已变，请重新检查")
        print(page["items"])
        offset = page["next_offset"]
    print(first["warnings"], first["before_peaks"], first["predicted"])
    print(first["channels"], first["inserted_keys"], first["protected_keys"])
    return first
```

**怎样判读**

- 两个角色都相对各自在 `start` 的支撑位置求世界位移。`source_delta` 换算到目标世界朝向，再乘 `world_scale` 得到 `expected_delta`。`extra_delta` 等于 `target_delta` 减 `expected_delta`。`source_drift`、`target_drift`、`extra` 分别表示这些量中的源漂移、目标漂移和额外偏差的长度。
- `error` 对应当前模式的目标量。`PLANT` 看 `target_drift`，`MATCH_SOURCE` 看 `extra`。`before_peaks` 与 `predicted` 汇总键间采样点的修正前和预测修正后峰值。`anchor_peaks` 和 `anchor_conflicts` 单列原有键时刻。`max_correction` 必填，以 Blender 世界单位限制每个采样点允许的根位移改变量。
- 两端映射通道均要在 `start`、`end` 有键。区间内所有这些原键时刻的并集构成保护范围。`subdivisions=2` 在每段取中点，设为 4 则取三个内部点。最多 16 等分，总计至多 4096 个保护和采样时刻。`offset`、`limit` 仅分页 `items`。`inserted_keys` 按标量分量计数，也包括在稀疏分量上补入的原插值。`protected_keys` 统计目标映射曲线的原键数，含区间外的键。
- 仅适用于同一场景两端不同的普通活动动作、单层单片段、常量外推、LINEAR 键、标准继承、根位置与 XYZ 欧拉旋转。禁止对象父级、驱动、约束、NLA 和镜像或非均匀对象缩放。`PROTECTED_ANCHOR` 表示旧键时刻已超出所选模式的容差。`CORRECTION_LIMIT` 表示所需修正过大。目标缺少必要根位置分量、目标锁定或曲线不受支持时也会阻止整批操作。

**执行与恢复**

核准 `READY` 计划后，`bt.model(plan=plan)` 会在目标副本上预演并恢复。`bt.model(plan=plan, keep=True)` 保留修改，立即记录 `data.recovery`。只向已有根位置曲线补键。原键的数值、时间、插值、手柄类型和坐标均受保护。**根位移会带动整个下级骨架**，同时检查其他身体部位。查看 `before`、`after` 中的 `source_world`、`target_world`、`support_error` 和当前姿势。执行时恰处原键上，`pose_changed` 可以为假。

预检用简单骨链前向计算预测，执行时核对新增键的曲线值和当前帧实际世界点。两者都不切帧。换绑后重新在区间起点取得 `retarget_motion` 的参考样本，按[实测方法](../docs/PHASE_FOUR_SUPPORT_EDIT.md)复测旧键、插键和两者之间的子帧。离散采样通过不能保证连续接触。回到原帧、子帧、模式和选区后用 `bt.restore_model(token=token)`。如果先传递再修正，先恢复修正，再恢复传递。恢复发生冲突时核实原件及副本并保留凭据，不得覆盖外部改动或跨会话重放。

## 自适应插键与多点冲突

要按最大允许误差控制密度，或核对多个支撑点能否同时满足约束，用 `plan_adaptive_support`。它沿用[单点修正](#支撑点漂移修正)的绑定、时间范围、坐标系与动作限制。`supports` 指定 1 至 8 个源骨端，需映射到同一目标根下。`PLANT` 固定各自的起点，`MATCH_SOURCE` 匹配按朝向和比例换算的源位移。

```python
import BlenderTools as bt


def review_density(pair, source_action_uid, source_slot_handle, target_action_uid, target_slot_handle):
    # pair 含两端对象 UID、root、mapping、supports，可另含 scale_bone。
    params = dict(pair, source_action_uid=source_action_uid, source_slot_handle=source_slot_handle,
                  target_action_uid=target_action_uid, target_slot_handle=target_slot_handle,
                  start=1, end=9, mode="PLANT", tolerance=0.001, max_correction=0.05,
                  max_depth=8, max_keys=256, limit=20)
    first = None
    offset = 0
    while offset is not None:
        reply = bt.plan_adaptive_support(**params, offset=offset)
        if not reply["ok"]:
            raise ValueError(reply["error"])
        page = reply["data"]
        if first is None:
            first = page
        elif (page["status"], page.get("change_id")) != (first["status"], first.get("change_id")):
            raise RuntimeError("预检现场已变，请重新核对")
        print(page["items"], page["conflicts"])
        offset = page["next_offset"]
    print(first["status"], first["blockers"], first["warnings"])
    if first["ready"]:
        print(first["channels"], first["inserted_keys"], first["predicted"])
        return first
    return None
```

**怎样选误差与预算**

- 用 Blender 世界单位指定 `tolerance` 和 `max_correction`。前者限制每点的跟踪误差，后者限制单次求得的根平移幅度。两者都必填。每个原段先查中点，按角度行程和骨链长度估计弦与曲线之间的偏差，必要时再查子帧。只给检出超差的段插键，复查插键之间的误差。
- `max_depth` 为每个原段的插键深度上限，默认 8，范围 1 至 12。`max_keys` 为新增标量键总上限，默认 1024，范围 1 至 4096。`refinement_total` 计新增修正时刻，`inserted_keys` 按分量计数，包含保护稀疏通道所需的补键。`sample_total` 计实际检查的键间时刻，包含最终未插键的位置。
- `before_peak` 为检查过的时刻中的原始最大误差。`predicted.error` 为插键后这些时刻的预测峰值，`predicted.per_support` 按 `supports` 顺序列出各点预测。`predicted.linear_bound` 是简单线性通道模型的分段误差估计。它不包含宿主浮点求值误差。换绑后须在原键、插键及独立子帧上实测，见[第七批结果](../docs/PHASE_FOUR_ADAPTIVE_SUPPORT.md)。

**冲突与执行**

- `MULTI_SUPPORT_CONFLICT` 表示同一时刻各点需要的世界平移向量无法在容限内共用一个根位移。`conflicts` 给出时刻、原因、按支撑点顺序排列的 `requests` 及最小可达的最大残差 `radius`。即使每对点都能协调，所有点也可能没有共同解。
- `PROTECTED_ANCHOR` 表示已有键时刻超差。`MISSING_TARGET_CHANNEL` 表示已有根位置轴不足。`CORRECTION_LIMIT` 表示所选根修正超过限额。达到 `KEY_LIMIT`、`DEPTH_LIMIT`、`PROBE_LIMIT`、`SAMPLE_LIMIT` 或精度不足时也会阻止整批操作，无可执行的局部结果。检查预算与冲突后重新预检。
- `offset`、`limit` 分页查看 `items` 或受阻时的 `conflicts`。`NO_CHANGE` 表示无需插键。仅将核准的完整 `READY` 计划交给 `bt.model(plan=plan)` 预演，或用 `keep=True` 保留并立即记录 `data.recovery`。原键、手柄和非目标槽按单点修正规则保护。根位置改变会带动整棵下级骨架，多点冲突不会自动改关节角度。
- 恢复前回到原执行现场并调用 `bt.restore_model(token=token)`。若在保留的副本上继续收紧容限，使用当前动作 UID 和实际槽重新预检。前一层新增键也受保护。先恢复新一层，再核对并恢复上一层。

## 材质归属与着色节点

先从 `objects` 取得当前场景对象 UID。下例在宿主内按需读第一页。对象换场景、重命名节点或重新加载文件后要重新查询。路径用节点名数组传递，保留包含斜杠的原始名字。

```python
import BlenderTools as bt

def inspect_material(object_uid, slot_index=0):
    slots = bt.material_slots(object_uid=object_uid, offset=slot_index, limit=1)
    if not slots["ok"] or not slots["data"]["items"]:
        return slots
    mat = slots["data"]["items"][0]["material"]
    if mat is None:
        return slots
    return bt.batch([
        {"tool": "material_users", "args": {"material_uid": mat["uid"]}},
        {"tool": "shader_nodes", "args": {"material_uid": mat["uid"], "check_files": True}},
    ])

def inspect_group(material_uid, row):
    # row 取自 shader_nodes(node_type="GROUP")，先确认 group 不为空。
    return bt.batch([
        {"tool": "shader_instances", "args": {"group_uid": row["group"]["uid"]}},
        {"tool": "shader_sockets", "args": dict(material_uid=material_uid,
            node=row["name"], path=row["path"], direction="OUTPUT")},
    ])
```

| 查询 | 范围与身份 |
|---|---|
| `material_slots(object_uid=...)` | 当前场景对象，原始零基槽。owner 是实际链接对象或数据块，material 为有效材质，data_material 为底层数据槽。编辑中的网格及非网格不报告面数。未使用修改器求值结果 |
| `material_users(material_uid=...)` | 全文件对象槽，含场景外对象。effective 表示有效，backing 表示底层数据引用，二者可同时为真。data_slots 按数据 UID 和槽去重。ID.users 另含非对象引用 |
| `shader_instances(group_uid=...)` | 全文件材质树，包含未连接实例。path 含组节点本身。不同材质下的同一路径分别返回。未查世界、灯光及独立孤立组内部引用 |
| `shader_nodes(material_uid=...)` | 从一个材质根展开。path 只含外层组名，进入该节点时再追加 name。node_type 可传 GROUP、TEX_IMAGE 等 RNA 类型。instances 是该组树在本材质中出现的次数 |
| `shader_sockets(material_uid=..., path=[], node=...)` | 节点名在所在树内解析。按 direction 和 identifier 匹配，允许显示名称相同。每个对端一行，无连接的插口也有一行。sockets 计插口，total 计明细行 |

五项均为只读，支持 `offset`、`limit` 和 `next_offset`，默认每页 20，最多 100。组树按实例展开，`max_depth` 默认 8，允许 0 到 32。0 只查根树。检查 `shader_instances.complete` 或 `shader_nodes`、`shader_sockets` 的 `graph.complete` 与警告。超过深度、缺失组、环或接口不匹配时，结果可能不完整。单材质展开上限为 2 万节点、10 万插口和 10 万连线，全文件组查询最多访问 10 万节点，超过返回 GRAPH_LIMIT。分页限制回传量，汇总仍需遍历。

- 着色路径默认以 CYCLES 为目标，可改为 EEVEE 或通用输出 ALL。专用活动输出优先，缺少时回落通用输出。OUTPUT 代表结构可达，POSSIBLE 代表可能相关，UNUSED 代表未连通，UNKNOWN 表示证据不足。没有执行着色器或预测每个像素。
- LINK 为树内连线，INTERFACE 为跨组同标识符的对应关系，BYPASS 为静音节点内部旁路。state 可为 CONNECTED、MUTED、DISABLED、INVALID 或无对端时的空值。linked 是原始插口属性，组边界可有对应关系而没有外部连线。
- `shader_nodes(check_files=True)` 仅查文件元数据。missing_instances 按展开路径和可达状态计数，images 按图像 UID 去重。has_data 仅表示缓存。图块列前五项，按对象继续分页查 `material_dependencies`。原有导出依赖报告仍按树保守去重，不随本次实例查询改变。参见[渲染验证](../docs/PHASE_SIX_MATERIALS.md)。

## 材质局部编辑与恢复

先用 `material_slots` 核对有效材质和槽号，用 `shader_sockets` 查输入和同树输出。path 是组节点名数组，根树传空数组。下面的名称和标识符来自[双层组样本](../docs/PHASE_SIX_MATERIAL_EDIT.md)，其他文件须用实际读数。

```python
import BlenderTools as bt

def inspect_change(uid, material_uid, disconnect=False):
    source = None if disconnect else {"node": "Group Input", "identifier": "Socket_2"}
    return bt.plan_material_edit(uid=uid, slot=0, material_uid=material_uid,
                                 path=["A", "Inner"], node="Group Output",
                                 identifier="Socket_1", replacement=source)
```

- **只读预检**　`reply["ok"]` 为真后核对 `reply["data"]` 中的 ready、before、change 和 copies。输入须已有唯一连线。显式传 `replacement=None` 断开，替换只接同树同类型输出。预检后放弃只需丢弃计划。
- **执行**　仅在获授权的可写副本使用 `bt.model(plan=reply["data"])`。默认为实际写入、验证和恢复，可能标脏，after 中的临时 UID 在恢复后失效。要保留传 `keep=True`。用返回的 after.material_uid 重新查局部树。每次复制一个材质和路径上的每层组，其他实例及图像仍共享。DATA 槽切到 OBJECT 后如显露旧引用，返回 HIDDEN_SLOT 并退回原归属。
- **取消保留**　记录成功回执中的 `data.recovery`，同一文件、进程、视图层和包实例执行 `bt.restore_model(token=token)`。恢复前勿保存重开、清理原材质或重载模块。恢复完成后令牌失效。保护范围内的外部改动会触发 RESTORE_CONFLICT，先检查槽、引用和连线。预演被外部变化打断时还要检查 `error.details.recovery`。不得自动重试或覆盖。
- 仅限当前视图层内的单场景本地对象模式网格。暂不支持链接库和覆盖、含动画或资产标记的材质与树、超过八层的组、脚本节点、无效连线和多输入目标。按 Cycles 输出检查结构，不执行渲染或修改图像文件。

## 纹理依赖与局部贴图替换

`texture_dependencies` 至少指定 material_uid 或 image_uid 之一，同时给出则取交集。按图像反查覆盖文件内材质实例，不遍历世界、灯光和未被材质使用的孤立组。图像的 users 是直接引用数，nodes 是去重后的节点数，total 是展开路径数。missing 和 mismatches 按匹配的图像 UID 去重，empty 按空图像节点实例计。核对 complete 和 warnings 后再使用结果。分页和 target 与着色查询相同。

```python
import BlenderTools as bt

def inspect_texture(object_uid, mat_uid, original_uid, donor_uid):
    uses = bt.texture_dependencies(image_uid=original_uid, check_files=True,
                                   expected_space="sRGB", offset=0, limit=20)
    plan = bt.plan_texture_edit(uid=object_uid, slot=0, material_uid=mat_uid,
                                path=["A", "Inner"], node="Image Texture",
                                image_uid=original_uid, replacement_uid=donor_uid,
                                color_space="Non-Color")
    return uses, plan
```

示例取自[双层组实测](../docs/PHASE_SIX_TEXTURES.md)。路径和名称要换成本次会话读数。颜色空间按当前配置的名称精确匹配。仅当调用者指定了 expected_space 才判断是否符合预期。check_files 默认为假，开启时只查文件状态。has_data 单列缓存，is_data 表示数据色彩设置。

- 预检读取原图和来源字节计算指纹。image_uid 必须匹配指定图像节点。省略 replacement_uid 则独立复制原图，省略 color_space 则沿用来源。可用当前文件中有效的图像 UID 局部替换缺失的外部图。原图和来源不写回。仅支持本地、未修改的普通单图，外部文件或单个打包数据不超过 128 MiB。其余限制沿用[材质局部编辑](#材质局部编辑与恢复)。
- 仅在可写副本中将成功计划的完整 data 交给 `bt.model(plan=plan["data"])`。默认实际预演并恢复。传 `keep=True` 保留独立材质、路径上的组和单用户打包图像。after.source 返回 image_uid、color_space、size 和 sha256。替换不修改外部文件。
- 同会话按 `bt.restore_model(token=result["data"]["recovery"])` 恢复。图像设置、引用、脏像素或受保护文件内容变化会阻止恢复。先核对冲突，勿自动覆盖或清理副本。撤销缺图修复会恢复原缺图绑定，不会生成丢失文件。

## 多图块检查与局部替换

`udim_tiles` 按当前图像 UID 分页检查 UDIM。声明的图块按编号排序，u、v 为零基坐标。required_tiles 用于额外标明必须存在的编号，可留空。明确要求却未声明的图块列为 UNDECLARED，已声明但外部文件缺失列为 MISSING。check_files 默认为假，UNCHECKED 表示尚未确定文件状态。complete 仅在全部来源明确为 PACKED 或 EXISTS 时为真，不能代替解码验证。

```python
import BlenderTools as bt

def inspect_udim(uid, material_uid, image_uid, donor_uid):
    numbers = [1001, 1002, 1011, 1012]
    tiles = bt.udim_tiles(image_uid=image_uid, required_tiles=numbers, check_files=True)
    plan = bt.plan_udim_edit(uid=uid, slot=0, material_uid=material_uid,
                             path=["A", "Inner"], node="Image Texture",
                             image_uid=image_uid, tile=1002, replacement_uid=donor_uid,
                             required_tiles=numbers)
    return tiles, plan
```

以上为[四块样本](../docs/PHASE_SIX_UDIM.md)。用本次会话的对象、有效材质、组节点名和图像 UID 替换示例。可先用 `texture_dependencies` 核对节点实例与共享范围。

| 供图参数 | 行为 |
|---|---|
| 均省略 | 隔离整套 UDIM，保留原字节 |
| 仅 replacement_uid | 使用另一张普通单图替换目标块 |
| 仅 replacement_tile | 从同一套 UDIM 复制指定编号 |
| 两者都传 | 按图像 UID 和图块编号选取供图 |

预检只读，核对外部或打包字节与模板。支持文件名中唯一的 `<UDIM>` 或 `<UVTILE>`，需要声明 1001 和目标块。编辑限 1001 至 2000，最多 100 块，每块 128 MiB、整组 256 MiB。外部供图与原图要求扩展名、颜色空间和 alpha_mode 一致。缺失目标文件可用有效来源局部修复，其他缺块先处理。不会把序号空档自动视为缺失。

在已授权的可写副本用 `bt.model(plan=plan["data"])` 预演，传 `keep=True` 保留。两种模式都在新临时目录写入本次组装的图块，打包并清理后挂接独立副本。STAGING_CONFLICT 表示有临时内容需要人工核对，不能盲目删除。保留后可用 after.source.image_uid 核实打包结果。按 `bt.restore_model(token=result["data"]["recovery"])` 在同一会话撤回。遇到 RESTORE_CONFLICT 先查原图、供图、相邻块、引用和设置。撤回缺块修复会还原到缺块现场。

## 几何节点与最终几何

这五项只读查询均以当前场景网格对象的 `uid` 定位。原始配置可在编辑时查，最终输出要求对象模式及当前视图层。使用 Blender 主线程，求值读取当前帧及子帧。可以批量读取，没有应用修改器或实现实例的写入步骤。

```python
import BlenderTools as bt

def inspect_geometry(uid):
    stack = bt.geometry_nodes(uid=uid)
    if not stack["ok"]:
        return stack
    steps = [{"tool": "geometry_result", "args": {"uid": uid}},
             {"tool": "geometry_instances", "args": {"uid": uid, "limit": 5}}]
    for mod in stack["data"]["items"]:
        if not mod["missing_group"]:
            steps.append({"tool": "geometry_inputs",
                          "args": {"uid": uid, "modifier_uid": mod["modifier_uid"]}})
    return bt.batch(steps)
```

- 示例取栈中第一页几何节点修改器。按 `next_offset` 翻页。位置 `index` 含其他类型的修改器，`modifier_uid` 对应同一对象栈内的 `persistent_uid`。组输入用 `identifier` 精确过滤，区分默认值、保存值和命名属性绑定。
- 先看 `geometry_result` 的 `original`、`direct`、`instances` 和 `expanded.complete`。直接网格为空时仍可能有实例或其他组件。展开统计已包含直接网格，单位为 BU。超出深度、出现外部引用或非网格组件时查看 `expanded.warnings`。
- `bt.geometry_attributes(uid=uid, source="ORIGINAL", domain="POINT")` 查看基础网格。默认来源是整栈求值，指定 `component="INSTANCES"` 查逻辑实例域。用 `attribute` 选名称，`sample_offset` 和 `sample_limit` 分页取值，标量统计覆盖整列。
- `geometry_instances` 返回的内部几何 `reference_path` 可交给 `geometry_attributes` 查原型，也可交给 `geometry_instances` 查下一层。路径按引用表索引组成，场景或时间变化后重新读取。根层提供世界矩阵，内层矩阵相对所在集合。

见[实机对照、覆盖范围与计数限制](../docs/PHASE_SIX_GEOMETRY_NODES.md)。

## 几何节点输入调整与恢复

从 `geometry_nodes` 取目标修改器的 `modifier_uid` 和 `group.uid`，从 `geometry_inputs` 取输入 `identifier`。对象 UID 必须同时提供，修改器 ID 在不同对象上可能重复。组接口名称也可能重复。

```python
import BlenderTools as bt

def inspect_change(uid, mod, identifier, **change):
    return bt.plan_geometry_input_edit(uid=uid, modifier_uid=mod["modifier_uid"],
                                       group_uid=mod["group"]["uid"], identifier=identifier, **change)

# 单选 value=1.5、value=False、value=[1, 2, 3]、value=[1, 0, 0, 1] 或 attribute="strength"。
# 确认已获写入授权后，在同一个 Blender 进程中使用完整的预检 data。
def preview(reply):
    if reply["ok"] and reply["data"]["status"] == "READY":
        return bt.model(plan=reply["data"])
    return reply
```

预检只读，`NO_CHANGE` 无需执行。预演会实际写入再恢复，可能标脏文件。需保留时用 `bt.model(plan=reply["data"], keep=True)`，保存成功回执中的 `data.recovery`。在原模块会话中按相反顺序调用 `bt.restore_model(token=token)`。成功后凭据失效。

- 调整只触及一个修改器的既有输入。切到常量时保留停用的属性名，切到属性时保留常量。原网格和共享组继续共用。仅支持可见普通输入。命名属性限无启用前序修改器、支持字段、同类型且无重名顶点组的公开点属性。
- 比较 `before` 和 `after`。几何表示变化看 `geometry_changed`，公开命名属性变化看 `attributes_changed`。两者可独立变化。输入改变不保证在当前分支产生可见效果。
- 旧计划或外部冲突发生时，核对目标值、组、使用者、场景时间、活动对象和选区。遇到 `RESTORE_CONFLICT` 保留现场和原凭据。若在预演或执行中检测到冲突，另查 `error.details.recovery`。切勿自动覆盖外部改动或重复执行。若提示 `recovery_started=True`，先核对实际状态。

详见[实测结果和保护范围](../docs/PHASE_SIX_GEOMETRY_INPUT.md)。

## 合成节点只读检查

Blender 5.1 的场景通过 `compositing_node_group` 引用根合成树。以下查询省略 `scene_uid` 时读取当前场景，也可传入文件内指定场景的 UID。均不切换上下文、补建节点树、渲染或写文件。

```python
import BlenderTools as bt

report = bt.batch([
    {"tool": "compositor"},
    {"tool": "compositor_nodes", "args": {"node_type": "R_LAYERS"}},
    {"tool": "compositor_nodes", "args": {"node_type": "GROUP"}},
    {"tool": "compositor_outputs", "args": {"check_files": True}},
])

def inspect_pins(node_row, scene_uid):
    return bt.compositor_sockets(scene_uid=scene_uid, path=node_row["path"],
                                 node=node_row["name"], direction="INPUT")
```

- `compositor` 分页列出视图层、通道开关、材质覆盖和当前活动层。另看场景是否启用合成、根组共享、渲染引擎、合成设备、分辨率、颜色变换、`graph.warnings` 和 `risks`。
- `compositor_nodes` 可按 `node_type` 或被引用的 `group_uid` 筛选。组行的 `instance_path` 用于进入子树。渲染层节点的 `source` 含实际场景、层名和启用状态。图片节点可选 `check_files=True`，分别查看文件和缓存。
- `compositor_sockets` 用 `path`、节点名和可选 `identifier` 定位。按插口列出链接、组接口对应及静音旁路。数值、向量和颜色的 `default` 是保存值。主图关系看 `connection`，文件分支看 `file_connection`。两者只追踪结构，需另查场景开关。
- `compositor_outputs` 列出根输出输入、查看器和文件项。默认只给文件名，`include_paths=True` 显示完整路径，`check_files=True` 才检查文件元数据。静帧候选查 `render.still`，动画帧查 `render.frame_path`。核对 `candidate`、`destination`、`unresolved` 和 `collisions`。候选不保证执行，也不提供覆盖许可。

各入口每页 1 至 100 项，按 `next_offset` 继续。最大展开深度默认 8，可选 0 至 32。遇到 `MULTIPLE_IMAGE_OUTPUTS` 先在独立副本确认输出设置，本机构建相关渲染探针曾超时。见[实测、路径规则及限制](../docs/PHASE_SIX_COMPOSITOR.md)。

## 合成节点局部编辑

先用 `compositor` 确认当前场景和**根树** UID，用 `compositor_nodes`、`compositor_sockets` 按路径查输入及同树来源。下例的插口来自[双场景样例](../tests/blender_compositor_edit.py)。预检只读，执行仅限获授权的临时副本。

```python
import BlenderTools as bt

def inspect_change(scene_uid, root_uid, new_directory):
    return bt.plan_compositor_edit(
        scene_uid=scene_uid, tree_uid=root_uid, path=["A", "Inner"],
        node="Result", identifier="Socket_0",
        replacement={"node": "Source", "identifier": "Socket_1"},
        output_dir=str(new_directory))

def preview(checked_plan):
    return bt.model(plan=checked_plan)

def keep_change(checked_plan):
    return bt.model(plan=checked_plan, keep=True)

def undo_change(recovery):
    return bt.restore_model(token=recovery)
```

- 根路径为 `[]`。目标必须已有一条输入，替换源用同树输出的节点名与标识符。`replacement=None` 断开输入，不能直接断开主图。输出路径要求已有父目录下未占用的绝对目录，普通单视图 PNG 静帧。
- 仅在预检 `ok` 且 `data.ready` 时传完整 `data` 给 `model`。先核对 `original`、`connection`、`file_connection`、`copies` 与 `output`。计划含本地绝对路径。执行会创建目录，复制根树、目标及所有文件输出所在路径并切换当前场景，可能标脏。默认预演随即恢复。
- `keep=True` 保留现场。记下 `data.recovery`，另用 `compositor_outputs(include_paths=True, check_files=True)` 核对主图、文件目标及占用状态。工具不渲染，不提供重复写入许可。仅在同进程、同模块、相同上下文调用恢复，保留原树。恢复删除无引用副本和空隔离目录，保留渲染文件。
- `RESTORE_CONFLICT` 时先核对原树、副本、使用者、帧、输出配置和目录。保留令牌，若预演或执行中出现外部变化，另查 `error.details.recovery`。恢复已开始时遇错须人工核对，不盲重试。详见[实测和限制](../docs/PHASE_SIX_COMPOSITOR_EDIT.md)。

## 相机灯光世界与渲染设置

下列四项均只读，不切场景、不刷新依赖图或发起渲染。可指定 `scene_uid`，省略时读取当前场景。分页每次 1 至 100 项，按 `next_offset` 继续。

```python
import BlenderTools as bt

result = bt.batch([
    {"tool": "cameras", "args": {}},
    {"tool": "lights", "args": {"limit": 10}},
    {"tool": "world_environment", "args": {"check_files": True}},
    {"tool": "render_settings", "args": {"check_files": True}},
])
```

- `cameras` 用 `render_camera` 查渲染相机，另看 `active_object` 和 `viewport`。交互仅查当前窗口至多 16 个 3D 视口。后台和非当前场景的视口为 null。标记按帧、名称、相机 UID 列出，遇同帧多标记仍以场景实际指向为准。相机平面四角为局部坐标，镜头及传感器用毫米。
- `lights` 分开列出数据使用者数、对象渲染开关、图层成员和可渲染集合路径。方向取世界矩阵的负 Z 轴，点光无定向光束。各灯型能量不可直接比较。角度为弧度。
- `lights` 和 `world_environment` 可用 `layer` 指定视图层名称。省略时，当前场景取活动层，其他场景不推断活动层。世界查询区分 `scene_world`、`override` 和 `world`。按 `path` 查看环境贴图、天空和背景，`max_depth` 默认 8，最高 32。已链接插口的默认值不能代表当前着色值。
- `render_settings` 按视图层分页，核对引擎、采样、分辨率、边界裁切、曝光和输出覆盖。整帧尺寸见 `resolution_full`，静帧候选见 `output.still`，不要用 `frame_path` 推断静帧。默认隐藏完整路径，显式 `include_paths=True` 可显示。`check_files` 只检查元数据。空风险列表不代表允许写入，文件分支另查 `compositor_outputs`。

见[实际取景、照明和恢复对照](../docs/PHASE_SEVEN_RENDER.md)。

## 独立缓存包检查与副本修复

仅适用于**可信、已知回放正确**的普通布料缓存包。工程和缓存目录独占一个本地目录，例如 `good/scene.blend` 与 `good/blendcache_scene/Fabric_000001_00.bphys` 等。先在源端已保存、未修改的 Blender 场景取得清单。清单单独保管，放到包外，通过可信渠道交接。

```python
import BlenderTools as bt

def source_manifest(cloth_row):
    # cloth_row 来自 bt.cloth() 的目标条目
    return bt.cache_manifest(object_uid=cloth_row["object"]["uid"],
                             modifier_uid=cloth_row["modifier"]["persistent_uid"], timeout=30)
```

接收端可用普通 Python。下例的 `manifest` 为源端成功返回的 `data`，可经 JSON 传输。所有目录均为绝对路径。先核对问题，再决定是否生成新副本。

```python
import BlenderTools as bt

def inspect_copy(source, donor, output_dir, manifest):
    report = bt.cache_package(directory=source, manifest=manifest, timeout=30)
    if not report["ok"] or report["data"]["complete"]:
        return report, None
    plan = bt.plan_cache_repair(source=source, donor=donor, output_dir=output_dir,
                                manifest=manifest, timeout=30)
    return report, plan

def make_copy(plan):
    if plan and plan["ok"] and plan["data"]["ready"]:
        return bt.repair_cache_copy(plan=plan["data"], timeout=60)
```

- `cache_package` 先核对整个包，再按 `offset`、`limit`（1 至 100）返回问题帧。检查 `complete`、包级 `issues` 和 `items`。区分 `MISSING`、`INVALID_HEADER`、`CONTENT_MISMATCH`。不要把 `ok=True` 当成内容通过。
- `plan_cache_repair` 要求受损包的工程文件与清单完全一致，供体包完整，两者与新目录相互独立。拒绝额外文件、错误工程、错误供体及已有输出。计划中的 `sample` 最多 10 条。只使用自己刚取得的完整计划。
- `repair_cache_copy` 重新核对身份和内容，从受损包复制工程及完好帧，只从供体补入问题帧。新目录生成中不要访问。成功后再次核对完整包，保存 `data.recovery`。失败如有 `error.details.retained`，请核实保留现场，不要重发。
- 先用同一构建在另一个独立副本抽查实际求值。**关闭使用修复包的进程后**，若需撤回，在原修复进程、原模块中调用 `bt.restore_cache_copy(token=recovery, timeout=60)`。回退副本会重新出现原有缺帧和错误字节。原包与供体不变。外改返回 `RESTORE_CONFLICT`，不要强制覆盖。恢复中断且补偿成功时凭据保留。若补偿失败，先人工核对。
- 每包最多 4096 帧、工程和帧文件合计 64 MiB，本例的旧版清单仅一个命名磁盘布料槽、步长 1、普通本地文件。清单是内容基线，无法证明发布者身份、工程安全或计算质量。工具不会自动加载接收包。详见[验收与限制](../docs/PHASE_EIGHT_PACKAGE.md)。

## 多对象与多槽缓存选择性修复

在已知回放正确的独立源场景调用 `bt.cache_slots_manifest(timeout=30)`。成功后将 `data` 单独保管。它覆盖当前场景所有可核准的命名磁盘布料槽，包含非活动槽。按 `object`、`modifier`、`slot` 核实归属，再查看 `name`、磁盘 `index` 和帧段。仅使用本清单的 `slot_id` 指定目标。源端不会为检查切槽或推进时间。

```python
import BlenderTools as bt

def plan_one(source, donor, output_dir, manifest, owner):
    report = bt.cache_package(directory=source, manifest=manifest, timeout=30)
    if not report["ok"] or report["data"]["issues"]:
        return report, None
    slots = report["data"]["slots"]
    chosen = [s["slot_id"] for s in slots
              if (s["object"], s["modifier"], s["slot"]) == owner and s["errors"]]
    if len(chosen) != 1:
        return report, None
    return report, bt.plan_cache_repair(source=source, donor=donor, output_dir=output_dir,
                                        manifest=manifest, slot_ids=chosen, timeout=30)
```

- 例如 `owner=("North", "Fabric", 0)`。多选须传非空、不重复的 `slot_ids` 列表。所有槽的 `errors` 为问题帧总数，分页只影响 `items`。计划返回各槽 `selected`、拟修帧数 `count` 和未选问题帧数 `remaining`。供体须整包一致。
- 按上一节的 `make_copy` 执行并单独保管每一步的 `recovery`。**若 complete 为假，禁止回放**。可用该部分修复包作为下一次预检的 source 并指定另一个新目录。未选槽逐字节保留，原本缺失的帧仍缺失。恢复仅回退对应副本本次修复的帧，任一槽外改都会阻断撤回。
- 最多 32 个槽，4096 帧和 64 MiB 为每个包的合计上限。仅接收普通本地、步长 1 的已烘焙命名布料磁盘缓存。文件名冲突不会自动改名。非活动槽的 `outdated` 标志会保留，需独立回放验证。参见[实测与限制](../docs/PHASE_EIGHT_SLOTS.md)。

## 缓存帧段与非连续回放预检

`plan_cache_playback` 可在普通 Python 里对照旧版单槽清单或新版多槽清单。不会启动 Blender、加载文件或切帧。不同槽无共同帧时，也可用 `cache_slots_manifest` 建单。仍要求每槽自己帧段内的工程与缓存完整。

```python
import BlenderTools as bt

def check_seek(directory, manifest):
    return bt.plan_cache_playback(directory=directory, manifest=manifest,
                                  frames=[16, 12, 8, 11, 12, 12, 19, 22, 24],
                                  offset=0, limit=20, timeout=30)
```

- `frames` 为 1 至 4096 个整数或有限小数帧，范围 −1048574 至 1048574。保留顺序与重复值，整数值如 `10.0` 按整数处理。按请求步分页，`step` 从 0 开始，`delta` 相对整条序列的上一步。`motion` 新增 `SUBSTEP` 表示前进不足一帧。
- 用 `slots` 对照 `slot_id` 与具体归属。`windows` 按帧段起止切分闭区间，仅表示时间覆盖。同一修改器的槽仍须分别回放。每步 `states` 区分 `BEFORE_START`、`AFTER_END`、整数帧 `MATCH`、子帧两侧状态及包检查中的三类帧错误。`risks` 提供最近的前后匹配帧，槽末帧缺失或损坏时对后续请求提示 `END_FRAME_UNAVAILABLE`。
- 每槽 `start_error`、`end_error` 对照端点，`gap_count` 统计连续不可用的区段数，`gap_sample` 返回前 8 段。区分首段 `HEAD`、内部 `INTERIOR`、末段 `TAIL` 和整槽 `ALL`。相邻的缺失、头错误和摘要不符会合并为一段，逐文件原因查 `cache_package`。
- 例如 `frames=[9, 9.25, 10.5, 10.5, 9.75]`。子帧返回 `bracket`。第 9.25 帧位于第 9、10 帧之间，槽内两个文件都匹配时为 `BRACKET_MATCH`，任一异常时为 `BRACKET_GAP`。按 `risks[slot_id]["unavailable"]` 查两侧问题文件，`prior_match`、`next_match` 可跨过整个缺口。按传入时刻判断，未模拟宿主时间舍入。见[缺口与子帧对照](../docs/PHASE_EIGHT_GAPS.md)。
- `error_count` 是整包问题文件数，`counts` 按请求步和槽计数，包含重复请求。`complete` 核对整包，即使请求路径避开故障也不能放行残包。`MATCH` 只表示对应文件通过核对。邻帧仅供排查，无法据此确定宿主读盘、插值、保持或重算。参见[实机对照](../docs/PHASE_EIGHT_RANGES.md)。

## 点缓存影响与失效预检

两个入口均支持 `batch`，只出报告，不写入、不预留、不烘焙。可传 `offset` 和 `limit`（1 至 100）。范围和磁盘风险在分页前计算，`entry`、`target` 和 `disk.conflicts` 是本次完整清单的序号，不可跨次当作身份。

```python
import BlenderTools as bt

world = bt.plan_cache_impact()  # 默认当前刚体世界的活动槽
first = bt.plan_cache_invalidation(inspect_content=True, timeout=30)
if first["ok"]:
    baseline = first["data"]["snapshot"]
    # 同进程、同场景、同文件，稍后以相同磁盘检查模式比较
    later = bt.plan_cache_invalidation(baseline=baseline, inspect_content=True, timeout=30)

def cloth_scope(cloth_row):
    return bt.plan_cache_impact(object_uid=cloth_row["object"]["uid"],
                                modifier_uid=cloth_row["modifier"]["persistent_uid"])
```

- `cloth_row` 来自 `bt.cloth()` 的 `data.items`。可再传 `slot` 指定槽序号。备用槽会报 `INACTIVE_TARGET`。默认目标不存在时返回 `NO_TARGET`。目标以外的活动点缓存列为潜在连带项，刚体指向布料标注 `BAKE_RISK`，反向标注 `EVALUATION_RISK`。其余组合不推断。节点缓存单列，其他场景的独立磁盘槽参与路径对照。
- `plan_cache_invalidation` 的 `changed` 比较时钟和重力、刚体世界、系统设置、布料、基础几何与局部变换、固定组权重、缓存布局、宿主标志和磁盘清单。逐槽查 `risks`，同时看 `is_baked`、`is_outdated` 与 `is_frame_skip`。首次没有基线时 `compared=False`。快照用于同会话变化检测，重开后请重新取基线。
- 默认检查本地已保存工程中有明确名称、步长为 1 的普通布料点缓存，按名称、帧及缓存索引核对文件。`inspect_content=True` 额外读取文件头及 SHA-256。名限 1 至 48 位英数字、下划线或连字符，帧 1 至 999999，索引 0 至 99。最多 4096 个候选文件、4096 项目录清单、64 MiB 内容预算。重定向、外部缓存、布局不明、文件不安全或超预算均提示风险。未验证压缩数据语义。
- **遇到 `UNBAKED_DISK_FILES_AT_RISK`，切换或重开工程前先在宿主管理目录外核对独立备份。** 实测重开会删除未烘焙槽同名文件。空风险列表不授予执行许可，也不证明能够回放。不要在用户文件试切刚体世界磁盘缓存。[实测范围与限制](../docs/PHASE_EIGHT_CACHE.md)。

## 物理模拟与缓存只读检查

在 Blender 主线程调用。前四项默认检查当前场景，可按 `object_uid` 筛选。第五项必须指定对象。均支持 `offset` 和 `limit`（1 至 100），从 `data.next_offset` 继续。多个条目可能属于同一对象。

```python
import BlenderTools as bt

def inspect_simulation(uid):
    return bt.batch([
        {"tool": "physics"},
        {"tool": "cloth", "args": {"object_uid": uid}},
        {"tool": "hair"},
        {"tool": "simulation_caches", "args": {"object_uid": uid}},
        {"tool": "simulation_result", "args": {"object_uid": uid, "limit": 8}},
    ])
```

- `physics` 返回重力、帧率、单位比例、RNA 能力、刚体世界与逐系统条目。刚体的集合归属、启用、运动学设置分别判断。部分系统仅标出修改器。
- `cloth` 返回质量、刚度、碰撞、固定组及原网格正权重顶点数。编辑模式不统计权重。正权重数量不能直接证明固定效果。
- `hair` 分开列出 CURVES 的原曲线、点、表面和 UV，粒子毛发的设置、种子及动力学开关，以及发射器配置。
- `simulation_caches` 按所属世界、对象、修改器与槽定位。指定世界集合内对象时包含对应的世界级缓存。用 `active` 判当前槽。保留烘焙中、已烘焙、过期及跳帧各标志。摘要优先提示进行中、过期、跳帧。时间范围仅按场景帧加子帧比较。路径为原始配置，未探测磁盘。几何节点条目仅报告配置及 bake_id。
- `simulation_result` 读当前视图层已有依赖图的世界矩阵及求值网格顶点或曲线点。索引属于求值数据。传 `particle_system="系统名"` 改读求值粒子位置或毛发键首尾原生坐标。没有可用求值副本时返回错误。时间是查询时的场景时钟，依赖图可能尚未刷新。

这些入口不切帧、不触发烘焙或清理。缓存返回 `playback_verified=False` 表示没有做回放试验。遇到过期、跳帧或不确定状态时，在独立副本逐帧对照。见[实机差异](../docs/PHASE_EIGHT_PHYSICS.md)。

## 独立副本烘焙与恢复

仅在另起的、未保存的临时实例中执行。后台示例要求已选中唯一的活动网格，已设 CPU Cycles、RGB8 PNG，两个有面的材质槽共用一张活动目标图。目录须已存在且为本地绝对路径。多个目标按槽首次出现顺序各给一个新文件名。

```python
import BlenderTools as bt

def bake_atlas(object_uid, output_dir):
    p = bt.plan_bake_execution(object_uid=object_uid, output_dir=output_dir,
                               uv_layer="Atlas", filenames=["atlas.png"], timeout=60)
    if not p["ok"] or not p["data"]["ready"]:
        return p
    return bt.bake(plan=p["data"], timeout=60)
```

查看 `data.report` 与 `data.blockers`。只读预检不占目录，执行时重算整个计划。旧的 `plan_bake` 仍只做检查。默认执行自身 EMIT，限定静态网格、根层材质树和已加载的本地图像。独立后台还支持按高模对象 UID 向低模投射切线法线和 AO。高模或低模带受支持的静态修改器时，传 `geometry_source="EVALUATED"`，检查求值后的材质槽和 UV。详见[投射条件与结果核查](../docs/BAKE_PROJECTION.md)。目标是全新图像，源图保持原样。保存到独占暂存目录，恢复后再交付，成功时检查 `data.restored`、`files` 与 `delivered`。

- 另起 `--factory-startup` 工厂窗口时预检显式传 `interactive=True`。若 `bake` 返回 `data.status == "RUNNING"`，保留 `data.job`，让出主循环，稍后在同一模块实例调用 `bt.finish_bake(job=job, timeout=60)`。仍在运行就等下一轮。按 Esc 后也必须收尾。不要忙等、重发、切换文件或卸载模块。
- 出错查 `error.details`。遇到 `RESTORE_CONFLICT` 先核对并由改动者解除冲突，再用 `bt.restore_bake(token=details["recovery"])` 只恢复副本现场。已开始清场的 `RESTORE_FAILED` 须人工核对。
- 保存中断保留非空暂存，未交付。若交付阶段中断，核对 `staging`、`delivered` 与 `remaining`，解决路径冲突且现场一致后，凭返回的 `resume` 调用 `bt.resume_bake(token=details["resume"])`。只补交，绝不重烘。已交付文件不能被替换。
- 凭据只在原进程同一模块实例有效。超时不能抢占同步操作符，后台 Ctrl+C 也不能可靠判定取消。需要可验证取消时用独立窗口。见[实机结果与边界](../docs/PHASE_SEVEN_BAKE_EXECUTION.md)。

## 烘焙只读预检

`plan_bake` 检查当前场景中的一个原始网格。首批范围为 CPU Cycles、自身表面 EMIT、材质根树活动图像纹理和独立新图。通过时 `ready=True` 表示满足已检查的副本条件。**原图一律保留，工具不会烘焙、加载缺图、写文件、改变选区或切换 UV。** 结果不能传给 `model`。

```python
import BlenderTools as bt

def inspect_bake(mesh_object_uid, existing_directory):
    return bt.plan_bake(object_uid=mesh_object_uid, uv_layer="Atlas",
                        output_dir=str(existing_directory), inspect_pixels=True,
                        limit=5, timeout=30)
```

1. 传入网格**对象** UID。先核对 `ok`，再读 `data.ready`、`blockers` 和 `warnings`。检查 `context` 的引擎、设备、模式、选择、当前烘焙设置和操作符条件。`bake_options` 是隔离样例显式使用的参数，含清空新图与零边距，切勿直接对原图执行。
2. `uv_layer` 省略时采用渲染 UV。`uv` 分开列出活动层、渲染层与目标，诊断非有限、越界、退化和镜像。`plan_bake` 不判定重叠。求值投射会检查低模自身的岛间重叠，多个对象共用图集时还需用 `uv_overlaps(object_uids=..., source="EVALUATED")` 另查跨对象重叠。编辑模式不读过期面数据，带渲染修改器时阻止按原始网格直接判断。
3. `slots.items` 按槽号列出 OBJECT 或 DATA、底层和有效材质、分配面数、根树活动节点、目标 UID 和阻断原因。最多 32 个槽，空槽、非图像节点、未选中的活动节点或目标参与着色均保守拦截。多槽可指向同一图。
4. `mesh_users`、`materials`、`images` 区分网格使用对象、材质引用及图像的节点实例。用 `limit` 限制每组证据数量。可用 `material_users` 和 `texture_dependencies` 分页追查。后者扫描全文件材质，`reference_warnings` 可能来自其他材质，不能据此断言没有其他引用。
5. `images` 报告已有缓存、未保存像素、打包、外部文件状态和颜色空间。默认不读像素。`inspect_pixels=True` 仅核对已载入的普通图，整次最多 4194304 个浮点分量。均匀图也受保护。缺失、未加载及不支持的多图块等目标不得直接通过。
6. 省略 `output_dir` 只评估内部图像。指定时使用现有本地绝对目录，可传 `filenames`，按不同图像首次出现的槽顺序一图一名，默认从 `bake_001.png` 开始。拒绝路径跳转、重名、已占用及权限未知。目录权限只反映检查时刻，不预留文件名，也不保证磁盘空间、配额或后续写入。带路径报告只留本地。

见[独立后台烘焙验收](../docs/PHASE_SEVEN_BAKE.md)。

## 视口检查与临时取景

`viewports(frame=5)` 只预测第 5 帧的相机标记，当前画面与实际场景读数仍取当前时刻。可按 `offset`、`limit` 分页查询当前交互窗口。后台会返回空视口列表。逐项核对 `view_id`、区域尺寸、`settings`、锁定和 `risks`，不要用区域序号定位写入。

| 字段 | 含义 |
|---|---|
| `active_object`、`render_camera` | 当前视图层的活动对象和场景的渲染相机 |
| `prediction` | 指定帧的标记预测，同帧重复绑定见 `conflict` |
| `bound_camera`、`viewing_camera` | 绑定相机和正在透过其取景的相机。自由视图只保留绑定 |
| `viewport_render_camera`、`local_render_override` | 从该 3D 区域调用静帧渲染时的相机候选，以及局部绑定是否与场景不同 |

**先查调用所在的编辑器。** 本机构建从 3D 区域调用渲染，局部相机可在自由视图中继续影响输出，显式 `use_viewport=False` 也未消除这一差异。需要跟随场景时使用 `SCENE` 并复查。视口缩放和平移影响预览，不改相机数据。

```python
import BlenderTools as bt

def inspect_window():
    return bt.viewports(frame=5, limit=10)

def prepare_local(view_id, camera_uid):
    return bt.plan_viewport(view_id=view_id, mode="LOCAL", camera_uid=camera_uid,
                            zoom=10, offset=[0.1, -0.05])

def apply_checked(plan_data):
    return bt.apply_viewport(plan=plan_data)

def restore_checked(recovery):
    return bt.restore_viewport(token=recovery)
```

- 只在获授权的交互副本使用写入口。用 `cameras` 查相机**对象** UID。核对预检的 `before`、`after`、`viewport_render_uid` 与 `local_render_override` 后，传入完整 `data`。单个视口同一时间只保留一项调整。
- `LOCAL` 和 `SCENE` 可设 `zoom`（−30 至 600）及二维 `offset`（分量 −1 至 1）。`PERSP`、`ORTHO` 保留原绑定，可设自由视图 `lens`（1 至 250 毫米）、正距离 `distance` 和三维中心 `location`。
- 成功后保存 `data.recovery`。等待重绘后再读视角，结束时显式恢复并再次复读。仅原进程、原包实例、原窗口与原视口。若出现 `RESTORE_CONFLICT`，先核对外部变化、帧、标记、选区与工作区，保留原凭据。视口已销毁时不能向新区域套用旧凭据。
- 工具不渲染、不保存、不切帧。拒绝播放中、渲染中、锁定、四分视图和局部隔离视图的调整。局部隔离视图与局部相机是两个独立设置。见[实机对照](../docs/PHASE_SEVEN_VIEWPORT.md)。

## 单帧预检与可恢复渲染

仅在获授权的独立、未保存后台场景执行。先用 `render_settings` 确认相机、场景 UID 和当前帧。传入现有本地父目录下的全新绝对目录。预检不建目录、不渲染。计划与回执含绝对路径，仅在本地保留。

```python
import BlenderTools as bt

def inspect_still(scene_uid, destination):
    return bt.plan_render_still(scene_uid=scene_uid, output_dir=str(destination))

def execute_checked_still(plan_data):
    return bt.render_still(plan=plan_data, timeout=120)

def recover_conflict(recovery):
    return bt.restore_still(token=recovery)
```

- 先确认预检 `ok` 与 `data.ready`，核对 `blockers`、`source_risks`、`size`、`frame`、`camera`、`copies`、`formats` 和 `expected`。原路径风险单列，实际只向新目录交付。`output.filenames` 包含未接线和静音项，`expected` 只列本次应有的文件。只传完整的 `data` 给执行函数。
- 成功自动恢复合成树和主输出路径，返回 `directory`、`restored` 及每个文件的尺寸、通道、位深、字节数和 SHA-256。执行会替换 Render Result，不能还原历史渲染缓存或文件脏标记。不会保存工程。
- 取消、超时和失败后先查 `error.code`、`error.details`。已进入暂存流程时检查 `started`、`restored`、`phase`、`staging` 与目标目录。非空暂存目录保留供核对。默认时限为 5 秒，运行时按任务量设置。同步渲染中不能靠超时抢占操作符。禁止盲目重发。
- 仅 `RESTORE_CONFLICT` 有待核对的场景冲突。保留 `error.details.recovery`，在同一进程和模块中确认外部变化已消除后传给 `restore_still`。该操作只恢复现场，成功后凭据失效。已经开始恢复却失败时人工核对原树、路径与副本。
- 本批支持对象模式 CPU Cycles、非负整数帧、单视图全幅 RGB 或 RGBA PNG。合成分支与主图同尺寸。实际读回、终止条件和限制见[验收记录](../docs/PHASE_SEVEN_STILL.md)。

## 短帧序列预检与续渲

沿用[单帧](#单帧预检与可恢复渲染)限制。传入**已有**本地绝对父目录和 1 至 32 个不同的非负整帧，按列表顺序执行。每帧独立目录，默认如 `frame_000002/main.png`，也可用同长度的 `names` 指定单层目录名。整批最多 512 张、合计 2.56 亿像素，另有单帧限制。

```python
import BlenderTools as bt

def inspect_sequence(scene_uid, parent, resume=None, source_id=None):
    return bt.plan_render_sequence(scene_uid=scene_uid, output_dir=str(parent),
                                   frames=[2, 4, 5, 7], resume=resume, source_id=source_id)

def execute_checked_sequence(plan_data):
    return bt.render_sequence(plan=plan_data, timeout=240)

def recover_sequence_conflict(token):
    return bt.restore_sequence(token=token)
```

1. 预检不切帧。核对 `data.ready`、`blockers`、`items` 的相机标记、目录、文件规格和状态。仅将完整、确认过的 `data` 交给执行入口。它会切帧，先全部求值再逐张调用单帧事务，最后恢复原帧与原相机。整批共享时限，同步渲染不能被时限抢占。
2. 保留成功的 `data.resume` 或停止时的 `error.details.resume`，核对 `rendered`、`skipped`、`restored` 和失败帧。若有 `recovery`，先在同一进程和包实例核对并撤回外部变化，再交给 `restore_sequence`。检查 `staging` 及 `cause` 中保留的文件。恢复不重渲或删除文件。
3. 确认现场恢复、旧任务已停止，再以相同参数和完整回执重新预检。只有 `MISSING` 可补，`COMPLETE` 跳过。无凭据占用、目录内缺文件或内容变化都阻止整批写入，不自动采信旧图。已有目录即使空也不补写。
4. 默认同进程。若需跨进程，首次就提供稳定的 `source_id`，由调用方核实场景、资产和依赖版本。构建、身份、配置、起始状态、父目录和逐帧求值摘要仍需匹配。摘要不能穷尽几何、材质、脚本和外部资源。回执由调用方本地保存，强杀导致回执丢失时需人工核对。

见[相机切换与真实中断实验](../docs/PHASE_SEVEN_SEQUENCE.md)。

## 文件交换只读预检

用 `exchange_formats` 确认本次进程的导入、导出入口，再用 `plan_export` 对照当前选区、绑定和采样设置。二者均可批量调用，不执行格式算子、修改选择、切帧或写文件。预检报告没有写入凭据，不能交给 `model`。

```python
import BlenderTools as bt

def compare_exports():
    formats = ("FBX", "GLTF", "GLB", "USD")
    result = bt.batch([{"tool": "exchange_formats"}] + [
        {"tool": "plan_export", "args": dict(format=f, scope="SELECTED", sample_step=1)}
        for f in formats
    ])
    if not result["ok"]:
        raise ValueError(result["error"])
    print(result["results"][0]["data"]["items"])
    for step in result["results"][1:]:
        p = step["data"]
        print(p["format"], p["status"], p["blockers"], p["warnings"])
        print(p["types"], p["roots"], p["sampling"], p["channel_counts"])
    return result
```

**范围与身份**

- `scope="SELECTED"` 为当前视图层选区。`VIEW_LAYER` 检查整个视图层。`HIERARCHY` 必须传本次根对象的 `root_uid`，按父子树取范围。三种方案均按仅导出选中对象的选项核对，`SELECTION_MISMATCH` 表示范围与当前选区不一致。预检不会隐式带入父级、绑定骨架或实例。遗漏父级、骨架或被排除的后代会阻止通过。
- `root_bone` 是骨架内用于核对运动的顶层骨名，不会裁剪其他骨骼。多根时显式指定并检查 `MULTIPLE_ROOTS`。`root_keys` 按绑定槽的根骨曲线标量键计数。`items` 给出原始几何数量、骨架与材质依赖、形态键和动画归属。`offset`、`limit` 只限制显示页，范围诊断与 `channel_counts` 始终覆盖全部对象。`scope_id` 只核对成员身份，不跟踪属性和动画变化。
- `BLOCKED` 表示有范围、上下文或选项冲突，`REVIEW` 表示仍有风险要核对，`CLEAR` 表示所查字段未发现风险。三者均不能证明导出或复读保真。`profile.exporter` 与 `profile.importers` 分开报告注册和 `poll`，`dynamic` 表示静态 RNA 未提供枚举。`sidecars` 表示本批无纹理样本预期的必需附属文件，其他内容仍须查外部资源。

**坐标与时间**

- 源以 Y 前、Z 上描述。`axis_forward` 和 `axis_up` 须同时给出且不共轴，可选 X、Y、Z 和对应负轴。FBX 预设 −Z 前、Y 上，应用场景单位并停用末端补骨、所有动作和 NLA 分段导出。`GLTF` 选择分离式，`GLB` 选择二进制，均按 Y 向上转换。USD 预设保留原轴、米制舞台，使用 `.usda`，关闭世界材质转换。可按各格式的 `profile.options` 核对实际参数。
- `animation` 默认为真。`start`、`end` 默认使用场景范围，显式给出后若不一致会提示冲突。`sample_step` 单位为帧，FBX 支持 0.01 至 100，glTF 和 GLB 接受 1 至 120 的整数并再检查本机构建限制，USD 动画仅支持步长 1。`sampling` 给出目标格点数、末端、实际帧率、采样频率和时长。`KEYS_OFF_GRID` 表示原键落在采样间隙，`END_OFF_GRID` 提醒末端不一定被采到。关闭动画时不生成时间格。
- 活动槽原键、NLA 和驱动不等同于最终姿势。`IMPORT_FRAME_OFFSET` 提醒检查接收端默认偏移。检查单位比例、非均匀缩放、隐藏状态、未覆盖的修改器和外部图像后，仍需在独立进程对齐时间复读。参见[四种格式实测](../docs/PHASE_FIVE_EXCHANGE.md)。

## 交换依赖与动作

使用本次查询得到的骨架和网格对象 UID。以下三类预检都能在 `batch` 中调用，仅读取当前场景。仅在需要检查外部纹理是否存在时传 `check_files=True`。

```python
import BlenderTools as bt

def dependencies(mesh_uid, rig_uid, fmt="GLB", check_files=False):
    return bt.batch([
        {"tool": "material_dependencies", "args": dict(object_uid=mesh_uid, check_files=check_files)},
        {"tool": "plan_animation_export", "args": dict(object_uid=mesh_uid, format=fmt)},
        {"tool": "plan_animation_export", "args": dict(object_uid=rig_uid, format=fmt)},
        {"tool": "plan_export", "args": dict(format=fmt, check_files=check_files)},
    ])
```

- `material_dependencies` 按材质槽和图像节点分页。`total` 计明细行，`materials` 和 `images` 在该对象内按身份去重。沿有效连接回溯活动输出，标记直接关联 `OUTPUT`、组内等不确定路径 `POSSIBLE` 与未接入节点 `UNUSED`。不会加载、渲染、打包或改写图像。已打包或生成图像无需匹配外部单文件。序列与未保存工程的相对路径需单独确认。`EXISTS` 只说明找到普通文件，不能证明可解码或与缓存相同。接入输出的纹理明确缺失时 `MISSING_TEXTURE` 阻断预检。
- 每行 `targets` 最多列 8 个有效、未静音的下游连接，含输出插口、下一节点类型、输入插口及该节点能否到达活动输出。`target_total` 为完整数量。这些连接无法保证导出器保留组内运算。
- `bt.material_dependencies(object_uid=mesh_uid, check_files=True, tile_offset=0, tile_limit=5)` 按图像分别返回 `image.tiles`。按已声明编号升序翻页，`tile_limit` 可取 1 到 100。只展开文件名中的单个 `<UDIM>` 或 `<UVTILE>`。按编号核对打包记录，其余块按需查文件。重复、未知编号或多视图标成不确定。主行仍用 `TILED` 或 `PACKED`，各块看 `items[].status`。未声明的图块不在检查范围内。
- `tile_total`、`missing_tiles` 统计当前对象全部图像的声明块数与明确缺块数。缺块按图像去重后也计入 `missing`。只有明确连接到输出的缺图会阻断 `plan_export`，其余路径告警。导出报告的 `dependency_counts` 跨对象累加，共享图像可能重复。`CHECK_TILE_TRANSFER` 提醒复读核对，详见[四格式实测](../docs/PHASE_FIVE_IMAGES.md)。
- 当前 FBX 预设复制外部文件且不内嵌。遇到打包图像，`plan_export` 提示 `FBX_PACKED_COPY_RISK`，严格的 `plan_clip_exchange` 会阻断，即使同名外部文件仍存在也无法据此确认内容一致。多图块另提示 `FBX_TILE_COPY_RISK` 或 `GLTF_TILE_UV_RISK`。后者适用于 glTF 和 GLB，需复核所有材质的 UV。
- `plan_animation_export` 按对象、数据和形态键所有者列出活动动作与 NLA 条带引用，含静音和未分配槽。`total` 计绑定，`action_total` 按动作 UID 去重，`slot_total` 按动作与槽去重。`key_range` 为槽的动作时间，`strip_range` 为场景时间。`disabled` 仅描述明确的关闭状态。`shape` 检查相对关系、遮罩、静音、驱动与绑定槽的原键，不求最终贡献。未绑定动作不计入。两项新入口均支持 `offset` 和 `limit`，每页 1 至 100 行，默认 20。
- `plan_export` 的 `dependency_counts` 汇总各对象的绑定、NLA、形态通道、外部与缺失图像数。共享图像在每个引用对象内各计一次。`items` 给出 `textures` 和 `clips` 摘要。详细动作预检描述默认场景策略，当前格式实际选项以 `plan_export` 的 `profile.options` 为准。`MULTIPLE_ACTIONS` 表示同一对象范围存在多个动作，场景采样不保证保留独立片段。
- FBX 遇到形态键时报告 `FBX_MODIFIERS_DISABLED`，预设在全范围关闭导出时应用网格修改器，需核实其他修改器。纹理使用复制模式，USD 生成相对贴图引用。glTF 和 GLB 默认合并场景动画，`gltf_split_objects=True` 会按对象拆分，接收端可能只激活其中一段。`gltf_native_axes=True` 关闭 Y 向上转换，仅用于核对源轴，不能指定任意轴。比例非 1 时关注 `CHECK_UNITS` 和 `VERIFY_PHYSICAL_SCALE`。参见[四种格式复读差异](../docs/PHASE_FIVE_DEPENDENCIES.md)。

## 可恢复的独立片段交换

`plan_clip_exchange` 只读检查当前选中的一个本地骨架和一个直接子蒙皮网格，包含外部纹理文件状态。每段用场景帧号指定，闭区间不能重叠或共用端点。可传 1 至 16 段，名称以英文字母开头，由英文字母、数字、下划线、短横线组成，最多 64 个字符，忽略大小写后唯一。预检核对片段是否由唯一的活动动作槽或普通 NLA 条带覆盖。读回 `clips` 中的 `action`、`slot`、`scene_range` 和 `action_range`，另查 `shape` 和 `correction`。

```python
import BlenderTools as bt

def plan_two_clips():
    response = bt.plan_clip_exchange(
        format="GLB",
        clips=[dict(name="First", start=1, end=9), dict(name="Return", start=11, end=19)],
        timeout=30,
    )
    if not response["ok"]:
        raise RuntimeError(response["error"])
    plan = response["data"]
    if plan["blockers"]:
        raise ValueError(plan["blockers"])
    return plan
```

`axis_forward`、`axis_up` 或 `gltf_native_axes` 描述校正前方案。导出方案统一为 −Z 前、Y 上。FBX 保留场景单位处理，其他格式临时将骨架根对象的位置和缩放乘以场景比例，场景比例置 1。`receiver` 是配套 Blender 复读入口与参数。尤其要注意 FBX 的 `anim_offset=0` 和 glTF、GLB 的 `bone_heuristic="TEMPERANCE"`。后者在本次两骨样本中避免默认导入造成骨长异常。其他骨架仍需复测。

**写入仅供独立、未保存的后台副本。** 在对应进程内重新预检。核实风险、校正方案和输出根目录后，单独执行。`output` 是新的本地绝对路径字符串，父目录须已存在。每个片段使用单独的子目录。`keep=False` 为默认值，实际导出、核对清单并清理，不做独立进程复读。`keep=True` 保留文件以便交付或验证。下面的函数在接收检查结束后清理，需传入实际的 `read_back` 函数。

```python
def check_and_restore(plan, output, read_back):
    reply = bt.export_clips(plan=plan, output=output, keep=True, timeout=120)
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    data = reply["data"]
    receipt = data["receipt"]
    try:
        return read_back(receipt["root"], data["clips"], data["receiver"])
    finally:
        restored = bt.restore_exchange(receipt=receipt, timeout=120)
        if not restored["ok"]:
            raise RuntimeError(restored["error"])
```

- `export_clips` 复核预检和源数据指纹，写入时临时改变范围、帧和变换，随即恢复。检查 `source_restored`。源场景恢复与输出清理分别进行。只把 `plan_clip_exchange` 返回的完整 `data` 交给此入口。编辑源动作或改变时间、选区后重新预检。
- `restore_exchange` 仅接受同一进程、同一包实例保留的完整 `receipt`，可在该进程内 JSON 往返。成功后回执失效。`BUNDLE_CONFLICT` 表示目录、文件或引用出现变化。`UNSEALED_OUTPUT` 表示中断时存在未核验输出。出现这些错误时检查保留现场，不要重发写操作或清空整个目录。恢复前核对整包，实际删除逐项执行，外部并发写入或进程崩溃时不保证原子性。
- 只支持单一骨架修改器、简单姿势通道和可选的活动相对形态键动画。默认保留场景整数帧求值和原帧号，不复制源曲线手柄、静音轨道或整个 NLA 结构。分片仍可能漏掉子帧峰值。请检查原键采样警告，并用[独立复读](../tests/README.md#片段交换与恢复实测)确认有效结果。详见[八个片段的物理误差](../docs/PHASE_FIVE_CLIPS.md)。

### 片段骨架和时间风险

`plan_clip_exchange` 在可执行的方案内增加 `review` 与各段的 `off_grid`。这部分仅读取原始数据，不切换场景时间。`REVIEW` 要求核对提示，`BLOCKED` 的方案不能导出。表中信息用于确定复读重点。

| 警告 | 读数字段 | 核对方法 |
| --- | --- | --- |
| `CHECK_BONE_TAILS` | `review.unequal_pairs`、`branch_count`、`branches` | 前者为父子静止骨长不等的对数。逐骨对照世界骨头、骨尾、长度及方向。蒙皮顶点一致时仍可能存在骨端偏差。 |
| `CHECK_ROOT_OFFSET` | `review.object_origin`、`offset_root_count`、`offset_roots` | 对象原点为世界坐标，根骨偏移按骨架局部静止头部统计。分别查绝对根位置与相对于片段首帧的位移。 |
| `CHECK_RECEIVER_FPS` | `review.fps`、`fps_base`、`fps_effective` | 源有效帧率为前两者相除。记录导入前后的接收帧率，核验文件秒数和接收端实际键范围。 |
| `CLIP_KEYS_OFF_GRID` | `clips[i].off_grid.pose`、`shape` | 每项 `count` 按通道键计数，`examples` 至多四个。比较 `action_frame` 与 `scene_frame`，条带按预检通过的线性时间映射计算，形态通道按场景时间计算。 |

分支及偏移根的名称各最多返回八项。预检统计片段内落在当前采样网格之外的原键。即使计数为零，曲线插值和骨骼旋转仍可能有键间偏差。默认按整帧采样，参见[原方案实测](../docs/PHASE_FIVE_VARIANTS.md)。

### 子帧采样与接收端校正

**导出端**沿用上面的流程。给 `plan_clip_exchange` 增加 `subdivisions=4`。可选 1、2、4、8，分别表示按秒校准后每帧采样的次数。省略或传 `None` 保持原方案。显式指定时查看下列数据。

- `review.fps_effective` 为源有效帧率。`clips` 各项含 `scene_range`、`file_range`、`seconds` 与 `sample_count`，末端计入。场景 11 至 19 帧在四倍网格对应输出 44 至 76 帧，共 33 次求值。`off_grid` 仍会提示更细的峰值。已有时间重映射、帧率或范围超限会阻止加密。
- `export_clips(..., keep=True)` 的 `data` 含 `handoffs`。给每个片段的接收进程传相应记录，如 `data["handoffs"]["Return"]`，以及主文件路径和 `data["receiver"]`。交接记录可以 JSON 往返，只有内容摘要，不能证明来源可信。`receipt` 留给导出进程，待复读完成后再清理。
- `handoffs` 单独携带叶骨米制长度和端点、静止骨头、层级、源时钟和文件指纹。主文件单独导入时仍可能丢失端点。请保留主文件名、片段目录名及相对依赖。

**接收端**在新的未保存后台进程，按 `receiver.name` 和 `receiver.options` 导入一个可信片段，确认新骨架和网格对象 UID。使用明确单位和对象模式。导入器可能重设时钟，先保持导入后的现场。预检只读。下面的 `measure` 由调用方提供，应在取样后恢复当前帧、子帧和选区。

```python
import BlenderTools as bt

def checked(reply):
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    return reply["data"]

def compare_clip(rig_uid, mesh_uid, handoff, filepath, measure):
    plan = checked(bt.plan_clip_conform(
        rig_uid=rig_uid, mesh_uid=mesh_uid, handoff=handoff,
        filepath=str(filepath), fps=60, fps_base=1.0, timeout=60))
    before = measure()
    kept = checked(bt.conform_clip(plan=plan, keep=True, timeout=120))
    try:
        corrected = measure()
    finally:
        checked(bt.restore_clip(token=kept["token"], timeout=120))
    return before, corrected, measure()
```

- `filepath` 是主文件绝对路径。预检核对片段及依赖、角色层级、静止位置与实际键位。`leaf.changes` 给出要调整的叶骨。`timing` 给出源与接收时钟、网格和目标边界。目标帧号为源场景绝对秒数乘以 `fps / fps_base`，可保留小数。校正修改接收场景速率和活动绑定，保留播放范围、当前帧号与静音 NLA 原件。按秒测量时应自行换算实际采样帧。
- `conform_clip` 默认真实试写再恢复。`keep=True` 保留每个目标动作的一份副本，必要时在独立骨架数据上沿现有方向调整叶骨长度。使用同一后台进程、同一模块返回的一次性 `token` 恢复。`STALE_PLAN` 时重新预检。`RESTORE_CONFLICT` 时先核实外部变化和副本引用，避免盲目重试。接收端恢复与导出文件回收相互独立。
- 仅支持本库配套选项生成和导入的简单单角色、无约束、独占骨架和网格、完整活动采样槽。拒绝驱动、活动混合条带和无法识别的时间网格。接收场景应独立，无其他播放内容。请核实对象确实来自该片段，核对全部骨尾与实际形变。见[误差与适用范围](../docs/PHASE_FIVE_FIDELITY.md)。

### 叶骨静止轴与键间误差

`plan_clip_conform` 的 `leaf.axes.bones` 按每根叶骨列出三项读数，`leaf.axes.maxima` 另列各项最大值和骨名。

| 字段 | 含义 |
| --- | --- |
| `angle_rad` | 源与接收端静止骨头指向骨尾的世界方向夹角，单位弧度。绕自身长轴的滚转不能由头尾方向判定 |
| `tail_error_m` | 当前静止骨尾到源端点的世界距离，单位米 |
| `projected_error_m` | 保持接收端骨头位置和轴向，恢复源长度后到源骨尾的预计距离，单位米 |

能否沿轴恢复取决于端点距离。即使长度一致，方向改变也可能让端点超出 `tolerance_m`（0.00002 米）。遇到这类 `CLIP_RIG` 错误，检查 `error.details` 里的骨名、角度和残差。请复核来源、坐标和骨轴，不要强行套用校正。

显式 1 倍也执行秒数校准并提供交接记录。用 `off_grid` 检查原键遗漏后，还需独立测量相邻采样时刻之间的实际姿势。即使 8 倍已覆盖全部原键，旋转和蒙皮在中点两侧仍可能偏离。参见[四档实测](../docs/PHASE_FIVE_INTERVALS.md)。

### 识别键间采样风险

`plan_clip_exchange` 在已通过基础预检的每个片段中提供 `sampling_risk.pose` 和 `sampling_risk.shape`。只查已绑定槽位，按场景区间裁剪，支持原先已接受的反向及缩放条带。不切帧、不求值、不增加导出键。

| 提示 | 检查方法 |
| --- | --- |
| `NONLINEAR_INTERPOLATION` | `nonlinear_segments` 按标量曲线统计与片段有正长度交集、动作左键插值不为 `LINEAR` 的区间，含常量、贝塞尔和缓动。`examples` 给出至多四个路径、分量、插值和实际场景范围 |
| `MULTI_AXIS_EULER` | `multi_axis_count` 按骨架动作中的欧拉路径统计。至少两个分量在相交区间的键端值有变化就提示，`euler` 最多列四个路径与分量索引。各分量可以在不同时刻变化 |

这些是复核提示。端值相同的贝塞尔仍可能在内部移动，单轴也能变速。`off_grid` 只判断原键时刻是否能落在导出网格上。即使计数为零，仍应对照源动画和接收读数，检查相邻采样点之间的运动，尤其是关键帧两侧和区间中点以外的位置。

[实机对照](../docs/PHASE_FIVE_PRECISION.md)中，不同的缓动曲线产生了相同的导入键。若目标是保留源运动，先核实匀速短弧是否适合该区间。只在接收端补偿四元数插值会改变键间路径，可能增大相对源动画的误差。

### 按源姿势与蒙皮误差补采

多轴旋转、缓动或局部变形峰值可能落在原键之间。已有源角色时，在独立后台给 `plan_clip_exchange` 传 `subdivisions=8` 和 `adaptive`。预检不切帧。`export_clips` 执行时先在原场景时钟实测姿势、形态和求值顶点，再导出均匀八倍文件。**文件和交接记录需要配套使用**。单独导入 FBX、glTF、GLB 或 USD 只能取得原八倍采样。

```python
import BlenderTools as bt

profiles = dict(medium=dict(angle_rad=.002, position_m=.00002,
                            skin_m=.00002, shape=.002, max_keys=128))
reply = bt.plan_clip_exchange(
    format="GLB", clips=[dict(name="First", start=1, end=9)],
    subdivisions=8, adaptive=profiles, timeout=60)
```

1. 核实 `reply`、`blockers`、`warnings` 和场景选区，按[分片交换流程](#子帧采样与接收端校正)导出。先用默认 `keep=False` 预演。读 `data["adaptive"]["medium"]["First"]` 的 `baseline`、`probes`、`inserted` 和 `triggers`。`before`、`after` 是基于实测姿势和顶点的源端重建误差，`model` 是用每个探测时刻自身的通道值重建时的残差。
2. 需要复读时，使用新路径并传 `keep=True`。将 `data["adaptive_handoffs"]["medium"]["First"]` 作为接收端 `plan_clip_conform` 的 `handoff`。对照组使用 `data["handoffs"]["First"]`。不要同时启用 `rotation_tolerance`。只传可信来源的记录，摘要不能证明来源。
3. 读 `timing.adaptive.inserted` 和 `scalar_keys`。接收端按绝对秒换算时间和静止坐标系，在校时后的独立动作副本上为根平移、各叶骨四元数及动态形态同步插入新键。对照原键、世界姿势和蒙皮，特别抽查**未参加选点**的时刻。保留时分别在接收、导出进程用 `restore_clip` 和 `restore_exchange` 恢复。

| 参数 | 范围或含义 |
| --- | --- |
| `adaptive` | 默认 `None`。1 至 4 档，或同时比较五种不同的邻键模式。档名与片段名采用相同规则。每档必须给出下列五项 |
| `angle_rad` | 世界完整旋转误差，弧度，1e−6 至 π |
| `position_m`、`skin_m` | 根位置与全部骨尾、蒙皮顶点的最大距离，各为 1e−6 至 1e6 米 |
| `shape` | 形态系数绝对误差，1e−6 至 10 |
| `max_keys` | 每档每片 0 至 256 个新增时刻。所有片段和档位合计不超过 32,768 个新增标量键 |

只支持纯平移单根、[最多两级旋转骨](#两级旋转骨链和近键时钟)、归一化顶点组线性混合蒙皮和至多一个无点组遮罩的相对形态。非零形态须有动画。要求静止坐标可换算、接收通道完整、线性、未锁定，原四元数符号连续。默认按 1/128 帧探测，每段含端点最多 32,769 个时刻，时刻数乘以顶点数与三倍骨数之和不得超过 100 万。源探测超限、模型不符或补采预算不足会中止，先确认现场与输出，勿自动重发。容限只约束探测时刻的模型误差。见[四格式实测与独立复核](../docs/PHASE_FIVE_ADAPTIVE.md)。

### 局部加密与独立残差复核

已有 `adaptive` 时，可在最弯曲的区间增加候选时刻。`local_depth` 默认 0，沿用全段 1/128 帧候选。设为 1、2、3 时，选中的区间分别按 1/256、1/512、1/1024 帧取候选。其余区间保持 1/128 帧。每两个相邻候选之间还会实测一次，用于独立复核。复核点从不用于决定选区或插键。

```python
import BlenderTools as bt

reply = bt.plan_clip_exchange(
    format="GLB", clips=[dict(name="First", start=1, end=9)],
    subdivisions=8, local_depth=3, require_independent=True,
    adaptive=dict(fine=dict(angle_rad=.0002, position_m=.000002,
                            skin_m=.000002, shape=.0002, max_keys=256)),
    timeout=60)
```

- 预检不切帧。调用 `export_clips` 后读 `data["adaptive"]["fine"]["First"]`。`local.regions` 列出从片段起点算起的八分之一帧区间编号，首个编号是 0。各档共享最严格的逐项选区阈值和全部读数。单独运行一个宽松档时，选区和新增键数可能与多档同跑不同。
- `probes` 是含首尾的候选数，`inserted` 是实际新增时刻数。`independent.count` 是额外复核数，两类求值合计共用单段预算。`independent.peak` 与 `frames` 分别记录每项的最大残差及其源场景帧号，`within` 表示四项是否同时满足该档容限。加密区按原容限的 7/8 选键，独立复核仍按原容限判定。
- `require_independent` 默认 `False`，复核超限时报告读数，仍允许导出。设为 `True` 要求 `local_depth` 非零，并在任一档任一段超限时以 `SOURCE_RESIDUAL` 拒绝整次导出。查看 `error.details` 中的 `clip`、`profile`、`options` 和 `stats`。预算不足会先返回 `SOURCE_BUDGET`，不保留部分结果。
- 选择保留时仍需将 `adaptive_handoffs` 中相应的单段记录交给接收进程。源端残差是用实测姿势和顶点检查插值模型的结果。导入后的时间精度、骨骼坐标转换和实际形变须再次复读。单独的文件仍是八倍均匀采样。参见[局部加密实测](../docs/PHASE_FIVE_LOCAL.md)。

### 源键提示与窄峰复核

对挤在两个采样时刻之间的尖峰，可在 `local_depth` 基础上加 `key_depth`。先用预检查看每段的 `key_hints`，再决定是否加密。

```python
import BlenderTools as bt

reply = bt.plan_clip_exchange(
    format="GLB", clips=[dict(name="Return", start=11, end=19)],
    subdivisions=8, local_depth=3, key_depth=3, sample_limit=4097,
    require_independent=True,
    adaptive=dict(fine=dict(angle_rad=.0002, position_m=.000002,
                            skin_m=.000002, shape=.0002, max_keys=256)),
    timeout=60)
if reply["ok"]:
    plan = reply["data"]
    print(plan["blockers"], [c.get("key_hints") for c in plan["clips"]])
```

- `key_depth=0` 默认关闭。1 加入落在 1/128 格外的源关键帧时刻。2 和 3 将含提示的每个 1/128 帧小区间按提示切开，分别二等分或四等分各段。所有时刻与曲率候选合并去重，按真实时间在保留键之间插值。提示仅用于定位，通道值来自依赖图实测。提示可能不被选为新增键。
- 骨架按片段实际绑定槽读取。普通单次 NLA 条带按偏移、缩放和反向设置做逆查，再正查核对。形态活动动作直接用场景时间。重复、动画时间、多条带混合等仍受交换预检限制。无法精确表示的新增时刻或中点返回 `FRAME_PRECISION`。
- `key_hints.pose`、`shape` 和 `count` 分别统计骨架、形态和两者合并去重后的格外时刻。`examples` 最多八项，示例含动作帧和场景帧。`minimum_samples` 是每段至少需要的候选加独立中点数，曲率加密可能继续增加。自定义 `sample_limit` 需开启局部探测，上限和默认值均为 32,769。低于下限时预检列出 `SOURCE_SAMPLE_LIMIT`，实际求值预算超限也会在写文件前停止。`max_keys` 仍是每段每档新增时刻上限。
- 导出后查看 `adaptive[档名][片段名]` 的 `hints.keys`、`hints.frames` 和 `hints.limit`。前两项分别是映射后的格外源键和扣除已有局部候选后额外实测的候选。按最终候选之间的中点复核，旧中点可能成为新候选或被替换。
- `require_independent=True` 约束源端实测中点。接收端在另一时钟上取样，快速变化的通道在键附近仍可能超差。见[四格式窄峰对照](../docs/PHASE_FIVE_HINTS.md)。

### 交接前的时钟预警

用 `receiver_fps` 和 `receiver_fps_base` 声明预期接收时钟。两者是整数帧率与基数，有效帧率是前者除以后者。基数默认为 1。省略接收时钟时，源端沿用原预检。预警只读，不切帧、不替接收端设置帧率。

```python
import BlenderTools as bt

reply = bt.plan_clip_exchange(
    format="GLB", clips=[dict(name="Return", start=11, end=19)],
    subdivisions=8, receiver_fps=60, receiver_fps_base=1.0,
    adaptive=dict(fine=dict(angle_rad=.0002, position_m=.000002,
                            skin_m=.000002, shape=.0002, max_keys=256)),
    local_depth=3, key_depth=3, sample_limit=4097, require_independent=True)
if reply["ok"]:
    plan = reply["data"]
    print(plan["blockers"], plan["warnings"])
    for clip in plan["clips"]:
        print(clip["name"], clip.get("timing_risk"))
```

`clips[].timing_risk` 分列 `pose` 和 `shape`，无形态动画时后者为空。示例最多四条，优先列键距短的段。以下半径和偏移均换算到源场景帧。每条标量曲线分别计数，多个通道在同一时刻变化会计多次。

| 警告 | 含义和核查方法 |
| --- | --- |
| `KEY_NEIGHBORHOOD` | 在本机构建上用约 0.0001 动作帧估计近键取值范围。`source_radius` 在 NLA 上乘条带缩放，形态用独立活动动作。`target_radius` 乘源与接收的有效帧率比。任一半径达到原键距的 1% 就计入 `narrow_segments`。复查示例的起点、终点及两侧。 |
| `KEY_CLOCK_MISMATCH` | 短段中两端半径相对差超过 0.000001，计入 `mismatched_segments`。检查哪个通道使用条带时钟。 |
| `FRAME_ROUNDING_RISK` | `max_rounding` 估计片内原键投影到目标单精度后的最大时间偏移。`max_half_ulp` 估算动作、场景、目标三种时间的最大半个浮点间距。某段半间距达到键距的 0.01% 或任一估算半径时计入 `rounding_segments`。即使原键时间精确，附近的请求也可能合并。 |
| `RECEIVER_GRID_RISK` | `grid_safe` 为假。目标帧号或均匀网格间距超出配套接收工具的安全范围。另查导入器实际使用的时钟。 |

开启 `adaptive` 且指定接收时钟后，`export_clips` 在选点后核对新增键及相邻保留键。查看返回数据的 `handoff_risks[档名][片段名]`。`plan_clip_conform` 对补采交接按本次真实请求重新计算 `timing.adaptive.timing_risk`。这里的 `scene_frame` 是源帧，`target_frame`、`gap` 和 `rounding` 均为目标帧，分别表示预期存键帧、距最近邻的间隔和存储偏移。

- `INSERT_NEIGHBORHOOD` 和 `INSERT_ROUNDING_RISK` 分别标记相对间隔过小和单精度半间距过大。`narrow`、`rounding` 统计受影响的新增时刻。`examples` 最多展示四个键距最小的时刻。
- `INSERT_PRECISION_RISK` 与 `precision` 提醒存储偏移超过 0.0001 目标帧或间隔不超过 0.0001 帧。接收端仍会检查实际网格和补采键，精度不足时以 `FRAME_PRECISION` 拒绝。
- 源端的风险报告不会阻断导出。建议在交接前检查新增键和原键的两侧，按实际目标时钟复读骨尾、根位移、形态和蒙皮。加密会引入新的近键区间。阈值是本批筛查用的经验设置，[四格式实测](../docs/PHASE_FIVE_NEAR.md)给出适用范围。

### 固定预算的邻键修正

在开启源键提示并知道目标时钟后，可用 `neighbors` 选择是否削减补采和修正残差。省略该项时沿用原选键逻辑。可请求一至四档、前五档或前六档完整对照，也可同时请求全部七档。

```python
import BlenderTools as bt

limits = dict(angle_rad=.0002, position_m=.000002, skin_m=.000002,
              shape=.0002, max_keys=40)
profiles = {mode.lower(): dict(limits, neighbors=mode)
            for mode in ("AUDIT", "PRUNE", "CORRECT", "PROTECT", "SELECT", "EDGE", "WINDOW")}
reply = bt.plan_clip_exchange(
    format="GLB", clips=[dict(name="First", start=1, end=9)],
    subdivisions=8, adaptive=profiles, local_depth=3, key_depth=3,
    sample_limit=3584, receiver_fps=60, require_independent=True, timeout=60)
if reply["ok"]:
    plan = reply["data"]
    print(plan["blockers"], [clip.get("key_hints") for clip in plan["clips"]])
```

| 模式 | 返回的补采方案 |
| --- | --- |
| `AUDIT` | 保留原选点结果，估算接收时钟下原键和初选键两侧的残差。 |
| `PRUNE` | 依时间顺序试删初选补采。保护八倍原键和已入选的格外源键。合并后复核候选、邻点峰值和按容限归一化的误差。 |
| `CORRECT` | 先执行相同的削减，再从共同采集的邻点中试加单点或同侧成对点，优先选择每个新增时刻带来较大误差降幅的方案。 |
| `PROTECT` | 逐个保护旧中点，额外检查接收时钟误差。在近键斜坡补读，留出独立邻点后试删和局部修正。 |
| `SELECT` | 在保护档键数内比较多组局部选点，按接收时钟检查平台边缘和区间峰值。 |
| `EDGE` | 在 `SELECT` 实际补采键数内收窄过渡，长平台可将外侧探测值用于新增的对称键。 |
| `WINDOW` | 限定在 `EDGE` 实际键数内，用接收动作副本上的局部时间限制恢复平台，试删区间内的辅助键。 |

- 需要 `subdivisions=8`、`local_depth`、`key_depth` 和 `receiver_fps`。同次请求中的各档都要给出 `neighbors`，四项容限和 `max_keys` 须一致。初选和最终的补采时刻都不能超过 `max_keys`。修正可以使用剩余额度，最终键数可能超过初选。
- `sample_limit` 计每段不同的源求值时刻。`key_hints.minimum_samples` 是候选与中点的最低开销。`neighbor_reserve` 是额外邻点开销上界，曲率加密另计。实际读数去重后超限时返回 `SOURCE_SAMPLE_LIMIT`，不会截掉部分邻域继续写文件。
- 导出后查 `adaptive[档名][片段名].neighbors`。`seed` 和 `added` 是初选及局部新增源帧，`removed` 是削减数。`count` 是额外邻点数，`total` 包含原候选、独立中点和邻点。`peak`、`rms`、`within` 只描述这些邻点在目标时钟模型下的结果。`triggers` 按省略每个最终补采键时该处相对容限最大的误差项计数。
- `require_independent=True` 检查原中点的连续插值。保护档还检查修正后原中点与独立邻点的接收时钟模型。任一超限时以 `SOURCE_RESIDUAL` 阻断导出。`False` 允许带超差报告的对照实验。交付前仍须复读实际形变。
- 将选定的 `adaptive_handoffs[档名][片段名]` 与对应文件一起交接。`plan_clip_conform` 必须指定相同的目标有效帧率，换钟须重新规划。写入仅面向通过检查的后台动作副本，仍用 `restore_clip` 和 `restore_exchange` 分别恢复。见[四格式实测与局限](../docs/PHASE_FIVE_REDUCE.md)。

### 保护原中点并留出独立邻点

`PROTECT` 适合原中点精度需保持在既定容限内的片段。若只导出这一档，使用 `adaptive={"protect": dict(limits, neighbors="PROTECT")}`，保留上述时钟、原键提示和局部采样参数。若同时比较多档，严格模式会在任意一档的复核失败时阻断整次导出。

1. 对每个原中点分别算连续插值和接收时钟下的初选误差。以后每次试删或试加，每一项均不得超过该时刻初选误差与该项容限的较大者。容限内允许变化。原中点不能插成键。
2. 当初选键或八倍原键到单侧最近的原中点不超过 10/32768 源帧时，在距离的四分之三处补读。它可与平台上的采样点一起调整斜坡。`sample_limit` 包含这些去重后的额外时刻。旧三档继续复用原有邻点，保护档的 `neighbors.total` 为同段四档合用的总次数。
3. 距上述中心正负 3/32768 源帧的额外邻点单独留出。即使同时属于其他中心的候选，也不参与保护档的删键、插键和评分。最终 `neighbors.peak` 与 `rms` 统计全部额外邻点，包含留出点。
4. 检查 `neighbors.guard`。`before` 和 `after` 分别为原中点在初选与保护后的接收时钟估计，`holdout` 为留出点的独立复核。每组给出 `count`、`peak`、`rms` 和 `within`。该档的 `independent` 沿用旧字段名，表示原中点的连续插值复核。它已参与保护，不能再视作独立证据。

[实机对照](../docs/PHASE_FIVE_PROTECT.md)中，两倍反向 NLA 的近键平台保住了原中点精度，仍有邻域峰值超差。切换接收时钟需要重新规划。

### 按接收时钟选择局部补采方案

单独请求 `adaptive={"select": dict(limits, neighbors="SELECT")}` 即可在内部建立保护档基线。以下参数沿用上节的 `limits`。按实际接收时钟填入帧率和基数。导出仅在独立后台临时副本运行。

```python
selected = dict(limits, neighbors="SELECT")
reply = bt.plan_clip_exchange(
    format="GLB", clips=[dict(name="First", start=1, end=9)],
    subdivisions=8, adaptive={"select": selected}, local_depth=3, key_depth=3,
    receiver_fps=120, receiver_fps_base=1., sample_limit=3456,
    require_independent=True, timeout=60)
if reply["ok"]:
    for clip in reply["data"]["clips"]:
        print(clip["name"], clip.get("key_hints"))
```

1. `SELECT` 复用 `PROTECT` 的初选、删键、双时钟中点约束及独立留出点。只有八倍原键和入选的格外源动作键可触发额外采集。距离最近原中点不超过 10 步的一侧，在原键与该中点之间尝试补读 2.25、3.25、3.75、4.25 步，步长为 1/32768 源帧。去掉重复、不可精确表示和绝对奇半步时刻。
2. 先隔离这些新读数，复现保护档。固定试删后保留的键，用相同的扩展网格比较每个区间的不同选点。新键的直接取值范围若跨过估计的平台边缘，则跳过该位置。估计同时考虑姿势条带缩放和形态的活动动作。已有保护方案仍可回退。
3. 对参与选点的邻点，各指标峰值上限为保护档同区间峰值与容限的较大者。比较归一化误差平方和与最坏相对误差的平方，后者按区间读数数量加权。再按片段组合各区间方案，最终时刻数不超过保护档实际用量。只在至多 32 个邻点的区间尝试新组合，每区间最多试 4 个局部键。若条带缩短使估计的姿势平台半径小于 2.25 步，额外读数全部落在平台外侧，整段保留保护档选点并照常复核。
4. 交接前核对 `adaptive.select[片段名].neighbors` 中的 `total`、`added` 和 `guard`。`total` 包含全部新读数。各档自身的邻点集合有差别，比较时应在同一独立接收网格复读。已用来限制选键的原中点算保护集。独立留出点只在定稿后计算，另用绝对奇半步检查键间尖峰。
5. `PROTECT` 与 `SELECT` 同时请求时，原有 `platform_risks` 仍对照 `PROTECT`。单独请求 `SELECT` 时对照最终选点。预警衡量普通修正引起的原中点变化。即使没有预警，邻域仍可能超差。详见[实机比较](../docs/PHASE_FIVE_SELECTION.md)。

### 近键平台过渡修正

`EDGE` 适合检查快速接收时钟下的残差和经 NLA 拉长的姿势平台。以下示例沿用上文的 `limits`，在选中独立测试角色时预检。仅需新档时可只传 `edge` 一项。

```python
profiles = {m.lower(): dict(limits, neighbors=m) for m in ("SELECT", "EDGE")}
reply = bt.plan_clip_exchange(
    format="GLB", clips=[dict(name="Return", start=11, end=19)],
    subdivisions=8, local_depth=3, key_depth=3, adaptive=profiles,
    receiver_fps=240, receiver_fps_base=1., sample_limit=3584,
    require_independent=True, timeout=60)
if reply["ok"]:
    print(reply["data"]["clips"][0]["key_hints"])
```

1. 先在旧网格内复现 `SELECT`。在 `adaptive.edge[片段名].neighbors` 中，`limit` 是它的实际补采时刻数。另计新增探测成本，`total` 受 `sample_limit` 约束。示例中每段多读 46 个时刻，补采键数未增加。
2. 一个步长为 1/32768 源帧。接收直接取键半径短于半步且姿势平台未经压缩时，尝试用两点收窄过渡。若姿势平台接近原中点，尝试在中点两侧等距补键，外侧键采用相邻原探测点的实测值，并保留该探测点为伴随键。必要时移除代价较小的其他邻键。键距、预算、原候选、中点或邻域峰值不符合要求时回退。
3. `shifts` 按写入时刻列出 `[写入源帧, 取值源帧]`。仅对新补的外侧键换值，三个同步量为根位置、非根骨旋转和形态。接收时按原时刻写入动作副本，换值位置的误差仍与该位置的原始形变比较。需要所有新增键与同一时刻的源读数完全对应时，使用 `SELECT`。
4. 单独请求 `EDGE` 时，`platform_risks` 对照最终选点。多档时优先取 `PROTECT`，其次取 `SELECT`。`require_independent=True` 仍可因残差拒绝导出。另在接收动作上复读奇半步和错位细分点，两组只用于验收。有限探测无法保证全区间达标。见[四格式实测与限制](../docs/PHASE_FIVE_EDGE.md)。

### 接收端局部时间限制

针对反向条带把取值平台拉长、接收时钟直接取键范围缩小等情况，可显式请求 `WINDOW`。这个选项会在接收动作副本上创建 F 曲线修改器。只允许原本无修改器的受支持动作。需要保留纯线性键曲线时可选 `EDGE`。以下预检沿用上文的 `limits`，在独立后台样本上选中角色后使用。

```python
profiles = {m.lower(): dict(limits, neighbors=m) for m in ("EDGE", "WINDOW")}
reply = bt.plan_clip_exchange(
    format="GLB", clips=[dict(name="Return", start=11, end=19)],
    subdivisions=8, local_depth=3, key_depth=3, adaptive=profiles,
    receiver_fps=60, receiver_fps_base=1., sample_limit=3584,
    require_independent=True, timeout=60)
if reply["ok"]:
    print(reply["data"]["blockers"], reply["data"]["warnings"])
```

- 单独传 `window` 也会先复现 `EDGE`。导出后查 `adaptive.window[片段名].neighbors`。其中 `limit` 为上档的实际补采时刻数，`total` 沿用上档的源读数预算，`windows` 是 `[源中心帧, 带方向的半径倍率]`。负数表示中心左侧，绝对值限 0.5、1、2。每片至多 16 个单侧区间。原中点按初选和上一档分别保护。
- 接收端将 `adaptive_handoffs.window[片段名]` 交给 `plan_clip_conform`，核对 `timing.adaptive.windows` 的 `[起始帧, 结束帧, 锁定帧]`。仅在限定范围将求值时间固定到保留键。每个区间会在根平移、叶骨四元数及已绑定的形态值通道各添加一个 `LIMITS` 修改器。它们是接收端的附加开销，原交换文件不包含这些限制。
- `conform_clip` 默认预演并恢复。`keep=True` 时保留动作副本，须在同一进程模块用 `restore_clip` 及原令牌恢复。外部改动副本上的键或修改器后会拒绝覆盖。源端文件清理仍使用 `restore_exchange`。严格复核可因平台外的残差而拦截交接。详见[实测与限制](../docs/PHASE_FIVE_WINDOW.md)。

### 接收端窄峰斜坡修正

若局部补采后斜坡两侧仍有直接取键引起的跳变，可在接收端使用同一份 `WINDOW` 交接做两次预检。下面的 `request` 是已核准的 `plan_clip_conform` 参数，包含接收角色 UID、主文件路径、目标帧率及单片段的 `adaptive_handoffs.window` 记录。示例适用于确认源姿势条带为半倍缩放的片段。

```python
standard = bt.plan_clip_conform(**request)
adjusted = bt.plan_clip_conform(**request, ramp_scale=0.5)
if standard["ok"] and adjusted["ok"]:
    old = standard["data"]["timing"]["adaptive"]
    new = adjusted["data"]["timing"]["adaptive"]
    print(old["digest"] == new["digest"], new["ramp"])
```

- 省略 `ramp_scale` 时沿用原方案。活动动作填 1，简单 NLA 取源端 `plan_clip_exchange` 对应片段的 `scale`，仅支持 0.5、1、2，反向也用正数。形态曲线按场景时间处理。单片段交接不一定能辨别缩放，参数须与源设置核准。改变目标时钟须重新进行源预检。
- 只支持无换值的 `WINDOW`，以八倍原键及已保留的格外源键为端点。仅处理相邻间距大于 0.0004 且不超过 1/256 源帧的窄段，最多 16 段。使用前须确认这些区间具有相应近键平台和内部线性运动。任意缓动、混合约束或复杂 NLA 未验证。
- 在接收动作副本上以限定范围的常量生成器淡入，替代全通道时间限制。保留原键、原手柄及全部补采键。局部变化小的分量跳过，相邻段合并相同端点。平台覆盖原中点、键距不足、区间不匹配或修改器总数超出 1 至 256 时拒绝执行。
- 查 `timing.adaptive.ramp` 的源区间 `intervals`、通道数 `channels`、新旧数量 `modifiers` 和 `window_modifiers` 及安排摘要 `digest`。上层 `timing.adaptive.digest` 仍只标识写入键。源模型和 `timing_risk` 沿用原交接，修正效果需在接收端重读。
- `conform_clip` 默认预演恢复。需要测量时用独立未保存后台副本及 `keep=True`，在同一进程以 `restore_clip` 恢复。外部修改系数会阻止恢复。生成器仅存在于副本上，原文件无须改写。见[验收数据及开销](../docs/PHASE_FIVE_RAMP.md)。

### 宽峰与浮点时钟

在上面的 `request` 已确认为两倍反向条带、宽峰顶为源场景第 16.125 帧时，可分别预检完整方案和整数预览。

```python
options = dict(ramp_scale=2, pulse_centers=[16.125])
full = bt.plan_clip_conform(**request, **options)
preview = bt.plan_clip_conform(**request, **options, integer_preview=True)
if full["ok"] and preview["ok"]:
    a, b = [p["data"]["timing"]["adaptive"] for p in (full, preview)]
    print(a["digest"] == b["digest"], a["clock"], b["ramp"]["modifiers"])
```

- 仅在源动作已确认相邻两段为线性斜坡、拐点有近键平台时启用。用**源场景帧**指定 1 至 4 个严格递增的峰顶，间隔大于 0.25 帧。每个峰顶及前后 1/8 帧必须落在片内八倍原键上，区间内已有补采，且与窄峰分离。不要把条带动作帧或接收帧当成源场景帧。
- 同步处理原窄峰的时间舍入。`clock.intervals` 是附加的宽峰段，`transitions` 为窄峰时钟分段点数，`collisions` 为合并的源时间步数。时钟重合时只能折中。完整安排见 `clock.full_modifiers` 和 `clock.full_digest`，实际安排见 `ramp`。新增分段由修改器实现，不计入补采键数，完整方案上限 384 个修改器。
- 缺省使用完整方案。`integer_preview=True` 从同一方案剔除完全不含整数帧的修改器，仅用于接收端逐整数帧查看。子帧、动态模糊、变速或再导出均须恢复后重新规划完整方案。不要把预览结果用作交付验收。两档均沿用 `conform_clip` 与 `restore_clip` 的同进程恢复，见[四格式与播放器复测](../docs/PHASE_FIVE_CLOCK.md)。

### 源拐点与连续采样键

当导出网格在连续运动段内产生额外平台时，先核实源动作键及条带映射。仅知道导入键的位置，无法判断那里是否应该保持原值。用 `corner_frames` 逐骨指定已知拐点和连续段采样键，同时压缩完整子帧方案中的修改器。省略该参数沿用上一节的完整方案。

例如，活动动作在第 4.25 帧有真实拐点，在第 4.125 帧连续运动。下面的 `request` 与上文一样，须指向已核准的对应片段。样例只有根平移、Tip 旋转和单个相对形态符合这些条件，Side 沿用原曲线。

```python
options = dict(ramp_scale=1, pulse_centers=[6.125])
entries = [dict(bone=name, holds=[4.25], linear=[4.125]) for name in ("Root", "Tip", None)]
baseline = bt.plan_clip_conform(**request, **options)
adjusted = bt.plan_clip_conform(**request, **options, corner_frames=entries)
if baseline["ok"] and adjusted["ok"]:
    a, b = [p["data"]["timing"]["adaptive"] for p in (baseline, adjusted)]
    print(a["digest"] == b["digest"], a["clock"]["full_modifiers"],
          b["clock"]["full_modifiers"], b["clock"]["corner_modifiers"])
```

- 每项的 `bone` 是补采目标骨名，`None` 指唯一相对形态。每个目标只出现一次，最多 16 项。`holds` 与 `linear` 均按源场景帧升序提供，各最多 16 个，不能重复、相交或同时为空。只允许峰段以外的片内八倍网格原键。反向条带仍用场景时间。
- `holds` 仅适合源端真实近键平台。姿势半径随 `ramp_scale` 变化，形态保持场景时钟。目标有效帧率与源帧率之比乘以该通道缩放小于 1 时拒绝。`linear` 仅适合原曲线连续的线性区间，用当前键及相邻存键恢复两侧局部斜率。不要把持续运动的侧枝、约束或复合缓动当作同一组拐点。
- 同时在本片原有峰段内简化各补采通道的分段，保留存键。简化阈值约束的是标量插值，仍须测量实际姿势与世界蒙皮。对比 `clock.full_modifiers` 和最终误差确认收益。原键摘要、修改器摘要及恢复方式沿用上节。见[实机复核及播放开销](../docs/PHASE_FIVE_CORNERS.md)。

### 自动核对源通道拐点

在八倍 WINDOW 方案上给 `plan_clip_exchange` 增加 `inspect_corners=True`。只读结果在 `clips[].corner_ownership`，包括姿势和形态各自的动作、槽、图层、条带索引、路径及分量。`keys` 每对数字为场景帧和动作帧。检查 `focus` 中哪些点是源键（`holds`），哪些有前后线性键但自身没有源键（`linear`）。没有两侧依据的点不作连续段处理。对照 `conflicts` 检查同一骨骼各分量的归属差异。

沿用上文源端预检参数和独立后台导出流程。保存 `export_clips(..., keep=True)` 返回的两份同档同片记录。下面的 `exported` 为成功结果的 `data`，`request` 含接收端角色、文件绝对路径和时钟。源文件包应保持到复读结束，再用原回执恢复。

```python
profile, clip = "window", "Return"
pair = dict(request, handoff=exported["adaptive_handoffs"][profile][clip],
            source_corners=exported["corner_reports"][profile][clip])
planned = bt.plan_clip_conform(**pair)
if planned["ok"]:
    stats = planned["data"]["timing"]["adaptive"]
    print(stats["inserted"], stats["clock"]["full_modifiers"], stats["clock"]["control_points"])
```

- 仅检查实际绑定槽。支持活动动作和无动画时间、单次、顶层动作条带。姿势按半倍、等倍或两倍映射，形态独立。每片最长 128 帧，每个绑定最多 64 条有效线性曲线，每条最多 256 个片内键。带修改器、已采样、静音、重复或非线性源曲线会被拒绝。
- 自动检查针对窄峰之外的短段。候选为间距大于 1/8 且不超过 1/4 源帧的相邻键所覆盖的片内八倍网格点。排除窄峰端点和宽峰，宽峰根据前后各 1/8 帧且斜率反号识别。完整源键列表仍包含候选外的键。自动应用沿用前两节的窗口、宽峰和键距限制。同骨分量冲突、缺少适用峰或拐点、摘要或片段不符均拒绝接收。请勿同时传入手动参数。
- 接收端用限定区间的包络保存原斜坡结点与平台，控制点独立于动作键。仅使用集合批写，避免 Blender 5.1.2 单点属性写入可能触发的宿主崩溃。不要单独编辑这些点。用未保存的后台副本运行 `conform_clip`，需要留存测量时用 `keep=True`，在同一进程用 `restore_clip` 恢复。包络发生外部变化会阻止恢复。整数预览仍不可用于子帧。参见[实机验证](../docs/PHASE_FIVE_OWNERSHIP.md)。

### 两级旋转骨链和近键时钟

沿用下节 `CURVATURE` 的 `options`，查看 `clips[].corner_clock`。它按实际绑定槽和 NLA 缩放，检查各通道近键平台最后一个内部时刻和第一个外部时刻。只覆盖识别到的拐点。每条 `collisions` 记录源帧、方向、两个源时刻、共同接收时刻和通道。相同接收时刻只能给出一个姿势。

```python
review = bt.plan_clip_exchange(**options)
if review["ok"] and not review["data"]["blockers"]:
    for clip in review["data"]["clips"]:
        clock = clip["corner_clock"]
        print(clip["name"], clock["collisions"])
        if clock["distinct_clock"]:
            alternate = bt.plan_clip_exchange(**dict(options, **clock["distinct_clock"]))
            print(alternate["ok"], alternate.get("data", {}).get("blockers"))
```

- `distinct_clock` 是让已检查边界分离的两倍源帧率候选。空值可能表示没有发现重合，或没有该候选。它不改场景，不保证所有片段均通过预算或精度检查。只有接收端允许改变帧率时才采用，并从新计划重新导出、复读和验收。固定 60 fps 时保留原时钟和误差警告。
- 支持平移根骨、一级旋转骨和直接连接至一级骨尾的二级旋转骨。二级骨须独占父骨尾并继承旋转。二级联合曲段须用完整同步 WXYZ。补采仍交接世界旋转，在模型和接收动作中先去掉父级增量，再按静止轴转换。世界端点和线性蒙皮重建同时考虑关节位移和两次旋转。
- 原补采预算、原键保护与恢复令牌规则不变。任意深度、分离关节、复杂控制器、非等比缩放、双四元数蒙皮未覆盖。见[四格式和默认线程验收](../docs/PHASE_FIVE_CHAIN.md)。

### 高曲率姿势与源四元数

在 WINDOW 源端方案中选择 `inspect_corners="CURVATURE"`，接收端沿用同片导出回执的 `source_corners`。下例上限来自两倍反向 NLA 和 60 fps 接收时钟的对照。请按自己的原方案显式指定各片预算。查看[四格式复核](../docs/PHASE_FIVE_CURVATURE.md)。

```python
options = dict(source_options, inspect_corners="CURVATURE",
               component_limits={"First": 26, "Return": 19})
review = bt.plan_clip_exchange(**options)
if review["ok"] and not review["data"]["blockers"]:
    for clip in review["data"]["clips"]:
        joint = clip["corner_ownership"]["components"]["coupled"]
        print(clip["name"], joint["quaternion"], joint["regions"])
```

- 延续下节 COUPLED 的短段与静止轴要求。新增一级叶骨完整同步 WXYZ 通道。源键需非零、符号连续。四个标量分量先按各自线性或时间单调的贝塞尔曲线取值，再统一归一化和换基。拒绝缺分量、错时、退化和近半圈跳变。
- 高曲率 XYZ 或四元数短段在平台外对照归一化弦插值，每个八分之一帧最多细分 10 层、增加 63 个内部控制点。无法满足局部阈值时拒绝生成方案。平缓等距 XYZ 保留原网格。补采上限只计算写入动作的同步时刻，包络控制点另计。
- 接收副本按平台处理形态包络中段。姿势通道只合并没有动态段重叠的单点恒值包络，间隙保留原曲线。长空档、区间重叠或控制点超限会分开处理或沿用原结构。完整方案需验证子帧，整数预览只用于整数播放。收发时钟重合仍可能留下偏差，局部曲率阈值不能代替独立复核。

### 姿势贝塞尔与静止轴换基

在上面的 WINDOW 交接流程中，使用 `inspect_corners="COUPLED"`，并传入同片同接收时钟已有的逐片上限。接收仍用导出回执中绑定同一份交接的 `source_corners`。详细复核见[第二十四批](../docs/PHASE_FIVE_COUPLED.md)。

```python
options = dict(source_options, inspect_corners="COUPLED",
               component_limits={"First": 26, "Return": 19})
review = bt.plan_clip_exchange(**options)
if review["ok"] and not review["data"]["blockers"]:
    for clip in review["data"]["clips"]:
        print(clip["name"], clip["corner_ownership"]["components"]["coupled"]["regions"])
```

- 例中预算仅用于两倍反向、60 fps 的测试对照。上限统计同步补采时刻，不包含包络控制点。需要保证不超过上一版时应显式传入上限，未指定时仍用 WINDOW 档默认预算。
- `components.coupled` 记录源世界静止基、单位和需要联合求值的区间。曲线在场景时间按各自键与手柄求值，按 XYZ 合成旋转，再把四元数向量部分投影到接收基，按接收键选取符号。根平移另换算长度。接收报告 `timing.adaptive.clock.basis_changes` 按骨名给出实际使用的换基矩阵。根轴无法一一对应时 `root_indices` 为空值。
- 范围为局部根平移、一级 XYZ 叶骨、未动画旋转轴为零及单一相对形态。只接受受支持的活动动作或简单单次 NLA，区间需要两侧源键。每段贝塞尔映射后长度为 1/8 或 1/4 场景帧，端点在八倍网格上，手柄时间单调。每骨最多八个联合区间，避开宽峰、窄峰和额外补采。异步处理针对识别到的候选拐点。任意旋转顺序、源四元数曲段、约束和多级链不在本档覆盖范围。
- 联合包络在区间内部使用 1/128 场景帧间距，再单独处理取键边界和原键。独立错位读数不用于选点。接收端须复读验证实际骨尾、蒙皮及原中点。有限采样不能保证所有连续时刻的精度。

### 异步分量与贝塞尔短段

需要分开处理同一根骨的平移分量或单一相对形态的贝塞尔短段时，把上节的 `inspect_corners=True` 改成 `"COMPONENTS"`。源端仍需八倍 WINDOW 预检。可以把同一接收时钟下既有的逐片补采预算传给 `component_limits`。例如已有 First、Return 两片的历史验收记录时，可这样复用它们的时刻上限。

```python
limits = {name: clip["variants"]["owned"]["keys"]["inserted"]
          for name, clip in prior_receipt["validation"].items()}
params = dict(source_options, inspect_corners="COMPONENTS", component_limits=limits)
review = bt.plan_clip_exchange(**params)
if review["ok"] and not review["data"]["blockers"]:
    for clip in review["data"]["clips"]:
        print(clip["name"], clip["corner_ownership"]["components"])
```

- `component_limits` 必须覆盖本次全部片名，每项为 0 至 256 的整数。只约束 WINDOW 最终同步时刻，原档的 `max_keys` 与场景求值预算仍有效。超限时仅尝试回收宽峰中心附近的辅助邻键，重算候选及受保护的中点。无法满足就报告 `SOURCE_BUDGET`。未传入时沿用原档预算。
- `components.entries` 按源根平移的 X、Y、Z 排列，`separated` 列出按分量拆开的时刻。仅支持局部平移和一一对应的静止轴，允许置换及反号。混轴、缺少分量、异步叶骨旋转均拒绝。使用同一片段的 `source_corners` 接收，`timing.adaptive.clock.root_indices` 为接收分量依次对应的源下标。
- `components.bezier` 保存源形态曲线的两个端点和左右控制柄。最多八段，每段完全在片内、端点位于八倍网格，长度为 1/8 或 1/4 帧，时间单调且不与宽峰重叠。不支持姿势贝塞尔或其他缓动。曲率、滑块或接收存值不符合要求时停止，详见[精度与开销](../docs/PHASE_FIVE_COMPONENTS.md)。
- 受限包络合并斜坡和平台，保留原键与补采键。若根分量局部平台内外刚好落到同一接收时刻，会在该时刻折中。两个不同源值无法同时精确重现。整数预览、独立副本、批写和恢复要求与上节相同。

### 交接前定位平台与原中点冲突

启用 `PROTECT` 和目标时钟后，两处报告回答不同问题。两者都以源场景帧定位。查询时请标明接收有效帧率。改变接收帧率、动作、槽或条带映射后要重新规划。

**只读预检**　检查 `plan_clip_exchange` 返回的 `data.clips[].timing_risk.platform`。原动作中，靠近关键帧的一小段时间可能直接取到键值。按本机构建的经验半径 0.0001 动作帧估算，骨架在源场景中的半径乘以条带缩放，形态始终按活动动作计算。接收半径按秒换回源帧。朝运动变化的一侧，在初始候选网格上查相邻中点。

| `reason` | 含义 |
| --- | --- |
| `SOURCE_HOLD` | 中点在源端取值范围内，接收端范围外。 |
| `TARGET_HOLD` | 中点在接收端取值范围内，源端范围外。 |
| `EDGE_OVERLAP` | 中点位于两端范围外，源端平台较宽，估计的平台边缘与中点之间不足一个接收半径或恰好相等。 |

命中时提示 `PLATFORM_MIDPOINT_RISK`。`owner` 区分骨架与形态，`action_frame` 是源动作帧，`side` 按场景时间排列，`edge` 是源平台估计边缘。`clearance` 为中点到原键的距离减去两端半径之和，单位为源帧。同一中点只显示余量最小的一项。几何预警不切帧，不能预测形变幅度，曲率加密也可能改变原中点位置。

**源端实测后**　`export_clips` 在写文件前使用相同的实测源数据，对比 `AUDIT`、`CORRECT` 与 `PROTECT`。即使只请求保护档，也在内存中计算普通修正这一对照。结果在 `data.platform_risks[片段名]`。当普通修正在某一中点的接收时钟估计误差大于该处初选误差与配置容限的较大者时，报告 `CORRECTION_MIDPOINT_RISK`。它描述选键方案的取舍。严格模式仍检查保护档的原中点和独立留出点，因该档被拒绝时可在 `error.details.platform_risk` 查看已完成的比较。

```python
# 对上节的预检结果，读取初始时间区间，不改变场景。
if reply["ok"]:
    for clip in reply["data"]["clips"]:
        risk = clip.get("timing_risk", {}).get("platform")
        if risk:
            print(clip["name"], risk["count"], risk["truncated"])
            for hit in risk["examples"]:
                print(hit["owner"], hit["scene_range"], hit["midpoint"], hit["reason"])
```

两处报告都有 `count`、`truncated` 和最多 16 个 `examples`。`scene_range` 给出相邻候选所夹的区间，`target_range` 是按秒投影的未舍入接收帧范围。源端比较按超出倍数排序。`metrics` 列出冲突指标，`worst` 标记相对上限倍数最大的一项。`before`、`corrected`、`protected` 与 `limit` 依次为该项初选、普通修正、保护修正和保护上限，位置及蒙皮按米，旋转按弧度，形态为权重差。`target_keys` 是普通修正两侧的实际存储帧估计，`evaluated` 是中点的接收求值时刻估计。`snap` 指离最近键至多 0.0001 接收帧，`snap_count` 为此类冲突中点总数。

没有冲突提示也可能有既存超差、键间峰值或单精度时间风险。还要检查 `guard.holdout`、`handoff_risks` 和实际接收复读。见[预警与实测](../docs/PHASE_FIVE_PLATFORM.md)。

### 四元数插值补偿

先核实源动作在相邻采样时刻之间适合按匀角速度沿短弧运动。若原动作有缓入缓出、跨越半圈的转动或未采到的峰值，需先检查源曲线并提高导出采样。接收端只知道导入键，无法推断丢失的路径。

沿用[接收端校正](#子帧采样与接收端校正)的 `checked`、`measure` 和恢复流程。先读 `timing.rotation` 决定是否保留，省略 `rotation_tolerance` 或传 `None` 即关闭。

```python
def compare_rotation(rig_uid, mesh_uid, handoff, filepath, measure):
    plan = checked(bt.plan_clip_conform(
        rig_uid=rig_uid, mesh_uid=mesh_uid, handoff=handoff, filepath=str(filepath),
        fps=60, rotation_tolerance=2e-5, rotation_max_keys=128,
        rotation_max_depth=3, timeout=60))
    stats = plan["timing"]["rotation"]
    before = measure()
    kept = checked(bt.conform_clip(plan=plan, keep=True, timeout=120))
    try:
        corrected = measure()
    finally:
        checked(bt.restore_clip(token=kept["token"], timeout=120))
    return stats, before, corrected, measure()
```

| 参数 | 范围和含义 |
| --- | --- |
| `rotation_tolerance` | 1e−6 至 π 弧度。局部四元数分量线性混合后归一化（NLERP）相对球面线性插值（SLERP）的模型误差容限 |
| `rotation_max_keys` | 0 至 4096，默认 4096。按所有骨骼累计新增四元数时刻，一个时刻同时写四个标量键 |
| `rotation_max_depth` | 0 至 16，默认 8。相邻原键区间允许递归二分的层数 |

- `timing.keys` 仍为校时前的标量键数。`timing.rotation` 给出 `inserted`、`scalar_keys`、最大深度 `depth`、调整前后局部误差上界 `before_rad` 和 `after_rad`。`examples` 按调整前误差列最多十根骨骼。预检与执行都重新计算插键方案，修改计划或现场会阻止执行。
- 只处理活动骨架槽中的姿势骨骼四元数，要求 WXYZ 完整、同一时间网格、线性且未锁定。拒绝错误模式、非单位键、符号突变和近半圈歧义。超出预算 `ROTATION_BUDGET`、深度 `ROTATION_DEPTH` 或时间精度 `FRAME_PRECISION` 时不执行部分方案。原文件、原动作、静音轨道及其他槽不参与插键。
- 原键按秒校时后，补偿仅在动作副本上追加新键，保留校时后的原键和手柄。`after_rad` 不包含源端损失、时间轴舍入、宿主求值或多骨叠加。实际世界方向可能超出输入容限。应按绝对秒独立检查原键和键间读数。见[五档实测](../docs/PHASE_FIVE_ROTATION.md)。

## 局部骨链修正

当 `plan_adaptive_support` 报告 `MULTI_SUPPORT_CONFLICT` 或根运动必须保留时，可单独调用 `plan_support_ik`。它对指定目标骨尾和直接父骨做两节解析逆运动学，只给目标动作副本的局部 Z 旋转曲线加键。不会自动从根平移切换到 IK，调用者应先核准可调骨链。

```python
import BlenderTools as bt


def inspect_support_ik(pair):
    # pair 含本次两端对象 UID、活动动作 UID、槽句柄、root、mapping，可含 scale_bone。
    options = dict(pair, start=1, end=9, mode="PLANT", tolerance=0.001, max_angle=0.3,
                   supports=[dict(bone="Lower.L", point="TAIL"),
                             dict(bone="Lower.R", point="TAIL")],
                   max_depth=8, max_keys=512, limit=10)
    reply = bt.plan_support_ik(**options)
    if not reply["ok"]:
        raise ValueError(reply["error"])
    plan = reply["data"]
    print(plan["status"], plan["chains"], plan["blockers"], plan["warnings"])
    if not plan["ready"]:
        print(plan["conflicts"], plan["next_offset"])
        return None
    print(plan["channels"], plan["root_conflicts"], plan["predicted"]["per_support"])
    print(plan["protected_keys"], plan["inserted_keys"], plan["angle_peak"])
    return plan
```

- 沿用[支撑修正](#支撑点漂移修正)的双端身份和线性动作约束。`supports` 按源骨名列出 1 至 8 个 `TAIL`。在映射后的目标上，末骨须与上段连接，二者都在根以下，无额外分支或后代。各链不能共用被调整的关节。两节都须已有局部 Z 欧拉曲线，X、Y 旋转保持零。对象可倾斜和等比缩放，未调整的祖先按原曲线求值。
- `PLANT` 以起点为世界位置目标。`MATCH_SOURCE` 跟踪按对象朝向和长度比例换算的源位移。`tolerance` 为世界距离，`max_angle` 为各关节相对原插值的最大变化量，单位弧度，范围 (0, π]。预检核对曲线锁、通道锁、Z 轴 IK 锁和已启用的 Z 轴关节限位。允许锁定根运动。
- `chains`、`predicted.per_support` 与 `supports` 顺序一致。`root_conflicts` 统计已检查时刻中原动作无法共用根平移的次数。它不表示 IK 失败。`items` 的 `support` 为从 0 开始的支撑点序号，`values` 按上段、下段给出 Z 角弧度。`item_total` 按链和时刻计数，`refinement_total` 按时刻去重，`inserted_keys` 包括稀疏曲线在受保护时刻补的标量键。
- `max_depth` 默认 8，范围 1 至 12。`max_keys` 默认 1024，范围 1 至 4096。`offset` 和 `limit` 仅分页查看 `items` 或受阻时的 `conflicts`，不缩小执行范围。`IK_OVERLAP`、`IK_BRANCH`、`IK_SINGULAR`、`IK_PLANE`、`IK_UNREACHABLE`、`IK_JOINT_LIMIT`、`IK_ANGLE_LIMIT` 等均须先处理。预检不能确认时整批受阻。
- 仅将核准的完整 `READY` 计划传给 `bt.model(plan=plan)` 预演，或加 `keep=True` 保留副本并记录返回的 `data.recovery`。预演也会临时写入。执行时核对当前帧的根头和骨尾，不切帧。按[实机方法](../docs/PHASE_FOUR_SUPPORT_IK.md)另查原键、插键、独立子帧和其他角色。回到执行时的文件、模式、选区、帧和子帧，在原会话内 `bt.restore_model(token=token)` 逆序恢复。需要另存时保留当前文件身份，重开后不能沿用旧凭据。

## 骨架、集合、姿势与约束

四个入口均为只读，支持活动骨架、精确对象名或对象 UID。先用 `objects` 查身份，避免混用同名对象和数据块。以下示例适用于对象或姿势模式，传入本次核准的骨架 UID 与精确骨名。

```python
import BlenderTools as bt

rigs = bt.objects(type="ARMATURE", limit=5, fields=["name", "uid", "data_uid"])

def inspect_bone(uid, bone):
    return bt.batch([
        {"tool": "armature", "args": {"uid": uid, "bone": bone,
            "fields": ["name", "parent", "head", "tail", "matrix", "collections"]}},
        {"tool": "bone_collections", "args": {"uid": uid, "limit": 5}},
        {"tool": "pose_bones", "args": {"uid": uid, "bone": bone, "space": "WORLD",
            "fields": ["name", "rotation_mode", "rotation", "locks", "drivers",
                       "matrix_basis", "matrix", "head", "tail"]}},
        {"tool": "constraints", "args": {"uid": uid, "bone": bone}},
    ])
```

`fields` 筛选 `items` 中的行。`offset` 和 `limit` 控制分页，`limit` 取 1 到 100，也限制每行的成员或驱动样本。`owner_total` 按文件中的对象统计，`users` 为骨架数据块用户数。共享静止数据的对象可以具有不同的姿势和约束。

- `armature` 默认 `source="REST"`。`parent` 和 `depth` 描述层级，`connected` 与 `deform` 分别指连接及变形开关。`head`、`tail`、`matrix` 在骨架空间。指定 `bone` 时 `total` 计匹配数，`bone_total` 计整套骨架，`index` 保持原序号。已处于骨架编辑模式时用 `bt.armature(uid=uid, source="EDIT")` 读取未同步的编辑骨及其 `roll`。不会切换模式。
- `bone_collections` 包括子集合、空集合和直接成员。`visible` 是自身开关，`visible_effectively` 是有效可见性，`solo` 表示独显。编辑模式下请从编辑骨的 `collections` 检查成员关系。
- `pose_bones` 需要骨架位于当前视图层。`location`、`rotation`、`scale` 和 `matrix_basis` 取自当前原对象的姿势通道，可能已同步驱动结果。`rotation_mode` 决定分量意义，四元数为 WXYZ，轴角为弧度和轴 XYZ，欧拉按 XYZ 存放，旋转顺序看模式。`locks` 记录变换和 IK 锁，`selected`、`hidden` 为姿势通道标记。`drivers` 只列直接作用于该姿势骨属性的对象驱动，不追踪间接依赖。
- `constraints` 省略 `bone` 查骨架对象约束，传入骨名查该姿势骨的栈。`target` 返回原始对象身份，`subtarget` 常为目标骨名。`settings` 列出复制、限制、IK 和多目标骨架约束的常用配置，其余类型为空。`evaluated` 单列求值影响、静音、启用、有效性与宿主残差。只需原始配置时可通过 `fields` 省略 `evaluated`。残差为零时仍需核对实际骨端和方向。

`pose_bones` 的 `space` 作用于求值结果 `matrix`、`head`、`tail`、`length`。矩阵按行输出，平移在最后一列，长度为 BU。骨端按局部 +Y 轴和静止骨长转换。`pose_position` 表示骨架数据当前显示静止还是姿势状态。

| 空间 | 读数含义 |
|---|---|
| `POSE` | 默认值。求值骨架对象空间 |
| `WORLD` | 纳入求值骨架对象的世界矩阵 |
| `LOCAL` | Blender 以骨骼自身局部空间表达最终姿势 |
| `LOCAL_WITH_PARENT` | Blender 的静止局部空间，包含父级作用 |
| `PARENT` | 相对当前求值父骨坐标系，根骨使用 `POSE`。父矩阵不可逆时拒绝 |

`rest_matrix` 始终为骨架空间静止矩阵。`evaluated_basis` 和 `matrix_channel` 分别为求值姿势骨的基础矩阵与通道矩阵。`object_matrix_world` 为求值对象的世界矩阵。上述字段保持各自原有空间。参见[第三阶段首批实测](../docs/PHASE_THREE_RIG.md)。

## 姿势依赖和局部编辑

用骨架**对象** UID 和精确骨名定位。下面的只读示例检查子骨的姿势依赖，预检将局部 Y 缩放设为 1.5。其余分量从当前通道读取。

```python
import BlenderTools as bt

def inspect_pose(uid, bone):
    deps = bt.pose_dependencies(uid=uid, bone=bone, limit=5)
    if not deps["ok"]:
        return deps
    pose = bt.pose_bones(uid=uid, bone=bone, fields=["scale", "locks"])
    if not pose["ok"]:
        return pose
    x, _, z = pose["data"]["items"][0]["scale"]
    return bt.plan_pose_edit(uid=uid, bone=bone, scale=[x, 1.5, z], limit=5)
```

- `pose_dependencies` 接受与 `pose_bones` 相同的对象定位方式，须给出 `bone`。检查整个骨架的姿势与对象约束、驱动、动作、当前绑定槽曲线及 NLA 条带。`ancestors` 从父骨向上，`descendants` 按层级展开。用 `relation` 区分目标、父链、后代、其余骨、对象、数据和外部引用。`details` 含目标、驱动变量或动作槽证据。直接读取该骨架对象或数据的外部驱动及引用该对象的约束单独计数。分页和字段裁剪不改变 `blockers` 或 `dependency_id`。不执行脚本表达式，不追踪间接依赖。
- `plan_pose_edit` 要求对象或姿势模式，当前层可见的本地骨架处于姿势显示。`location` 和正数 `scale` 按 XYZ 给出完整局部绝对值。`rotation` 使用当前模式的 XYZ 欧拉弧度、四元数 WXYZ 或轴角 [弧度, X, Y, Z]，四元数与旋转轴长度容差为 1e-6。只检查实际改变的分量。未启用四维分量锁时，四元数或轴角遇到任意旋转锁就阻止整组变更。连接骨禁止改位置。`locks.ik` 单列 IK 锁，IK 约束本身阻止写入。
- `channels`、`read_only`、`locks`、`conflicts` 和 `changes` 区分当前值、属性只读、分量锁、冲突下标与候选向量。`changed_count` 按向量计。`dependencies` 含首屏依赖。即使静音或失效，已识别的依赖也会阻止编辑。允许无蒙皮或一个以上分别使用单个线性骨架修改器的可见网格。骨骼父级绑定、Hook 等直接引用、保体积、包络、复杂栈及蒙皮自身的动画或约束不支持。
- 仅将 `ready=True` 的完整 `data` 交给[写入与恢复流程](#显式写入与恢复)。直接修改该对象的姿势通道，不改共享静止骨、锁、模式或关键帧。使用同一对象的场景都可能受影响。`before` 和 `after` 中的 `spaces` 保存五种空间的骨头、骨尾和矩阵。`pose_changed` 比较全部求值姿势矩阵，`geometry_changed` 比较所有受检蒙皮的求值几何和世界矩阵。`limit` 限制 `skins` 和各自的 `world_samples`，未显示的点也参与验证。
- `model` 默认会写入并恢复。保留后须在同一会话、帧和模式下按同一骨架对象的逆序恢复。新增依赖、权重或通道变化时先核实冲突。`RESTORE_FAILED` 表示未确认回到原始姿势，`error.details.preserved=True` 表示显式恢复的赋值中断后已核准重新回到所保留姿势。见[实测及限制](../docs/PHASE_THREE_POSE_EDIT.md)。

## 约束依赖与可恢复调整

用骨架对象的 `uid`、精确骨名 `bone` 和已有约束名 `constraint` 定位。只读查询 `constraint_dependencies` 也可按对象名称或活动骨架定位。以下示例在一个只读批次中检查栈并预检一笔组合调整，目标位置为该骨约束栈的第一项。

```python
import BlenderTools as bt

def inspect_follow(uid, bone, constraint):
    return bt.batch([
        {"tool": "constraint_dependencies", "args": {"uid": uid, "bone": bone, "limit": 5}},
        {"tool": "plan_constraint_edit", "args": {
            "uid": uid, "bone": bone, "constraint": constraint,
            "target_space": "POSE", "influence": 0.5, "to_index": 0, "limit": 5,
        }},
    ])
```

- `constraint_dependencies` 保留完整阻止原因和依赖指纹。`owner_blockers` 对应所属骨架，`items` 按本骨原始顺序列约束及对应目标的冲突，`target_total` 统计不同的目标骨架对象。`TARGET_` 前缀提示检查目标侧。`fields`、`limit` 和 `offset` 只影响行的展示。需要动画路径或来源时，对两侧分别用 `pose_dependencies`，它按直接编辑姿势的标准将现有约束也列为阻止项。
- 支持对象或姿势模式的 `COPY_LOCATION`、`COPY_ROTATION` 和 `COPY_SCALE`。整栈各项须指向另一可见本地骨架上存在的骨骼，双方使用不同骨架数据。拒绝静音、禁用、无效、其他类型、分段骨形状内插、自引用、目标回指、其他骨约束、对象约束、驱动、动作、NLA 和未获豁免的外部约束。仅检查直接依赖。编辑预检还要核准当前层和线性蒙皮范围，规则同局部姿势编辑。
- `plan_constraint_edit` 至少指定一项。`influence` 是 0 到 1 的绝对值，`target_space` 可选 `WORLD`、`POSE`、`LOCAL` 或 `LOCAL_WITH_PARENT`，`to_index` 为从零起的最终序号。按影响值、目标空间、移动顺序执行。`changed_count` 只计实际变化。保持目标对象、目标骨、所有者空间、输入通道、变换锁和关键帧原样。`NO_CHANGE` 和 `BLOCKED` 均不执行。
- 只将 `ready=True` 的完整计划 `data` 交给[显式写入与恢复](#显式写入与恢复)。上例中为批次成功后的 `results[1]["data"]`。`model` 默认会临时写入。`before` 和 `after` 含 `channels`、五空间 `spaces`、蒙皮 `skins` 和约束 `stack`。`selected` 始终显示所编辑项，即使移动后落在返回页外。`owner_matrix` 取所有者空间的整栈最终结果，`target_matrix` 取所选目标空间的源骨矩阵。
- `target_gap` 衡量最终姿势离本项全量复制目标的差距。位置用 BU，缩放用三分量差向量长度，旋转用最短角弧度。仅解释全轴、无反转、无偏移的普通复制，旋转要求替换混合。部分轴、非标准选项或不适合分解的矩阵可能返回空值。影响值为 1 仍可能被后续约束改变，影响值为 0 时改配置也可能不改变几何。另看 `pose_changed` 和 `geometry_changed`。见[双骨架实测](../docs/PHASE_THREE_CONSTRAINT_EDIT.md)。
- 恢复核准两侧骨架、输入、整栈、绑定和求值。同一骨架上的姿势与约束操作按保留顺序倒序恢复。预演撤回中断后，仅在确认出错那一步已经完成时继续撤回其余步骤。成功回执若带 `restore_interrupted=True`，表示恢复过程中发生过异常，重新读取的完整基线已核准。失败时保留现场，先检查 `restored` 和 `preserved`。

## 网格、拓扑和 UV

三项查询都按当前场景对象精确名称 `name` 或对象 `uid` 定位，同时传入时交叉核对，均省略时读活动对象。不要将网格的 `data_uid` 当对象 UID。重名时检查 `error.details.candidates` 和 `total`，最多展示 10 个候选。UID 只用于当前会话，文件重开、重连、撤销或切换上下文后重新确认身份。

| `source` | 读取内容 | 前提和索引 |
|---|---|---|
| `ORIGINAL`（默认） | 对象的原始 Mesh | 对象模式，原网格序号 |
| `EDIT` | 正在编辑的 BMesh，含尚未写回的改动 | 目标已在网格编辑模式，`ITERATION` 按当前遍历顺序编号，面角按面依次展开 |
| `EVALUATED` | 当前视图层、帧和子帧的依赖图结果，含生效的修改器 | 对象模式，目标在视图层内，序号仅属于此次求值网格 |

```python
import BlenderTools as bt
result = bt.batch([
    {"tool": "mesh", "args": {"source": source, "fields": [
        "uid", "data_uid", "source", "vertices", "polygons", "triangles", "bounds", "world_bounds"
    ]}} for source in ("ORIGINAL", "EVALUATED")
])
```

**网格**　默认统计顶点、边、面、面角、UV 层与材质槽。按需用 `fields` 增加三角形数、局部和世界轴对齐包围盒。包围盒按实际顶点求极值，空网格返回 `None`，长度按 Blender 单位（BU）报告。原始与编辑态使用读取时的世界矩阵，调用方刚写变换时应先完成必要更新。求值仅读当前网格，查询结束释放临时网格，不展开场景实例或切换为渲染求值。

各来源的 `data_uid`、`users`、`objects`、`shared` 都指向原始数据。`users` 包括虚拟用户。`objects` 分页列出**全文件**直接使用该网格的对象。`shared` 表示直接引用对象多于一个。库、覆盖和可编辑性按对象与数据分别报告。

```python
# 目标已处于编辑模式时
result = bt.topology(source="EDIT", epsilon=0.00001, limit=5,
                     fields=["source", "index_basis", "boundary_edges", "disconnected_vertices"])
```

**拓扑**　`epsilon` 默认 `1e-6`，按局部 BU 计，面积阈值为其平方。检查孤点、近重合顶点、同点处互不相连的面扇、短边、重复边和面、退化面、面法线和材质索引。邻面数 0、1、大于 2 分别归入线框、边界、多面共边，合计为 `non_manifold_edges`。另列两个邻面同向使用共边的 `winding_conflicts`。

```python
# 在对象模式检查活动 UV 层，可用 layer 精确指定层名
result = bt.uv(limit=5, fields=["source", "layer", "layer_names", "islands",
                               "marked_seams", "split_edges", "zero_area_faces"])
```

**UV**　默认读活动层。`layer_names` 自动附带总数与截断标记。无活动层时 `layer` 和依赖 UV 的诊断为 `None`，仍可查网格缝标记。显式指定不存在的层返回错误。两端面角 UV 各轴在 `epsilon` 内才跨共边连接，与网格缝标记分开。坐标按 UV 单位，面积阈值为 `epsilon²`。负绕序、坐标超出 0 至 1 可用于检查镜像或多块纹理布局，是否合规取决于资产要求。

**读证据**　拓扑和 UV 默认检查整个目标（`scope="ALL"`），包括隐藏和未选中元素。各问题的 `count` 是总量，`indices` 是当前来源内的零基例子，`truncated` 表示还有更多。每项 `limit` 默认 10，范围 1 至 100。禁止直接把编辑或求值序号用于原始数据。查元数据、缺层或单查标记缝时跳过完整几何快照。请求几何诊断时仍可能扫描整个网格，`fields` 和 `limit` 主要控制回传。详见[判定规则与实测](../docs/PHASE_TWO.md)。

## UV 岛、固定面角和跨块分布

`uv` 给出整层诊断。`uv_islands` 展开各岛并统计整数块，支持相同的三种来源。缺少活动层时返回 `layer=None` 和空页。指定层名不会切换活动层。

```python
import BlenderTools as bt

def inspect_layer(uid, name):
    return bt.uv_islands(uid=uid, layer=name, source="ORIGINAL", limit=5,
                         fields=["layer", "items", "pinned_loops", "tiles",
                                 "cross_tile_faces", "cross_tile_islands"])
```

- 岛用 `offset` 翻页，整层分块用 `tile_offset` 翻页，分别读取 `next_offset` 和 `next_tile_offset`。两者共用 `limit`，默认 10，范围 1 至 100。仅查 `items` 或 `tiles` 也会附带各自的分页信息。每个岛的 `id` 是该岛最小面号，可能不连续。只在相同对象、网格、来源、层、容差和几何状态下复用。
- 每个岛的 `faces`、`loops`、`bounds` 和 `area` 分别为面数、面角数、UV 范围和各面有向面积绝对值之和。相互重叠的面会重复计面积。`face_indices` 与 `pinned_loops` 分别给出面和固定面角的数量、序号样本与截断状态。岛内的面角序号按整网格编号。
- `tiles` 按 V、U 排序。块 `(u,v)` 只统计内部有正面积交集的面，单纯碰到整数边界不计。整层各块还列出覆盖它的面数和岛数。`cross_tile_faces` 与 `cross_tile_islands` 分开统计，多个单块面也能连成一个跨块岛。负块等超出本库编号范围的块保留坐标，`udim=None`。
- `tiles_truncated` 表示后面还有样本。`tiles_complete=False` 表示存在无法核实的覆盖，已知块仅供排查，相关总数为 `None`。查看 `invalid_faces` 与 `unknown_tile_faces`。自交、非有限和计算预算限制详见[验收说明](../docs/PHASE_TWO_UV.md)。

## 整岛变换预检

只接受对象模式下的原始网格。查明目标后，显式传入对象 UID、完整层名和 1 至 100 个不同的岛 id。示例只做预检。

```python
def plan_shift(uid, layer, island_ids):
    return bt.plan_uv_transform(uid=uid, layer=layer, islands=island_ids,
                                pivot=[0.5, 0.5], scale=[0.75, 0.75],
                                rotation=90, translate=[1, 0], epsilon=1e-6)
```

1. 在 UV 空间围绕共同的 `pivot` 先按 U/V 正缩放，再逆时针旋转指定度数，最后平移。默认枢轴为原点，默认变换为恒等。`limit` 只限制证据。`uv_before` 和 `uv_after` 汇总选中面，`changed_loops` 按单精度舍入后的实际坐标差异计数。溢出时无法给出完整预测。
2. `ok=True` 表示已完成检查。仅当 `ready=True` 才能把完整 `data` 交给 `model`。`NO_CHANGE` 无需执行。`BLOCKED` 时检查 `blockers` 和 `conflicts`。任何固定面角移动都会阻止整批，固定点恰在枢轴且坐标不动时允许变换。新增或消失的断边、选中多面共边、边坍缩、面退化、翻转及选中面的块覆盖不明也会阻止执行。
3. `model` 在独立副本中只写指定层的变动面角。挂接前逐角核实目标值并比对其他属性，挂接后复查求值几何和共享原件。成功时 `geometry_changed=False`，UV 效果查看 `changed_loops`、`uv_before` 与 `uv_after`。相对变换可累积，保留后需要新计划。默认不检测岛间重叠。可用 `uv_overlaps` 只读检查，或在计划中启用 `check_overlaps=True` 并用 `allow_pairs` 声明有意共用的岛对。变换保护只覆盖当前对象原始层。要检查多件物体共用的图集，另传 `object_uids` 给 `uv_overlaps`，检查原始和求值结果。详见[重叠与变换保护](../docs/UV_OVERLAPS.md)。不自动排布或创建图像块。

## 雕刻辅助

`sculpt` 检查当前场景的原始基础网格。可按名称、对象 UID 或活动对象定位。在对象模式或雕刻模式只读，不创建缺失属性，不改变模式和选择。

```python
import BlenderTools as bt

def sculpt_page(uid, offset=0):
    return bt.sculpt(uid=uid, offset=offset, limit=5, fields=[
        "uid", "data_uid", "mode", "available", "owner_uids", "dyntopo",
        "multires", "multires_owner_uids", "blockers", "mask", "hidden", "face_sets"])

def plan_mask(uid, vertices):
    return bt.plan_sculpt_edit(uid=uid, attribute="MASK", indices=vertices, value=0.5)

def plan_face_group(uid, faces):
    return bt.plan_sculpt_edit(uid=uid, attribute="FACE_SET", indices=faces, value=7, create=True)
```

- 先看 `available` 和 `blockers`。任一使用者开启动态拓扑时，元素相关字段为 `None`。多级细分时仅读基础层。`multires` 列出目标的栈索引、视口、雕刻、渲染和总级数等配置。`dyntopo_owner_uids`、`multires_owner_uids` 检查整个文件中的共享者，返回样本及总数。`blockers` 只列状态限制，完整预检还检查属性和数据依赖。
- `mask` 报告点遮罩的最小值、最大值、均值、非零、等于 1、非有限及越界项。均值与极值只计有限值。`hidden` 各自读取点、边、面标记。`present=False` 表示缺层。`face_sets` 按原始有符号 ID 升序分页，每组给出总面数、隐藏面数和面索引样本。`offset` 仅用于面组。`limit` 为 1 到 100，控制页长和每份样本长度。
- `plan_sculpt_edit` 要求当前视图层中可编辑的对象模式网格。`indices` 是同一域内 1 到 10000 个互异的零基索引。`MASK` 按顶点写入 0 到 1 的单精度数，`FACE_SET` 按面写入 1 到 2147483647 的整数。同域含隐藏项时阻止整批，显式 `include_hidden=True` 才允许包括它们。工具保留隐藏标记。
- 缺层默认阻止。`create=True` 允许在独立副本上创建，未指定点遮罩为 0，未指定面组为 1。`changed_count` 比较目标值与原值或上述默认值。即便变化数为 0，创建缺层仍是变更。已存在且值相同则为 `NO_CHANGE`。`args` 为重放保留完整请求，证据索引按 `limit` 截断。
- 仅把 `ready=True` 的完整计划交给下文的 `model`。任何共享者处于其他模式、启用动态拓扑或带多级细分修改器时均禁止编辑，包括未启用和零级的多级细分。写入后要求 `attributes_verified=True`、`geometry_changed=False`。恢复时再检查原件与副本双方。详见[实机验收](../docs/PHASE_TWO_SCULPT.md)。

## 传统曲线与控制点

`objects(type="CURVE")` 可以先筛出传统曲线。`curve` 和 `curve_points` 在对象模式下读原始数据。可指定精确对象名、对象 UID 或当前活动对象。文本、曲面与毛发用的 `CURVES` 对象不在本接口范围内。

```python
import BlenderTools as bt

def inspect_path(uid):
    return bt.curve(uid=uid, limit=5, fields=[
        "uid", "data_uid", "shared", "owner_total", "points", "cyclic_splines",
        "items", "evaluated"
    ])

def inspect_controls(uid, spline):
    return bt.curve_points(uid=uid, spline=spline, offset=0, limit=8,
                           fields=["index", "co", "weight", "handle_left_type",
                                   "handle_left_length", "handle_left_used", "handle_right"])
```

- `curve` 按样条分页。`fields` 过滤顶层，`items` 自动附带页信息。`points` 为全对象原始控制点数。每条样条的 `cyclic` 是闭合开关，`endpoint_gap` 是首末控制点距离，`coincident_endpoints` 表示两点是否重合。闭合不要求端点相同。`control_length` 为控制多边形长度，闭合时计入首尾连线。
- `curve_points` 按指定样条内的点分页，`fields` 过滤各行。样条序号和点号分别从 0 开始。`co`、左右手柄均为局部绝对 XYZ，长度按 BU，倾斜角 `tilt` 按弧度。折线和 NURBS 点的第四坐标单列 `weight`，没有的手柄字段返回 `None`。开放贝塞尔首点的左手柄和末点的右手柄不参与线段。`zero_handles` 包含这些端部，`zero_used_handles` 按线段端点排除未用手柄。
- 仅显式请求 `evaluated` 时读取整个对象的当前依赖图求值网格，需要对象在当前视图层。`vertices`、`edges`、`polygons` 与 `bounds`、`world_bounds` 描述实际网格。`length` 与 `world_length` 为无面网格的局部和世界采样边长之和，受分辨率和修改器影响。有面时两个长度为空。宿主没有返回网格时 `available=False`。`geometry_id` 对顶点坐标及连接顺序等取指纹，重排也可能改变它。

## 曲线编辑预检

```python
def plan_out_handle(uid, spline, point, xyz):
    return bt.plan_curve_edit(uid=uid, spline=spline, point=point, handle_right=xyz)

def plan_close(uid, spline):
    return bt.plan_curve_edit(uid=uid, spline=spline, cyclic=True)
```

`plan_curve_edit` 要求当前视图层内的本地传统曲线。明确指定绝对局部坐标 `co`、`handle_left`、`handle_right` 中的一项或多项，并给出 `point`。可同时设置 `cyclic`。单独开闭时省略点号。贝塞尔移点时未显式指定的手柄跟随锚点，折线只改 XYZ 并保留第四坐标。坐标以宿主单精度比较。`original` 和 `expected` 给出指定点与样条的变化，`before` 记录对象求值基线。

仅 `READY` 的完整计划可交给 `model`。`NO_CHANGE` 表示目标值已经满足。`BLOCKED` 查看 `blockers`。当前支持 POLY 和整条手柄均为 FREE 的 BEZIER。自动、对齐或矢量手柄、形态键、曲线数据动画、顶点组、挂钩及几何节点等依赖会阻止编辑。NURBS 仅作原始检查。详见[曲线实测](../docs/PHASE_TWO_CURVE.md)。

写入会先复制整份曲线并核对所有样条和控制点，再让目标对象单独引用它。`original` 与 `edited` 是原始控制数据摘要，`before` 与 `after` 是实际求值摘要。`geometry_changed` 仅指求值读数是否变化。修改开放端未参与当前线段的手柄时，控制数据可以改变而求值仍相同。

## 修改器栈和只读预检

```python
import BlenderTools as bt
result = bt.modifiers(limit=10, fields=["index", "name", "type", "show_viewport", "settings"])
```

`modifiers` 与 `mesh` 采用相同的对象定位方式。`items` 按实际栈顺序分页，索引从零开始。`active_index` 对应整个栈。`persistent_uid` 只在该对象的修改器栈内标识修改器。`owner_total` 统计全文件原网格使用对象，`shape_keys` 包含基形。`settings` 提供阵列、布尔、倒角、实体化、镜像、表面细分、多级细分和骨架修改器的常用参数，其余类型为 `None`。开关与实际效果分别核对。

下列函数只生成计划。对象 UID 来自本次 `bt.objects` 或 `bt.modifiers` 结果。移动时使用精确名称，`to_index` 是移动后的最终索引。布尔操作数是另一个对象，支持 `DIFFERENCE`、`UNION`、`INTERSECT`。倒角 `width` 使用局部 BU，按边偏移，允许限制重叠。计划只对本次文件、实例、场景、视图层、帧和相应栈状态有效。

```python
def inspect_changes(target_uid, cutter_uid, modifier_name):
    return {
        "move": bt.plan_move(uid=target_uid, modifier=modifier_name, to_index=0),
        "boolean": bt.plan_boolean(uid=target_uid, operand_uid=cutter_uid, operation="DIFFERENCE"),
        "bevel": bt.plan_bevel(uid=target_uid, width=0.1, segments=2),
    }
```

逐项检查 `ok`。成功计划的 `data` 中有目标和原网格 UID、共享者（最多 10 个及总数）、形态键与顶点组数量、`change`、求值基线 `before` 和校验用 `guard`。指定的本地目标须可编辑、位于当前视图层且处于对象模式。保留已有网格、形态键和顶点组。检查常见布尔反向依赖、同名、固定末尾及原位移动。栈序的宿主限制还需由实际预演核实。

`plan_bevel` 默认全边。显式指定 `edge_indices` 时使用原始网格边序号，在独立网格副本上添加专用边权重。默认要求空栈。已有静态修改器时可传 `stack_position="FIRST"`，先倒角再由原有栈继续求值。也可传从 0 到当前修改器总数的整数位置，原边索引始终取自原始网格。执行时核验前置修改器各份几何的边权重。详见[选边倒角](../docs/EDGE_BEVEL.md)。

在对象模式用 `bt.delivery_check(object_uids=ids, max_triangles=budget)` 对比原始和求值几何，排查倒角后才出现的短边、退化面。详见[按交付清单复核及导出复读](../docs/MAINTENANCE_02.md)。

检查岛内折叠请用 [`uv_self_overlaps`](../docs/UV_SELF_OVERLAP.md)，岛间覆盖用 `uv_overlaps`。按 [像素边距流程](../docs/MAINTENANCE_05.md) 排布时传 `image_size=[宽, 高]` 和 `margin_px`，图集烘焙再传同一边距。正边距图会复读 PNG，保留 `data.atlas.edge_check.profile` 后可以用 `atlas_edges` 离线复查。

[透视方向与设备响应](../docs/MAINTENANCE_30.md)在 `FOOTPRINT` 组内支持 `derivatives="QUAD"` 和中心子点的实测纹素权重 `response`。配合 `receiver_margin` 和 `request_limit` 先取临界位置，复测后检查 `measured` 和 `local_axes`。

[连续变焦与各向异性足迹](../docs/MAINTENANCE_29.md)可通过 `receiver_lod` 的 `FOOTPRINT` 组指定 AF 上限。逐帧读取 Mapping 和投影，检查 `axis_degrees`、`line_samples`、`calibrated` 和 `fallback`。设备标定为可选项。

[设备插值与镜头变化](../docs/MAINTENANCE_28.md)可通过 `receiver_kernel` 对已核验的设备组启用 `FIXED8_XY`。用 `motion_causes` 区分平移、旋转与变焦，跨过滤模式须重新验证。

[冷启动和同机跳切](../docs/MAINTENANCE_27.md)可通过 `receiver_baseline` 配置独立设备标定。向 `history_motion` 传入位移和角度阈值以及上一帧位姿，另用 `receiver_margin` 检查接近阈值的位置。

动画透明度可从图像 Alpha 后的乘法节点读取。使用 `history_shot` 与上一帧的 `history_context` 防止换机后复用旧读数。`receiver_normal="TRANSMITTANCE"` 另按透射率复核离散风险。[动态双层混合示例](../docs/MAINTENANCE_26.md)。

非共面三角形和两张独立透明遮罩可用 `atlas_projection` 的 `joint_grid=2` 和 `edge_sampling=dict(pattern="STACK", budget=9216)`。有同一设备上一帧记录时，可用 `receiver_lod` 的 `HISTORY` 模式复核。[使用方法与验证边界](../docs/MAINTENANCE_25.md)。

凹形目标和多层透明前景可在 `atlas_projection` 使用 `joint_grid=2` 和 `edge_sampling=dict(pattern="LAYERED", budget=9216)`。同一组显式接收点可用 `receiver_lod` 对照邻点差分和设备实测层级。[调用和适用范围](../docs/MAINTENANCE_24.md)。

目标也倾斜、像素仅有一部分落在轮廓内时，可在 `atlas_projection` 设置 `joint_grid=2` 和 `edge_sampling=dict(pattern="SURFACE", budget=4096)`。可选 `receiver_points` 逐组复核已知的接收端采样位置。先查 `area.surface`、`fallback_pixels` 与 `receiver_status`，再看 `receivers`。[适用几何与实测](../docs/MAINTENANCE_23.md)。

前景是[倾斜透视网片](../docs/MAINTENANCE_22.md)时同样可用 AREA。查看 `area.projective` 与 `fallback_pixels`。已知接收端每像素样本数时，在 `edge_sampling` 加 `receiver_samples`，查看 `area.priority`、`area.review` 和探针的 `bleed.priority_channels`。分级不改变原始报警。

平面网片可用 [AREA 面积估算](../docs/MAINTENANCE_21.md)，传 `joint_grid=2, edge_sampling=dict(pattern="AREA", budget=32768, visibility_band=[14/255, 18/255])`。查看 `area.fallback_pixels`、`refined.visibility` 和探针贡献。仅查询当前帧。

检查[周期或交叉细缝](../docs/MAINTENANCE_20.md)，可传 `joint_grid=2, edge_sampling=dict(pattern="STRATIFIED", budget=32768)`。按 16 点一批分配，查看 `allocation`、`refined` 和独立 `review`。

[亚像素细面与窄孔](../docs/MAINTENANCE_19.md)可在 `bt.atlas_projection` 传 `joint_grid=2, edge_sampling=dict(budget=32768)`，查看 `joint.edge_sampling` 的细面候选、局部加密及错位复核。

[多层遮罩与轮廓覆盖](../docs/MAINTENANCE_18.md)给 `bt.atlas_projection` 加顶层 `joint_grid=4`，各遮罩保留默认 `coverage_grid=1`。在 `joint` 下查看几何边缘、目标贡献和子点合成风险。对透视变化大的画面，可用 `adaptive_lod=dict(device="Receiver", radius=16, lod_radius=0.5)` 结合图集与设备探针做局部校准。

[各向异性遮罩与裁切边缘](../docs/MAINTENANCE_17.md)在 `bt.atlas_projection` 的遮罩规则里指定 `filter="ANISOTROPIC"`、`anisotropy=4`，按遮罩长轴取样。对 `CLIP` 加 `coverage_grid=4` 比较中心和 4 × 4 子采样。传入双图集与设备探针后，指定 `adaptive_lod` 为设备名，在 `bleed.composite.adaptive_review` 核对校准范围和新增超限数。

[遮罩选层、透明混合与设备对照](../docs/MAINTENANCE_16.md)在 `bt.atlas_projection` 的 `cutouts` 规则里指定 `filter="TRILINEAR"` 与 `mode="BLEND"`。查看 `visibility.effective_pixels` 和 `bleed.composite`，区分透光量、AO 串色和法线角度。传入与 `probes` 逐点对应的 `device_samples` 可核对实测层级和漏检。默认仍按基础层硬裁切。

[实例、透明裁切与动态选层](../docs/MAINTENANCE_15.md)可向 `bt.atlas_projection` 传入 `instancer_uids` 选择实例宿主。先读回 `occluders` 中的 `source_uid`，再用 `cutouts` 按源对象和材质槽声明硬裁切。给图像选择器加 `dynamic=True` 读取当前时刻的动画 Mapping。可用 `bleed_offsets=[-0.125,0.125]` 复核选层偏差，`bleed.offset_review` 单列新增风险和去重后的总数。

[遮挡、材质坐标和串色](../docs/MAINTENANCE_14.md)可用 `bt.atlas_projection(uid=uid, layer="Atlas", image_size=[128,128], occluder_uids=[other_uid], texture={"slot":0, "node":"Atlas"}, timeout=60)`。看 `target_pixels`、`covered_pixels`、`occluders` 和 `texture.steps`。另传 `maps` 用 AO、法线的 RGB8 PNG 和同次烘焙回执，按可见核心像素复核 REPEAT、MIRROR、EXTEND 或 CLIP。先按连续 UV 计算 LOD，再对各层抽头寻址。检查 `bleed.status`，`NO_SAMPLES` 表示没有可用核心点。

先用 [相机投影查询](../docs/MAINTENANCE_13.md) `bt.atlas_projection(uid=uid, layer="UVMap", image_size=[2048, 2048], probes=[[0, 0]], lod_padding=0.25, timeout=60)`，查看当前帧求值网格的 `covered_pixels`、`distance_range`、`lod_range` 和探针导数。默认取场景相机，像素左下起算。可选 `anisotropy` 估算受限的椭圆足迹。结果中的 `trilinear_review` 非空时可展开传给同尺寸的 `atlas_spacing` 或 `atlas_mipmaps` 做三线性参照。未传遮挡列表时仅考虑目标自身。实际显卡选层与压缩仍需单独验证。

[连续 LOD 区间分析](../docs/MAINTENANCE_12.md)在 `atlas_mipmaps` 与 `atlas_spacing` 中配合 `continuous_lod=True, levels=[2.5, 3.25], sample_domain="CONTINUOUS", filters=["TRILINEAR"]` 使用。按整数层与输入层级分段，探针传 `[x, y, lod]`。所有段都通过才可选择。排布预检也可用 `plan_uv_pack(optimize=True, continuous_lod=True, levels=..., max_error=..., ...)` 计算间距。

[AO 与法线方向联合选优](../docs/MAINTENANCE_11.md)可在连续候选查询中传 `normal_maps={"NORMAL": 5}`，对名为 NORMAL 的图限制方向偏差为 5°，其余图仍用 RGB8 码值预算。用 `atlas_mipmaps(sample_domain="CONTINUOUS", color_space="NORMAL", ...)` 查看夹角区间与最坏位置。贴图和接收端的 Y 约定成对给出，疑似零向量等未确认结果会阻止入选。

[非恒色局部复核与排布选优](../docs/MAINTENANCE_10.md)使用 `atlas_mipmaps(sample_domain="CONTINUOUS", local_depth=3, ...)`，报告实际点、上界及归属。`plan_uv_pack(optimize=True, ...)` 在像素模式细搜可用缩放。对每个候选重新烘焙并恢复，收集实际成图和覆盖回执给 `atlas_spacing(..., candidates=...)`，按 `selection.index` 重放同一批中的完整计划。只选所有图均达标且面积足够的候选。

[允许有限串色](../docs/MAINTENANCE_09.md)时给 `atlas_spacing` 传 `sample_domain="CONTINUOUS", max_error=8`，按 RAW RGB8 每通道最多偏差 8 规划。排布前用 `pack_args`，已有固定覆盖时另查 `fixed.minimum_margin_px`。复烤后用同域的 `atlas_mipmaps` 加 `tolerance=8` 复核。可传按归属分组的像素空间三角形，检查斜边内部极值。非恒色归属的 `RISK` 表示证据不足。

[按目标层级反推间距](../docs/MAINTENANCE_08.md)可先在普通 Python 调用 `bt.atlas_spacing(image_size=[512, 512], levels=[2.5])`。确认 `data.feasible` 后，把 `pack_args`、`bake_args` 分别展开给排布和投射预检。传入已有图集回执可另看 `fixed`。AO 投射用 `ao_samples` 显式指定 1 至 4096 次采样，法线投射用 `normal_y="POS_Y"` 或 `"NEG_Y"`。在 `atlas_mipmaps` 的 NORMAL 模式同时指定 `normal_y` 和 `receiver_y` 可单独检查绿通道约定。

[逐岛、三线性和方向误差](../docs/MAINTENANCE_07.md)使用同一 `atlas_mipmaps` 入口。多岛图集优先保留 `data.atlas.island_profile`。使用 `levels=[2.5], filters=["TRILINEAR"]` 对照小数层级。颜色图按文件编码选择 `color_space="SRGB"` 或 `"RAW"`。法线图用 `"NORMAL"`，方向误差按度统计。传入 `points=[[x,y]]` 可以同时读出左下原点的核心像素样本。

[缩小过滤与 MipMap 串色](../docs/MAINTENANCE_06.md)可在普通 Python 中用 `atlas_mipmaps(path=绝对路径, profile=覆盖回执, levels=[1, 2, 3], timeout=120)` 复读 RGB8。正边距用 `data.atlas.edge_check.profile`，零边距用 `data.atlas.profile`。按 `results` 中的层级与过滤方式检查跨对象和背景贡献，区分可见差异、潜在风险与读取错误。像素排布和共用图集预算为 4,194,304 像素。

多个对象要共用一张图时，先用 [`plan_uv_pack`](../docs/UV_PACK.md) 规划同名 UV 层，`model(keep=True, plan=...)` 在独立副本排布。对当前结果重新做 [`plan_bake_execution`](../docs/ATLAS_BAKE.md) 预检，传 `object_uids`。烘焙要求分区互斥。恢复时先完成烘焙收尾，再用同一个 `restore_model` 凭据撤回整组排布。见[第四轮实测](../docs/MAINTENANCE_04.md)。

把三项组合使用时请参阅[第三轮维护实测](../docs/MAINTENANCE_03.md)，其中有跨对象图集检查、原始边与求值几何的区别，以及保留修改、烘焙和恢复的次序。

## 重复点预检与独立网格

```python
import BlenderTools as bt

def inspect_repair(uid):
    return bt.batch([
        {"tool": "plan_single_user", "args": {"uid": uid}},
        {"tool": "plan_weld", "args": {"uid": uid, "epsilon": 1e-6, "limit": 5}},
    ])
```

`plan_single_user` 检查全文件直接使用这个网格的对象。已有其他使用者时，可单独给目标一份独立的 Mesh 和形态键 Key，继续引用原材质。`plan_weld` 自带副本保护，无需先执行单用户化。两个计划都要求对象模式和当前视图层内的本地可编辑目标，预检不创建数据块。

**先读 `ok`，再读 `data.ready`。** `READY` 表示可以用完整的 `data` 调用 `bt.model`。`NO_CHANGE` 表示已是唯一使用对象或没有重复点。`BLOCKED` 表示整次操作被阻止，检查 `blockers` 与 `conflicts`。没有可执行变更时 `model` 不会创建副本。

`plan_weld` 按原始网格全部顶点的局部欧氏距离检查。`epsilon` 默认 1e-6 BU，0 表示完全重合。每组保留最低序号的原始位置，不取平均。`candidate_count` 含歧义候选，`remove_count` 是允许移除的数量，`expected` 在可执行时给出预计顶点、边、面和面角数。`pairs` 每项为 [源序号, 保留序号]，仅用于查看。`limit` 为 1 至 100，每种证据单独截断，不影响执行范围。请勿自行裁剪或修改计划。

- 链式归属不清、折叠边面、新增重面、多面共边、绕序冲突、分离面扇会阻止焊接。权重、各形态键位置、点属性或合并边的标记与属性不兼容时也会阻止。只要有一组冲突，全部保持原样。
- 共享边两侧的 UV 和面材质可以不同。工具在副本上按顶点映射、面绕序与面角位置核对原有属性，包括各层 UV 和固定点。`original` 与 `edited` 描述两份原始网格，`before` 与 `after` 描述对象实际求值。保留后对同一对象重新预检，应返回零候选。
- 当前拒绝链接或覆盖网格、网格或形态键上的动画数据、已知不支持的属性、自定义法线和蒙皮层。对焊接另检查顶点父级和部分依赖顶点编号或缓存的修改器。完整口径见[网格修复验收](../docs/PHASE_TWO_REPAIR.md)。

## 显式写入与恢复

**只在允许修改的场景使用。** `bt.model` 需要传入单个成功计划的完整 `data`，执行前会重新预检。默认预演有临时写入，可能触发回调和标脏文件。`keep=True` 保留真实变更。下面的例子把两种写入分开，不自动执行。

```python
def preview(plan):
    return bt.model(plan=plan)

def keep_change(plan):
    return bt.model(plan=plan, keep=True)

def restore_change(kept):
    return bt.restore_model(token=kept["data"]["recovery"])
```

先查 `ok`，再比较 `before` 和 `after` 的数量、局部与世界范围以及 `geometry_id`。`geometry_changed` 指这些读数是否变化，不判断创作目标已达成。核实预演 `restored=True` 后，按需保留其中一个计划，后续操作重新预检。修改器操作只改变目标对象的栈，不应用修改器，不隐藏或删除切割器。网格与曲线编辑只让目标改用独立副本。所有操作均保持活动对象、选择和模式。

保留成功后保存 `recovery`。它只在同一已加载模块与宿主会话有效，成功恢复后失效。多步变更按反序恢复。重新加载文件、撤销、进程退出或重新导入库后不能依靠它恢复工作，先保留独立备份。修改器恢复只逆向移动或移除可核实归属的新增项。网格和曲线恢复重新挂接原数据，核准副本完整性和零引用后才移除它。原件若仅有一个使用者，保留副本时可能成为零用户数据，不要在恢复前清理孤立项。库不清脏或自动保存。若未能核准副本内容，检查 `error.details.copy_uid` 与实际引用，保留现场。

## 批量与失败

```python
import BlenderTools as bt
result = bt.batch([
    {"tool": "scene", "args": {"fields": ["mode", "frame", "dirty"]}},
    {"tool": "objects", "args": {"type": "MESH", "fields": ["uid"]}},
    {"tool": "mesh", "args": {"fields": ["vertices", "uv_layers", "shared"]}},
], timeout=5)
```

单批 1 至 32 项，只接受查询和只读预检。每项需要 `tool`，`args` 可省略。先校验整批结构与参数，再逐项重新解析现场。检查 `requested`、`completed` 与 `results`。失败时 `phase` 区分 `preflight` 和 `read`，`failed_index` 从零开始。每项状态为 `ok`、`error` 或 `skipped`。第一个错误会停止后续读取。`atomic=False`，不提供快照隔离或撤销。

只在 Blender 主线程执行。单次或整批共用 `timeout` 秒数，默认 5，允许大于 0 且不超过 3600。按单调时钟在读取前、遍历、排序取键和返回时检查。无法强制中断单个宿主调用或底层排序。远程连接超时另行判断。

| 错误码 | 处理 |
|---|---|
| `UNKNOWN_TOOL`、`INVALID_ARGUMENT`、`INVALID_BATCH`、`INVALID_STEP` | 查签名和参数类型，修正输入 |
| `NO_HOST`、`WRONG_THREAD`、`NO_CONTEXT` | 核对实际 Blender 进程、主线程和场景 |
| `NO_ACTIVE`、`NOT_FOUND`、`AMBIGUOUS`、`IDENTITY_MISMATCH` | 重新查询范围、名称和 UID，不自行改选 |
| `NOT_MESH`、`NOT_CURVE`、`NOT_ARMATURE`、`WRONG_MODE`、`EVALUATED` | 核对对象类型、模式和数据来源 |
| `BONE_NOT_FOUND`、`INVALID_HIERARCHY` | 核对骨架对象、精确骨名及父级关系 |
| `SINGULAR_TRANSFORM`、`EVALUATION_MISMATCH` | 检查父骨缩放、求值骨骼和约束次序，停止使用不可靠读数 |
| `NO_BINDING`、`AMBIGUOUS_BINDING`、`BINDING_UNAVAILABLE` | 先查 bindings 核对修改器和骨架目标及模式 |
| `INVALID_GROUP`、`INVALID_WEIGHT` | 检查未知或重复的顶点组引用、权重范围或非有限值 |
| `WEIGHT_BLOCKED` | 查看权重预检的 `blockers`，核实已有记录、组锁、余额、影响数、遮罩、使用者和绑定配置 |
| `NO_SHAPE_KEYS`、`SHAPE_KEY_NOT_FOUND`、`SHAPE_BLOCKED` | 复查网格、键名、相对关系、锁、遮罩、动画和驱动依赖，避免继续旧计划 |
| `CURVE_BLOCKED` | 核实样条、手柄约束、共享关系与曲线数据依赖，查看只读预检的 blockers |
| `NOT_IN_VIEW_LAYER`、`EVALUATION_UNAVAILABLE`、`CONTEXT_CHANGED` | 核对视图层、帧和求值对象身份。若曾写入，先检查恢复状态 |
| `UV_LAYER_NOT_FOUND`、`UV_ISLAND_NOT_FOUND`、`INVALID_GEOMETRY` | 核对原始层、容差、岛 id、面角与边的引用关系，不创建或修复数据 |
| `WRITE_IN_BATCH`、`BUSY` | 写入只能单项执行，禁止在写入中递归修改 |
| `MODIFIER_NOT_FOUND`、`INDEX_OUT_OF_RANGE`、`NO_CHANGE`、`PINNED` | 重查栈、索引和固定项 |
| `READ_ONLY`、`NAME_CONFLICT`、`ANIMATED_PATH`、`DEPENDENCY_CYCLE` | 检查对象来源、重名、已有动画及布尔依赖 |
| `EMPTY_MESH`、`SINGULAR_TRANSFORM` | 检查求值网格和布尔变换 |
| `STALE_PLAN`、`UNKNOWN_RECOVERY` | 核实会话和现场，旧计划或旧凭据不可继续使用 |
| `SCULPT_BLOCKED`、`INVALID_ATTRIBUTE` | 检查使用者、动态拓扑、多级细分、隐藏范围、缺层和属性的域、类型及长度 |
| `REPAIR_BLOCKED`、`ATTRIBUTE_MISMATCH` | 查看预检冲突和保护范围，核对原始网格与副本，停止焊接、UV 或雕刻属性编辑 |
| `CHANGE_FAILED`、`CHANGE_MISMATCH`、`RESTORE_CONFLICT`、`RESTORE_FAILED` | 查看 `error.details.restored` 与现场，保留冲突，不盲目重试或清理 |
| `TIMEOUT`、`INVALID_RESULT`、`HOST_ERROR` | 核对现场和已完成项，不采信失败结果 |

显式恢复在逆操作前检查时限。逆操作开始后和写入失败的自动补偿期间允许超出时限。连接超时先核对实际状态，禁止自动重发。实测范围见[第一阶段](../docs/PHASE_ONE.md)、[第二阶段首批](../docs/PHASE_TWO.md)和[建模验收](../docs/PHASE_TWO_MODELING.md)。
