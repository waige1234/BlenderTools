"""仅用于新建工厂后台。点缓存操作只针对本进程新建的模拟样例。"""

import json
import os
from pathlib import Path
import sys


def extra(scene):
    def mesh(name, verts, faces):
        data = bpy.data.meshes.new(name)
        data.from_pydata(verts, [], faces)
        data.update()
        obj = bpy.data.objects.new(name, data)
        scene.collection.objects.link(obj)
        return obj

    sheet = mesh("Sheet", [(3+x/4, y/4, 2) for y in range(5) for x in range(5)],
                 [(i, i+1, i+6, i+5) for i in range(20) if i % 5 != 4])
    sheet.vertex_groups.new(name="Pin").add(list(range(5)), 1, "REPLACE")
    cloth = sheet.modifiers.new("Fabric", "CLOTH")
    cloth.settings.vertex_group_mass = "Pin"
    cloth.point_cache.frame_end = 32

    patch = mesh("Patch", [(6, 0, 0), (7, 0, 0), (7, 1, 0), (6, 1, 0)], [(0, 1, 2, 3)])
    ps = patch.modifiers.new("Fibers", "PARTICLE_SYSTEM").particle_system
    ps.settings.type = "HAIR"
    ps.settings.count = 12
    ps.settings.hair_length = .8
    ps.settings.hair_step = 3
    ps.seed = 7

    hair = bpy.data.hair_curves.new("Guides")
    hair.add_curves([3, 3])
    for i, p in enumerate(hair.points):
        p.position = (6.2+i//3*.4, .5, i%3*.4)
    hair.surface = patch
    scene.collection.objects.link(bpy.data.objects.new("Guides", hair))

    sim = mesh("Zone", [(0, 0, 0)], [])
    mod = sim.modifiers.new("Sim", "NODES")
    group = bpy.data.node_groups.new("Zone", "GeometryNodeTree")
    for io in ("INPUT", "OUTPUT"):
        group.interface.new_socket(name="Geometry", in_out=io, socket_type="NodeSocketGeometry")
    nodes = group.nodes
    start = nodes.new("GeometryNodeSimulationInput")
    end = nodes.new("GeometryNodeSimulationOutput")
    start.pair_with_output(end)
    group.links.new(nodes.new("NodeGroupInput").outputs[0], start.inputs["Geometry"])
    shift = nodes.new("GeometryNodeSetPosition")
    shift.inputs["Offset"].default_value = (.125, 0, 0)
    group.links.new(start.outputs["Geometry"], shift.inputs["Geometry"])
    group.links.new(shift.outputs["Geometry"], end.inputs["Geometry"])
    group.links.new(end.outputs["Geometry"], nodes.new("NodeGroupOutput").inputs[0])
    mod.node_group = group


def cube(name, z, size):
    c = bpy.context
    check(bpy.ops.mesh.primitive_cube_add.poll(), "mesh context")
    check(bpy.ops.mesh.primitive_cube_add(size=size, location=(0, 0, z)) == {"FINISHED"}, "cube")
    a = c.object
    a.name = name
    check(bpy.ops.rigidbody.object_add.poll(), "rigid context")
    check(bpy.ops.rigidbody.object_add() == {"FINISHED"}, "rigid body")
    a.rigid_body.collision_shape = "BOX"
    return a


def snapshot():
    c = bpy.context
    s = c.scene
    world = s.rigidbody_world
    caches = [world.point_cache] if world else []
    caches += [m.point_cache for o in s.objects for m in o.modifiers if m.type == "CLOTH"]
    caches += [p.point_cache for o in s.objects for p in o.particle_systems]
    return dict(scene=s.name, frame=[s.frame_current, s.frame_subframe], mode=c.mode,
                layer=c.view_layer.name, active=c.object.name if c.object else None,
                selected=sorted(x.name for x in c.selected_objects), dirty=bpy.data.is_dirty,
                objects=sorted(o.name for o in s.objects),
                counts=[len(getattr(bpy.data, k)) for k in ("scenes", "objects", "meshes", "node_groups",
                                                           "particles", "hair_curves", "collections")],
                caches=[(p.point_caches.active_index, len(p.point_caches), p.is_baked, p.is_baking,
                         p.is_outdated, p.is_frame_skip, p.info) for p in caches])


def inspect(scene, key, report):
    before = snapshot()
    ball = scene.objects["BallTest"]
    sheet = scene.objects["Sheet"]
    caches = success(bt.simulation_caches())
    check(success(bt.simulation_caches(object_uid=ball.session_uid))["items"] == caches["items"][:1],
          "world owner")
    check(success(bt.simulation_caches(limit=1, offset=1))["items"] == caches["items"][1:2], "page")
    body = success(bt.simulation_result(object_uid=ball.session_uid))
    cloth = success(bt.simulation_result(object_uid=sheet.session_uid, limit=25))
    zone = success(bt.simulation_result(object_uid=scene.objects["Zone"].session_uid))
    dep = bpy.context.view_layer.depsgraph
    check(body["location"] == list(ball.evaluated_get(dep).matrix_world.translation), "body result")
    evaluated = sheet.evaluated_get(dep)
    check([p["world"] for p in cloth["items"]] ==
          [list(evaluated.matrix_world @ v.co) for v in evaluated.data.vertices], "sheet result")
    check(success(bt.simulation_caches()) == caches, "cache query changed state")
    check(snapshot() == before, "query changed state")
    zone_x = zone["items"][0]["world"][0] if zone["total"] else None
    report[key] = dict(before=before, caches=caches["items"], z=body["location"][2], zone_x=zone_x,
                       original=ball.location.z, vertices=[p["world"] for p in cloth["items"]])
    print(key, body["location"][2], cloth["items"][-1]["world"], before["caches"], flush=True)


def store(path):
    check(not path.exists() and bpy.ops.wm.save_as_mainfile.poll(), "save")
    check(bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True) == {"FINISHED"}, "copy")
    return digest(path)


def reopen(path, signature):
    check(path.is_file() and digest(path) == signature and bpy.ops.wm.open_mainfile.poll(), "input")
    check(bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False) == {"FINISHED"}, "load")
    return bpy.context.scene


def strands(scene):
    owner = scene.objects["Patch"]
    before = snapshot()
    data = success(bt.simulation_result(object_uid=owner.session_uid, particle_system="Fibers", limit=20))
    check(snapshot() == before, "hair query")
    return data["items"]


def build(scene):
    scene.frame_end = 32
    scene.render.fps = 24
    floor = cube("FloorTest", -2, 4)
    floor.rigid_body.type = "PASSIVE"
    cube("BallTest", 2, 1)
    scene.rigidbody_world.point_cache.frame_end = 32
    extra(scene)
    mod = scene.objects["Sheet"].modifiers["Fabric"]
    mod.point_cache.name = "Spare"
    with bpy.context.temp_override(point_cache=mod.point_cache):
        check(bpy.ops.ptcache.add.poll() and bpy.ops.ptcache.add() == {"FINISHED"}, "cloth slot")
    mod.point_cache.name = "Live"
    mod.point_cache.use_disk_cache = False
    mod.point_cache.frame_end = 32
    scene.frame_set(1)


def test(root):
    base = snapshot()
    original = root/"original.blend"
    saved = root/"simulation.blend"
    initial = store(original)
    scene = bpy.data.scenes.new("BT_Physics")
    bpy.context.window.scene = scene
    tools = ["physics", "cloth", "hair", "simulation_caches"]
    before = snapshot()
    empty = bt.batch([dict(tool=k) for k in tools])
    check(empty["ok"] and all(not r["data"]["total"] for r in empty["results"]), empty)
    check(snapshot() == before, "empty scene changed")
    build(scene)
    before = snapshot()
    setup = {k: success(bt.call(k)) for k in tools}
    guides = success(bt.simulation_result(object_uid=scene.objects["Guides"].session_uid))
    check(snapshot() == before, "query changed settings")
    states = {}
    check(guides["total"] == 6, "guides")
    check(setup["simulation_caches"]["total"] == 5, "cache slots")
    for seed in (7, 19, 7):
        scene.objects["Patch"].particle_systems[0].seed = seed
        scene.frame_set(1)
        strands(scene)
    scene.frame_set(16)
    inspect(scene, "jump16", states)
    reopen(original, initial)
    check(snapshot() == base, "jump cleanup")
    scene = bpy.data.scenes.new("BT_Physics")
    bpy.context.window.scene = scene
    build(scene)
    setup = {k: success(bt.call(k)) for k in tools}
    guides = success(bt.simulation_result(object_uid=scene.objects["Guides"].session_uid))
    seeds = []
    for seed in (7, 19, 7):
        scene.objects["Patch"].particle_systems[0].seed = seed
        scene.frame_set(1)
        seeds.append(strands(scene))
    inspect(scene, "start", states)
    for frame in range(2, 33):
        scene.frame_set(frame)
        if frame in (8, 16, 32):
            inspect(scene, "step"+str(frame), states)
    scene.frame_set(8)
    inspect(scene, "replay", states)
    scene.frame_set(1)
    pre = success(bt.simulation_caches())["items"]
    check(all(not (row["use_disk_cache"] or row["use_external"] or row["is_baked"])
              for row in pre if row["model"] == "POINT_CACHE"), "unknown cache")
    calls = []
    for kind in ("body", "cloth"):
        pc = (scene.rigidbody_world.point_cache if kind == "body"
              else scene.objects["Sheet"].modifiers["Fabric"].point_cache)
        print(kind, pc.name, pc.is_baked, pc.use_disk_cache, pc.use_external, flush=True)
        check(not pc.use_disk_cache and not pc.use_external, "private internal only")
        if pc.is_baked:
            check(kind == "cloth" and calls == ["body"], "unexpected existing bake")
            continue
        calls.append(kind)
        with bpy.context.temp_override(point_cache=pc):
            check(bpy.ops.ptcache.bake.poll() and bpy.ops.ptcache.bake(bake=True) == {"FINISHED"}, "bake")
        check(pc.is_baked, "host did not bake")
    for frame in (32, 8):
        scene.frame_set(frame)
        inspect(scene, "baked"+str(frame), states)
    signature = store(saved)
    scene = reopen(saved, signature)
    for frame in (32, 8, 16):
        scene.frame_set(frame)
        inspect(scene, "reload"+str(frame), states)
    check(signature == digest(saved), "changed file")
    reopen(original, initial)
    restored = snapshot()
    check(restored == base, (restored, base))
    return dict(base=base, after=restored, restored=True, empty=empty["completed"], calls=calls,
                setup=setup, states=states, seeds=seeds, guides=guides, files=[initial, signature])


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from blender_phase_one import check, destination, digest, success
    root = destination(__file__)
    check(Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"profile", "profile")
    data = test(root)
    data.update(pid=os.getpid(), build=bpy.app.build_hash.decode(), version=bpy.app.version_string)
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(data, stream, allow_nan=False)
