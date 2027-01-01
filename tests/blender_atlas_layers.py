"""独立工厂后台。移动相机复测凹形网格、多层遮挡和设备选层。"""

from pathlib import Path
import sys


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from blender_atlas_strata import main

    main(__file__, layered=True)
