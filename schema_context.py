"""
Build the full context string that gets injected into every LLM prompt.

Two complementary sources:
  1. data_dictionary.md  – what columns MEAN  (business logic, formulas, guardrails)
  2. Live DuckDB DESCRIBE – what columns EXIST (types + sample rows)

Together they prevent the LLM from hallucinating columns or misunderstanding metrics.
"""

import duckdb
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DICT_PATH = ROOT / "data_dictionary.md"
DB_PATH = ROOT / "db" / "ev_charging.duckdb"

VIEWS = ["buckets", "metadata", "pricing", "network_types", "msa", "amenities"]
SAMPLE_ROWS = 3


def _load_data_dictionary() -> str:
    if not DICT_PATH.exists():
        return "(data_dictionary.md not found – using live schema only)"
    return DICT_PATH.read_text(encoding="utf-8")


def _introspect_view(con: duckdb.DuckDBPyConnection, view: str) -> str:
    """Return a compact schema + sample-rows block for one view."""
    cols = con.execute(f"DESCRIBE {view}").fetchall()
    col_lines = [f"  {name} {dtype}" for name, dtype, *_ in cols]

    samples = con.execute(
        f"SELECT * FROM {view} LIMIT {SAMPLE_ROWS}"
    ).fetchdf()
    sample_str = samples.to_string(index=False, max_colwidth=30)

    return (
        f"View: {view} ({len(cols)} columns)\n"
        f"Columns:\n" + "\n".join(col_lines) + "\n\n"
        f"Sample rows:\n{sample_str}"
    )


def _introspect_all() -> str:
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        blocks = []
        for v in VIEWS:
            try:
                blocks.append(_introspect_view(con, v))
            except Exception:
                pass
    finally:
        con.close()
    return "\n\n".join(blocks)


def build_schema_context() -> str:
    """Return the full context string for the LLM system prompt."""
    dictionary = _load_data_dictionary()
    live_schema = _introspect_all()

    return (
        "=== DATA DICTIONARY (column meanings, formulas, join rules, guardrails) ===\n\n"
        f"{dictionary}\n\n"
        "=== LIVE DATABASE SCHEMA (auto-detected from DuckDB) ===\n\n"
        f"{live_schema}"
    )


if __name__ == "__main__":
    ctx = build_schema_context()
    print(f"Context length: {len(ctx):,} characters (~{len(ctx) // 4:,} tokens)")
    print()
    print(ctx[:2000])
    print("... (truncated) ...")
