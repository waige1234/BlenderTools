"""透视导数、设备响应和临界位置请求，离线测试。"""

from types import SimpleNamespace
import unittest

from BlenderTools._atlas_footprint import Line
from BlenderTools._atlas_receiver import Receiver
from BlenderTools._atlas_taps import Measured, Response, distribution, quad_gradients, requests
from BlenderTools._core import QueryError
from test_atlas_footprints import profile, query, target


def packet(**fields):
    return dict(device="gpu", max_anisotropy=4, extension="REPEAT", image_size=[128, 64],
                samples=[[1, 2, [0, .5, .125, 0, 0, .03125], [[1, 63, 16, .25], [1, 0, 16, .75]]]]) | fields


class ResponseTests(unittest.TestCase):
    def test_perspective_pair(self):
        gx, gy = (1, 0, 0, .25, .25, 0), (0, 1, 0, 0, 0, .125)
        for i in range(2):
            for j in range(2):
                q = 1+i*.25
                uv = ((.5+i*.25)/q, (.5+j*.125)/q)
                dx, dy = quad_gradients(q, gx, gy, i+.5, j+.5, uv)
                self.assertEqual((dx, dy), ((.1, -.1), (0, .125)))

    def test_invalid_projection(self):
        for step in (1, -.5):
            g = (0, 0, 0, step, 0, 0)
            with self.assertRaises(QueryError):
                quad_gradients(.5, g, g, 1.5 if step > 0 else .5, .5, (0, 0))

    def test_periodic_center(self):
        response = Response(packet(), "gpu", 4)
        hit = response.match(1.5, 2.5, (0, .5), (.125, 0), (0, .03125))
        stats = distribution(hit, response.size)
        self.assertEqual(stats["centroid"], [.5, 1])
        self.assertEqual(stats["levels"], [(1, 1.)])
        self.assertEqual(stats["axis_degrees"], 0)
        self.assertAlmostEqual(stats["effective_count"], 1.6)

    def test_equal_axes(self):
        hit = Measured((.5, .5), [(0, i, j, .25, False) for i in range(2) for j in range(2)])
        self.assertIsNone(distribution(hit, (2, 2))["axis_degrees"])

    def test_invalid_weights(self):
        for taps in ([], [[0, 0, 0, .99]], [[8, 0, 0, 1]], [[1, 0, 32, 1]], [[1, 0, 0, .5]]*2,
                     [[0, True, 0, 1]], [[0, 0, 0, float("nan")]], [[0, 1, 1, 1], [0, 2, 1, 0]]):
            with self.assertRaises(QueryError):
                Response(packet(samples=[[1, 2, [0]*6, taps]]), "gpu", 4)

    def test_identity(self):
        for opts in (dict(device="other"), dict(max_anisotropy=8), dict(image_size=[127, 64]),
                     dict(extension="CLIP"), dict(samples=packet()["samples"]*2)):
            with self.assertRaises(QueryError):
                query(profile(response=packet(**opts)))
        with self.assertRaises(QueryError):
            query(profile(response=packet())).predictor((128, 128), 7, {})

    def test_stale(self):
        response = Response(packet(), "gpu", 4)
        for du, dv in ((.00002, 0), (0, -.00004)):
            with self.assertRaises(QueryError):
                response.match(1.5, 2.5, (du, .5), (.125, dv), (0, .03125))

    def test_partial_response(self):
        info = {}
        predict = query(profile(response=packet(), derivatives="QUAD")).predictor((128, 64), 7, info, [(1, 2)])
        lod, sample = predict(target(0), 1.5, 2.5, (0, .5))
        self.assertIsInstance(sample, Measured)
        self.assertEqual((lod, info["local_axes"][0]["distribution"]["count"]), (1., 2))
        self.assertIsInstance(predict(target(0), 2.5, 2.5, (0, .5))[1], Line)
        self.assertEqual((info["measured"], info["fallback"], info["texel_contributions"]), (1, 1, 2))

    def test_unused_response(self):
        r = Receiver(SimpleNamespace(size=(128, 64), last=7), query(profile(response=packet())), 1, {})
        with self.assertRaises(QueryError):
            r.finish()

    def test_request_guard(self):
        for limit in (0, -1, 1025, True):
            with self.assertRaises(QueryError):
                query(profile(request_limit=limit), receiver_margin=.4)
        with self.assertRaises(QueryError):
            query(profile(request_limit=2))
        with self.assertRaises(QueryError):
            query(profile(response=packet()), receiver_points={"gpu": [[.3, .5]]})
        with self.assertRaises(QueryError):
            query(profile(derivatives="auto"))

    def test_request_order_and_skip(self):
        p = query(profile(request_limit=2, response=packet()), receiver_margin=.4)
        rows = {(x, 2): (1, 1, dict(status="FAIL" if v > 8 else "PASS", critical=v >= 5, ao=v))
                for x, v in enumerate((3, 8, 7, 12, 8.5))}
        info = {}
        requests(rows, p, info, {"ao": 8})
        self.assertEqual(info, dict(request_count=3, response_requests=[[4, 2], [2, 2]]))
