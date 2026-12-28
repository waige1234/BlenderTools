"""仅使用干净副本中的运行包，在独立工厂进程交替测量相同的三项读取。"""

from collections import Counter
import json
import os
from pathlib import Path
import sys
from time import perf_counter_ns as clock


def native(count):
    scene, layer = bpy.context.scene, bpy.context.view_layer
    first = dict(scene=scene.name, layer=layer.name, frame=scene.frame_current, mode=bpy.context.mode,
                 types=dict(Counter(o.type for o in scene.objects)))

    def page(blocks, describe):
        rows = sorted(blocks, key=lambda o: (o.name, o.session_uid))
        offset, limit = count//2, spec.PAGE
        stop = offset+limit
        more = stop < len(rows)
        return dict(total=len(rows), offset=offset, limit=limit, next_offset=stop if more else None,
                    truncated=more, items=[describe(o) for o in rows[offset:stop]])

    second = dict(scope="SCENE", **page((o for o in scene.objects if o.type == "MESH"),
                                       lambda o: dict(name=o.name, type=o.type, data=o.data.name)))
    mesh = layer.objects.active.data
    owners = page((o for o in bpy.data.objects if o.data == mesh),
                  lambda o: dict(name=o.name, uid=o.session_uid, library_uid=o.library.session_uid if o.library else None))
    third = dict(vertices=len(mesh.vertices), edges=len(mesh.edges), polygons=len(mesh.polygons),
                 users=mesh.users, shared=owners["total"] > 1, objects=owners)
    return [dict(ok=True, data=x) for x in (first, second, third)]


def run_route(name, count, steps):
    if name == "rna":
        return native(count)
    if name == "shortcut":
        return [getattr(bt, x["tool"])(**x["args"]) for x in steps]
    if name == "call":
        return [bt.call(x["tool"], **x["args"]) for x in steps]
    if name == "batch":
        return [bt.batch(steps)]
    raise ValueError(name)


def state():
    return dict(context=fx.snapshot(), digest=spec.digest(snapshot()))


def measure(count):
    steps, rows = spec.workload(count), []
    before = state()
    data = [x["data"] for x in native(count)]
    spec.check_data(data, count)
    expected = {k: spec.envelopes(data, k) for k in spec.ROUTES}
    for i in range(-spec.WARMUP, spec.ROUNDS):
        for route in spec.order(i):
            start = clock()
            reply = run_route(route, count, steps)
            middle = clock()
            size = sum(len(spec.encode(x)) for x in reply)
            end = clock()
            check(reply == expected[route], "inconsistent "+route)
            if i >= 0:
                rows.append(dict(round=i, route=route, ns=middle-start, encode_ns=end-middle,
                                 bytes=size, digest=spec.digest(reply)))
    after = state()
    check(before == after, "benchmark changed context")
    return dict(count=count, steps=steps, data=data, before=before, after=after, records=rows)


def minimal():
    before = state()
    scene = success(bt.scene())
    objects = success(bt.objects())
    mesh = success(bt.mesh())
    batch = bt.batch([{"tool": "scene"}, {"tool": "objects"}, {"tool": "mesh"}])
    check(batch["ok"] and [row["data"] for row in batch["results"]] == [scene, objects, mesh], "minimal batch")
    audit = success(bt.compatibility())
    check(state() == before, "minimal calls changed context")
    return dict(scene=scene["scene"], objects=objects["total"], active=scene["active"]["name"],
                vertices=mesh["vertices"], triangles_excluded="triangles" not in mesh,
                batch=batch["completed"], reference_match=audit["reference_match"], tools=len(bt.catalog()))


def exercise(report, root):
    check(bpy.context.mode == "OBJECT" and bpy.context.object.name == "Cube"
          and len(bpy.data.objects) == 3 and bpy.context.object.data.users == 1, "factory fixture")
    report["minimal"] = minimal()
    path = root/"baseline.blend"
    report["baseline"] = fx.store(path)
    fx.reopen(path, report["baseline"])
    report["original"] = fx.snapshot()
    report["samples"] = []
    try:
        for count in spec.SIZES:
            mesh = bpy.context.object.data
            for i in range(mesh.users, count):
                obj = bpy.data.objects.new(f"共享_{i:04d}", mesh)
                bpy.context.scene.collection.objects.link(obj)
            bpy.context.view_layer.update()
            report["samples"].append(measure(count))
    finally:
        fx.reopen(path, report["baseline"])
        report["restored"] = fx.snapshot()
    check(report["original"] == report["restored"], "factory recovery")


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent/"tools")]
    from blender_phase_one import check, success, destination, snapshot, digest
    import blender_physics as fx
    import delivery_metrics as spec

    del sys.path[:2]
    root = destination(__file__)
    check(Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"profile", "profile")
    package = (root.parents[1]/"runtime"/"BlenderTools").resolve(strict=True)
    check(not any(k == "BlenderTools" or k.startswith("BlenderTools.") for k in sys.modules), "module cached")
    sys.path.insert(0, str(package.parent))
    start = clock()
    try:
        import BlenderTools as bt
    finally:
        sys.path.pop(0)
    elapsed = clock()-start
    imported = [m for k, m in sys.modules.items() if k == "BlenderTools" or k.startswith("BlenderTools.")]
    check(all(Path(m.__file__).resolve().parent == package for m in imported), "wrong runtime")
    fx.bpy, fx.check, fx.digest = bpy, check, digest
    report = dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), version=bpy.app.version_string,
                  python=sys.version.split()[0], import_ns=elapsed, modules=len(imported), isolated=True)
    exercise(report, root)
    check(all(Path(m.__file__).resolve().parent == package for k, m in sys.modules.items()
              if k == "BlenderTools" or k.startswith("BlenderTools.")), "late import outside runtime")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, ensure_ascii=False, allow_nan=False)
