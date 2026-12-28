# BlenderTools

面向 Blender 5.1 的自动化工具库项目。目标是用简短调用完成重复的模型检查、骨骼动画处理和跨软件交换，同时让调用者核对修改范围、数据精度与恢复情况。

**[项目整体验收](docs/PROJECT_ACCEPTANCE.md)已在限定范围内通过。** 本地标签 `acceptance-5f5f06f` 固定受测版本。适用范围为 Windows 上 Blender 5.1.2 的本机 Python 工具库和独立副本工作流。交接外部角色前须核对接收端采样及形变误差。

**[首轮维护](docs/MAINTENANCE_01.md)** 已补齐 20 个早期预检。用 `python -B -X utf8 -m BlenderTools help plan_clip_exchange` 查看执行入口、完整回执路径和恢复参数。37 项预检中 30 项有后续执行工具，7 项仅供检查。

**第十阶段已在 Windows / Blender 5.1.2 的实测范围内收尾。** [三批复核](docs/PHASE_TEN_REVIEW.md)关联 129 个入口的声明、调用、恢复与交付证据。[项目整体验收前置检查](docs/PROJECT_ACCEPTANCE_PREREQUISITES.md)列出下一轮需重测的路径。可按[维护步骤](tests/README.md#第十阶段收尾复核)复查当前版本。

**第十阶段第三批已完成[干净副本与交付审计](docs/PHASE_TEN_DELIVERY.md)。** [生成与复核命令](tests/README.md#第十阶段交付审计)可从本地 Git 树提取仅含 Python 源码的运行包。普通 Python 可离线查看帮助，Blender 中可按[最短示例](BlenderTools/README.md#最短只读示例)查询。实测合并请求减少往返，也会增加批次状态字段。当前没有发布或安装扩展。

**第十阶段第二批已完成[正向样例与写入恢复核查](docs/PHASE_TEN_COVERAGE.md)。** [专项运行器](tests/README.md#第十阶段专项覆盖)重建节点、动画、缓存、任务与交付样例，逐项核对 28 个原先仅验证拒绝的入口、9 个只读模板和 22 个写入及状态入口。

第十阶段已开始，首批完成[兼容性审计](docs/PHASE_TEN_COMPATIBILITY.md)。 [第九阶段五批复核](docs/PHASE_NINE_REVIEW.md)及[进入检查](docs/PHASE_TEN_PREREQUISITES.md)通过。[compatibility](BlenderTools/README.md#兼容性审计) 只读探测当前构建，配合[离线声明与实机核查](tests/README.md#第十阶段兼容性审计)区分接口注册、上下文限制及实际读数。

第九阶段第五批已完成[自动回归](docs/PHASE_NINE_REGRESSION.md)。 [quality_regression](BlenderTools/README.md#自动回归) 在同一场景逐项核对资产、角色与动画检查预期。[独立运行器](tests/README.md#第九阶段自动回归) 重建样例，验证任务状态、恢复和文件重开，支持离线复核。

第九阶段第四批已完成[动画质量与交换约束检查](docs/PHASE_NINE_ANIMATION_CHECK.md)。 [animation_check](BlenderTools/README.md#动画质量与交换约束检查) 按实际绑定槽检查动画曲线，反算普通 NLA 条带的场景时刻，区分导出采样遗漏和接收帧取整冲突。

第九阶段第三批已完成[角色质量检查](docs/PHASE_NINE_RIG_CHECK.md)。 [rig_check](BlenderTools/README.md#角色质量检查) 检查单位、骨架层级、修改器绑定和原始蒙皮权重。各绑定独立统计未绑定、权重和异常、影响超限的顶点，任务状态与检查结论分开读取。

第九阶段第二批已完成[游戏资产质量检查](docs/PHASE_NINE_ASSETS.md)。 用 [asset_check](BlenderTools/README.md#游戏资产质量检查) 配置几何、UV、材质及共享数据规则。空范围、资产违规和执行错误分别报告。

第九阶段首批已完成[异步只读任务与结果核查](docs/PHASE_NINE_TASKS.md)。 [第八阶段六批复核](docs/PHASE_EIGHT_REVIEW.md)与[进入检查](docs/PHASE_NINE_PREREQUISITES.md)通过。窗口由主循环自动推进，后台显式单步推进。按运行标识查询进度、取消、检查超时、复核部分结果和当前读数。见[调用示例](BlenderTools/README.md#异步只读任务)。

**第八阶段第六批已完成[首帧与多帧缺口、子帧回放](docs/PHASE_EIGHT_GAPS.md)。** 回放预检可识别连续缺口和子帧两侧的异常文件。实机对照了正播、倒播和跳播时的误差传播、未选槽保护及修复后的跨进程回放。见[使用说明](BlenderTools/README.md#缓存帧段与非连续回放预检)。

**第八阶段第五批已完成[不同帧段和非连续回放验证](docs/PHASE_EIGHT_RANGES.md)。** 新增离线回放预检，区分槽外请求、槽内缺帧和末帧丢失的延续风险。实测对照了缓存读取、无缓存重算和选择性修复后的逐点差异。见[使用说明](BlenderTools/README.md#缓存帧段与非连续回放预检)。

**第八阶段第四批已完成[多对象与多槽缓存选择性修复](docs/PHASE_EIGHT_SLOTS.md)。** 源端只读核对槽归属和磁盘路径，接收端显式选槽，只生成独立副本。两轮跨进程逐帧回放验证了四槽形变、未选文件保护和分步撤回。见[使用说明](BlenderTools/README.md#多对象与多槽缓存选择性修复)。

**第八阶段第三批已完成[独立缓存包检查与可恢复的副本修复](docs/PHASE_EIGHT_PACKAGE.md)。** 在可信源生成工程与逐帧摘要，接收端可离线定位缺帧和同名错配。修复仅生成新副本，撤回可复原原有错帧与缺帧。见[使用说明](BlenderTools/README.md#独立缓存包检查与副本修复)。

**第八阶段第二批已完成[点缓存影响范围与失效预检](docs/PHASE_EIGHT_CACHE.md)。** 可定位同场景连带影响、命名布料磁盘缓存冲突与缺帧，并对照输入和缓存快照。两轮实测验证了刚体与布料的非对称烘焙、文件重开清理风险和独立副本回放。见[使用说明](BlenderTools/README.md#点缓存影响与失效预检)。

**第八阶段首批已完成[物理模拟与缓存只读检查](docs/PHASE_EIGHT_PHYSICS.md)。** [第七阶段六批复核](docs/PHASE_SEVEN_REVIEW.md)和[进入条件](docs/PHASE_EIGHT_PREREQUISITES.md)通过。新增刚体与物理系统、布料、毛发、缓存归属和已有求值结果查询。实测跳帧、连续计算、烘焙与重新加载的差异。见[调用说明](BlenderTools/README.md#物理模拟与缓存只读检查)。

**第七阶段第六批已完成[独立副本烘焙与恢复](docs/PHASE_SEVEN_BAKE_EXECUTION.md)。** 执行前复查源图、材质和路径，在独立副本上烘焙，恢复后再交付。已在工厂窗口验证 Esc 取消，在后台验证多图交付中断后只补交缺图。见[调用与恢复](BlenderTools/README.md#独立副本烘焙与恢复)。

**第七阶段第五批已完成[烘焙只读预检与副本实测](docs/PHASE_SEVEN_BAKE.md)。** `plan_bake` 核对 UV、材质槽、活动图像、共享使用者、已有内容和目录权限。独立后台样例验证两层 UV 烘焙的像素与恢复。见[使用说明](BlenderTools/README.md#烘焙只读预检)。

**第七阶段第四批已完成[视口取景与渲染相机对照](docs/PHASE_SEVEN_VIEWPORT.md)。** 新增当前窗口视口检查、单视口临时调整与恢复。实测局部绑定会改变从 3D 视口调用渲染的相机，即使处于自由视图。见[调用与恢复](BlenderTools/README.md#视口检查与临时取景)。

**第七阶段第三批已完成[短序列逐帧预检与续渲](docs/PHASE_SEVEN_SEQUENCE.md)。** 先按标记预测相机，再切帧核对。已有帧凭回执与实际文件复验，整帧缺失才补渲。两轮真实中断后均在新后台保留首帧并补齐后两帧。见[调用与恢复](BlenderTools/README.md#短帧序列预检与续渲)。

**第七阶段第二批已完成[单帧预检与可恢复渲染](docs/PHASE_SEVEN_STILL.md)。** 独立后台先隔离主图及合成文件，再恢复场景、核验 PNG 和交付。已实测真实中断、主图写入失败与迟到的目录占用。见[调用和失败处理](BlenderTools/README.md#单帧预检与可恢复渲染)。

**第七阶段首批已完成[相机、灯光、世界与渲染设置检查](docs/PHASE_SEVEN_RENDER.md)。** 第六阶段[八批复核](docs/PHASE_SIX_REVIEW.md)和[进入条件](docs/PHASE_SEVEN_PREREQUISITES.md)通过。新增四个只读入口，用 16 组静帧验证取景、光照、视图层世界覆盖和曝光。见[用法](BlenderTools/README.md#相机灯光世界与渲染设置)。

**第六阶段第八批已完成[共享合成树局部编辑](docs/PHASE_SIX_COMPOSITOR_EDIT.md)。** 预检单条输入，在当前场景的独立副本上替换或断开连接，隔离主图与所有文件分支。见[调用与恢复](BlenderTools/README.md#合成节点局部编辑)。

**第六阶段第七批已完成[合成节点只读检查](docs/PHASE_SIX_COMPOSITOR.md)。** 区分视图层来源、共享组实例、主图与文件输出分支，检查静帧路径、帧号和同名目标。见[用法](BlenderTools/README.md#合成节点只读检查)。

**第六阶段第六批已完成[几何节点局部输入调整](docs/PHASE_SIX_GEOMETRY_INPUT.md)。** `plan_geometry_input_edit` 预检常量或点域属性绑定，配合 `model` 和 `restore_model` 调整单一修改器，保护共享节点组。见[用法](BlenderTools/README.md#几何节点输入调整与恢复)。

**第六阶段第五批已完成[几何节点与最终几何检查](docs/PHASE_SIX_GEOMETRY_NODES.md)。** 五项只读查询区分原网格、求值网格与实例，支持按标识符查组输入、按引用路径查原型和属性域。见[用法](BlenderTools/README.md#几何节点与最终几何)。

**第六阶段第四批已完成[UDIM 检查与局部替换](docs/PHASE_SIX_UDIM.md)。** `udim_tiles` 检查编号和缺块，`plan_udim_edit` 配合 `model` 和 `restore_model` 隔离整组、替换指定图块并恢复。见[用法](BlenderTools/README.md#多图块检查与局部替换)。

**第六阶段第三批已完成[纹理依赖、颜色空间与局部替换](docs/PHASE_SIX_TEXTURES.md)。** `texture_dependencies` 可按图像反查材质实例，`plan_texture_edit` 配合 `model` 和 `restore_model` 处理独立打包副本、缺图与恢复冲突。见[用法](BlenderTools/README.md#纹理依赖与局部贴图替换)。

**第六阶段第二批已完成[局部材质编辑与恢复](docs/PHASE_SIX_MATERIAL_EDIT.md)。** 新增 `plan_material_edit`，通过 `model` 与 `restore_model` 预演、保留和撤销单槽链接调整。已实测共享材质、嵌套组副本、取消、冲突和实际着色。见[用法](BlenderTools/README.md#材质局部编辑与恢复)。

**第六阶段首批已完成[材质归属与节点检查](docs/PHASE_SIX_MATERIALS.md)。** 五项只读查询可定位有效材质槽、共享对象、嵌套实例和插口路径。已实测双层组、同名输出、静音、颜色空间与缺图。见[用法](BlenderTools/README.md#材质归属与着色节点)。

第五阶段已完成限定范围的[收尾复核](docs/PHASE_FIVE_REVIEW.md)，包含四格式、两个接收端的 FBX 对照和恢复证据。

**第五阶段第二十九批加入 Blender → Unreal Engine 的 FBX 验证。** 用非对称标尺测出坐标映射，独立核对骨架、动画时钟、单节点播放及实际蒙皮。见[实测与边界](docs/PHASE_FIVE_UNREAL.md)和[验证步骤](tests/README.md)。

**第五阶段第二十八批完成 Blender → Cascadeur 的 FBX 对照。** 用独立网格核对坐标轴与单位，再按秒比较接收关节和蒙皮。见[实测与限制](docs/PHASE_FIVE_CASCADEUR.md)和[验证步骤](tests/README.md#第五阶段第二十八批跨软件交换)。

**第五阶段第二十七批加入逐图块核对。** 材质预检可按编号区分打包、外部和缺失的图块，并列出贴图的下游插口。见[用法](BlenderTools/README.md#交换依赖与动作)和[四格式实测](docs/PHASE_FIVE_IMAGES.md)。

**第五阶段第二十六批加入两级旋转骨链和近键时钟检查。** 在源平台两侧定位合并的时刻，提供可重新预检的接收时钟，按父骨相对旋转核对非共轴形变。见[使用说明](BlenderTools/README.md#两级旋转骨链和近键时钟)和[实机复核](docs/PHASE_FIVE_CHAIN.md)。

**第五阶段第二十五批加入高曲率姿势与源四元数检查。** 沿用原补采预算，在包络内按姿势误差细分，复核中段舍入及默认线程下的单角色与多角色开销。见[使用说明](BlenderTools/README.md#高曲率姿势与源四元数)和[实机复核](docs/PHASE_FIVE_CURVATURE.md)。

**第五阶段第二十四批加入 XYZ 姿势贝塞尔与异步旋转。** 支持根平移、一级叶骨旋转在不同静止轴间换基，复用逐片时刻预算。见[使用说明](BlenderTools/README.md#姿势贝塞尔与静止轴换基)和[实机复核](docs/PHASE_FIVE_COUPLED.md)。

**第五阶段第二十三批支持根平移分量异步拐点与形态贝塞尔短段。** 可按片限制补采时刻，处理平台边界舍入，合并局部包络。见[使用说明](BlenderTools/README.md#异步分量与贝塞尔短段)和[四格式与多角色验收](docs/PHASE_FIVE_COMPONENTS.md)。

**第五阶段第二十二批支持自动核对源通道拐点。** 按绑定槽与时间映射区分源键和连续段采样点，保留原动作键并合并子帧修改器。见[调用方法](BlenderTools/README.md#自动核对源通道拐点)和[四格式复读与多角色测试](docs/PHASE_FIVE_OWNERSHIP.md)。

**第五阶段第二十一批加入逐通道拐点修正和完整子帧修改器压缩。** 区分源端真实近键平台与导出采样形成的连续段中间键，复核形变、原中点变化和播放开销。详见[使用说明](BlenderTools/README.md#源拐点与连续采样键)和[实测结果](docs/PHASE_FIVE_CORNERS.md)。

**第五阶段第二十批加入宽峰与浮点时钟修正。** 保留原键和补采预算，定位第 6、16 帧附近的误差，独立复核边界并实测整数预览的播放开销。详见[参数与限制](BlenderTools/README.md#宽峰与浮点时钟)和[四格式验收](docs/PHASE_FIVE_CLOCK.md)。

**第五阶段第十九批加入接收端窄峰斜坡修正。** 复用已有补采键，在接收动作副本上恢复局部线性插值，分开检查原中点、斜坡、平台和区间外残差。详见[使用说明](BlenderTools/README.md#接收端窄峰斜坡修正)和[四格式实测](docs/PHASE_FIVE_RAMP.md)。

**第五阶段第十五批加入近键平台与中点冲突预警。** 只读预检按源动作和接收时钟标出区间，交接前再用实测姿势与顶点预测普通修正的中点退化。详见[预警字段](BlenderTools/README.md#交接前定位平台与原中点冲突)和[实机对照](docs/PHASE_FIVE_PLATFORM.md)。

**第五阶段第十四批加入原中点保护和独立邻点复核。** 同时约束连续插值与接收时钟误差。活动动作的原中点与邻域峰值均有改善，两倍反向 NLA 仍有冲突。详见[用法](BlenderTools/README.md#保护原中点并留出独立邻点)和[实机验收](docs/PHASE_FIVE_PROTECT.md)。

**第五阶段第十三批已加入固定预算下的邻键检查、削减和局部修正。** 同一批源读数可对比三种方案。实测减少了冗余键，修正后仍有局部超差。参见[用法](BlenderTools/README.md#固定预算的邻键修正)和[四格式实测](docs/PHASE_FIVE_REDUCE.md)。

**第五阶段第十二批已加入交接前时钟预警。** 可分别检查原键与补采新增键的近邻求值和舍入风险。参见[使用方法](BlenderTools/README.md#交接前的时钟预警)和[四种接收时钟下的复读结果](docs/PHASE_FIVE_NEAR.md)。

**第五阶段第十一批新增源动作与 NLA 键时刻提示。** 可在有限求值预算内定位窄峰，按真实时间选键并独立复核。参见[参数和预算](BlenderTools/README.md#源键提示与窄峰复核)及[四格式实测](docs/PHASE_FIVE_HINTS.md)。

**第五阶段第十批已加入高曲率区间局部探测和独立残差复核。** `plan_clip_exchange` 的 `local_depth` 控制局部密度，`require_independent` 可在未参与选点的时刻超限时阻止文件写入。参见[调用和保护](BlenderTools/README.md#局部加密与独立残差复核)及[四格式验收](docs/PHASE_FIVE_LOCAL.md)。

**第五阶段第九批已实现按源姿势和蒙皮误差补采。** 四种格式沿用八倍采样文件，额外时刻通过配套交接记录写入接收动作副本。参见[使用与恢复](BlenderTools/README.md#按源姿势与蒙皮误差补采)和[四档容限实测](docs/PHASE_FIVE_ADAPTIVE.md)。

**第五阶段第八批已核验帧号精度、多轴旋转与缓动。** `plan_clip_exchange` 新增 `clips[].sampling_risk`，即使所有原键都在网格上，也会提示多轴欧拉运动与非线性插值。参见[检查方法](BlenderTools/README.md#识别键间采样风险)及[四格式分项实测](docs/PHASE_FIVE_PRECISION.md)。

**第五阶段第七批已实现可恢复的四元数插值补偿。** 在 `plan_clip_conform` 中指定 `rotation_tolerance`，可按弧度容限预估插键数量，在接收端动作副本上同步加密 WXYZ。默认关闭。见[操作与限制](BlenderTools/README.md#四元数插值补偿)和[五档容限实测](docs/PHASE_FIVE_ROTATION.md)。

**第五阶段第六批完成四档采样的键间与叶骨轴向实测。** `plan_clip_conform` 的 `leaf.axes` 报告静止叶骨夹角、当前骨尾偏差和沿轴恢复长度后的预计偏差。FBX、glTF、GLB 与 USD 均按 1、2、4、8 倍独立复读，并在每个八分之一帧内另查三个时刻。见[键间对照与恢复](docs/PHASE_FIVE_INTERVALS.md)。

**第五阶段第五批已实现按秒校时、子帧加密和叶骨端点保留。** `plan_clip_exchange` 可显式指定 `subdivisions`。导入后用 `plan_clip_conform` 核对片段交接记录与角色，`conform_clip` 在后台副本中校正，`restore_clip` 恢复绑定和时钟。见[操作示例](BlenderTools/README.md#子帧采样与接收端校正)与[三档帧率实测](docs/PHASE_FIVE_FIDELITY.md)。

**第五阶段第四批完成独立片段的骨架与时间对照。** `plan_clip_exchange` 增加分支、骨长、根偏移、接收帧率和子帧键检查。实测分开比较文件内的秒数、接收端键位与每四分之一帧的骨尾和形变。见[四种格式对照](docs/PHASE_FIVE_VARIANTS.md)。

**第五阶段第三批已实现可恢复的独立片段交换。** `plan_clip_exchange` 预检动作来源和单位、方向校正方案。`export_clips` 在独立后台副本中每段写一个文件并恢复场景，`restore_exchange` 按回执清理保留的文件。见[分片用法](BlenderTools/README.md#可恢复的独立片段交换)和[四种格式的校正前后实测](docs/PHASE_FIVE_CLIPS.md)。

**第五阶段第二批已实现材质、纹理、形态键动画和多动作预检。** `material_dependencies` 查材质槽与图像引用，`plan_animation_export` 核对绑定槽和 NLA，`plan_export` 合并全范围风险。见[用法](BlenderTools/README.md#交换依赖与动作)和[单位、轴向与动画实测](docs/PHASE_FIVE_DEPENDENCIES.md)。

**第五阶段首批已完成文件交换只读预检和独立进程复读。** `exchange_formats` 检查本机格式入口，`plan_export` 核对范围、坐标轴、单位、帧率、绑定和动画采样。FBX、glTF、GLB 与 USD 已用同一合成角色验证。见[用法](BlenderTools/README.md#文件交换只读预检)和[实测与损耗](docs/PHASE_FIVE_EXCHANGE.md)。

**第四阶段第八批已实现保留根运动的两骨 IK 修正。** `plan_support_ik` 对无法共用根位移的多个骨尾分别预检局部骨链。只给独立目标动作副本的关节旋转曲线插键，保护原键和根运动。见[八批复核](docs/PHASE_FOUR_REVIEW.md)、[用法](BlenderTools/README.md#局部骨链修正)、[实测与恢复](docs/PHASE_FOUR_SUPPORT_IK.md)和[文件交换前置检查](docs/PHASE_FIVE_PREREQUISITES.md)。

`plan_adaptive_support` 按世界位移误差选择加密区间，检查 1 至 8 个骨端能否共用根位移。支持按键数和深度限制写入，在独立目标动作副本上保留已有键及手柄。见[用法](BlenderTools/README.md#自适应插键与多点冲突)和[四档容限实测](docs/PHASE_FOUR_ADAPTIVE_SUPPORT.md)。

`plan_support_edit` 可以固定单个支撑点，也可以只消除目标相对源动作多出的位移。`model` 只在目标动作副本的根位置曲线上插键。见[修正与恢复用法](BlenderTools/README.md#支撑点漂移修正)和[实机验收](docs/PHASE_FOUR_SUPPORT_EDIT.md)。

`plan_retarget_transfer` 预检两端动作槽、骨骼映射及待替换曲线。`model` 复制目标动作，按静止姿势补偿旋转并缩放根位移，仅切换目标对象的绑定。见[调用和恢复](BlenderTools/README.md#跨角色动画传递)及[键点和键间实测](docs/PHASE_FOUR_RETARGET_TRANSFER.md)。

`plan_retarget` 核对两套骨架的映射、父链、静止姿势和长度比例。`retarget_motion` 比较同一参考时刻以来的根运动与支撑点漂移。两个入口均只读，可在传递前后分别测量。详见[调用与判读](BlenderTools/README.md#跨角色重定向预检)和[不同骨架的实测](docs/PHASE_FOUR_RETARGET.md)。

`nla_time` 查场景帧对应的动作帧，也可反查同一动作帧出现在哪些周期。`nla_contributions` 列出每层对变换分量的影响。`plan_nla_edit` 预检缩放、重复、反向、静音和已有单键影响值。详见[调用与边界](BlenderTools/README.md#条带时间映射与混合贡献)和[双轨实测](docs/PHASE_FOUR_NLA_EDIT.md)。

`plan_keyframe_edit` 预检当前动作槽的指定通道、端点、重叠和目标占用。`model` 在独立动作副本上写入并切换目标绑定，`restore_model` 检查原动作、未选槽及求值后恢复。详见[用法与保护范围](BlenderTools/README.md#关键帧区间复制与移动)和[双骨架验收](docs/PHASE_FOUR_KEYFRAME_EDIT.md)。

第三阶段[六批覆盖复核](docs/PHASE_THREE_REVIEW.md)已完成。第四阶段首批提供八个只读动画检查入口。可从对象、数据或形态键查到动作与实际槽，反查哪些 ID 和 NLA 条带使用该槽，再按动作时间读取原始曲线和键。用当前场景帧的 `pose_bones` 对照约束后的姿势。见[使用方法](BlenderTools/README.md#动作绑定与动画检查)和[实机验收](docs/PHASE_FOUR_ANIMATION.md)。

`constraint_dependencies` 检查整条姿势骨约束栈及两侧骨架的直接依赖。`plan_constraint_edit` 预检复制位置、旋转或缩放约束的影响值、目标空间与顺序。执行后核对原始通道、最终骨端、目标差距和蒙皮。详见[双骨架验收](docs/PHASE_THREE_CONSTRAINT_EDIT.md)。

`pose_dependencies` 检查父链、后代、约束、驱动、动作槽和 NLA。`plan_pose_edit` 预检当前通道、骨骼锁与蒙皮范围。执行后对照五种空间的骨端、矩阵和所有受支持的蒙皮网格。详见[姿势编辑与恢复验收](docs/PHASE_THREE_POSE_EDIT.md)。

`shape_keys` 检查基形、相对链、滑块、遮罩与局部偏移。`shape_drivers` 核对直接驱动、外部读取者、动作槽和 NLA 条带。`plan_shape_edit` 预检指定点的局部调整，执行时隔离共享网格和形态键副本。

`plan_weight_edit` 核对绑定、点号、组锁和遮罩依赖，`model` 仅在独立网格与形态键副本上修改已有记录，`restore_model` 核准数据与求值后恢复。

`bindings` 定位网格与骨架修改器，`weight_groups` 区分变形骨、辅助骨和无对应骨骼的组，`weights` 分页诊断未绑定、权重和异常及超限影响。归一化预览保留锁定组，三个入口均只读。

`armature` 和 `bone_collections` 检查骨架层级、静止骨、编辑骨及集合。`pose_bones` 和 `constraints` 将直接通道、约束配置与依赖图求值分开，支持对照五种变换空间。四个入口均为只读。

`sculpt` 检查遮罩、面组、隐藏范围、动态拓扑与多级细分。`plan_sculpt_edit` 预检基础网格的点遮罩或面组变更，执行时为目标建立独立副本，保留其他对象的原始数据。

已有场景、对象、共享关系、网格、拓扑、UV、修改器与传统曲线检查。属性编辑、曲线编辑、UV 变换、修改器顺序调整、布尔、倒角、共享网格单用户化和重复点焊接先只读预检，再单独执行。`model` 和 `restore_model` 会写入，默认预演也会临时改变场景。普通 Python 可离线查帮助，宿主操作在 Blender 主线程中执行，无需安装扩展或启动新服务。

在仓库根目录查签名和字段。

```sh
python -B -X utf8 -m BlenderTools
python -B -X utf8 -m BlenderTools help objects
python -B -X utf8 -m BlenderTools help armature
python -B -X utf8 -m BlenderTools help bone_collections
python -B -X utf8 -m BlenderTools help pose_bones
python -B -X utf8 -m BlenderTools help constraints
python -B -X utf8 -m BlenderTools help bindings
python -B -X utf8 -m BlenderTools help weight_groups
python -B -X utf8 -m BlenderTools help weights
python -B -X utf8 -m BlenderTools help plan_weight_edit
python -B -X utf8 -m BlenderTools help shape_keys
python -B -X utf8 -m BlenderTools help shape_drivers
python -B -X utf8 -m BlenderTools help plan_shape_edit
python -B -X utf8 -m BlenderTools help pose_dependencies
python -B -X utf8 -m BlenderTools help plan_pose_edit
python -B -X utf8 -m BlenderTools help constraint_dependencies
python -B -X utf8 -m BlenderTools help plan_constraint_edit
python -B -X utf8 -m BlenderTools help animation
python -B -X utf8 -m BlenderTools help actions
python -B -X utf8 -m BlenderTools help action_slots
python -B -X utf8 -m BlenderTools help action_bindings
python -B -X utf8 -m BlenderTools help fcurves
python -B -X utf8 -m BlenderTools help keyframes
python -B -X utf8 -m BlenderTools help plan_keyframe_edit
python -B -X utf8 -m BlenderTools help nla_time
python -B -X utf8 -m BlenderTools help nla_contributions
python -B -X utf8 -m BlenderTools help plan_nla_edit
python -B -X utf8 -m BlenderTools help plan_retarget
python -B -X utf8 -m BlenderTools help retarget_motion
python -B -X utf8 -m BlenderTools help plan_retarget_transfer
python -B -X utf8 -m BlenderTools help plan_support_edit
python -B -X utf8 -m BlenderTools help plan_adaptive_support
python -B -X utf8 -m BlenderTools help plan_support_ik
python -B -X utf8 -m BlenderTools help exchange_formats
python -B -X utf8 -m BlenderTools help plan_export
python -B -X utf8 -m BlenderTools help material_dependencies
python -B -X utf8 -m BlenderTools help plan_animation_export
python -B -X utf8 -m BlenderTools help plan_clip_exchange
python -B -X utf8 -m BlenderTools help export_clips
python -B -X utf8 -m BlenderTools help restore_exchange
python -B -X utf8 -m BlenderTools help nla_tracks
python -B -X utf8 -m BlenderTools help nla_strips
python -B -X utf8 -m BlenderTools help topology
python -B -X utf8 -m BlenderTools help uv
python -B -X utf8 -m BlenderTools help uv_islands
python -B -X utf8 -m BlenderTools help plan_uv_transform
python -B -X utf8 -m BlenderTools help curve
python -B -X utf8 -m BlenderTools help curve_points
python -B -X utf8 -m BlenderTools help plan_curve_edit
python -B -X utf8 -m BlenderTools help sculpt
python -B -X utf8 -m BlenderTools help plan_sculpt_edit
python -B -X utf8 -m BlenderTools help modifiers
python -B -X utf8 -m BlenderTools help plan_boolean
python -B -X utf8 -m BlenderTools help plan_weld
```

在能导入本库的 Blender 中，获取首批可见网格及其数据身份。

```python
import BlenderTools as bt
result = bt.objects(type="MESH", visible=True, limit=10, fields=["name", "uid", "data_uid"])
```

[加载与调用示例](BlenderTools/README.md) · [形态键、驱动与局部编辑](docs/PHASE_THREE_SHAPE.md) · [精确权重与恢复](docs/PHASE_THREE_WEIGHT_EDIT.md) · [绑定、权重与混合形变](docs/PHASE_THREE_SKIN.md) · [骨架、姿势与约束](docs/PHASE_THREE_RIG.md) · [第二阶段覆盖复核](docs/PHASE_TWO_REVIEW.md) · [雕刻辅助与共享保护](docs/PHASE_TWO_SCULPT.md) · [曲线控制与求值](docs/PHASE_TWO_CURVE.md) · [多层 UV 变换](docs/PHASE_TWO_UV.md) · [独立网格与重复点修复](docs/PHASE_TWO_REPAIR.md) · [修改器顺序与建模恢复](docs/PHASE_TWO_MODELING.md) · [三种网格来源对照](docs/PHASE_TWO.md) · [基础查询](docs/PHASE_ONE.md)

## 从这里开始

1. 在 Codex 打开包含本文件的项目根目录。内层同名目录是 Python 包。
2. 本机接手先按根目录 `AGENTS.md` 读取项目记忆与交接资料。私人配置和交接记录不随 Git 克隆。独立副本从[开发计划](DEVELOPMENT_PLAN.md)开始。
3. 复测时重新核对宿主和可用工具。先做小范围只读查询。缺少合适对象时记录空状态，不在用户文件中创建样例。
4. 对照[验收模板](docs/VALIDATION_TEMPLATE.md)记录证据。共用网格、编辑态和求值结果需要分开核对。

## 工作区

| 入口 | 用途 |
|---|---|
| [BlenderTools/](BlenderTools/README.md) | Python 只读查询、分页、预检、建模与恢复 |
| [Extensions/](Extensions/README.md) | 可选 Blender 扩展，评估后再决定是否需要 |
| [tests/](tests/README.md) | 离线、交互、后台与往返验证 |
| [离线清单比较](tools/audit_catalog.py) | 用普通 Python 比较两份客户端清单的工具名称与输入声明 |
| [第零阶段](docs/PHASE_ZERO.md) | 已复核的能力、待测场景及副作用 |
| [docs/](docs/VALIDATION_TEMPLATE.md) | 可复用的验收记录 |
| [开发计划](DEVELOPMENT_PLAN.md) | 第零阶段、功能分批与完成条件 |

## 使用原则

优先使用已有的 Blender MCP 专用工具。重复的计算、筛选、预检和结果验证尽量在同一次安全调用中完成。写入前区分活动对象、选区、模式、视图层、共享数据块和求值结果。实测写入只使用明确归属的临时副本，核实影响范围并保留必要的对照数据。

项目独立于 Blender 安装与用户作品。当前尚未发布，许可和分发范围待确定。
