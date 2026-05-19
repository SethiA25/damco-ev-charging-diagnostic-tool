"""
Convert raw_csv/*.csv to Parquet and register DuckDB views.
Run from repo root: python setup_database.py
"""

import sys

import duckdb
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW_DIR = ROOT / "raw_csv"
PARQUET_DIR = ROOT / "parquet"
DB_PATH = ROOT / "db" / "ev_charging.duckdb"


def sql_path(p: Path) -> str:
    """Path safe for single-quoted DuckDB string literals."""
    return str(p.resolve()).replace("'", "''")


def convert_csvs_to_parquet(con: duckdb.DuckDBPyConnection) -> tuple[Path, Path]:
    """Write Parquet files; return (metadata_parquet, pricing_parquet) paths."""
    bucket_files = sorted(RAW_DIR.glob("buckets_*.csv"))
    for csv_file in bucket_files:
        output_file = PARQUET_DIR / f"{csv_file.stem}.parquet"
        print(f"Converting {csv_file.name}")
        con.execute(
            f"""
            COPY (
                SELECT *
                FROM read_csv_auto('{sql_path(csv_file)}', sample_size=-1)
            )
            TO '{sql_path(output_file)}'
            (FORMAT PARQUET, COMPRESSION ZSTD);
            """
        )

    metadata_csv = RAW_DIR / "afdc_plus_all_latest.csv"
    supplement_csv = RAW_DIR / "metadata_supplement.csv"
    print(f"Converting {metadata_csv.name}")
    meta_out = PARQUET_DIR / "afdc_plus_all_latest.parquet"
    if supplement_csv.exists():
        con.execute(
            f"""
            COPY (
                SELECT * FROM read_csv_auto('{sql_path(metadata_csv)}', sample_size=-1)
                UNION ALL BY NAME
                SELECT * FROM read_csv_auto('{sql_path(supplement_csv)}', sample_size=-1)
            )
            TO '{sql_path(meta_out)}'
            (FORMAT PARQUET, COMPRESSION ZSTD);
            """
        )
    else:
        con.execute(
            f"""
            COPY (
                SELECT *
                FROM read_csv_auto('{sql_path(metadata_csv)}', sample_size=-1)
            )
            TO '{sql_path(meta_out)}'
            (FORMAT PARQUET, COMPRESSION ZSTD);
            """
        )

    pricing_csv = RAW_DIR / "pricing_data.csv"
    print(f"Converting {pricing_csv.name}")
    pricing_out = PARQUET_DIR / "pricing_data.parquet"
    con.execute(
        f"""
        COPY (
            SELECT *
            FROM read_csv_auto('{sql_path(pricing_csv)}', sample_size=-1)
        )
        TO '{sql_path(pricing_out)}'
        (FORMAT PARQUET, COMPRESSION ZSTD);
        """
    )
    return meta_out, pricing_out


def create_views(meta_out: Path, pricing_out: Path) -> None:
    """Persist views on disk; needs exclusive access to DB_PATH."""
    buckets_glob = sql_path(PARQUET_DIR / "buckets_*.parquet")
    try:
        con = duckdb.connect(str(DB_PATH))
    except duckdb.IOException as e:
        print(
            "Could not open the DuckDB file (another process may be using it).\n"
            "Close Jupyter/IDE connections to this DB, or find the process with:\n"
            f"  lsof {DB_PATH}\n"
            "Then stop that process and run again. Parquet files under "
            f"'{PARQUET_DIR}' may already be up to date.",
            file=sys.stderr,
        )
        raise e

    try:
        con.execute(
            f"""
            CREATE OR REPLACE VIEW buckets AS
            SELECT *,
                CASE
                    WHEN open_secs = 0 THEN 0.0
                    WHEN (ccs_successful_count + cha_successful_count + nacs_successful_count) = 0
                         AND (ccs_failed_count + cha_failed_count + nacs_failed_count) > 0 THEN 0.0
                    WHEN (ccs_successful_count + cha_successful_count + nacs_successful_count) = 0
                         AND (detected_downtime_plug1 + detected_downtime_plug2) / NULLIF(open_secs, 1) > 0.1 THEN 0.0
                    WHEN (ccs_successful_count + cha_successful_count + nacs_successful_count) = 0
                         AND (inferred_downtime_plug1 + inferred_downtime_plug2) / NULLIF(open_secs, 1) > 0.1 THEN 0.0
                    ELSE (
                        COALESCE(1.0 - (retry_success_ccs_count + retry_success_cha_count + retry_success_nacs_count)
                               / NULLIF(CAST(ccs_successful_count + cha_successful_count + nacs_successful_count AS DOUBLE), 0), 1.0) * 0.1
                      + COALESCE(CAST(ccs_successful_count + nacs_successful_count AS DOUBLE)
                        / NULLIF(CAST(ccs_successful_count + nacs_successful_count + ccs_failed_count + nacs_failed_count AS DOUBLE), 0), 1.0)
                        * CASE WHEN (cha_successful_count + cha_failed_count) > 0 THEN 0.3 ELSE 0.4 END
                      + COALESCE(CAST(cha_successful_count AS DOUBLE)
                        / NULLIF(CAST(cha_successful_count + cha_failed_count AS DOUBLE), 0), 1.0)
                        * CASE WHEN (cha_successful_count + cha_failed_count) > 0 THEN 0.1 ELSE 0.0 END
                      + (1.0 - CAST(detected_downtime_plug1 AS DOUBLE) / NULLIF(CAST(open_secs AS DOUBLE), 0)) * 0.25
                      + (1.0 - CAST(inferred_downtime_plug1 AS DOUBLE) / NULLIF(CAST(open_secs AS DOUBLE), 0)) * 0.25
                    ) * 100.0
                END AS chx_score
            FROM read_parquet('{buckets_glob}');
            """
        )
        con.execute(
            f"""
            CREATE OR REPLACE VIEW metadata AS
            SELECT *
            FROM read_parquet('{sql_path(meta_out)}');
            """
        )
        con.execute(
            f"""
            CREATE OR REPLACE VIEW pricing AS
            SELECT *
            FROM read_parquet('{sql_path(pricing_out)}');
            """
        )

        ntype_csv = sql_path(RAW_DIR / "network_types.csv")
        con.execute(
            f"""
            CREATE OR REPLACE VIEW network_types AS
            SELECT *
            FROM read_csv_auto('{ntype_csv}', sample_size=-1);
            """
        )

        msa_csv = sql_path(RAW_DIR / "msa.csv")
        con.execute(
            f"""
            CREATE OR REPLACE VIEW msa AS
            SELECT *
            FROM read_csv_auto('{msa_csv}', sample_size=-1);
            """
        )

        amenities_path = RAW_DIR / "amenities.csv"
        if amenities_path.exists():
            con.execute(
                f"""
                CREATE OR REPLACE VIEW amenities AS
                SELECT *
                FROM read_csv_auto('{sql_path(amenities_path)}', sample_size=-1);
                """
            )
    finally:
        con.close()


def main() -> None:
    PARQUET_DIR.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    # CSV → Parquet does not need the on-disk DB; avoids holding its lock for a long time.
    mem = duckdb.connect(":memory:")
    try:
        meta_out, pricing_out = convert_csvs_to_parquet(mem)
    finally:
        mem.close()

    create_views(meta_out, pricing_out)
    print("Database setup complete.")


if __name__ == "__main__":
    main()
