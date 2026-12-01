"""Export an existing SQLite simulation result without rerunning the backtest."""

import argparse
import json
from pathlib import Path
import sqlite3
from typing import Optional

from backtest.visualization.reports import generate_simulation_html_report


def export_report(database: Path, output: Path, result_id: Optional[str] = None) -> Path:
    """Read the selected result (latest by default) using a read-only connection."""
    database = database.resolve(strict=True)
    if output.resolve() == database:
        raise ValueError("HTML output cannot overwrite the SQLite database")
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as connection:
        if result_id is not None:
            row = connection.execute(
                "SELECT result_json FROM simulation_results WHERE id = ?", (result_id,)
            ).fetchone()
        else:
            row = connection.execute(
                "SELECT result_json FROM simulation_results "
                "ORDER BY completed_at DESC, id DESC LIMIT 1"
            ).fetchone()
    if row is None:
        raise ValueError(
            "result {} not found".format(result_id) if result_id else "database contains no results"
        )
    return generate_simulation_html_report(json.loads(row[0]), output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Existing simulation SQLite database")
    parser.add_argument("--output", type=Path, help="HTML path (default: next to database)")
    parser.add_argument("--result-id", help="Export this result instead of the latest")
    args = parser.parse_args()
    output = args.output or args.database.with_suffix(".html")
    path = export_report(args.database, output, args.result_id)
    print("HTML report: {}".format(path.resolve()))


if __name__ == "__main__":
    main()
