# BlenderTools 只读接口

## 离线发现与加载

在含本包的仓库根目录运行普通 Python。不需要安装 `bpy`。

```python
import BlenderTools as bt
print(bt.catalog())             # 公开查询及签名
print(bt.catalog("mesh"))       # 名称或说明包含指定文字
print(bt.help("objects"))       # 条件、字段、默认字段、枚举、示例
```

也可用 `python -B -X utf8 -m BlenderTools help mesh`。帮助中的 `example` 可以直接作为一项批量请求。普通 Python 没有 Blender 时，调用合法查询会得到 `NO_HOST`，不会启动软件。

在 Blender 中首次使用，先核准当前实例、工作文件与可信源码目录。若仓库根目录不在模块搜索路径，可在当前 Blender Python 会话临时加载。替换示例路径为含内层 `BlenderTools` 文件夹的**仓库根目录**。已加载同名模块时先核对来源，升级后使用干净会话重新验证。

```python
from pathlib import Path
import sys

root = Path("/path/to/checkout").resolve(strict=True)
entry = root / "BlenderTools" / "__init__.py"
if not entry.is_file():
    raise FileNotFoundError(entry)
sys.path.insert(0, str(root))
try:
    import BlenderTools as bt
finally:
    sys.path.pop(0)
if not entry.samefile(bt.__file__):
    raise RuntimeError("已加载其他同名包")
result = bt.scene()
```

模块在当前进程缓存，示例不改启动文件。通过 Blender MCP 使用时先查已有专用摘要，需补查时再用 `execute_blender_code`。每次独立请求重新 `import BlenderTools as bt`，将字典赋给 `result`。

## 查询

三个短入口与 `bt.call("查询名", **参数)` 共用签名和预检。成功时读取 `reply["data"]`，失败时检查 `reply["error"]["code"]` 和 `message`。输入使用关键字。完整字段清单以 `bt.help` 为准。

```python
result = bt.scene(fields=["layer", "mode", "active", "selected", "frame", "fps_effective"])
```

**场景**　文件、场景、当前视图层的对象数分别为 `file_objects`、`scene_objects`、`layer_objects`。`types` 按场景计数。活动对象可为 `None`，与选区分开。请求 `selected` 自动带总数和截断标记，继续读取用 `objects(selected=True)`。帧率为 `fps / fps_base`，另报子帧、单位及长度比例。`file_id` 是文件路径字符串的 SHA-256，未保存时为 `None`，无法区分同路径的不同内容。

```python
page = bt.call("objects", scope="SCENE", type="MESH", limit=5,
               fields=["name", "uid", "data_uid", "in_view_layer", "collections"])
if page["ok"]:
    offset = page["data"]["next_offset"]
    if offset is not None:
        page = bt.objects(scope="SCENE", type="MESH", offset=offset, limit=5,
                          fields=["name", "uid", "data_uid", "in_view_layer", "collections"])
result = page
```

**对象**　默认 `VIEW_LAYER`，也可查 `SCENE`。按名称和会话 UID 排序，按对象去重。`name` 忽略大小写匹配子串，`type` 用完整大写枚举，`collection` 精确匹配当前场景的直接所属集合。跨库同名集合报歧义。`selected` 和 `visible` 接收布尔值。层外对象的选中、可见、`hide_get` 为 `None`，不会命中布尔过滤。全局 `hide_viewport` 另列。请求 `collections` 时最多列全文件 10 个直接集合并附总数和截断标记。

分页从 `offset=0` 开始，`limit` 默认 20，范围 1 至 100。`total` 为全部命中数，`items` 是本页，`truncated` 表示后面还有结果，末页 `next_offset=None`。各页独立读当前状态，重命名或增删对象后应从头查询。限制页长只控制返回，统计与排序仍需遍历命中对象。

```python
result = bt.mesh()  # 不传标识时读取当前活动对象
```

**网格**　要求对象模式。以当前场景的对象精确名称 `name` 或对象 `uid` 定位，可同时传入交叉核对。不要将网格数据的 `data_uid` 当对象 UID。重名时检查 `error.details.candidates` 和 `total`，最多展示 10 个候选。用对象列表确认目标后再查。UID 只用于当前会话，文件重开、重连、撤销或切换上下文后重新确认身份。

读取来源固定为 `ORIGINAL`，不包含修改器与编辑中 BMesh。数量含顶点、边、面、面角、UV 层与材质槽。`users` 是网格 ID 用户数，可能包含虚拟用户。`objects` 分页列出**全文件**直接使用该网格的对象，包括当前视图层以外的引用。`shared` 表示直接引用对象多于一个。库、覆盖和可编辑性按对象与数据分别报告。

## 批量与失败

```python
import BlenderTools as bt
result = bt.batch([
    {"tool": "scene", "args": {"fields": ["mode", "frame", "dirty"]}},
    {"tool": "objects", "args": {"type": "MESH", "fields": ["uid"]}},
    {"tool": "mesh", "args": {"fields": ["vertices", "uv_layers", "shared"]}},
], timeout=5)
```

单批 1 至 32 项。每项需要 `tool`，`args` 可省略。先校验整批结构与参数，再逐项重新解析现场。检查 `requested`、`completed` 与 `results`。失败时 `phase` 区分 `preflight` 和 `read`，`failed_index` 从零开始。每项状态为 `ok`、`error` 或 `skipped`。第一个错误会停止后续读取。`atomic=False`，不提供快照隔离或撤销。

只在 Blender 主线程执行。单次或整批共用 `timeout` 秒数，默认 5，允许大于 0 且不超过 3600。按单调时钟在读取前、遍历、排序取键和返回时检查。无法强制中断单个宿主调用或底层排序。远程连接超时另行判断。

| 错误码 | 处理 |
|---|---|
| `UNKNOWN_TOOL`、`INVALID_ARGUMENT`、`INVALID_BATCH`、`INVALID_STEP` | 查签名和参数类型，修正输入 |
| `NO_HOST`、`WRONG_THREAD`、`NO_CONTEXT` | 核对实际 Blender 进程、主线程和场景 |
| `NO_ACTIVE`、`NOT_FOUND`、`AMBIGUOUS`、`IDENTITY_MISMATCH` | 重新查询范围、名称和 UID，不自行改选 |
| `NOT_MESH`、`WRONG_MODE`、`EVALUATED` | 核对对象类型、模式和数据来源 |
| `TIMEOUT`、`INVALID_RESULT`、`HOST_ERROR` | 核对现场和已完成项，不采信失败结果 |

实测范围和复现方式见[第一阶段验收](../docs/PHASE_ONE.md)。
