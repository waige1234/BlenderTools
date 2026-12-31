"""按三线性 4.5 级的建议重新布置相同几何，重新烘焙两张法线和 64 次采样 AO。"""

from pathlib import Path
import sys


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from blender_atlas_conventions import run

    run(__file__, guarded=True)
