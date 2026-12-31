# 多对象共用图集烘焙

用 `plan_bake_execution(object_uids=[...])` 检查 2 至 16 个低模共写一张新图的条件。通过后，将完整计划给 `bake`。每个低模在独立临时场景烘焙。全部成功并核对实际像素归属后，才会交付一个 RGB8 PNG。原图只提供尺寸和归属，不继承它的像素，也不写回原图。

## 准备图集

1. 在独立、未保存的 Blender 后台副本中设置 CPU Cycles、图像纹理、内部烘焙、RGB8 PNG 和对象模式。按当前会话的 `session_uid` 列出全部低模。第一项是活动对象，只选第一项或选中清单内全部低模。高模不加入原选区。
2. 低模的所有已使用材质槽都要指定同一个已加载的图像数据块。把根层图像纹理节点设成活动选中节点，断开它与着色链的连接。多对象图集按低模分别核算图像依赖，同一低模内按图像身份去重。每件最多 4,194,304 个像素（16,777,216 个 RGBA 浮点分量）。不接受空闲槽、嵌套组或 UDIM。
3. 给每个低模准备同名的 UV 层。非有限、退化、超出 `[0, 1] × [0, 1]` 的 UV 均会阻断。检查每个对象内的单岛折叠、岛间及跨对象覆盖。选 `EVALUATED` 时依据求值后的 UV 检查重叠和边距。
4. 选择下表中的通道。输出目录应是已存在的独立本地目录。每次指定单个尚未占用的新 PNG 文件名。

| 通道 | 输入与限制 |
| --- | --- |
| `NORMAL` | 切线空间法线，+X、+Y、+Z。所有低模共用同一份高模清单。 |
| `AO` | 在共用高模上取几何遮蔽。每个临时场景只放当前低模和清单中的高模。 |
| `EMIT` | 原始静态低模自身的常量发光。用未接入其他节点的 Emission 颜色和强度，直接接到材质输出的表面输入。省略高模、射线和求值参数。 |

投射沿用[高低模烘焙](BAKE_PROJECTION.md)的几何、射线与修改器限制。共用高模清单时，每个低模都可能命中任意一个高模。预检不能保证射线命中正确部件，需核对实际的贴图。

## 尺寸和开销

多对象图集的目标图像可以达到 2048 × 2048 像素。达到这个上限时，单个低模的材质树不能再依赖其他已加载图像。单对象 `object_uid` 和只读 `plan_bake` 的预算仍为 4,194,304 个浮点分量，约为一张 1024 × 1024 RGBA 图像。

一张 2048 × 2048 图集的 RGBA 浮点缓冲区占 64 MiB。实际峰值还包含原图、各对象的临时图、高模副本和渲染器数据。先用少量对象测量开销，按工作负载增大预检与执行的 `timeout`。下面的大图实测采用 900 秒上限。超时无法抢占正在执行的原生烘焙。

## 调用示例

以下低模和高模 UID 均从当前会话获取。`folder` 为现有输出目录。示例射线距离以 Blender 单位计，按实际模型间距调整。

```python
import BlenderTools as bt

reply = bt.plan_bake_execution(
    object_uids=[left_uid, right_uid], source_uids=[high_uid],
    geometry_source="EVALUATED", bake_type="NORMAL", uv_layer="Atlas", margin_px=2,
    cage_extrusion=0.5, max_ray_distance=1.0,
    output_dir=str(folder), filenames=["atlas_normal.png"], timeout=120,
)
if not reply["ok"]:
    raise RuntimeError(reply["error"])
plan = reply["data"]
print(plan["ready"], plan["blockers"])
atlas = plan["report"]["atlas"]
for item in atlas["members"]:
    print(item["uid"], item["uv"], item["image_uids"], item["blockers"])
print(atlas["cross_uv"], atlas["margin_check"])
```

先核对成员、UV、图像身份和输出路径。在原会话中执行已确认的计划。

```python
if plan["ready"]:
    result = bt.bake(plan=plan, timeout=180)
    if result["ok"]:
        data = result["data"]
        print(data["atlas"]["members"], data["delivered"], data["restored"])
        if "edge_check" in data["atlas"]:
            print(data["atlas"]["edge_check"]["checked_pixels"])
    else:
        print(result["error"])
```

## 岛内折叠与像素边距

`margin_px` 接受 0 至 64 的整数。默认 0，保持原来的像素覆盖范围。只有多对象图集支持正边距。无论是否扩边，`members[i].self_overlap` 都检查同岛不同面和单面内的三角形折叠。只有检查完整且没有正面积重叠时才能烘焙。使用 `uv_self_overlaps` 可单独读回见证面。

正边距分三步核对。

1. **预检**。查看 `report.atlas.margin_check`。按实际图像宽高换算像素距离。若边距为 p，每个岛到图像边界至少留 p 像素，任意两个岛至少间隔 2p 像素。同一对象内的不同岛也受限。包围盒间距不超过 2p 时，按[实际轮廓的八邻域间距](UV_PACK.md)复核。轮廓无法确认时阻断烘焙。
2. **按实际覆盖扩边**。原生烘焙的 `margin` 保持 0。先记录每件的实际覆盖像素，再从这些像素向八个邻接方向扩展。每个新增像素直接复制原始样本，原有样本保持不变。若覆盖区离边界过近或两个对象争用同一边距像素，则中止。查看 `data.atlas.padding` 中的 `padded_pixels`、各成员的填充数和扩边后仍未覆盖的 `remaining`。
3. **交付前复读**。在已保存的 RGB8 PNG 上，逐个比较边距像素与对应的原始样本。核对复读数与实际填充数、暂存文件身份和内容。检查失败时不交付，也不发续交凭据。保留 `data.atlas.edge_check.profile`，可在其他时间复查同一张图。

```python
from pathlib import Path

atlas_path = Path(data["directory"]) / data["delivered"][0]
details = data["atlas"]
profile = details["edge_check"]["profile"] if "edge_check" in details else details["profile"]
review = bt.atlas_edges(path=str(atlas_path), profile=profile, timeout=120)
if review["ok"]:
    print(review["data"]["status"], review["data"]["contaminated_pixels"])
else:
    print(review["error"])
```

零边距图集也会在交付前复读，返回 `data.atlas.profile`。这时 `atlas_edges` 仅核对核心覆盖区和文件摘要，边距检查数为零。正边距图集沿用 `data.atlas.edge_check.profile`。只使用可信烘焙回执中的完整 `profile`。它记录覆盖归属和内容摘要。边距符合原始像素并不保证高模射线命中或下游压缩、缩小、滤波后的采样质量。

## 像素归属

每件只清零自己的新临时图。Blender 的法线烘焙使用默认清底时，未覆盖区也可能不透明，因此图集明确传入 `use_clear=False`。使用独立临时图的 Alpha 通道记录实际覆盖，不用 RGB 是否为黑色、是否为默认法线来猜测。输出采用 Non-Color、Raw，无抖动。扩边后仍未覆盖的像素填黑，法线图则填默认切线法线。

`data.atlas.members` 按清单顺序报告 UID 和覆盖像素数，`uncovered` 报告扩边前整张图未覆盖数。任一对象零覆盖、同一像素有多个对象写入或透明度无法唯一判定，均中止合并。这个统计只表示烘焙写入，不等同于高模命中率。

## 冲突与恢复

- 同岛、不同岛、不同对象之间只要存在正面积重叠就阻断。检查未完成也不能写入。即使只读查询使用了允许列表，烘焙仍要求唯一写者。不将有意共享区域留给最后处理的对象覆盖。请在独立副本中分开 UV，或仅让一个代表对象参与写入。只剩一个低模时改用 `object_uid`。
- `report.atlas.island_self_overlap_checked` 反映是否已对全部成员完成岛内检查。若其他条件提前阻断，检查可能尚未进行。输出中的未覆盖区也不能证明模型是否漏投。实际贴图还需核对边缘、间隔和切线方向。
- 旧计划、改动后的原始图像、修改器或 UV 应重新预检。若返回 `RESTORE_CONFLICT`，先确认并解除外部冲突，再用 `error.details.recovery` 对应的凭据调用 `bt.restore_bake(token=...)`。这只清理临时场景。仅在返回 `resume` 时，才可用 `bt.resume_bake(token=...)` 续交已经暂存的图像。凭据限原进程和模块实例。
- 若通过 RNA 手动解除 UV 冲突，按对象、层和面角序号重新获取当前元素。不要跨依赖图求值保留旧 UV 引用。确认改回正确的坐标后，调用该网格的 `update()` 和当前视图层的 `update()`，复核原始与求值 UV，再尝试恢复。
- 后台操作符不能被超时抢占。超时后先核对错误详情和文件，不要立即重发。多个临时场景会分别保存高模副本，预留内存并按需要缩小清单。

## 实机复核

### 大图开销与恢复

在仓库根目录运行以下命令，将末尾参数换成专用空目录。脚本留下四张 PNG、对应的 `profile*.json` 和 `receipt.json`。

```text
blender --background --factory-startup --disable-autoexec --offline-mode --threads 2 --python-exit-code 1 --python tests/blender_atlas_large.py -- <empty-directory>
```

Blender 5.1.2，CPU Cycles，两个共享原图的低模，常量发光，1 次采样。下表是一次连续运行的读数。执行时间覆盖 `bt.bake` 的再次核查、原生烘焙、合并、交付前复读和恢复。峰值为该进程从启动到本行执行结束的最大驻留内存。系统负载和文件读写会影响耗时。

| 尺寸 | 边距 | 扩边像素 | 预检秒数 | 执行秒数 | 执行 CPU 秒数 | 进程峰值 MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 512 × 512 | 0 | 0 | 0.63 | 5.25 | 0.64 | 224 |
| 512 × 512 | 8 | 23,264 | 3.02 | 15.78 | 0.67 | 227 |
| 1024 × 1024 | 8 | 47,840 | 1.07 | 37.13 | 3.02 | 410 |
| 2048 × 2048 | 8 | 96,992 | 3.18 | 40.51 | 11.48 | 1,063 |

交付后重新加载四张 PNG，全部像素与按矩形位置生成的预期图一致。红绿区原先相隔 18 列，向两侧各扩 8 像素后仍隔 2 列黑色。2048 × 2048 样例另在预检后改变原图最后一个像素，执行返回 `STALE_PLAN` 且未交付。解除冲突后成功，原图、对象、材质、选择、数据块身份和引用数均与基线一致。

### 零边距基线

在仓库根目录运行，末尾参数替换为已建立的专用空目录。

```text
blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/blender_atlas_bake.py -- <empty-directory>
```

Blender 5.1.2，CPU Cycles，32 次采样。两件低模共享同一张已有图。发光使用原始网格，法线与 AO 使用加入三角化的低模和加入倒角的凹槽高模。三张图均为 32 × 32 RGB8 PNG。每件写入 448 个像素，中间 4 列共 128 个像素未覆盖。独立解码器复核了发光图全部像素和法线、AO 的中心行与间隔列。

| 图像 | 左侧 | 中间 4 列 | 右侧 |
| --- | --- | --- | --- |
| 发光 | 纯红 | 黑 | 纯绿 |
| 切线法线 | 斜面 (218, 128, 218) | (128, 128, 255) | 斜面 (37, 128, 218) |
| AO | 外侧 255，斜面样点 207 | 0 | 外侧 255，斜面样点 199 |

AO 数值为本轮采样读数。测试还覆盖缺少同名层、目标图像不同、跨对象重叠、修改器开关不一致、预检后编辑第二件 UV 或原图像素、重复输出。另一次在第一件实际烘焙完成时改动第二件 UV，工具在第二次调用前停止，未交付半张图。解除外部冲突后用凭据清场，复核原件、选择、共享图、数据块身份及用户数，重复使用凭据被拒绝。

共用图集中的多岛对象还可使用[逐岛归属回执](ATLAS_ISLANDS.md)。[高分辨率投射与过滤实测](MAINTENANCE_07.md)包括 1024²、2048² 法线和 AO，及按角度复核过滤后法线的方法。

可先[按目标 MipMap 层级反推每侧扩边和两岛间距](MAINTENANCE_08.md)，已有图集可用相同入口检查固定布局。投射可按用途指定 AO 的采样数或切线法线的绿通道方向。
