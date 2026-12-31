# 第三轮维护 · 从选边倒角到图集烘焙

要插到栈中间、自动排布多个对象或把它们烘到一张图上，请看[第四轮维护](MAINTENANCE_04.md)。

一条原始边经过阵列后可以出现在多份几何上。原始 UV 没有占用的区域，也可能在阵列求值后与另一件物体重叠。用同一帧、同一视图层的结果检查这两件事，再把求值后的高低模副本交给 Cycles。

| 要做的事 | 传入参数 | 检查重点 |
|---|---|---|
| [在已有栈前倒角](EDGE_BEVEL.md) | `plan_bevel(edge_indices=..., stack_position="FIRST")` | 边号来自原始网格。保留已有栈的次序，后续阵列可能复制倒角。 |
| [检查同图集的多件物体](UV_OVERLAPS.md) | `uv_overlaps(object_uids=..., layer=..., source="EVALUATED")` | 只比较不同对象间的 UV 岛。检查共享图集的实际成员，无需改变选区。 |
| [从求值高模烘焙到求值低模](BAKE_PROJECTION.md) | `plan_bake_execution(geometry_source="EVALUATED", bake_type="NORMAL")` 或 `"AO"` | 先核对目标 UV、槽归属、修改器与求值读数。只在独立后台使用。 |

三项均为现有入口的可选参数。省略时保留[第二轮维护](MAINTENANCE_02.md)的调用行为。旧计划请在当前会话重新生成。

## 先按图集检查冲突

在对象模式、Blender 主线程调用。对象 UID 来自当前会话的 `objects`。传入 **2 至 100 个使用同一图集的网格对象**，例如低模与相邻的另一件模型。仅用来投射几何的高模不必加入。工具不会根据材质名推断共用关系。多个对象的活动层可能不同，最好显式传入图集的 UV 层名。

```python
import BlenderTools as bt

def data(reply):
    if not reply["ok"]:
        raise RuntimeError(reply["error"])
    return reply["data"]

def inspect_atlas(uids, layer, source, allowed=()):
    result = data(bt.uv_overlaps(object_uids=uids, layer=layer, source=source,
                                 allow_pairs=allowed, limit=10, timeout=60))
    print(source, result["status"], result["unexpected"], result["items"])
    return result

def compare_atlas(receiver, peer, layer):
    ids = [receiver, peer]
    original = inspect_atlas(ids, layer, "ORIGINAL")
    final = inspect_atlas(ids, layer, "EVALUATED")
    return original, final
```

`items` 中的每个端点都是一对数字，含对象 UID 和该对象的岛号。确认共用意图后可以将该行的 `islands` 放入 `allow_pairs`。原始层与求值层的岛号要分开核对。只接边不计重叠。缺层、无效几何或检查未完成时查看 `objects` 和 `complete`，不要以空页代替通过。

对单件内部的重叠仍需单独调用 `uv_overlaps(uid=...)`。`plan_uv_transform(check_overlaps=True)` 保护当前对象的原始层。临时保留变换后应重新检查求值图集。多件交付时，跨对象检查只负责发现覆盖，不自动合并多件的烘焙结果。

## 保留修改，检查求值结果，再恢复

下面的函数用于独立、未保存的工厂后台副本。目标低模须为唯一选中且活动的对象，材质根节点树有活动的图像纹理。示例假设只有一张目标图，输出目录已经存在且文件名未被占用。先按[投射准备条件](BAKE_PROJECTION.md)设置 CPU Cycles、RGB8 PNG、UV 与图像。高模需要允许独立网格副本的静态栈。射线距离及倒角宽度按局部模型尺度选取。

```python
def preview_normal(high, receiver, atlas_members, edge_ids, layer, folder,
                   width, extrusion, distance):
    if receiver not in atlas_members:
        raise ValueError("图集清单必须包含目标低模")
    plan = data(bt.plan_bevel(uid=high, edge_indices=edge_ids, stack_position="FIRST",
                              width=width, segments=3, timeout=60))
    if not plan["ready"] or plan["render_warnings"]:
        raise RuntimeError((plan["blockers"], plan["render_warnings"]))
    edit = data(bt.model(plan=plan, keep=True, timeout=60))
    recovery = edit["recovery"]
    print("本次倒角恢复凭据", recovery)
    needs_bake_recovery = False
    try:
        atlas = inspect_atlas(atlas_members, layer, "EVALUATED")
        if atlas["status"] != "PASS":
            raise RuntimeError(atlas["objects"])
        baking = data(bt.plan_bake_execution(
            object_uid=receiver, source_uids=[high], geometry_source="EVALUATED",
            bake_type="NORMAL", uv_layer=layer, output_dir=str(folder),
            filenames=["preview_normal.png"], cage_extrusion=extrusion,
            max_ray_distance=distance, timeout=90))
        if not baking["ready"]:
            raise RuntimeError(baking["blockers"])
        print(baking["report"]["projection"]["evaluated"])
        reply = bt.bake(plan=baking, timeout=120)
        if not reply["ok"]:
            details = reply["error"].get("details", {})
            needs_bake_recovery = bool(details.get("recovery") or details.get("resume")
                                       or details.get("restored") is False)
        return data(reply)
    finally:
        if needs_bake_recovery:
            print("先处理烘焙冲突或补交，再用保存的凭据恢复倒角")
        else:
            print(data(bt.restore_model(token=recovery, timeout=60)))
```

- 这里的栈首方案按原始边作用，无法单独指定阵列生成的某一份边。若后续修改器影响结果，请检查 `delivery_check` 和固定视角高光。
- 求值投射采用当前帧视口依赖图，在隔离场景使用冻结的静态网格。视口与渲染开关、细分级别不符等条件会阻止执行。它不会把源对象的修改器应用到原网格。复杂依赖与实例不在支持范围，不能保证任意场景的离线渲染等价性。
- 烘焙前重新生成计划。对高模或低模的调整可能使旧计划失效。发生外部修改冲突时保留错误详情与各自恢复凭据，先确认改动归属，再按[投射恢复说明](BAKE_PROJECTION.md)处理。不要自动重发写调用。模型恢复不删除已交付的 PNG。

## 实机验证

使用 Blender 5.1.2 工厂后台及合成模型。四个新增流程和原四个流程的运行命令见[复测说明](../tests/README.md)。

| 对照 | 本次样例实测 |
|---|---|
| 共享立方体，阵列与简单细分前倒一条边 | 求值三角数从 96 增至 144。固定视角两处高光均改变，受保护锐边区域 4,864 个像素无变化，恢复后全图一致。 |
| 共享网格与跨对象图集 | 原始 2 对、阵列求值 4 对。平移后为 1 对、2 对，恢复并重开后回到 2 对、4 对。 |
| 高低模修改器独立开关 | 仅关闭高模倒角，法线与 AO 各改变 192 个像素。仅关闭低模阵列，分别改变 256 和 512 个像素。 |
| 串联样例的图集 | 低模和相邻物体在原始层没有重叠。阵列后 1 对，移动相邻岛后 0 对，撤回 UV 变换后重新发现原来的 1 对。 |
| 串联样例的几何 | 低模保持 4 个求值三角面，高模为 16 → 28 → 16。倒角前准备的烘焙计划在倒角后被拒绝。 |
| 串联样例的法线 | 32 × 32 图上，第一份和复制份各有 64 个像素改变，相邻物体的保留区无变化。先恢复倒角再重新烘焙，整图与基线逐像素一致。 |

串联样例把图集分为宽度分别为 12、12、8 像素的三列。普通 Python 复核时直接解码输出文件，分别统计这三个区域。具体像素数只描述本次模型与采样条件。
