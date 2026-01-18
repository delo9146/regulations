"""
parse_harvest_290.py

Parse Montana FWP harvest estimates PDF tables and export HD 290 rows to JSON.

USAGE:
    python parse_harvest_290.py
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Any, Dict, List, Optional

import pdfplumber


# ------------------------------------------------------------------
# HARD-CODED CONFIG (per your request)
# ------------------------------------------------------------------
PDF_PATH = r"C:\Users\airma\OneDrive\Desktop\Regulations\input\fwpHarvestEstimatesReport (2).pdf"
OUTPUT_DIR = r"C:\Users\airma\OneDrive\Desktop\Regulations\output\hdHarvest"
TARGET_HD = 290
STATE = "MT"


YEAR_RE = re.compile(r"^(19|20)\d{2}$")


def _to_int(s: str) -> Optional[int]:
    s = s.strip().replace(",", "")
    if s in {"", "-", "NA", "N/A"}:
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def _to_float(s: str) -> Optional[float]:
    s = s.strip().replace(",", "")
    if s in {"", "-", "NA", "N/A"}:
        return None
    try:
        return float(s)
    except ValueError:
        return None


@dataclass
class HarvestRow:
    year: int
    hd: int
    deer_species: str
    residency: str
    hunters: Optional[int]
    days: Optional[int]
    days_per_hunter: Optional[float]
    total_harvest: Optional[int]
    bucks: Optional[int]
    does: Optional[int]
    fawns: Optional[int]
    bow: Optional[int]
    rifle: Optional[int]
    lt4_pts: Optional[int]
    gte4_pts: Optional[int]


def parse_line_to_row(line: str) -> Optional[HarvestRow]:
    """
    Expected row structure (whitespace-delimited):
    Year HD Species Residency Hunters Days Days/Hunter Total Bucks Does Fawns Bow Rifle <4pts 4+pts
    """
    line = line.strip()
    if not line:
        return None

    parts = line.split()
    if len(parts) < 8:
        return None

    if not YEAR_RE.match(parts[0]):
        return None

    if not parts[1].isdigit():
        return None

    year = int(parts[0])
    hd = int(parts[1])

    deer_species = parts[2]
    residency = parts[3]

    numeric_tokens = []
    for tok in parts[4:]:
        tok_clean = tok.replace(",", "")
        if re.fullmatch(r"-|NA|N/A|\d+(\.\d+)?", tok_clean):
            numeric_tokens.append(tok_clean)

    if len(numeric_tokens) < 11:
        return None

    numeric_tokens = numeric_tokens[-11:]

    return HarvestRow(
        year=year,
        hd=hd,
        deer_species=deer_species,
        residency=residency,
        hunters=_to_int(numeric_tokens[0]),
        days=_to_int(numeric_tokens[1]),
        days_per_hunter=_to_float(numeric_tokens[2]),
        total_harvest=_to_int(numeric_tokens[3]),
        bucks=_to_int(numeric_tokens[4]),
        does=_to_int(numeric_tokens[5]),
        fawns=_to_int(numeric_tokens[6]),
        bow=_to_int(numeric_tokens[7]),
        rifle=_to_int(numeric_tokens[8]),
        lt4_pts=_to_int(numeric_tokens[9]),
        gte4_pts=_to_int(numeric_tokens[10]),
    )


def extract_rows_from_pdf(pdf_path: str, target_hd: int) -> List[HarvestRow]:
    rows: List[HarvestRow] = []

    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            for line in text.splitlines():
                if f" {target_hd} " not in f" {line} ":
                    continue

                row = parse_line_to_row(line)
                if row and row.hd == target_hd:
                    rows.append(row)

    # De-duplicate rows
    deduped: Dict[str, HarvestRow] = {}
    for r in rows:
        key = f"{r.year}|{r.hd}|{r.deer_species}|{r.residency}"
        deduped[key] = r

    return sorted(deduped.values(), key=lambda r: (r.year, r.deer_species, r.residency))


def main():
    if not os.path.exists(PDF_PATH):
        raise FileNotFoundError(f"PDF not found: {PDF_PATH}")

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    rows = extract_rows_from_pdf(PDF_PATH, TARGET_HD)

    if not rows:
        print(f"[WARN] No harvest rows parsed for HD {TARGET_HD}.")
        print("If this happens, paste a few raw lines from the PDF and we’ll tune the parser.")
        return

    years = sorted({r.year for r in rows})

    payload: Dict[str, Any] = {
        "meta": {
            "state": STATE,
            "hd": TARGET_HD,
            "years": [years[0], years[-1]],
            "source_pdf": os.path.basename(PDF_PATH),
            "created_at": datetime.now().isoformat(timespec="seconds"),
        },
        "rows": [asdict(r) for r in rows],
    }

    out_path = os.path.join(
        OUTPUT_DIR,
        f"harvest_estimates_hd_{TARGET_HD}_{years[0]}_{years[-1]}.json",
    )

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    print(f"[OK] Parsed {len(rows)} rows for HD {TARGET_HD}")
    print(f"[OK] Output written to:")
    print(f"     {out_path}")


if __name__ == "__main__":
    main()
