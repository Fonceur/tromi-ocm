# tromi-ocm

The [Open Charge Map](https://openchargemap.org) chargers shown in
[Tromi](https://fonceur.github.io/tromi/), a Québec gas-price and EV-charging app, published
as a static file so the app's installs don't each call Open Charge Map's API. Open Charge Map
asks apps with many users to work from a copy rather than the live API.

This is Open Charge Map's data with fields dropped and nothing else changed: no value is
edited, and nothing from another source is joined in. The plan lives in the app's private repo.

## The files

```
https://fonceur.github.io/tromi-ocm/data/qc/index.json
https://fonceur.github.io/tromi-ocm/data/qc/stations.json
```

`.github/workflows/build.yml` runs `build.py` once a week. It asks Open Charge Map for
the chargers in Canada within `(43.4,-79.8),(62.6,-57.1)`, Québec and what a trip out of it
reaches, and commits the result. Open Charge Map cuts an answer at 10,000 rows without saying
so (since 2026-12-24, its `MaxResultsLimit`; the area holds about 11,800), so the build asks for the area in two
pieces, west and east of Montréal, joins them by POI id, and halves any piece that still comes
back at the cap.

`index.json` is small and changes on every run:

```json
{"schema":1,"built_at":"2026-11-29T22:16:44Z","rows":11791,"bytes":3811398,"sha256":"d5fd…"}
```

`stations.json` has no build time in it, so its bytes change only when the data does. Read
`index.json` first, and download `stations.json` only when `sha256` differs from the copy you
hold.

```json
{"schema":1,
"source":"Open Charge Map (https://openchargemap.org)",
"providers":[
{"id":2,"title":"afdc.energy.gov","url":"http://www.afdc.energy.gov/","license":"…","rows":10116}
],
"connection_types":[
{"id":2,"title":"CHAdeMO"}
],
"stations":[
{"id":121340,"title":"County of Simcoe - Museum","address":"1151 Highway 26","town":"Minesing","province":"ON","postcode":"L9X 0Z7","lat":44.444431,"lon":-79.748559,"operator":"Shell Recharge","usage_cost":"Free","status_updated":"2023-05-01T06:10:00Z","provider":2,"connections":[{"type":2,"level":3,"kw":40,"quantity":1}]}
]}
```

- A key is left out when Open Charge Map has no value for it. `id`, `title`, `lat`, `lon`,
  `provider` and `connections` are always there; `connections` can be empty.
- `stations` is sorted by `id`, Open Charge Map's POI id.
- `province` is as entered: "QC", "Quebec" and "Québec" all occur.
- `operator` is the operator's title from Open Charge Map's reference data.
- `connections[].type` and `level` are Open Charge Map's `ConnectionTypeID` and `LevelID`.
- `connection_types` lists each `type` the rows use, sorted by `id`, with its title from Open
  Charge Map's reference data ("Type 1 (J1772)", "CCS (Type 1)"…), so an app can name a
  connector without that data. `title` is left out when Open Charge Map's is blank.
- `provider` is the `id` of an entry in `providers`.
- A row is listed whatever its status, sites still planned included, as the API returns them.

**A failed run means the answer looks wrong:** under 9,000 rows, under 90% of the rows already
published, still at the API's cap after 8 calls, a row with no title or position, an operator or connector
type missing from the reference data, or a data provider Open Charge Map doesn't flag as open
data. It publishes nothing, so Pages keeps serving the last good file and `built_at` ages.

These fields mirror what the apps read: Android's `OcmFileStationDto` and iOS's
`OcmFileRemoteDataSource`. Adding a key is safe: both ignore the ones they don't know. iOS
reads `connection_types` (from 1.0.4); Android names connectors from its own table.

**The format can't break in place.** Tromi 1.0.10 and later on Android, and 1.0.4 and later
on iPhone and iPad, refuse a file whose `schema` isn't 1, so `stations.json` and `index.json`
stay schema 1 at these URLs for as long as any shipped version reads them. A change that
removes or renames a key, or changes a value's type, goes in a new file name beside these.

```bash
python3 -m unittest discover -s tests
OCM_API_KEY=… python3 build.py                  # three API calls
OCM_API_KEY=… python3 build.py --save-raw raw   # and keep the API's answers
python3 build.py --raw-dir raw                  # rebuild from them, no API call
```

The build uses the standard library only. It is the one step that holds the API key, so no
installed package runs beside it, and the workflow runs on its schedule or by hand, never on a
pull request. A pull request runs only `.github/workflows/tests.yml`: the unit tests, with no key.

## Licence and credits

The data comes from [Open Charge Map](https://openchargemap.org), which redistributes several
sources, each under its own terms. `providers` in `stations.json` lists the ones in the current
file with the licence text Open Charge Map records for each. On 2026-11-29:

| Rows | Data provider | Licence |
|---|---|---|
| 10,116 | U.S. Department of Energy, Alternative Fuels Data Center ([afdc.energy.gov](https://afdc.energy.gov/)), provided by the National Renewable Energy Laboratory | "may be used for any purpose whatsoever" |
| 1,655 | Open Charge Map contributors | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| 12 | AddÉnergie Technologies Inc. | [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) |
| 8 | Greems Technologies | CC0, by data sharing agreement |

If you reuse the file, credit Open Charge Map and the data providers, as its
[terms](https://openchargemap.org/site/about/terms) ask. The data comes with no assurance of
accuracy from Open Charge Map, its providers, or this repo.
