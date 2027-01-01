"""动态遮罩、镜头历史归属和透明贡献的独立对照。"""

from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch

from BlenderTools._atlas_blend import Composite
from BlenderTools._atlas_cutouts import _gain, validate_cutouts
from BlenderTools._atlas_receiver import guard
from BlenderTools._atlas_stack import Stack
from BlenderTools._atlas_subpixels import validate_edges
from BlenderTools._core import QueryError
from test_atlas_address import _panel
from test_atlas_stack import _mask, _query


class DynamicTests(unittest.TestCase):
    def test_rule(self):
        spec = dict(uid=1, slot=0, node="Image", layer="UV", dynamic=True, mode="BLEND", opacity_node="Gain")
        self.assertEqual(validate_cutouts([spec])[1][0].spec.opacity_node, "Gain")
        for override in (dict(dynamic=False), dict(path=["Group"]), dict(opacity=.3), dict(opacity_node="")):
            with self.assertRaises(QueryError):
                validate_cutouts([spec | override])

    def test_socket(self):
        link = Row(is_valid=True, is_muted=False, from_node=Row(name="Image"), from_socket=Row(identifier="Alpha"))
        gain = Row(is_linked=False, default_value=.2)
        node = Row(type="MATH", operation="MULTIPLY", mute=False, inputs=[Row(links=[link]), gain])
        tree = Row(nodes={"Gain": node})
        self.assertEqual(_gain(tree, "Image", "Gain"), .2)
        gain.default_value = .9
        self.assertEqual(_gain(tree, "Image", "Gain"), .9)
        for obj, field, value in ((gain, "is_linked", True), (link, "is_muted", True),
                                  (link.from_socket, "identifier", "Color"), (node, "operation", "ADD"),
                                  (gain, "default_value", float("nan")), (node, "mute", True)):
            with patch.object(obj, field, value), self.assertRaises(QueryError):
                _gain(tree, "Image", "Gain")

    def test_product(self):
        masks = []
        for i, strength in enumerate((.25, .75)):
            for part in _mask(-2-i, blend=True):
                part[-1].opacity = strength
                masks.append(part)
        actual = _query(_panel(0), masks)["refined"]["effective_pixels"]
        # 透射曲线 t 的平均值为 1/4，二次矩为 1/6。
        expected = .75*.25+(.25*.25+.75*.75)/4+.25*.75/6
        self.assertAlmostEqual(actual, expected)
        with patch("BlenderTools._atlas_stack._knots", return_value=None):
            self.assertAlmostEqual(_query(_panel(0), masks)["refined"]["effective_pixels"], actual)

    def test_repeat_boundary(self):
        cut = Row(blend=True, opacity=.5, w=4, h=1, alpha=[0., 0., 0., 1.])
        proj = Row(cut=cut, footprint=lambda x, y: ([(x, y), (x+.9, y+.8)],))
        surface = Row(masks=[([], proj)])
        self.assertTrue(Stack.varies(surface, -1, 0))
        self.assertFalse(Stack.varies(surface, 0, 0))
        cut.opacity = 0.
        self.assertFalse(Stack.varies(surface, -1, 0))

    def test_receiver_normal(self):
        check = Row(readers=["normal", "ao"], limits={"normal": 5, "ao": 8}, _reset=lambda: None)
        source = [(weight/4, dict(status="PASS", ao=dict(error=0, actual=[0], isolated=[0]),
                                  normal=dict(error=angle))) for weight, angle in ((.1, 25), (.9, 4))]
        risk = Composite(check)
        self.assertEqual(risk.measure(0, 0, source)["status"], "FAIL")
        risk.transmission_samples = 4
        result = risk.measure(0, 0, source)
        self.assertEqual((result["status"], result["raw_status"], result["raw_normal"]), ("PASS", "FAIL", 25))
        self.assertAlmostEqual(result["normal"], 3.6)
        source[0][1]["ao"]["actual"] = [500]
        self.assertEqual(risk.measure(0, 0, source)["status"], "FAIL")
        source[1][1]["status"] = "NO_REFERENCE"
        self.assertEqual(risk.measure(0, 0, source)["status"], "NO_REFERENCE")


class CutTests(unittest.TestCase):
    def options(self, **extra):
        points = [[.1, .2]]
        profile = dict(device="gpu", previous_frame=3, points=points, pairs=[[2, 2.1]]*4, method="HISTORY")
        return validate_edges(dict(pattern="STACK", budget=0, receiver_points=dict(gpu=points),
                                   receiver_lod=dict(gpu=profile | extra)), 2)

    def test_reset(self):
        initial = dict(self.options(), history_shot="a")
        cold, info = guard(initial, (7, 8))
        self.assertEqual(cold["receiver_lod"]["gpu"], "QUAD")
        opts = dict(self.options(context=info["history_context"]), history_shot="a")
        for shot, identity in (("b", (7, 8)), ("a", (7, 9))):
            reset, result = guard(dict(opts, history_shot=shot), identity)
            self.assertEqual(reset["receiver_lod"]["gpu"], "QUAD")
            self.assertEqual(result["history_states"]["gpu"], "RESET")
        warm, result = guard(opts, (7, 8))
        self.assertEqual(result["history_states"]["gpu"], "MATCHED")
        self.assertEqual(warm["receiver_lod"]["gpu"].predict(2., 7), (2.1, True))

    def test_legacy(self):
        self.assertEqual(guard(self.options(), (7, 8))[1]["history_states"]["gpu"], "UNGUARDED")
        with self.assertRaises(QueryError):
            self.options(context=None)

    def test_invalid(self):
        for key, value in (("receiver_normal", "MAX"), ("history_shot", " ")):
            with self.assertRaises(QueryError):
                validate_edges(dict(pattern="STACK", budget=4, receiver_points={"g": [[0., 0.]]},
                                    **{key: value}), 2)
