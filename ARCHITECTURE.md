# Strategy Engine — Backbone Build Spec

> **For the coding agent.** Build exactly what is specified here: the backbone of a multi-asset
> strategy engine. Strategy content (theses, tickers, trigger levels) is user data and is NOT
> part of this build — the backbone must be fully generic and testable with fixtures only.
> Work milestone by milestone (§15). Do not invent features beyond this spec.

## 0. What this system is

A personal decision engine for discretionary trading/investing strategies:

1. **Ingest** market data from multiple pluggable sources (equities, commodity futures, FX now; crypto later).
2. **Normalize** everything into one canonical store.
3. **Process** derived series (indicators, ratios, currency conversions).
4. **Evaluate** pre-registered conditions from strategy manifests against the canonical data.
5. **Notify** the user via Telegram only when a decision is due (BUY / KILL / REVIEW / DATA alerts).
6. **Record** every alert, decision, and override in an append-only ledger.

Runs on a single small Linux box (cron/systemd or foreground scheduler). Single user. No web UI.

## 1. Non-negotiable principles

1. **The backbone knows no tickers.** All instruments live in `instruments.yaml`; all strategies live in `strategies/*.yaml`. Core code never hardcodes a symbol.
2. **One canonical data model.** Source adapters translate at the edge; everything past the adapter speaks canonical.
3. **No trigger ever fires on stale or bad data.** A data-freshness gate runs before every evaluation. Stale data produces a `DATA_STALE` alert (max once/day/instrument), never a trade signal.
4. **Append-only ledger.** Alerts, evaluations, decisions, overrides are inserted, never updated or deleted.
5. **Safe expression evaluation.** The condition DSL is parsed via a whitelisted Python AST walk. `eval()`/`exec()` are forbidden anywhere in the codebase.
6. **Crypto-ready, not crypto-built.** Nothing in core may assume trading sessions exist (calendars are data, `24x7` is valid); the ccxt adapter is a later drop-in behind the same interface.

## 2. Tech stack

- Python 3.12, managed with `uv` (`pyproject.toml`)
- `pydantic` v2 (models + YAML schema validation), `PyYAML`
- `pandas`, `pyarrow` (Parquet time-series store)
- `yfinance` (primary source), `pandas-datareader`/Stooq (fallback source)
- `APScheduler` (in-process scheduler), `python-telegram-bot` v21
- `sqlite3` stdlib (metadata + ledger), `typer` (CLI)
- `pytest`, `ruff` — both must pass at the end of every milestone
- Later (M7): `ccxt`

### 2.1 Considered and rejected (decision record — do not re-add without cause)

- **Kafka / Redis / any message broker:** wrong tool at one-operator, one-box scale — you would be
  operating a distributed log to move a dozen messages a day. Durability needs are already met:
  ingest is idempotent, alerts persist in SQLite with `delivered` + retry, evaluations are
  replayable from the parquet store. **Seam if ever needed:** sub-minute crypto streaming (post-M7)
  would add a queue at the adapter edge behind `DataSource` — core stays untouched.
- **Postgres / TimescaleDB:** a server process to babysit for data volumes that fit in single
  parquet files per instrument. SQLite WAL + Parquet cover metadata and time series with zero ops.
- **Sentiment scoring:** noisy, unfalsifiable, and not condition-testable. The AI budget goes to
  **structured event extraction** instead (M9): concrete numbers and events pulled from text into
  fields that conditions can compare against.

## 3. Repository layout

```
strategy-engine/
├── ARCHITECTURE.md              # this file
├── pyproject.toml
├── .env.example                 # TELEGRAM_BOT_TOKEN=, TELEGRAM_CHAT_ID=
├── engine.yaml                  # runtime config: paths, schedules, tolerances
├── instruments.yaml             # instrument registry (user content)
├── strategies/                  # user content: one YAML manifest per strategy
│   └── .gitkeep
├── fixtures/                    # TEST-ONLY instruments, manifests, CSV bar data
├── data/                        # created at runtime: parquet + sqlite (gitignored)
├── src/engine/
│   ├── models.py                # pydantic domain models + manifest schemas
│   ├── registry.py              # loads/validates instruments.yaml, strategies/
│   ├── sources/
│   │   ├── base.py              # DataSource ABC, SourceError, Resolution enum
│   │   ├── yfinance_source.py
│   │   └── stooq_source.py
│   ├── store/
│   │   ├── bars.py              # parquet read/write, idempotent upsert, freshness
│   │   └── db.py                # sqlite schema, migrations, accessors
│   ├── processing/
│   │   ├── canonical.py         # tz→UTC, price_scale, dedupe, quality flags
│   │   ├── indicators.py        # sma, ema, zscore, atr, pct_change, min_n, max_n
│   │   └── continuous.py        # futures continuous-series interface (M7 impl)
│   ├── conditions/
│   │   ├── dsl.py               # AST-whitelist parser/validator/evaluator
│   │   ├── functions.py         # DSL function registry bound to store+indicators
│   │   └── lifecycle.py         # armed → fired → cooldown state machine
│   ├── catalysts.py             # catalyst calendar loop (T-3 warn, T+1 review)
│   ├── notify/
│   │   ├── telegram.py          # bot: send alerts, digest, /review, /ack, /override
│   │   └── format.py            # message templates
│   ├── ledger.py                # append-only writes, override capture
│   ├── scheduler.py             # APScheduler job wiring
│   └── cli.py                   # typer app (entry point: `engine`)
└── tests/
    ├── test_models.py
    ├── test_dsl.py              # incl. security rejection tests
    ├── test_store.py
    ├── test_lifecycle.py
    ├── test_freshness.py
    └── golden/                  # fixture CSVs + expected indicator outputs
```

## 4. Domain model (`models.py`, pydantic v2)

```python
class AssetClass(str, Enum):
    EQUITY = "equity"
    COMMODITY_FUTURE = "commodity_future"
    COMMODITY_SPOT = "commodity_spot"
    CRYPTO = "crypto"
    FX = "fx"
    INDEX = "index"

class Resolution(str, Enum):
    D1 = "1d"          # v1 ships daily only; enum exists so 1h/15m are additive
    H1 = "1h"

class SourceMapping(BaseModel):
    source: str                  # "yfinance" | "stooq" | later "ccxt:binance"
    symbol: str                  # source-native: "SAF.PA", "HG=F", "BTC/USDT"
    priority: int = 0            # lower tried first; next on SourceError

class Instrument(BaseModel):
    id: str                      # canonical id used everywhere: "SAF_PA", "HG_F"
    name: str
    asset_class: AssetClass
    currency: str                # ISO-4217 ONLY. "GBp" is invalid — see price_scale
    calendar: str                # "XPAR" | "XLON" | "XNYS" | "CME" | "24x5" | "24x7"
    price_scale: float = 1.0     # multiply raw feed prices (0.01 for pence feeds)
    sources: list[SourceMapping]

class Premise(BaseModel):
    id: str
    claim: str
    observable: str              # free text; enforced non-empty

class ConditionKind(str, Enum):
    BUY = "BUY"; KILL = "KILL"; TRIM = "TRIM"; REVIEW = "REVIEW"

class ConditionSpec(BaseModel):
    id: str
    kind: ConditionKind
    when: str                    # DSL expression (§8); validated at load time
    action: str                  # pre-registered instruction, sent verbatim in alert
    resolution: Resolution = Resolution.D1
    freshness: str = "1d"        # max age of newest bar for eval to run
    cooldown: str = "7d"         # after firing, silent for this long
    repeat: bool = False         # re-arm after cooldown?

class CatalystEvent(BaseModel):
    date: date
    event: str
    review: Literal["required", "optional"] = "required"

class StrategyState(str, Enum):
    RESEARCH="research"; WATCHING="watching"; TRANCHE_1="tranche_1"
    FULL="full"; TRIMMING="trimming"; EXITED="exited"; KILLED="killed"

class StrategyManifest(BaseModel):
    id: str
    instruments: list[str]       # canonical ids; must exist in registry
    state: StrategyState
    thesis: str
    premises: list[Premise]
    conditions: list[ConditionSpec]
    catalysts: list[CatalystEvent] = []
    review_staleness_days: int = 90
    # validator: at least one KILL condition required unless state == "research"
```

Registry validation (`registry.py`) fails hard (nonzero exit, all errors listed) on: duplicate ids, unknown instrument references, DSL that doesn't parse, DSL referencing unregistered instruments (including FX pairs needed by `in_ccy`), missing KILL condition on any non-research manifest.

## 5. Storage

**Time series — Parquet.** `data/bars/{instrument_id}/{resolution}.parquet`, columns:
`ts` (UTC, ns), `open, high, low, close` (float64, canonical currency after `price_scale`),
`volume` (float64, NaN allowed), `source` (str). Sorted by `ts`, unique on `ts`
(upsert = read → concat → drop_duplicates keep=last → sort → atomic write via temp file + rename).

**Metadata + ledger — SQLite** (`data/engine.db`), WAL mode, migrations as ordered `.sql` files applied by `db.py` at startup:

```sql
instruments(id TEXT PRIMARY KEY, body_json TEXT, updated_at TEXT);
ingest_state(instrument_id TEXT, resolution TEXT, source TEXT, last_ts TEXT,
             PRIMARY KEY(instrument_id, resolution, source));
strategy_state(strategy_id TEXT PRIMARY KEY, state TEXT, manifest_hash TEXT, updated_at TEXT);
condition_state(strategy_id TEXT, condition_id TEXT, status TEXT,       -- armed|fired|cooldown|done
                last_fired_at TEXT, cooldown_until TEXT, last_eval_bar_ts TEXT,
                PRIMARY KEY(strategy_id, condition_id));
catalysts(id INTEGER PRIMARY KEY, strategy_id TEXT, date TEXT, event TEXT,
          review TEXT, warned_at TEXT, reviewed_at TEXT);
alerts(id INTEGER PRIMARY KEY, ts TEXT, strategy_id TEXT, condition_id TEXT,
       kind TEXT, payload_json TEXT, delivered INTEGER DEFAULT 0);
reviews(id INTEGER PRIMARY KEY, ts TEXT, strategy_id TEXT, premise_id TEXT,
        verdict TEXT, note TEXT);                                        -- intact|shaky|falsified
ledger(id INTEGER PRIMARY KEY, ts TEXT, kind TEXT, strategy_id TEXT,
       ref_alert_id INTEGER, actor TEXT, body_json TEXT);
```

`ledger.py` exposes only `append(...)`. Code review rule: no UPDATE/DELETE against `ledger` or `alerts` payloads anywhere (a test greps the codebase for this).

## 6. Ingestion layer

```python
class DataSource(ABC):
    name: str
    @abstractmethod
    def fetch_bars(self, mapping: SourceMapping, resolution: Resolution,
                   start: datetime, end: datetime) -> pd.DataFrame:
        """Return columns [ts, open, high, low, close, volume], ts tz-aware UTC,
        prices in the feed's native quote (scaling happens in processing).
        Raise SourceError on any failure. Never silently return partial data:
        set df.attrs['complete'] = bool."""
```

- **Fallback:** for each instrument, try mappings in `priority` order; on `SourceError`, try next; if all fail, record failure in `ingest_state` and (max once/day) emit a `DATA_SOURCE_DOWN` alert.
- **Incremental:** fetch from `last_ts - 5 bars` (overlap re-fetch heals late corrections) to now; upsert is idempotent.
- **Backfill:** CLI-driven full-history fetch per instrument.
- **Rate limiting:** simple token bucket per source (config: default 30 req/min); jittered retries ×3.
- **Commodity futures note (important, do not "fix" this):** yfinance continuous front-month tickers (`HG=F`, `GC=F`, `CL=F`, …) contain roll artifacts — price gaps at contract roll. This is acceptable for *level* triggers (that is the quoted price) but distorts long-window indicators. Do not attempt to smooth or repair these gaps in v1; proper back-adjusted continuous series is M7 (`processing/continuous.py` interface: `build_continuous(contracts, roll_rule, adjust_method)` — stub with NotImplementedError + docstring now).
- **LSE/pence note:** feeds quoting pence (e.g. `RR.L`) are handled via `price_scale: 0.01` and `currency: GBP` in the registry. Add a canonicalization sanity check: if an equity's median close changes by ~100× between two ingests, flag `SCALE_SUSPECT` quality alert instead of storing.

## 7. Processing layer

`canonical.py` pipeline per (instrument, resolution) after ingest: tz-normalize → apply `price_scale` → drop exact-duplicate rows → sort → quality flags (`gap` if missing expected sessions per calendar; `stale` per §8 freshness; `scale_suspect` per above).

`indicators.py`: pure functions over a close/ohlc DataFrame — `sma(s,n)`, `ema(s,n)`, `zscore(s,n)`, `pct_change(s,n)`, `atr(df,n)`, `min_n(s,n)`, `max_n(s,n)`. Deterministic, NaN until warm-up, covered by golden tests.

FX conversion: `in_ccy(instrument, ccy)` multiplies through registered FX instruments (e.g. `EURUSD`). No auto-discovery — if the needed pair is not in `instruments.yaml`, registry validation fails with a message naming the missing pair.

## 8. Condition engine

### 8.1 DSL

Boolean expressions over whitelisted functions. Examples:

```
close('SAF_PA') <= 306
close('HG_F') / sma('HG_F', 200) < 0.9
zscore('HG_F', 90) < -2 and volume('HG_F') > sma_volume('HG_F', 20)
cross_below('RR_L', 9.80)
in_ccy('BHP_L', 'USD') < 0.85 * max_n_ccy('BHP_L', 'USD', 250)
ratio('HG_F', 'GC_F') < 0.0011
```

**Allowed AST nodes:** `Expression, BoolOp(And|Or), UnaryOp(Not|USub), BinOp(Add|Sub|Mult|Div),
Compare(< <= > >= == !=), Call, Constant(int|float|str), Name` (function names only).
**Everything else is rejected at load time** — especially `Attribute`, `Subscript`, `Lambda`,
comprehensions, f-strings, walrus. Implementation: `ast.parse(expr, mode="eval")` then an explicit
node-walk validator, then evaluation by interpreting the validated tree against the function
registry. Never `eval`/`exec`/`compile`-and-run.

**Function registry (v1):** `close, open, high, low, volume` (latest complete bar);
`sma, ema, zscore, pct_change, atr, min_n, max_n, sma_volume` (window fns);
`ratio(a,b), spread(a,b)`; `fx(pair)`, `in_ccy(id, ccy)`, `max_n_ccy(id, ccy, n)`;
`cross_below(id, level), cross_above(id, level)` (compare previous vs latest bar).
All instrument arguments are canonical-id strings; registry rejects unknown ids at load.
**Reserved names (reject with "not yet implemented" until their milestone):** `series`,
`series_pctile` (M8), `event_field` (M9) — reserving them now means macro/positioning and
event-driven conditions land later without a grammar change.

**Security tests (must exist in `test_dsl.py`):** each of
`__import__('os').system('x')`, `().__class__.__mro__`, `close.__globals__`,
`[x for x in ()]`, `open('/etc/passwd')` → raises `DSLValidationError` at parse/validate time
(note: `open('/etc/passwd')` *parses* but must fail because `/etc/passwd` is not a registered
instrument id — unknown-id rejection is part of the security surface).

### 8.2 Trigger lifecycle (`lifecycle.py`)

```
armed --(expr true on a NEW complete bar with fresh data)--> fired
fired: insert alert + ledger row, set cooldown_until = now + cooldown
cooldown --(elapsed)--> re-armed if repeat else done
```

- Evaluate at most once per new bar: skip if `bar.ts == last_eval_bar_ts`.
- **Freshness gate:** eval runs only if the newest bar's age ≤ expected cadence for the
  instrument's calendar + grace (config default: daily bars, 18h grace; `24x7` calendars, 2×
  resolution). Otherwise skip + `DATA_STALE` alert (deduped to once/day/instrument).
- KILL conditions can also be satisfied by reviews: if a strategy's recorded review verdicts
  meet its manifest rule (v1 fixed rule: any premise `falsified`, or ≥2 `shaky`), emit KILL.

## 9. Scheduling & calendars

Calendars are config data (`engine.yaml`): each calendar id maps to weekmask + session close
time + timezone; `24x7`/`24x5` are special cases. v1 needs correctness only for "is a new daily
bar expected since t?" — no exchange-holiday library required; a `holidays: []` list per calendar
is honored if present.

APScheduler jobs (defaults in `engine.yaml`, all overridable):

- `pipeline` hourly: ingest incremental → process → evaluate → dispatch alerts
- `catalyst_check` daily 08:00 Europe/Budapest: T-3 warning; T+1 opens a review flow
- `hygiene` weekly: stale-thesis nudges (`review_staleness_days`), `research` manifests >30d old
- `digest` Sunday 17:00: per strategy — state, distance-to-nearest-trigger (%), next catalyst

`engine run` starts the scheduler in the foreground (systemd-friendly). Every job is also
invokable one-shot via CLI for cron users.

## 10. Notifications (Telegram)

Alert template (all alerts include the fired rule, the numbers, and the pre-registered action verbatim):

```
[BUY] SAF_PA — entry_t1
close 305.40 ≤ 306   (bar 2026-08-14, data fresh)
Action on file: BUY tranche 1 = X% of target
strategy: saf-staged-entry     /ack 8123   /override 8123 <reason>
```

Commands: `/status` (compact all-strategy view), `/digest` (send now),
`/review <strategy_id>` (walks premises with inline buttons intact/shaky/falsified, writes
`reviews` rows, then applies §8.2 review-KILL rule), `/ack <alert_id>`,
`/override <alert_id> <reason…>` (reason mandatory → ledger), `/pause <strategy_id>` /
`/resume <strategy_id>` (suppresses alerts, logged). Unknown chat ids are ignored (single-user
bot; chat id pinned from `.env`).

Delivery: mark `alerts.delivered` only on Telegram API success; undelivered alerts retry on next
pipeline run. `--dry-run` mode prints alerts to stdout instead of sending (used in tests/CI).

## 11. CLI (`typer`, entry point `engine`)

```
engine validate                      # instruments.yaml + strategies/ schema+DSL check
engine backfill --instrument HG_F --start 2015-01-01
engine ingest                        # incremental, all instruments
engine evaluate [--dry-run]          # process + evaluate + (print|send)
engine status                        # table: strategy, state, nearest trigger, freshness
engine digest [--send]
engine run                           # foreground scheduler
engine simulate --strategy X --price "SAF_PA=305" [--dry-run]   # inject price, test wiring
```

## 12. Configuration

- `.env`: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (never in git; `.env.example` committed).
- `engine.yaml`: data paths, calendars, schedules, freshness grace, rate limits, cooldown default.
- `instruments.yaml` + `strategies/`: user content, git-tracked in the user's own repo.
- `fixtures/`: 4 instruments (EUR equity, GBP pence-scaled equity, USD commodity future, FX pair),
  1 manifest marked `TEST-ONLY`, deterministic CSV bar data. Tests must run offline —
  all source adapters are mocked with these CSVs; no network in pytest.

## 13. Error handling summary

Source down → fallback → `DATA_SOURCE_DOWN` (deduped daily). Stale data → skip eval +
`DATA_STALE`. Scale anomaly → quarantine bars + `SCALE_SUSPECT`. Manifest invalid → refuse to
load anything, list all errors, exit nonzero (an engine half-loaded with 3 of 5 strategies is
worse than one that refuses to start). Telegram down → alerts queue undelivered and retry.
Every failure path has a test.

## 14. Explicitly out of scope (do not build)

Strategy content; backtesting; order execution / broker integration; portfolio accounting;
position sizing math; web UI; ML/forecasting; multi-user anything.

## 15. Milestones — build in this order, each ends green (`ruff` + `pytest`)

- **M1 — skeleton & models.** Repo scaffold, pydantic models, registry loading/validation,
  sqlite migrations, `engine validate` works against `fixtures/`. *Done when:* invalid fixture
  variants (missing KILL, unknown instrument, bad DSL) each fail with a clear message.
- **M2 — ingestion & store.** yfinance + stooq adapters, fallback, incremental upsert, backfill
  CLI, parquet store. *Done when:* re-running ingest produces byte-identical parquet (idempotent);
  adapter unit tests run offline against fixture CSVs.
- **M3 — processing.** Canonicalization (scale, tz, flags), indicator library. *Done when:*
  golden tests match expected outputs incl. pence-scaling and gap flagging.
- **M4 — condition engine.** DSL validator/evaluator, function registry, lifecycle state machine,
  freshness gate. *Done when:* all security rejection tests pass; lifecycle tests cover
  armed→fired→cooldown→re-arm, once-per-bar, and stale-skip paths.
- **M5 — scheduler & Telegram.** Pipeline job, alert dispatch, `--dry-run`, `/ack`, `/override`,
  `/status`, `simulate`. *Done when:* `engine simulate` end-to-end produces a correctly formatted
  alert in dry-run, and delivery retry logic is tested.
- **M6 — catalysts, reviews, ledger, digest.** T-3/T+1 flows, `/review` premise walk,
  review-driven KILL, weekly digest, hygiene job. *Done when:* a fixture catalyst drives the full
  warn→review→KILL path in tests.
- **M7 (later, do not start unprompted).** `ccxt` adapter behind `DataSource`; hourly resolution
  end-to-end; back-adjusted continuous futures in `processing/continuous.py`.
- **M8 (later, do not start unprompted) — macro & positioning series.** The observables commodity
  theses actually key off. A slim second store `data/series/{series_id}.parquet`
  (`ts, value, source`), a `SeriesSource` ABC parallel to `DataSource`, and three adapters:
  **FRED** (rates, DXY, inflation), **EIA** (energy inventories), **CFTC COT** (weekly
  speculative-positioning CSVs → net position series). New tables via ordered migrations:
  `series_registry`, `series_ingest_state`. Implement reserved DSL functions `series(id)` and
  `series_pctile(id, window)` (e.g. `series_pctile('COT_HG_NET', 156) > 0.9`). Same freshness
  gating as bars, with per-series cadence (COT is weekly: grace 9d). *Done when:* a fixture COT
  CSV drives a `series_pctile` condition end-to-end offline.
- **M9 (later, do not start unprompted) — structured event extraction ("AI plugin").** Purpose:
  turn text into condition-testable fields, e.g. `event_field('BHP', 'fy_results',
  'fcf_conversion', max_age='30d') < 0.8`. Pipeline: RSS adapter + manual `engine paste-text` →
  `raw_texts(sha UNIQUE, text, processed)` → extractor calls the Anthropic API with a
  JSON-schema-constrained prompt → `events(ts, instrument_id, type, fields_json, confidence,
  source_sha)`. Rules: cache by sha (never pay twice); daily token budget in `engine.yaml` with
  hard stop + alert; `confidence ≥ 0.8` events evaluable via `event_field`, lower-confidence
  events surface in the weekly digest for manual confirmation, never auto-fire a KILL; model name
  in config, `ANTHROPIC_API_KEY` from `.env`. Extraction only — no sentiment scores, no
  forecasting. *Done when:* a fixture headline produces an `events` row and drives an
  `event_field` condition in dry-run, and the budget hard-stop path is tested.

## 16. Agent working notes

Type-hint everything; small pure functions; no global state except the two stores. Prefer
boring stdlib solutions. When this spec is ambiguous, choose the simplest interpretation that
keeps §1's principles intact, and leave a `# SPEC:` comment at the decision site.
