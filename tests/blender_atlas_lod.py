"""在同一批真实 UV 计划和双低模投射结果上检查连续 LOD 区间。"""

from pathlib import Path
import sys


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from blender_atlas_optimized import run

    run(__file__, ((40, 10, [1.75, 2.5]), (40, 10, [2, 3]), (40, 10, [2.5, 3.25]),
                   (16, 2.1, [2.5, 3.25]), (12, 1.5, [2.5, 3.25]), (5, 2.1, [2.5, 3.25])))
