# Controle Climático Brasil

English | [Português](README.pt-BR.md)

A weather dashboard for Brazil: maps by state and municipality, current conditions, today's and the week's forecast, alerts, and satellite, radar, wind and warnings layers. Every number comes from a real provider and the interface says which one. When there is no data, the dashboard shows "no data" instead of filling the gap.

![Demo: overview, forecast by day, state detail, satellite and warnings, light and dark theme](docs/img/demo.gif)

<!-- TODO: author's sentence about the use of AI agents in the development of this project -->

## Screenshots

| | |
|---|---|
| ![Overview, light theme](docs/img/visao-geral.png) | ![Map colored by forecast, with day picker](docs/img/mapa-previsao.png) |
| Overview, light theme | Forecast map (daily maximum) with day picker |
| ![State detail with today and the next 7 days](docs/img/estado.png) | ![Satellite layer, dark theme](docs/img/camadas-escuro.png) |
| State detail: today and the next 7 days | Satellite layer, dark theme |

On a phone (390 px wide):

<img src="docs/img/celular.png" alt="Overview on a 390 px screen" width="260">

The full video is in [docs/video/demo.webm](docs/video/demo.webm).

## The problem

There is plenty of open weather data, but every provider answers differently: different formats, usage quotas, update times, forecast models that disagree, and observations that cover only a few places. Putting it all on one screen means deciding, point by point, which value to show, when it is too old, and what to do when a source goes down.

One rule organizes the project: **never invent data**.

- No simulation, no interpolated values, and no filling a gap with another day's average.
- With no new data for a point, the last real value stays, flagged `desatualizado` (stale) together with its timestamp; if there never was one, the field is `null`.
- Every value records where it came from (`fontes`, `por_fonte`), and observations (weather stations) are kept apart from forecasts (models).

## How it works

```mermaid
flowchart LR
    subgraph EXT["External sources (HTTP)"]
        IBGE["IBGE: states, municipalities, boundaries"]
        GDF["Federal District geoportal: 37 administrative regions"]
        METAR["NOAA AviationWeather: METAR and SIGMET"]
        OM["Open-Meteo"]
        MET["MET Norway"]
        CPTEC["CPTEC/INPE via BrasilAPI"]
        GIBS["NASA GIBS: satellite"]
        RV["RainViewer: radar"]
        INMET["INMET: warnings"]
        GFS["NOAA NOMADS: GFS 0.5 degree"]
    end

    subgraph COL["Collector (Python, standard library only)"]
        BASE["Base cycle: 164 points<br/>METAR 10 min, MET 30 min,<br/>Open-Meteo 60 min, CPTEC 6 h"]
        PED["Request watchers<br/>municipalities and city forecast"]
        CAM["Animated layers, one thread each:<br/>satellite, radar, wind, warnings"]
    end

    DADOS[("dados/<br/>JSON and images,<br/>atomic writes")]

    subgraph SRV["Server (Rust, axum, in Docker)"]
        API["/api/* and the front-end files<br/>dados/ mounted read-only"]
    end

    UI["Front end (React, TypeScript, Vite, d3-geo)"]

    IBGE --> BASE
    GDF --> BASE
    METAR --> BASE
    OM --> BASE
    MET --> BASE
    CPTEC --> BASE
    IBGE --> PED
    OM --> PED
    MET --> PED
    METAR --> PED
    GIBS --> CAM
    RV --> CAM
    INMET --> CAM
    METAR --> CAM
    GFS --> CAM

    BASE --> DADOS
    PED --> DADOS
    CAM --> DADOS
    DADOS --> API
    API <--> UI
    API -. "creates dados/pedidos/*.pedido (empty file)" .-> PED
```

Python and Rust never call each other. Everything passes through files:

1. The collector writes `dados/snapshot.json` (27 states, capitals, mesoregions, alerts, the status of each provider), the layers in `dados/camadas/` and the forecasts in `dados/previsao/`.
2. The server loads those files into memory, checks their modification time and size every 2 seconds, and swaps in the new version when something changes. If a file arrives invalid, it keeps the last good version.
3. Municipalities and per-city forecasts are collected on demand, so the Open-Meteo quota is not spent on thousands of points nobody opened. The front end calls `GET /api/estados/{UF}/municipios`; if the file is missing or older than 30 minutes, the server creates an empty marker in `dados/pedidos/` and answers `202`. The collector, which watches that folder every 2 seconds, runs the collection and writes the result. The front end repeats the request until the data arrives.

### How providers become one value

- A METAR station within 25 km of the point, with an observation less than 2 hours old: temperature, humidity and wind come from it (`observado: true`). Humidity is derived from temperature and dew point (Magnus formula).
- No station nearby: the average of Open-Meteo and MET Norway, or just the one that answered.
- Wind direction is the vector mean, never the arithmetic one.
- Daily rain comes from Open-Meteo and is the model's total for the day, future hours included; it is labelled that way.
- Each provider's values are kept in `por_fonte` so they can be compared.

### Alerts

These are the project's own rules, applied to each capital, mesoregion and municipality. They do not replace official warnings:

| Type | Yellow | Orange | Red |
|---|---|---|---|
| Heat (temperature) | 32 °C or more | 35 °C or more | 38 °C or more |
| Low humidity | 30 % or less | 20 % or less | 12 % or less |
| Daily rain | 20 mm or more | 30 mm or more | 50 mm or more |
| Wind | 40 km/h or more | 60 km/h or more | 80 km/h or more |

Official INMET warnings and SIGMETs appear as a separate layer, with the source stated.

## Decisions and why

**A Rust server running in Docker.** The API only serves files that are already prepared, so its job is to read, keep in memory and answer quickly. Gzip is computed once per version of the data, not per request, and images are read from disk without being held in memory. Running in a container is a practical choice: Windows Smart App Control blocks unsigned executables, so the binary is compiled and run inside Docker. As a side benefit, the container gets `dados/` read-only; the only place it writes is `dados/pedidos/`. To edit the Rust code in VS Code the repository includes a Dev Container, because `rust-analyzer.exe` is blocked in the same way.

**Atomic files.** The collector writes to a temporary file, forces it to disk and swaps it in with `os.replace`. A reader never sees half a JSON file, and the two processes need no lock.

**Quota limits.** The free Open-Meteo API allows 10,000 calls a day, 5,000 an hour and 600 a minute, counting every coordinate. The collector keeps a daily budget on disk with a ceiling of 9,000, limits the weight per minute and per hour with a margin below the published figures, obeys `Retry-After`, and gives a user's request priority over the periodic refresh. For MET Norway it honours `Expires` and `If-Modified-Since`.

**Isolated layers.** Satellite, radar, wind and warnings each run in their own thread, with a timeout and growing delays after failures. A stuck layer does not delay the base collection or the other layers. Every download is capped at 5 MB and the file signature (JPEG, PNG, GRIB) is checked before anything is written.

**Standard library only in the collector.** No `pip install`: `urllib`, `json`, `threading`, `concurrent.futures`. Even the GRIB2 reader used for GFS wind is our own and covers only the subset needed. The cost is more code to maintain; the benefit is zero dependencies to audit and update.

**Forecasts without double counting.** MET Norway returns an hourly series at first and 6-hour blocks later. The calculation uses the series without overlap, never adds blocks that intersect, marks as `aproximado` a day that receives hours from a block crossing midnight, and leaves out a day without enough coverage. Hours of today that have already passed come from earlier forecasts stored by the collector; they are forecasts, never measurements.

**Clean shutdown.** `run.py` puts its children in a Windows Job Object so the collector and the container die with it even if it is killed, and the server exits on its own when it loses standard input (`--parar-com-stdin`).

## Running it from scratch

Requirements: Python 3.12, Node 20 or newer (only used to build the front end; tested with 24) and Docker Desktop running. Tested on Windows 11; the server runs on Linux inside the container.

```
git clone https://github.com/Beas-rgb/controle-climatico-brasil.git
cd controle-climatico-brasil

cd frontend
npm ci
npm run build
cd ..

python run.py          # port 8000
python run.py 8080     # another port
```

Open http://127.0.0.1:8000. The first time, `run.py` builds the server image (a few minutes) and the collector downloads the geography and runs its first collection; until then the API answers "Dados ainda não coletados" (data not collected yet). The data lives in `dados/`, which is not in Git.

The `run.py` terminal accepts: `status` (sources, data timestamp, alerts, collector), `abrir` (open the browser), `ajuda` (help) and `sair` (quit, or `Ctrl+C`).

**Request identification.** The collector identifies itself to every source as `controle-climatico-brasil/1.0 (+https://github.com/Beas-rgb/controle-climatico-brasil)`, as the MET Norway terms ask (application name and a contact address). A fork should replace it with its own identification, without editing the code:

```
set CONTROLE_CLIMATICO_USER_AGENT=my-project/1.0 (+https://github.com/<user>/<repository>)
```

In PowerShell: `$env:CONTROLE_CLIMATICO_USER_AGENT = "..."`. On Linux or macOS: `export CONTROLE_CLIMATICO_USER_AGENT="..."`.

### Collector only

```
python coletor/coletor.py --uma-vez                 # one full collection, then exit
python coletor/coletor.py --uma-vez --somente-cache # no network, reuse dados/cache/
python coletor/validar.py                           # check dados/ against the contract
```

### Developing the front end

```
cd frontend
npm run dev     # http://127.0.0.1:5173, with /api forwarded to http://127.0.0.1:8000
```

## Tests

No test touches the internet: the network is blocked during tests and provider responses are recorded.

```
python coletor/testar_previsao.py
python coletor/testar_previsao_coleta.py
python coletor/testar_camadas.py
python coletor/testar_camadas_fontes.py
python coletor/testar_limitador.py      # some cases need dados/ and are skipped without it

cd frontend
npx tsc --noEmit
node --test tests/*.test.mjs
npm run build

cd ../servidor                           # needs Rust; on Windows, use the Dev Container
cargo check --locked
cargo test --locked
```

The same set runs on GitHub Actions (`.github/workflows/ci.yml`) with pinned Python, Node and Rust versions. The collector is tested with an accelerated clock and simulated responses (Open-Meteo limit, day rollover, time zones, 6-hour blocks, null values, 304 responses, unexpected INMET formats).

## Data sources

| Source | Used for | License or terms (checked against the official texts) |
|---|---|---|
| [Open-Meteo](https://open-meteo.com) | model: temperature, humidity, wind, rain, clouds | CC BY 4.0, with credit. The free API is non-commercial use only and has per-minute, hourly and daily limits |
| [MET Norway](https://api.met.no) | model: same fields, plus the week's forecast | NLOD 2.0 and CC BY 4.0, credit "MET Norway". Requires an identifying User-Agent; limit of 20 req/s |
| [NOAA AviationWeather](https://aviationweather.gov/data/api/) | METAR observations and SIGMET | NWS information is in the public domain, with no use implying endorsement. API limited to 100 req/min |
| [NASA GIBS](https://nasa-gibs.github.io/gibs-api-docs/) | satellite imagery | NASA open data; the acknowledgment in the [usage guidance](https://www.earthdata.nasa.gov/engage/open-data-services-software-policies/data-use-guidance) is requested |
| [RainViewer](https://www.rainviewer.com/api.html) | radar | Free API for personal and educational use only; credit with a link is required |
| [NOAA NOMADS](https://nomads.ncep.noaa.gov/) | forecast wind and clouds (GFS 0.5 degree) | US government data; I did not find an explicit license on the page I read |
| [CPTEC/INPE](https://www.cptec.inpe.br) via [BrasilAPI](https://brasilapi.com.br) | official capital-city forecast | BrasilAPI code is MIT. I did not confirm the license of the CPTEC data |
| [IBGE](https://www.ibge.gov.br) | states, municipalities, boundaries | I could not open the terms (the site blocked automated reading); check before redistributing |
| Federal District geoportal | 37 administrative regions | Terms of use not confirmed |
| [INMET](https://portal.inmet.gov.br) | weather warnings | No public documentation for the API; terms not confirmed, and it may change without notice |

More detail, the addresses used and the caveats of each source are in [docs/fontes.md](docs/fontes.md) (in Portuguese). MET Norway's terms also ask that a responsible person has read and accepted them before use; anyone running the collector regularly should read them.

This is a study and portfolio project, with no commercial purpose. The repository does not redistribute collected data (`dados/` is outside Git); each dataset stays subject to its provider's terms.

## Limitations

- **Provider coverage.** Real observations exist only where there is a METAR station, which means airports. The rest of the map is model output, and the interface marks which is which. The two model sources can disagree with each other.
- **On-demand municipalities.** The first time a state is opened it waits for a collection and the interface shows "coletando" (collecting). With the Open-Meteo quota exhausted or blocked, the file is written without that source and completed later.
- **Simple alerts.** Fixed thresholds on the current value, with no regard for local climate, multi-day accumulation or terrain. They are not official warnings.
- **INMET.** The warnings endpoint is undocumented. If it changes, the warnings layer becomes "indisponivel" with the reason, and everything else keeps working.
- **Satellite and radar.** Frames cover only the last few hours. Radar covers part of the country; outside it the interface shows "sem radar" (no radar), which does not mean "no rain".
- **Time zones.** Offsets are fixed (no daylight saving since 2019) and do not depend on `tzdata`, because Windows `zoneinfo` does not ship it.
- **Local use.** Meant to run on the developer's machine, with the port bound to `127.0.0.1`. There is no authentication, HTTPS or load protection, and the server was not designed to be exposed to the internet.
- **Windows-first.** The documented flow relies on Docker Desktop. On Linux or macOS `run.py` should work with Docker, but it was not tested there.
- **UI tests.** The front end has logic tests (formatting, frame ordering, map utilities), not automated browser tests.

## License

MIT (see `LICENSE`), copyright João Gabriel. The license covers only the code in this repository: each data provider's terms, listed above and in [docs/fontes.md](docs/fontes.md), still apply to anyone using the project, including Open-Meteo's non-commercial limit and RainViewer's personal and educational limit.

## Layout

| Folder | Contents |
|---|---|
| `coletor/` | collection, analysis, validation and tests (Python) |
| `servidor/` | API and front-end file server (Rust, axum) and Dockerfile |
| `frontend/` | the interface (React, TypeScript, Vite) and its tests |
| `run.py` | launcher: builds the image, starts server and collector, command terminal |
| `LICENSE` | MIT license |
| `docs/` | source details and README images |
| `.devcontainer/`, `.vscode/` | environment for editing the Rust code in VS Code |
| `dados/` | generated at run time; outside Git |
