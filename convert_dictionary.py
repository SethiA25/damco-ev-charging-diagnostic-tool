"""
One-time script: convert the three Word data-dictionary .docx files
into a single data_dictionary.md that schema_context.py loads at runtime.

Usage:  python convert_dictionary.py
"""

from pathlib import Path
from docx import Document

ROOT = Path(__file__).resolve().parent

DOCX_FILES = [
    ROOT / "ev_buckets_table_sql_agent_dictionary.docx",
    ROOT / "ev_metadata_table_sql_agent_dictionary.docx",
    ROOT / "ev_pricing_table_sql_agent_dictionary.docx",
]

OUTPUT = ROOT / "data_dictionary.md"


def _table_to_markdown(table) -> str:
    rows = []
    for row in table.rows:
        cells = [c.text.strip().replace("|", "/") for c in row.cells]
        rows.append("| " + " | ".join(cells) + " |")
    if len(rows) < 2:
        return "\n".join(rows)
    header = rows[0]
    separator = "| " + " | ".join("---" for _ in table.columns) + " |"
    return "\n".join([header, separator] + rows[1:])


def convert_docx(path: Path) -> str:
    doc = Document(str(path))
    sections: list[str] = []

    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        if para.style.name.startswith("Heading"):
            level = para.style.name[-1] if para.style.name[-1].isdigit() else "2"
            sections.append(f"{'#' * int(level)} {text}")
        else:
            sections.append(text)

    for i, table in enumerate(doc.tables):
        sections.append("")
        sections.append(_table_to_markdown(table))

    return "\n\n".join(sections)


def main() -> None:
    parts: list[str] = []
    parts.append("# EV Charging Data Dictionary")
    parts.append(
        "This document is injected into every LLM prompt so the SQL agent "
        "understands column meanings, metric formulas, join rules, and guardrails."
    )
    parts.append("---")

    for docx_path in DOCX_FILES:
        if not docx_path.exists():
            print(f"WARNING: {docx_path.name} not found, skipping")
            continue
        print(f"Converting {docx_path.name}")
        parts.append(convert_docx(docx_path))
        parts.append("---")

    OUTPUT.write_text("\n\n".join(parts), encoding="utf-8")
    print(f"Wrote {OUTPUT} ({OUTPUT.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
