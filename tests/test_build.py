import hashlib
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build  # noqa: E402

REFERENCE = {
    "Operators": [{"ID": 59, "Title": "Shell Recharge"}, {"ID": 7, "Title": "  "}],
    "DataProviders": [
        {"ID": 1, "Title": "Open Charge Map Contributors", "WebsiteURL": "http://openchargemap.org",
         "IsOpenDataLicensed": True,
         "License": "Licensed under Creative Commons Attribution 4.0\n International (CC BY 4.0)"},
        {"ID": 2, "Title": "afdc.energy.gov", "WebsiteURL": "http://www.afdc.energy.gov/",
         "IsOpenDataLicensed": True, "License": "may be used for any purpose whatsoever."},
        {"ID": 9, "Title": "Closed Co", "IsOpenDataLicensed": False, "License": "All rights reserved"},
    ],
    "ConnectionTypes": [
        {"ID": 0, "Title": "Unknown"}, {"ID": 2, "Title": "CHAdeMO", "FormalName": "IEC 62196-3 Configuration AA"},
        {"ID": 32, "Title": "CCS (Type 1)"}, {"ID": 5, "Title": " "},
    ],
}


def poi(poi_id, provider=2, **changes):
    """A POI as `compact=true` returns it, with fields the file must drop."""
    row = {
        "ID": poi_id, "UUID": "9CC60210", "DataProviderID": provider, "OperatorID": 59,
        "UsageTypeID": 1, "UsageCost": "0,25 $/kWh",
        "AddressInfo": {"ID": 1, "Title": "Musée", "AddressLine1": "1151 Highway 26",
                        "Town": "Minesing", "StateOrProvince": "ON", "Postcode": "L9X 0Z7",
                        "CountryID": 44, "Latitude": 44.444431, "Longitude": -79.748559,
                        "ContactTelephone1": "855-900-7584"},
        "Connections": [{"ID": 170787, "ConnectionTypeID": 2, "LevelID": 3, "Amps": 100,
                         "PowerKW": 40, "Quantity": 1},
                        {"ID": 170788, "ConnectionTypeID": 32, "PowerKW": 3.7}],
        "StatusTypeID": 30, "DateLastStatusUpdate": "2023-05-01T06:10:00Z",
    }
    row.update(changes)
    return row


def low_floor(test):
    """The real floor is thousands of rows; the fixtures are a handful."""
    return mock.patch.object(build, "ROW_FLOOR", 1)(test)


@low_floor
class Build(unittest.TestCase):
    def test_a_row_keeps_only_what_the_app_reads(self):
        payload = build.build([poi(121340)], REFERENCE)
        self.assertEqual(payload["stations"], [{
            "id": 121340, "title": "Musée", "address": "1151 Highway 26", "town": "Minesing",
            "province": "ON", "postcode": "L9X 0Z7", "lat": 44.444431, "lon": -79.748559,
            "operator": "Shell Recharge", "usage_cost": "0,25 $/kWh",
            "status_updated": "2023-05-01T06:10:00Z", "provider": 2,
            "connections": [{"type": 2, "level": 3, "kw": 40, "quantity": 1},
                            {"type": 32, "kw": 3.7}],
        }])

    def test_a_missing_value_leaves_its_key_out(self):
        row = build.build([poi(1, OperatorID=None, UsageCost=None, Connections=None)],
                          REFERENCE)["stations"][0]
        self.assertNotIn("operator", row)
        self.assertNotIn("usage_cost", row)
        self.assertEqual(row["connections"], [])

    def test_a_blank_operator_title_reads_as_no_operator(self):
        row = build.build([poi(1, OperatorID=7)], REFERENCE)["stations"][0]
        self.assertNotIn("operator", row)

    def test_rows_are_sorted_by_id_whatever_order_they_came_in(self):
        payload = build.build([poi(30), poi(10), poi(20)], REFERENCE)
        self.assertEqual([row["id"] for row in payload["stations"]], [10, 20, 30])

    def test_providers_are_listed_with_their_licence_and_row_count(self):
        payload = build.build([poi(1), poi(2), poi(3, provider=1)], REFERENCE)
        self.assertEqual(payload["providers"], [
            {"id": 2, "title": "afdc.energy.gov", "url": "http://www.afdc.energy.gov/",
             "license": "may be used for any purpose whatsoever.", "rows": 2},
            {"id": 1, "title": "Open Charge Map Contributors", "url": "http://openchargemap.org",
             "license": "Licensed under Creative Commons Attribution 4.0 International (CC BY 4.0)",
             "rows": 1},
        ])

    def test_a_provider_not_flagged_open_refuses_the_file(self):
        with self.assertRaisesRegex(build.Refused, "Closed Co"):
            build.build([poi(1), poi(2, provider=9)], REFERENCE)

    def test_a_provider_missing_from_the_reference_data_refuses_the_file(self):
        with self.assertRaisesRegex(build.Refused, "provider 77"):
            build.build([poi(1, provider=77)], REFERENCE)

    def test_an_operator_missing_from_the_reference_data_refuses_the_file(self):
        with self.assertRaisesRegex(build.Refused, "operator 404"):
            build.build([poi(1, OperatorID=404)], REFERENCE)

    def test_a_row_the_app_could_not_read_refuses_the_file(self):
        no_title = poi(1)
        no_title["AddressInfo"]["Title"] = None
        no_lat = poi(2)
        del no_lat["AddressInfo"]["Latitude"]
        text_lon = poi(3)
        text_lon["AddressInfo"]["Longitude"] = "-79.7"
        for bad in (no_title, no_lat, text_lon, poi(4, AddressInfo=None)):
            with self.subTest(bad=bad["ID"]), self.assertRaises(build.Refused):
                build.build([bad], REFERENCE)

    def test_the_same_id_twice_refuses_the_file(self):
        with self.assertRaisesRegex(build.Refused, "twice"):
            build.build([poi(1), poi(1)], REFERENCE)

    def test_far_fewer_rows_than_published_refuses_the_file(self):
        with self.assertRaisesRegex(build.Refused, "against 10 published"):
            build.build([poi(i) for i in range(8)], REFERENCE, published_rows=10)
        build.build([poi(i) for i in range(9)], REFERENCE, published_rows=10)

    def test_connection_types_list_the_types_the_rows_use_with_their_titles(self):
        payload = build.build([poi(1), poi(2)], REFERENCE)
        self.assertEqual(payload["connection_types"], [
            {"id": 2, "title": "CHAdeMO"}, {"id": 32, "title": "CCS (Type 1)"},
        ])

    def test_a_connection_with_no_type_lists_none(self):
        payload = build.build([poi(1, Connections=[{"ID": 1, "LevelID": 2}])], REFERENCE)
        self.assertEqual(payload["stations"][0]["connections"], [{"level": 2}])
        self.assertEqual(payload["connection_types"], [])

    def test_a_blank_connection_type_title_leaves_its_title_out(self):
        payload = build.build([poi(1, Connections=[{"ID": 1, "ConnectionTypeID": 5}])], REFERENCE)
        self.assertEqual(payload["connection_types"], [{"id": 5}])

    def test_a_connection_type_missing_from_the_reference_data_refuses_the_file(self):
        with self.assertRaisesRegex(build.Refused, "connection type 404"):
            build.build([poi(1, Connections=[{"ID": 1, "ConnectionTypeID": 404}])], REFERENCE)

    def test_something_other_than_a_list_refuses_the_file(self):
        with self.assertRaises(build.Refused):
            build.build({"error": "quota"}, REFERENCE)


class Floor(unittest.TestCase):
    def test_an_answer_under_the_floor_refuses_the_file(self):
        with self.assertRaisesRegex(build.Refused, "floor"):
            build.build([poi(1)], REFERENCE)


class Render(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(build, "ROW_FLOOR", 1)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.payload = build.build([poi(2), poi(1, provider=1)], REFERENCE)
        self.text = build.render(self.payload)

    def test_the_file_is_json_that_reads_back_the_same(self):
        self.assertEqual(json.loads(self.text), self.payload)

    def test_each_row_has_its_own_line(self):
        lines = self.text.splitlines()
        self.assertEqual(sum(1 for line in lines if line.startswith('{"id":') and '"lat":' in line), 2)

    def test_each_connection_type_has_its_own_line_before_the_stations(self):
        lines = [line.rstrip(",") for line in self.text.splitlines()]
        self.assertEqual(lines.index('{"id":2,"title":"CHAdeMO"}') + 1, lines.index('{"id":32,"title":"CCS (Type 1)"}'))
        self.assertLess(lines.index('"connection_types":['), lines.index('"stations":['))

    def test_the_same_answer_in_another_order_renders_the_same_bytes(self):
        again = build.render(build.build([poi(1, provider=1), poi(2)], REFERENCE))
        self.assertEqual(again, self.text)

    def test_the_index_carries_the_hash_and_size_of_the_file(self):
        index = json.loads(build.index(self.text, 2, "2026-11-29T22:00:00Z"))
        data = self.text.encode("utf-8")
        self.assertEqual(index, {"schema": 1, "built_at": "2026-11-29T22:00:00Z", "rows": 2,
                                 "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})


class Get(unittest.TestCase):
    def test_the_key_rides_a_header_and_never_the_url(self):
        seen = {}

        class Response:
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self): return b"[]"

        def fake(request, timeout):
            seen["url"] = request.full_url
            seen["headers"] = dict(request.header_items())
            return Response()

        with mock.patch.object(build.urllib.request, "urlopen", fake):
            build.get("poi/", {"compact": "true"}, "s3cret")
        self.assertNotIn("s3cret", seen["url"])
        self.assertEqual(seen["headers"]["X-api-key"], "s3cret")

    def test_a_failed_call_says_the_status_and_nothing_of_the_request(self):
        def fake(request, timeout):
            raise build.urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)

        with mock.patch.object(build.urllib.request, "urlopen", fake):
            with self.assertRaises(build.Refused) as caught:
                build.get("poi/", {}, "s3cret")
        self.assertEqual(str(caught.exception), "poi/: HTTP 403")

    def answering(self, *answers):
        """Runs get() with urlopen giving each of `answers` in turn (an exception is
        raised). Returns (result or the Refused raised, calls, waits, printed)."""
        class Response:
            def __init__(self, body): self.body = body
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self): return self.body

        left = list(answers)
        calls = []

        def fake(request, timeout):
            calls.append(request.full_url)
            answer = left.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return Response(answer)

        printed = []
        with mock.patch.object(build.urllib.request, "urlopen", fake), \
                mock.patch.object(build.time, "sleep") as sleep, \
                mock.patch("builtins.print", lambda *a, **_: printed.append(" ".join(map(str, a)))):
            try:
                result = build.get("poi/", {}, "s3cret")
            except build.Refused as e:
                result = e
        return result, len(calls), [c.args[0] for c in sleep.call_args_list], "\n".join(printed)

    def http_error(self, code):
        return build.urllib.error.HTTPError("https://example.invalid/", code, "x", {}, None)

    def test_a_call_with_no_answer_gets_one_more_try(self):
        unreachable = build.urllib.error.URLError(OSError(101, "Network is unreachable"))
        result, calls, waits, printed = self.answering(unreachable, b"[1]")
        self.assertEqual(result, [1])
        self.assertEqual(calls, 2)
        self.assertEqual(waits, [build.RETRY_WAIT_SECONDS])
        self.assertNotIn("s3cret", printed)
        self.assertNotIn("http", printed)

    def test_a_5xx_gets_one_more_try(self):
        result, calls, _, _ = self.answering(self.http_error(503), b"[2]")
        self.assertEqual((result, calls), ([2], 2))

    def test_a_4xx_is_the_api_s_answer_and_is_not_tried_again(self):
        result, calls, waits, _ = self.answering(self.http_error(429), b"[3]")
        self.assertEqual(str(result), "poi/: HTTP 429")
        self.assertEqual((calls, waits), (1, []))

    def test_a_second_failure_refuses(self):
        result, calls, waits, _ = self.answering(self.http_error(502), TimeoutError())
        self.assertEqual(str(result), "poi/: TimeoutError")
        self.assertEqual((calls, len(waits)), (2, 1))

    def test_a_body_cut_short_gets_one_more_try(self):
        for fault in (build.http.client.IncompleteRead(b"[1"), ConnectionResetError()):
            result, calls, _, _ = self.answering(fault, b"[5]")
            self.assertEqual((result, calls), ([5], 2), fault)

    def test_an_answer_that_is_not_json_is_not_tried_again(self):
        result, calls, _, _ = self.answering(b"<html>", b"[4]")
        self.assertEqual(str(result), "poi/: JSONDecodeError")
        self.assertEqual(calls, 1)


class FetchPois(unittest.TestCase):
    def fetching(self, answer_for, cap=3):
        """Runs fetch_pois() with `answer_for(south, west, north, east)` as the API.
        Returns (pois or the Refused raised, the pieces asked for)."""
        asked = []

        def fake(path, params, key):
            self.assertEqual((path, key, params["maxresults"]), ("poi/", "s3cret", cap))
            corners = params["boundingbox"].replace("(", "").replace(")", "").split(",")
            asked.append(tuple(float(c) for c in corners))
            return answer_for(*asked[-1])

        with mock.patch.object(build, "get", fake), mock.patch.object(build, "MAX_RESULTS", cap), \
                mock.patch("builtins.print"):
            try:
                return build.fetch_pois("s3cret"), asked
            except build.Refused as e:
                return e, asked

    def test_the_area_is_asked_for_in_pieces_that_cover_it_and_overlap(self):
        _, asked = self.fetching(lambda *_: [])
        south, west, north, east = build.AREA
        self.assertEqual(len(asked), len(build.SPLIT_LONGITUDES) + 1)
        self.assertEqual((asked[0][1], asked[-1][3]), (west, east))
        for piece, following in zip(asked, asked[1:]):
            self.assertEqual((piece[0], piece[2]), (south, north))
            self.assertLess(following[1], piece[3])
            self.assertAlmostEqual(piece[3] - following[1], build.OVERLAP_DEGREES)

    def test_the_bounding_box_reads_as_the_api_takes_it(self):
        self.assertEqual(build.bounding_box((43.4, -79.8, 62.6, -57.1)), "(43.4,-79.8),(62.6,-57.1)")

    def test_a_row_two_pieces_return_is_kept_once(self):
        cut = build.SPLIT_LONGITUDES[0]
        pois, _ = self.fetching(
            lambda s, w, n, e: [poi(1), poi(2)] if e <= cut else [poi(2), poi(3)])
        self.assertEqual([p["ID"] for p in pois], [1, 2, 3])

    def test_the_same_id_twice_in_one_answer_is_left_for_build_to_refuse(self):
        pois, _ = self.fetching(lambda s, w, n, e: [poi(1), poi(1)] if w == build.AREA[1] else [])
        self.assertEqual([p["ID"] for p in pois], [1, 1])

    def test_a_piece_at_the_cap_is_halved_and_asked_for_again(self):
        cut = build.SPLIT_LONGITUDES[0]
        west_edge = build.AREA[1]

        def answer_for(s, w, n, e):
            if w == west_edge and e == cut:
                return [poi(1), poi(2), poi(3)]  # the cap: cut short, so never used
            return [poi(4), poi(5)] if e <= cut else [poi(9)]

        pois, asked = self.fetching(answer_for)
        self.assertEqual(len(asked), 4)
        middle = round((west_edge + cut) / 2, 4)
        self.assertEqual((asked[1][1], asked[1][3]), (west_edge, middle))
        self.assertAlmostEqual(asked[2][1], middle - build.OVERLAP_DEGREES)
        self.assertEqual(asked[2][3], cut)
        self.assertEqual([p["ID"] for p in pois], [4, 5, 9])

    def test_answers_always_at_the_cap_refuse_after_a_few_calls(self):
        result, asked = self.fetching(lambda *_: [poi(1), poi(2), poi(3)])
        self.assertIsInstance(result, build.Refused)
        self.assertIn("cap", str(result))
        self.assertEqual(len(asked), build.MAX_POI_CALLS)

    def test_something_other_than_a_list_refuses(self):
        result, asked = self.fetching(lambda *_: {"error": "x"})
        self.assertEqual(str(result), "the POI answer isn't a list")
        self.assertEqual(len(asked), 1)

    def test_the_first_cut_leaves_each_piece_well_under_the_cap(self):
        # The published file's own rows: a cut that drifts to one side costs a call a week.
        published = json.loads((build.OUT / "stations.json").read_text(encoding="utf-8"))["stations"]
        for south, west, north, east in build.pieces(build.AREA, build.SPLIT_LONGITUDES):
            rows = sum(1 for row in published if west <= row["lon"] <= east)
            self.assertLess(rows, build.MAX_RESULTS * 0.8, (west, east))


if __name__ == "__main__":
    unittest.main()
