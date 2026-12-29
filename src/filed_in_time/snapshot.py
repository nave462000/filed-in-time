"""Keep a small copy of who had filed what, every time the IRS updates the e-Postcard file.

The IRS file holds only each group's latest filing, so last month's version can't be recovered
once it's replaced. Without a copy from before a message goes out, there's no way to tell
afterwards whether it helped.
"""

from __future__ import annotations

import csv
import datetime as dt
import gzip
import io
from collections.abc import Iterable
from pathlib import Path

from filed_in_time.irs import Filing


def path_for(published: dt.date, data_dir: Path) -> Path:
    return data_dir / "snapshots" / f"epostcards-{published}.csv.gz"


def save(filings: Iterable[Filing], published: dt.date, data_dir: Path) -> Path:
    """Write the snapshot for one version of the file. The same filings give the same bytes."""
    path = path_for(published, data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    with (
        partial.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed,
        io.TextIOWrapper(compressed, "ascii", newline="") as text,
    ):
        writer = csv.writer(text, lineterminator="\n")
        writer.writerow(("ein", "tax_year", "year_end", "terminated"))
        for filing in filings:
            closed = "T" if filing.terminated else "F"
            writer.writerow((filing.ein, filing.tax_year, filing.year_end, closed))
    partial.rename(path)
    return path
