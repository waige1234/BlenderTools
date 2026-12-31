# 多对象共用图集烘焙

用 `plan_bake_execution(object_uids=[...])` 检查 2 至 16 个低模共写一张新图的条件。通过后，将完整计划给 `bake`。每个低模在独立临时场景烘焙。全部成功并核对实际像素归属后，才会交付一个 RGB8 PNG。原图只提供尺寸和归属，不继承它的像素，也不写回原图。

## 准备图集

1. 在独立、未保存的 Blender 后台副本中设置 CPU Cycles、图像纹理、内部烘焙、RGB8 PNG 和对象模式。按当前会话的 `session_uid` 列出全部低模。第一项是活动对象，只选第一项或选中清单内全部低模。高模不加入原选区。
2. 低模的所有已使用材质槽都要指定同一个已加载的图像数据块。把根层图像纹理节点设成活动选中节点，断开它与着色链的连接。每件材质依赖图像总计不超过 4,194,304 个浮点分量。不接受空闲槽、嵌套组或 UDIM。
3. 给每个低模准备同名的 UV 层。非有限、退化、超出 `[0, 1] × [0, 1]` 的 UV 均会阻断。检查每个对象内的岛，再检查跨对象覆盖。选 `EVALUATED` 时应按求值后的 UV 确认。保留足够的像素间距，边距固定为零。
4. 选择下表中的通道。输出目录应是已存在的独立本地目录。每次指定单个尚未占用的新 PNG 文件名。

| 通道 | 输入与限制 |
| --- | --- |
| `NORMAL` | 切线空间法线，+X、+Y、+Z。所有低模共用同一份高模清单。 |
| `AO` | 在共用高模上取几何遮蔽。每个临时场景只放当前低模和清单中的高模。 |
| `EMIT` | 原始静态低模自身的常量发光。用未接入其他节点的 Emission 颜色和强度，直接接到材质输出的表面输入。省略高模、射线和求值参数。 |

投射沿用[高低模烘焙](BAKE_PROJECTION.md)的几何、射线与修改器限制。共用高模清单时，每个低模都可能命中任意一个高模。预检不能保证射线命中正确部件，需核对实际的贴图。

## 调用示例

以下低模和高模 UID 均从当前会话获取。`folder` 为现有输出目录。示例射线距离以 Blender 单位计，按实际模型间距调整。

```python
import BlenderTools as bt

reply = bt.plan_bake_execution(
    object_uids=[left_uid, right_uid], source_uids=[high_uid],
    geometry_source="EVALUATED", bake_type="NORMAL", uv_layer="Atlas",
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
print(atlas["cross_uv"])
```

先核对成员、UV、图像身份和输出路径。在原会话中执行已确认的计划。

```python
if plan["ready"]:
    result = bt.bake(plan=plan, timeout=180)
    if result["ok"]:
        data = result["data"]
        print(data["atlas"], data["delivered"], data["restored"])
    else:
        print(result["error"])
```

## 像素归属

每件只清零自己的新临时图。Blender 的法线烘焙使用默认清底时，未覆盖区也可能不透明，因此图集明确传入 `use_clear=False`。使用独立临时图的 Alpha 通道记录实际覆盖，不用 RGB 是否为黑色、是否为默认法线来猜测。输出采用 Non-Color、Raw，无抖动。未覆盖像素填黑，法线图则填默认切线法线。

`data.atlas.members` 按清单顺序报告 UID 和覆盖像素数，`uncovered` 报告整张图未覆盖数。任一对象零覆盖、同一像素有多个对象写入或透明度无法唯一判定，均中止合并。这个统计只表示烘焙写入，不等同于高模命中率。

## 冲突与恢复

- 同一对象不同岛之间、不同对象之间只要存在正面积重叠就阻断。检查未完成也不能写入。即使只读查询使用了允许列表，烘焙仍要求唯一写者。不将有意共享区域留给最后处理的对象覆盖。请在独立副本中分开 UV，或仅让一个代表对象参与写入。只剩一个低模时改用 `object_uid`。
- 岛内折返等自重叠不在岛间检查范围，`report.atlas.island_self_overlap_checked` 为假。输出中的未覆盖区也不能证明模型是否漏投。实际贴图还需核对边缘、间隔和切线方向。
- 旧计划、改动后的原始图像、修改器或 UV 应重新预检。若返回 `RESTORE_CONFLICT`，先确认并解除外部冲突，再用 `error.details.recovery` 对应的凭据调用 `bt.restore_bake(token=...)`。这只清理临时场景。仅在返回 `resume` 时，才可用 `bt.resume_bake(token=...)` 续交已经暂存的图像。凭据限原进程和模块实例。
- 后台操作符不能被超时抢占。超时后先核对错误详情和文件，不要立即重发。多个临时场景会分别保存高模副本，预留内存并按需要缩小清单。

## 实机复核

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
