"""离线核对烘焙覆盖、岛级细分和预算退化。"""

from base64 import b64encode
from copy import deepcopy
from hashlib import sha256
import json
import unittest
from unittest.mock import patch
import zlib

from BlenderTools import _atlas_bake as bake, _atlas_islands as islands, _atlas_margin as margin
from BlenderTools._atlas_edges import _unpack
from BlenderTools._core import QueryError, time_budget


OWNERS = bytes([1, 2, 0, 2, 3, 0, 0, 0])
LABELS = bytes([1, 2, 0, 3, 4, 0, 0, 0])
MAPPING = [[1, 0], [2, 0], [2, 5], [3, 0]]


def pack(raw):
    return b64encode(zlib.compress(raw)).decode("ascii")


def basic():
    return dict(version=1, size=[8, 1], margin_px=0, coverage=pack(OWNERS),
                coverage_sha256=sha256(OWNERS).hexdigest(), png_sha256="a"*64, core_sha256="b"*64)


def triangles():
    # 第一个像素的两半都归岛 0。相邻空白区可有几何，但无实际写入。
    return [(0, [(1/8, 0), (2/8, 0), (1/8, 1)]),
            (0, [(2/8, 1), (2/8, 0), (1/8, 1)]),
            (5, [(2/8, 0), (4/8, 0), (4/8, 1)])]


def attach(tris, counts=None):
    record = dict(atlas_result={}, members=[{}, {}, {}], island_counts=counts or [1, 2, 1],
                  atlas_layer="UV")
    with patch.object(islands, "_triangles", return_value=tris):
        islands.attach(record, basic(), OWNERS)
    return record["atlas_result"]


class AtlasIslandsTests(unittest.TestCase):
    def test_stage_fallback_and_single_islands(self):
        result = dict(profile=basic(), complete=True, status="PASS", contaminated_pixels=0, checked_pixels=0)
        for counts, reason in (([1, 1, 1], None), ([1, None, 1], "NO_MANIFEST"), ([1, 2, 1], "UNAVAILABLE")):
            record = dict(atlas_result={}, atlas_owners=OWNERS, atlas_layer="UV", margin_px=0,
                          members=[{}, {}, {}], images=[dict(size=[8, 1])], island_counts=counts)
            with patch.object(bake.delivery, "checked_atlas_path"), \
                    patch.object(margin, "inspect_stage", return_value=result), \
                    patch.object(islands, "_triangles", side_effect=ReferenceError):
                bake.inspect_stage(record)
            expected = dict(profile=basic())
            if reason:
                expected["island_check"] = dict(complete=False, status="INCOMPLETE", reason=reason)
            self.assertEqual(record["atlas_result"], expected)

    def test_core_only(self):
        result = attach(triangles())
        self.assertTrue(result["island_check"]["complete"])
        profile = json.loads(json.dumps(result["island_profile"]))
        base = {k: v for k, v in profile.items() if k != "islands"}
        self.assertEqual(base, basic())
        owners, *_ = _unpack(base, allow_zero=True)
        self.assertEqual(islands.decode_islands(profile, owners), (LABELS, MAPPING))

    def test_exact_coverage(self):
        def cells(points):
            return {i for a, b in islands._spans(points, 4, 2, [10, 50]) for i in range(a, b)}

        triangle = [(0, 0), (.5, 0), (0, 1)]
        # 右上格与斜边仅一点接触。沿 x 轴增加一个浮点步长后，该格出现正面积。
        self.assertEqual(cells(triangle), {0, 1, 4})
        self.assertEqual(cells(triangle[::-1]), {0, 1, 4})
        self.assertEqual(cells([(0, 0), (.5+2**-53, 0), (0, 1)]), {0, 1, 2, 4, 5})
        self.assertEqual(cells([(-.25, 0), (0, 0), (0, 1)]), set())

    def test_no_guess(self):
        tris = triangles()
        for changed, reason in (
                (tris[:1] + [(5, tris[1][1])] + tris[2:], "AMBIGUOUS_CORE"),
                (tris[:2], "MISSING_CORE"),
                (tris + [(5, [(0, 0)]*3)], "INVALID_TRIANGLE")):
            result = attach(changed)
            self.assertNotIn("island_profile", result)
            self.assertFalse(result["island_check"]["complete"])
            self.assertEqual(result["island_check"]["reason"], reason)
        self.assertEqual(attach([], [1, 253, 1])["island_check"]["reason"], "ISLAND_BUDGET")
        with patch.object(islands, "_MAX_CELLS", 1):
            self.assertEqual(attach(tris)["island_check"]["reason"], "CELL_BUDGET")
        with time_budget(5):
            self.assertTrue(attach(tris)["island_check"]["complete"])
        with time_budget(.25):
            self.assertEqual(attach(tris)["island_check"]["reason"], "TIME_BUDGET")

    def test_invalid_profile(self):
        def invalid(profile):
            with self.assertRaises(QueryError) as failure:
                islands.decode_islands(profile, OWNERS)
            self.assertEqual(failure.exception.code, "INVALID_ARGUMENT")

        original = islands._encode(basic(), LABELS, MAPPING)
        for key, value in (("version", True), ("version", 2), ("labels", pack(bytes(10000))),
                           ("labels", "??"), ("labels", pack(LABELS+b"x")), ("sha256", "b"*64),
                           ("labels", b64encode(zlib.compress(LABELS)+b"x").decode("ascii"))):
            item = deepcopy(original)
            item["islands"][key] = value
            invalid(item)
        invalid(dict(original, size=[4, 2]))
        invalid(dict(original, margin_px=1))
        invalid(dict(original, png_sha256="1"*64))
        changed = deepcopy(original)
        changed["islands"]["mapping"][2][1] = 4
        invalid(changed)
        # 即便摘要也重算，标签仍需与原成员、全部岛和所有空白像素对应。
        for pair in ([2, True], [2, -1], [2, 0], [3, 1], [True, 0], [17, 0], [2, 2**31]):
            mapping = deepcopy(MAPPING)
            mapping[2] = pair
            invalid(islands._encode(basic(), LABELS, mapping))
        for raw in ([1, 2, 0, 2, 4, 0, 0, 0], [2, 1, 0, 3, 4, 0, 0, 0],
                    [1, 2, 1, 3, 4, 0, 0, 0], [1, 2, 0, 3, 4, 0, 0, 255]):
            invalid(islands._encode(basic(), bytes(raw), MAPPING))
