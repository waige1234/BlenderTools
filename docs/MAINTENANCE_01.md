# 首轮维护 · 预检的执行与恢复

2026-12-28，Windows，Blender 5.1.2，构建 `ec6e62d40fa9`。对照[整体验收](PROJECT_ACCEPTANCE.md)的冻结版 `5f5f06f`。本轮只扩充帮助与核查，保留原有调用方式和读写边界。

## 从预检找到下一步

在项目根目录运行 `python -B -X utf8 -m BlenderTools help plan_clip_exchange`。也可在普通 Python 中查看，无需启动 Blender。

```python
import BlenderTools as bt

info = bt.help("plan_clip_exchange")
print(info["execute"], info["restore"])
print(info["restore_from"], info["restore_arg"], info["recovery_notes"])
if info["execute"]:
    print(bt.help(info["execute"])["signature"])
    print(bt.help(info["restore"])["signature"])
```

- 37 个预检都只读，均可放入 `batch`。执行与恢复分别单独调用。`execute` 指向可接受完整预检 `data` 的工具。`restore` 指向该工作流的恢复工具。两者为空表示仅报告。旧版本缺字段时查[冻结版清单](PHASE_TEN_REVIEW.md#预检与执行)。
- 核对 `ok` 后再看工具实际返回的状态、阻止原因、目标和影响范围。部分早期工具直接拒绝无效请求，没有统一的 `ready` 开关。预检通过也不授权写入。执行前查执行工具自身的条件和参数，不能把预检的 `read_only` 或文件标志套给后续操作。
- `restore_from` 是从执行返回最外层起算的字段路径，`restore_arg` 是恢复调用中的参数名。只有实际返回了凭据才可使用。先看 `recovery_notes`，核实同一进程、模块和现场。冲突时保留外部变化，先核查再处理。超时后不要重发写入。

## 工作流清单

| 预检 | 执行 | 恢复 | 返回路径 → 恢复参数 |
|---|---|---|---|
| 下列 23 个局部编辑 | `model` | `restore_model` | `data.recovery` → `token` |
| `plan_clip_exchange` | `export_clips` | `restore_exchange` | `data.receipt` → `receipt` |
| `plan_clip_conform` | `conform_clip` | `restore_clip` | `data.token` → `token` |
| `plan_viewport` | `apply_viewport` | `restore_viewport` | `data.recovery` → `token` |
| `plan_cache_repair` | `repair_cache_copy` | `restore_cache_copy` | `data.recovery` → `token` |
| `plan_bake_execution` | `bake` | `restore_bake` | `error.details.recovery` → `token` |
| `plan_render_still` | `render_still` | `restore_still` | `error.details.recovery` → `token` |
| `plan_render_sequence` | `render_sequence` | `restore_sequence` | `error.details.recovery` → `token` |

本轮补齐前 3 行中的 20 项。两个片段工具与以下 18 个局部编辑原来都缺少入口声明。

- 建模与属性共 8 项，`plan_move`、`plan_boolean`、`plan_bevel`、`plan_single_user`、`plan_weld`、`plan_uv_transform`、`plan_curve_edit`、`plan_sculpt_edit`。
- 角色共 4 项，`plan_weight_edit`、`plan_shape_edit`、`plan_pose_edit`、`plan_constraint_edit`。
- 动画共 6 项，`plan_keyframe_edit`、`plan_nla_edit`、`plan_retarget_transfer`、`plan_support_edit`、`plan_adaptive_support`、`plan_support_ik`。
- 原已声明的另外 5 个局部编辑继续走 `model`，包括 `plan_material_edit`、`plan_texture_edit`、`plan_udim_edit`、`plan_geometry_input_edit`、`plan_compositor_edit`。

**仅报告的 7 项**为 `plan_retarget`、`plan_export`、`plan_animation_export`、`plan_bake`、`plan_cache_impact`、`plan_cache_invalidation`、`plan_cache_playback`。例如 `plan_bake` 只检查目标，要烘焙时另做 `plan_bake_execution`。不得通过名称相似性自动派发。

## 恢复边界

- 前三行默认试写后恢复或清理，`keep=True` 才保留。`model` 预演也可能标脏文件。片段导出须另给不存在的新目录绝对路径 `output`，恢复需完整回执和未变的整包文件。接收校正只接受其自身返回的令牌。
- 视口需在原窗口显式恢复。缓存只修复新副本，关闭使用该副本的宿主后再恢复副本。
- 最后三行正常流程自动恢复。恢复冲突时的凭据仅用于恢复现场，不删除已交付文件。窗口烘焙运行中用 `finish_bake` 收尾，补交使用 `resume_bake` 和 `resume`。序列续渲携 `resume` 重新预检。具体条件见[调用说明](../BlenderTools/README.md)。

## 对照与复测

- 在禁用站点包的独立 Python 中分别载入冻结版与维护版，逐项比较 129 个入口的目录、签名、示例、既有帮助键值和命令行 JSON。37 项仅增加字段，另外 92 项帮助未变。22 个写入或状态入口继续拒绝批量执行。
- 交互实例两版读数一致。两版后台回执中 98 个工厂样例和 32 个专用场景样例的调用结果、就绪标志、快捷调用与统一调用一致性、返回字节数均相同。耗时单独记录。另在独立进程分版复跑曲线和雕刻，除进程身份与各自保存的文件指纹外结果一致。
- 在共享蒙皮样例中按帮助查找执行及恢复入口。默认试写后读数复原，保留修改后仅预期顶点在第 1、3、5 帧位移约 0.29646、0.38780、0.58128。外部形态键变化触发恢复冲突，解除后成功恢复，重复令牌被拒。重开副本后几何与质量状态复原，编辑前、编辑后和恢复后的三份渲染分别与冻结版逐像素一致。
- [离线核查](../tools/audit_compatibility.py)与[专项复核](../tools/review_phase_ten.py)根据独立清单拒绝缺项、错误执行、恢复工具或凭据错配。按[复测流程](../tests/README.md#首轮维护复测)生成当前版本证据。帮助摘要随新增字段改变，冻结版回执留给对应源码复核。严格限定 JSON 键集合的调用方需允许新增字段。未扩大宿主、交换精度或跨会话恢复范围。
