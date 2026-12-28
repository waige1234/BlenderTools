"""由交付审计器用独立、禁用 site 的 Python 执行。只导入候选运行包。"""

import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import sys
from time import perf_counter_ns as clock


def require(test, message):
    if not test:
        raise RuntimeError(message)


def main(root):
    require(sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode, "use -I -S -B")
    require(not any(k in sys.modules for k in ("BlenderTools", "bpy", "bmesh")), "preloaded")
    sys.path.insert(0, str(root))
    start = clock()
    import BlenderTools as bt
    elapsed = clock()-start
    catalog = bt.catalog()
    require(len(catalog) == len({r["name"] for r in catalog}) > 0, "catalog")
    for row in catalog:
        name = row["name"]
        doc = bt.help(name)
        require(doc["signature"] == row["signature"] and doc["read_only"] == row["read_only"], "metadata")
        sys.argv = ["BlenderTools", "help", name]
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            try:
                runpy.run_module("BlenderTools", run_name="__main__")
            except SystemExit as exc:
                require(exc.code == 0, "CLI error")
        require(json.loads(stream.getvalue()) == doc, "CLI help mismatch "+name)
    for result in (bt.scene(), bt.call("scene"), bt.batch([{"tool": "scene"}])):
        require(not result["ok"] and result["error"]["code"] == "NO_HOST", "offline guard")
    loaded = [m for k, m in sys.modules.items() if k == "BlenderTools" or k.startswith("BlenderTools.")]
    require(all(Path(m.__file__).resolve().parent == root/"BlenderTools" for m in loaded), "wrong package")
    require("bpy" not in sys.modules and "bmesh" not in sys.modules, "unexpected host")
    print(json.dumps(dict(python=sys.version.split()[0], pid=os.getpid(), isolated=True,
                          modules=len(loaded), import_ns=elapsed, guards=3, catalog=catalog, mesh=bt.help("mesh"))))


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
