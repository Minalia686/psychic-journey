# Strategy Engine

A personal, single-user decision engine for discretionary trading/investing
strategies. It ingests multi-asset market data, normalizes it into one canonical
store, evaluates pre-registered conditions from strategy manifests, and notifies
via Telegram only when a decision is due — recording every alert and decision in
an append-only ledger.

The full build specification and decision record live in
[`ARCHITECTURE.md`](./ARCHITECTURE.md).

## Status

Built milestone by milestone (see `ARCHITECTURE.md` §15).

- **M1 — skeleton & models (done):** repo scaffold, pydantic domain models,
  instrument/strategy registry loading + validation, safe condition-DSL
  validator (AST whitelist), SQLite migrations, and the `engine validate` CLI.

Later milestones (ingestion, processing, condition evaluation, scheduler +
Telegram, catalysts/reviews/ledger/digest) are not yet implemented.

## Quick start

Requires Python 3.12 and [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync                       # install dependencies into .venv
uv run ruff check .           # lint
uv run pytest                 # tests (run fully offline)
uv run engine validate        # validate instruments.yaml + strategies/
```

Validate the bundled test fixtures:

```bash
uv run engine validate --instruments fixtures/instruments.yaml \
                       --strategies fixtures/strategies
```

## Layout

`instruments.yaml` and `strategies/` hold user content (the backbone hardcodes no
tickers). `fixtures/` holds test-only instruments/manifests. Runtime data
(Parquet + SQLite) is written under `data/` and is gitignored.
