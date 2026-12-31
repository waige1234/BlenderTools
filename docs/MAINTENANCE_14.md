# 第十四轮维护 · 遮挡、材质坐标和跨接缝串色

相机能看到网格的哪部分？图像节点实际使用哪层 UV？相邻的纹素是否来自图集另一侧？在[相机投影](MAINTENANCE_13.md)的基础上，`atlas_projection` 可以一次查询这些问题。工具只读，不切帧、不改材质、不渲染。

## 查看当前画面

在 Blender 的对象模式下，用实际名称替换示例中的网格、遮挡物、UV 层和图像节点。对象和相机都要在当前视图层。图像应已加载。节点填写节点名，组路径从材质根树开始，逐级填写组实例的节点名。

```python
import bpy
import BlenderTools as bt

objects = bpy.context.view_layer.objects
target = objects["Panel"]
request = dict(
    uid=target.session_uid, layer="Atlas", image_size=[128, 128],
    occluder_uids=[objects["A"].session_uid, objects["B"].session_uid],
    texture=dict(slot=0, node="Atlas", path=[]),
    probes=[[32, 64], [64, 64], [90, 85]], timeout=60,
)
reply = bt.atlas_projection(**request)
if not reply["ok"]:
    raise RuntimeError(reply["error"])
view = reply["data"]
print(view["target_pixels"], view["covered_pixels"], view["occluders"])
print(view["texture"]["steps"], view["texture"]["matrix"])
print(view["extension"], view["lod_range"], view["samples"])
```

- 默认只算目标自身。可显式指定最多 32 个不透明遮挡网格，不能重复或包含目标。遮挡物无需 UV。取当前视口求值网格，所有网格共享 10 万个三角形、8,388,608 个画面像素和 67,108,864 次光栅访问的预算。
- `target_pixels` 是目标经过自遮挡后、其他对象遮挡前的像素中心数。指定材质槽时只统计该槽，其他槽仍写入深度。`covered_pixels` 是最终可见数，`coverage` 以完整画面为分母。`occluded_pixels` 按最近遮挡网格分给 `occluders`。同深度保留先扫描者，先扫描目标，再按传入顺序扫描遮挡物。
- 遮挡探针返回 `hit=False` 和 `occluder_uid`。未覆盖像素没有遮挡者。目标全被挡住时层级和距离范围为空。像素坐标从左下角开始，最多 32 个探针。
- 不传 `texture` 时读取网格 UV，默认 `EXTEND`，可以指定 `extension`。传入后按材质槽与实例路径追踪到原始 UV，寻址方式跟随节点。显式指定与节点冲突的方式会被拒绝。先用 `material_slots`、`shader_instances` 和 `shader_sockets` 核对归属。槽从 0 起算。

### 识别纹理坐标来源

`texture.steps` 从 UV 来源列到图像节点。`texture.matrix` 为两行三列，乘以列向量 (u,v,1) 得到纹理坐标。多次 Mapping 之间保留 Z，最后投影到 XY。材质和图像的 UID 从原始数据块核准。组内同名图像节点可用 `path=["Mapped"]` 等实例路径区分。`cycles_connection` 只说明结构上的可达性，无法判断混合分支实际贡献。

支持已加载 FILE 或 GENERATED 单张平面图像、UV Map、Texture Coordinate 的 UV、图像默认活动渲染 UV、向量转接和静态 POINT Mapping。组路径最多 32 层，反向追踪最多 256 个插口。坐标链涉及带动作、驱动或 NLA 的数据块、变换参数接线、非 UV 输入、静音、歧义或错误层名时拒绝。此版本不推断 UDIM、程序纹理或任意向量运算。

先变换 UV，再计算连续导数 `dx`、`dy` 和 LOD。探针的 `uv` 可小于 0 或大于 1，`addressed_uv` 是寻址后的中心。取小数部分后再求导会在周期接缝引入虚假跳变。`trilinear_review` 延续上轮的钳制域参照，无法复现重复边界。可见区域的跨边界误差请使用下节的 `maps`。

## 在可见区域检查 AO 和法线

使用真实烘焙的 RGB8 PNG 和同次产生的覆盖回执。示例使用[连续 LOD 样例](MAINTENANCE_12.md)输出的 128² 图像。每张图的回执为对应的 profile 字典。允许单独传入 `ao` 或 `normal`。两张图同时传入时必须有相同的尺寸、核心覆盖、归属标签和扩边宽度。

```python
import json
from pathlib import Path

source = Path("lod-evidence/atlas_lod/result").resolve()
maps = {}
for name in ("ao", "normal"):
    profile = json.loads((source / (name + "_4.profile.json")).read_text("utf8"))
    maps[name] = dict(path=str(source / (name + "_4.png")), profile=profile)

reply = bt.atlas_projection(**request, maps=maps, tolerance=8, normal_tolerance_degrees=5)
if not reply["ok"]:
    raise RuntimeError(reply["error"])
check = reply["data"]["bleed"]
print(check["status"], check["checked_pixels"], check["failed_pixels"])
print(check["foreign_pixels"], check["seam_foreign_pixels"])
print(check["peaks"], check["seam_peaks"])
```

指定的节点决定坐标和寻址。传入的 PNG 是按该采样条件评估的图集，允许用同一坐标链比较候选贴图。调用方需核对 UV 布局和语义。工具核对回执、图像和核心摘要及扩边内容，不会把候选图绑定到材质上。摘要不符时返回 `ATLAS_CHANGED`。有可信的 `island_profile` 时按岛统计，普通 profile 只分成员。

每个可见像素按估算层级取相邻两级，用线性 BOX 缩小，在每一级对四个纹素分别寻址并双线性插值，再混合层级。只支持可精确减半的层级。使用 `maps` 时要求 `anisotropy=1`，指定图像节点时还要求 Linear 插值。其他过滤倍率可以查询估计层级，实际多抽头效果由独立显卡样例检验。

| 方式 | 抽头跨边界时的行为 |
|---|---|
| REPEAT | 周期重复，可从对边取色 |
| MIRROR | 奇数块镜像，边缘纹素在镜像两侧出现 |
| EXTEND | 钳制到边缘纹素 |
| CLIP | 域外贡献透明黑，域外中心单独计数 |

- `checked_pixels` 只含中心落在核心的可见像素。非核心、域外中心分别看 `non_core_pixels` 和 `clipped_pixels`。三项之和等于可见数。
- `foreign_pixels` 表示混入其他归属的像素数，其中 `seam_foreign_pixels` 要求有其他归属的抽头跨越重复边界。`background_pixels` 包括空白或透明黑贡献。同一像素可能同时受多项影响。
- 隔离参照只累计自身归属的贡献，过滤后除以自身权重。AO 比较线性红通道码值，法线按 RGB 解包 XYZ，再比较方向角。方向退化计作无效并判失败。默认容限分别为 0 和 1°。两个图的通道约定应与接收端一致。
- `peaks` 是全体受检点各自的峰值，`seam_peaks` 是含跨周期外来贡献的像素子集上的总误差峰值，可能同时含内部混色和空白影响。最坏点给出像素、变换后 UV、核心纹素、归属、层级、实际值与隔离参照。要判断特定位置请传探针。
- `ok=True` 表示查询执行完成。资产判定单看 `bleed.status`。超限或无效为 `FAIL`，全遮挡或没有核心样本为 `NO_SAMPLES`。只有实际受检且满足容限才为 `PASS`。未传图集时 `bleed` 为空。

## 实机观察

Blender 5.1.2 工厂后台，128² 画面，Cycles CPU 64 次采样，窄高斯核，Raw 输出。用红绿渐变编码 UV，蓝色区分目标。12 组渲染共 360 个探针，命中 222 个。未遮挡与仅有后方挡板的图逐像素相同。遮挡物 A、B 各自挡住 2,560 和 1,024 个像素，重叠的 256 个归较近的 B。

| 遮挡 | 可见 | A | B | 后方 |
|---|---:|---:|---:|---:|
| 无 | 4096 | 0 | 0 | 0 |
| 仅 A | 1536 | 2560 | 0 | 0 |
| 仅 B | 3072 | 0 | 1024 | 0 |
| A、B 和后方 | 768 | 2304 | 1024 | 0 |
| 仅后方 | 4096 | 0 | 0 | 0 |

非等比缩放 (1.25, 0.75)、旋转 30°、平移 (0.125, −0.25) 后，估算层级为 1.3219，显卡实测为 1.3711–1.3789。U 放大 8 倍后，1× 的估算与实测均为第 4 层。平移一个完整周期后，重复模式的显卡采样一致。Cycles 普通区域相对单点线性参照的最大偏差为 0.717 个 RGB8 码值，靠近周期边界时可到 3.534 个码值。中心值不能覆盖全部子像素贡献。

### 开启实际深度测试与隐式过滤

在 RTX 4080、OpenGL 4.5、驱动 610.88 上测试 16 组画面，每组 1×、4×、16×。用双成员图集在相同的 40 个核心点对照首列接缝。下表为未压缩浮点相对隔离参照的最大绝对误差，AO 和明暗按 255 倍线性值计。

| 寻址与过滤 | AO | 法线偏差 | 明暗 |
|---|---:|---:|---:|
| REPEAT 1× | 13.911 | 10.879° | 35.799 |
| REPEAT 4× | 13.332 | 11.851° | 34.084 |
| REPEAT 16× | 13.221 | 12.145° | 34.171 |
| EXTEND 或 MIRROR 1× | 0 | 0° | 0 |
| CLIP 1× | 59.766 | 32.172° | 126.732 |

重复模式的 40 个点都混入对侧成员，权重均为 23.4375%。CLIP 的该部分贡献来自透明黑，不能算作其他成员串色。CLIP 只在此 OpenGL 样例和查询模型中验证。改变寻址也会改变纹理图案和有效核心范围，请在相同位置比较。

整幅粗层重复画面包含更多位置。1× 过滤、AO 容限 8、角度容限 5° 下，遮挡改变了超限像素数，但剩余像素仍有严重混色。

| 遮挡 | 可见核心 | 混入其他成员 | 含跨周期贡献 | 超限 |
|---|---:|---:|---:|---:|
| 无 | 3136 | 896 | 464 | 744 |
| 仅 A | 1176 | 336 | 174 | 279 |
| A、B 和后方 | 504 | 144 | 78 | 183 |

16 档 1× 共 24,343 个核心点。模型与显卡的受检数和混入其他成员的像素数逐档一致。重复模式下，AO 误差读数最大差约 0.050，法线误差读数最大差约 0.030°。透明黑边样例分别为 0.250 和 0.231° 以内。这里比较的是两种测量的差值，资产本身的误差可能大得多。

### 开销与恢复

在同一后台进程内，各配置重复三次。使用本地 NTFS 上同一批 128² PNG。无遮挡的旋转样例，仅投影的中位数为 5.42 ms，加两张图集复核为 138.25 ms。组合遮挡时分别为 5.51 和 51.89 ms。全遮挡仍需读图核对摘要。读取其他卷时曾出现数百毫秒的额外波动。两次 48 组显卡绘制查询合计分别约 0.39 和 0.44 ms，含颜色附件回读约 43 和 32 ms，另有深度回读及统计开销。

两轮 GPU 对照图、浮点样本和压缩块摘要一致。核对了渲染前后场景、网格、UV、材质、图像、相机与选区，复查了超时、源图错配、重复遮挡对象、无效节点、嵌套组、未用材质槽和动态映射拒绝。工具按显式列表做双面几何遮挡，不推断透明、置换、实例、视口与渲染专用几何差异。硬件结果限于该设备、着色器和图集。

[复测步骤](../tests/README.md) · [成图复核](../tools/review_atlas_visibility.py) · [显卡样例](../tools/probe_visibility_gpu.py)
