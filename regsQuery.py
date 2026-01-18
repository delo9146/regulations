# regsQuery.py
from __future__ import annotations


# Keys we never want to send to the LLM (noise / UI-only)
DEFAULT_STRIP_FIELDS = {"page_1based", "table_index", "source_row_index", "bbox"}

def strip_fields(obj, fields=DEFAULT_STRIP_FIELDS):
    """Recursively remove dict keys listed in `fields` from nested dict/list structures."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return {k: strip_fields(v, fields) for k, v in obj.items() if k not in fields}
    if isinstance(obj, list):
        return [strip_fields(v, fields) for v in obj]
    return obj

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# Your canonical HD JSONs live here:
# C:\Users\airma\OneDrive\Desktop\Regulations\output\HD
HD_RULES_DIR = Path("output") / "HD"


def _hd_filepath(hd_number: int | str) -> Path:
    hd = str(hd_number).strip()
    return HD_RULES_DIR / f"HD_{hd}.json"


def load_hd_rows_local(hd_number: int | str) -> List[Dict[str, Any]]:
    """
    Load the raw canonical rows from your locally saved HD JSON.
    This is deterministic and does NOT require the vector store.
    """
    fp = _hd_filepath(hd_number)
    if not fp.exists():
        raise FileNotFoundError(f"HD rules file not found: {fp}")

    data = json.loads(fp.read_text(encoding="utf-8"))

    # Accept either a list-of-rows or a wrapper dict with 'rows'/'data'
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        if isinstance(data.get("rows"), list):
            rows = data["rows"]
        elif isinstance(data.get("data"), list):
            rows = data["data"]
        else:
            # As a last resort, find the first list value that looks like rows
            candidate = None
            for v in data.values():
                if isinstance(v, list) and v and isinstance(v[0], dict):
                    candidate = v
                    break
            if candidate is None:
                raise ValueError("HD JSON format not recognized (expected list or dict with list rows).")
            rows = candidate
    else:
        raise ValueError("HD JSON format not recognized (expected list or dict).")

    # Basic sanity: rows should be list[dict]
    rows = [r for r in rows if isinstance(r, dict)]
    return rows


def filter_rows_by_species(rows: List[Dict[str, Any]], species: Optional[str]) -> List[Dict[str, Any]]:
    if not species:
        return rows
    s = species.strip().lower()
    return [r for r in rows if str(r.get("species", "")).strip().lower() == s]


def _season_key(r: Dict[str, Any]) -> Tuple[str, str, str, str]:
    # Normalize key fields so "unique seasons" is deterministic
    season_type = str(r.get("season_type", "")).strip().lower()
    dates = str(r.get("season_dates_text", "")).strip()
    license_ = str(r.get("license", "")).strip()
    opp = str(r.get("opportunity", "")).strip()
    return (season_type, dates, license_, opp)


def extract_unique_licenses(hd_rows: List[Dict[str, Any]]) -> List[str]:
    seen = set()
    out: List[str] = []
    for r in hd_rows:
        lic = str(r.get("license", "")).strip()
        if not lic:
            continue
        if lic not in seen:
            seen.add(lic)
            out.append(lic)
    return out


def extract_unique_seasons(hd_rows: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """
    Deterministic unique seasons list:
      - one entry per (season_type, season_dates_text, license, opportunity)
    """
    seen = set()
    out: List[Dict[str, str]] = []

    for r in hd_rows:
        season_type = str(r.get("season_type", "")).strip()
        dates = str(r.get("season_dates_text", "")).strip()
        license_ = str(r.get("license", "")).strip()
        opp = str(r.get("opportunity", "")).strip()

        if not (season_type and dates and license_ and opp):
            continue

        k = _season_key(r)
        if k in seen:
            continue
        seen.add(k)

        out.append(
            {
                "season_type": season_type,
                "season_dates_text": dates,
                "license": license_,
                "opportunity": opp,
            }
        )

    return out


def extract_unit_notes(hd_rows: List[Dict[str, Any]]) -> List[str]:
    """
    Pull unique non-empty 'details' strings (unit notes) deterministically.
    """
    seen = set()
    out: List[str] = []

    for r in hd_rows:
        details = str(r.get("details", "")).strip()
        if not details:
            continue
        if details not in seen:
            seen.add(details)
            out.append(details)

    return out


# -----------------------------------------------------------------------------
# Compatibility alias
# -----------------------------------------------------------------------------
# A previous iteration referred to this function as "extract_unique_unit_notes".
# Keep an alias so callers don't crash.

def extract_unique_unit_notes(hd_rows: List[Dict[str, Any]]) -> List[str]:
    return extract_unit_notes(hd_rows)


def build_debug_payload(hd_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    What you display in Streamlit for auditing/trust.
    Includes raw_rows.
    """
    return {
        "hd_rules": {
            "licenses": extract_unique_licenses(hd_rows),
            "seasons": extract_unique_seasons(hd_rows),
            "unit_notes": extract_unit_notes(hd_rows),
            "raw_rows": hd_rows,
        }
    }


def build_llm_payload(rows, species=None, *, include_raw_rows=True, strip_noise_fields=True):
    """
    Build the payload we send to the LLM.

    Goals:
      - Deterministic, HD-scoped content (no retrieval / guessing).
      - Include *all* meaningful rule information for the chosen species.
      - Remove UI-only/noise keys (page_1based/table_index/source_row_index/bbox) before sending.

    Parameters
    ----------
    rows : list[dict]
        Parsed rule rows for a single HD (already filtered by HD upstream).
    species : str | None
        If provided, filter rows to this species before building payload.
    include_raw_rows : bool
        Whether to include hd_rules.raw_rows (recommended for full "present everything" mode).
    strip_noise_fields : bool
        If True, remove DEFAULT_STRIP_FIELDS recursively from raw_rows.
    """
    filtered = filter_rows_by_species(rows, species) if species else list(rows)

    licenses = extract_unique_licenses(filtered)
    seasons = extract_unique_seasons(filtered)
    unit_notes = extract_unique_unit_notes(filtered)

    payload = {
        "hd_rules": {
            "licenses": licenses,
            "seasons": seasons,
            "unit_notes": unit_notes,
        }
    }

    if include_raw_rows:
        rr = filtered
        if strip_noise_fields:
            rr = strip_fields(rr)
        payload["hd_rules"]["raw_rows"] = rr

    return payload
