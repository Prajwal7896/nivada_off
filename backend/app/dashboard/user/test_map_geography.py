import json
import unittest
from unittest.mock import patch

from starlette.requests import Request

from backend.app.dashboard.user import map as map_module


class _FakeQuery:
    def filter(self, *args, **kwargs):
        return self

    def outerjoin(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def with_entities(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return []

    def first(self):
        return None


class _FakeScalarResult:
    def __init__(self, value):
        self._value = value

    def scalar(self):
        return self._value


class _FakeDB:
    def __init__(self, geojson):
        self._geojson = geojson
        self.execute_calls = []

    def query(self, *args, **kwargs):
        return _FakeQuery()

    def execute(self, statement, params):
        self.execute_calls.append((str(statement), params))
        return _FakeScalarResult(self._geojson)


class MapGeographyFilterTests(unittest.TestCase):
    def test_get_map_data_returns_boundary_for_each_geography_filter(self):
        geojson = {"type": "Point", "coordinates": [73.8567, 18.5204]}
        request = Request({
            "type": "http",
            "method": "GET",
            "path": "/api/user/map",
            "headers": [],
            "query_string": b"",
            "session": {"user_id": 1},
        })
        endpoint = getattr(
            map_module.get_map_data, "__wrapped__", map_module.get_map_data
        )

        cases = [
            ("village_id", "village", 11),
            ("taluka_id", "taluka", 22),
            ("district_id", "district", 33),
            ("state_id", "state", 44),
            ("country_id", "country", 55),
        ]

        for param_name, expected_type, value in cases:
            with self.subTest(filter=param_name):
                fake_db = _FakeDB(json.dumps(geojson))
                with patch.object(map_module, "get_current_user", return_value=1):
                    result = endpoint(
                        request=request,
                        db=fake_db,
                        **{param_name: value},
                    )
                self.assertEqual(
                    result["boundaries"],
                    {
                        "type": "Feature",
                        "properties": {"type": expected_type, "id": value},
                        "geometry": geojson,
                    },
                )
                self.assertEqual(len(fake_db.execute_calls), 1)
                self.assertEqual(fake_db.execute_calls[0][1], {"id": value})


if __name__ == "__main__":
    unittest.main()
