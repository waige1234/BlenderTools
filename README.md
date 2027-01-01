# BlenderTools

**在交付 Blender 资产前，查清模型有多重、哪些对象共享数据、修改器和动画实际改变了什么。** BlenderTools 把这些常用检查和部分可恢复的编辑操作做成了 Python 函数，供美术、技术美术、流水线开发者和 AI 助手调用。

[下载完整 ZIP](https://github.com/waige1234/BlenderTools/archive/refs/heads/main.zip) · [English](docs/README_EN.md) · [中文 API 手册](BlenderTools/README.md) · [工作流与恢复](docs/MAINTENANCE_01.md) · [提交问题](https://github.com/waige1234/BlenderTools/issues)

**已实测** Windows 上的 Blender 5.1.2，离线帮助用 Python 3.12.3 验证。仓库提供 Python 源码库，无需安装第三方运行包、启动服务或配置 AI 密钥。解压后直接加载，Blender 的插件列表里不会多出一个面板。

## 它能帮你做什么

假设一个角色的面数在导出后翻了几倍。先比较原始网格和修改器求值后的三角数，再查谁共享了这份网格。这样可以判断是源模型本身过重、修改器增加了几何量，还是多个对象引用了同一份数据。整个排查过程可以只读完成。

| 你想回答的问题 | 从这些入口开始 |
|---|---|
| 这个场景有哪些网格？哪些数据被复用？ | [场景、分页对象与共享网格](docs/PHASE_ONE.md) · `scene`、`objects`、`mesh` |
| 模型有没有重复点、非流形边、跨块 UV？ | [拓扑](docs/PHASE_TWO.md)与 [UV 岛](docs/PHASE_TWO_UV.md) · `topology`、`uv_islands`、`plan_weld` |
| 怎样保留锐边、避免 UV 岛误叠、从高模烘焙到低模？ | [选边倒角](docs/EDGE_BEVEL.md) · [UV 重叠检查](docs/UV_OVERLAPS.md) · [切线法线与 AO 烘焙](docs/BAKE_PROJECTION.md) |
| 怎样用设备实测的纹素权重复核倾斜表面的漏检？ | [局部方向与临界复核](docs/MAINTENANCE_30.md) |
| 连续变焦时，怎样预测旋转贴图的 AF 采样？ | [方向足迹与独立运动验证](docs/MAINTENANCE_29.md) |
| 快速移动时法线误差接近阈值，如何验证接收设备？ | [定点权重、旋转变焦与过滤适用范围](docs/MAINTENANCE_28.md) |
| 首帧没有历史，同一相机突然移动时怎么判断？ | [设备标定、跳切检测和临界复核](docs/MAINTENANCE_27.md) |
| 透明度在动，切换相机后还能沿用上帧选层吗？ | [动画强度、镜头保护与透射率](docs/MAINTENANCE_26.md) · 同时保留原始角度 |
| 两张遮罩和前后表面重叠，能否预测下一帧的串色？ | [双遮罩、自遮挡与历史选层](docs/MAINTENANCE_25.md) · 区分冷启动和上一帧预测 |
| 凹形轮廓隔着两层透明物，设备会采哪一层？ | [多层透射与硬件选层](docs/MAINTENANCE_24.md) · 对照导数、过滤层级和实际漏报 |
| 目标也倾斜时，轮廓和细缝会漏掉多少？ | [透视目标与接收端采样分布](docs/MAINTENANCE_23.md) · 对照面积、命中位置和设备报警 |
| 斜着看网片时，法线报警可靠吗？ | [透视面积与接收端风险分级](docs/MAINTENANCE_22.md) · 比较原始报警、优先项和待复核项 |
| 移动相机时网片忽明忽暗？ | [按可见面积检查透光变化](docs/MAINTENANCE_21.md) · 分开看帧间误差、临界像素与图集风险 |
| 斜缝和交叉网孔在缩小时忽明忽暗？ | [周期图案与分层采样](docs/MAINTENANCE_20.md) · 按同一预算对照漏检、误报与查询开销 |
| 远处细线和窄孔会漏掉吗？ | [亚像素细面和局部加密](docs/MAINTENANCE_19.md) · 用有限子点预算检查轮廓，独立错位复核未入选区域 |
| 两层网孔重合时透光多少，斜面上哪些位置还会串色？ | [联合遮罩、几何轮廓和透视选层](docs/MAINTENANCE_18.md) · 在共同子点比较遮挡和透光，按屏幕近邻复核图集风险 |
| 斜向遮罩的裁切边缘还透多少光，怎样减少选层误报？ | [各向异性遮罩、覆盖率和自适应复核](docs/MAINTENANCE_17.md) · 对比像素中心和多点裁切，按同设备探针校准图集层级 |
| 远处的遮罩会漏掉多少串色，换设备选层后有多大差异？ | [遮罩缩小过滤、透明混合与设备对照](docs/MAINTENANCE_16.md) · 按可见贡献检查 AO 和法线，对齐同一批屏幕探针，统计漏检与误报 |
| 透过栅栏看动画贴图，哪些实例和子帧有串色风险？ | [透明裁切、实例和动态坐标](docs/MAINTENANCE_15.md) · 按遮罩和实例深度筛选可见像素，对照当前帧自动选层与额外风险点 |
| 遮住一部分网格后，画面里还有多少接缝串色？ | [遮挡与材质坐标检查](docs/MAINTENANCE_14.md) · 追踪图像节点使用的 UV 和变换，按实际可见区域核对重复寻址下的 AO 与法线误差 |
| 相机拉远后，会读到哪些纹理层？ | [按相机估算 LOD](docs/MAINTENANCE_13.md) · 从求值网格读取屏幕覆盖和 UV 导数，对照实际各向异性过滤、AO、法线和块压缩误差 |
| 缩小贴图时，两个层级都合格，中间也安全吗？ | [连续 LOD 检查与跨层排布](docs/MAINTENANCE_12.md) · 同时检查 UV 位置与缩小层级，定位区间内部的 AO 和法线峰值 |
| AO 要少串色，法线要保持方向，怎样多留有效面积？ | [按色差与角度联合排布](docs/MAINTENANCE_11.md) · 连续位置找方向峰值，区分过滤和绿色通道约定，按两项容限筛选 |
| 渐变、棋盘和其他非恒色纹理怎样比较排布？ | [非恒色局部误差与自动选优](docs/MAINTENANCE_10.md) · 在所有贴图都符合容限的布局中选有效面积最大的一个 |
| 允许少量串色，能多留多少贴图面积？ | [按误差预算选间距](docs/MAINTENANCE_09.md) · 用实际 UV 三角形复核连续位置和最小扩边 |
| 远处会采到相邻岛吗？AO 要烘焙多少次？ | [按目标层级计算间距、比较 AO 预算与法线绿通道](docs/MAINTENANCE_08.md) · 支持新排布和已有图集 |
| 同一件模型的不同 UV 岛会串色吗？法线偏了多少度？ | [逐岛归属](docs/ATLAS_ISLANDS.md)和[三线性、sRGB 与法线方向复核](docs/MAINTENANCE_07.md) · 对照实际图集的过滤结果 |
| 原图正常，缩小后边缘为什么发黑或染上邻近颜色？ | [斜边间距、MipMap 采样和 2048² 图集](docs/MAINTENANCE_06.md) · 用 `atlas_mipmaps` 区分背景渗入和跨对象串色 |
| 烘焙后模型边缘出现串色怎么办？ | [检查岛内折叠、像素间距与实际边缘颜色](docs/MAINTENANCE_05.md) · 按分辨率留白，核对 PNG 中每个扩展像素的来源 |
| 两个模型怎么共用一张贴图？ | [排布、烘焙和恢复](docs/MAINTENANCE_04.md) · 指定倒角位置，保护固定岛和有意重叠，检查每个对象实际写入的像素 |
| 修改器改变了几何，如何检查同一图集并烘焙？ | [已有栈的倒角、跨对象 UV 和求值烘焙](docs/MAINTENANCE_03.md) · 按原始边插到栈首，检查阵列后的图集，复读最终像素 |
| 导出对象超预算了吗？修改器有没有引入短边？ | [交付网格复核](docs/MAINTENANCE_02.md) · `delivery_check` 对照原始与求值网格，核对导出复读后的三角数 |
| 角色有没有未绑定顶点？权重和、骨骼影响数是否超标？ | [角色检查](docs/PHASE_NINE_RIG_CHECK.md) · `rig_check`、`bindings`、`plan_weight_edit` |
| 动作绑定到了谁？NLA 重映射后实际姿势怎样？ | [动画检查](docs/PHASE_NINE_ANIMATION_CHECK.md) · `animation`、`nla_time`、`pose_bones` |
| 导出前如何检查单位、坐标轴、采样和依赖？ | [交换验证](docs/PHASE_FIVE_REVIEW.md) · `plan_export`、`plan_animation_export`，覆盖 FBX、glTF、GLB、USD |
| 如何找缺失贴图、检查几何节点、预检渲染或缓存？ | [节点](docs/PHASE_SIX_REVIEW.md) · [渲染](docs/PHASE_SEVEN_REVIEW.md) · [模拟缓存](docs/PHASE_EIGHT_REVIEW.md) |

## 为什么选它

| 已有做法 | BlenderTools 在什么地方更省事 |
|---|---|
| 每次用 `bpy` 写一段脚本 | 同一个 `mesh` 入口能区分原始网格、编辑模式 BMesh 和求值结果。可按对象 UID 定位、按字段返回，脚本只处理需要的数字。自定义底层操作仍可直接用 `bpy`。 |
| 通过 [MCP for Blender](https://github.com/ahujasid/mcp-for-blender) 等工具让助手操作 Blender | 连接工具负责把请求送进 Blender。这里提供可复用的领域检查、结构化错误和批量查询，也能脱离 MCP 运行。团队成员和助手可复用同一套检查规则。 |
| 用 [Blender Asset Validator](https://github.com/HugoMontanes/Blender_Asset_Validator) 做 FBX 导出前的规则检查 | 如果还要追踪蒙皮权重、动作槽、NLA 时间映射，或对照四种交换格式，可以在同一套 Python 接口里串联这些检查。 |
| 用通用脚本批量修改或导出 | 37 个只读预检说明影响范围，其中 30 个标出执行与恢复入口，7 个只出报告。能在副本上对照修改前后的求值、检查外部冲突，再决定是否保留结果。 |

**一次实际测量** · 对同一场景、对象列表和网格分别发 3 次 MCP 请求，快捷调用中位耗时 758.5 ms。合成 1 次 `batch` 后为 254 ms，回包从 2,015 增至 2,521 字节，包含逐项状态。已经合并为一次请求的手写脚本约为 256 ms。收益主要来自减少往返。详见[实验条件与完整结果](docs/PHASE_TEN_DELIVERY.md#交互往返)。

## 下载

1. 点击[下载 ZIP](https://github.com/waige1234/BlenderTools/archive/refs/heads/main.zip)，或点本页的 **Code → Download ZIP**，解压到你信任的目录。
2. 打开能同时看到 `README.md`、`tools` 和内层 `BlenderTools` 的文件夹。这就是下文的**仓库根目录**。加载时请选择这一层，不要再进入同名子目录。
3. 经常更新的用户可以改用 Git，之后在仓库根目录用 `git pull --ff-only` 更新。更新后在新的 Blender 进程里加载。

```sh
git clone https://github.com/waige1234/BlenderTools.git
cd BlenderTools
```

## 第一次运行

### 方法一 · 不打开作品，先跑示例

在仓库根目录打开 PowerShell。将第一行改为本机的 Blender 可执行文件位置。已把 Blender 加入 PATH 时可直接用 `$blender = "blender"`。

```powershell
$blender = "$env:ProgramFiles\Blender Foundation\Blender 5.1\blender.exe"
& $blender --background --factory-startup --disable-autoexec --offline-mode --python-exit-code 1 --python tools/quickstart.py
```

此命令启动独立后台进程，[示例脚本](tools/quickstart.py)只读取工厂场景，不保存文件。找到以 `BlenderTools` 开头的输出。默认立方体应有以下读数。

| 数据来源 | 顶点 | 多边形 | 三角形 | 与其他对象共享 |
|---|---:|---:|---:|---|
| 原始网格 `ORIGINAL` | 8 | 6 | 12 | 否 |
| 求值网格 `EVALUATED` | 8 | 6 | 12 | 否 |

### 方法二 · 在 Blender 中检查自己的场景

打开文件副本，在**对象模式**下进入 **Scripting → Text Editor → New**。将下面的 `root` 改为解压后的仓库根目录，粘贴代码并点击 **Run Script**。Windows 可通过 **Window → Toggle System Console** 看打印结果。无需安装插件或修改启动文件。

```python
from pathlib import Path
import sys

root = Path.home() / "Downloads" / "BlenderTools-main"
entry = root / "BlenderTools" / "__init__.py"
if not entry.is_file():
    raise FileNotFoundError(entry)
sys.path.insert(0, str(root))
try:
    import BlenderTools as bt
finally:
    sys.path.pop(0)
if not entry.samefile(bt.__file__):
    raise RuntimeError("已加载另一份 BlenderTools，请在新会话重试")

print(bt.scene(fields=["scene", "mode", "frame"]))
print(bt.objects(type="MESH", limit=5, fields=["name", "uid", "data_uid"]))
```

选中一个网格作为活动对象，把以下代码追加到上面的脚本末尾再运行。返回结果中的 `triangles` 可用来比较修改器生效前后的三角数，`shared` 反映原始网格是否共享。

```python
result = bt.batch([
    {"tool": "mesh", "args": {"source": source, "fields": ["source", "triangles", "shared"]}}
    for source in ("ORIGINAL", "EVALUATED")
])
print(result)
```

### 方法三 · 先在普通 Python 查工具

在仓库根目录运行。第一条列出与网格相关的入口，第二条查看预检的签名、限制、示例和恢复路径。

```sh
python -B -X utf8 -m BlenderTools catalog mesh
python -B -X utf8 -m BlenderTools help plan_weld
```

普通 Python 中可用 `bt.catalog()` 和 `bt.help("工具名")` 浏览 137 个入口。场景查询需要 Blender 主线程。出现 `NO_HOST` 时改用方法一或二。出现 `ModuleNotFoundError` 时检查 `root` 下是否确实存在 `BlenderTools/__init__.py`。

## 从检查到修改

以焊接重复点为例。在方法二的脚本末尾加入以下代码，先查看活动网格的预检结果。此例不会执行焊接。

```python
active = bt.scene(fields=["active"])
if active["ok"] and active["data"]["active"]:
    uid = active["data"]["active"]["uid"]
    plan = bt.plan_weld(uid=uid, epsilon=1e-6)
    if plan["ok"]:
        data = plan["data"]
        print(data["status"], data["blockers"], data["conflicts"])
    else:
        print(plan["error"])
```

- **先看调用是否成功，再看业务结果。** 默认立方体一般返回 `NO_CHANGE`。即使 `ok=True`，仍可能有阻止项。质量检查的 `FAIL` 表示资产未达标。
- **预检和执行分开。** 只有确认目标、影响范围及 `ready=True` 后，才考虑将本次完整的 `data` 交给 `model`。默认试写后恢复也可能标脏文件。先备份，只在获准的副本上测试。
- **保留修改时保存凭据。** 例如 `bt.model(plan=data, keep=True)` 成功后的 `data.recovery` 用作 `bt.restore_model(token=...)` 的参数。不同工具可能需要文件回执或其他令牌。按[工作流清单](docs/MAINTENANCE_01.md)在原进程和模块中处理。冲突或超时后先复查，避免重复写入。

## 适用范围与反馈

- 已验证的对象类型、模式与限制见[调用手册](BlenderTools/README.md)。其他 Blender 构建、操作系统和项目资产需要单独验证。交换预检不保证跨软件无损，也不包含外部 DCC、引擎或其插件。
- 查看[项目验收](docs/PROJECT_ACCEPTANCE.md)、[首轮维护](docs/MAINTENANCE_01.md)、[第二轮维护](docs/MAINTENANCE_02.md)、[第三轮维护](docs/MAINTENANCE_03.md)、[第四轮维护](docs/MAINTENANCE_04.md)、[第五轮维护](docs/MAINTENANCE_05.md)、[第六轮维护](docs/MAINTENANCE_06.md)、[第七轮维护](docs/MAINTENANCE_07.md)、[第八轮维护](docs/MAINTENANCE_08.md)、[第九轮维护](docs/MAINTENANCE_09.md)、[第十轮维护](docs/MAINTENANCE_10.md)、[第十一轮维护](docs/MAINTENANCE_11.md)、[第十二轮维护](docs/MAINTENANCE_12.md)、[第十三轮维护](docs/MAINTENANCE_13.md)、[第十四轮维护](docs/MAINTENANCE_14.md)、[第十五轮维护](docs/MAINTENANCE_15.md)、[第十六轮维护](docs/MAINTENANCE_16.md)、[第十七轮维护](docs/MAINTENANCE_17.md)、[第十八轮维护](docs/MAINTENANCE_18.md)、[第十九轮维护](docs/MAINTENANCE_19.md)、[第二十轮维护](docs/MAINTENANCE_20.md)、[第二十一轮维护](docs/MAINTENANCE_21.md)、[第二十二轮维护](docs/MAINTENANCE_22.md)、[第二十三轮维护](docs/MAINTENANCE_23.md)、[第二十四轮维护](docs/MAINTENANCE_24.md)、[第二十五轮维护](docs/MAINTENANCE_25.md)、[第二十六轮维护](docs/MAINTENANCE_26.md)、[第二十七轮维护](docs/MAINTENANCE_27.md)、[第二十八轮维护](docs/MAINTENANCE_28.md)、[第二十九轮维护](docs/MAINTENANCE_29.md)、[第三十轮维护](docs/MAINTENANCE_30.md)和[复测步骤](tests/README.md)。历史文档中的版本、许可及发布状态记录的是当时的环境，以当前首页和许可证为准。
- [报告问题](https://github.com/waige1234/BlenderTools/issues)时请附 Blender 版本、操作系统、模式、最小复现代码、预期和实际结果。先去掉作品、真实路径和敏感信息。

## 许可

BlenderTools 采用 **[GNU GPL v3.0 或任何后续版本](LICENSE)**（`GPL-3.0-or-later`）。这是独立社区项目，与 Blender Foundation 无隶属关系。
