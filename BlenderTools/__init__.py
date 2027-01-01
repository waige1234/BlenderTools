"""BlenderTools 公共入口。导入、查询签名和参数预检均不加载 bpy。"""

from collections import ChainMap
from copy import deepcopy
import inspect
import json
import threading

from ._core import QueryError, check_time, time_budget
from ._geometry import SOURCES
from ._delivery_check import delivery_check
from ._uv_overlap import OVERLAP_DEFAULT_FIELDS, OVERLAP_FIELDS, uv_overlaps
from ._uv_self_overlap import SELF_OVERLAP_DEFAULT_FIELDS, SELF_OVERLAP_FIELDS, uv_self_overlaps
from ._render import cameras, lights, render_settings, world_environment
from ._compositor_edit import plan_compositor_edit
from ._geometry_input_edit import plan_geometry_input_edit
from ._compositor import compositor, compositor_nodes, compositor_sockets
from ._compositor_outputs import compositor_outputs
from ._geometry_nodes import geometry_nodes, geometry_inputs
from ._geometry_result import geometry_instances, geometry_result
from ._geometry_attributes import COMPONENTS, DOMAINS, geometry_attributes
from ._queries import DEFAULT_FIELDS, FIELDS, OBJECT_TYPES, QUERIES
from ._modifiers import MODIFIER_DEFAULT_FIELDS, MODIFIER_FIELDS, modifiers
from ._plans import PLANNERS, _STATIC_INPUTS
from ._changes import WRITES
from ._bake import plan_bake
from ._bake_state import plan_bake_execution
from ._bake_execute import bake, finish_bake, restore_bake, resume_bake
from ._physics import physics, cloth, hair, simulation_result
from ._cache_preflight import plan_cache_impact, plan_cache_invalidation
from ._cache_package import cache_manifest, cache_package, cache_slots_manifest
from . import _animation_check, _assets, _compatibility, _regression, _rig_check, _tasks
from ._cache_playback import plan_cache_playback
from ._cache_repair import plan_cache_repair, repair_cache_copy, restore_cache_copy
from ._simulation_caches import simulation_caches
from ._viewports import viewports
from ._viewport_edit import plan_viewport, apply_viewport, restore_viewport
from ._sequence_plan import plan_render_sequence
from ._sequence import render_sequence, restore_sequence
from ._still import plan_render_still, render_still, restore_still
from ._repair import MESH_PLANNERS
from ._uv_pack import plan_uv_pack
from ._atlas_edges import atlas_edges
from ._atlas_limits import MAX_PIXELS
from ._atlas_mipmaps import atlas_mipmaps
from ._atlas_spacing import atlas_spacing
from ._atlas_camera import atlas_projection
from ._curves import CURVE_DEFAULT_FIELDS, CURVE_FIELDS, curve, curve_points
from ._curve_edit import plan_curve_edit
from ._sculpt import SCULPT_FIELDS, sculpt
from ._sculpt_edit import plan_sculpt_edit
from ._armature import ARMATURE_DEFAULT_FIELDS, ARMATURE_FIELDS, armature, bone_collections
from ._constraints import CONSTRAINT_DEFAULT_FIELDS, CONSTRAINT_FIELDS, constraints
from . import _constraint_dependencies as _constraint_deps
from ._constraint_edit import plan_constraint_edit
from ._keyframe_edit import plan_keyframe_edit
from ._nla_time import nla_time
from ._nla_mix import nla_contributions
from ._nla_edit import plan_nla_edit
from ._retarget import plan_retarget, retarget_motion
from ._transfer import plan_retarget_transfer
from ._support_edit import plan_adaptive_support, plan_support_edit, plan_support_ik
from ._pose import POSE_DEFAULT_FIELDS, POSE_FIELDS, POSE_SPACES, pose_bones
from ._pose_dependencies import DEPENDENCY_DEFAULT_FIELDS, DEPENDENCY_FIELDS, pose_dependencies
from ._pose_edit import plan_pose_edit
from ._bindings import BINDING_DEFAULT_FIELDS, BINDING_FIELDS, bindings
from ._weight_edit import plan_weight_edit
from ._shape_keys import SHAPE_FIELDS, SHAPE_DEFAULT_FIELDS, shape_keys
from ._shape_drivers import DRIVER_FIELDS, DRIVER_DEFAULT_FIELDS, shape_drivers
from ._shape_edit import plan_shape_edit
from . import _animation, _fcurves, _nla
from ._exchange import plan_export
from ._clip_exchange import plan_clip_exchange, export_clips, restore_exchange
from ._clip_conform import plan_clip_conform, conform_clip, restore_clip
from ._exchange_clips import plan_animation_export
from ._exchange_materials import material_dependencies
from ._material_edit import plan_material_edit, plan_texture_edit, plan_udim_edit
from ._udim import udim_tiles
from ._textures import texture_dependencies
from ._materials import material_slots, material_users
from ._shaders import TARGETS as SHADER_TARGETS, shader_instances, shader_nodes, shader_sockets
from ._exchange_formats import AXES, FORMATS, SCOPES, exchange_formats
from ._weights import (GROUP_KINDS, WEIGHT_DEFAULT_FIELDS, WEIGHT_FIELDS, WEIGHT_ISSUES,
                       weight_groups, weights)

QUERIES["modifiers"] = modifiers
_GEOMETRY_QUERIES = dict(geometry_nodes=geometry_nodes, geometry_inputs=geometry_inputs,
                         geometry_attributes=geometry_attributes, geometry_instances=geometry_instances,
                         geometry_result=geometry_result)
QUERIES.update(_GEOMETRY_QUERIES)
_COMPOSITOR_QUERIES = dict(compositor=compositor, compositor_nodes=compositor_nodes,
                           compositor_sockets=compositor_sockets, compositor_outputs=compositor_outputs)
QUERIES.update(_COMPOSITOR_QUERIES)
_RENDER_QUERIES = dict(cameras=cameras, lights=lights, world_environment=world_environment,
                       render_settings=render_settings)
QUERIES.update(_RENDER_QUERIES)
_PHYSICS_QUERIES = dict(physics=physics, cloth=cloth, hair=hair, simulation_caches=simulation_caches,
                        simulation_result=simulation_result)
QUERIES.update(_PHYSICS_QUERIES)
_CACHE_PLANS = dict(plan_cache_impact=plan_cache_impact, plan_cache_invalidation=plan_cache_invalidation)
QUERIES.update(_CACHE_PLANS)
QUERIES.update(cache_manifest=cache_manifest, cache_slots_manifest=cache_slots_manifest,
               cache_package=cache_package, plan_cache_repair=plan_cache_repair,
               plan_cache_playback=plan_cache_playback)
_PACKAGE_TOOLS = {"cache_manifest", "cache_slots_manifest", "cache_package", "plan_cache_repair",
                  "plan_cache_playback", "repair_cache_copy", "restore_cache_copy"}
QUERIES["plan_bake_execution"] = plan_bake_execution
QUERIES.update(viewports=viewports, plan_viewport=plan_viewport, plan_bake=plan_bake)
QUERIES["plan_render_sequence"] = plan_render_sequence
QUERIES["plan_render_still"] = plan_render_still
QUERIES["plan_clip_exchange"] = plan_clip_exchange
QUERIES["plan_clip_conform"] = plan_clip_conform
WRITES = dict(WRITES, repair_cache_copy=repair_cache_copy, restore_cache_copy=restore_cache_copy,
              bake=bake, finish_bake=finish_bake, restore_bake=restore_bake, resume_bake=resume_bake,
              apply_viewport=apply_viewport, restore_viewport=restore_viewport,
              render_sequence=render_sequence, restore_sequence=restore_sequence,
              render_still=render_still, restore_still=restore_still,
              export_clips=export_clips, restore_exchange=restore_exchange,
              conform_clip=conform_clip, restore_clip=restore_clip)
QUERIES.update(exchange_formats=exchange_formats, plan_export=plan_export,
               material_dependencies=material_dependencies, plan_animation_export=plan_animation_export)
_MATERIAL_QUERIES = dict(material_slots=material_slots, material_users=material_users,
                         texture_dependencies=texture_dependencies, udim_tiles=udim_tiles,
                         shader_instances=shader_instances,
                         shader_nodes=shader_nodes, shader_sockets=shader_sockets)
QUERIES.update(_MATERIAL_QUERIES)
QUERIES.update(curve=curve, curve_points=curve_points)
QUERIES["sculpt"] = sculpt
FIELDS["sculpt"] = SCULPT_FIELDS
QUERIES.update(armature=armature, bone_collections=bone_collections, pose_bones=pose_bones,
               constraints=constraints)
FIELDS.update(ARMATURE_FIELDS, pose_bones=POSE_FIELDS, constraints=CONSTRAINT_FIELDS)
DEFAULT_FIELDS.update(ARMATURE_DEFAULT_FIELDS, pose_bones=POSE_DEFAULT_FIELDS,
                      constraints=CONSTRAINT_DEFAULT_FIELDS)
QUERIES["pose_dependencies"] = pose_dependencies
FIELDS["pose_dependencies"] = DEPENDENCY_FIELDS
DEFAULT_FIELDS["pose_dependencies"] = DEPENDENCY_DEFAULT_FIELDS
QUERIES["constraint_dependencies"] = _constraint_deps.constraint_dependencies
FIELDS["constraint_dependencies"] = _constraint_deps.DEPENDENCY_FIELDS
DEFAULT_FIELDS["constraint_dependencies"] = _constraint_deps.DEPENDENCY_DEFAULT_FIELDS
QUERIES.update(bindings=bindings, weight_groups=weight_groups, weights=weights)
FIELDS.update(WEIGHT_FIELDS, bindings=BINDING_FIELDS)
DEFAULT_FIELDS.update(WEIGHT_DEFAULT_FIELDS, bindings=BINDING_DEFAULT_FIELDS)
QUERIES.update(shape_keys=shape_keys, shape_drivers=shape_drivers)
FIELDS.update(shape_keys=SHAPE_FIELDS, shape_drivers=DRIVER_FIELDS)
DEFAULT_FIELDS.update(shape_keys=SHAPE_DEFAULT_FIELDS, shape_drivers=DRIVER_DEFAULT_FIELDS)
PLANNERS.update(MESH_PLANNERS)
PLANNERS["plan_uv_pack"] = plan_uv_pack
PLANNERS["plan_material_edit"] = plan_material_edit
PLANNERS["plan_texture_edit"] = plan_texture_edit
PLANNERS["plan_udim_edit"] = plan_udim_edit
PLANNERS["plan_compositor_edit"] = plan_compositor_edit
PLANNERS["plan_geometry_input_edit"] = plan_geometry_input_edit
PLANNERS["plan_curve_edit"] = plan_curve_edit
PLANNERS["plan_sculpt_edit"] = plan_sculpt_edit
PLANNERS["plan_weight_edit"] = plan_weight_edit
PLANNERS["plan_shape_edit"] = plan_shape_edit
PLANNERS["plan_pose_edit"] = plan_pose_edit
PLANNERS["plan_constraint_edit"] = plan_constraint_edit
PLANNERS["plan_keyframe_edit"] = plan_keyframe_edit
PLANNERS["plan_nla_edit"] = plan_nla_edit
PLANNERS["plan_retarget_transfer"] = plan_retarget_transfer
PLANNERS["plan_support_edit"] = plan_support_edit
PLANNERS["plan_adaptive_support"] = plan_adaptive_support
PLANNERS["plan_support_ik"] = plan_support_ik
QUERIES.update(PLANNERS)
# 结构核对和运动对照仍是独立查询，只有单独的传递计划可交给 model。
QUERIES.update(plan_retarget=plan_retarget, retarget_motion=retarget_motion)
DEFAULT_FIELDS["curve"] = CURVE_DEFAULT_FIELDS
FIELDS.update(CURVE_FIELDS)
DEFAULT_FIELDS["modifiers"] = MODIFIER_DEFAULT_FIELDS
FIELDS["modifiers"] = MODIFIER_FIELDS

QUERIES.update(animation=_animation.animation, actions=_animation.actions, action_slots=_animation.action_slots,
               action_bindings=_animation.action_bindings, fcurves=_fcurves.fcurves, keyframes=_fcurves.keyframes,
               nla_tracks=_nla.nla_tracks, nla_strips=_nla.nla_strips,
               nla_time=nla_time, nla_contributions=nla_contributions)
FIELDS.update(_animation.ACTION_FIELDS)
FIELDS.update(_fcurves.CURVE_FIELDS)
FIELDS.update(_nla.NLA_FIELDS)
DEFAULT_FIELDS.update(_animation.ACTION_DEFAULT_FIELDS)
DEFAULT_FIELDS.update(_fcurves.CURVE_DEFAULT_FIELDS)
DEFAULT_FIELDS.update(_nla.NLA_DEFAULT_FIELDS)

_TASK_TOOLS = {"start_task", "task_status", "advance_task", "cancel_task", "task_result", "release_task"}
QUERIES["compatibility"] = _compatibility.compatibility
QUERIES["quality_regression"] = _regression.quality_regression
QUERIES["asset_check"] = _assets.asset_check
QUERIES.update(delivery_check=delivery_check, uv_overlaps=uv_overlaps)
QUERIES["atlas_edges"] = atlas_edges
QUERIES["atlas_mipmaps"] = atlas_mipmaps
QUERIES["atlas_spacing"] = atlas_spacing
QUERIES["atlas_projection"] = atlas_projection
QUERIES["uv_self_overlaps"] = uv_self_overlaps
FIELDS["uv_self_overlaps"] = SELF_OVERLAP_FIELDS
DEFAULT_FIELDS["uv_self_overlaps"] = SELF_OVERLAP_DEFAULT_FIELDS
FIELDS["uv_overlaps"] = OVERLAP_FIELDS
DEFAULT_FIELDS["uv_overlaps"] = OVERLAP_DEFAULT_FIELDS
QUERIES["rig_check"] = _rig_check.rig_check
QUERIES["animation_check"] = _animation_check.animation_check
_QUALITY_RULES = {"asset_check": _assets.DEFAULTS, "rig_check": _rig_check.DEFAULTS,
                  "animation_check": _animation_check.DEFAULTS}
QUERIES.update(task_status=_tasks.task_status, task_result=_tasks.task_result)
WRITES.update(start_task=_tasks.start_task, advance_task=_tasks.advance_task,
              cancel_task=_tasks.cancel_task, release_task=_tasks.release_task)
_TOOLS = ChainMap(WRITES, QUERIES)
__all__ = ["catalog", "help", "call", "batch", *_TOOLS]
_DEFAULT_TIMEOUT = 5.0
_MAX_STEPS = 32
_EXAMPLES = {
    **{k: {"run_id": "audit_1"} for k in _TASK_TOOLS},
    "compatibility": {},
    "delivery_check": {"limit": 5, "max_triangles": 5000},
    "atlas_projection": {"uid": 1, "layer": "UVMap", "image_size": [128, 128], "probes": [[0, 0]]},
    "atlas_spacing": {"image_size": [512, 512], "levels": [2, 2.5]},
    "atlas_mipmaps": {"path": "/path/atlas.png", "profile": "<同一次烘焙的图集覆盖回执>", "levels": [1, 2]},
    "atlas_edges": {"path": "/path/atlas.png", "profile": "<bake 回执中的 data.atlas.edge_check.profile>"},
    "uv_self_overlaps": {"limit": 5, "fields": ["layer", "complete", "total", "items"]},
    "uv_overlaps": {"limit": 5, "fields": ["layer", "complete", "total", "unexpected", "items"]},
    "quality_regression": {"cases": [{"tool": "asset_check", "expect": "PASS"}]},
    "animation_check": {"format": "GLB", "receiver_fps": 30, "rules": {"max_receiver_collisions": 0}},
    "rig_check": {"rules": {"unit_system": "METRIC", "unit_scale": 1, "max_depth": 64}},
    "asset_check": {"rules": {"max_triangles": 5000, "max_slots": 4, "max_mesh_objects": 1}},
    "start_task": {"run_id": "audit_1", "steps": [{"tool": "scene"}, {"tool": "objects"}]},
    "exchange_formats": {},
    "plan_clip_exchange": {"format": "GLB", "clips": [{"name": "First", "start": 1, "end": 9}]},
    "export_clips": {"plan": "<plan_clip_exchange 的 data>", "output": "<新的本地绝对路径>", "keep": False},
    "plan_clip_conform": {"rig_uid": 1, "mesh_uid": 2, "handoff": {"meta": "<单段记录>", "digest": "<摘要>"},
                          "filepath": "<对应主文件绝对路径>", "fps": 24},
    "conform_clip": {"plan": "<plan_clip_conform 的 data>", "keep": False},
    "restore_clip": {"token": "<conform_clip 保留校正时的 token>"},
    "restore_exchange": {"receipt": "<export_clips 保留输出的 receipt>"},
    "material_dependencies": {"object_uid": 1, "check_files": False},
    "cache_slots_manifest": {},
    "cache_manifest": {"object_uid": 1, "modifier_uid": 1},
    "cache_package": {"directory": "/path/package", "manifest": "<可信清单>"},
    "plan_cache_playback": {"directory": "/path/package", "manifest": "<可信清单>", "frames": [1, 8, 4]},
    "plan_cache_repair": {"source": "/path/input", "donor": "/path/verified",
                          "output_dir": "/path/new", "manifest": "<可信清单>"},
    "repair_cache_copy": {"plan": "<plan_cache_repair 的完整 data>"},
    "restore_cache_copy": {"token": "<repair_cache_copy 返回的 recovery>"},
    "plan_cache_impact": {}, "plan_cache_invalidation": {},
    "physics": {}, "cloth": {}, "hair": {}, "simulation_caches": {},
    "simulation_result": {"object_uid": 1, "limit": 5},
    "cameras": {},
    "lights": {"limit": 10},
    "world_environment": {"check_files": True},
    "render_settings": {},
    "plan_bake_execution": {"object_uid": 1, "output_dir": "/path/parent"},
    "bake": {"plan": "<plan_bake_execution 的完整 data>"},
    "finish_bake": {"job": "<bake 返回的 job>"},
    "restore_bake": {"token": "<恢复冲突的 recovery>"},
    "resume_bake": {"token": "<交付中断的 resume>"},
    "plan_bake": {"object_uid": 1, "uv_layer": "UVMap"},
    "viewports": {"limit": 5},
    "plan_viewport": {"view_id": "<viewports 返回的 view_id>", "mode": "SCENE", "zoom": 10},
    "apply_viewport": {"plan": "<plan_viewport 的完整 data>"},
    "restore_viewport": {"token": "<apply_viewport 的 recovery>"},
    "plan_render_sequence": {"scene_uid": 1, "output_dir": "/path/parent", "frames": [1, 2, 3]},
    "render_sequence": {"plan": "<plan_render_sequence 的完整 data>"},
    "restore_sequence": {"token": "<render_sequence 恢复冲突凭据>"},
    "plan_render_still": {"scene_uid": 1, "output_dir": "/path/new"},
    "render_still": {"plan": "<plan_render_still 的完整 data>"},
    "restore_still": {"token": "<render_still 恢复冲突凭据>"},
    "compositor": {},
    "compositor_nodes": {"node_type": "R_LAYERS"},
    "compositor_sockets": {"node": "Group Output", "direction": "INPUT"},
    "compositor_outputs": {},
    "geometry_nodes": {"uid": 1},
    "geometry_inputs": {"uid": 1, "modifier_uid": 2},
    "geometry_attributes": {"uid": 1, "component": "INSTANCES"},
    "geometry_instances": {"uid": 1},
    "geometry_result": {"uid": 1},
    "plan_compositor_edit": {"scene_uid": 1, "tree_uid": 2, "node": "Save", "identifier": "Item_2",
                             "replacement": None, "output_dir": "/path/new"},
    "plan_geometry_input_edit": {"uid": 1, "modifier_uid": 2, "group_uid": 3,
                                 "identifier": "Socket_2", "value": 1.5},
    "udim_tiles": {"image_uid": 3, "required_tiles": [1001, 1002, 1011], "check_files": True},
    "plan_udim_edit": {"uid": 1, "slot": 0, "material_uid": 2, "node": "Image Texture",
                       "image_uid": 3, "tile": 1002, "replacement_uid": 4},
    "texture_dependencies": {"material_uid": 2, "check_files": True},
    "plan_texture_edit": {"uid": 1, "slot": 0, "material_uid": 2, "node": "Image Texture",
                          "image_uid": 3, "replacement_uid": 4, "color_space": "sRGB"},
    "plan_material_edit": {"uid": 1, "slot": 0, "material_uid": 2, "node": "Emission",
                           "identifier": "Color", "replacement": None},
    "material_slots": {"object_uid": 1},
    "material_users": {"material_uid": 1},
    "shader_instances": {"group_uid": 1},
    "shader_nodes": {"material_uid": 1, "node_type": "TEX_IMAGE"},
    "shader_sockets": {"material_uid": 1, "path": [], "node": "Principled BSDF", "direction": "INPUT"},
    "plan_animation_export": {"object_uid": 1, "format": "FBX"},
    "plan_export": {"format": "GLB", "scope": "SELECTED", "animation": True, "sample_step": 1},
    "scene": {"fields": ["scene", "layer", "active", "selected"]},
    "objects": {"type": "MESH", "limit": 5, "fields": ["name", "uid", "data_uid"]},
    "mesh": {"fields": ["vertices", "polygons", "uv_layers", "shared", "objects"]},
    "topology": {"limit": 5, "fields": ["source", "boundary_edges", "non_manifold_edges"]},
    "uv": {"fields": ["source", "layer", "islands", "marked_seams", "split_edges"]},
    "uv_islands": {"limit": 5, "fields": ["layer", "total", "items", "next_offset", "tiles"]},
    "modifiers": {"limit": 5, "fields": ["index", "name", "type", "show_viewport", "settings"]},
    "curve": {"limit": 5, "fields": ["uid", "shared", "points", "items", "evaluated"]},
    "curve_points": {"spline": 0, "limit": 5, "fields": ["index", "co", "handle_right_type"]},
    "plan_curve_edit": {"uid": 1, "spline": 0, "point": 0, "handle_right": [1, 1, 0]},
    "sculpt": {"limit": 5, "fields": ["available", "mask", "face_sets", "hidden", "dyntopo", "multires"]},
    "plan_sculpt_edit": {"uid": 1, "attribute": "MASK", "indices": [0, 2], "value": 0.5},
    "armature": {"limit": 5, "fields": ["name", "parent", "depth", "head", "tail", "collections"]},
    "bone_collections": {"limit": 5, "fields": ["name", "parent", "bones", "visible_effectively"]},
    "pose_bones": {"space": "WORLD", "limit": 5, "fields": ["name", "head", "tail", "matrix"]},
    "pose_dependencies": {"uid": 1, "bone": "Root", "limit": 5},
    "plan_pose_edit": {"uid": 1, "bone": "Root", "location": [0, 0, 0.2]},
    "constraints": {"bone": "Root", "limit": 5, "fields": ["name", "type", "target", "evaluated"]},
    "constraint_dependencies": {"uid": 1, "bone": "Child", "limit": 5},
    "plan_constraint_edit": {"uid": 1, "bone": "Child", "constraint": "Follow", "influence": 0.5},
    "actions": {"limit": 5},
    "animation": {"owner": "OBJECT"},
    "action_slots": {"action_uid": 1},
    "action_bindings": {"action_uid": 1, "slot_handle": 3},
    "plan_keyframe_edit": {"uid": 1, "action_uid": 2, "slot_handle": 3,
                           "channels": [{"data_path": "location", "array_index": 0}],
                           "start": 1, "end": 5, "destination": 10, "operation": "COPY"},
    "fcurves": {"action_uid": 1, "slot_handle": 3, "frames": [1, 2.5, 4]},
    "keyframes": {"action_uid": 1, "slot_handle": 3, "data_path": "location", "array_index": 0},
    "nla_tracks": {"owner": "SHAPE_KEYS"},
    "plan_retarget": {"source_uid": 1, "target_uid": 2, "root": "Root",
                      "mapping": [{"source": "Root", "target": "Base"},
                                  {"source": "Child", "target": "Tip"}],
                      "supports": [{"bone": "Child", "point": "TAIL"}], "scale_bone": "Child"},
    "retarget_motion": {"source_uid": 1, "target_uid": 2, "root": "Root",
                        "supports": [{"bone": "Foot.L", "point": "TAIL"}]},
    "plan_retarget_transfer": {"source_uid": 1, "target_uid": 2, "root": "Root",
                               "source_action_uid": 3, "source_slot_handle": 1,
                               "target_action_uid": 4, "target_slot_handle": 2,
                               "mapping": [{"source": "Root", "target": "Base"},
                                           {"source": "Child", "target": "Tip"}],
                               "supports": [{"bone": "Child", "point": "TAIL"}]},
    "plan_support_ik": {"source_uid": 1, "target_uid": 2, "root": "Root",
                        "source_action_uid": 3, "source_slot_handle": 1,
                        "target_action_uid": 4, "target_slot_handle": 2,
                        "supports": [{"bone": "Lower.L", "point": "TAIL"},
                                     {"bone": "Lower.R", "point": "TAIL"}],
                        "start": 1, "end": 9, "max_angle": 0.3, "tolerance": 0.001},
    "plan_adaptive_support": {"source_uid": 1, "target_uid": 2, "root": "Root",
                              "source_action_uid": 3, "source_slot_handle": 1,
                              "target_action_uid": 4, "target_slot_handle": 2,
                              "supports": [{"bone": "Foot.L", "point": "TAIL"}],
                              "start": 1, "end": 9, "max_correction": 0.05, "tolerance": 0.001},
    "plan_support_edit": {"source_uid": 1, "target_uid": 2, "root": "Root",
                          "source_action_uid": 3, "source_slot_handle": 1,
                          "target_action_uid": 4, "target_slot_handle": 2,
                          "supports": [{"bone": "Foot.L", "point": "TAIL"}],
                          "start": 1, "end": 9, "max_correction": 0.05},
    "nla_strips": {"track_index": 0},
    "nla_time": {"track_index": 0, "strip_index": 0, "frames": [10, 11.5, 15], "action_frame": 2},
    "nla_contributions": {"data_path": "location", "array_index": 0, "frames": [10, 11.5]},
    "plan_nla_edit": {"uid": 1, "track_index": 0, "strip_index": 0, "action_uid": 2,
                      "slot_handle": 3, "scale": 2, "repeat": 1.5},
    "bindings": {"limit": 5, "fields": ["index", "name", "object", "status", "use_vertex_groups"]},
    "weight_groups": {"kind": "UNMATCHED", "limit": 5},
    "weights": {"issue": "ANY", "limit": 5, "fields": ["index", "weight_sum", "issues", "preview"]},
    "plan_weight_edit": {"uid": 1, "modifier": "Armature", "armature_uid": 2,
                         "indices": [4], "operation": "NORMALIZE"},
    "shape_keys": {"limit": 5, "fields": ["name", "relative_key", "value", "vertex_group"]},
    "shape_drivers": {"limit": 5},
    "plan_shape_edit": {"uid": 1, "key": "Detail", "indices": [1, 4], "delta": [0, 0, 0.1]},
    "plan_move": {"uid": 1, "modifier": "Cut", "to_index": 0},
    "plan_boolean": {"uid": 1, "operand_uid": 2, "operation": "DIFFERENCE"},
    "plan_bevel": {"uid": 1, "width": 0.1, "segments": 2},
    "plan_single_user": {"uid": 1},
    "plan_weld": {"uid": 1, "epsilon": 1e-6, "limit": 5},
    "plan_uv_pack": {"object_uids": [1, 2], "layer": "UVMap"},
    "plan_uv_transform": {"uid": 1, "layer": "UVMap", "islands": [0], "translate": [1, 0]},
    "model": {"plan": "<plan_* 返回的 data 字典>", "keep": False},
    "restore_model": {"token": "<model 保留时返回的 recovery>"},
}


def _error(code, message, **details):
    info = {"code": code, "message": message}
    if details:
        info["details"] = details
    return {"ok": False, "error": info}


def _failure(exc):
    if isinstance(exc, QueryError):
        return _error(exc.code, str(exc), **exc.details)
    if isinstance(exc, ImportError) and exc.name == "bpy":
        return _error("NO_HOST", "需要在 Blender 内执行查询。离线可用 catalog 和 help。")
    # 原始异常可能包含用户文件名或场景内容。
    return _error("HOST_ERROR", "查询失败，未取得可靠读数。", exception=type(exc).__name__)


def _signature(fn):
    sig = inspect.signature(fn)
    timeout = inspect.Parameter("timeout", inspect.Parameter.KEYWORD_ONLY, default=_DEFAULT_TIMEOUT)
    return sig.replace(parameters=[*sig.parameters.values(), timeout])


def catalog(query=None):
    """按名称或说明检索公开接口，返回短签名和只读标记。"""
    if query is not None and not isinstance(query, str):
        return _error("INVALID_ARGUMENT", "query 必须为字符串或 None。")
    text = (query or "").casefold()
    return [{"name": name, "signature": name + str(_signature(fn)), "read_only": name not in WRITES}
            for name, fn in _TOOLS.items() if text in (name + " " + (fn.__doc__ or "")).casefold()]


# 仅描述离线工作流。执行与恢复仍须由调用方分别显式请求。
# 执行入口、恢复入口、恢复参数、凭据在执行结果中的路径、使用边界。
_PLAN_ROUTES = dict.fromkeys(PLANNERS, (
    "model", "restore_model", "token", "data.recovery",
    "默认临时写入后恢复，可能标脏文件。keep=True 保留修改，恢复不重置脏标记。",
))
_PLAN_ROUTES.update(
    plan_uv_pack=(
        "model", "restore_model", "token", "data.recovery",
        "默认预览整组后恢复，可能标脏文件。keep=True 保留副本。若预览恢复中断且返回 "
        "error.details.recovery，保留现场并用该凭据恢复整组。",
    ),
    plan_clip_exchange=(
        "export_clips", "restore_exchange", "receipt", "data.receipt",
        "另传新目录绝对路径 output。默认核验后清理。keep=True 保留文件，凭完整回执清理整包。",
    ),
    plan_clip_conform=(
        "conform_clip", "restore_clip", "token", "data.token",
        "默认试写后恢复。keep=True 保留接收端调整，凭一次性令牌恢复角色、动作和帧率。",
    ),
    plan_cache_repair=(
        "repair_cache_copy", "restore_cache_copy", "token", "data.recovery",
        "仅修复新副本。关闭使用副本的宿主后恢复副本，complete 为假时禁止回放。",
    ),
    plan_viewport=(
        "apply_viewport", "restore_viewport", "token", "data.recovery",
        "只调整视口，需在原窗口显式恢复取景。",
    ),
    plan_bake_execution=(
        "bake", "restore_bake", "token", "error.details.recovery",
        "窗口 RUNNING 用 finish_bake 收尾。自动恢复冲突时仅恢复现场，补交另用 resume_bake 和 resume。",
    ),
    plan_render_still=(
        "render_still", "restore_still", "token", "error.details.recovery",
        "自动恢复。仅在恢复冲突且返回凭据时恢复现场，不重渲或撤销已交付文件。",
    ),
    plan_render_sequence=(
        "render_sequence", "restore_sequence", "token", "error.details.recovery",
        "自动恢复。恢复冲突时仅恢复现场、帧和相机。续渲须携 resume 重新预检，保留已交付帧。",
    ),
)
_REPORT_ONLY = {"plan_retarget", "plan_export", "plan_animation_export", "plan_bake",
                "plan_cache_impact", "plan_cache_invalidation", "plan_cache_playback"}


# 保留关联查询和写工具原有的导航字段，不反向推断可执行预检。
_RELATED = {
    **dict.fromkeys(("bake", "finish_bake", "restore_bake", "resume_bake"), "plan_bake_execution"),
    **dict.fromkeys(("viewports", "apply_viewport", "restore_viewport"), "plan_viewport"),
    **dict.fromkeys(("render_still", "restore_still"), "plan_render_still"),
    **dict.fromkeys(("render_sequence", "restore_sequence"), "plan_render_sequence"),
}


def _workflow_help(tool):
    if tool in _RELATED:
        execute, restore = _PLAN_ROUTES[_RELATED[tool]][:2]
        return dict(execute=execute, restore=restore)
    if tool in _PACKAGE_TOOLS and not tool.startswith("plan_"):
        restore = _PLAN_ROUTES["plan_cache_repair"][1] if tool == "repair_cache_copy" else None
        return dict(execute=None, restore=restore)
    if tool in _REPORT_ONLY:
        return dict(execute=None, restore=None, restore_arg=None, restore_from=None,
                    recovery_notes="仅出报告，无执行或恢复入口。")
    if tool not in _PLAN_ROUTES:
        return {}
    execute, restore, arg, source, notes = _PLAN_ROUTES[tool]
    return dict(execute=execute, restore=restore, restore_arg=arg, restore_from=source,
                recovery_notes=notes+" 原进程同一模块内恢复，先核对冲突，不自动重试。")


def help(tool):
    """离线获取签名、使用条件、可选字段、示例、时限及预检的执行和恢复路径。"""
    if not isinstance(tool, str) or tool not in _TOOLS:
        return _error("UNKNOWN_TOOL", "请使用 catalog 中的工具名。")
    fn = _TOOLS[tool]
    return {
        "name": tool, "signature": tool + str(_signature(fn)), "read_only": tool not in WRITES,
        "batch": tool not in WRITES,
        **_workflow_help(tool),
        **({"writes_files": False, "advances_time": False, "allowed_steps": list(_tasks.ALLOWED),
            "max_steps": 32, "max_result_bytes": _tasks.MAX_BYTES, "max_records": _tasks.MAX_RECORDS}
           if tool in _TASK_TOOLS else {}),
        **({"writes_files": False, "advances_time": False, "limit": [1, 100],
            "rule_groups": deepcopy(_QUALITY_RULES[tool]),
            "statuses": ["EMPTY", "PASS", "FAIL"]}
           if tool in _QUALITY_RULES else {}),
        **({"writes_files": False, "advances_time": False, "max_cases": _regression.MAX_CASES,
            "allowed_checks": list(_regression.TOOLS), "expected": list(_regression.VERDICTS),
            "statuses": ["MATCH", "MISMATCH"]} if tool == "quality_regression" else {}),
        **({"writes_files": False, "advances_time": False, "executes_operators": False}
           if tool == "compatibility" else {}),
        **({"offline": True, "writes_files": False, "tolerance": [0, 255], "limit": [1, 100],
            "pixel_origin": "BOTTOM_LEFT", "max_atlas_pixels": MAX_PIXELS,
            "statuses": ["PASS", "RISK", "FAIL"] if tool == "atlas_mipmaps" else ["PASS", "FAIL"]}
           if tool in ("atlas_edges", "atlas_mipmaps") else {}),
        **({"filters": ["NEAREST", "BILINEAR", "TRILINEAR"], "reduction": "BOX", "boundary": "CLAMP",
            "color_spaces": ["RAW", "SRGB", "NORMAL"], "normal_references": ["ISOLATED", "SOURCE"],
            "normal_y": ["POS_Y", "NEG_Y"], "receiver_y": ["POS_Y", "NEG_Y"],
            "ownership": ["OBJECT", "ISLAND"], "max_points": 64, "max_samples": 256}
           if tool == "atlas_mipmaps" else {}),
        **({"margin_px": [0, 64], "max_atlas_pixels": MAX_PIXELS}
           if tool in ("plan_uv_pack", "plan_bake_execution") else {}),
        **({"sample_domains": ["CENTER", "CONTINUOUS"], "continuous_color_spaces": ["RAW", "NORMAL"],
            "max_triangles": 100000, "local_depth": [0, 6], "continuous_lod": "TRILINEAR"}
           if tool in ("atlas_mipmaps", "atlas_spacing") else {}),
        **({"max_probes": 64, "max_expanded_probes": 256, "continuous_statuses": ["PASS", "RISK", "FAIL"]}
           if tool == "atlas_mipmaps" else {}),
        **({"offline": True, "writes_files": False, "max_atlas_pixels": MAX_PIXELS,
            "normal_maps": "BY_NAME", "normal_tolerance_degrees": [0, 180],
            "max_candidates": 16, "max_maps_per_candidate": 8, "min_coverage": [0, 1],
            "selection_statuses": ["SELECTED", "NO_MATCH"],
            "max_margin_px": 64, "max_error": [0, 255], "filters": ["NEAREST", "BILINEAR", "TRILINEAR"],
            "fixed_statuses": ["COVERED", "EXPAND", "REDUCE", "REPACK"], "reduction": "BOX", "boundary": "CLAMP"}
           if tool == "atlas_spacing" else {}),
        **({"anisotropy": [1, 2, 4, 8, 16], "probes": "左下起整数像素，最多 32 个",
            "image_size": "纹理宽高各 1 至 65536", "max_pixels": 8388608, "max_triangles": 100000,
            "renders": False, "writes_files": False,
            "scope": "当前帧视口求值，目标双面自遮挡，可另选网格和实例，按硬裁切或透明混合统计可见像素和目标贡献。",
            "max_occluders": 32, "extensions": ["REPEAT", "MIRROR", "EXTEND", "CLIP"],
            "texture": {"slot": 0, "node": "Image Texture", "path": [], "dynamic": False},
            "max_instancers": 32, "max_instances": 256, "max_cutouts": 64, "max_bleed_offsets": 4,
            "cutouts": "按源 uid、slot 声明 opacity 和可选 node、layer、path、dynamic。根层动态图可用 opacity_node 替代 opacity。仅 CLIP 接受 threshold。",
            "mask_modes": ["CLIP", "BLEND"], "mask_filters": ["BASE", "NEAREST_MIP", "TRILINEAR", "ANISOTROPIC"],
            "mask_anisotropy": [2, 4, 8, 16], "coverage_grid": [1, 2, 4, 8],
            "coverage_width": "CLIP 遮罩在像素中心附近按 (0,1] 的宽度取样，默认 1",
            "edge_sampling": dict(grid=[4, 8, 16], review_grid=[0, 2, 4, 8], max_budget=16777216,
                                  pattern=["GRID", "STRATIFIED", "AREA", "SURFACE", "LAYERED", "STACK"], visibility_band="0 < low < high <= 1",
                                  receiver_samples="AREA、SURFACE、LAYERED 或 STACK 每像素 1 至 16777216 点",
                                  receiver_lod="按组指定 QUAD、HISTORY、FOOTPRINT（max_anisotropy，选填 calibration、derivatives、response、request_limit）或实测 origin/size/points/levels",
                                  history_shot="镜头段标识。将 history_context 放入 HISTORY.context，不匹配时重置",
                                  history_motion="distance、degrees、可选 previous 位姿，变焦阈值 zoom_ratio 需配对回传 previous_scale",
                                  receiver_kernel="已验证的三线性接收组可指定 FIXED8_XY，1/256 权重先横后纵",
                                  receiver_baseline="按设备组指定独立标定 device、pairs，冷启动和重置时修正 QUAD",
                                  receiver_bands="按组为 BASELINE、HISTORY 覆盖默认 receiver_margin",
                                  receiver_margin="(0,1) 阈值以下的临界带比例，计入 critical_pixels，不改变超限判定",
                                  receiver_normal="TRANSMITTANCE 按子点透射率折算，保留 raw_normal 与 raw_status",
                                  receiver_points="SURFACE、LAYERED 或 STACK 最多 4 组，每组 1 至 64 个 [0,1) 像素坐标对"),
            "joint_grid": [1, 2, 4, 8], "joint_max_visits": 67108864,
            "adaptive_lod": "传设备名或 {device, radius, lod_radius}，按共同可见探针复核风险，需要 maps",
            "mask_lod_bias": [-2, 2], "max_blend_layers": 64, "max_blend_fragments": 8388608,
            "device_samples": "最多 8 组 name 与 samples，每项给 pixel、lod、weight 和可选 failed",
            "maps": "可选 ao 和 normal，各给 path 与 profile。仅在各向异性为 1 时读图。",
            "bleed_statuses": ["PASS", "FAIL", "NO_SAMPLES"]}
           if tool == "atlas_projection" else {}),
        "requires": ("Blender 主线程，对象模式，当前视图层网格及 UV 层，透视或正交相机" if tool == "atlas_projection"
                     else "普通 Python，明确图像尺寸与目标层级，可选可信覆盖回执或候选 PNG 绝对路径与回执" if tool == "atlas_spacing"
                     else "普通 Python，可信覆盖回执及 RGB8 PNG 的绝对路径" if tool in ("atlas_edges", "atlas_mipmaps")
                     else "当前 Blender 上下文，仅检查 RNA、注册及 poll" if tool == "compatibility"
                     else "当前场景，只读重跑质量检查，不创建或重开样例" if tool == "quality_regression"
                     else "当前场景动作、NLA 及已注册交换入口，只读" if tool == "animation_check"
                     else "当前场景原始网格与静止骨架，建议对象模式" if tool == "rig_check"
                     else "当前视图层，对象模式，读取原始网格及依赖图求值结果" if tool == "delivery_check"
                     else "当前场景原始网格，对象模式，按全文件有效槽统计材质使用者" if tool == "asset_check"
                     else "Blender 主线程，同一进程及模块。窗口定时器或后台逐步推进" if tool in _TASK_TOOLS
                     else "独立未保存后台或显式指定的工厂窗口，CPU Cycles，同一包实例"
                     if tool in ("plan_bake_execution", "bake", "finish_bake", "restore_bake", "resume_bake")
                     else "当前场景，原始网格。报告独立副本烘焙条件" if tool == "plan_bake"
                     else "当前交互窗口，普通 3D 视口，对象模式" if tool in ("plan_viewport", "apply_viewport", "restore_viewport")
                     else "当前场景，后台无交互视口" if tool == "viewports"
                     else "独立未保存的 Blender 后台，CPU Cycles" if tool in ("render_still", "restore_still",
                                                                          "render_sequence", "restore_sequence")
                     else "Blender 主线程，当前场景" if tool in ("plan_render_still", "plan_render_sequence")
                     else "未保存的独立后台接收场景，同一包实例" if tool in ("conform_clip", "restore_clip")
                     else "对象模式，完整片段与预期接收对象" if tool == "plan_clip_conform"
                     else "同一后台进程，完整文件回执" if tool == "restore_exchange"
                     else "独立未保存的 Blender 后台副本，选区与计划一致" if tool == "export_clips"
                     else "Blender 主线程，当前视图层，模式及目标类型按对应预检" if tool in WRITES
                     else "Blender 主线程，当前视图层的两个不同骨架对象，对象或姿势模式"
                     if tool in ("plan_retarget", "retarget_motion", "plan_retarget_transfer",
                                 "plan_support_edit", "plan_adaptive_support", "plan_support_ik")
                     else "Blender 主线程，当前视图层内的对象或姿势模式，已绑定对象动作槽"
                     if tool == "plan_keyframe_edit"
                     else "Blender 主线程，当前视图层的对象或姿势模式，绑定对象槽的普通 NLA 条带"
                     if tool == "plan_nla_edit"
                     else "Blender 主线程，当前场景对象，按 owner 区分动画归属"
                     if tool in ("animation", "nla_time", "nla_contributions") or tool in _nla.NLA_FIELDS
                     else "Blender 主线程，当前场景和本地合成节点树" if tool == "plan_compositor_edit"
                     else "已保存、未修改的可信独立源场景" if tool in ("cache_manifest", "cache_slots_manifest")
                     else "普通 Python 主线程，本地独立包与可信清单" if tool in _PACKAGE_TOOLS
                     else "当前场景点缓存与本地磁盘，仅读取报告" if tool in _CACHE_PLANS
                     else "当前视图层已有求值结果，不推进时间" if tool == "simulation_result"
                     else "当前场景的原始模拟配置及缓存标志" if tool in _PHYSICS_QUERIES
                     else "Blender 主线程，当前或指定场景，读取原始渲染配置" if tool in _RENDER_QUERIES
                     else "Blender 主线程，当前或指定场景，读取原始合成配置" if tool in _COMPOSITOR_QUERIES
                     else "Blender 主线程，当前场景网格的原始修改器" if tool in ("geometry_nodes", "geometry_inputs")
                     else "Blender 主线程，对象模式网格，求值需要当前视图层" if tool in _GEOMETRY_QUERIES
                     else "Blender 主线程，当前文件的 UDIM 图像" if tool == "udim_tiles"
                     else "Blender 主线程，当前文件的材质或着色节点组"
                     if tool in _MATERIAL_QUERIES and tool != "material_slots"
                     else "Blender 主线程，当前文件的动作，槽句柄仅在所属动作内有效"
                     if tool in _animation.ACTION_FIELDS or tool in _fcurves.CURVE_FIELDS
                     else "Blender 主线程，当前视图层内的对象模式传统曲线" if tool == "plan_curve_edit"
                     else "Blender 主线程，对象模式传统曲线，求值须在当前视图层" if tool in CURVE_FIELDS
                     else "Blender 主线程，当前场景内对象或雕刻模式的基础网格" if tool == "sculpt"
                     else "Blender 主线程，原始网格，对象、姿势或权重绘制上下文"
                     if tool in ("bindings", "shape_keys", "shape_drivers") or tool in WEIGHT_FIELDS
                     else "Blender 主线程，当前场景骨架，EDIT 要求目标正处于骨架编辑模式" if tool == "armature"
                     else "Blender 主线程，对象或姿势模式的骨架，求值须在当前视图层"
                     if tool in ("bone_collections", "pose_bones", "constraints", "pose_dependencies",
                                 "plan_pose_edit", "constraint_dependencies", "plan_constraint_edit")
                     else "Blender 主线程，当前视图层内的对象模式网格" if tool in PLANNERS
                     else "Blender 主线程，当前场景与视图层"),
        "description": inspect.getdoc(fn),
        "fields": list(FIELDS.get(tool, ())),
        "default_fields": list(DEFAULT_FIELDS.get(tool, FIELDS.get(tool, ()))),
        **({"writes_files": False, "advances_time": False, "limit": [1, 100], "sample_limit": [0, 20],
            "sources": ["ORIGINAL", "EVALUATED"], "statuses": ["EMPTY", "INCOMPLETE", "PASS", "FAIL"]}
           if tool == "delivery_check" else {}),
        **({"static_modifier_types": sorted(_STATIC_INPUTS)}
           if tool in ("plan_bevel", "plan_bake_execution") else {}),
        **({"edge_index_source": "ORIGINAL", "max_edge_indices": 4096, "stack_positions": ["FIRST"],
            "stack_index_range": "0..len(modifiers)，插入前须能验证原边权重传递"}
           if tool == "plan_bevel" else {}),
        **({"object_uid_count": [2, 100], "max_allow_pairs": 100, "sources": ["ORIGINAL"],
            "protect": ["PINNED_ISLANDS", "ALLOWED_PAIRS"], "writes_files": False,
            "optimization_steps": 12, "max_error": [0, 255]}
           if tool == "plan_uv_pack" else {}),
        **({"cross_object_sources": ["ORIGINAL", "EVALUATED"], "object_uid_count": [2, 100],
            "cross_object_scope": "CROSS_OBJECTS", "cross_object_default_fields": list(OVERLAP_FIELDS),
            "writes_files": False}
           if tool == "uv_overlaps" else {}),
        **({"bake_types": ["EMIT", "NORMAL", "AO"], "max_projection_sources": 32,
            "projection_geometry_sources": ["ORIGINAL", "EVALUATED"], "atlas_target_count": [2, 16],
            "evaluated_bake_types": ["NORMAL", "AO"], "normal_y": ["POS_Y", "NEG_Y"], "ao_samples": [1, 4096]}
           if tool == "plan_bake_execution" else {}),
        **({"sources": list(SOURCES)} if tool in ("mesh", "topology", "uv", "uv_islands", "uv_overlaps", "uv_self_overlaps") else {}),
        **({"sources": ["REST", "EDIT"]} if tool == "armature" else {}),
        **({"spaces": list(POSE_SPACES)} if tool in ("pose_bones", "plan_pose_edit", "plan_constraint_edit") else {}),
        **({"target_spaces": list(_constraint_deps.TARGET_SPACES),
            "editable_types": list(_constraint_deps.EDITABLE_TYPES)}
           if tool in ("constraint_dependencies", "plan_constraint_edit") else {}),
        **({"kinds": list(GROUP_KINDS)} if tool == "weight_groups" else {}),
        **({"issues": list(WEIGHT_ISSUES)} if tool == "weights" else {}),
        **({"operations": ["SET", "NORMALIZE"]} if tool == "plan_weight_edit" else {}),
        **({"support_points": ["HEAD", "TAIL"], "max_supports": 32, "time_basis": "SCENE",
            "rest_space": "ARMATURE", "motion_space": "WORLD"}
           if tool in ("plan_retarget", "retarget_motion", "plan_retarget_transfer") else {}),
        **({"operations": ["REPLACE_CURVES"], "interpolation": "LINEAR", "rotation_mode": "XYZ"}
           if tool == "plan_retarget_transfer" else {}),
        **({"operations": ["INSERT_SUPPORT_KEYS"], "modes": ["PLANT", "MATCH_SOURCE"],
            "subdivisions": [2, 16], "max_frames": 4096, "support_points": ["HEAD", "TAIL"],
            "max_supports": 1, "interpolation": "LINEAR", "rotation_mode": "XYZ",
            "motion_space": "WORLD", "time_basis": "SCENE"} if tool == "plan_support_edit" else {}),
        **({"operations": ["INSERT_SUPPORT_KEYS"], "modes": ["PLANT", "MATCH_SOURCE"],
            "max_depth": [1, 12], "max_keys": [1, 4096], "support_points": ["HEAD", "TAIL"],
            "max_supports": 8, "interpolation": "LINEAR", "rotation_mode": "XYZ",
            "motion_space": "WORLD", "time_basis": "SCENE"} if tool == "plan_adaptive_support" else {}),
        **({"operations": ["INSERT_IK_KEYS"], "modes": ["PLANT", "MATCH_SOURCE"],
            "max_depth": [1, 12], "max_keys": [1, 4096], "support_points": ["TAIL"],
            "max_supports": 8, "interpolation": "LINEAR", "rotation_mode": "XYZ",
            "motion_space": "WORLD", "time_basis": "SCENE", "angle_unit": "RADIANS",
            "hinge": "LOCAL_Z", "chain_length": 2} if tool == "plan_support_ik" else {}),
        **({"operations": ["COPY", "MOVE"], "time_basis": "ACTION", "channels": [1, 100]}
           if tool == "plan_keyframe_edit" else {}),
        **({"types": list(OBJECT_TYPES)} if tool == "objects" else {}),
        **({"owners": list(_animation.OWNER_KINDS)} if tool in ("animation", "nla_time") or tool in _nla.NLA_FIELDS
           else {"owners": ["OBJECT"]} if tool in ("nla_contributions", "plan_nla_edit") else {}),
        **({"formats": list(FORMATS)} if tool in (
            "plan_export", "exchange_formats", "plan_animation_export", "plan_clip_exchange") else {}),
        **({"writes_files": tool in WRITES} if tool in (
            "plan_clip_exchange", "export_clips", "restore_exchange") else {}),
        **({"writes_files": False, "max_depth": 8}
           if tool in ("plan_material_edit", "plan_texture_edit", "plan_udim_edit") else {}),
        **({"writes_files": False, "attribute_domain": "POINT"}
           if tool == "plan_geometry_input_edit" else {}),
        **({"writes_files": False, "renders": False, "execution_creates_directory": True,
            "max_depth": 8}
           if tool == "plan_compositor_edit" else {}),
        **({"writes_files": tool in ("bake", "finish_bake", "resume_bake"), "bakes": tool == "bake",
            "finish": "finish_bake", "resume": "resume_bake",
            "scope": "ISOLATED_COPY", "max_slots": 32}
           if tool in ("plan_bake_execution", "bake", "finish_bake", "restore_bake", "resume_bake") else {}),
        **({"writes_files": False, "renders": False, "bakes": False,
            "max_slots": 32, "limit": [1, 100], "scope": "ISOLATED_COPY"} if tool == "plan_bake" else {}),
        **({"writes_files": False, "renders": False, "automatic_restore": False,
            "modes": ["LOCAL", "SCENE", "PERSP", "ORTHO"]}
           if tool in ("viewports", "plan_viewport", "apply_viewport", "restore_viewport") else {}),
        **({"writes_files": tool == "render_sequence", "renders": tool == "render_sequence",
            "automatic_restore": True,
            "max_frames": 32} if tool in ("plan_render_sequence", "render_sequence", "restore_sequence") else {}),
        **({"writes_files": tool == "render_still", "renders": tool == "render_still",
            "automatic_restore": True}
           if tool in ("plan_render_still", "render_still", "restore_still") else {}),
        **({"offline": tool not in ("cache_manifest", "cache_slots_manifest"), "writes_files": tool in WRITES,
            "bakes": False, "advances_time": False, "max_package_bytes": 67108864}
           if tool in _PACKAGE_TOOLS else {}),
        **({"writes_files": False, "bakes": False, "advances_time": False,
            "limit": [1, 100], "max_cache_files": 4096, "max_content_bytes": 67108864}
           if tool in _CACHE_PLANS else {}),
        **({"writes_files": False, "bakes": False, "advances_time": False, "limit": [1, 100]}
           if tool in _PHYSICS_QUERIES else {}),
        **({"writes_files": False, "renders": False, "limit": [1, 100]} if tool in _RENDER_QUERIES else {}),
        **({"max_depth": [0, 32]} if tool == "world_environment" else {}),
        **({"writes_files": False, "renders": False, "limit": [1, 100], "max_depth": [0, 32]}
           if tool in _COMPOSITOR_QUERIES else {}),
        **({"writes_files": False} if tool in _GEOMETRY_QUERIES else {}),
        **({"limit": [1, 100]} if tool in _GEOMETRY_QUERIES and tool != "geometry_result" else {}),
        **({"sources": ["ORIGINAL", "EVALUATED"], "components": list(COMPONENTS), "domains": list(DOMAINS),
            "sample_limit": [0, 16]} if tool == "geometry_attributes" else {}),
        **({"max_depth": [0, 16]} if tool == "geometry_result" else {}),
        **({"tile": [1001, 2000]} if tool in ("udim_tiles", "plan_udim_edit") else {}),
        **({"execution_temp_files": True} if tool == "plan_udim_edit" else {}),
        **({"writes_files": False, "limit": [1, 100]} if tool in _MATERIAL_QUERIES else {}),
        **({"max_depth": [0, 32]} if tool in (
            "shader_instances", "shader_nodes", "shader_sockets", "texture_dependencies") else {}),
        **({"targets": list(SHADER_TARGETS)} if tool in (
            "shader_nodes", "shader_sockets", "texture_dependencies") else {}),
        **({"writes_files": False} if tool in ("plan_animation_export", "material_dependencies",
                                              "plan_clip_conform", "conform_clip", "restore_clip") else {}),
        **({"scopes": list(SCOPES), "axes": list(AXES), "sample_step": [1, 120],
            "fbx_step": [0.01, 100], "usd_step": 1, "time_basis": "SCENE",
            "writes_files": False} if tool == "plan_export" else {}),
        **({"limit": [1, 100]} if tool in FIELDS or tool in (
            "plan_export", "material_dependencies", "plan_animation_export",
            "plan_weld", "plan_uv_transform", "plan_uv_pack", "plan_sculpt_edit", "plan_weight_edit", "plan_shape_edit",
            "plan_pose_edit", "plan_constraint_edit", "plan_keyframe_edit", "plan_nla_edit",
            "nla_time", "nla_contributions", "plan_retarget", "plan_retarget_transfer", "plan_support_edit",
            "plan_adaptive_support", "plan_support_ik") else {}),
        "timeout": "默认 5 秒，范围 (0, 3600]。整批共用，无法抢占宿主调用或已开始的恢复。",
        "example": {"tool": tool, "args": deepcopy(_EXAMPLES[tool])},
    }


def _prepare(name, args):
    if not isinstance(name, str) or name not in _TOOLS:
        raise QueryError("UNKNOWN_TOOL", "请使用 catalog 中的工具名。")
    if not isinstance(args, dict) or not all(isinstance(k, str) for k in args):
        raise QueryError("INVALID_ARGUMENT", "args 必须为字符串键字典。")
    fn = _TOOLS[name]
    try:
        inspect.signature(fn).bind(**args)
    except TypeError as exc:
        raise QueryError("INVALID_ARGUMENT", "参数名或数量不符合签名，请检查 help。") from exc
    return fn(**args)


def _read(operation):
    if threading.current_thread() is not threading.main_thread():
        raise QueryError("WRONG_THREAD", "宿主查询只能在主线程执行。")
    check_time()
    data = operation()
    try:
        json.dumps(data, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise QueryError("INVALID_RESULT", "读数非有限或未转换为 JSON 数据。") from exc
    check_time()
    return {"ok": True, "data": data}


def call(tool, /, *, timeout=_DEFAULT_TIMEOUT, **args):
    """预检后执行单项。成功看 data，失败看 error.code。"""
    try:
        with time_budget(timeout):
            operation = _prepare(tool, args)
            if tool in WRITES:
                if threading.current_thread() is not threading.main_thread():
                    raise QueryError("WRONG_THREAD", "写入只能在主线程执行。")
                # 写入自行在保留结果之前校验时限，禁止在提交后把成功回执改成超时。
                check_time()
                return {"ok": True, "data": operation()}
            return _read(operation)
    except Exception as exc:
        return _failure(exc)


def batch(steps, *, timeout=_DEFAULT_TIMEOUT):
    """预检整批参数，再逐项读取。遇错停止，未执行项标记 skipped。"""
    count = len(steps) if isinstance(steps, (list, tuple)) else 0
    report = {"ok": False, "atomic": False, "requested": count, "completed": 0, "results": []}
    if not 1 <= count <= _MAX_STEPS:
        return {**report, **_error("INVALID_BATCH", "steps 必须为 1 至 32 项的列表或元组。")}
    results = report["results"]
    for i, step in enumerate(steps):
        name = step.get("tool") if isinstance(step, dict) else None
        results.append({"index": i, "tool": name if isinstance(name, str) and name in _TOOLS else None,
                        "ok": False, "status": "skipped"})
    phase = "preflight"
    index = None
    try:
        with time_budget(timeout):
            prepared = []
            for index, step in enumerate(steps):
                check_time()
                if (not isinstance(step, dict) or "tool" not in step
                        or set(step) - {"tool", "args"}):
                    raise QueryError("INVALID_STEP", "步骤需要 tool，另可提供 args。")
                if isinstance(step["tool"], str) and step["tool"] in WRITES:
                    raise QueryError("WRITE_IN_BATCH", "批量只支持查询和预检，写入须单项执行")
                prepared.append(_prepare(step["tool"], step.get("args", {})))
            phase = "read"
            for index, operation in enumerate(prepared):
                value = _read(operation)
                results[index].update(value, status="ok")
                report["completed"] += 1
    except Exception as exc:
        failure = _failure(exc)
        if index is not None:
            results[index].update(failure, status="error")
        report.update(failure, phase=phase, failed_index=index)
        return report
    report["ok"] = True
    return report


def _shortcut(name):
    def query(**args):
        return call(name, **args)

    query.__name__ = query.__qualname__ = name
    fn = _TOOLS[name]
    query.__doc__ = fn.__doc__
    query.__signature__ = _signature(fn)
    return query


for _name in _TOOLS:
    globals()[_name] = _shortcut(_name)
