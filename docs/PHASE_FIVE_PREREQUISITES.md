# 文件交换前置检查 · 第四阶段第八批基线

2026-12-21，按[开发计划第五阶段](../DEVELOPMENT_PLAN.md)和[验收模板](VALIDATION_TEMPLATE.md)核查。**截至第四阶段第八批，已具备开展只读导出报告与独立样本设计的源端证据。** 当时只检查格式算子注册、参数和上下文，未执行格式导入或导出。下文保留该时点的结论，后续实际读写、复读结果及未覆盖项见[第五阶段文件交换](PHASE_FIVE_EXCHANGE.md)。

## 读写入口查到了什么

在 Blender 5.1.2 构建 `ec6e62d40fa9` 交互实例的 `OBJECT` 模式中，以下 7 个算子的 RNA 可读，`poll()` 均为真。同构建的独立工厂后台进程复核这 7 个入口，`poll()` 也全部通过，进程正常退出。表中仅列与首轮验证有关的参数。实际输入文件、输出路径、上下文和选项组合仍需分别验证。

| 格式与方向 | 本构建入口 | 核对到的部分 RNA 参数 |
|---|---|---|
| FBX 导入 | `wm.fbx_import` | `global_scale`、`use_anim`、`anim_offset` |
| FBX 另一导入入口 | `import_scene.fbx` | `axis_forward`、`axis_up`、`primary_bone_axis`、`secondary_bone_axis` |
| FBX 导出 | `export_scene.fbx` | `use_selection`、`apply_unit_scale`、`axis_forward`、`axis_up`、`bake_anim_step`、`bake_anim_use_all_actions`、`bake_anim_use_nla_strips`、`bake_anim_simplify_factor` |
| glTF 导入 | `import_scene.gltf` | `guess_original_bind_pose` |
| glTF 导出 | `export_scene.gltf` | `export_format`、`export_yup`、`use_selection`、`export_frame_range`、`export_frame_step`、`export_animation_mode` |
| USD 导入 | `wm.usd_import` | `scale`、`set_frame_range`、`import_blendshapes`、`apply_unit_conversion_scale` |
| USD 导出 | `wm.usd_export` | `selected_objects_only`、`export_animation`、`export_shapekeys`、`export_global_forward_selection`、`export_global_up_selection`、`root_prim_path`、`convert_scene_units`、`meters_per_unit` |

- 两个 FBX 导入入口需按各自的参数核对选项与读回值。记录实际调用的入口，跟踪单位、轴向、骨轴和时间偏移。
- glTF 的 `export_animation_mode` 可见 `ACTIONS`、`ACTIVE_ACTIONS`、`BROADCAST`、`NLA_TRACKS`、`SCENE`。第八批读取 `export_format` 的静态枚举为空，据此无法判定 GLB 可用性。分别验收 `.gltf` 及其附属文件、`.glb` 的实际内容和外部依赖。
- USD 要把导出根、轴向和长度单位与复读时的转换选项放在一起核对，并记录导入前后场景的时间范围。后台实查的负轴枚举名已有差异，例如 FBX 导出器使用 `-Z`，USD 导出器使用 `NEGATIVE_Z`。选择轴向时需按各自入口转换并复查实际朝向。

## 截至第八批的源端证据与交换需求

| 项目 | 可复用的验证 | 交换前须补齐 |
|---|---|---|
| 身份与导出范围 | [场景和对象](PHASE_ONE.md)区分场景、视图层、选择、隐藏、共享和库来源 | 把导出根、包含与排除对象、绑定网格及必要依赖列成清单，核对选项会不会带入共享角色或额外动作。`scene.file_id` 只识别路径，另取保存文件的内容指纹。 |
| 几何与材质 | [网格与 UV](PHASE_TWO_REVIEW.md)可对照原始与求值网格、面角、UV、修改器和材质索引 | 指明要传哪一层求值结果。核对三角化、顶点拆分或重排后的位置、面角 UV 与法线对应关系。补齐材质、图片、外部路径及缺失资源记录。 |
| 骨架、蒙皮与形态 | [骨架与绑定](PHASE_THREE_REVIEW.md)覆盖父链、静止基、五种姿势空间、线性权重混合与形态键叠加 | 约定根骨、骨名映射、参考姿势、物体与骨骼变换、长度单位和坐标系。复查绑定姿势、各顶点影响、形态权重和实际变形，记录丢失、补写或裁剪。 |
| 动作与根运动 | [八批动画复核](PHASE_FOUR_REVIEW.md)覆盖槽、条带、非整数帧率、键间姿势、支撑点与恢复。[局部两骨 IK](PHASE_FOUR_SUPPORT_IK.md)另有非零根运动、两个相反弯曲方向及 256 个独立子帧对照 | 分开记录活动动作、槽、NLA 贡献、最终求值与输出时间范围。明确烘焙或简化策略，检查根轨迹、两侧关节朝向、原键和键间的支撑漂移及非目标骨。 |
| 输出与恢复 | [独立运行器](../tools/run_blender_test.py)已对工厂样本验证全新目录、文件清单、指纹和清理 | 为每种格式列出主文件、附属文件及允许目录，拒绝同名覆盖。验证取消、失败、部分输出和源文件未变。清理限本次创建且身份已确认的文件。 |

## 第八批提出的首轮验证顺序

1. **只读清单**　从一个左右不对称、带平移和转动的合成角色开始。明确选区、共享对照、动作槽、根骨、静止姿势、依赖和输出选项。记录 `fps / fps_base`、起止帧、子帧、采样步长及预期时长。先定允许的格式损耗和各项容差，单独列出无法确认的字段。检查前后核对现场，不切帧、不改选、不建资源。
2. **文件与复读**　在独立副本上采集源端求值并向新路径输出。核准清单、指纹及资源可读性，在干净进程中导入，重新定位角色、动作和绑定。跨重开不沿用对象 UID、槽句柄、参考样本或恢复凭据。分别记录场景帧、动作时间、文件采样时间和复读后的秒数。用同一组运动时刻和独立子帧核对原键、根运动、末端漂移与蒙皮，报告最大误差、对象、时刻、样本量和超限数。
3. **接收端**　按[开发计划](../DEVELOPMENT_PLAN.md)将两个接收方向分别验收。对每个方向保存源端、交换文件、导入资产和实际绑定角色四组证据。先用参考姿势与单轴运动确认换轴、手性、单位和时间，再测混合运动及局部修正。接收端未测时只报告已完成的单端结果。返回方向和实时联动另行验证。
