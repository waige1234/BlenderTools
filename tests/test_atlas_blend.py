"""深度合成、独立遮罩覆盖、AO 加权及可见性探针对照。"""

from types import SimpleNamespace
import unittest

import BlenderTools as bt
from BlenderTools._atlas_address import ScreenCheck
from BlenderTools._atlas_blend import Composite, Layers
from BlenderTools._atlas_camera import _summary
from BlenderTools._atlas_cutouts import Cutout, validate_cutouts
from BlenderTools._core import QueryError
from test_atlas_address import _panel


def _surface(index, z, opacity):
    rules = validate_cutouts([dict(uid=1, slot=0, mode="BLEND", opacity=opacity)])
    cut = Cutout(1, SimpleNamespace(material_slots=[None]), 0, rules[1][0], {})
    return [(*tri, cut) for tri in _panel(index, z)]


def _view(target, blockers=()):
    return _summary(target, (4, 4), (8, 8), 1, [(2, 2)], blend=True,
                    blockers=blockers, uids=[10, 11, 12])


class Compositing(unittest.TestCase):
    def test_modes(self):
        doc = bt.help("atlas_projection")
        self.assertIn("device_samples", doc["signature"])
        self.assertEqual(doc["mask_modes"], ["CLIP", "BLEND"])
        self.assertEqual(doc["max_blend_layers"], 64)
        self.assertIn("TRILINEAR", doc["mask_filters"])

    def test_over_and_behind(self):
        near = _surface(-2, -.5, .2)
        middle = _surface(-3, -.25, .25)
        back = _surface(-4, .3, 1.)
        a = _view(_panel(0), near+middle+back)
        b = _view(_panel(0), back+middle+near)
        self.assertEqual(a, b)
        self.assertEqual((a["target_pixels"], a["covered_pixels"], a["occluded_pixels"]), (16, 16, 0))
        self.assertEqual(a["visibility"]["partial_pixels"], 16)
        self.assertAlmostEqual(a["visibility"]["effective_pixels"], 9.6)
        self.assertAlmostEqual(a["samples"][0]["weight"], .6)

    def test_self_layers_and_interposed_occluder(self):
        target = _surface(0, -.5, .5) + _surface(-1, -.1, .5) + _surface(2, .4, .8)
        view = _view(target, _surface(-2, .2, .25))
        stats, probe = view["visibility"], view["samples"][0]
        self.assertAlmostEqual(stats["effective_pixels"], 16*.65)
        self.assertAlmostEqual(stats["unoccluded_effective_pixels"], 16*.7)
        self.assertEqual(stats["multilayer_pixels"], 16)
        self.assertAlmostEqual(probe["layers"][1]["weight"], .15)
        self.assertAlmostEqual(probe["weight"], .65)
        hidden = _view(target, _surface(-2, -.7, 1.))
        self.assertEqual(hidden["samples"][0]["weight"], 0.)
        self.assertEqual(hidden["occluders"][0]["pixels"], 16)
        self.assertEqual(hidden["visibility"]["effective_pixels"], 0.)

    def test_invisible_target_and_tie_order(self):
        view = _view(_surface(0, 0, 0.), _surface(-2, -.3, .5))
        self.assertEqual(view["target_pixels"], 0)
        self.assertIsNone(view["lod_range"])
        self.assertEqual(_view(_panel(0), _surface(-2, 0., 1.))["covered_pixels"], 16)

    def test_stop_before_layer_overflow(self):
        layers = Layers(1)
        for i in range(65):
            layers.add(0, i*.01, i, .1)
        with self.assertRaises(QueryError) as cm:
            layers.resolve(0)
        self.assertEqual(cm.exception.code, "LIMIT_EXCEEDED")

    def test_signed_ao_direction_and_no_reference(self):
        base = ScreenCheck.__new__(ScreenCheck)
        base.readers, base.limits = {"ao": None, "normal": None}, {"ao": 8, "normal": 5}
        combined = Composite(base)

        def layer(x, angle):
            return dict(status="FAIL", ao=dict(error=abs(x), actual=[x+90], isolated=[90]),
                        normal=dict(error=angle))

        pair = [(.25, layer(40, 2)), (.5, layer(-20, 3))]
        self.assertEqual(combined.measure(0, 0, pair), dict(status="PASS", ao=0., normal=3))
        self.assertEqual(combined.measure(1, 0, [(.01, layer(40, 6))])["status"], "FAIL")
        bad = combined.measure(2, 0, [(.25, dict(status="NON_CORE"))])
        self.assertEqual(bad["status"], "NO_REFERENCE")
        self.assertEqual(combined.result()["no_reference_pixels"], 1)
        self.assertEqual(combined.result()["failed_pixels"], 1)
        self.assertEqual(combined.result()["checked_pixels"], 2)


if __name__ == "__main__":
    unittest.main()
