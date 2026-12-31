# 第五轮维护 · 岛内折叠、像素边距与烘焙串色

如果模型边缘出现别处的颜色，先检查 UV 三角形是否覆盖了同一片区域，再看目标分辨率是否容得下扩展像素。最后复读实际 PNG，核对边距颜色来自哪一件模型。

| 检查目标 | 调用 | 重点读数 |
|---|---|---|
| 同岛内部 | [`uv_self_overlaps`](UV_SELF_OVERLAP.md) | `FOLDED_FACE` 指向折叠的单面，`FACE_PAIR` 指向两张相交的面 |
| 岛间与跨对象 | [`uv_overlaps`](UV_OVERLAPS.md) | 区分允许共用的岛对与意外覆盖 |
| 跨对象排布 | [`plan_uv_pack`](UV_PACK.md) | `image_size=[宽, 高]` 与 `margin_px` 一起传，检查 `pixel_before` 和 `pixel_after` |
| 实际烘焙 | [`plan_bake_execution`](ATLAS_BAKE.md) 和 `bake` | 使用真实目标图尺寸检查 `report.atlas.margin_check`，正边距时检查 `data.atlas.padding` 和 `edge_check` |
| 已交付 PNG | `atlas_edges` | 比较实际边距和供体，区分边距污染、核心改变、文件变化与读取失败 |

## 从排布到共用图集

先在未保存的独立后台副本中按[图集说明](ATLAS_BAKE.md)准备 CPU Cycles、同一目标图和材质。下面的例子使用两件常量发光网格、一张 64 × 64 图和名为 Atlas 的 UV 层。传入本次会话中低模的 UID 列表，首项活动。目录使用绝对路径。单次试验请使用未占用的文件名。

```python
import BlenderTools as bt


def plan_layout(ids):
    return bt.plan_uv_pack(object_uids=ids, layer="Atlas", image_size=[64, 64],
                           margin_px=3, timeout=60)


def bake_packed(ids, directory):
    request = bt.plan_bake_execution(
        object_uids=ids, uv_layer="Atlas", output_dir=str(directory),
        filenames=["shared.png"], bake_type="EMIT", margin_px=3, timeout=90)
    if not request["ok"] or not request["data"]["ready"]:
        return request
    return bt.bake(plan=request["data"], timeout=120)
```

1. 先对各件调用 `bt.uv_self_overlaps(uid=uid, layer="Atlas")`。不要把 `complete=False` 当成零重叠。使用修改器求值投射时，还要核对 `source="EVALUATED"`。
2. 查看 `plan_layout(ids)`。如需变更，先使用 `bt.model(plan=layout["data"])` 预览。核实后以 `keep=True` 执行并保存 `data.recovery`。返回 `NO_CHANGE` 可直接沿用现状。固定岛与允许重叠的区域不会为挤出留白而移动。
3. 在当前排布上调用 `bake_packed(ids, directory)`。实际图像尺寸来自目标图，排布参数不会修改它。图集烘焙会拒绝重叠，即使排布时允许共用。高低模法线与 AO 可按[投射条件](ATLAS_BAKE.md)传入共用高模和求值选项。
4. 检查 `restored` 和 `delivered`。正边距烘焙成功后，另存 `data.atlas.edge_check.profile` 供复查。如果发生冲突，先按烘焙回执恢复临时场景。需要撤回整个排布时，最后调用 `bt.restore_model(token=...)`。文件会保留，恢复后的旧 UV 不再对应新图。

## 离线复读

```python
import BlenderTools as bt


def check_edges(png_path, bake_data):
    return bt.atlas_edges(
        path=str(png_path), profile=bake_data["atlas"]["edge_check"]["profile"],
        tolerance=0, limit=10, timeout=30)
```

`profile` 取自同一次成功烘焙，包含实际归属掩码的压缩数据、尺寸、边距和摘要。它可以随 JSON 回执保存。请只用来源可信的回执，在本地保管。复核不创建 Blender 数据块，也不重烘焙。

- `ok=False` 表示调用失败，如 PNG 损坏、尺寸不符或回执无效。只接收非交错 RGB8 PNG 的绝对路径。
- `ok=True` 时读取 `data.status`。边距超差或核心内容改变会得到 `FAIL`。查看 `contaminated_pixels`、`core_changed` 和 `items`。样本坐标原点在左下，`member` 从 0 开始，对应烘焙清单。颜色和 `max_error` 使用 0–255 整数。`tolerance` 只影响边距比较。
- `file_changed` 单列文件字节变化。只重写元数据或改变未覆盖区不代表边缘串色。没有对应掩码的任意成品图无法确定像素归属。

## 第五轮的距离与判定范围

当前版本的斜边间距复核、4,194,304 像素图集预算、零边距回执和缩小复核见[第六轮维护](MAINTENANCE_06.md)。以下为第五轮的验证条件。

`margin_px` 为 0–64 的整数。设为 p 时，每座岛到图像外边界至少留 p 像素，岛间至少留 2p。排布与烘焙的几何预检都使用轴对齐包围盒，弯曲岛之间即使局部有空间也可能被保守拒绝。非方形图片分别按宽和高折算。现有像素预算允许单图最多 1,048,576 个像素。

图集默认 `margin_px=0`，保留不扩边的调用方式。正边距时，先核对各件实际烘焙覆盖，用八邻域从核心像素向外扩展到指定距离。同一对象内多个等距供体按从下到上、从左到右的原始取样顺序确定。两件同时要求一个像素或扩展越过图像边界都会阻断。检查通过后才写合并缓冲。暂存图会再解码一次，逐个核验扩展像素。串色时停止交付，检查错误详情中保留的暂存位置，不能跳过检查直接续交。

这些检查只覆盖导出分辨率下的核心与扩展像素。缩小时的纹理过滤、压缩损失、引擎的 mipmap、重复采样、UDIM 多块或跨对象联合 AO 仍需另测。

## Blender 5.1.2 实机对照

在独立工厂后台，用同一布局分别烘焙发光、切线法线和环境光遮蔽。三种图均对照零边距版，核心像素与扩展区以外的空白保持一致。下表按每张图统计。

| 分辨率 | 每侧边距 | 核心像素 | 复核的扩展像素 | 剩余空白 | 发光、法线、AO 相对零边距实际变化的像素 |
|---|---:|---:|---:|---:|---|
| 32 × 32 | 1 | 480 | 144 | 400 | 144、76、144 |
| 64 × 64 | 3 | 1,920 | 888 | 1,288 | 888、468、888 |

法线图中，一部分扩展颜色与默认平坦法线相同。因此复核覆盖量取自实际像素归属，单独记录与原图不同的像素数。同一对 UV 的岛间距离在两种分辨率下分别为 4 和 8 像素。每侧申请 3 像素时，32 × 32 预检拒绝，64 × 64 通过。

另用 32 × 16 双目标样例将重叠区域重新排布，每侧保护 2 像素，共复核 128 个扩展像素。测试故意把绿色模型的一处样本写进红色模型的边距。复读准确定位到 (7, 4)，对应供体 (8, 4)。工具拒绝交付这张图，保留可核对的见证数据。撤回临时排布后，原图、UV 与材质归属均恢复。

[运行四组独立测试](../tests/README.md)可复核这些结果、编辑模式和求值网格的差异、非方形图集排布、外部修改保护与恢复。
