import os
import re
import json
import pdfplumber
import pandas as pd
from collections import defaultdict

# --------------------------------------------------------------------------------------
# HELPERS
# --------------------------------------------------------------------------------------
def _table_to_df(table_data):
    if not table_data:
        return pd.DataFrame()
    return pd.DataFrame(table_data)

def _norm_cell(x):
    if x is None:
        return ""
    return re.sub(r"\s+", " ", str(x)).strip()

def _norm_cell_lower(x):
    return _norm_cell(x).lower()

def is_hd_table(df: pd.DataFrame) -> bool:
    if df is None or df.empty:
        return False
    if df.shape[1] < 10:
        return False
    head_rows = min(3, df.shape[0])
    header_text = " | ".join(
        _norm_cell_lower(df.iat[r, c]) for r in range(head_rows) for c in range(df.shape[1])
    )
    must_have = ("license" in header_text) and ("opportunity" in header_text)
    if not must_have:
        return False
    confidence_terms = ["quota range", "opportunity specific", "archery", "muzzleloader", "season dates"]
    confidence_hits = sum(1 for t in confidence_terms if t in header_text)
    return confidence_hits >= 1

def print_table_preview(tag: str, page_1based: int, t_idx: int, df: pd.DataFrame, bbox=None, n_rows: int = 10):
    print(f"\n[{tag}] page={page_1based} table={t_idx} shape=({df.shape[0]}x{df.shape[1]}) bbox={bbox}")
    if df.empty:
        print("(empty table)")
        return
    print(df.head(n_rows).to_string(index=False, header=False))


# --------------------------------------------------------------------------------------
# Row typing + normalization for HD tables
# --------------------------------------------------------------------------------------
ROW_TYPES = {
    "TABLE_HEADER": "TABLE_HEADER",
    "REGION_HEADER": "REGION_HEADER",
    "HD_HEADER": "HD_HEADER",
    "SPECIES_HEADER": "SPECIES_HEADER",
    "LICENSE_DATA": "LICENSE_DATA",
    "LICENSE_CONT": "LICENSE_CONT",
    "SEPARATOR": "SEPARATOR",
    "UNKNOWN": "UNKNOWN",
}

SPECIES_SET = {"deer", "elk", "antelope"}
HD_RE = re.compile(r"\bHD\s*\d{1,3}\b", re.IGNORECASE)
REGION_RE = re.compile(r"^\s*Region\s+[1-7]\s*$", re.IGNORECASE)


def parse_hd_number(hd_text: str | None) -> str | None:
    """Extract canonical HD number from the HD header text (e.g., 'HD 217').

    This intentionally ignores '- Continued' and any trailing notes/titles so that
    audit aggregation is stable even when an HD's table spans multiple pages.
    """
    if not hd_text:
        return None
    m = re.search(r"\bHD\s*(\d{1,3})\b", str(hd_text), flags=re.IGNORECASE)
    if not m:
        return None
    return f"HD {int(m.group(1))}"

def _row_text(row):
    return " | ".join(_norm_cell(x) for x in row if _norm_cell(x))

def classify_hd_table_rows(df: pd.DataFrame, starting_region: str | None = None, include_raw_cells: bool = True):

    """
    Returns:
      events: list[dict] row events
      normalized_records: list[dict] normalized rule rows
      ending_region: str|None to carry forward across tables/pages
    """
    events = []
    normalized_records = []

    current_region = starting_region
    current_hd = None
    current_species = None
    current_license = None
    current_record_idx = None

    if df is None or df.empty:
        return events, normalized_records, current_region

    ncols = df.shape[1]

    # Detect header row
    header_row_idx = None
    for r in range(min(5, df.shape[0])):
        row_lower = " | ".join(_norm_cell_lower(df.iat[r, c]) for c in range(ncols))
        if ("license" in row_lower) and ("opportunity" in row_lower):
            header_row_idx = r
            break

    for r in range(df.shape[0]):
        row = [df.iat[r, c] for c in range(ncols)]
        c0 = _norm_cell(row[0]) if ncols > 0 else ""
        c1 = _norm_cell(row[1]) if ncols > 1 else ""
        row_join = _row_text(row)

        if header_row_idx is not None and r == header_row_idx:
            events.append({"row_index": r, "type": ROW_TYPES["TABLE_HEADER"], "text": row_join, "cells": row})
            continue

        if c0 and REGION_RE.match(c0):
            current_region = c0
            current_license = None
            current_species = None
            current_record_idx = None
            events.append({"row_index": r, "type": ROW_TYPES["REGION_HEADER"], "region": current_region, "text": row_join, "cells": row})
            continue

        if c0 and HD_RE.search(c0):
            current_hd = c0
            current_license = None
            current_species = None
            current_record_idx = None
            events.append({"row_index": r, "type": ROW_TYPES["HD_HEADER"], "region": current_region, "hd": current_hd, "text": row_join, "cells": row})
            continue

        if c0 and c0.strip().lower() in SPECIES_SET and (not c1):
            current_species = c0.strip()
            current_license = None
            current_record_idx = None
            events.append({"row_index": r, "type": ROW_TYPES["SPECIES_HEADER"], "region": current_region, "hd": current_hd, "species": current_species, "text": row_join, "cells": row})
            continue

        nonempty_cells = sum(1 for x in row if _norm_cell(x))
        if nonempty_cells == 0:
            events.append({"row_index": r, "type": ROW_TYPES["SEPARATOR"], "region": current_region, "hd": current_hd, "species": current_species, "text": "", "cells": row})
            continue

        # Core rule row: any row with an opportunity in col 1
        has_opportunity = bool(c1)
        license_cell = c0

        if has_opportunity:
            if license_cell:
                current_license = license_cell  

            rec = {
                "region": current_region,
                "hd": current_hd,
                "species": current_species,
                "license": current_license,
                "opportunity": c1,
                "apply_by": _norm_cell(row[2]) if ncols > 2 else None,
                "quota": _norm_cell(row[3]) if ncols > 3 else None,
                "quota_range": _norm_cell(row[4]) if ncols > 4 else None,
                "early_season": _norm_cell(row[5]) if ncols > 5 else None,
                "archery_only": _norm_cell(row[6]) if ncols > 6 else None,
                "general_season": _norm_cell(row[7]) if ncols > 7 else None,
                "muzzleloader": _norm_cell(row[8]) if ncols > 8 else None,
                "late_season": _norm_cell(row[9]) if ncols > 9 else None,
                "details": _norm_cell(row[10]) if ncols > 10 else None,
                "source_row_index": r,
            }
            if include_raw_cells:
                rec["raw_cells"] = row

            normalized_records.append(rec)
            current_record_idx = len(normalized_records) - 1

            events.append({
                "row_index": r,
                "type": ROW_TYPES["LICENSE_DATA"],
                "region": current_region,
                "hd": current_hd,
                "species": current_species,
                "license_effective": current_license,
                "license_cell": license_cell,
                "opportunity": c1,
                "text": row_join,
                "cells": row,
            })
            continue

        # Rare continuation line: append details to the previous record
        details_text = _norm_cell(row[10]) if ncols > 10 else ""

        def _season_cells_populated_for_continuation(_row) -> bool:
            """Detect if a continuation row actually contains season dates.

            We intentionally keep this logic local so we don't depend on canonical-stage globals.
            """
            dash_re = re.compile(r"^[-–—]+$")
            season_idxs = [5, 6, 7, 8, 9]
            for idx in season_idxs:
                if idx >= ncols:
                    continue
                v = _norm_cell(_row[idx])
                if not v:
                    continue
                if dash_re.match(v):
                    continue
                if v.lower() in {"na", "n/a", "none", "no season"}:
                    continue
                return True
            return False

        if current_record_idx is not None:
            prev = normalized_records[current_record_idx]

            # Edge-case: a continuation row that actually encodes additional season dates (often late season)
            # for the same license/opportunity.
            if _season_cells_populated_for_continuation(row):
                derived = {
                    "region": prev.get("region"),
                    "hd": prev.get("hd"),
                    "species": prev.get("species"),
                    "license": prev.get("license"),
                    "opportunity": prev.get("opportunity"),
                    # Inherit admin fields unless explicitly present on the continuation line
                    "apply_by": _norm_cell(row[2]) if (ncols > 2 and _norm_cell(row[2])) else prev.get("apply_by"),
                    "quota": _norm_cell(row[3]) if (ncols > 3 and _norm_cell(row[3])) else prev.get("quota"),
                    "quota_range": _norm_cell(row[4]) if (ncols > 4 and _norm_cell(row[4])) else prev.get("quota_range"),
                    # Season columns: take from this physical row (so late season isn't lost)
                    "early_season": _norm_cell(row[5]) if ncols > 5 else None,
                    "archery_only": _norm_cell(row[6]) if ncols > 6 else None,
                    "general_season": _norm_cell(row[7]) if ncols > 7 else None,
                    "muzzleloader": _norm_cell(row[8]) if ncols > 8 else None,
                    "late_season": _norm_cell(row[9]) if ncols > 9 else None,
                    # Details: keep continuation details separate (often season-specific)
                    "details": details_text if details_text else None,
                    "source_row_index": r,
                }
                if include_raw_cells:
                    derived["raw_cells"] = row

                normalized_records.append(derived)
                current_record_idx = len(normalized_records) - 1

                events.append({
                    "row_index": r,
                    "type": ROW_TYPES["LICENSE_CONT"],
                    "region": current_region,
                    "hd": current_hd,
                    "species": current_species,
                    "license_effective": current_license,
                    "text": row_join,
                    "cells": row,
                    "continuation_mode": "season_split_new_record",
                })
                continue

            # Default continuation behavior: details-only lines append to the previous record
            if details_text:
                prev_details = prev.get("details") or ""
                prev["details"] = (prev_details + "\n" + details_text).strip() if prev_details else details_text

                events.append({
                    "row_index": r,
                    "type": ROW_TYPES["LICENSE_CONT"],
                    "region": current_region,
                    "hd": current_hd,
                    "species": current_species,
                    "license_effective": current_license,
                    "text": row_join,
                    "cells": row,
                    "continuation_mode": "details_append",
                })
                continue

        events.append({
            "row_index": r,
            "type": ROW_TYPES["UNKNOWN"],
            "region": current_region,
            "hd": current_hd,
            "species": current_species,
            "text": row_join,
            "cells": row,
        })

    return events, normalized_records, current_region




# --------------------------------------------------------------------------------------
# Canonical rule shaping
# --------------------------------------------------------------------------------------

SEASON_FIELDS = [
    ("early_season", "early"),
    ("archery_only", "archery"),
    ("general_season", "general"),
    ("muzzleloader", "muzzleloader"),
    ("late_season", "late"),
]

_DASH_RE = re.compile(r"^[-–—]+$")

def _is_populated_season(val: str | None) -> bool:
    v = _norm_cell(val)
    if not v:
        return False
    if _DASH_RE.match(v):
        return False
    if v.lower() in {"na", "n/a", "none", "no season"}:
        return False
    return True

def extract_conditions(details_text: str | None) -> list[dict]:
    """Extract structured conditions from the free-text details column.

    Conservative: only extracts patterns we are confident about.
    The original details text should always be preserved in records.
    """
    text = _norm_cell(details_text)
    if not text:
        return []

    t = text.lower()
    conditions: list[dict] = []

    # Permit / authorization codes (start with PTHFV)
    if "pthfv" in t:
        conditions.append({"type": "permit", "code": "PTHFV"})

    # Youth age ranges
    m = re.search(r"\byouth\s+ages?\s*(\d{1,2})\s*[-–]\s*(\d{1,2})\b", t)
    if m:
        conditions.append({
            "type": "hunter_eligibility",
            "subtype": "youth",
            "min_age": int(m.group(1)),
            "max_age": int(m.group(2)),
        })

    # Private land restrictions
    if "private land" in t:
        conditions.append({"type": "land", "access": "private_only"})

    # Watershed mentions
    m = re.search(r"\bwithin\s+the\s+([a-z\s]+?)\s+watershed\b", t)
    if m:
        conditions.append({
            "type": "area_restriction",
            "subtype": "watershed",
            "name": _norm_cell(m.group(1)) + " Watershed",
        })

    # WMA closures if they appear in details
    m = re.search(r"\b([a-z][a-z\s]+?)\s+wma\s+closed\s+([a-z]{3})\s*(\d{1,2})\s*[-–]\s*([a-z]{3})\s*(\d{1,2})\b", t, flags=re.IGNORECASE)
    if m:
        conditions.append({
            "type": "area_restriction",
            "subtype": "closure",
            "area": _norm_cell(m.group(1)) + " WMA",
            "start_text": f"{m.group(2).title()} {m.group(3)}",
            "end_text": f"{m.group(4).title()} {m.group(5)}",
        })

    return conditions

def to_canonical_rules(row_rec: dict) -> list[dict]:
    """Explode a table-shaped rule row into canonical rules.

    Canonical unit = one populated season cell per opportunity row.
    """
    canonical: list[dict] = []
    for field, season_type in SEASON_FIELDS:
        season_val = row_rec.get(field)
        if not _is_populated_season(season_val):
            continue

        c = {
            "hd_number": row_rec.get("hd_number") or parse_hd_number(row_rec.get("hd")),
            "hd": row_rec.get("hd"),
            "region": row_rec.get("region"),
            "species": row_rec.get("species"),
            "license": row_rec.get("license"),
            "opportunity": row_rec.get("opportunity"),
            "season_type": season_type,
            "season_dates_text": _norm_cell(season_val),
            "apply_by": row_rec.get("apply_by"),
            "quota": row_rec.get("quota"),
            "quota_range": row_rec.get("quota_range"),
            "conditions": extract_conditions(row_rec.get("details")),
            "details": row_rec.get("details"),
        }

        for k in ("page_1based", "table_index", "source_row_index", "bbox"):
            if k in row_rec:
                c[k] = row_rec.get(k)

        canonical.append(c)

    return canonical


def print_row_classifier_preview(events, normalized_records):
    print("\n====================")
    print("ROW CLASSIFIER PREVIEW")
    print("====================")

    print(f"\n--- First {min(ROW_EVENT_PREVIEW, len(events))} row events ---")
    for e in events[:ROW_EVENT_PREVIEW]:
        meta = [f"r={e.get('row_index')}", f"type={e.get('type')}"]
        if e.get("region"): meta.append(f"region={e.get('region')}")
        if e.get("hd"): meta.append(f"hd={str(e.get('hd'))[:28]}{'...' if len(str(e.get('hd')))>28 else ''}")
        if e.get("species"): meta.append(f"species={e.get('species')}")
        if e.get("license_effective"): meta.append(f"license={e.get('license_effective')}")
        if e.get("opportunity"): meta.append(f"opp={e.get('opportunity')}")
        print("  " + " | ".join(meta))

    print(f"\n--- First {min(NORMALIZED_RECORD_PREVIEW, len(normalized_records))} normalized license records ---")
    for rec in normalized_records[:NORMALIZED_RECORD_PREVIEW]:
        print(
            f"  ({rec.get('region')}) ({rec.get('hd')}) [{rec.get('species')}] "
            f"license='{rec.get('license')}' opp='{rec.get('opportunity')}' "
            f"archery='{rec.get('archery_only')}' general='{rec.get('general_season')}' "
            f"muzz='{rec.get('muzzleloader')}' late='{rec.get('late_season')}'"
        )
        if rec.get("details"):
            d = rec["details"].replace("\n", " ")
            print(f"    details: {d[:140]}{'...' if len(d)>140 else ''}")
