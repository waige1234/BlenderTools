# 检查 UV 岛内的自重叠

两张面在模型上共用一条边，展开后却可能落在这条边的同一侧。镜像修改器也可能在接缝处合并顶点，同时让两侧继续共用原图案。此时两张面属于同一个 UV 岛，常规的岛间检查不会列出这对面。

`uv_self_overlaps` 在当前对象的一层 UV 上检查同一岛内部的正面积覆盖，包括单个多边形折叠后其自身三角形发生的覆盖。工具不切换模式、不改选区、不创建 UV 层。不同岛之间的重叠及跨对象检查使用 [uv_overlaps](UV_OVERLAPS.md)。

## 在对象模式下对照两种来源

在 Blender 主线程运行，先确认当前场景、视图层和活动网格。省略 `layer` 时读取各来源的活动层。多层网格建议传入明确的层名。

```python
import BlenderTools as bt


def data(reply):
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    return reply["data"]


uid = data(bt.scene())["active"]["uid"]
for source in ("ORIGINAL", "EVALUATED"):
    page = data(bt.uv_self_overlaps(uid=uid, source=source, limit=10))
    print(source, page["layer"], page["status"], page["known_total"])
    print(page["items"])
    if not page["complete"]:
        print(page["invalid_faces"], page["budget_exhausted"])
```

`ORIGINAL` 和 `EVALUATED` 分别取原始网格和视口依赖图求值网格。已在编辑模式时，可用 `source="EDIT"` 读取当前编辑 BMesh。编辑态序号按遍历顺序生成。跨来源、重新拓扑或修改 UV 后应重新查询。

## 读懂结果

- 每条 `items` 给出 `island`、`faces`、`kind`。岛编号与同一来源、图层、容差下的 `uv_islands` 一致，取岛内最小面序号。
- `FACE_PAIR` 表示同一岛内两张不同面覆盖了同一块区域，例如 `faces=[0, 1]`。同一对面的多个重叠三角形只计一次。
- `FOLDED_FACE` 表示同一面的两块三角形有正面积覆盖，例如 `faces=[0, 0]`。倒转整个岛的朝向或沿边接触均不会单独触发该项。
- `PASS` 表示检查完整且未发现覆盖。`FAIL` 表示检查完整并检测到覆盖。对于有意共用贴图的镜像，仍会报告实际覆盖。`EMPTY` 表示该层没有可查的面。
- `NO_UV` 表示没有活动层。显式指定不存在的层时返回 `UV_LAYER_NOT_FOUND`。`INCOMPLETE` 表示存在非有限坐标、退化三角形、无法核实的剖分或预算不足。
- 当 `complete=False` 时，`total` 为 `None`，`known_total` 只是已证实的数量。查看 `invalid_faces` 和 `budget_exhausted`，不要把已知数量为零当作通过。
- 结果按岛和面序号排序，默认每页 10 项。将 `next_offset` 用作下次的 `offset`，直到值为 `None`。通过 `fields` 选取 `report_digest` 可比较同一检查范围下的证据摘要。翻页只限制返回量，每次仍会重新检查。

## 判定依据与复测

`epsilon` 用于判断共边两端的 UV 是否连续。覆盖检测按 Blender 的实际面角三角剖分取样，使用 UV 数值的二进制公共分母转成整数，再做三角形严格相交判断。仅接触点或边时不计重叠。检测与岛间检查复用同样的计算预算，单次最多保留 50,000 个命中项。

离线用 `python -B -m unittest discover -s tests -p "test_uv_self_overlap.py"`。实机脚本要求新建的专用空目录，将下例中的 `empty-dir` 替换成该目录。

```shell
blender --background --factory-startup --disable-autoexec --offline-mode --threads 2 --python-exit-code 1 --python tests/blender_uv_self_overlap.py -- empty-dir
```

脚本自行创建双层 UV 四边形并测试镜像后的同岛面、编辑模式中的折叠和退化、分页与恢复。结果写入专用目录中的 `receipt.json`。
