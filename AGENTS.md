# AGENTS.md

/ Strategy Engine — a single-user, single-box multi-asset decision engine.
The authoritative build spec and decision record is `ARCHITECTURE.md`; build
milestone by milestone (§15) and keep §1's principles intact. As of now only
**M1 (skeleton & models)** is implemented.

## Cursor Cloud specific instructions

### Toolchain / running things
- Python 3.12 project managed with `uv`. Dependencies are declared in
  `pyproject.toml`; `uv sync` installs them into `.venv` and installs the
  `engine` package (editable). The update script runs `uv sync` on startup.
- `uv` lives at `~/.local/bin/uv` (added to `PATH` via `~/.bashrc`). If a shell
  can't find `uv`, run `export PATH="$HOME/.local/bin:$PATH"`.
- Standard commands (don't duplicate elsewhere — see `pyproject.toml`
  `[project.scripts]` and `[dependency-groups]`):
  - Lint: `uv run ruff check .` and `uv run ruff format --check .`
  - Tests: `uv run pytest`
  - CLI: `uv run engine validate` (full CLI surface is `ARCHITECTURE.md` §11;
    most subcommands land in later milestones).

### Non-obvious gotchas
- Tests must run fully offline — no network in `pytest`. All source adapters
  (later milestones) are mocked with `fixtures/` CSVs.
- This ruff version formats Python code fences *inside Markdown*. Markdown is
  excluded via `tool.ruff.extend-exclude = ["*.md"]` so `ARCHITECTURE.md` (a
  verbatim spec) is not reformatted — keep that exclude in place.
- The Typer app keeps an explicit `@app.callback()` so single-command builds
  still expose `engine <subcommand>` (needed as more commands are added).
- SQLite migrations are ordered `.sql` files in `src/engine/store/migrations/`,
  auto-applied and tracked in `schema_migrations`; `db.connect`/`init_db` are
  idempotent. Runtime data under `data/` is gitignored.
- Safety invariants are enforced by tests (`tests/test_security_invariants.py`):
  no `eval`/`exec`/`compile`-and-run anywhere, and no UPDATE/DELETE against the
  append-only `ledger`/`alerts` payloads. The condition DSL is validated by an
  AST whitelist (`src/engine/conditions/dsl.py`), never `eval`.
- `.env` (Telegram creds, see `.env.example`) is only needed by the later
  notification milestone; M1 validation does not require it.
