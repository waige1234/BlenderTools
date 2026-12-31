# BlenderTools 开发计划

**进度**　[第零阶段只读审计](docs/PHASE_ZERO.md)和[第一阶段基础查询与恢复验收](docs/PHASE_ONE.md)已完成。第二阶段已通过[三种网格来源与诊断](docs/PHASE_TWO.md)、[修改器顺序与可恢复建模](docs/PHASE_TWO_MODELING.md)、[独立网格与重复点修复](docs/PHASE_TWO_REPAIR.md)、[多层 UV 岛与可恢复变换](docs/PHASE_TWO_UV.md)、[传统曲线检查与编辑](docs/PHASE_TWO_CURVE.md)和[雕刻辅助与共享保护](docs/PHASE_TWO_SCULPT.md)六批实机验收。[覆盖复核](docs/PHASE_TWO_REVIEW.md)已完成，第三阶段[骨架与姿势检查](docs/PHASE_THREE_RIG.md)、[绑定与权重检查](docs/PHASE_THREE_SKIN.md)、[精确权重编辑与恢复](docs/PHASE_THREE_WEIGHT_EDIT.md)、[形态键与驱动](docs/PHASE_THREE_SHAPE.md)、[姿势依赖与局部编辑](docs/PHASE_THREE_POSE_EDIT.md)和[约束调整与恢复](docs/PHASE_THREE_CONSTRAINT_EDIT.md)六批已验收并完成[覆盖复核](docs/PHASE_THREE_REVIEW.md)。第四阶段已完成[动作、槽位、曲线与 NLA 检查](docs/PHASE_FOUR_ANIMATION.md)、[关键帧区间编辑](docs/PHASE_FOUR_KEYFRAME_EDIT.md)、[NLA 时间与条带调整](docs/PHASE_FOUR_NLA_EDIT.md)、[跨角色重定向预检](docs/PHASE_FOUR_RETARGET.md)、[跨角色动画传递](docs/PHASE_FOUR_RETARGET_TRANSFER.md)、[单点支撑修正](docs/PHASE_FOUR_SUPPORT_EDIT.md)、[八批复核](docs/PHASE_FOUR_REVIEW.md)、[自适应插键与多点冲突](docs/PHASE_FOUR_ADAPTIVE_SUPPORT.md)和[局部两骨 IK 修正](docs/PHASE_FOUR_SUPPORT_IK.md)。第五阶段已完成[四种格式预检与独立复读](docs/PHASE_FIVE_EXCHANGE.md)、[材质与多动作交换预检](docs/PHASE_FIVE_DEPENDENCIES.md)、[校正与独立片段恢复](docs/PHASE_FIVE_CLIPS.md)、[分支骨架与时间对照](docs/PHASE_FIVE_VARIANTS.md)、[叶骨与按秒校时](docs/PHASE_FIVE_FIDELITY.md)、[键间和轴向](docs/PHASE_FIVE_INTERVALS.md)、[四元数插值补偿](docs/PHASE_FIVE_ROTATION.md)、[帧时间与源采样损失](docs/PHASE_FIVE_PRECISION.md)、[源端自适应补采](docs/PHASE_FIVE_ADAPTIVE.md)、[局部探测与独立复核](docs/PHASE_FIVE_LOCAL.md)、[源键与 NLA 窄峰定位](docs/PHASE_FIVE_HINTS.md)、[近键求值与交接预警](docs/PHASE_FIVE_NEAR.md)、[削减补采与邻键残差](docs/PHASE_FIVE_REDUCE.md)、[原中点保护与独立复核](docs/PHASE_FIVE_PROTECT.md)、[近键平台与冲突预警](docs/PHASE_FIVE_PLATFORM.md)、[局部补采方案选择](docs/PHASE_FIVE_SELECTION.md)、[近键平台过渡修正](docs/PHASE_FIVE_EDGE.md)、[接收端局部时间限制](docs/PHASE_FIVE_WINDOW.md)、[接收端窄峰斜坡修正](docs/PHASE_FIVE_RAMP.md)、[宽峰与浮点时钟](docs/PHASE_FIVE_CLOCK.md)、[源拐点与连续采样键](docs/PHASE_FIVE_CORNERS.md)、[源通道归属与子帧包络](docs/PHASE_FIVE_OWNERSHIP.md)、[异步分量与形态贝塞尔](docs/PHASE_FIVE_COMPONENTS.md)、[姿势贝塞尔与静止轴换基](docs/PHASE_FIVE_COUPLED.md)、[高曲率姿势与源四元数](docs/PHASE_FIVE_CURVATURE.md)、[两级旋转骨链和近键时钟](docs/PHASE_FIVE_CHAIN.md)、[材质与图块交换](docs/PHASE_FIVE_IMAGES.md)、[Blender 到 Cascadeur](docs/PHASE_FIVE_CASCADEUR.md)、[Blender 到 Unreal Engine](docs/PHASE_FIVE_UNREAL.md)及[第五阶段收尾复核](docs/PHASE_FIVE_REVIEW.md)。第六阶段完成[材质归属、组实例与着色插口](docs/PHASE_SIX_MATERIALS.md)、[局部材质编辑与恢复](docs/PHASE_SIX_MATERIAL_EDIT.md)、[纹理依赖与局部替换](docs/PHASE_SIX_TEXTURES.md)、[多图块检查与局部替换](docs/PHASE_SIX_UDIM.md)、[几何节点与最终几何](docs/PHASE_SIX_GEOMETRY_NODES.md)、[几何节点局部输入调整](docs/PHASE_SIX_GEOMETRY_INPUT.md)、[合成节点只读检查](docs/PHASE_SIX_COMPOSITOR.md)和[共享合成树局部编辑](docs/PHASE_SIX_COMPOSITOR_EDIT.md)八批实测，已通过[覆盖复核](docs/PHASE_SIX_REVIEW.md)。第七阶段已完成[进入检查](docs/PHASE_SEVEN_PREREQUISITES.md)、[首批静帧对照](docs/PHASE_SEVEN_RENDER.md)、[单帧渲染与恢复](docs/PHASE_SEVEN_STILL.md)、[短序列预检与续渲](docs/PHASE_SEVEN_SEQUENCE.md)、[视口取景与恢复](docs/PHASE_SEVEN_VIEWPORT.md)、[烘焙只读预检](docs/PHASE_SEVEN_BAKE.md)、[独立副本烘焙与恢复](docs/PHASE_SEVEN_BAKE_EXECUTION.md)和[六批复核](docs/PHASE_SEVEN_REVIEW.md)。第八阶段已完成[进入检查](docs/PHASE_EIGHT_PREREQUISITES.md)、[首批模拟与缓存只读检查](docs/PHASE_EIGHT_PHYSICS.md)、[点缓存影响及失效预检](docs/PHASE_EIGHT_CACHE.md)、[独立缓存包检查与可恢复副本修复](docs/PHASE_EIGHT_PACKAGE.md)、[多对象多槽选择性修复](docs/PHASE_EIGHT_SLOTS.md)、[不同帧段与非连续回放](docs/PHASE_EIGHT_RANGES.md)和[首帧与多帧缺口、子帧回放](docs/PHASE_EIGHT_GAPS.md)六批及[覆盖复核](docs/PHASE_EIGHT_REVIEW.md)。第九阶段已完成[进入检查](docs/PHASE_NINE_PREREQUISITES.md)、[首批异步只读任务](docs/PHASE_NINE_TASKS.md)、[第二批游戏资产质量检查](docs/PHASE_NINE_ASSETS.md)、[第三批角色质量检查](docs/PHASE_NINE_RIG_CHECK.md)、[第四批动画质量与交换约束检查](docs/PHASE_NINE_ANIMATION_CHECK.md)和[第五批自动回归](docs/PHASE_NINE_REGRESSION.md)，[五批复核](docs/PHASE_NINE_REVIEW.md)通过。第十阶段已完成[进入检查](docs/PHASE_TEN_PREREQUISITES.md)、[首批兼容性审计](docs/PHASE_TEN_COMPATIBILITY.md)、[第二批正向样例与恢复核查](docs/PHASE_TEN_COVERAGE.md)及[第三批干净副本与交付审计](docs/PHASE_TEN_DELIVERY.md)，通过[三批收尾复核](docs/PHASE_TEN_REVIEW.md)。已完成[项目整体验收前置检查](docs/PROJECT_ACCEPTANCE_PREREQUISITES.md)与[项目整体验收](docs/PROJECT_ACCEPTANCE.md)，冻结候选在已测范围内通过。本文把首版设想中的 52 个模块按工作流程分组。名称用于规划，可以根据审计结果合并、直接复用现有能力或暂缓。验收以任务效果为准。

## 目标与判断依据

减少三类成本。第一类是每次都要重新生成对象遍历、模式判断、数据转换和恢复代码。第二类是为了定位目标而反复往返。第三类是回传大段无关网格、动画或节点数据。保持几何、姿势和文件结果的准确性优先。

选一个场景，以相同输入、相同目标和相同输出字段对照原有专用工具、必要的临时 Python 与新增封装。分别记录请求数、代码行数、请求和回传字节、总耗时、结果偏差、成功恢复及额外依赖。只在有真实可比用量时报告 Token 差额。根据结果把任务分为直接使用、加保护、组合调用、新增实现或暂缓。

## 第零阶段 · 确认现有能力和起始成本

1. **复核连接**。定位本轮 Blender 实例、版本、扩展与当前客户端，区分交互实例和指定文件的后台实例。保存工具名、输入、输出示例摘要、副作用与证据等级。换版本后按名称和参数比较差异。
2. **先读状态**。从数据块计数和对象层级开始，在较小样例上查一个实际存在的对象。区分活动对象与选择，检查视图层、模式、当前帧、单位、帧率和保存状态。只读基线不切换模式、选区、帧或工作区。
3. **核对缺口**。用自带 API 文档与本机构建脚本查参数。专用工具无法返回时，再通过最少量只读 Python 补齐所缺字段。记录直接入口实际返回的空值、错误和截断。不要为了完成测试自动执行所有已发现工具。
4. **选三个基准**。场景与选区摘要，单网格的顶点、面、UV 层和共享情况，角色动作归属与当前姿势。无网格或角色时返回明确空状态，另约专用样例验证非空路径。比较原始数据与最终求值数据的适用范围。
5. **形成决策**。按[验收模板](docs/VALIDATION_TEMPLATE.md)输出本机清单、功能缺口、三条基线的完成情况和第一批最小接口。标明只读实测、静态确认、未测和阻塞。后续阶段按优先级推进，不需先写完所有候选类。

本阶段完成的标准是下一次能发现同一能力、复查同一读数，且没有改变用户现场。连接不可用时先交付静态部分与具体阻塞，不将静态推断列为实机通过。

**本轮边界**　Blender 5.1.2 已测 5 个交互入口和 3 个文档入口，其余 18 个仅核对声明与源码。三轮只读基线一致。非空角色、编辑模式和多用户网格待专用样例。后台可能触发脏文件另存副本，未调用。第一批先按相同字段复核场景、对象和原始网格三个查询，再单独安排可逆写入验证。

## 候选模块分配

| 阶段 | 数量 | 候选模块 |
|---|---:|---|
| 1 基础访问与保护 | 9 | `Core`、`Context`、`Scene`、`Object`、`Collection`、`Selection`、`Transform`、`Transaction`、`Bridge` |
| 2 网格与建模 | 8 | `Mesh`、`Modeling`、`Topology`、`Modifier`、`Boolean`、`Curve`、`Sculpt`、`UV` |
| 3 骨架与角色 | 7 | `Armature`、`Rigging`、`Weight`、`Constraint`、`Pose`、`IK`、`ShapeKey` |
| 4 动画 | 5 | `Animation`、`Keyframe`、`FCurve`、`NLA`、`Retarget` |
| 5 交换与联动 | 5 | `FBX`、`GLTF`、`USD`、`Cascadeur`、`Unreal` |
| 6 材质与节点 | 5 | `Material`、`Shader`、`Texture`、`GeometryNodes`、`Compositor` |
| 7 视口与渲染 | 6 | `Camera`、`Lighting`、`World`、`Viewport`、`Render`、`Bake` |
| 8 模拟与缓存 | 4 | `Physics`、`Cloth`、`Hair`、`Particle` |
| 9 验证与任务管理 | 3 | `Jobs`、`Validation`、`Regression` |
| 10 兼容性和交付 | — | 复核索引、文档、可分发范围与维护流程 |

第一阶段起就要有超时、输入预检、错误回执和最小测试。第九阶段再将各批实测整合为通用验证工具。第 6、7 阶段的独立需求可以提前。跨软件部分取决于源端和目标端可用性，不阻塞 Blender 独立工作。

## 分阶段实施与验收

### 1. 基础访问、上下文与恢复

- 分离普通 Python 的签名、数值、报告与宿主内的 `bpy` 操作。设计小型查询目录、单项帮助、命名调用和带逐项回执的批处理。明确工具的只读或修改属性、所需模式、前置条件和失败返回。
- 首个交付建议做场景摘要、按条件查询对象和单网格统计。支持数量限制、分页、字段筛选、空结果和身份歧义。用稳定的对象定位信息核验当前文件、场景、视图层、集合及数据来源，避免跨重开保留对象句柄。
- 在专用副本上验证一次可恢复的小变换。覆盖父子关系、非均匀缩放、共享数据、隐藏对象、多集合链接以及活动对象与选择不同。记录原状态和异常后的差异。
- **通过条件**　普通 Python 不需启动 Blender 就能查接口。摘要与直接读取一致。输入有误不写入，正常和失败路径都不意外修改对照对象或用户环境。

**完成范围**　`catalog`、`help`、`call`、`batch` 与 `scene`、`objects`、`mesh` 已实现。交互读取与直接查询同字段一致。独立后台样例通过共享、链接同名、筛选分页、模式保护和两种恢复路径。小变换仅在验收脚本内实现，公开接口均为只读。未建立常驻桥接服务或通用写入事务。

### 2. 网格、拓扑、UV 与建模

**首批完成**　`mesh`、`topology`、`uv` 已支持 `ORIGINAL`、`EDIT` 和 `EVALUATED`。实测阵列修改器、未同步编辑顶点、多对象同时编辑、共享网格、缺 UV、不同层的接缝和闭壳共点。另查了候选建模操作的注册与模式条件。

**第二批完成**　`modifiers`、`plan_move`、`plan_boolean`、`plan_bevel`、`model`、`restore_model` 已验收。共享网格的两种顺序产生不同的求值体积。临时预演、保留后恢复、外部冲突、超时补偿与形态键保护均做了实测。

**第三批完成**　`plan_single_user` 和 `plan_weld` 接入原有建模与恢复入口。独立副本保留两层 UV、面材质、权重、相对形态键和自定义点属性。重复预检零候选。

**第四批完成**　`uv_islands` 分别按岛与整数块分页，`plan_uv_transform` 对原始层整岛预检。已核实固定面角保护、共享副本两层变换、阵列求值、编辑态未同步数据与逆序恢复。

**第五批完成**　`curve`、`curve_points` 分页检查传统曲线。`plan_curve_edit` 支持折线控制点、自由手柄贝塞尔锚点与手柄、开闭状态。已独立验证共享副本、两类曲线的采样几何、混合样条及恢复。

**第六批完成**　`sculpt` 已验证基础网格的遮罩、面组、分域隐藏、动态拓扑与多级细分状态。`plan_sculpt_edit` 对常规对象模式网格预检单列赋值，`model` 在独立副本核对属性和求值几何，`restore_model` 检查两侧使用者后按逆序恢复。动态拓扑、雕刻模式、多级细分和隐藏标记编辑不在写入范围。

**覆盖复核完成**　按主机效果和恢复证据核对六批交付，7 个后台台架均已复跑。法线与材质索引异常主要由离线样例验证。UV 岛间重叠检测、自动重排、受约束手柄编辑、应用修改器和其他拓扑修复仍需单独验收。详见[覆盖与遗留项](docs/PHASE_TWO_REVIEW.md)。

- 区分对象模式、编辑模式和依赖图求值后的网格。先实现数量、边界、孤立或重复元素、法线、材质槽、UV 及非流形检查。把检测范围、阈值、单位和证据索引返回给调用者。
- 对常见建模操作、布尔、曲线、修改器顺序、UV 操作和雕刻辅助逐项审计。默认保留可编辑修改器。应用、焊接、删除、重拓扑、UV 重排和烘焙必须考虑形态键、权重、法线与共享数据。
- **样例与验收**　封闭立方体、有开口或重叠的合成网格、带 UV 接缝模型、共享网格的两个对象、含修改器的非均匀缩放物体。对比编辑前后顶点、边、面、面角、UV 和求值包围盒。缺 UV 的只读检查不得新建 UV。修复后再次运行应无额外变化或明确报告剩余问题。

### 3. 骨架、姿势、约束与权重

**首批完成**　`armature`、`bone_collections`、`pose_bones` 和 `constraints` 已通过[实机验收](docs/PHASE_THREE_RIG.md)。两套不同骨长的链对照编辑骨、静止骨、集合、共享关系、骨架对象与姿势骨约束，独立核对五种空间的骨端、方向和矩阵。另验证单骨驱动、锁定权重组和形态键叠加的实际顶点位移。本批只交付检查入口。

**第二批完成**　`bindings`、`weight_groups`、`weights` 已通过[绑定与权重验收](docs/PHASE_THREE_SKIN.md)。已核对多修改器歧义、辅助骨和未匹配组、锁定、未绑定、权重和异常、超限及全量统计。提供单点只读归一化预览，独立验证两根变形骨的线性混合与形态键叠加、共享网格对照和逆序恢复。

**第三批完成**　`plan_weight_edit` 已通过[精确赋值、归一化与恢复验收](docs/PHASE_THREE_WEIGHT_EDIT.md)。核对指定点的已有记录、锁定组、遮罩与形态键依赖，在独立副本上写入并验证共享对照。实测保留锁定值的归一化可以改变混合比例，已分别记录存储值、实际位移、冲突和恢复效果。

**第四批完成**　`shape_keys`、`shape_drivers` 和 `plan_shape_edit` 已通过[形态键、驱动与局部编辑验收](docs/PHASE_THREE_SHAPE.md)。复核相对链、双向直接驱动、动作槽和 NLA，验证共享对象、三种遮罩权重和骨架线性混合下的实际形变，覆盖独立副本、冲突及恢复。

**第五批完成**　`pose_dependencies` 和 `plan_pose_edit` 已通过[姿势依赖与局部编辑验收](docs/PHASE_THREE_POSE_EDIT.md)。核对姿势通道、锁、连接骨、约束、驱动、动作槽和 NLA，实测对象及姿势模式的局部通道编辑、五种空间的骨端、双骨线性混合、共享对照、异常补偿与逆序恢复。

**第六批完成**　`constraint_dependencies` 和 `plan_constraint_edit` 已通过[双骨架简单约束调整验收](docs/PHASE_THREE_CONSTRAINT_EDIT.md)。实测复制位置、旋转及缩放，比较影响值、目标空间和顺序对最终姿势与线性蒙皮的作用。分别核对参数写入、整栈结果、完整复制目标差距和逆序恢复。

[第三阶段覆盖复核](docs/PHASE_THREE_REVIEW.md)确认已测范围通过。任意指定空间反求、复杂 IK、自动分配与剪枝仍待专项验收。

- 枚举骨架层级、骨骼集合、静止姿势、编辑骨骼和姿势骨骼。按目标空间读写变换，检查旋转模式、锁、约束、驱动、父级和骨架对象自身变换。记录直接驱动值与实际求值结果。
- 绑定和蒙皮先提供检查及预览。检测未绑定顶点、无对应骨骼的组、超限影响、权重和与锁定组。分开处理变形骨和辅助骨。形态键保留基础形态、相对关系、滑块与驱动。
- **样例与验收**　使用两套比例不同的合成骨架、带 IK 或复制约束的链、锁定权重和形态键。比较末端误差、角差、形变结果与未选顶点。不可达或受约束姿势允许报告部分完成，不得虚报成功。

### 4. 动作、曲线、NLA 与重定向

**首批检查**　`animation`、`actions`、`action_slots`、`action_bindings`、`fcurves`、`keyframes`、`nla_tracks`、`nla_strips` 已接入[统一帮助与调用](BlenderTools/README.md#动作绑定与动画检查)。[首批台架](docs/PHASE_FOUR_ANIMATION.md)按动作时间检查双槽曲线与手柄，在分数场景帧核对约束后的世界骨端，并独立核对 NLA、共享形态键和另存重开。

**第二批完成**　`plan_keyframe_edit` 已通过[区间复制与移动验收](docs/PHASE_FOUR_KEYFRAME_EDIT.md)。按对象、动作槽、路径和分量定位已有通道。保护目标区间内的保留键，用独立副本核实未选槽、插值和手柄。双骨架实测端点、重叠移动、约束跟随、逆序恢复和另存重开。

**第三批完成**　`nla_time`、`nla_contributions` 和 `plan_nla_edit` 已通过[双轨与条带恢复验收](docs/PHASE_FOUR_NLA_EDIT.md)。覆盖普通时间映射与多解、动画时间正查、四种标量混合、缩放、重复、反向、静音和已有单键影响值。逐帧复核受约束骨端、共享动作对照与重开。复杂控制曲线和过渡条带编辑留待单独验证。

**第四批完成**　`plan_retarget` 与 `retarget_motion` 已通过[跨角色重定向预检验收](docs/PHASE_FOUR_RETARGET.md)。核对显式映射与同名匹配、父链、参考姿势、比例和动作绑定。实测根运动和支撑点漂移，区分对象带动、骨骼运动及源角色自身的插值漂移。两项保留为只读入口。

**第五批完成**　`plan_retarget_transfer` 已通过[跨角色动画传递验收](docs/PHASE_FOUR_RETARGET_TRANSFER.md)。在独立目标动作副本上验证根位移缩放、相对父骨的参考姿势补偿、非目标槽保护、三轴旋转和恢复。对每组方案比较 17 个键与 16 个键间中点的实际根运动和支撑点。

**前五批复核**　[覆盖矩阵（已扩展到六批）](docs/PHASE_FOUR_REVIEW.md)核对历史源码、实测证据与边界。第五批已经验证整条目标曲线的替换和恢复，保留旧键与修正键间漂移由第六批单独验收。

**第六批完成**　`plan_support_edit` 已通过[支撑点漂移修正验收](docs/PHASE_FOUR_SUPPORT_EDIT.md)。核对单个指定支撑区间，保留目标旧键及手柄，在动作副本的根位置曲线上插键。按相同时刻分别检查世界绝对漂移、源运动换算量和目标额外偏差。实测不同密度下未参与修正的时刻、局部区间、反向运动、倾斜骨架对象、独立保存及两层恢复。

**前六批复核**　[覆盖矩阵（已扩展到七批）](docs/PHASE_FOUR_REVIEW.md)复核动作检查、区间编辑、条带调整、重定向预检、角色传递和固定密度修正。第六批的不同插键方案留下的未插键时刻集合不同。第七批固定独立子帧集合，分别比较原键、求解和未参与求解时刻。

**第七批完成**　`plan_adaptive_support` 已通过[误差驱动的加密与多点冲突验收](docs/PHASE_FOUR_ADAPTIVE_SUPPORT.md)。按两端旧键的并集分段，限制深度与标量键数，核对多点能否共用根位移。实测四档容限、快慢分段、等分对照、双点共同修正及互斥、旧键和异槽保护、两层恢复与另存重开。

**前七批复核与第八批完成**　[七批证据](docs/PHASE_FOUR_REVIEW.md)确认多支撑点可能无法共用根位移。`plan_support_ik` 已通过[局部骨链预检、可恢复 IK 和原键保护](docs/PHASE_FOUR_SUPPORT_IK.md)。验证非零根运动、同槽与异槽对照、不可达、区间外保护、重开和逆序恢复。仅支持互不干涉的两节共面 Z 铰链。任意空间 IK 与复杂控制器烘焙仍需专项验收。

[八批覆盖复核](docs/PHASE_FOUR_REVIEW.md)已核对各阶段交付的源码与回执。[文件交换前置检查](docs/PHASE_FIVE_PREREQUISITES.md)记录第四阶段完成时的本机算子和参数基线。

- 以本机 5.1 构建为准。明确区分 Action、槽位、层、片段、通道集合、曲线和实际目标。查询不创建槽位或缺失通道。处理多对象共用动作、形态键动画、关键帧插值、句柄、外推、循环和驱动。
- 区间复制与移动先快照完整源数据。重叠区间、端点、关键帧冲突、分数帧、NLA 时间映射、混合、静音与重复要有明确策略。求值采样与原始键单列。跨角色先做层级、参考姿势、映射、根运动和比例检查。
- **样例与验收**　覆盖无动作、两个槽位、相邻和重叠区间、约束驱动、非整数帧率和不同骨长。逐帧比较目标姿势、非目标曲线、首尾连续性和支撑点漂移。验证还原及另存重开，避免只核对曲线数量。

### 5. 文件交换与三端联动

**首批完成**　`exchange_formats`、`plan_export` 已通过[四种格式实机验收](docs/PHASE_FIVE_EXCHANGE.md)。对同一合成角色分别导出 FBX、glTF、GLB、USD，在独立后台进程复读几何、UV、骨架、权重、根运动和蒙皮。已测默认时间偏移、整帧遗漏峰值、半帧与等时长加密、USD 世界材质附属资源。

**第二批完成**　`material_dependencies`、`plan_animation_export` 和 `plan_export` 联合检查[材质与图像依赖、形态键动画和多动作](docs/PHASE_FIVE_DEPENDENCIES.md)。已验证非默认单位和轴向下的文件、静止几何、权重、形态与最终蒙皮，分开记录物理比例、方向变化和按对象拆分动画的影响。

**第三批完成**　`plan_clip_exchange`、`export_clips` 和 `restore_exchange` 通过[可恢复的分片交换实测](docs/PHASE_FIVE_CLIPS.md)。保持源场景帧号，按活动槽与 NLA 条带分别生成文件。核对校正前后的物理尺寸、方向、骨架运动、形态值、纹理和蒙皮，另测临时修改补偿与文件冲突。

**第四批完成**　`plan_clip_exchange` 增加叶骨、分支、偏移根、非整数帧率与片段内子帧键提示。通过[单因素与组合样本](docs/PHASE_FIVE_VARIANTS.md)分别查文件秒数、复读槽和实际求值。已量化叶骨重建、接收帧率和整帧采样损耗。

**第五批完成**　[子帧采样与接收端恢复](docs/PHASE_FIVE_FIDELITY.md)覆盖四种格式和三档帧率。按独立片段核对叶骨长度、文件秒数、两端槽边界、根运动、形态与蒙皮。场景时钟、动作和骨架副本可在同一后台进程恢复。

**第六批完成**　用[四档采样和叶骨轴向对照](docs/PHASE_FIVE_INTERVALS.md)检查相同角色在两种静止方向下的导出时间、校时、旋转、根、形态和蒙皮。区分采样点、键间和共同未采样时刻。实测等长旋转后的拒绝与副本恢复。

**第七批完成**　[键间旋转补偿与自适应插键](docs/PHASE_FIVE_ROTATION.md)在四格式的八倍接收片段中，按五档容限同步增加四元数键。用相同的密集时刻复核原键、世界骨端、根运动、形态、蒙皮和冲突恢复，分别判定局部插值模型及实测方向。

**第八批完成**　[帧时间、多轴旋转与非匀速动画对照](docs/PHASE_FIVE_PRECISION.md)在两种目标时钟下比较原始源、仅靠八倍采样重建的参考动作及四格式实际复读。分列帧号舍入、分量插值和源路径损失，检查完整旋转、骨尾、根、形态、求值蒙皮及恢复。预检增加片段级多轴和非线性提示。

**第九批完成**　[按实测姿势与形变补采](docs/PHASE_FIVE_ADAPTIVE.md)在八倍文件之外提供按档交接记录。比较四种源运动、四种格式及两段动作的原键保护、同步补采、实际形变和恢复。分开核对探测格点与未参与选点的半格时刻。

**第十批完成**　[局部加密与独立残差复核](docs/PHASE_FIVE_LOCAL.md)用实测三点误差定位高曲率区间。加密仅作用于入选区间，独立半格不参与选点。可要求所有档位通过复核才写文件。四格式重新检查接收端实际误差、原键与恢复。

**第十一批完成**　[源动作与 NLA 窄峰定位](docs/PHASE_FIVE_HINTS.md)按绑定槽反查源键，按时刻预算局部补采。比较无提示、仅键时刻和键邻域加密，在相同的密集网格上复读四格式并检查恢复。

**第十二批完成**　[近键求值与交接预警](docs/PHASE_FIVE_NEAR.md)验证不同 NLA 缩放及帧位置下的取键范围。按四种接收时钟分离单精度时间、直接曲线和最终通道偏差，复核四格式的原键、新增键、实际形变及恢复。

**第十三批完成**　[固定预算与邻键残差](docs/PHASE_FIVE_REDUCE.md)在同一组读数上比较保留初选、试删冗余和局部补采。四格式独立复读验证原键和新增键两侧、时钟约束、超差拦截与恢复。局部修正降低了峰值，仍有原独立中点退化。

**第十四批完成**　[原中点保护与独立复核](docs/PHASE_FIVE_PROTECT.md)在固定预算下约束原中点误差，留出独立邻点，验证斜坡补采、实际接收误差和动作恢复。活动动作得到改善，两倍反向 NLA 仍存在平台边缘冲突。

**第十五批完成**　[近键平台与冲突预警](docs/PHASE_FIVE_PLATFORM.md)按动作时间和接收时钟查找风险区间，在交接前逐中点比较普通修正与保护方案。使用反向 NLA 缩放和不同接收帧率对照，复读四种格式并核对预警、形变和恢复。

**第十六批完成**　[局部补采方案选择](docs/PHASE_FIVE_SELECTION.md)在双时钟中点约束下比较平台边缘选点，保留独立复核网格，检查多种接收帧率、反向条带缩放和四格式恢复。

**第十七批完成**　[近键平台过渡修正](docs/PHASE_FIVE_EDGE.md)在上一档实际补采数内修正高帧率奇半步退化和反向长平台突变，保护原键和双时钟原中点，独立复核错位细分时刻与四格式恢复。

**第十八批完成**　[接收端局部时间限制](docs/PHASE_FIVE_WINDOW.md)在接收动作副本上按源平台宽度约束求值，覆盖源速键距不足、反向长平台和 60 fps 错位尖峰，复核原键、原中点、独立边界读数与四格式恢复。

**第十九批完成**　[接收端窄峰斜坡修正](docs/PHASE_FIVE_RAMP.md)复用同一份 WINDOW 交接和全部存键，分开核对反向条带的独立奇半步、错位尖峰、平台边界、原中点与斜坡内部误差，实测修改器数量和逐曲线求值耗时。

**第二十批完成**　[宽峰与浮点时钟](docs/PHASE_FIVE_CLOCK.md)处理第 6、16 帧附近的原键和补采键平台，复核接收时钟重合与缺步，在独立播放器对比完整修正与整数预览。

**第二十一批完成**　[源拐点与连续采样键](docs/PHASE_FIVE_CORNERS.md)分开复核真实近键平台和连续段采样键，逐通道简化完整子帧方案的修改器，实测整场景子帧和整数播放。

**第二十二批完成**　[源通道归属与子帧包络](docs/PHASE_FIVE_OWNERSHIP.md)按实际绑定槽和 NLA 时间映射核实逐通道拐点，比较合并前后的原中点与多角色开销。

**第二十三批完成**　[异步分量与形态贝塞尔](docs/PHASE_FIVE_COMPONENTS.md)拆分根平移分量，处理线性姿势与非线性形态叠加、接收时钟重合和逐片补采上限，复核多角色场景。

**第二十四批**　[姿势贝塞尔与静止轴换基](docs/PHASE_FIVE_COUPLED.md)联合处理 XYZ 叶骨异步分量，核对反向 NLA 与接收轴混合，复测包络缩减及单、多角色子帧耗时。

**第二十五批**　[高曲率姿势与源四元数](docs/PHASE_FIVE_CURVATURE.md)在源场景时间联合求值，按归一化旋转偏差细分控制点。复核恒值平台中段舍入、空档透传和默认线程配对耗时。

**第二十六批**　[两级旋转骨链和近键时钟](docs/PHASE_FIVE_CHAIN.md)按父级相对旋转插值并复核关节位移，验证非共轴 WXYZ、固定接收时钟和精确两倍源时钟。复核同源控制点裁剪、默认线程波动、原键、中点和各独立采样网格。

**第二十七批**　[材质与图块交换](docs/PHASE_FIVE_IMAGES.md)按图块编号核对打包和外部依赖，检查下游插口。以全新进程复读外部和打包底色、带节点组的反色、独立粗糙度及跨块 UV。

**第二十八批**　[Blender 到 Cascadeur](docs/PHASE_FIVE_CASCADEUR.md)以独立轴向标尺和两骨蒙皮角色验证 FBX。接收端调用 CascadeurTools，核对点与面、骨架、轨道与实际蒙皮，将根运动与扣除根运动的残差分开。

**第二十九批**　[Blender 到 Unreal Engine](docs/PHASE_FIVE_UNREAL.md)复用上批标尺和角色，对照两种采样步长与强制重采样。通过 UnrealTools 分开检查导入轨道、冷开后的实际播放、骨架层级与蒙皮顶点。

**收尾复核**　[二十九批证据与实机复测](docs/PHASE_FIVE_REVIEW.md)已覆盖四格式和两个指定接收端的静态与绑定样本。单向范围通过。保留时间重合、键间漏峰、纹理与组语义损耗、UE 额外根骨和实际播放偏差。返回方向按授权另行安排，默认线程性能与复杂骨链继续作为专项。

- 为 FBX、glTF、GLB 与 USD 记录实际可用读写入口和参数差异。明确导出根、选择范围、坐标轴、单位、帧率、采样、动作范围、根骨、形态键与材质外部依赖。区分目标格式的能力和导出器的实际限制。
- 先做仅检查的导出报告。使用独立路径写入，拒绝同名覆盖。导出后在干净进程复读，比较对象、拓扑、骨架、采样时刻、动画、权重、纹理与根运动。允许的格式损耗单独记录。
- 分别测试 Blender → Cascadeur、Blender → UE 以及获授权的返回方向。先文件往返，再考虑实时联动。直接复用目标端已验证的工具。记录两端坐标变换和期望误差，不假定其他项目的固定轴映射普遍可用。
- **通过条件**　接收端资产和绑定角色均有独立证据。文件存在或导入命令返回成功只代表一个步骤。目标端不可用时保留已完成的单端验证。

### 6. 材质、纹理和节点

**进入条件**　[前置探针](docs/PHASE_SIX_PREREQUISITES.md)已验证共享材质、缺图、双层节点组、同名插口和局部断链的小图对照。

**首批完成**　[五项只读入口与渲染对照](docs/PHASE_SIX_MATERIALS.md)已核对原始数据槽、对象级覆盖、文件内使用者、逐实例路径、插口标识符、缺图和静音旁路。

**第二批完成**　[材质局部修改预检与恢复](docs/PHASE_SIX_MATERIAL_EDIT.md)通过共享材质、双层组路径独立复制、断链、替换、取消、外部冲突和渲染对照。

**第三批完成**　[纹理依赖与局部替换](docs/PHASE_SIX_TEXTURES.md)覆盖实例反查、空间匹配、共享图像的独立打包副本、缺图修复与撤销、外部文件冲突和渲染对照。

**第四批完成**　[UDIM 检查与局部替换](docs/PHASE_SIX_UDIM.md)覆盖按号查块、保护非目标块、整组打包隔离、指定图块替换、缺块修复、跨块着色与恢复。

**第五批完成**　[几何节点与最终几何](docs/PHASE_SIX_GEOMETRY_NODES.md)已核对同名组输入、属性域、直接网格、混合与嵌套实例、实现实例、点云和曲线。

**第六批完成**　[几何节点局部输入调整](docs/PHASE_SIX_GEOMETRY_INPUT.md)覆盖常量、命名点属性、同名输入、共享使用者保护、外部冲突、求值几何和逐步恢复。

**第七批完成**　[合成节点只读检查](docs/PHASE_SIX_COMPOSITOR.md)核对场景与视图层、实例级输出连接、路径风险及 11 组渲染对照。多个根图像入口仅作静态检查，渲染探针曾超时。

**第八批完成**　[共享合成树局部编辑](docs/PHASE_SIX_COMPOSITOR_EDIT.md)按实例路径独立复制，隔离静帧与文件分支，实测连接替换、断开、取消、外部冲突及恢复。[八批复核](docs/PHASE_SIX_REVIEW.md)完成，保留多根图像入口和 GPU 等限制。

- 建立材质槽、图片、颜色空间、外部依赖、节点组与链接图的摘要。先识别共享节点树、重名插口、嵌套组、实例和缺失文件。逐项验证创建、局部修改、断开和恢复。
- 几何节点核实输入接口、属性域、实例和最终求值几何。合成节点明确场景、视图层和输出路径。避免修改所有共享材质、覆盖原图或断开非目标连接。
- **通过条件**　两对象共用材质、缺贴图与嵌套节点组合有明确对照。比较目标连接、其他使用者、统计信息和可复现的小图结果。

### 7. 相机、灯光、视口、渲染与烘焙

**首批完成**　通过[进入检查](docs/PHASE_SEVEN_PREREQUISITES.md)，完成[相机、灯光、世界与渲染设置](docs/PHASE_SEVEN_RENDER.md)四项只读查询。

**第二批完成**　[单帧预检与可恢复渲染](docs/PHASE_SEVEN_STILL.md)已在独立后台核对输出隔离、实际取消、部分写入和恢复。

**第三批完成**　[短序列逐帧预检与续渲](docs/PHASE_SEVEN_SEQUENCE.md)已核对相机标记、逐帧求值、重复路径、完成帧保护、缺帧补渲和真实中断。

**第四批完成**　[视口取景与恢复](docs/PHASE_SEVEN_VIEWPORT.md)已实测自由视图、局部相机、时间标记与不同编辑器内渲染的差异。

**第五批完成**　[烘焙只读预检与副本验证](docs/PHASE_SEVEN_BAKE.md)已核对目标 UV、材质槽、图像、共享关系、路径与权限，独立样例完成实际烘焙、像素复读及恢复。

**第六批完成**　[独立副本烘焙与恢复](docs/PHASE_SEVEN_BAKE_EXECUTION.md)已验证源图与材质变化拦截、重复路径保护、工厂窗口原生取消、部分保存和补交、实际像素及恢复。[六批验收复核](docs/PHASE_SEVEN_REVIEW.md)通过，保留独立实例与恢复范围限制。

- 区分工作区视图、活动相机和渲染相机。核对镜头、裁剪、灯光、世界环境、色彩管理、引擎、分辨率、采样和输出路径。先做低成本单帧检查，再考虑多帧任务。
- 烘焙检查目标 UV、活动图片、写入许可和已有内容。渲染与烘焙分离准备、执行、文件核验与设置恢复。后台环境中不能假定存在窗口与 GPU 上下文。
- **通过条件**　临时输出可读、尺寸和帧数正确，未覆盖文件。成功、取消和失败后比较相机、工作区、渲染设置和输出目录。

### 8. 物理、布料、毛发与缓存

**首批完成**　[进入条件](docs/PHASE_EIGHT_PREREQUISITES.md)与[只读检查及实测](docs/PHASE_EIGHT_PHYSICS.md)已覆盖刚体接触、布料固定点、曲线与粒子毛发、几何节点模拟区和点缓存。

**第二批完成**　[缓存影响与失效预检](docs/PHASE_EIGHT_CACHE.md)已验证双向连带影响、输入变化、命名布料磁盘路径冲突、缺帧复读与独立副本恢复。刚体世界磁盘开关存在原生崩溃风险，暂不提供切换入口。

**第三批完成**　[独立缓存包检查与可恢复副本修复](docs/PHASE_EIGHT_PACKAGE.md)已验证缺帧、同名错帧、跨进程回放和撤回冲突。

**第四批完成**　[多对象多槽选择性修复](docs/PHASE_EIGHT_SLOTS.md)已验证重名路径冲突、显式选槽、未选损坏保留、分步撤回和独立进程逐帧复读。

**第五批完成**　[不同帧段与非连续回放](docs/PHASE_EIGHT_RANGES.md)已验证部分重叠、段外请求、中间与末帧缺失、同名替换、无缓存重算及跨进程选择性修复。

**第六批完成**　[首帧与多帧缺口、子帧回放](docs/PHASE_EIGHT_GAPS.md)已验证首帧缺失、连续缺口、子帧两侧风险、访问顺序、跨进程回放及未选保护。[六批复核](docs/PHASE_EIGHT_REVIEW.md)已明确毛发动力学、模拟区及非布料缓存的边界。

- 先读当前构建能力，区分曲线毛发、粒子和几何节点模拟等不同数据模型。缺少相关接口或构建支持时准确标明范围。
- 用小型落体、碰撞、布料固定点和可控随机种子样例核验模拟。缓存路径必须隔离，禁止清理其他对象或用户工程已有缓存。
- **通过条件**　核对模拟时间、目标位置与接触、缓存归属和有效性。区分已初始化、计算完成、已烘焙、可回放及重新加载。记录重复运行允许的数值波动。

### 9. 异步任务、质量检查与自动回归

**第五批完成**　[前置条件](docs/PHASE_NINE_PREREQUISITES.md)、[异步只读任务](docs/PHASE_NINE_TASKS.md)、[游戏资产质量检查](docs/PHASE_NINE_ASSETS.md)、[角色质量检查](docs/PHASE_NINE_RIG_CHECK.md)、[动画质量与交换约束检查](docs/PHASE_NINE_ANIMATION_CHECK.md)和[自动回归](docs/PHASE_NINE_REGRESSION.md)已验收。独立运行器覆盖三类专项、混合角色、后台及窗口任务。交换约束限当前导出配置及接收时钟模型。[五批复核](docs/PHASE_NINE_REVIEW.md)已补验模式切换本身失败、共享副本新增引用、部分恢复、文件重开与清理。

- 统一任务状态、进度、错误、取消、截止时间和结果核查。交互实例由主循环推进，后台执行按实际能力分段。避免 UI 线程等待自己。断线后按运行标识核查已有结果。
- 集成可配置的游戏资产检查。将几何、UV、材质、单位、骨架层级、权重、动画及目标端约束分别列项。按目标要求配置阈值，检查与修复独立调用。
- **通过条件**　从空场景、已知通过和故意失败样例重建结果。回归覆盖共享数据冲突、模式切换失败、取消、重载、超时、部分修改、清理与文件重开。每一项有独立结论和证据。

### 10. 兼容性审计与交付

**实测范围内已收尾**　[前置条件](docs/PHASE_TEN_PREREQUISITES.md)与[兼容性审计](docs/PHASE_TEN_COMPATIBILITY.md)已验收。对照当前构建、MCP 输入声明、公开帮助、RNA 与操作符，区分真实读数、上下文拒绝、预检未就绪与未运行。[专项覆盖](docs/PHASE_TEN_COVERAGE.md)已复核剩余只读依赖以及写入和状态入口。[交付审计](docs/PHASE_TEN_DELIVERY.md)已验证独立运行包、最短示例、依赖与交付范围，实测相同查询的宿主开销、回传量及交互往返。[三批复核](docs/PHASE_TEN_REVIEW.md)通过。依据[项目整体验收前置检查](docs/PROJECT_ACCEPTANCE_PREREQUISITES.md)冻结候选 `5f5f06f` 并复跑代表工作流。[最终验收](docs/PROJECT_ACCEPTANCE.md)记录跨阶段结果、交付范围、外部采样损耗和维护要求。其他 Blender 构建需单独验收。

**验收后维护**　[首轮维护](docs/MAINTENANCE_01.md)补齐 20 项早期预检，统一 37 项执行与恢复说明，按冻结版对照离线帮助、调用及实际恢复。后续新增预检要同步更新工作流核查，保留仅报告、非就绪和恢复冲突对照。

[第二轮维护](docs/MAINTENANCE_02.md)覆盖指定原始边的局部倒角、UV 岛间重叠检查与变换保护、高低模法线与 AO 投射、按清单复核原始与求值网格。用固定机位、像素对照、共享数据恢复和导出复读验证结果。

[第五轮维护](docs/MAINTENANCE_05.md)增加同岛内的 UV 折叠与面间覆盖检查、按图像分辨率保护像素边距、按实际烘焙覆盖填充和离线边缘复核。对照不同分辨率、零与非零边距，并注入一处跨对象污染验证阻断与恢复。

[第四轮维护](docs/MAINTENANCE_04.md)支持给原始选边指定可验证的栈位置、跨对象排布受保护的 UV 岛和多低模共用图集烘焙。分别测量视口与渲染几何，复读交付图的实际分区，验证整组撤回。

[第三轮维护](docs/MAINTENANCE_03.md)扩展已有静态栈前的选边倒角、同图集跨对象 UV 检查和高低模求值副本投射。用阵列复制后的第二份几何验证边号、区域和图像变化，再独立解码恢复后的贴图。

- 对比工具声明、RNA 与 operator、实际专用工具、组合功能、实机效果及清场记录。标明版本、不可用项、缺少样例和已隔离风险。旧版或新版 Blender 必须单独核验，不能从当前构建推断兼容。
- 从干净副本核对帮助、最短示例、单测、文档、公开范围和依赖。可选扩展需验证注册、重复启停、卸载和回调释放。记录可复现的耗时、精度、输出量和样本规模。
- 只有用户明确要求时再决定发布范围、仓库、许可、第三方依赖和同步策略。逐项排除本机配置、厂商代码、资产、凭据、缓存、私有交接、日志和验证档案。

## 每批收尾

交付可工作的入口、真实输入和必要输出、风险与恢复说明、离线用例及适用的临时场景实测。单独注明未覆盖的宿主、场景、格式和副作用。更新本机记忆顶部与历史、使用文档和验证表。将下一批第一步写成可执行的最小任务。

[第六轮维护](docs/MAINTENANCE_06.md)按实际轮廓复核斜边间距，提供多级缩小与过滤串色诊断，提升共用图集预算。实测非方形图集、原生缩小和 Cycles 采样，记录 512²、1024² 与 2048² 的烘焙开销、冲突保护和恢复。

[第七轮维护](docs/MAINTENANCE_07.md)为同一对象的多个 UV 岛增加像素归属回执，扩展小数层级三线性、sRGB 过滤和法线角度复核。实测原生缩小及显式混合、高分辨率法线与 AO 投射、外改保护和恢复。

[第八轮维护](docs/MAINTENANCE_08.md)从目标 MipMap 层级计算整岛排布与扩边建议，按已有核心覆盖核验固定布局。以不同 AO 采样预算和切线法线绿通道为对照，复读实际成图，分别统计跨界、方向与解码偏差，检查耗时和恢复。
