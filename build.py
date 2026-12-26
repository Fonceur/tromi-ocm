#!/usr/bin/env python3
"""Publish the Open Charge Map chargers Tromi shows, as one static file.

Each run asks Open Charge Map for the app's area, keeps the fields the app reads, and
writes `data/qc/stations.json` and `data/qc/index.json`. A run whose answer looks wrong
writes nothing and fails, which leaves the last good file in place.

Standard library only, on purpose: this is the one step that holds the API key, so no
installed package runs beside it.

Keep the fields in step with what the apps read (Android's `OcmFileStationDto`, iOS's
`OcmFileRemoteDataSource`), and never break the format in place: see the README.
"""
import argparse
import hashlib
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "qc"
API = "https://api.openchargemap.io/v3"
USER_AGENT = "tromi-ocm/1.0 (https://github.com/Fonceur/tromi-ocm)"

SCHEMA_VERSION = 1

# The app's area: Québec and what a trip out of it reaches (OcmRemoteDataSource).
# (south, west, north, east).
AREA = (43.4, -79.8, 62.6, -57.1)
COUNTRY = "CA"
# A hard cap, not a page size: Open Charge Map stops at it without saying so, so an
# answer of this many rows is treated as cut short. Open Charge Map set it on 2026-12-24
# (`MaxResultsLimit`, default 10,000, in ocm-system's SearchFilterSettings.cs, commit
# aff54bc4), announced nowhere: on 2026-12-26 two runs asking for 20,000 each got exactly
# 10,000 of the area's 11,787 rows, in no stated order. The limit is a server setting,
# so a lower one would show only as a short total, which `build` refuses.
MAX_RESULTS = 10_000
# So the area is asked for in pieces, cut at these longitudes, and the answers joined
# by POI id. Montréal's meridian halves the rows: 5,855 west of it and 5,932 east in the
# file of 2026-12-23. A piece that still comes back at the cap is halved again
# (`fetch_pois`), so growth costs a call, not a failed week. Open Charge Map's own
# route past the limit is paging by id (`sortby=id_asc` with `greaterthanid`); pieces of
# the map were chosen instead because they don't depend on the server's sort order.
SPLIT_LONGITUDES = (-73.6,)
# Neighbouring pieces overlap by this much, about 80 m, so a charger on the line is in
# one of them at least; a row both return is kept once.
OVERLAP_DEGREES = 0.001
# Halving stops here: more calls than this means the answers aren't what they seem.
MAX_POI_CALLS = 8

# 11,791 rows on 2026-11-29. Under the floor, or under this share of the rows already
# published, reads as a short answer.
ROW_FLOOR = 9_000
MIN_SHARE_OF_PUBLISHED = 0.9

# Each call: one more try after a call with no answer or a 5xx (`get`).
ATTEMPTS = 2
RETRY_WAIT_SECONDS = 60


class Refused(Exception):
    """The answer can't be published: write nothing and fail so someone is told."""


def get(path, params, key):
    """One GET. The key rides a header, so it is in no URL, and no error text carries it.

    A call that got no answer, or a 5xx, gets one more try: the job runs once a week, so
    a passing fault would otherwise age the file by another week. A 4xx is the API's
    answer (a refused key, a spent quota) and isn't retried.
    """
    url = f"{API}/{path}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"X-API-Key": key, "User-Agent": USER_AGENT})
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as e:
            problem, again = f"HTTP {e.code}", e.code >= 500
        # OSError covers URLError, a timeout and a connection reset while the body is
        # read; HTTPException, a body cut short (IncompleteRead).
        except (OSError, http.client.HTTPException, json.JSONDecodeError) as e:
            problem, again = type(e).__name__, not isinstance(e, json.JSONDecodeError)
        if not again or attempt == ATTEMPTS:
            raise Refused(f"{path}: {problem}")
        print(f"{path}: {problem}; trying again in {RETRY_WAIT_SECONDS} s", flush=True)
        time.sleep(RETRY_WAIT_SECONDS)


def pieces(area, longitudes):
    """`area` cut at each of `longitudes`, west to east, neighbours overlapping."""
    south, west, north, east = area
    edges = [west, *sorted(longitudes), east]
    return [(south, round(lo - (OVERLAP_DEGREES if i else 0), 4), north, hi)
            for i, (lo, hi) in enumerate(zip(edges, edges[1:]))]


def halves(area):
    south, west, north, east = area
    return pieces(area, [round((west + east) / 2, 4)])


def bounding_box(area):
    """As the API takes it: two opposite corners, each `(latitude,longitude)`."""
    south, west, north, east = area
    return f"({south},{west}),({north},{east})"


def fetch_pois(key):
    """Every POI of AREA, asked for piece by piece and joined by id.

    An answer at the cap is cut short, with nothing saying which rows are missing, so
    its piece is halved and asked for again. A row two pieces return (the overlap) is
    kept once; the same id twice in one answer is left for `build` to refuse.
    `compact` drops the nested reference objects, which `reference` then resolves: the
    same values in 11 MB instead of 38 MB.
    """
    pending = pieces(AREA, SPLIT_LONGITUDES)
    pois, seen, calls = [], set(), 0
    while pending:
        piece = pending.pop(0)
        if calls == MAX_POI_CALLS:
            raise Refused(f"{calls} POI calls and still an answer at the cap")
        calls += 1
        answer = get("poi/", {"boundingbox": bounding_box(piece), "countrycode": COUNTRY,
                              "maxresults": MAX_RESULTS, "compact": "true",
                              "verbose": "false"}, key)
        if not isinstance(answer, list):
            raise Refused("the POI answer isn't a list")
        print(f"poi/ {bounding_box(piece)}: {len(answer):,} rows", flush=True)
        if len(answer) >= MAX_RESULTS:
            if piece[3] - piece[1] <= 4 * OVERLAP_DEGREES:
                raise Refused(f"{len(answer)} rows, the cap, in a piece too narrow to halve")
            pending[:0] = halves(piece)
            continue
        ids = [row.get("ID") if isinstance(row, dict) else None for row in answer]
        pois += [row for row, row_id in zip(answer, ids) if row_id is None or row_id not in seen]
        seen.update(row_id for row_id in ids if row_id is not None)
    return pois


def fetch(key):
    """(pois, reference)."""
    return fetch_pois(key), get("referencedata/", {}, key)


def text(value, where):
    if value is not None and not isinstance(value, str):
        raise Refused(f"{where}: expected text, got {type(value).__name__}")
    return value


def number(value, where, required=False):
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Refused(f"{where}: expected a number, got {type(value).__name__}")
    return value


def whole(value, where, required=False):
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise Refused(f"{where}: expected a whole number, got {type(value).__name__}")
    return value


def without_nulls(pairs):
    return {key: value for key, value in pairs if value is not None}


def station(poi, operators):
    """One row: only what the app stores, values as Open Charge Map gives them."""
    poi_id = whole(poi.get("ID"), "ID", required=True)
    where = f"POI {poi_id}"
    address = poi.get("AddressInfo")
    if not isinstance(address, dict):
        raise Refused(f"{where}: no AddressInfo")
    title = text(address.get("Title"), f"{where} Title")
    if title is None:
        # The app's parser requires a title; one row without it fails its whole refresh.
        raise Refused(f"{where}: no Title")
    operator_id = whole(poi.get("OperatorID"), f"{where} OperatorID")
    if operator_id is not None and operator_id not in operators:
        raise Refused(f"{where}: operator {operator_id} isn't in the reference data")
    connections = poi.get("Connections") or []
    if not isinstance(connections, list):
        raise Refused(f"{where}: Connections isn't a list")
    return without_nulls([
        ("id", poi_id),
        ("title", title),
        ("address", text(address.get("AddressLine1"), f"{where} AddressLine1")),
        ("town", text(address.get("Town"), f"{where} Town")),
        ("province", text(address.get("StateOrProvince"), f"{where} StateOrProvince")),
        ("postcode", text(address.get("Postcode"), f"{where} Postcode")),
        ("lat", number(address.get("Latitude"), f"{where} Latitude", required=True)),
        ("lon", number(address.get("Longitude"), f"{where} Longitude", required=True)),
        ("operator", operators.get(operator_id)),
        ("usage_cost", text(poi.get("UsageCost"), f"{where} UsageCost")),
        ("status_updated", text(poi.get("DateLastStatusUpdate"), f"{where} DateLastStatusUpdate")),
        ("provider", whole(poi.get("DataProviderID"), f"{where} DataProviderID", required=True)),
        ("connections", [without_nulls([
            ("type", whole(c.get("ConnectionTypeID"), f"{where} ConnectionTypeID")),
            ("level", whole(c.get("LevelID"), f"{where} LevelID")),
            ("kw", number(c.get("PowerKW"), f"{where} PowerKW")),
            ("quantity", whole(c.get("Quantity"), f"{where} Quantity")),
        ]) for c in connections]),
    ])


def providers(stations, reference):
    """The data providers of the rows published, each with its licence as Open Charge
    Map states it. One that isn't flagged open refuses the whole file."""
    known = {p["ID"]: p for p in reference.get("DataProviders", [])}
    counts = {}
    for row in stations:
        counts[row["provider"]] = counts.get(row["provider"], 0) + 1
    listed = []
    for provider_id, rows in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        provider = known.get(provider_id)
        if provider is None:
            raise Refused(f"provider {provider_id} isn't in the reference data")
        if provider.get("IsOpenDataLicensed") is not True:
            raise Refused(f"provider {provider_id} ({provider.get('Title')}) isn't flagged "
                          f"as open data: {rows} rows")
        listed.append(without_nulls([
            ("id", provider_id),
            ("title", provider.get("Title")),
            ("url", provider.get("WebsiteURL")),
            ("license", " ".join(str(provider.get("License") or "").split()) or None),
            ("rows", rows),
        ]))
    return listed


def connection_types(stations, reference):
    """The connector types the rows published use, each with its title as Open Charge Map
    gives it, so the app can name a connector without the reference data. A type that
    isn't in the reference data refuses the whole file, as an operator does."""
    known = {t.get("ID"): t for t in reference.get("ConnectionTypes", [])}
    used = sorted({c["type"] for row in stations for c in row["connections"] if "type" in c})
    listed = []
    for type_id in used:
        connection_type = known.get(type_id)
        if connection_type is None:
            raise Refused(f"connection type {type_id} isn't in the reference data")
        title = text(connection_type.get("Title"), f"connection type {type_id} Title")
        listed.append(without_nulls([
            ("id", type_id),
            ("title", title if title and title.strip() else None),
        ]))
    return listed


def build(pois, reference, published_rows=None):
    """The file's content. Raises Refused for an answer that shouldn't replace the
    published file: too short, or a row the app couldn't read. An answer cut at the
    API's cap never gets here (`fetch_pois`)."""
    if not isinstance(pois, list):
        raise Refused("the POI answer isn't a list")
    if len(pois) < ROW_FLOOR:
        raise Refused(f"only {len(pois)} rows (floor {ROW_FLOOR})")
    if published_rows and len(pois) < published_rows * MIN_SHARE_OF_PUBLISHED:
        raise Refused(f"only {len(pois)} rows, against {published_rows} published")
    operators = {o["ID"]: o.get("Title") for o in reference.get("Operators", [])}
    # Blank reads as no operator, as in the app.
    operators = {k: (v if isinstance(v, str) and v.strip() else None) for k, v in operators.items()}
    stations = sorted((station(poi, operators) for poi in pois), key=lambda row: row["id"])
    ids = [row["id"] for row in stations]
    if len(set(ids)) != len(ids):
        raise Refused("the same POI id appears twice")
    return {
        "schema": SCHEMA_VERSION,
        "source": "Open Charge Map (https://openchargemap.org)",
        "providers": providers(stations, reference),
        "connection_types": connection_types(stations, reference),
        "stations": stations,
    }


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def render(payload):
    """One row per line, so a week's commit shows what changed. No build time in it:
    the bytes change only when the data does."""
    fields = [f"{dumps(key)}:{dumps(value)}" for key, value in payload.items()
              if not isinstance(value, list)]
    fields += [dumps(key) + ":[\n" + ",\n".join(dumps(e) for e in value) + "\n]"
               for key, value in payload.items() if isinstance(value, list)]
    return "{" + ",\n".join(fields) + "}\n"


def index(stations_text, rows, built_at):
    data = stations_text.encode("utf-8")
    return dumps({"schema": SCHEMA_VERSION, "built_at": built_at, "rows": rows,
                  "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}) + "\n"


def published_rows(out):
    """Rows in the file already published, or None when there is none yet."""
    try:
        return int(json.loads((out / "index.json").read_text(encoding="utf-8"))["rows"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--raw-dir", type=Path,
                        help="read poi.json and referencedata.json from this directory "
                             "instead of calling the API")
    parser.add_argument("--save-raw", type=Path,
                        help="also save the API's two answers to this directory")
    args = parser.parse_args(argv)

    try:
        if args.raw_dir:
            pois = json.loads((args.raw_dir / "poi.json").read_text(encoding="utf-8"))
            reference = json.loads((args.raw_dir / "referencedata.json").read_text(encoding="utf-8"))
        else:
            key = os.environ.get("OCM_API_KEY", "").strip()
            if not key:
                raise Refused("OCM_API_KEY isn't set")
            pois, reference = fetch(key)
            if args.save_raw:
                args.save_raw.mkdir(parents=True, exist_ok=True)
                (args.save_raw / "poi.json").write_text(dumps(pois), encoding="utf-8")
                (args.save_raw / "referencedata.json").write_text(dumps(reference), encoding="utf-8")
        payload = build(pois, reference, published_rows(OUT))
    except Refused as e:
        print(f"::error::Nothing published: {e}")
        return 1

    stations_text = render(payload)
    built_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "stations.json").write_text(stations_text, encoding="utf-8")
    (OUT / "index.json").write_text(index(stations_text, len(payload["stations"]), built_at),
                                    encoding="utf-8")
    print(f"stations.json: {len(payload['stations']):,} rows, {len(stations_text.encode()):,} bytes")
    for provider in payload["providers"]:
        print(f"  {provider['rows']:>6,}  {provider.get('title')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
