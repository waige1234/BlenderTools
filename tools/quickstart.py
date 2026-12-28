"""Read the first mesh in the current view layer, without changing the scene.

Run from the repository root with Blender's --python tools/quickstart.py.
SPDX-License-Identifier: GPL-3.0-or-later
"""

import json
from pathlib import Path
import sys


def load_package():
    root = Path(__file__).resolve().parents[1]
    entry = root / "BlenderTools" / "__init__.py"
    if not entry.is_file():
        raise FileNotFoundError(entry)
    sys.path.insert(0, str(root))
    try:
        import BlenderTools as bt
    finally:
        sys.path.pop(0)
    if not entry.samefile(bt.__file__):
        raise RuntimeError("Another BlenderTools is already loaded. Start a clean Blender session.")
    return bt


def read_scene(bt):
    scene = bt.scene(fields=["scene", "mode", "frame"])
    if not scene["ok"]:
        return scene
    result = bt.objects(type="MESH", limit=1, fields=["name", "uid"])
    if not result["ok"]:
        return result
    data = dict(scene["data"], mesh_count=result["data"]["total"])
    if not result["data"]["items"] or data["mode"] != "OBJECT":
        return {"ok": True, "data": data}
    obj = result["data"]["items"][0]
    sources = ("ORIGINAL", "EVALUATED")
    pair = bt.batch([
        {"tool": "mesh", "args": {"uid": obj["uid"], "source": source,
                                  "fields": ["vertices", "polygons", "triangles", "shared"]}}
        for source in sources
    ])
    if not pair["ok"]:
        return pair
    data["mesh"] = obj["name"]
    for source, row in zip(sources, pair["results"]):
        data[source] = row["data"]
    return {"ok": True, "data": data}


if __name__ == "__main__":
    reply = read_scene(load_package())
    print("BlenderTools", json.dumps(reply, ensure_ascii=True))
    if not reply["ok"]:
        raise RuntimeError("See the BlenderTools result above. Run this script inside Blender.")
