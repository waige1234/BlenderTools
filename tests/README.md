# 验收与回归计划

首次使用先从[仓库首页](../README.md)运行[只读示例](../tools/quickstart.py)。下文的宿主测试需要独立工厂进程，有些会临时写入、切换模式、保存和重开样例。请勿将用户工程或已有输出目录用作验收目录。

[清单比较](test_audit_catalog.py)、[公共入口](test_api.py)、[查询语义](test_queries.py)、[来源与临时资源](test_geometry.py)、[拓扑](test_topology.py)、[UV](test_uv.py)和[验收目录保护](test_runner.py)均可离线验证。普通 Python 在仓库根目录执行，无需安装 Blender 或连接服务。

```sh
python -B -X utf8 -W error -m unittest discover -s tests -p "test_*.py" -v
```

完整离线套件包含硬链接与改名后文件身份检查。Windows 上建议把临时目录设在支持这些语义的 NTFS 卷。exFAT 不支持硬链接，改名后也可能触发恢复冲突。请保留现场，避免为通过测试而放宽文件保护。

[修改器栈](test_modifiers.py)、[建模预检与恢复](test_modeling.py)、[候选点及焊后拓扑](test_weld.py)、[属性映射](test_mesh_data.py)和[修复预检与恢复](test_repair.py)也在上述离线测试内。实际建模和焊接分别使用第三和第四个命令核验。

[权重值与组保护](test_weight_values.py)和[权重事务](test_weight_edit.py)覆盖单精度、非法记录、截断、冲突、凭据重试与中断补偿。`--phase weight_edit` 运行[精确权重与恢复台架](blender_weight_edit.py)，独立核对目标及共享对象的全点坐标、锁定组、显式零值、形态键和遮罩。覆盖赋值后中断、挂接后中断及外部变化。见[验收记录](../docs/PHASE_THREE_WEIGHT_EDIT.md)。

[形态键与相对关系](test_shape_keys.py)、[驱动与槽位归属](test_shape_drivers.py)和[局部形态编辑](test_shape_edit.py)可离线测试。`--phase shape` 运行[共享形态与骨架台架](blender_shape.py)及[双向驱动与动作台架](shape_animation.py)，核实形态坐标、零／半／全遮罩、求值几何、外部引用与逆操作。见[验收记录](../docs/PHASE_THREE_SHAPE.md)。

[姿势通道与锁](test_pose_values.py)、[依赖扫描](test_pose_dependencies.py)和[姿势事务](test_pose_edit.py)可离线测试。`--phase pose_edit` 运行[局部姿势与蒙皮台架](blender_pose_edit.py)和[驱动、锁与动作保护](pose_guards.py)。在对象与姿势模式中独立验证五种空间、混合形变、共享对照及恢复。见[验收记录](../docs/PHASE_THREE_POSE_EDIT.md)。

[约束依赖](test_constraint_dependencies.py)与[编辑恢复](test_constraint_edit.py)可离线测试。`--phase constraint_edit` 运行[双骨架旋转与蒙皮](blender_constraint_edit.py)和[复制位置、缩放及依赖保护](constraint_guards.py)。独立核对栈顺序、目标空间、影响值、全量复制目标差距及中断恢复。见[验收记录](../docs/PHASE_THREE_CONSTRAINT_EDIT.md)。

[动作与归属](test_animation.py)、[曲线与关键帧](test_fcurves.py)及[NLA](test_nla.py)可离线测试。`--phase animation` 运行[多槽动作与重开台架](blender_animation.py)及[空绑定、条带和形态键对照](animation_guards.py)。此台架只在新建的工厂后台进程中切帧、制作合成动作，写入并重开 `animation.blend` 和 `baseline.blend`，复核两份文件身份后清理。见[验收记录](../docs/PHASE_FOUR_ANIMATION.md)。

[区间规划](test_keyframe_values.py)、[动作快照](test_keyframe_data.py)和[编辑事务](test_keyframe_edit.py)可离线验证。`--phase keyframe_edit` 运行[双槽复制与移动台架](blender_keyframe_edit.py)和[冲突与中断保护](keyframe_guards.py)。在独立后台切帧并重开 `edited.blend` 和 `baseline.blend`，复核恢复与另存结果。见[验收记录](../docs/PHASE_FOUR_KEYFRAME_EDIT.md)。

[时间映射](test_nla_time.py)、[混合贡献](test_nla_mix.py)和[条带事务](test_nla_edit.py)可离线验证。`--phase nla_edit` 运行[双轨与受约束骨架台架](blender_nla_edit.py)和[四种混合、边界与中断保护](nla_guards.py)。独立后台逐帧对照预测、世界骨端及共享动作，重开 `nla.blend` 和 `baseline.blend`。见[验收记录](../docs/PHASE_FOUR_NLA_EDIT.md)。

[映射与静止骨](test_retarget_map.py)、[根运动与支撑点](test_retarget_motion.py)及[只读入口与参考样本](test_retarget.py)可离线验证。`--phase retarget` 运行[跨角色动画对照](blender_retarget.py)和[层级及坐标系保护](retarget_guards.py)。在独立工厂副本生成不同命名、骨长与参考姿势的骨架，比较三种预置目标动画。重开 `retarget.blend` 重测，最后重开 `baseline.blend` 核对清场。见[验收记录](../docs/PHASE_FOUR_RETARGET.md)。

[传递入口与通道范围](test_transfer.py)、[参考姿势补偿](test_transfer_math.py)和[整条曲线替换](test_transfer_keys.py)可离线验证。`--phase retarget_transfer` 运行[跨角色传递](blender_retarget_transfer.py)及[故障和冲突保护](transfer_guards.py)。从工厂基线分别构造三轴滚转样本、双槽共享对照。后者逐组预演、保留、测量和恢复，补偿结果另存 `transfer.blend` 并重开，最后复核 `baseline.blend`。见[验收记录](../docs/PHASE_FOUR_RETARGET_TRANSFER.md)。

[单点修正与范围](test_support_edit.py)、[骨链求值](test_support_fk.py)、[保护网格与原键保留](test_support_keys.py)均有纯 Python 测试。`--phase support_edit` 运行[支撑修正](blender_support_edit.py)和[保护及中断用例](support_guards.py)。台架以 129 个时刻核对原键、插入时刻和未插键处。另验传递与修正两层副本逆序恢复。重新打开 `support.blend` 复测后回到 `baseline.blend`。见[前六批复核](../docs/PHASE_FOUR_REVIEW.md)及[第六批实测](../docs/PHASE_FOUR_SUPPORT_EDIT.md)。

[误差加密](test_adaptive.py)和[多点几何](test_support_fit.py)可在普通 Python 中验证。`--phase adaptive_support` 运行[快慢分段台架](blender_adaptive_support.py)及[多点兼容与冲突](adaptive_multi.py)。四档容限在相同 513 个时刻比较，另核对其中 256 个独立子帧与固定等分对照。另存 `adaptive.blend` 后复测并重开 `baseline.blend`。见[第七批验收](../docs/PHASE_FOUR_ADAPTIVE_SUPPORT.md)。

[两骨反解](test_ik_hinge.py)和[局部插键](test_support_ik.py)有纯 Python 测试。`--phase support_ik` 使用[左右两支骨链](ik_fixture.py)和[IK 实机测试](blender_support_ik.py)复现根平移冲突，比较 513 个时刻、两档容限、单侧局部区间、受阻和恢复。另存 `ik.blend` 副本后复读，重开 `baseline.blend` 清场。见[第八批验收](../docs/PHASE_FOUR_SUPPORT_IK.md)。

## 显式后台实测

在仓库根目录运行以下命令，替换为可信 Blender 程序的实际路径。每次选择一个**尚不存在**的新目录。此命令会启动独立后台进程、生成合成文件并测试写入与恢复。不要向它传入用户作品。

```sh
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --output ".local/reports/run-001"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase 2 --output ".local/reports/run-002"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase modeling --output ".local/reports/run-003"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase repair --output ".local/reports/run-004"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase uv --output ".local/reports/run-005"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase curve --output ".local/reports/run-006"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase sculpt --output ".local/reports/run-007"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase sculpt_modes --output ".local/reports/run-008"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase rig --output ".local/reports/run-009"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase skin --output ".local/reports/run-010"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase weight_edit --output ".local/reports/run-011"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase shape --output ".local/reports/run-012"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase pose_edit --output ".local/reports/run-013"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase constraint_edit --output ".local/reports/run-014"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase animation --output ".local/reports/run-015"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase keyframe_edit --output ".local/reports/run-016"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase nla_edit --output ".local/reports/run-017"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase retarget --output ".local/reports/run-018"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase retarget_transfer --output ".local/reports/run-019"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase support_edit --output ".local/reports/run-020"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase adaptive_support --output ".local/reports/run-021"
python -B -X utf8 tools/run_blender_test.py --blender "/path/to/blender" --phase support_ik --output ".local/reports/run-022"
```

[运行器](../tools/run_blender_test.py)使用工厂设置、离线模式和独立用户目录，禁用自动脚本。默认运行[第一阶段](blender_phase_one.py)，创建两个合成文件并检查基础查询和变换恢复。`--phase 2` 运行[网格对照](blender_phase_two.py)，创建一份合成基线，切换编辑模式、增加并移除一个未同步顶点，复查求值与恢复。两组均只在独立进程操作。进程成功退出后对照 PID、输出回执、文件清单与 SHA-256，再移除本次合成文件，保留 `receipt.json` 和 `sample/result.json`。失败时先核对保留现场，勿直接重放。后台进程时限含启动，默认 120 秒，可用 `--timeout` 指定 1 到 3600 的整数秒数。超时只终止本次启动的子进程，工具调用的时限另计。

`--phase modeling` 运行[第二批合成样例](blender_modeling.py)。使用共享方盒、相交的切割器和带 UV、形态键、权重的独立方盒，分别核对两种栈序、布尔三种运算和倒角。注入超时、配置异常、修改器参数及驱动冲突，核对回读和恢复。仅创建一份 `baseline.blend`，使用相同的独立目录和清理规则。[完整结果](../docs/PHASE_TWO_MODELING.md)。

`--phase repair` 运行[第三批网格修复验收](blender_repair.py)。两个对象共用带重复点的三角形网格，在独立副本验证属性对应、形态键求值、再次执行和恢复。另测无 UV 单用户网格、冲突阻止及异常补偿。本组也只在新目录生成一份 `baseline.blend`。[验收口径](../docs/PHASE_TWO_REPAIR.md)。

`--phase uv` 运行[第四批多层 UV 验收](blender_uv.py)。一份合成基线覆盖两层不同的岛、负块、跨块、固定角、共享使用者及阵列求值。独立计算预期面角坐标，检查预演、两次保留、逆序恢复、写后异常和超时。有专用对象核对未同步编辑。另见[离线岛与变换](test_uv_islands.py)、[单位块覆盖](test_uv_tiles.py)和[验收结果](../docs/PHASE_TWO_UV.md)。

`--phase curve` 运行[第五批传统曲线验收](blender_curve.py)。合成两点贝塞尔、三点折线、共享对照和混合样条，独立用三次贝塞尔公式和预期连边验证求值结果。另测同长度异形状、未用端部手柄、空曲线和失败恢复。参见[只读测试](test_curves.py)、[编辑测试](test_curve_edit.py)和[实机结果](../docs/PHASE_TWO_CURVE.md)。

`--phase sculpt` 运行[共享网格属性验收](blender_sculpt.py)，检查点遮罩、面组、隐藏保护、缺层创建、共享副本、嵌套恢复和故障补偿。`--phase sculpt_modes` 运行[雕刻模式验收](blender_sculpt_modes.py)，在专用工厂进程建立撤销基线，开关动态拓扑并做两次多级细分。不得在用户场景运行。另见[只读测试](test_sculpt.py)、[编辑保护测试](test_sculpt_edit.py)与[第六批结果](../docs/PHASE_TWO_SCULPT.md)。

`--phase rig` 运行[骨架与约束验收](blender_rig.py)和[单骨驱动与蒙皮对照](rig_deform.py)。使用独立工厂场景切换编辑与姿势模式，检查两种骨长、嵌套集合、共享静止数据、五种空间、复制旋转约束、锁定权重和形态键。实际改动只在台架中发生。另见[离线骨架](test_armature.py)、[姿势](test_pose.py)、[约束](test_constraints.py)和[第三阶段首批结果](../docs/PHASE_THREE_RIG.md)。

`--phase skin` 运行[绑定与权重检查](blender_skin.py)和[多骨混合形变对照](skin_deform.py)。合成样本验证同一目标上的多个修改器、空目标、显式零权重、辅助组和无对应骨的组。单独对照锁定值及所有非目标点，计算两骨线性混合与共享形态键的预期世界坐标。参见[绑定离线测试](test_bindings.py)、[权重统计](test_weights.py)、[预览](test_weight_preview.py)和[实机结果](../docs/PHASE_THREE_SKIN.md)。

## 文件交换实测

[交换运行器](../tools/run_exchange_test.py)仅处理[工厂合成样本](exchange_fixture.py)，每次使用全新的输出目录和隔离配置。先运行[预检和采样](blender_exchange.py)，每个导入对照启动独立进程。FBX 步长 1 对同一文件另跑默认偏移对照。先核对清单、文件身份和 SHA-256，再核对[容器与秒数](exchange_gltf.py)、[几何与动作](exchange_compare.py)及骨架插值。检查通过后清理本次交换文件，保留原始数值与比较回执。失败保留现场，核对后再决定如何处理。

```sh
python -B -X utf8 tools/run_exchange_test.py --blender "/path/to/blender" --format FBX --output ".local/reports/fbx-24"
python -B -X utf8 tools/run_exchange_test.py --blender "/path/to/blender" --format GLTF --output ".local/reports/gltf-24"
python -B -X utf8 tools/run_exchange_test.py --blender "/path/to/blender" --format GLB --output ".local/reports/glb-24"
python -B -X utf8 tools/run_exchange_test.py --blender "/path/to/blender" --format USD --output ".local/reports/usd-24"
```

复现[采样对照](../docs/PHASE_FIVE_EXCHANGE.md)时另选新目录。FBX 加 `--step 0.5`，GLB 稀疏组加 `--step 2`，glTF、GLB、USD 加密组分别加 `--rate 48`。运行器核对采样格点的实际求值和插值损耗，`validation.off_grid_loss` 标记是否存在超容差的根位移。即使脚本正常退出，也要检查 `differences` 各项误差和超限数。离线覆盖[入口和范围](test_exchange.py)、[文件保护](test_exchange_runner.py)、[容器](test_exchange_gltf.py)和[对照算法](test_exchange_compare.py)。

## 带纹理和形态键的交换实测

[依赖运行器](../tools/run_dependency_test.py)使用[独立角色](blender_dependencies.py)和[同一静止映射](exchange_scaled.py)。测试专用的两行 PNG、两个骨架动作及一个形态键动作均在新目录或新进程中创建。清单及引用通过检查后删除源图，独立进程只从交换文件与副文件还原。导出、导入、数值比较与清理分别核对，异常时检查保留现场。不要指定已有目录。

```sh
python -B -X utf8 tools/run_dependency_test.py --blender "/path/to/blender" --format FBX --variant AXES --output ".local/reports/fbx-axes"
python -B -X utf8 tools/run_dependency_test.py --blender "/path/to/blender" --format GLTF --variant SCALE --output ".local/reports/gltf-scale"
python -B -X utf8 tools/run_dependency_test.py --blender "/path/to/blender" --format GLB --variant SPLIT --output ".local/reports/glb-split"
python -B -X utf8 tools/run_dependency_test.py --blender "/path/to/blender" --format USD --variant REFERENCE --output ".local/reports/usd-reference"
```

四种格式分别跑 `REFERENCE`、`SCALE` 与 `AXES`，另给 glTF 与 GLB 跑 `SPLIT`，每组使用独立目录。`SPLIT` 特意复现按对象拆分后的静音，脚本会验证预期偏差。查 `receipt.json` 中 `physical_scale_ok`、`orientation_ok` 与 `simultaneous_shape`。`differences.raw` 按原 BU 比较，`physical` 按米比较，`aligned` 只用于分离朝向和等比缩放后排查剩余误差。见[实测与限制](../docs/PHASE_FIVE_DEPENDENCIES.md)。

## 片段交换与恢复实测

[运行器](../tools/run_clip_exchange_test.py)每组创建全新目录。只用[后台测试角色](blender_clip_exchange.py)，导出进程在保留文件期间为两个片段各启动一个独立复读进程。每组默认总时限 480 秒，每次复读 180 秒。进程超时或文件身份冲突时保留现场，核对后再处理。全程使用隔离配置，不传入已有作品或第三方交换文件。

```sh
python -B -X utf8 tools/run_clip_exchange_test.py --blender "/path/to/blender" --format FBX --output ".local/reports/fbx-clips"
python -B -X utf8 tools/run_clip_exchange_test.py --blender "/path/to/blender" --format GLTF --output ".local/reports/gltf-clips"
python -B -X utf8 tools/run_clip_exchange_test.py --blender "/path/to/blender" --format GLB --output ".local/reports/glb-clips"
python -B -X utf8 tools/run_clip_exchange_test.py --blender "/path/to/blender" --format USD --output ".local/reports/usd-clips"
```

未校正对照另用[依赖运行器](../tools/run_dependency_test.py)及 `--variant AXES`。对齐两端相同的 1 至 9 帧和 11 至 19 帧，用[比较器](exchange_clip_measure.py)直接核对米制读数。原文件整体动作范围为 1 至 19，裁剪读数后仍保留该范围。只对未校正读数传 `corrected=False`。正式片段会逐一检查独立绑定和键范围。保留的 `receipt.json` 为验收结果，文件已在创建它们的进程内清理。详见[实测表](../docs/PHASE_FIVE_CLIPS.md)。

## 分支骨架与时间对照

[独立片段运行器](../tools/run_variant_exchange_test.py)每次生成一个格式的一组样例。使用新目录和独立 Blender 配置。`--format` 支持 `FBX`、`GLTF`、`GLB`、`USD`。`--case` 可选 `BASE`、`LENGTH`、`BRANCH`、`OFFSET`、`RATE`、`PEAK`、`COMBINED`。完整验收取四种格式与七个样例的全部组合。

```sh
python -B -X utf8 tools/run_variant_exchange_test.py --blender "/path/to/blender" --format GLB --case RATE --output ".local/reports/glb-rate"
```

- [源角色](blender_clip_variants.py)检查两个片段的动画范围和蒙皮计算。每个片段单独在工厂进程复读。`RATE` 还把同一组文件交给初始 24 fps 的独立接收进程。主进程默认限时 600 秒，单个复读限时 180 秒。目录冲突或超时先核查输出，避免重复派发。
- [文件检查器](exchange_clip_timing.py)按通道读取文件时刻，限测试台写出的短片段和已知结构。[比较器](exchange_variant_metrics.py)按四分之一帧取样，分开核对整数帧、子帧和逐骨偏差。完整的 `timing.channels` 和原始姿势在各 `read-*/import.json` 中。
- 正常退出表示取得读数且已核对源现场与文件清理。`receipt.json` 的 `faithful` 只看两个片段在匹配帧率设置下的文件时间与同帧号指标是否全部符合容差。查看 `validation.First`、`validation.Return` 下的 `match` 和附加的 `default`。`timing.issues` 指文件，`frame.issues` 指同帧号复读，接收有效帧率不同时另列 `seconds` 按绝对秒比较。损耗样例也会正常产出回执。见[差异与阈值](../docs/PHASE_FIVE_VARIANTS.md)。

## 加密采样与按秒复读

[校正运行器](../tools/run_fidelity_test.py)每次在新目录执行一种格式，支持 `FBX`、`GLTF`、`GLB`、`USD`。使用与上批相同的组合角色。一个导出进程运行原方案和四倍采样，两段各以初始 24、30/1.001、60 fps 分别交给独立进程。导出进程总时限默认 1200 秒，单次读取限时 240 秒。超时先核对已留文件和进程。

```sh
python -B -X utf8 tools/run_fidelity_test.py --blender "/path/to/blender" --format GLB --output ".local/reports/glb-fidelity"
```

[实机脚本](blender_fidelity.py)同时校验试写、过期计划、恢复冲突、重复回执、原绑定和场景恢复。`receipt.json` 中 `validation.Return["60"]` 对应第二段的 60 fps 组。`raw.initial`、`dense.initial` 和 `dense.corrected` 都按源绝对秒复读。`timing` 保存文件级结果，`faithful` 要求校正后全部组通过，允许显式指定的接收帧率与源不同。正常退出仍须查看此标志。可用 `verify(folder, src)` 从目录和 `export.json` 内容离线重算。见[误差与范围](../docs/PHASE_FIVE_FIDELITY.md)。

## 四档采样和叶骨轴向

[键间对照运行器](../tools/run_interval_test.py)每次使用一个新目录、一个格式和一种源骨架。格式选 `FBX`、`GLTF`、`GLB`、`USD`。`COMBINED` 保留上批骨轴，`TILTED` 使用两根具有不同三维方向的叶骨。两组均在原动画上添加八分之一帧窄峰。完整验收需四个格式分别跑两组。

```sh
python -B -X utf8 tools/run_interval_test.py --blender "/path/to/blender" --format GLB --case TILTED --output ".local/reports/glb-tilted"
```

- [后台脚本](blender_fidelity.py)先由[样例](blender_interval_axes.py)按解析旋转与线性蒙皮核对源角色。显式指定 1、2、4、8 倍，两段各在新工厂进程导入，目标统一为 60 fps。主进程默认 1200 秒，单个复读 240 秒。超时先检查已写文件和进程。
- 在 `receipt.json` 查 `validation.x8.First` 等条目。`initial` 和 `corrected` 是接收校正前后的同秒读数。`timing` 为文件内时间，`axes` 和 `axis_probe` 分别记录正常轴向与等长转动拒绝对照。`sampled_faithful` 要求文件时刻、绑定、静止数据与采样点通过，`faithful` 还要求全部键间读数通过。正常退出允许真实损耗。
- [比较器](exchange_interval_metrics.py)检查每段 257 个时刻。`on_grid` 和 `between` 互补。`common` 为四档均未采样的 192 个时刻，`quarter_grid` 对照第五批，`midpoint` 只看每个区间中点。8 倍另列 `rotation_models` 残差。可用 `verify(folder, src)` 从目录和 `export.json` 重算。见[实测说明](../docs/PHASE_FIVE_INTERVALS.md)。

## 旋转补偿与误差容限

[旋转对照运行器](../tools/run_rotation_test.py)沿用上一节的格式、骨架和独立目录要求。每次启动一个导出和两个独立导入进程，先以 8 倍采样输出两段。在每个导入进程内反复从导入原状比较关闭补偿和五档容限。使用全新目录，遇中断先检查 `trace.json`、进程和文件，避免重发写入。

```sh
python -B -X utf8 tools/run_rotation_test.py --blender "/path/to/blender" --format GLB --case TILTED --output ".local/reports/rotation-glb-tilted"
```

- 源端三骨姿势和蒙皮逐点核对。接收端每段按 1/256 源帧取 2,049 个时刻。其中 `between` 排除导出键，`common` 另排除三层二分可能命中的所有位置。核对[独立角度与实测误差](exchange_rotation_metrics.py)及[实际写回的键](exchange_rotation_keys.py)。
- `verify(folder, src)` 用目录和读入的 `export.json` 重算，`receipt.json` 保存结果。查看 `validation[片段]["variants"][档位]`。`keys.inserted` 按四元数时刻计，`keys.scalar_keys` 按标量计。`faithful` 沿用整体验收阈值，`direction_within_tolerance` 单独看实测方向能否达到指定弧度容限。关闭时后者为空。参见[实测和恢复记录](../docs/PHASE_FIVE_ROTATION.md)。

## 帧时间与源采样损失

[精度对照运行器](../tools/run_precision_test.py)按格式和样本分别运行到新目录。格式选 `FBX`、`GLTF`、`GLB`、`USD`，样本选 `CONTROL`（单轴）、`MULTI`（多轴）、`EASE`（单轴缓动）、`BOTH`（多轴缓动）。每次导出两个八倍片段，分别独立导入一次，在同一导入上比较源帧率和 60 fps、关闭和开启 2e−5 弧度补偿。每档先试写并恢复，正式保留后复测，再恢复至原始导入。

```sh
python -B -X utf8 tools/run_precision_test.py --blender "/path/to/blender" --format GLB --case BOTH --output ".local/reports/glb-both"
```

- 在普通 Python 中用 `verify(folder, src)` 从运行目录和读入的 `export.json` 复算。`validation[片段]["source"]` 单列八倍样本重建相对源动作的损失。`clocks[时钟][档位]` 的 `corrected`、`rotation` 对照真实源，`rebuilt`、`rebuilt_rotation` 对照仅依靠采样点重建的运动。`clock` 分析帧号、插值和键位附近读数，`faithful` 也核对完整旋转。超限样本保留结果。
- `compare_pair` 只读比较同格式、同轴设置的两个运行目录。`probe` 限已完成的 GLB BOTH 样本，另启动一次工厂后台，在无绑定动作上复测新增键旁的曲线，再移除该动作。输出到新的 `curve-probe` 子目录。遇到中断先核实回执和进程，不重复发送写操作。

```python
from pathlib import Path
from tools.run_precision_test import compare_pair, probe

root = Path(".local/reports")
same = compare_pair(root/"glb-multi", root/"glb-both")
near = probe(Path("/path/to/blender"), root/"glb-both")
```

见[实测结果](../docs/PHASE_FIVE_PRECISION.md)、[源路径对照](exchange_precision_source.py)、[帧号分解](exchange_precision_clock.py)和[曲线探测](blender_precision_probe.py)。

## 第五阶段第九批源端补采

[独立后台运行器](../tools/run_adaptive_test.py)继续使用四种格式的 `CONTROL`、`MULTI`、`EASE`、`BOTH` 样本。每次运行用新目录，启动一个源场景和两个独立接收进程。在源端先核对零预算拒绝与恢复，再为两个片段导出同一套八倍文件。按 60 fps 对照仅校时和叶骨恢复的 `base` 与 `loose`、`medium`、`fine`、`skin` 四档。

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --format GLB --case BOTH --output ".local/reports/glb-adaptive-both"
```

- 用普通 Python 的 `tools.run_adaptive_test.verify(folder, src)` 和该目录 `export.json` 反序列化后的内容复算。见 `validation[片段]["variants"][档名]`。`keys` 核验原活动槽键、附加时刻和标量键，`model` 记录选点，`corrected` 记录实际世界姿势与求值蒙皮。
- `within` 分别对照源探测时刻 `probes`、未参与选点的 `held_out` 和全部时刻 `all`。`sampled_faithful` 与 `faithful` 沿用固定验收门槛。独立时刻超限时保留实测结果。见[验收说明](../docs/PHASE_FIVE_ADAPTIVE.md)和[键值核验](exchange_adaptive_keys.py)。

## 第五阶段第十批局部探测

[补采运行器](../tools/run_adaptive_test.py)加 `--local` 后，在同一个八倍文件上比较基准、中档和严档。每次使用全新目录，自动启动一个工厂后台源进程及两个独立接收进程。测试矩阵沿用 `FBX`、`GLTF`、`GLB`、`USD` 和 `CONTROL`、`MULTI`、`EASE`、`BOTH`。

```sh
python -B -X utf8 tools/run_adaptive_test.py --local --blender "/path/to/blender" --format GLB --case BOTH --output ".local/reports/local-glb-both"
```

普通 Python 的 `verify(folder, src)` 可从原始记录复算。`src` 为 `export.json` 解析后的数据。`outputs.x8.measured` 记录恢复后另一次非均匀源求值，核对原 1/256 帧网格以及新增候选和独立时刻。[独立算法](exchange_local_metrics.py)只使用源读数和保留帧号，重新计算半格峰值及所在时刻。

`validation[片段]["variants"][档名]["corrected"]` 分列 `on_grid`、`probes`、`held_out`、`legacy` 和 `dense_only`。后两者分别是原 1/256 帧对照与加密区内的新独立时刻。无加密区时 `dense_only` 为 `None`。源端模型复核与接收端实际误差分别查看 `model.independent` 和 `within`。另见[实测与限制](../docs/PHASE_FIVE_LOCAL.md)。

## 第五阶段第十一批窄峰定位

运行[补采对照](../tools/run_adaptive_test.py)时指定 `--case GUIDED`。每个格式都使用全新目录。每轮在离线工厂后台创建一段活动动作和一段反向两倍缩放的 NLA，并用两个新进程复读。

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --format GLB --case GUIDED --output ".local/reports/guide-glb"
```

- 每段导出一个八倍文件。`base` 仅校时和恢复叶骨，`fine` 使用公开导出结果中的三级邻域提示。`blind` 关闭提示，`keys` 只加源键。两项对照经相同的预检、源采集和交接封装函数生成，复用同一个文件及其摘要。四种处理逐次预演、保留和恢复。
- 用 `verify(folder, src)` 从原始导出及导入读数复算。每段的 `corrected.all` 都包含相同的 2,557 对读数。`legacy` 复查 1/256 帧网格，`probes` 与 `held_out` 复查各策略候选与中点。`unseen` 只含两者均未使用的额外时刻。`hinted` 和 `near_hints` 另列新增候选与相邻中点。各策略的独立中点集合不同，横向对照用相同的实际帧号。
- [样本](blender_hint_fixture.py)用已知源运动独立复核两段骨架、形态及蒙皮。[实测及限制](../docs/PHASE_FIVE_HINTS.md)记录了窄峰附近的误差。

## 第五阶段第十二批近键求值与时钟

先运行[源端诊断](blender_near_sweep.py)，再用[独立复读](../tools/run_adaptive_test.py)测试 `CLOCKS`。命令从仓库根目录运行。每次传入新目录，四种格式分别指定 `FBX`、`GLTF`、`GLB` 或 `USD`。

```sh
python -B -X utf8 tests/blender_near_sweep.py --blender "/path/to/blender" --output ".local/reports/near-source"
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --format GLB --case CLOCKS --output ".local/reports/near-glb"
```

- 源诊断在工厂后台创建和清理合成对象及动作，复用交换运行器，不导出文件。读取 `export.json` 后用 `blender_near_sweep.verify` 复算，检查直接曲线、通道和最终变换。
- 每种格式独立导出两段并分别在新进程导入。每段在同一份导入上逐次切换四种最终时钟。每个时钟各做仅校时和恢复叶骨的 `base`、另加三级补采的 `fine`。每次都验证预演、保留、恢复和冲突。每段使用相同的 2,557 个复读时刻。
- `tools.run_adaptive_test.verify(folder, src)` 接受运行目录和读入的 `export.json`。结果 `validation[片段名].clocks[时钟]` 包含预警、实际插键和两组形变。`decomposition` 在同一组接收键值下分开比较时间、直接曲线和局部通道。[分解实现](exchange_near_metrics.py)与[实测解释](../docs/PHASE_FIVE_NEAR.md)。

## 第五阶段第十三批固定预算与邻键修正

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case REDUCE --format GLB --output ".local/reports/reduce-glb"
```

替换可执行文件路径。对 `FBX`、`GLTF`、`GLB`、`USD` 分别指定全新的输出目录。每次运行一个隔离导出进程和两个独立复读进程。每段在 60 fps 下比较只校时与恢复叶骨、保持初选、削减、削减后局部补采四种结果。选择预算每段 3,456 个时刻，新增上限 40。测量用 `require_independent=False` 以保留超限组，常规交付应开启独立复核。

从 `receipt.json` 读取 `validation[片段名].variants`。核对 `keys`、`restored` 和 `model.neighbors`。`base` 没有补采模型。`corrected.prior` 复现上批网格，`held_out` 检查旧中点，`odd` 检查从未参与选点的奇数半步。`sides` 以全部方案相同的中心分组，`original` 为八倍原键，`seed` 为初选，`removed` 与 `kept` 为试删结果，`added` 为修正阶段新增，`final` 为修正后的所有补采，`common` 为全部中心的并集。每组分别查看 `left`、`right`、`odd_left`、`odd_right` 的峰值、帧号和均方根。见[复读与恢复验收](../docs/PHASE_FIVE_REDUCE.md)。

## 第五阶段第十四批中点保护与独立复核

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case PROTECT --format GLB --output ".local/reports/protect-glb"
```

替换 Blender 路径，每种格式用独立新目录。可用格式同 `REDUCE`。逐段比较 `base`、`audit`、`prune`、`correct`、`protect` 五种动作副本，各自测量后恢复。测量用 `require_independent=False` 保留未达标样本。查看 `receipt.json` 中 `validation[片段名].variants`。

- `corrected.reduce` 和 `reduce_odd` 固定为第十三批的全网格和绝对奇数半步。`all`、`odd` 纳入新档的中心。`bridges` 复查额外的斜坡采样时刻。`held_out` 仍对应 1,046 个原中点。`protect_holdout` 是保护档另留的复核点。`sides` 增加保护档的 `protect_removed`、`protect_kept`、`protect_added` 和 `protect_final` 分组。
- `midpoint_changes` 在接收端逐帧对比初选。`violations` 统计任一指标新超限或原已超限且继续增大的中点数。各项的 `introduced`、`worsened`、`cleared` 分别统计新增、恶化和恢复达标数。`excess` 是相对原误差与容限较大者的最大超出量。参见[实测和限制](../docs/PHASE_FIVE_PROTECT.md)。

## 第五阶段第十五批平台与中点冲突

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case P2_60 --format GLB --output ".local/reports/platform-glb-p2-60"
```

替换 Blender 路径，每个组合使用全新目录。`PH`、`P1`、`P2` 分别为反向 NLA 缩放 0.5、1、2，后接 `_30`、`_60`、`_120` 或 `_240`。30 档按源端 30 fps 和实读基数约 1.001 完全匹配，其他三档使用基数 1。导入请求固定为 60 fps，目标时钟只在校时副本中更改。First 使用活动动作，Return 使用指定缩放，形态键全程使用场景时间。四种格式均可运行。

查看 `export.json` 的 `outputs.x8.plan.clips[].timing_risk.platform` 和 `outputs.x8.platform_risks`。在 `receipt.json` 的 `validation[片段名].platform` 查看逐点配对。`actual` 统计普通修正相对初选新超限或继续恶化的原中点，`preflight` 和 `handoff` 分别比较预检区间与交接预测。`tp`、`fp`、`fn`、`tn` 为命中、误报、漏报和正确排除。清单截断时未列出的时刻单计 `unknown`。`protection.violations` 检查保护后是否新生或加重超差，`remaining` 统计仍超过绝对容限的中点。`metrics` 按指标细分，位置取骨端和根位置误差的较大者，分开计算的原口径见 `separate`。详见[验收结果](../docs/PHASE_FIVE_PLATFORM.md)。

## 第五阶段第十六批局部补采选择

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case Q2_120 --format GLB --output ".local/reports/select-glb-q2-120"
```

将路径换成本机构建，每次使用全新目录。`QH`、`Q1`、`Q2` 分别代表反向条带缩放 0.5、1、2，接 `_30`（匹配源时钟）、`_60`、`_120` 或 `_240`。导入请求固定 60 fps，接收时钟应用在动作副本。新增 `select`，保留 `base` 和上批四档。原 `P` 系列仍可单独跑。

- `receipt.json` 的 `validation[片段名].selection` 中，`samples_delta` 和 `inserted_delta` 分别为求值时刻和插键时刻差。`peak_delta` 按同组接收网格计算 `select` 减 `protect` 的峰值差。负数表示降低。`midpoint_violations` 对照初选逐点检查。
- `variants[档名].corrected` 中，`protect_grid`、`protect_odd` 保留上批全网格和奇半步。`all`、`odd` 还覆盖本轮选点产生的新邻域。`selection_extra` 是补读的边缘候选，`protect_holdout` 是独立留出点。`held_out` 为原中点。检查局部高点时要同时看这些分组和 `sides` 分组。参见[实测结果](../docs/PHASE_FIVE_SELECTION.md)。

## 第五阶段第十七批近键平台过渡修正

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case R2_240 --format GLB --output ".local/reports/edge-glb-r2-240"
```

换成本机可执行文件和全新目录。`R2_240` 同样适用于 `FBX`、`GLTF` 和 `USD`。将前缀改为 `RH`、`R1` 或 `R2` 选择 0.5、1、2 倍反向条带，后缀对应源速 `30` 或接收 `60`、`120`、`240`。默认保留对照超差，严格交付请用工具接口的 `require_independent=True`。

- 先看 `receipt.json` 的 `validation[片段名].edge.vs_select`。核对 `inserted_delta` 不大于零、`midpoint_violations` 为零。`vs_protect` 和 `vs_audit` 供追溯。各差值均用本次共同网格。
- 在 `variants.edge` 内，`model.neighbors.shifts` 给出换值来源。核对 `transition` 的姿势、形态四个斜坡方向与 6.5、7 步等固定位置。`corrected.select_grid`、`select_odd` 保留旧网格，`odd_eighth` 为 384 个错位时刻，`edge_extra` 为新增候选。原中点和独立三步留出仍各自统计。
- 两片段独立导入，逐档核对原曲线、写入值及恢复。接收前重算摘要后仍拒绝非法复核点、键数和配对。完整口径见[实机对照](../docs/PHASE_FIVE_EDGE.md)。

## 第五阶段第十八批接收端局部时间限制

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case S2_60 --format GLB --output ".local/reports/window-glb-s2-60"
```

使用本机可执行文件和全新目录。S 系列沿用 R 系列时钟与条带设置，`S2_30` 匹配源帧率与基数。`S2_60` 可分别选 FBX、GLTF、GLB 和 USD。每组独立导入两片，先做校时与叶骨基线，再对照七档补采。

- 在 `receipt.json` 的 `validation[片段].window` 查看 `vs_edge`、`review` 和 `limits`。逐片确认键数未增、原中点无新增或加重超差，修改器数量与窗口和目标通道数相符。保留动作时模拟外部修改，核对阻断和恢复。
- 查看 `variants.window.corrected`。其中 `edge_grid` 复现第十七批网格，`odd_eighth` 是每片 384 个固定错位点，`window_audit` 是另留的 288 个边界点，`all` 包含新增位置。另查 `transition` 的 6.5 和 7 步实际读数。各指标分别看峰值大小和位置。见[验收记录](../docs/PHASE_FIVE_WINDOW.md)。

## 第五阶段第十九批接收端窄峰斜坡修正

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case TH_60 --format GLB --output ".local/reports/ramp-glb-th-60"
python -B -X utf8 tools/review_ramps.py ".local/reports/ramp-glb-th-60"
```

使用全新目录。T 系列复用 S 系列导出与全部验收时刻，在同一次导入额外执行一次接收修正和恢复。GLB 覆盖 TH_60、T1_60 及 T2_30、T2_60、T2_120、T2_240。其余三格式复测 T2_60。核对 `validation[片段].ramp` 的实际修改器数、系数摘要、原中点对照、相同网格峰值差和计时。另查两档 `variants` 中的 `keys`、`transition` 及 `corrected`。第二条命令只读现有记录，按源峰位与缩放重建姿势斜坡、形态斜坡、平台和区间外四组。详见[实机验收](../docs/PHASE_FIVE_RAMP.md)。

## 第五阶段第二十批宽峰与浮点时钟

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case U2_60 --format GLB --output ".local/reports/clock-glb-u2-60"
python -B -X utf8 tools/run_playback_test.py --blender "/path/to/blender" --source ".local/reports/clock-glb-u2-60" --output ".local/reports/playback-glb" --copies 1
```

U 系列逐项对应上一批 T 系列。每次使用新输出目录，保留 U2_60 的 GLB 原始回执供播放测试读取。比较 `ramp`、`clock` 的 `ramp_grid`、`wide`、`narrow` 和独立 `clock_audit`。每片另执行整数预览与恢复，核对 `validation[片段].clock.frames` 的完整与预览逐帧摘要。预览不参与子帧成绩。

第二条命令需要图形桌面。只用本机生成的可信回执，在独立工厂窗口以合成骨架、蒙皮与形态重放 12 条测试曲线。可指定 1 至 32 个角色。执行时不要操作测试窗口。新进程使用独立临时目录和偏好设置，移除计时回调后退出。若超时，先检查该目录日志和测试进程。见[实机验收](../docs/PHASE_FIVE_CLOCK.md)。

## 第五阶段第二十一批源拐点与连续采样键

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case V2_60 --format GLB --output ".local/reports/corners-glb-v2-60"
python -B -X utf8 tools/review_ramps.py ".local/reports/corners-glb-v2-60"
python -B -X utf8 tools/run_playback_test.py --blender "/path/to/blender" --source ".local/reports/corners-glb-v2-60" --output ".local/reports/corners-playback" --copies 24
```

V 系列对应 U 系列的同一组时钟和条带。每轮用新目录。比较 `clock` 和 `corners` 两档的 `clock_grid`、`holds`、`linear` 和 `corner_audit`。检查 `validation[片段].corners` 的中点保护、修改器数量、整数预览读数和恢复。第二条命令从原始读数分开复核各处峰值和逐中点最大增量。保留 GLB V2_60 回执，按上一节的窗口约束复测 1 和 24 个角色。两档完整曲线另做 144 个子帧的整场景与逐曲线计时，预览仅测整数播放。见[实机验收](../docs/PHASE_FIVE_CORNERS.md)。

## 第五阶段第二十二批自动归属与包络

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case W2_60 --format GLB --output ".local/reports/ownership-glb"
python -B -X utf8 tools/review_ramps.py ".local/reports/ownership-glb"
python -B -X utf8 tools/run_playback_test.py --blender "/path/to/blender" --source ".local/reports/ownership-glb" --output ".local/reports/ownership-play" --copies 24
```

W 沿用 V 的网格、倍率与时钟组合。每次使用新目录。保留八倍基线和 `clock`、`corners`、`owned` 三种完整方案。检查 `validation[片段].ownership` 中的逐对中点统计、包络点数、整数预览和恢复。GLB W2_60 另用专用工厂窗口轮换 1 或 24 个角色的方案，使用上一节的计时约定。额外的 24 角色对照在第三条命令中加入 `--threads 1`，另选空白输出路径。见[四格式复核](../docs/PHASE_FIVE_OWNERSHIP.md)。

## 第八阶段第三批独立缓存包

[离线契约](test_cache_package.py)、[生成端](blender_cache_package.py)、[接收端](blender_cache_replay.py)和[启动及复读器](../tools/run_cache_package_test.py)。只在全新目录用启动器生成自有样例。第一条命令会启动两个独立工厂后台，第二条仅复读已有证据。

```sh
python -B -X utf8 tools/run_cache_package_test.py --blender "路径/blender.exe" "独立新目录"
python -B -X utf8 tools/run_cache_package_test.py --review "独立新目录"
```

源端用两种重力生成同名缓存，在本轮自建对照中记录错帧形变。接收端拒绝不一致包，仅加载通过核验的独立副本。最终 `fixed` 已撤回，完整回放证据保留在 `receiver/result/playback`。不对用户传入的任意工程运行验收脚本。[实机验收](../docs/PHASE_EIGHT_PACKAGE.md)

## 第八阶段第二批缓存预检

[离线契约](test_cache.py)、[实机样例](blender_cache.py)及[复读器](../tools/run_cache_test.py)。仅通过启动器在不存在的新目录执行。会启用新建布料的内部磁盘缓存，在独立工厂后台烘焙并重开本次自产的临时文件。脚本故意验证宿主删除一个自建占位文件的行为，随后由备份复原。不会切换刚体世界的磁盘开关。

```sh
python -B -X utf8 tools/run_cache_test.py --blender "路径/blender.exe" "独立新目录"
python -B -X utf8 tools/run_cache_test.py --review "独立新目录"
```

第二条离线核验场景基线、目标范围、输入变化、冲突、逐文件指纹及三帧全部布料点与刚体高度。复测使用新的独立目录。见[验收说明](../docs/PHASE_EIGHT_CACHE.md)。

## 第八阶段首批物理模拟

[离线测试](test_physics.py)验证参数、缓存槽与标志、查询范围和批量预检。[独立后台样例](blender_physics.py)仅通过[专用启动器](../tools/run_physics_test.py)在新目录执行。第一个命令创建临时工厂实例，生成两份本次专用的 blend 文件，保留回执。其余命令离线复读。

```sh
python -B -X utf8 tools/run_physics_test.py --blender "路径/blender.exe" "独立新目录"
python -B -X utf8 tools/run_physics_test.py --review "独立新目录"
python -B -X utf8 tools/review_phase_seven.py "首批" "第二批" "第三批" "第四批" "第五批" "第六批"
```

[第七阶段复读器](../tools/review_phase_seven.py)按批次接收六个根目录。每个前缀各有后缀 1、2 的两轮运行目录，依次为 `final`、`complete/cancel`、`seq/interrupt`、`gui`、`full`、`full/window`，斜线分隔同一根目录内的前缀。详见[复核记录](../docs/PHASE_SEVEN_REVIEW.md)与[本批实测](../docs/PHASE_EIGHT_PHYSICS.md)。

## 第七阶段第六批烘焙执行

[离线保护](test_bake_execution.py)、[后台副本](blender_bake_execution.py)、[工厂窗口](blender_bake_window.py)和[独立复读器](../tools/run_bake_execution_test.py)配套使用。下列前两条各需一个不存在的新目录。第二条另启独立窗口，显式允许 Blender 事件模拟，仅向该窗口的运行中任务发送 Esc。后两条只复核已有证据。

```sh
python -B -X utf8 tools/run_bake_execution_test.py --blender "路径/blender.exe" "后台新目录"
python -B -X utf8 tools/run_bake_execution_test.py --blender "路径/blender.exe" --window "窗口新目录"
python -B -X utf8 tools/run_bake_execution_test.py --review "后台新目录"
python -B -X utf8 tools/run_bake_execution_test.py --review --window "窗口新目录"
```

后台注入第二张保存失败与交付占位，保留暂存图及外部文件供复读。核对源图、材质、UV、活动对象、像素、首张交付身份和重复凭据。窗口验证原生取消后在同一窗口成功重做独立样例。见[验收记录](../docs/PHASE_SEVEN_BAKE_EXECUTION.md)。

## 第七阶段第五批烘焙预检

每轮用全新目录。测试脚本只在工厂后台创建独立网格、材质与新图后执行 Cycles EMIT。离线核对模式不启动 Blender。故障注入发生在烘焙完成、保存前。

```powershell
python -B -X utf8 tools/run_bake_test.py --blender "路径/blender.exe" "烘焙新目录"
python -B -X utf8 tools/run_bake_test.py --review "烘焙新目录"
```

[后台样例](blender_bake.py) · [离线契约](test_bake.py) · [验收记录](../docs/PHASE_SEVEN_BAKE.md)。独立复核会校验目录清单、非目标文件、每张成片的完整 RGB 数据和原图摘要。

## 第七阶段第四批视口取景

需要可重绘的桌面和 GPU 上下文。每轮使用全新目录，工厂启动独立窗口，不抢焦点。窗口定时器在重绘后抓取目标区域的帧缓冲，在两个编辑器上下文中分别执行 CPU Cycles。仅本进程结束时退出，专用目录保留退出恢复文件与证据。超时请先检查进程、日志与已写文件。

```powershell
python -B -X utf8 tools/run_viewport_test.py --blender "路径/blender.exe" "视口新目录"
python -B -X utf8 tools/run_viewport_test.py --review "视口新目录"
```

[样例](blender_viewport.py) · [离线用例](test_viewports.py) · [验收记录](../docs/PHASE_SEVEN_VIEWPORT.md)。复核器按本次构建验证局部相机实际行为，其他构建出现差异需复查渲染来源。

## 第七阶段第三批短序列

常规测试和 Windows 真实中断各用全新目录。后者复用单帧专用控制台，只向本次隔离后台发送一次 Ctrl+C。先核对取消事件、已完成文件和回执，再启动第二个后台重建相同样例并补渲。复查模式仅读取证据。

```powershell
python -B -X utf8 tools/run_sequence_test.py --blender "路径/blender.exe" "序列新目录"
python -B -X utf8 tools/run_sequence_test.py --review "序列新目录"
python -B -X utf8 tools/run_sequence_interrupt.py --blender "路径/blender.exe" "中断新目录"
python -B -X utf8 tools/run_sequence_interrupt.py --review "中断新目录"
```

见[合成与缺帧样例](blender_sequence.py)、[两进程中断样例](blender_sequence_interrupt.py)、[离线用例](test_sequence.py)与[验收记录](../docs/PHASE_SEVEN_SEQUENCE.md)。

## 第七阶段第二批单帧事务

用两个全新目录独立运行常规验收，原目录留作离线复核。测试会故意用空目录挡住本次暂存主图，控制台出现一次无法保存的错误属于预期。复核器要求这次调用失败、两个分支文件保留且场景恢复。

```powershell
python -B -X utf8 tools/run_still_test.py --blender "路径/blender.exe" "新目录"
python -B -X utf8 tools/run_still_test.py --review "新目录"
```

Windows 真实中断单独使用另一个全新目录。测试创建隐藏的专用控制台，在渲染回调写出进程标记后核对只有启动器和它创建的 Blender，发送一次 Ctrl+C。不会向现有交互实例发送中断。必须核对宿主取消回调、恢复回执和文件清单，不能凭退出码判定。

```powershell
python -B -X utf8 tools/run_still_interrupt.py --blender "路径/blender.exe" "中断测试新目录"
python -B -X utf8 tools/run_still_interrupt.py --review "中断测试新目录"
```

见[常规样例](blender_still.py)、[中断样例](blender_still_interrupt.py)、[离线测试](test_still.py)和[验收记录](../docs/PHASE_SEVEN_STILL.md)。

## 第七阶段首批静帧对照

用两个独立新目录分别运行。脚本仅在工厂后台临时场景建立三物体对照，核验 16 张 RGB8 PNG、相机和光照设置、输出及恢复。复核器还会比对宿主取样与独立解码、计算亮像素位置以及预测漫反射和背景颜色。

```powershell
python -B -X utf8 tools/run_render_test.py --blender "路径/blender.exe" "本次新目录"
python -B -X utf8 tools/run_render_test.py --review "本次新目录"
```

见[后台样例](blender_render.py)、[离线测试](test_render.py)和[验收记录](../docs/PHASE_SEVEN_RENDER.md)。

## 第六阶段八批复核

依次传入以下八批各自生成的独立原目录。复核时保留原路径及回执。每套共 92 个状态和 98 张实际输出图，输入贴图另计。见[覆盖和限制](../docs/PHASE_SIX_REVIEW.md)。

```powershell
python -B -X utf8 tools/review_phase_six.py batch1 batch2 batch3 batch4 batch5 batch6 batch7 batch8
```

## 第六阶段第八批合成局部编辑实测

在两个独立新目录分别运行。每轮在未保存的工厂后台场景中建立共享根树和两级组，检查预演、保留、取消、冲突、恢复及 7 组实际输出。复核时保留原目录，核对 20 张 PNG 的完整像素、指纹、文件清单和输入连接。

```powershell
python -B -X utf8 tools/run_compositor_edit_test.py --blender "路径/blender.exe" "本次输出目录"
python -B -X utf8 tools/run_compositor_edit_test.py --review "本次输出目录"
```

见[后台样例](blender_compositor_edit.py)、[离线测试](test_compositor_edit.py)及[验收记录](../docs/PHASE_SIX_COMPOSITOR_EDIT.md)。

## 第六阶段第七批合成节点实测

使用两个全新输出目录和 Blender 5.1.2 工厂后台。每轮仅在独立样例中渲染 11 张主图和 17 张文件节点输出。多根图像入口、路径冲突和未保存相对路径仅检查，不渲染。离线复核使用原目录，检查输出路径、文件清单、字节指纹、宿主像素及每个 PNG 的滤波后像素数据。

```powershell
python -B -X utf8 tools/run_compositor_test.py --blender "路径/blender.exe" "本次输出目录"
python -B -X utf8 tools/run_compositor_test.py --review "本次输出目录"
```

见[后台样例](blender_compositor.py)、[离线测试](test_compositor.py)及[验收记录](../docs/PHASE_SIX_COMPOSITOR.md)。

## 第六阶段第六批几何节点输入实测

使用两个独立的新目录，在工厂后台为共享网格的两个对象建立同一个节点组。复核器从样例的点坐标、各点缩放值和拓扑设置重算世界顶点，同时检查对照对象、逐面几何、属性、取消、冲突及恢复。

```powershell
python -B -X utf8 tools/run_geometry_input_test.py --blender "路径/blender.exe" "本次输出目录"
python -B -X utf8 tools/run_geometry_input_test.py --review "本次输出目录"
```

见[后台样例](blender_geometry_input_edit.py)、[离线测试](test_geometry_input_edit.py)与[实机记录](../docs/PHASE_SIX_GEOMETRY_INPUT.md)。

## 第六阶段第五批几何节点实测

在 Blender 5.1.2 的新工厂后台中合成共享三角网格与节点组，依次验证 13 个状态。使用两个不同的新输出目录重复运行。离线复核可直接读取其中任一目录，核对进程、输入标识、属性传播、实例矩阵、世界顶点、逐面顶点集合和恢复情况。

```powershell
python -B -X utf8 tools/run_geometry_nodes_test.py --blender "路径/blender.exe" "本次输出目录"
python -B -X utf8 tools/run_geometry_nodes_test.py --review "本次输出目录"
```

详见[验收记录](../docs/PHASE_SIX_GEOMETRY_NODES.md)、[后台样例](blender_geometry_nodes.py)和[离线边界测试](test_geometry_nodes.py)。

## 第六阶段第四批多图块实测

使用 Blender 5.1.2 和新的独立目录。工厂后台生成两对象、双层组和四块彩色 UDIM。脚本仅在本次生成的合成文件中注入缺块、损坏及冲突。每轮保留 14 张完整渲染及逐图块读数，另查临时目录清理情况。预期日志含无效图像和主动缺块的诊断。

```powershell
python -B -X utf8 tools/run_udim_test.py --blender "路径/blender.exe" "本次输出目录"
python -B -X utf8 tools/run_udim_test.py --review "本次输出目录"
```

正式复测需两个新目录，另复跑前三批。参见[实机结果](../docs/PHASE_SIX_UDIM.md)和[离线测试](test_udim_edit.py)。

## 第六阶段第三批纹理实测

使用 Blender 5.1.2 和未占用的新目录。脚本在隔离工厂后台创建合成贴图、共享材质与嵌套节点组。仅对本次生成并核实字节的源图模拟缺失、更改和损坏。预期日志中有不支持的图像格式及蓝图缺失诊断。离线复核检查退出状态、文件指纹、实例、冲突、恢复和 16 张真实渲染图。

```powershell
python -B -X utf8 tools/run_texture_test.py --blender "路径/blender.exe" "本次输出目录"
python -B -X utf8 tools/run_texture_test.py --review "本次输出目录"
```

正式验收使用两个独立输出目录，另复跑前两批。参见[实测结果](../docs/PHASE_SIX_TEXTURES.md)和[离线测试](test_texture_edit.py)。

## 第六阶段第二批材质实测

用两个不同的新目录分别启动工厂后台。除十组 CPU Cycles 渲染，还在独立目录写入并链接本次合成的 linked.blend，核实只读拒绝。回执包含局部路径、隐藏引用、预演中断、外部冲突和恢复结果。脚本不保存当前场景。

```powershell
python -B -X utf8 tools/run_material_test.py --edit --blender "路径/blender.exe" "本次输出目录"
python -B -X utf8 tools/run_material_test.py --edit --review "本次输出目录"
```

查看[实机验收范围](../docs/PHASE_SIX_MATERIAL_EDIT.md)及[离线保护测试](test_material_edit.py)。首批命令继续有效。

## 第六阶段首批材质实测

在仓库根目录使用 Blender 5.1.2 和不存在的独立输出目录。父目录应已存在。第一条命令启动工厂后台、隔离配置和临时文件，生成三幅合成源图和十张 CPU Cycles 小图。第二条只读取这次的结果。正式验收使用两个新目录分别执行，比较各状态的像素和恢复结果。预期在缺图阶段看到合成 blue.png 不存在的诊断。

```powershell
python -B -X utf8 tools/run_material_test.py --blender "路径/blender.exe" "本次输出目录"
python -B -X utf8 tools/run_material_test.py --review "本次输出目录"
```

查看 [材质实测](../docs/PHASE_SIX_MATERIALS.md)。保留 console.log、exit.json 与 result 下的 PNG、逐项查询及恢复回执。中断后先查进程、文件清单和已执行状态，不重复使用原目录。离线边界见[材质查询测试](test_material_queries.py)。

## 第五阶段收尾复测

[二十九批验收评估](../docs/PHASE_FIVE_REVIEW.md)与[材质前置检查](../docs/PHASE_SIX_PREREQUISITES.md)需要不同证据。下例使用 PowerShell。先设置本机的 `$blender`、`$engine`（Engine 目录）、`$ut`、`$ct`（包含 CascadeurTools 的安装根）、`$cascadeurPid`、`$root` 和 `$lab`。两个输出目录均需不存在，使用独立绝对路径，UE 工程目录用短路径。各段出错立即停下核对现场。不要在旧目录重放。只对可信本机样本、获准的测试会话运行。

```powershell
New-Item -ItemType Directory -Path $root -ErrorAction Stop
foreach ($fmt in 'FBX','GLTF','GLB','USD') {
    python -B -X utf8 tools/run_fidelity_test.py --blender $blender --format $fmt --output "$root/clip-$fmt"
    if ($LASTEXITCODE) { throw $fmt }
    python -B -X utf8 tools/run_image_exchange_test.py $blender "$root/image-$fmt" $fmt
    if ($LASTEXITCODE) { throw $fmt }
}
New-Item -ItemType Directory -Path "$root/node/result" -ErrorAction Stop
& $blender --background --factory-startup --disable-autoexec --offline-mode --threads 2 --python-exit-code 1 --python tests/blender_node_prerequisites.py -- "$root/node/result"
if ($LASTEXITCODE) { throw "node" }
```

再按下文 UE 交换的条件准备 C++ 环境，按 Cascadeur 交换的条件核准实例、服务和空闲状态。第二条复用第一条生成的七份 FBX，不再启动 Blender。默认限单个空白页。只有本次允许切换页且已有页空闲时才追加 `--preserve-tabs`。该选项核对所有原页的摘要、选区、帧位、轨道与顺序，单独创建测试页并恢复活动页。不能保证未检查属性没有变化。检测到新增、丢失、改动或身份歧义时停止，核实临时页归属后再分次处理。最后一条仅离线复核。

```powershell
python -B -X utf8 tools/run_unreal_exchange_test.py $blender $engine $ut $lab
if ($LASTEXITCODE) { throw "Unreal" }
python -B -X utf8 tools/run_cascadeur_exchange_test.py $blender $ct $cascadeurPid "$root/cascadeur" --from-export "$lab/source"
if ($LASTEXITCODE) { throw "Cascadeur" }
python -B -X utf8 tools/review_phase_five.py $root $lab $ut
```

## 第五阶段第二十九批 UE 交换

在 Windows 上准备 Blender 5.1.2、安装版 UE 5.8.4、匹配的 C++ 工具链和本机 UnrealTools 源码。最后一个参数使用不存在的短路径，父目录需已存在。测试会建立独立工程、编译该工程内的 UnrealToolsReadback、启动工厂 Blender 和两个离屏 UE 编辑器进程，并保留本次工程和所有本机回执。不修改现有工程，不需要开启 MCP 服务。

```powershell
python -B -X utf8 tools/run_unreal_exchange_test.py "路径/blender.exe" "路径/UE_5.8/Engine" "路径/UnrealTools" "D:/BTNew"
python -B -X utf8 tools/review_unreal_exchange.py "D:/BTNew" "路径/UnrealTools"
```

第一条写入，第二条离线读取。两者都要求可信本机源码。源端复用上批 Blender 工厂脚本，只调用 Blender。接收端复用 UnrealTools 的 FBX 选项、骨架、整段 SOURCE 和单节点播放接口。首进程只保存本次创建的包，退出后第二进程读回同一批文件。出错先核实进程、日志、实际包与回执。不要在原路径重放导入。详见[实测](../docs/PHASE_FIVE_UNREAL.md)。

## 第五阶段第二十八批跨软件交换

本测试会实际写合成 FBX，在本机 Cascadeur 中新建、激活、导入并丢弃自己创建的临时页。只在获准的空闲专用会话运行。先核实 CascadeurTools 和本机已有脚本服务，确认进程号、单个未保存的空白页、30 fps、未播放且没有其他使用者或任务。参数中的 12345 仅示意，目录必须全新。

```powershell
python -B -X utf8 tools/run_cascadeur_exchange_test.py "路径/blender.exe" "Cascadeur 安装根目录" 12345 "新目录"
python -B -X utf8 tools/review_cascadeur_exchange.py "新目录"
```

第一条调用现有 CascadeurTools Bridge，需安装根目录下可导入 `CascadeurTools`，不会启动服务。Blender 使用离线后台工厂进程。每次导入后独立读取，切回原页后另一次请求才按身份关闭测试页。发现切页、写入超时或结果不明确时先查已有 JSON、两个宿主的实际状态与队列，避免重复派发或按序号强关。第二条只读本次完整原目录，核对文件身份、时间数组和两端读数，不需要两个宿主。详见[实测](../docs/PHASE_FIVE_CASCADEUR.md)。

## 第五阶段第二十七批材质与多图块

从项目根目录执行，每次指定全新目录，父目录须已存在。格式可换为 `FBX`、`GLTF`、`USD`。

```powershell
python -B -X utf8 tools/run_image_exchange_test.py "路径/blender.exe" "新目录" GLB
python -B -X utf8 tools/review_image_exchange.py "新目录"
```

运行器只在新目录创建合成 PNG。单图打包后删除对应源文件，导出后核实其余源文件身份并逐个移除。接收端另起工厂进程，禁用自动执行，单独设置用户资源及临时目录。保留交换包和 JSON 供核对。通过条件与已知损耗见[实测](../docs/PHASE_FIVE_IMAGES.md)。

## 第五阶段第二十六批两级旋转骨链和近键时钟

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case N2_60 --format GLB --output ".local/reports/chain-glb"
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case F2_60 --format GLB --output ".local/reports/chain-double"
python -B -X utf8 tools/review_chain.py ".local/reports/chain-glb"
python -B -X utf8 tools/review_chain.py ".local/reports/chain-double"
python -B -X utf8 tools/review_ramps.py ".local/reports/chain-double"
```

对 FBX、GLTF、USD 各用新目录。N、F 保持相同源角色、源动作和 60 fps 导入时钟。N 的校时副本使用 60 fps，F 使用两倍源帧率。两种时钟各自按同一补采上限选点。复核第 14.875 帧右侧相邻源浮点时刻、二级骨世界末端和蒙皮。

默认线程性能用第二十五批和当前版本分别生成的 B2_60 GLB 回执比较。按下节 `run_playback_test.py` 调用，`--source` 用新 B，`--baseline` 用旧 B。用 1 和 24 个角色各测两次，每次独立目录。对照窗口现采 42 对子帧，去掉两对预热，报告单对与相反顺序的双对统计。见[验收结果](../docs/PHASE_FIVE_CHAIN.md)。

## 第五阶段第二十五批高曲率姿势与源四元数

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case B2_60 --format GLB --output ".local/reports/bend-glb"
python -B -X utf8 tools/review_ramps.py ".local/reports/bend-glb"
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case K2_60 --format GLB --output ".local/reports/bend-control"
python -B -X utf8 tools/run_playback_test.py --blender "/path/to/blender" --source ".local/reports/bend-control" --baseline ".local/reports/xyz-glb" --output ".local/reports/bend-play" --copies 1
```

B 用非均匀时间手柄分别弯曲 Tip 的 XYZ 和 Side 的 WXYZ。另用 FBX、GLTF、USD 和独立输出目录复核。K 沿用下节 Z 的动作，先生成 Z 的 GLB 基线。分别以 1 和 24 个角色运行两次，保留默认线程，每次用新目录。播放器复测后交替交换先后次序，本批原始记录另计 22 对子帧和直接曲线耗时。详见[验收结果](../docs/PHASE_FIVE_CURVATURE.md)。

## 第五阶段第二十四批姿势贝塞尔与静止轴换基

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case Z2_60 --format GLB --output ".local/reports/xyz-glb"
python -B -X utf8 tools/review_ramps.py ".local/reports/xyz-glb"
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case M2_60 --format GLB --output ".local/reports/xyz-roll"
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case J2_60 --format GLB --output ".local/reports/xyz-control"
python -B -X utf8 tools/run_playback_test.py --blender "/path/to/blender" --source ".local/reports/xyz-control" --baseline ".local/reports/components-y" --output ".local/reports/xyz-play" --copies 1
```

Z 在 Y 上增加 Tip 的异步 X 轴和贝塞尔手柄。对 FBX、GLTF、GLB、USD 分别使用新的输出目录。M 另对独立 GLB 复读样本的根骨和 Tip 滚转换基，并检查世界运动。J 沿用 Y 源动作和预算，只改变接收方案。分别用 1 与 24 个角色对照 J 与 Y，每次播放均用独立目录。见[验收结果](../docs/PHASE_FIVE_COUPLED.md)。

## 第五阶段第二十三批异步分量与形态贝塞尔

```sh
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case Y2_60 --format GLB --output ".local/reports/components-y"
python -B -X utf8 tools/review_ramps.py ".local/reports/components-y"
python -B -X utf8 tools/run_adaptive_test.py --blender "/path/to/blender" --case X2_60 --format GLB --output ".local/reports/components-x"
python -B -X utf8 tools/run_playback_test.py --blender "/path/to/blender" --source ".local/reports/components-x" --baseline ".local/reports/ownership-glb" --output ".local/reports/components-play" --copies 24
```

X 用 W 原样本复核合并平台，Y 为异步 X 分量和贝塞尔形态叠加。各组使用新目录，`review_ramps` 另核对逐原键姿势、顶点和局部误差。基准采用同构建、动作键完全一致的 GLB W2_60，预览只测整数帧。固定线程对照另传 `--threads 1`。预算表见 `blender_hint_fixture.COMPONENT_LIMITS`，只有列出的时钟组合使用上批逐片上限。见[实机报告](../docs/PHASE_FIVE_COMPONENTS.md)。

## 覆盖计划

[第零阶段](../docs/PHASE_ZERO.md)、[第一阶段](../docs/PHASE_ONE.md)和[第二阶段首批](../docs/PHASE_TWO.md)分别记录已验证范围。以下为分层计划，尚未全部执行。记录格式见[验收模板](../docs/VALIDATION_TEMPLATE.md)。

| 层级 | 建议样例 | 核对项 |
|---|---|---|
| 纯 Python | 合成名称、矩阵、时间与错误回执 | 无 Blender 时帮助可用、输入预检、浮点误差、参数冲突、异常、超时和取消 |
| 交互只读 | 既有可读场景、空选择、活动对象与选区不同 | 工具声明、实际对象、视图层、模式、选区、文件状态和帧前后一致 |
| 专用临时场景 | 共享同一网格的两个对象、不同集合、非均匀缩放、接缝 UV、非流形样例 | 原网格与求值结果、共享数据冲突保护、模式恢复、对照对象及未选元素 |
| 角色动画 | 两套不同比例的原创骨架、已知关键帧、约束、形态键、独立动作槽位和 NLA | 骨骼层级、动作归属、局部与世界姿势、帧间插值、其他动作及动画层不变 |
| 后台与文件往返 | 本次创建并保存的可信文件，空白目标实例 | 后台环境限制、引用、重新加载、目标路径、原文件指纹、场景差异和清场 |
| 跨软件 | 获授权的临时角色和可辨认的非对称动作 | 分别核对源、交换文件、目标资产及实际角色。缺少目标环境时只登记已测部分 |

每次实机测试分配独立运行标识。记录本次创建的对象、数据块、文件、回调和缓存。失联、目标变化或归属不清时，先核实现场。避免全局删除、清空场景或清理所有孤立数据块。把样例、截图、原始日志和报告保留在本地 `.local/`。公开候选测试优先使用可重建的合成输入。

## 第八阶段第四批多对象多槽

```text
python -B -X utf8 tools/run_cache_slots_test.py --blender "路径/blender.exe" "独立新目录"
python -B -X utf8 tools/run_cache_slots_test.py --review "独立新目录"
```

仅用于新建本地目录，启动两个隔离工厂后台。构造同路径冲突后重开基线，烘焙两个对象各两槽。分两次在不同新目录修复缺帧和同名错帧。接收进程只加载完整验证后的独立回放副本。对照所有世界顶点、未选缓存、文件身份和撤回结果。保留本轮样例供复核，`--review` 只读。见[实测记录](../docs/PHASE_EIGHT_SLOTS.md)。

## 第八阶段第五批帧段与回放

```text
python -B -X utf8 tools/run_cache_ranges_test.py --blender "路径/blender.exe" "独立新目录"
python -B -X utf8 tools/run_cache_ranges_test.py --review "独立新目录"
```

在全新本地目录生成四个不同帧段的布料槽。仅源进程加载本轮生成的受控缺帧、换帧和未烘焙对照。每次重开后按连续和非连续路径采样。分步选槽修复，独立接收进程只打开完整验证后的回放副本。退出后逆序撤回，保留证据供只读复核。见[实测记录](../docs/PHASE_EIGHT_RANGES.md)。

## 第八阶段第六批缺口与子帧

```text
python -B -X utf8 tools/run_cache_gaps_test.py --blender "路径/blender.exe" "独立新目录"
python -B -X utf8 tools/run_cache_gaps_test.py --review "独立新目录"
```

使用两个工厂后台和全新目录。仅在源进程比较本轮受控的首帧、开头连续缺口、内部连续缺口及未烘焙对照。记录正播、倒播和跳播的子帧实际读数。完整验证后才在接收进程回放，随后逆序撤回两次修复。保留证据，`--review` 不启动宿主。见[实测记录](../docs/PHASE_EIGHT_GAPS.md)。

## 第七轮维护复测

```console
python -B -X utf8 tools/run_delivery_workflows.py --quality --blender blender.exe ./quality-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./quality-evidence
```

使用尚不存在的私有目录。[第七轮测试](../docs/MAINTENANCE_07.md)分别启动三个独立工厂后台，验证同一对象的多岛归属、相邻两级纹理的显式混合、1024² 和 2048² 的真实法线与 AO 投射。按顺序执行，预留大图所需时间和内存。复核逐一检查回执、原始图、缩小图、采样板及方向偏差。核对时无需 Blender，使用标准库重新解码大图可能需要数分钟。

## 第六轮维护复测

```console
python -B -X utf8 tools/run_delivery_workflows.py --sampling --blender blender.exe ./sampling-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./sampling-evidence
```

请指定尚不存在的私有目录，预留足够的时间和内存。三个独立工厂后台分别验证斜边排布及恢复、Blender 缩小与 Cycles 原生采样、512² 到 2048² 的真实烘焙和大图外改冲突。复核从原始 PNG、六张缩小图及一张采样图重新读取 144 个点，另查高分辨率图集实际分区与多级采样。运行中产生的图像、回执与性能记录只保留在指定目录。详见[第六轮维护](../docs/MAINTENANCE_06.md)。

## 第五轮维护复测

```sh
python -B -X utf8 tools/run_delivery_workflows.py --margins --blender blender.exe ./margin-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./margin-evidence
```

选择一个尚不存在的私有目录。四个工厂后台分别复查岛内重叠、像素排布、两种分辨率的三种贴图，以及排布到交付全过程。最后一个样例故意把异物体的一个像素写入临时图的边距，要求停止交付。测试目录保留故障见证文件与未交付的暂存件供调查。独立复核会检查干净图、污染见证、像素坐标和故障后的恢复回执。见[第五轮维护](../docs/MAINTENANCE_05.md)。

## 第四轮维护复测

```sh
python -B -X utf8 tools/run_delivery_workflows.py --atlas --blender blender.exe ./atlas-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./atlas-evidence
```

`--atlas` 单独启动五个工厂后台，依次检查倒角位置、整组 UV 排布、三种贴图、视口与渲染依赖图和完整的排布烘焙流程。使用尚不存在的输出目录。渲染测量仅在该测试进程内注册只读回调，完成后移除。用 `--review` 可以在没有 Blender 的环境复读 [第四轮](../docs/MAINTENANCE_04.md) 的回执与图像。第二轮默认入口和第三轮 `--extended` 范围不变。

## 第三轮维护复测

在仓库根目录执行以下命令。请把 `blender.exe` 替换为可信程序的完整路径，最后一个参数指定父目录已存在的新目录。第一组进程执行第二轮的四项回归。随后分别运行 `blender_edge_bevel_stack.py`、`blender_uv_overlap_cross.py`、`blender_projection_modifiers.py` 和 `blender_delivery_pipeline.py`。

```powershell
python -B -X utf8 tools/run_delivery_workflows.py --extended --blender blender.exe ./evaluated-evidence
```

启动器核对八个独立工厂后台进程的身份、退出码、构建、恢复标记。对串联样例，另在普通 Python 中解码三张 32 × 32 RGB8 PNG，检查阵列两份贴图区分别发生变化，保留区不变，恢复后整图一致。另核对法线与 AO 两种贴图的高、低模修改器开关对照。可用 `python -B -X utf8 tools/run_delivery_workflows.py --review ./evaluated-evidence` 复查回执与第三轮烘焙像素。见[步骤与实测](../docs/MAINTENANCE_03.md)。

## 第二轮维护复测

在仓库根目录执行以下命令。最后一个参数须为父目录已存在的新目录，测试会在其中保留日志、图像、交换文件和回执。只在独立工厂后台运行，不接收作品文件。

```powershell
python -B -X utf8 tools/run_delivery_workflows.py --blender blender.exe ./delivery-evidence
```

将 `blender.exe` 替换为可信程序的完整路径。依次执行 `blender_edge_bevel.py`、`blender_uv_overlap.py`、`blender_projection.py` 和 `blender_delivery_check.py`。各脚本核查自身读数，启动器核对退出码、进程身份、构建和恢复标志。详见[判定方法与实测结果](../docs/MAINTENANCE_02.md)。

## 首轮维护复测

先运行 `python -B -X utf8 -W error tools/audit_compatibility.py --details` 核查注册、执行与恢复入口、凭据路径和参数，再按下节复测。对照[工作流](../docs/MAINTENANCE_01.md)核实 37 项，`explicit_routes` 应有 30 项，`legacy_routes` 应为空，`reports` 应有 7 项。用 `--details` 核对每项的 `workflow`、`declared`、`restore`、`restore_from`、`restore_arg` 和 `recovery_notes`。拒绝把缺字段当作只读报告。

跨版本比较请分别在两个独立解释器加载对应源码，逐项对照目录、签名、既有帮助键值、快捷与统一调用。保留本版独立回执，帮助摘要变化时不要覆盖旧记录或跳过版本检查。专项另跑 `tests/blender_curve.py`、`tests/blender_sculpt.py` 的原有工厂测试，覆盖两个早期工作流的默认试写、保留与恢复。

## 第十阶段收尾复核

[复核器](../tools/review_phase_ten.py)只读取现有证据。先固定可信 Git 树、Python 和宿主构建，核准现场及可用桌面。写入只在新建工厂样例进行。前四条命令按顺序生成新目录，最后一条按原路径复核。父目录必须存在。使用同一源码和构建，中途不要更新运行包或测试脚本。可用 `git write-tree` 或 `git rev-parse "HEAD^{tree}"` 记录开始与结束版本。

```text
python -B -X utf8 -W error tools/run_coverage.py --blender <exe> <full>
python -B -X utf8 -W error tools/run_ready_test.py --blender <exe> <ready>
python -B -X utf8 -W error tools/run_conflicts_test.py --blender <exe> <guards>
python -B -X utf8 -W error tools/audit_delivery.py --blender <exe> <delivery>
python -B -X utf8 -W error tools/review_phase_ten.py <full> <ready> <guards> <delivery> --reference <reference.json> --catalog <current.json> --interactive <window.json> --details
```

- 首条包括兼容性基线及 28 个专项，涉及独立窗口、模拟取消、临时缓存、渲染、交换和恢复。第二条对照五项预检，第三条核对模式与共享冲突，第四条生成[干净副本](#第十阶段交付审计)。如需检查暂存树，最后两条均加 `--staged`。进程超时或部分写入后先查 PID、退出文件和回执。不要自动重发。
- 客户端清单按[第零阶段格式](../docs/PHASE_ZERO.md)从两次实际发现记录提取。窗口文件用已核对的交互实例在对象模式下保存 `bt.compatibility()["data"]` 的 JSON 值，记录到调用方私有目录。比较窗口与后台时只允许 `background` 不同。输入声明文本变化或现场差异需要调查，不能推断宿主失效。
- 同时省略三个交互选项返回 `PARTIAL`，退出 2。提供不完整、证据不足或不一致返回 `FAIL`，退出 1。完整核对通过为 `PASS`，退出 0。`--details` 逐项列出示例状态、专项、输入依赖、保护范围及工作流。结果中的进程数按启动记录统计，PID 可能复用。
- 工具检查工作区 Python 与交付树的一致性、声明摘要和调用记录，无法从旧回执反推所有历史源文件。另保留各批 Git 树、源码指纹及原始证据。旧树先按当时版本核验，再用当前版本复跑。见[维护流程及剩余风险](../docs/PHASE_TEN_REVIEW.md)。

## 第十阶段交付审计

在可信的完整 Git 工作区根目录用普通 Python 运行。输出目录的父目录要已存在，生成时目标目录必须不存在。默认取本地 `HEAD`，未提交的候选版用 `--staged` 读取暂存树并在复核时使用同一树。审计器本身从当前工作区加载。请先确认审计代码与目标版本一致。

```text
python -B -X utf8 -W error tools/audit_delivery.py <new-offline-folder>
python -B -X utf8 -W error tools/audit_delivery.py --blender <blender-executable> <new-host-folder>
python -B -X utf8 -W error tools/audit_delivery.py --review <existing-folder>
python -B -X utf8 -W error -m unittest discover -s tests -p "test_*.py"
```

第一条只做清单、打包、禁用 site 的离线调用与帮助核对，返回 `OFFLINE_ONLY`。第二条另启两个隔离的工厂后台进程，在临时副本中增加共享使用者、重开并复验基线，完成时返回 `VERIFIED`。同时查看每个宿主的 `reference_match`。第三条按相同 Git 树只读复核产物、离线记录和已有宿主读数，重新计算样本统计，不启动 Blender。最后一条全量测试在工作区及解出的完整 Git 归档中各跑一次。交互 MCP 另行核对实例后测量，不随命令自动连接。

只取 `runtime.zip` 作为本地候选运行包。旁边的 `runtime/` 留作逐文件比对，使用时另解压一份。保留原目录的清单、结果、日志和工厂基线用于复核。失败后先查已有记录，在新目录重新验收。见[依赖、样本和实测结果](../docs/PHASE_TEN_DELIVERY.md)及[边界测试](test_delivery.py)。

## 第十阶段专项覆盖

[运行器](../tools/run_coverage.py)提供离线清单、完整实测和只读复核。先核准 Blender 可执行文件及可用桌面。实机输出父目录须存在，最后一级须全新。脚本不会打开用户作品。

```powershell
python -B -X utf8 -W error tools/run_coverage.py --requirements
python -B -X utf8 -W error tools/run_coverage.py --blender "路径/blender.exe" "私有目录/full1"
python -B -X utf8 -W error tools/run_coverage.py --review "私有目录/full1"
python -B -X utf8 -W error -m unittest discover -s tests -p test_coverage.py
```

- 整轮包含 29 组专项，共 45 个工厂进程，包括独立窗口取景、窗口烘焙及模拟 Esc。执行会生成临时副本、渲染、烘焙、缓存和 GLB 样例。保留受控样例与日志，可能运行多分钟。进程超时先查状态和目录，不要直接重发。
- [调用记录器](coverage_probe.py)只在指定工厂进程启用。记录参数名和简短结果，不复制参数值或令牌。使用完整独立回执的缓存和交换样例按其原验收器复算。含测试故障注入的调用次数不能用作性能基准。
- `coverage.json` 的 `tools` 列出本批 59 项，`stages.baseline` 记录原始正例，`read_results` 合计只读入口。`counts.write` 含任务状态管理。每项均需对应专项通过。复核从固定目录重新读证据，原报告不改写。保留原路径，合成、单帧和烘焙等专项会核对输出路径或文件身份，搬移整轮目录可能导致复核失败。退出 0 表示整轮通过。参见[依赖与限制](../docs/PHASE_TEN_COVERAGE.md)。

另用[就绪条件对照](../tools/run_ready_test.py)检查首批返回未就绪的五项预检。四个独立工厂样例同时需要就绪和阻止证据。

```powershell
python -B -X utf8 -W error tools/run_ready_test.py --blender "路径/blender.exe" "私有目录/ready1"
python -B -X utf8 -W error tools/run_ready_test.py --review "私有目录/ready1"
```

## 第十阶段兼容性审计

从仓库根目录执行。实机命令的最后一级输出目录必须全新，父目录已存在。使用本次授权的 Blender 可执行文件和私有路径。独立工厂进程关闭自动执行，使用隔离配置、临时目录和自建副本。

```powershell
python -B -X utf8 -W error tools/audit_compatibility.py
python -B -X utf8 -W error tools/audit_compatibility.py --blender "路径/blender.exe" "私有目录/audit1"
python -B -X utf8 -W error tools/audit_compatibility.py --review "私有目录/audit1" --details
python -B -X utf8 -W error -m unittest discover -s tests -p test_compatibility.py
```

[审计器](../tools/audit_compatibility.py)无参数时只检查声明。`--details` 增加逐项结果，`factory` 为原示例，`fixture` 为解析实际标识后的补充调用。`WRITE_SKIPPED`、`TEMPLATE`、`NOT_RUN` 均未执行对应调用。`OK` 仍需看 `ready` 与业务判定。复核会比对当前声明摘要，历史证据需配套源码。[工厂样例](blender_compatibility.py)核对已测构建的行为，出现差异须调查日志和回执，不能据此自动认定其他版本不可用。

## 第九阶段收尾复核

```powershell
python -B -X utf8 -W error tools/review_phase_nine.py "任务目录" "资产目录" "角色目录" "动画目录" "回归目录"
python -B -X utf8 -W error tools/run_conflicts_test.py --blender "路径/blender.exe" "私有目录/guard1"
python -B -X utf8 -W error tools/run_conflicts_test.py --review "私有目录/guard1"
```

[五批复核](../tools/review_phase_nine.py)读取每批两轮完整证据。默认资产批使用正式留存的 full2、full3，其他批使用 full1、full2。新建资产两轮从 full1 起时加 `--assets-start 1`。另用[冲突样例](blender_conflicts.py)与[复核器](../tools/run_conflicts_test.py)核对操作符失败、共享引用、局部恢复及重开，详见[收尾结论](../docs/PHASE_NINE_REVIEW.md)。

## 第九阶段自动回归

先在仓库根目录离线运行 [test_regression.py](test_regression.py)。实机运行时将示例中的可执行文件和目录换成实际路径，父目录须已存在，最后一级必须全新。每轮保留独立证据。完整运行会启动五个工厂后台进程和一个工厂窗口，按顺序执行。

```powershell
python -B -X utf8 -W error -m unittest discover -s tests -p test_regression.py
python -B -X utf8 -W error tools/run_regression.py --blender "路径/blender.exe" "私有目录/full1"
python -B -X utf8 -W error tools/run_regression.py --review "私有目录/full1"
python -B -X utf8 -W error tools/run_regression.py --blender "路径/blender.exe" --background-only "私有目录/background1"
```

[运行器](../tools/run_regression.py) 复用资产、角色和动画专项，在[同一角色](blender_regression.py)上制造并逐步恢复三类变化，最后用[任务样例](blender_tasks.py)分别验证后台单步和窗口定时器。[独立复核](../tools/review_regression.py)按固定预期检查原始读数与任务摘要。每轮只运行一组任务宿主。

- `regression.json` 列出每项结论、进程、构建、恢复状态和输入文件指纹。退出 0 表示完整通过，1 表示失败，显式跳过窗口且其余通过时退出 2 并标记 `PARTIAL`。参数错误也可能退出 2，须同时核对 JSON。
- `--review` 使用原范围，仅读取报告、退出记录、回执和指定的工厂副本。日志用于排查。保留完整目录，不要将报告与回执分开覆盖。复核不启动 Blender，不补写缺件。
- 任务超时通过协作检查点验证。后台宿主沿用原有等待逻辑，窗口启动器最多等待 240 秒。宿主超时后先查进程及目录，不自动重发。详见[实机结果与范围](../docs/PHASE_NINE_REGRESSION.md)。

## 第九阶段动画质量检查

```text
python -B -X utf8 tools/run_animation_check_test.py --blender "路径/blender.exe" "独立新目录"
python -B -X utf8 tools/run_animation_check_test.py --review "同一验收目录"
```

用独立后台构造多槽动作、反向重复条带与共享数据，核对实际子帧位移、四格式采样预检和接收时钟。另启动任务后台和临时窗口验证规则失败及执行错误。每次用不存在的新目录。第二条仅读取回执、基线文件和退出状态。见[实机验收](../docs/PHASE_NINE_ANIMATION_CHECK.md)和[离线测试](test_animation_check.py)。

## 第九阶段角色质量检查

```text
python -B -X utf8 tools/run_rig_check_test.py --blender "路径/blender.exe" "独立新目录"
python -B -X utf8 tools/run_rig_check_test.py --review "同一验收目录"
```

启动独立工厂后台生成静止骨链、空目标、多目标和权重样例，按点号与已有查询核对。再用独立后台与窗口验证异步状态和部分结果。使用不存在的输出目录。复读只核验三组已保留的回执、基线文件和退出状态。见[实机验收](../docs/PHASE_NINE_RIG_CHECK.md)及[离线测试](test_rig_check.py)。

## 第九阶段游戏资产检查

```text
python -B -X utf8 tools/run_assets_test.py --blender "路径/blender.exe" "独立新目录"
python -B -X utf8 tools/run_assets_test.py --review "同一验收目录"
```

第一条启动独立工厂后台，保存并重开基线，构建合规与违规样例，复核共享材质使用者、分页摘要、外部改变、恢复和模式保护。随后复用下方任务验收的另一后台和临时窗口，检查规则违规仍继续、目标丢失保留部分结果。每次使用不存在的新目录。第二条仅读回三份回执、基线指纹与退出码。规则边界和无宿主参数预检见 [test_assets.py](test_assets.py)，实测见[第二批验收](../docs/PHASE_NINE_ASSETS.md)。

## 第八阶段复核与第九阶段任务

```text
python -B -X utf8 tools/review_phase_eight.py "首批" "第二批" "第三批" "第四批" "第五批" "第六批"
python -B -X utf8 tools/run_tasks_test.py --blender "路径/blender.exe" "独立新目录"
python -B -X utf8 tools/run_tasks_test.py --review "独立新目录"
```

第一条按顺序接收六个已存在的证据目录。首批包含 final1、final2，后五批各含 full1、full2。只读复核各自的输出与恢复证据，见[第八阶段复核](../docs/PHASE_EIGHT_REVIEW.md)。

第二条要求支持窗口的桌面会话，使用专属临时配置依次启动工厂后台和独立窗口，窗口自动退出。请勿操作验收窗口。后台验证空场景、模拟配置、重读变化与重载。两端均验证成功、取消、超时、失败、保留进度和回调清理。最后一条只读核对进程与步骤回执，不重启 Blender。见[任务验收](../docs/PHASE_NINE_TASKS.md)。

## 第三十轮维护

[透视表面、纹素权重与临界复核](../docs/MAINTENANCE_30.md)依赖 Windows、NumPy、D3D11 硬件和 WARP、Blender 5.1.2，以及第十二轮 128² 图集。使用同一设备与驱动，在仓库根目录运行，保留空的新目录。

```powershell
$folder = New-Item -ItemType Directory ./taps-evidence -ErrorAction Stop
$frames = New-Item -ItemType Directory ./taps-frames -ErrorAction Stop
$maps = $env:BLENDERTOOLS_EDGE_MAPS
$lod = $env:BLENDERTOOLS_EDGE_LOD
$taps = $env:BLENDERTOOLS_EDGE_TAPS
try {
    $env:BLENDERTOOLS_EDGE_MAPS = (Resolve-Path ./lod-evidence/atlas_lod/result -ErrorAction Stop).Path
    $env:BLENDERTOOLS_EDGE_LOD = Join-Path $folder.FullName 'training.json'
    python -B -X utf8 tools/probe_atlas_footprints.py $env:BLENDERTOOLS_EDGE_LOD
    if ($LASTEXITCODE) { throw 'LOD probe failed' }
    $env:BLENDERTOOLS_EDGE_TAPS = Join-Path $folder.FullName 'taps.json.gz'
    python -B -X utf8 tools/probe_atlas_taps.py $env:BLENDERTOOLS_EDGE_TAPS
    if ($LASTEXITCODE) { throw 'Response probe failed' }
    blender.exe --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_atlas_taps.py -- $frames.FullName
    if ($LASTEXITCODE) { throw 'Blender failed' }
    python -B -X utf8 tools/review_atlas_taps.py $frames.FullName $env:BLENDERTOOLS_EDGE_MAPS $env:BLENDERTOOLS_EDGE_LOD $env:BLENDERTOOLS_EDGE_TAPS
    if ($LASTEXITCODE) { throw 'Review failed' }
} finally {
    $env:BLENDERTOOLS_EDGE_MAPS = $maps
    $env:BLENDERTOOLS_EDGE_LOD = $lod
    $env:BLENDERTOOLS_EDGE_TAPS = $taps
}
```

先用独立标定板，再用合成脉冲读权重。14 帧分两段，各 7 帧，按设备和 AF 比较 `models` 下的 `baseline`、`sparse`、`corrected`。聚合 `joint` 的 `actual`、`missed` 和 `false_positives`，检查两端 `released` 及回执 `restored`。输出保留在新建目录。

## 第二十九轮维护

[方向足迹与连续变焦](../docs/MAINTENANCE_29.md)使用上一轮同样的 Windows、NumPy、D3D11、Blender 5.1.2 和第十二轮图集。在仓库根目录执行，每次使用新目录。标定板不读取验收图集或动画。

```powershell
$folder = New-Item -ItemType Directory ./footprints-evidence -ErrorAction Stop
$frames = New-Item -ItemType Directory ./footprints-frames -ErrorAction Stop
$maps = $env:BLENDERTOOLS_EDGE_MAPS
$lod = $env:BLENDERTOOLS_EDGE_LOD
try {
    $env:BLENDERTOOLS_EDGE_MAPS = (Resolve-Path ./lod-evidence/atlas_lod/result -ErrorAction Stop).Path
    $env:BLENDERTOOLS_EDGE_LOD = Join-Path $folder.FullName 'training.json'
    python -B -X utf8 tools/probe_atlas_footprints.py $env:BLENDERTOOLS_EDGE_LOD
    if ($LASTEXITCODE) { throw 'LOD probe failed' }
    blender.exe --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_atlas_footprints.py -- $frames.FullName
    if ($LASTEXITCODE) { throw 'Blender failed' }
    python -B -X utf8 tools/review_atlas_footprints.py $frames.FullName $env:BLENDERTOOLS_EDGE_MAPS $env:BLENDERTOOLS_EDGE_LOD
    if ($LASTEXITCODE) { throw 'Review failed' }
} finally {
    $env:BLENDERTOOLS_EDGE_MAPS = $maps
    $env:BLENDERTOOLS_EDGE_LOD = $lod
}
```

共 21 帧。1–7 推近，8–14 拉远，15–21 独立反转。逐设备和 AF 档位查看 `models` 中三线性、解析和标定结果。只在同一段内比较相邻帧。确认 `restored` 和 `released`，复测使用相同设备和驱动。

## 第二十八轮维护

[设备权重与变焦跳切](../docs/MAINTENANCE_28.md)沿用上一轮平台与第十二轮图集。先核对设备名及过滤探针的 `transfer`、`fixed_joint` 和误差，再判断样本是否适合本机。后台脚本刻意在 HARDWARE 组试用定点模型，在 WARP 组保留连续权重。每次使用新的输出目录。

```powershell
$folder = New-Item -ItemType Directory ./optics-evidence -ErrorAction Stop
$frames = New-Item -ItemType Directory ./optics-frames -ErrorAction Stop
$maps = $env:BLENDERTOOLS_EDGE_MAPS
$lod = $env:BLENDERTOOLS_EDGE_LOD
try {
    $env:BLENDERTOOLS_EDGE_MAPS = (Resolve-Path ./lod-evidence/atlas_lod/result -ErrorAction Stop).Path
    $env:BLENDERTOOLS_EDGE_LOD = Join-Path $folder.FullName 'lod.json'
    python -B -X utf8 tools/probe_atlas_stack.py --guarded $env:BLENDERTOOLS_EDGE_LOD
    if ($LASTEXITCODE) { throw 'LOD probe failed' }
    python -B -X utf8 tools/probe_atlas_filters.py $env:BLENDERTOOLS_EDGE_MAPS
    if ($LASTEXITCODE) { throw 'Filter probe failed' }
    blender.exe --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_atlas_optics.py -- $frames.FullName
    if ($LASTEXITCODE) { throw 'Blender failed' }
    python -B -X utf8 tools/review_atlas_optics.py $frames.FullName --devices $env:BLENDERTOOLS_EDGE_MAPS --lod $env:BLENDERTOOLS_EDGE_LOD
    if ($LASTEXITCODE) { throw 'Review failed' }
} finally {
    $env:BLENDERTOOLS_EDGE_MAPS = $maps
    $env:BLENDERTOOLS_EDGE_LOD = $lod
}
```

复读 54 帧和 2 组各两帧同机跳切。两端设备读数各有 150 项方向与过滤样本。检查 `released`、`restored`、`optics`，并分别比较对应设备的直接判定与 `_review`。设备数值随硬件变化。

## 第二十七轮维护

[相机跳切和设备标定](../docs/MAINTENANCE_27.md)在 Windows 上使用 Blender 5.1.2、NumPy、D3D11 硬件和 WARP。先生成第十二轮图集。在仓库根目录执行，每次使用空的新目录。

```powershell
$folder = New-Item -ItemType Directory ./cuts-evidence -ErrorAction Stop
$frames = New-Item -ItemType Directory ./cuts-frames -ErrorAction Stop
$maps = $env:BLENDERTOOLS_EDGE_MAPS
$lod = $env:BLENDERTOOLS_EDGE_LOD
try {
    $env:BLENDERTOOLS_EDGE_MAPS = (Resolve-Path ./lod-evidence/atlas_lod/result -ErrorAction Stop).Path
    $env:BLENDERTOOLS_EDGE_LOD = Join-Path $folder.FullName 'lod.json'
    python -B -X utf8 tools/probe_atlas_stack.py --guarded $env:BLENDERTOOLS_EDGE_LOD
    if ($LASTEXITCODE) { throw 'LOD probe failed' }
    blender.exe --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_atlas_cuts.py -- $frames.FullName
    if ($LASTEXITCODE) { throw 'Blender failed' }
    python -B -X utf8 tools/review_atlas_cuts.py $frames.FullName --devices $env:BLENDERTOOLS_EDGE_MAPS --lod $env:BLENDERTOOLS_EDGE_LOD
    if ($LASTEXITCODE) { throw 'Review failed' }
} finally {
    $env:BLENDERTOOLS_EDGE_MAPS = $maps
    $env:BLENDERTOOLS_EDGE_LOD = $lod
}
```

检查 `forward` 第 2、5 帧的同机 JUMP 和 `wide` 同帧的换机 RESET。看 `results.rotated.models` 下同设备的直接判定、`_raw` 原角度和 `_review` 纳入临界区三种读数。`lod.history` 统计实际启用的预测，`warm=false` 时使用独立标定。

## 第二十六轮维护

[动态遮罩](../docs/MAINTENANCE_26.md)沿用下一节的环境、图集和命令。新建两个空目录，将下节中的 `stack-evidence`、`stack-frames` 改为 `dynamic-evidence`、`dynamic-frames`，保留 `probe_atlas_stack.py`，将两个后续脚本分别改为 `tests/blender_atlas_dynamic.py` 和 `tools/review_atlas_dynamic.py`。重新采集层级，以便校验当前着色器。

检查 54 帧的 `opacity` 和 `history_states`。宽前景第 2 和第 5 帧应重置，紧随的帧应恢复匹配。`results.rotated` 按透射率评估方向，`results.unweighted` 评估原始角度。两者均可对照同一设备的模型名及其 `_raw` 版本。无参考位置排除。

## 第二十五轮维护

[双遮罩与跨帧预测](../docs/MAINTENANCE_25.md)使用 Windows D3D11 硬件与 WARP、NumPy、Blender 5.1.2 和第十二轮双图集。先在同一台机器采集历史层级，再调用 Blender 后台并复读。使用全新目录。以下命令在仓库根目录运行。

```powershell
$evidence = New-Item -ItemType Directory -Path ./stack-evidence -ErrorAction Stop
$frames = New-Item -ItemType Directory -Path ./stack-frames -ErrorAction Stop
$before = $env:BLENDERTOOLS_EDGE_MAPS
$oldLod = $env:BLENDERTOOLS_EDGE_LOD
try {
    $env:BLENDERTOOLS_EDGE_MAPS = (Resolve-Path ./lod-evidence/atlas_lod/result -ErrorAction Stop).Path
    $env:BLENDERTOOLS_EDGE_LOD = Join-Path $evidence.FullName 'lod.json'
    python -B -X utf8 tools/probe_atlas_stack.py $env:BLENDERTOOLS_EDGE_LOD
    if ($LASTEXITCODE) { throw 'LOD probe failed' }
    blender.exe --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_atlas_stack.py -- $frames.FullName
    if ($LASTEXITCODE) { throw 'Blender failed' }
    python -B -X utf8 tools/review_atlas_stack.py $frames.FullName --devices $env:BLENDERTOOLS_EDGE_MAPS --lod $env:BLENDERTOOLS_EDGE_LOD
} finally {
    $env:BLENDERTOOLS_EDGE_MAPS = $before
    $env:BLENDERTOOLS_EDGE_LOD = $oldLod
}
```

检查 `groups[i].lod` 中 analytic、quad、history 的层级误差和 `results.rotated.models` 的同位置报警。按 warm 区分有历史和冷启动的帧。历史回执绑定本次投影和设备，修改样例后重新采集。已生成的帧仅复核几何与成图时可省去两个命令行选项。

## 第二十四轮维护

[多层遮挡与实测 LOD](../docs/MAINTENANCE_24.md)使用 Windows D3D11 硬件与 WARP、NumPy、Blender 5.1.2 和第十二轮双图集。先在同一台机器生成实测层级，再调用 Blender 后台并复读。使用全新目录。以下命令在仓库根目录运行。

```powershell
$evidence = New-Item -ItemType Directory -Path ./layer-evidence -ErrorAction Stop
$frames = New-Item -ItemType Directory -Path ./layer-frames -ErrorAction Stop
$before = $env:BLENDERTOOLS_EDGE_MAPS
$oldLod = $env:BLENDERTOOLS_EDGE_LOD
try {
    $env:BLENDERTOOLS_EDGE_MAPS = (Resolve-Path ./lod-evidence/atlas_lod/result -ErrorAction Stop).Path
    $env:BLENDERTOOLS_EDGE_LOD = Join-Path $evidence.FullName 'lod.json'
    python -B -X utf8 tools/probe_atlas_layers.py $env:BLENDERTOOLS_EDGE_LOD
    if ($LASTEXITCODE) { throw 'LOD probe failed' }
    blender.exe --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_atlas_layers.py -- $frames.FullName
    if ($LASTEXITCODE) { throw 'Blender failed' }
    python -B -X utf8 tools/review_atlas_layers.py $frames.FullName --devices $env:BLENDERTOOLS_EDGE_MAPS --lod $env:BLENDERTOOLS_EDGE_LOD
} finally {
    $env:BLENDERTOOLS_EDGE_MAPS = $before
    $env:BLENDERTOOLS_EDGE_LOD = $oldLod
}
```

检查 `groups[i].lod` 的导数及层级差和 `results.rotated.models` 的同位置报警。层级回执绑定本次投影和设备，修改样例后重新采集。已生成的帧仅复核几何与成图时可省去两个命令行选项。

## 第二十三轮维护

[倾斜目标与接收端点位](../docs/MAINTENANCE_23.md)复用第十二轮双图集。以下 PowerShell 示例在新的空目录中采集，要求 Blender 5.1.2。设备绘制需要 Windows D3D11、NumPy 和可用的硬件及 WARP 路径。只复核成图与覆盖时可省去环境变量赋值和最后一条设备命令。

```powershell
$evidence = New-Item -ItemType Directory -Path ./surface-evidence -ErrorAction Stop
$before = $env:BLENDERTOOLS_EDGE_MAPS
try {
    $env:BLENDERTOOLS_EDGE_MAPS = (Resolve-Path ./lod-evidence/atlas_lod/result -ErrorAction Stop).Path
    blender.exe --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_atlas_surface.py -- $evidence.FullName
    python -B -X utf8 tools/review_atlas_surface.py $evidence.FullName
    python -B -X utf8 tools/review_atlas_surface.py $evidence.FullName --devices $env:BLENDERTOOLS_EDGE_MAPS
} finally {
    $env:BLENDERTOOLS_EDGE_MAPS = $before
}
```

比较 72 张成图、复位结果与解析轮廓。设备复核时，在 `devices` 下按设备、帧、实测分布和预测分布依次查 `groups[i].results[distribution].models[model]`。按同一有效范围核对 `ao`、`normal` 与 `joint`。

## 第二十二轮维护

[倾斜遮罩与报警分级](../docs/MAINTENANCE_22.md)复用第十二轮双图集。以下 PowerShell 示例在新的空目录中采集，要求 Blender 5.1.2。设备绘制需要 Windows D3D11、NumPy 和可用的硬件及 WARP 路径。只复核成图与覆盖时可省去环境变量赋值和最后一条设备命令。

```powershell
$evidence = New-Item -ItemType Directory -Path ./tilt-evidence -ErrorAction Stop
$before = $env:BLENDERTOOLS_EDGE_MAPS
try {
    $env:BLENDERTOOLS_EDGE_MAPS = (Resolve-Path ./lod-evidence/atlas_lod/result -ErrorAction Stop).Path
    blender.exe --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_atlas_tilt.py -- $evidence.FullName
    python -B -X utf8 tools/review_atlas_tilt.py $evidence.FullName
    python -B -X utf8 tools/review_atlas_tilt.py $evidence.FullName --devices $env:BLENDERTOOLS_EDGE_MAPS
} finally {
    $env:BLENDERTOOLS_EDGE_MAPS = $before
}
```

三种视距、四种网片、两档速度，每段三帧，共 72 张。按相机射线求所有帧的共同内部区域。查 `channels` 下各方案的 `raw`、`supported`、`priority`。分别记录 AO、法线和联合风险。原始读数、独立错位及两方案交叉复核均保留。

## 第二十一轮维护

[运动相机与透光面积](../docs/MAINTENANCE_21.md)使用第十九轮相同的第十二轮双图集。以下 PowerShell 示例在新的空目录中采集，要求 Blender 5.1.2。设备绘制需要 Windows D3D11、NumPy 和可用的硬件及 WARP 路径。只复核成图与覆盖时可省去环境变量赋值和最后一条设备命令。

```powershell
$evidence = New-Item -ItemType Directory -Path ./motion-evidence -ErrorAction Stop
$before = $env:BLENDERTOOLS_EDGE_MAPS
try {
    $env:BLENDERTOOLS_EDGE_MAPS = (Resolve-Path ./lod-evidence/atlas_lod/result -ErrorAction Stop).Path
    blender.exe --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_atlas_motion.py -- $evidence.FullName
    python -B -X utf8 tools/review_atlas_motion.py $evidence.FullName
    python -B -X utf8 tools/review_atlas_motion.py $evidence.FullName --devices $env:BLENDERTOOLS_EDGE_MAPS
} finally {
    $env:BLENDERTOOLS_EDGE_MAPS = $before
}
```

三种视距、五种遮罩、两档速度，每段三帧。回到起点时核对成图和各方案贡献，分别报告逐帧误差和帧间变化误差。设备结果的 `risks` 顺序为 STRATIFIED4、AREA4、STRATIFIED12、AREA12、独立错位复核。

## 第二十轮维护

[周期、斜向和交叉窄缝](../docs/MAINTENANCE_20.md)使用第十九轮相同的第十二轮双图集。以下 PowerShell 示例在新的空目录中采集，要求 Blender 5.1.2。设备绘制需要 Windows D3D11、NumPy 和可用的硬件及 WARP 路径。只复核成图与覆盖时可省去环境变量赋值和最后一条设备命令。

```powershell
$evidence = New-Item -ItemType Directory -Path ./strata-evidence -ErrorAction Stop
$before = $env:BLENDERTOOLS_EDGE_MAPS
try {
    $env:BLENDERTOOLS_EDGE_MAPS = (Resolve-Path ./lod-evidence/atlas_lod/result -ErrorAction Stop).Path
    blender.exe --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_atlas_strata.py -- $evidence.FullName
    python -B -X utf8 tools/review_atlas_strata.py $evidence.FullName
    python -B -X utf8 tools/review_atlas_strata.py $evidence.FullName --devices $env:BLENDERTOOLS_EDGE_MAPS
} finally {
    $env:BLENDERTOOLS_EDGE_MAPS = $before
}
```

21 组独立场景设置，每组包含 5 次查询与一次 Cycles 成图。按固定子点表另算解析遮罩，阈值附近 0.0001 内的子点单列为 `ambiguous`。离线重读核对 PNG 散列、像素、预算、分配和错位复核。设备报告的 `risks` 按 GRID0、GRID4、STRATIFIED4、GRID12、STRATIFIED12、独立错位的顺序排列。数字对应标称像素数的补采预算倍数。

## 第十九轮维护

[细面和透明窄孔](../docs/MAINTENANCE_19.md)使用独立工厂后台。以下为 PowerShell 示例。先确认 Blender 命令路径和空白输出目录。可选设备实验使用第十二轮图集、Windows D3D11 与 NumPy。只复核灰度时省去环境变量赋值和最后的 `--devices` 调用。

```powershell
$evidence = New-Item -ItemType Directory -Path ./subpixel-evidence -ErrorAction Stop
$before = $env:BLENDERTOOLS_EDGE_MAPS
try {
    $env:BLENDERTOOLS_EDGE_MAPS = (Resolve-Path ./lod-evidence/atlas_lod/result -ErrorAction Stop).Path
    blender.exe --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_atlas_subpixels.py -- $evidence.FullName
    python -B -X utf8 tools/review_atlas_subpixels.py $evidence.FullName
    python -B -X utf8 tools/review_atlas_subpixels.py $evidence.FullName --devices $env:BLENDERTOOLS_EDGE_MAPS
} finally {
    $env:BLENDERTOOLS_EDGE_MAPS = $before
}
```

每个预算从同一初始网格出发，另取均匀 4×4 对照。脚本仅在独立验证进程收集逐像素读数，常规查询只回传汇总和指定探针。离线复核重新解码 PNG，按解析几何与周期孔宽核对每个位置。设备复测另绘制两条路径，每个组合重新采集 144 组子位置。

## 第十八轮维护

```sh
python -B -X utf8 tools/run_delivery_workflows.py --joint-coverage --blender blender.exe ./joint-coverage-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./joint-coverage-evidence
```

[联合覆盖实验](../docs/MAINTENANCE_18.md)在独立工厂后台渲染 12 张 Cycles 图。按 PNG 灰度、独立几何与遮罩解析，逐一比较中心、逐层 4 × 4 和联合 4 × 4 的贡献。检查同相与单层对照、错位遮挡反序和恢复。每次新采集使用不存在的输出目录。

可选透视实验沿用第十六轮设备依赖和第十二轮双图集。采集和离线复核都要指定 `--joint-coverage`。

```sh
python -B -X utf8 tools/probe_atlas_devices.py ./lod-evidence/atlas_lod/result ./joint-device --joint-coverage
python -B -X utf8 tools/probe_atlas_devices.py ./lod-evidence/atlas_lod/result ./joint-device --joint-coverage --review
```

两端 36 组画面分别绘制中心和四个子点。报告 `held_out` 只计预留的 32 个中心探针之外、中心和子点都在核心的验证位置。`projection` 则按工具库可见贡献层是否都有参考计数。前者用于对比误报与漏检，后者用于核对 Blender 的合成超限数。

## 第十七轮维护

```sh
python -B -X utf8 tools/run_delivery_workflows.py --coverage --blender blender.exe ./coverage-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./coverage-evidence
```

[裁切边缘样例](../docs/MAINTENANCE_17.md)在独立工厂后台渲染 12 张 Cycles BOX 图。比较中心、4 × 4、8 × 8 规则子采样的覆盖率与灰度误差。每次采集使用新目录，复核只读已有回执和 PNG。

可选 D3D11 硬件和 WARP 对照使用第十六轮相同的依赖及第十二轮双图集。采集与离线复核均需加 `--coverage`。

```sh
python -B -X utf8 tools/probe_atlas_devices.py ./lod-evidence/atlas_lod/result ./coverage-device --coverage
python -B -X utf8 tools/probe_atlas_devices.py ./lod-evidence/atlas_lod/result ./coverage-device --coverage --review
```

在 180 组读数中分别查看 `screen` 的全部核心位置和 `held_out` 在剔除 16 个校准位置后的结果。`nominal` 为原始估算，`fixed` 包含正负 0.125 层，`calibrated` 单看校准层，`adaptive` 合并原始与校准的预警。对 `grid4` 样例，`edge` 中的误差是遮罩覆盖比例，范围为 0 至 1。

## 第十六轮维护

```sh
python -B -X utf8 tools/run_delivery_workflows.py --blend --blender blender.exe ./blend-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./blend-evidence
```

[遮罩与混合样例](../docs/MAINTENANCE_16.md)在独立工厂后台用 Cycles CPU 检查 14 张图。显式混合预过滤遮罩层，对照三种距离、三种过滤、硬裁切、前后层和恢复。第二条命令离线复核回执和图像。每次新运行使用不存在的输出目录。

可选设备对照使用第十二轮同一对烘焙图集和 NumPy。采集需要 Windows、D3D11 功能级别 11.0、硬件驱动、WARP 和系统 d3dcompiler_47。

```sh
python -B -X utf8 tools/probe_atlas_devices.py ./lod-evidence/atlas_lod/result ./device-evidence
python -B -X utf8 tools/probe_atlas_devices.py ./lod-evidence/atlas_lod/result ./device-evidence --review
```

逐设备、距离、遮罩过滤和透明度记录 96 组。查看 `report.json` 的 `screen`、`offset_screen`、`atlas_replay` 和 `joint_replay`，分别对应自动估算、选层偏移并集和两种实测层级复算。复核使用原始烘焙图、`samples.npz` 和报告，无需重新访问显卡。

## 第十五轮维护

```sh
python -B -X utf8 tools/run_delivery_workflows.py --cutouts --blender blender.exe ./cutout-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./cutout-evidence
```

[透明裁切与实例样例](../docs/MAINTENANCE_15.md)需要不存在的输出目录。在独立工厂后台逐像素核对 13 张实图，覆盖透明孔、实例分布和顺序、关键帧与子帧、回帧及恢复。12 张整帧通过工具库渲染。子帧先确认整帧工具拒绝，再在临时场景中用原生渲染读回。复核命令只读已有回执与 PNG。

可选显卡实测使用第十三轮的设备依赖与第十二轮双图集。在第十四轮命令末尾追加 `--cutouts`，使用新目录。

```sh
python -B -X utf8 tools/probe_visibility_gpu.py ./lod-evidence/atlas_lod/result ./cutout-gpu --cutouts
```

13 组各测 1×、4×、16×。使用硬件实例化与片元裁切，核对 Alpha 纹理、深度、像素归属、动画参数、导数、实际选层及明暗。显卡输出格式沿用下一节。实际 AO 和法线偏差按同一屏幕位置的隔离参考计算。

## 第十四轮维护

```sh
python -B -X utf8 tools/run_delivery_workflows.py --visibility --blender blender.exe ./visibility-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./visibility-evidence
```

[多对象遮挡与纹理坐标样例](../docs/MAINTENANCE_14.md)在工厂后台验证 12 档实图、最近遮挡归属、材质槽与原始数据块身份、缩放旋转平移、负 UV、重复、镜像、钳制、检测拒绝和恢复。复核命令只读取已有目录。

可选显卡复测沿用第十三轮设备与依赖。先按第十二轮步骤生成 `./lod-evidence`，然后在独立进程中指定新的输出目录。

```sh
python -B -X utf8 tools/probe_visibility_gpu.py ./lod-evidence/atlas_lod/result ./visibility-gpu
```

16 组画面各测 1×、4×、16×。源图、压缩块、深度测试、原生导数、遮挡与寻址核验见 `report.json`，对应的 `board.png` 沿用下节四组列顺序。`samples.npz` 按样例名存 1× 实际可见像素的浮点数据，列名见报告的 `samples.columns`，只有 core 大于 0 的位置才有隔离参照。首列接缝对照取屏幕 x=32、y=40 至 79。CLIP 为显卡透明黑边扩展样例。计时不含整机帧率测试。

## 第十三轮维护

```sh
python -B -X utf8 tools/run_delivery_workflows.py --projection --blender blender.exe ./camera-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./camera-evidence
```

[相机投影样例](../docs/MAINTENANCE_13.md)在工厂后台生成七组独立成图。复核检查输出摘要、每个像素的覆盖与 UV、探针导数、层级及前后状态。使用新目录，保留原始证据。

可选显卡复测先生成下节的 `./lod-evidence`。另用独立的 Windows Python 进程，需 ModernGL、NumPy、支持 S3TC、16 倍各向异性及至少八个颜色附件的 OpenGL 4.5 驱动。本次使用 ModernGL 5.12.0 与 NumPy 2.2.2。不要在现有图形上下文中调用。

```sh
python -B -X utf8 tools/probe_atlas_gpu.py ./lod-evidence/atlas_lod/result ./local-gpu
python -B -X utf8 tools/probe_camera_gpu.py ./lod-evidence/atlas_lod/result ./camera-evidence/atlas_camera/result ./screen-gpu
```

输出目录必须尚不存在。分别读 `report.json` 中 30 组局部导数和 21 组画面采样的 `rows`，对照 `board.png` 同序各行。每行从左到右为隔离参照、未压缩浮点、8 位、BC，每组依次为 AO、法线、明暗。计时区分绘制、含回读及整个进程内的处理。每次核对源摘要、压缩块及上下文释放。只将脚本纳入发布。

## 第十二轮维护

```sh
python -B -X utf8 tools/run_delivery_workflows.py --lod --blender blender.exe ./lod-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./lod-evidence
```

[第十二轮样例](../docs/MAINTENANCE_12.md)需要新的私有输出目录。第一个独立后台用 Cycles 节点混合相邻层，检查两端、内部驻点及阴性对照。第二个后台生成五档 UV 排布，逐档复烤 AO 与法线，比较三个连续区间与六组预算，重放合格方案并恢复，无解时核实未执行。复核命令只读取已有结果，重新计算区间、实际近边探针、获选面积和恢复证据。

## 第十一轮维护

```sh
python -B -X utf8 tools/run_delivery_workflows.py --joint --blender blender.exe ./joint-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./joint-evidence
```

[第十一轮样例](../docs/MAINTENANCE_11.md)使用新的私有输出目录和两个工厂后台。第一组渲染法线板与夹角板，独立核对 32 个连续位置的完整方向、隔离方向和翻转绿色通道后的误差。第二组对五档排布分别烘焙 AO 和切线法线，根据六组容限重放获选计划并恢复。复核命令在普通 Python 中复读文件与回执，检查每张成图、实际 UV、获选面积、恢复及进程退出状态。

## 第十轮维护

```sh
python -B -X utf8 tools/run_delivery_workflows.py --optimize --blender blender.exe ./optimize-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./optimize-evidence
```

[第十轮样例](../docs/MAINTENANCE_10.md)在尚不存在的私有输出目录中启动两组独立工厂后台。第一组比较构造的渐变和棋盘图，在 Cycles 节点中计算完整颜色和隔离参考。第二组对实际双低模投射五档间距的 AO 与法线，分别按三种容限复读各候选，重放获选的原预检计划并恢复。复核命令无需启动 Blender，重新读取 PNG、覆盖回执、真实三角形和采样板并核对选择、原件恢复和退出证据。

## 第九轮维护

```sh
python -B -X utf8 tools/run_delivery_workflows.py --adaptive --blender blender.exe ./adaptive-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./adaptive-evidence
```

[第九轮样例](../docs/MAINTENANCE_09.md)运行两个独立工厂进程，输出目录需尚不存在。先按三档容限排布固定梯形与凹 L，读回实际面角剖分、核心覆盖和 RGB8，再保持位置不变复烤最小扩边与不足一像素的反例。另一进程用两张梯形图集和 Cycles 节点板验证 64 个连续位置。复核命令只读本次输出，按独立轮廓、BOX 和混合计算对照实图，并检查回执、恢复和退出状态。输出含本机证据，留在私有目录。

## 第八轮维护

```text
python -B -X utf8 tools/run_delivery_workflows.py --budget --blender blender.exe ./budget-evidence
python -B -X utf8 tools/run_delivery_workflows.py --review ./budget-evidence
```

使用尚不存在的私有输出目录。[第八轮样例](../docs/MAINTENANCE_08.md)在独立后台验证三种间距、固定面角和实际 Cycles 采样板，再对同一 512² 双目标图集投射两种绿通道法线和四档 AO。第三个进程按 4.5 级的建议重排，再次投射两种法线和 64 次采样 AO。复读时逐项核对覆盖、供体、像素、时钟与恢复，并检查指定过滤层级及接收端解码。64 次采样仅作同场景参考。保留回执和全部原图，复读时省略分组选项。
