"""在工厂场景中建立同一网格的两个深度层及两张独立透明遮罩。"""

from math import cos, radians, sin
from pathlib import Path
import sys


_CORNERS = ((-1, -1), (1, -1), (1, 1), (-1, 1))


def setup(bpy, cfg):
    mesh = cfg[1].data
    mesh.clear_geometry()
    mesh.from_pydata([(x, y, z) for z in (0, 1) for x, y in _CORNERS], [],
                     [(0, 1, 2, 3), (4, 5, 6, 7)])
    uv = mesh.uv_layers.get("Atlas") or mesh.uv_layers.new(name="Atlas")
    for loop in mesh.loops:
        x, y = _CORNERS[loop.vertex_index % 4]
        uv.uv[loop.index].vector = ((x+1)/2, (y+1)/2)
    mesh.update()
    image = bpy.data.images.new("Second cutout", 16, 16, alpha=True, float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    image.pixels.foreach_set([v for y in range(16) for x in range(16)
                              for v in (0., 0., 0., float(y % 4 == 1))])
    image.update()
    tree = cfg[3].data.materials[0].node_tree
    mix = next(n for n in tree.nodes if n.type == "MIX_SHADER")
    mapping = tree.nodes.new("ShaderNodeUVMap")
    mapping.uv_map = "Atlas"
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image, tex.name, tex.extension = image, "Second", "REPEAT"
    clip = tree.nodes.new("ShaderNodeMath")
    clip.operation, clip.inputs[1].default_value = "GREATER_THAN", .45
    tree.links.new(mapping.outputs[0], tex.inputs[0])
    tree.links.new(tex.outputs["Alpha"], clip.inputs[0])
    tree.links.new(clip.outputs[0], mix.inputs[0])
    cfg[4].append(tex)


def position(cfg, angle, params):
    obj = cfg[1]
    obj.rotation_euler.y = 0.
    obj.scale = (1., 1., 1.)
    a = radians(angle)
    back = [(.76*x*cos(a), .76*y, -.76*x*sin(a)) for x, y in _CORNERS]
    front = [(.42+.25*x, .25*y, .22*cfg[0].location.z) for x, y in _CORNERS]
    for vert, pos in zip(obj.data.vertices, back+front, strict=True):
        vert.co = pos
    obj.data.update()
    params["cutouts"][1] = dict(uid=cfg[3].session_uid, slot=0, mode="CLIP", layer="Atlas",
                                node="Second", filter="BASE", threshold=.45)


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from blender_atlas_strata import main

    main(__file__, stack=sys.modules[__name__])
