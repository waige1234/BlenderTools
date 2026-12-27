"""独立工厂进程实测材质交换。只处理本次新建目录中的合成贴图。"""

import argparse
import json
from pathlib import Path
import struct
import zlib

if __package__:
    from .run_exchange_test import _stage, _SUFFIX, require
    from .run_dependency_test import _safe, identity
else:
    from run_exchange_test import _stage, _SUFFIX, require
    from run_dependency_test import _safe, identity


COLORS = {"External": (255, 0, 0), "Packed": (0, 255, 0), "Inner": (0, 0, 255),
          "Rough": (128, 128, 128), "Tiles.1001": (255, 255, 0), "Tiles.1011": (0, 255, 255)}


def png(rgb):
    def chunk(tag, data):
        return struct.pack(">I", len(data))+tag+data+struct.pack(">I", zlib.crc32(tag+data))

    pixels = (bytes([0])+bytes(rgb)*2)*2
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
            +chunk(b"IDAT", zlib.compress(pixels))+chunk(b"IEND", b""))


def manifest(folder, fmt):
    _safe(folder, True)
    files = {}
    for item in folder.iterdir():
        if item.name == {"USD": "textures", "FBX": "sample.fbm"}.get(fmt):
            _safe(item, True)
            children = list(item.iterdir())
        else:
            children = [item]
        for path in children:
            key = path.relative_to(folder).as_posix()
            require(key == "sample"+_SUFFIX[fmt] or fmt == "GLTF" and key == "sample.bin"
                    or path.suffix.lower() == ".png", f"unexpected file {key}")
            files[key] = identity(path)
    require("sample"+_SUFFIX[fmt] in files, "missing transport")
    return files


def run(exe, root, fmt, timeout=600):
    exe, root = Path(exe).resolve(strict=True), Path(root).resolve()
    require(fmt in _SUFFIX and timeout > 0, "invalid parameters")
    root.mkdir()
    assets = root/"assets"
    assets.mkdir()
    src, ms1 = _stage(exe, root, "export", fmt, 1, timeout, variant="IMAGES")
    files = manifest(assets, fmt)
    require(src["files"] == files and src["source_preserved"], "export changed")
    for name in COLORS:
        p = root/(name+".png")
        if name == "Packed":
            require(not p.exists() and not p.is_symlink(), "packed source leaked")
            continue
        require(identity(p) == src["sources"][name], "source identity changed")
        p.unlink()
    dst, ms2 = _stage(exe, root, "import", fmt, 1, timeout, variant="IMAGES")
    require(src["build"] == dst["build"] and dst["files"] == files == manifest(assets, fmt),
            "build or transport changed")
    result = dict(format=fmt, export_ms=ms1, import_ms=ms2, files=list(files),
                  source=src["observed"], receiver=dst["observed"])
    with (root/"result.json").open("x", encoding="utf8") as f:
        json.dump(result, f, indent=2, allow_nan=False)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blender")
    parser.add_argument("output")
    parser.add_argument("format", choices=list(_SUFFIX))
    args = parser.parse_args()
    print(json.dumps(run(args.blender, args.output, args.format)))
