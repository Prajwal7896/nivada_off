import unittest

from backend.app.healthcare.routing import InvalidRoadGraph, shortest_route


class DijkstraTests(unittest.TestCase):
    def test_reconstructs_shortest_distance_route(self):
        graph = {"a": [("b", 5), ("c", 1)], "b": [("d", 1)], "c": [("b", 1), ("d", 9)], "d": []}
        self.assertEqual(shortest_route(graph, "a", "d"), {"nodes": ["a", "c", "b", "d"], "distance": 3.0})

    def test_unreachable_destination_returns_none(self):
        self.assertIsNone(shortest_route({"a": [], "b": []}, "a", "b"))

    def test_invalid_or_negative_graph_is_rejected(self):
        with self.assertRaises(InvalidRoadGraph):
            shortest_route({"a": [("b", -1)], "b": []}, "a", "b")
        with self.assertRaises(InvalidRoadGraph):
            shortest_route({"a": [("missing", 1)]}, "a", "a")


if __name__ == "__main__":
    unittest.main()
