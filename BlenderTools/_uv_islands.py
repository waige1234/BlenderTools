"""UV 岛和单位块分布。复用 uv 的边连通判定，分页只限制回传。"""

from collections import Counter
from dataclasses import dataclass
from math import fsum

from ._core import QueryError, checked
from ._uv import _area, _extend, inspect_uv
from ._uv_tiles import TILE_BUDGET, covered_tiles, udim


def _sample(ids, limit):
    return {"count": len(ids), "indices": ids[:limit], "truncated": len(ids) > limit}


def _tiles(tiles, complete, limit, offset=0):
    ordered = sorted(tiles, key=lambda t: (t[1], t[0]))
    return {"tiles": [{"u": u, "v": v, "udim": udim(u, v)}
                      for u, v in ordered[offset:offset + limit]],
            "tile_count": len(tiles) if complete else None, "tiles_complete": complete,
            "tiles_truncated": len(tiles) > offset + limit}


@dataclass
class Analysis:
    geo: object
    groups: dict
    split_ids: list
    starts: list
    areas: list
    tiles: list
    invalid: list

    def corners(self, face):
        return range(self.starts[face], self.starts[face + 1])

    def summary(self, faces, limit):
        bounds = None
        pins, tiles, unknown = [], set(), []
        loops = 0
        for face in checked(faces):
            if self.tiles[face] is None:
                unknown.append(face)
            else:
                tiles.update(self.tiles[face])
            for i in checked(self.corners(face)):
                loops += 1
                if self.geo.pins[i]:
                    pins.append(i)
                bounds = _extend(bounds, *self.geo.uv[i])
        return {"faces": len(faces), "loops": loops, "face_indices": _sample(faces, limit),
                "bounds": {"min": bounds[:2], "max": bounds[2:]} if bounds else None,
                "area": fsum(abs(self.areas[f]) for f in checked(faces)),
                "pinned_loops": _sample(pins, limit), "unknown_tile_faces": _sample(unknown, limit),
                "cross_tile": None if unknown else len(tiles) > 1,
                **_tiles(tiles, not unknown, limit)}

    def page(self, offset, limit, tile_offset=0):
        total = len(self.groups)
        stop = offset + limit
        items = []
        island_counts, face_counts, unknown = Counter(), Counter(), []
        cross_islands = cross_faces = 0
        for index, (key, faces) in enumerate(checked(self.groups.items())):
            tiles = set()
            for f in checked(faces):
                if self.tiles[f] is None:
                    unknown.append(f)
                else:
                    tiles.update(self.tiles[f])
                    face_counts.update(self.tiles[f])
                    cross_faces += len(self.tiles[f]) > 1
            island_counts.update(tiles)
            cross_islands += len(tiles) > 1
            if offset <= index < stop:
                items.append({"id": key, **self.summary(faces, limit)})
        pins = [i for i, pin in enumerate(checked(self.geo.pins)) if pin]
        complete = not self.invalid and not unknown
        distribution = _tiles(island_counts, complete, limit, tile_offset)
        for tile in distribution["tiles"]:
            key = tile["u"], tile["v"]
            tile.update(faces=face_counts[key] if complete else None,
                        islands=island_counts[key] if complete else None)
        return {"items": items, "total": total, "offset": offset, "limit": limit,
                "next_offset": stop if stop < total else None, "truncated": stop < total,
                "pinned_loops": _sample(pins, limit), "invalid_faces": _sample(self.invalid, limit),
                "unknown_tile_faces": _sample(sorted(unknown), limit),
                "cross_tile_islands": cross_islands if complete else None,
                "cross_tile_faces": cross_faces if complete else None,
                "tile_offset": tile_offset,
                "next_tile_offset": tile_offset + limit if distribution["tiles_truncated"] else None,
                **distribution}


def analyze(geo, epsilon, limit):
    """只把有限面编入岛。即使截断证据，也保留完整断边集合用于变换前后比对。"""
    if geo.pins is None or geo.uv is None or len(geo.pins) != len(geo.uv):
        raise QueryError("INVALID_GEOMETRY", "固定状态与 UV 面角数量不符")
    groups, splits = {}, []
    inspect_uv(geo, epsilon, limit, groups=groups, split_ids=splits)
    valid = {f for faces in groups.values() for f in checked(faces)}
    starts, areas, coverage, invalid = [0], [], [], []
    budget = [TILE_BUDGET]
    for face, vertices in enumerate(checked(geo.faces)):
        start = starts[-1]
        stop = start + len(vertices)
        starts.append(stop)
        if face in valid:
            areas.append(_area(geo.uv, start, stop))
            coverage.append(covered_tiles(geo.uv[start:stop], budget))
        else:
            invalid.append(face)
            areas.append(None)
            coverage.append(None)
    return Analysis(geo, groups, splits, starts, areas, coverage, invalid)
