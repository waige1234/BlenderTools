"""自建首帧和多帧缺失负例。接收进程始终使用完整核验副本。"""

from pathlib import Path
import sys


GRID = sorted([i/4 for i in range(93)] + [1.03125, 1.96875, 7.96875, 8.03125, 8.96875, 9.03125,
                                          9.96875, 10.03125, 10.96875, 11.03125, 12.96875, 13.03125])
ORDERS = dict(forward=GRID, reverse=GRID[::-1],
              seek=[16, 10.5, 9, 9.75, 10.5, 10.5, 13, 12.75, 11.5, 10.5, 8, 7.75, 8.25, 10.75, 11,
                    13.03125, 1, .75, 1.25, 2, 1, 19, 7.96875, 8, 8.03125, 22.25, 0, 5, 6, 10.5, 14])
HEAD = ("NorthA_000001_00.bphys",) + tuple(f"SouthA_{i:06d}_00.bphys" for i in range(8, 11))
MIDDLE = tuple(f"NorthB_{i:06d}_01.bphys" for i in range(10, 13))


def produce(root):
    scene, work, fixture, _ = base.slots.build(root, base.RANGES)
    saved = base.runner.branch(root, "good")
    signature = base.fx.store(saved)
    base.copy_frames(work.parent, saved.parent)
    original = {}
    for suffix in "BA":
        original.update(base.sample(scene, suffix, GRID, True))
    guard = base.runner.files(saved.parent)
    m = base.manifest(saved, signature)
    clean = base.replay(saved, signature, orders=ORDERS)
    controls = {}
    for label, missing in (("damaged", HEAD+MIDDLE), ("head", HEAD)):
        path = base.clone(root, label, saved, missing)
        plan = base.inspect(path, m, ORDERS["seek"])
        base.check(not plan["complete"] and plan["error_count"] == len(missing), "negative control")
        controls[label] = dict(report=plan, samples=base.replay(path, signature, orders=ORDERS))
    # 两个活动 B 槽使用烘焙前独立工程，冷启动对照无磁盘文件时的路径差异。
    compute = base.runner.branch(root, "compute")
    base.runner.copy_file(work, compute)
    computed = base.replay(compute, fixture, baked=False, passes="B", orders=ORDERS)
    base.check(list(compute.parent.iterdir()) == [compute] and guard == base.runner.files(saved.parent), "guard")
    return dict(manifest=m, original=original, samples=clean, controls=controls, computed=computed, files=guard)


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import blender_cache_ranges as base
    base.main(__file__, produce, ORDERS)
