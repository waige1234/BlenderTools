"""复查 run_image_exchange_test 的合成样本和实际复读值，无需启动 Blender。"""

import argparse
import hashlib
import json
from pathlib import Path

if __package__:
    from .run_image_exchange_test import COLORS, manifest, png, require
else:
    from run_image_exchange_test import COLORS, manifest, png, require


def compare(src, dst):
    a, b = src["observed"], dst["observed"]
    hashes = {name: hashlib.sha256(png(rgb)).hexdigest() for name, rgb in COLORS.items()}
    require(hashes == {k: v["sha256"] for k, v in src["sources"].items()}, "source colors")
    require(src["source_preserved"] and "MISSING_TEXTURE" in src["missing"]
            and src["counts"]["missing_tiles"] == 2 and src["counts"]["missing_images"] == 1,
            "off-page check or source changed")
    probe = src["packed_probe"]["tiles"]
    require(probe["packed"] == 2 and probe["items"][0]["number"] == 1011, "packed tile probe")
    require(len(a["rows"]) == 5 and len(a["faces"]) == 4 and not a["blockers"], "source coverage")
    require(any(r["connection"] == "POSSIBLE" and r["file"] == "Inner.png" for r in a["rows"]),
            "missing node group")
    require(any(r["tiles"] and r["tiles"]["exists"] == 2 for r in a["rows"]), "missing UDIM")

    def bases(data, material):
        return [r["rgb"] for r in data["rows"] if r["material"] == material and
                r["connection"] == "OUTPUT" and "Base Color" in r["targets"] and r["space"] == "sRGB"]

    require(bases(a, "BT_Packed") == [[0, 1, 0]] and bases(a, "BT_External") == [[1, 0, 0]]
            and bases(b, "BT_External") == [[1, 0, 0]], "base color control")
    tile_rows = [r for r in b["rows"] if r["material"].startswith("BT_Tiles")]
    tiles = [t["number"] for r in tile_rows if r["tiles"] for t in r["tiles"]["items"]
             if t["status"] in ("EXISTS", "PACKED")]
    available = {v["sha256"] for v in dst["files"].values()}
    for row in b["rows"]:
        available.update(row["packed_hashes"].values())
    faces = {name.split(".")[0]: uv for name, uv in b["faces"]}
    require(len(faces) == len(b["faces"]) == 4 and set(faces) == set(dict(a["faces"])), "face assignment")
    return dict(external_base=True, packed_base=bases(b, "BT_Packed") == [[0, 1, 0]],
                group_direct_rgb=bases(b, "BT_Group"),
                rough_pixels=[r["rgb"] for r in b["rows"] if r["material"] == "BT_Group"
                              and r["space"] == "Non-Color"],
                readable_tiles=tiles, tile_pixels=[r["rgb"] for r in tile_rows],
                matching_png=sorted(k for k, h in hashes.items() if h in available),
                changed_face_uv=[name for name, uv in a["faces"] if faces[name] != uv],
                missing=[r["material"] for r in b["rows"] if r["status"] == "MISSING"],
                blockers=b["blockers"])


def review(folder):
    folder = Path(folder).resolve(strict=True)
    src, dst, result = [json.loads((folder/name).read_bytes())
                        for name in ("export.json", "import.json", "result.json")]
    fmt = src["format"]
    require(src["ok"] and dst["ok"] and src["mode"] == "export" and dst["mode"] == "import"
            and fmt == dst["format"] == result["format"] and src["build"] == dst["build"]
            and src["observed"] == result["source"] and dst["observed"] == result["receiver"],
            "inconsistent receipts")
    require(src["files"] == dst["files"] == manifest(folder/"assets", fmt), "transport changed")
    require(all(not (folder/(name+".png")).exists() for name in COLORS), "unexpected source file")
    return compare(src, dst)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder")
    print(json.dumps(review(parser.parse_args().folder), indent=2))
