"""Build a standalone viewer from an existing explicit-memory report."""

import argparse
import base64
import csv
import gzip
from itertools import islice
import json
from pathlib import Path


def trace_view(out, rows, totals):
    """Embed actual event records per stage. The browser only inflates the selected stage."""
    pages = []
    start = 0
    with (out / "events.csv").open("rb") as f:
        next(f)
        for row in rows:
            block = b"".join(islice(f, int(row["events"])))
            payload = base64.b64encode(gzip.compress(block, compresslevel=1, mtime=0)).decode()
            pages.append(dict(row, start=start, data=payload if block else ""))
            start += int(row["blocks"])
    template = (Path(__file__).parent / "trace.html").read_text()
    (out / "trace.html").write_text(
        template.replace("/*STAGES*/", json.dumps(pages)).replace("/*TOTALS*/", json.dumps(totals))
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory", type=Path, help="result directory with events.csv and stages.csv"
    )
    out = parser.parse_args().directory
    if not (out / "events.csv").exists():
        parser.error("events.csv missing, run with --trace")
    with (out / "stages.csv").open() as f:
        rows = list(r for r in csv.DictReader(f) if r["ntt"] == "0")
    trace_view(out, rows, json.loads((out / "summary.json").read_text()))
    print(out / "trace.html")
