"""在同一批真实 UV 计划和双低模投射结果上联合约束 AO 色差与法线角度。"""

from pathlib import Path
import sys


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from blender_atlas_optimized import run

    run(__file__, ((10, 7), (20, 5), (12, 5), (5, .30), (1, .30), (0, 0)))
