import json
import re
from pathlib import Path
from typing import Dict, Optional, Tuple

import pdfplumber

# ============================================================
# CONFIG
# ============================================================
PDF_PATH = r"C:\Users\airma\OneDrive\Desktop\Hunting\HuntingRegs\data\input\Montana\2025-deer-elk-antelope-regulations-final-for-web.pdf"
OUTPUT_DIR = r"C:\Users\airma\OneDrive\Desktop\Regulations\output"

# Stop front matter at printed page 45 (HD tables start at printed page 46)
MAX_FRONT_MATTER_PRINTED_PAGE = 45

# How many PDF pages to scan for printed page numbers (increase if needed)
PRINTED_PAGE_MAP_SCAN_FIRST_N_PAGES = 250

# Fallback scan window to find where HD tables begin (if printed mapping fails)
HD_DETECT_SCAN_FIRST_N_PAGES = 250


# ============================================================
# PDF writer import (pypdf preferred, PyPDF2 fallback)
# ============================================================
def get_pdf_writer():
    try:
        from pypdf import PdfReader, PdfWriter  # type: ignore
        return PdfReader, PdfWriter, "pypdf"
    except Exception:
        from PyPDF2 import PdfReader, PdfWriter  # type: ignore
        return PdfReader, PdfWriter, "PyPDF2"


# ============================================================
# Printed page mapping
# ============================================================
def detect_printed_page_number(raw_text: str) -> Optional[int]:
    """
    Detect printed page number by finding a line that is ONLY digits.
    We bias toward footer by checking last lines first.
    """
    if not raw_text:
        return None
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]

    # Footer bias
    for ln in lines[-30:]:
        if re.fullmatch(r"\d{1,3}", ln):
            return int(ln)

    # Also check beginning (some PDFs place it near top)
    for ln in lines[:12]:
        if re.fullmatch(r"\d{1,3}", ln):
            return int(ln)

    return None


def raw_page_text_for_mapping(page) -> str:
    """
    RAW extraction only, for printed-page detection.
    Do not do layout tricks; just try the basic extractors.
    """
    txt = ""
    try:
        txt = page.extract_text() or ""
    except Exception:
        txt = ""
    if not txt:
        try:
            txt = page.extract_text_simple() or ""
        except Exception:
            txt = ""
    return txt or ""


def build_printed_to_pdf_map(pdf: pdfplumber.PDF, scan_first_n_pages: int) -> Tuple[Dict[int, int], Optional[int]]:
    """
    Returns:
      mapping[printed_page] = pdf_page_index (0-based)
      offset_guess = (pdf_page_1based - printed_page) most common
    """
    mapping: Dict[int, int] = {}
    offsets = []

    n = min(scan_first_n_pages, len(pdf.pages))
    for i in range(n):
        raw = raw_page_text_for_mapping(pdf.pages[i])
        printed = detect_printed_page_number(raw)
        if printed is None:
            continue
        if not (0 < printed < 500):
            continue

        mapping[printed] = i
        offsets.append((i + 1) - printed)

    offset_guess = None
    if offsets:
        from collections import Counter
        offset_guess = Counter(offsets).most_common(1)[0][0]

    return mapping, offset_guess


def printed_to_pdf_index(
    printed_page: int,
    mapping: Dict[int, int],
    offset_guess: Optional[int],
    pdf_len: int
) -> Optional[int]:
    if printed_page in mapping:
        return mapping[printed_page]
    if offset_guess is None:
        return None
    pdf_1based = printed_page + offset_guess
    idx = pdf_1based - 1
    if 0 <= idx < pdf_len:
        return idx
    return None


# ============================================================
# Fallback: detect where HD tables start
# ============================================================
HD_HINTS = [
    "hunting district",
    "license or permit type",
    "region",
    "hd ",
]

def looks_like_hd_tables_page(raw_lower: str) -> bool:
    """
    Heuristic: HD tables pages tend to contain multiple of these hints together.
    """
    score = 0
    for h in HD_HINTS:
        if h in raw_lower:
            score += 1
    return score >= 2


def find_hd_tables_start_pdf_index(pdf: pdfplumber.PDF, scan_first_n_pages: int) -> Optional[int]:
    n = min(scan_first_n_pages, len(pdf.pages))
    for i in range(n):
        raw = raw_page_text_for_mapping(pdf.pages[i])
        low = (raw or "").lower()
        if not low:
            continue
        if looks_like_hd_tables_page(low):
            return i
    return None


# ============================================================
# Clip PDF
# ============================================================
def clip_pdf_to_front_matter(pdf_path: Path, output_dir: Path) -> Tuple[Path, dict]:
    output_dir.mkdir(parents=True, exist_ok=True)

    with pdfplumber.open(str(pdf_path)) as pdf:
        mapping, offset_guess = build_printed_to_pdf_map(pdf, PRINTED_PAGE_MAP_SCAN_FIRST_N_PAGES)

        end_idx = printed_to_pdf_index(
            MAX_FRONT_MATTER_PRINTED_PAGE,
            mapping,
            offset_guess,
            len(pdf.pages)
        )

        fallback_used = False
        if end_idx is None:
            hd_start = find_hd_tables_start_pdf_index(pdf, HD_DETECT_SCAN_FIRST_N_PAGES)
            if hd_start is None:
                raise RuntimeError(
                    "Failed to determine front matter end.\n"
                    f"- Could not map printed page {MAX_FRONT_MATTER_PRINTED_PAGE}\n"
                    f"- detected_printed_pages_sample={sorted(mapping.keys())[:25]}...\n"
                    f"- offset_guess={offset_guess}\n"
                    f"- Tried HD fallback scan_first_n_pages={HD_DETECT_SCAN_FIRST_N_PAGES} but did not find tables.\n"
                    "Try increasing PRINTED_PAGE_MAP_SCAN_FIRST_N_PAGES and/or HD_DETECT_SCAN_FIRST_N_PAGES.\n"
                )
            end_idx = max(0, hd_start - 1)
            fallback_used = True

    # Write new PDF using pypdf/PyPDF2
    PdfReader, PdfWriter, libname = get_pdf_writer()
    reader = PdfReader(str(pdf_path))
    writer = PdfWriter()

    if end_idx >= len(reader.pages):
        end_idx = len(reader.pages) - 1

    for i in range(0, end_idx + 1):
        writer.add_page(reader.pages[i])

    out_pdf = output_dir / "front_matter_only.pdf"
    with open(out_pdf, "wb") as f:
        writer.write(f)

    audit = {
        "input_pdf": str(pdf_path),
        "output_pdf": str(out_pdf),
        "pdf_total_pages": len(reader.pages),
        "front_matter_pdf_end_page_1based": end_idx + 1,
        "front_matter_pdf_pages_included_1based": list(range(1, end_idx + 2)),
        "max_front_matter_printed_page_target": MAX_FRONT_MATTER_PRINTED_PAGE,
        "printed_page_map_scan_first_n_pages": PRINTED_PAGE_MAP_SCAN_FIRST_N_PAGES,
        "hd_detect_scan_first_n_pages": HD_DETECT_SCAN_FIRST_N_PAGES,
        "fallback_used_hd_table_detection": fallback_used,
        "writer_library": libname,
        # Helpful diagnostics
        "detected_printed_pages_count": None,
        "detected_printed_pages_sample": None,
        "offset_guess_pdf1based_minus_printed": None,
    }

    # Re-open briefly to store mapping diagnostics (cheap)
    with pdfplumber.open(str(pdf_path)) as pdf:
        mapping, offset_guess = build_printed_to_pdf_map(pdf, PRINTED_PAGE_MAP_SCAN_FIRST_N_PAGES)
        audit["detected_printed_pages_count"] = len(mapping)
        audit["detected_printed_pages_sample"] = sorted(mapping.keys())[:60]
        audit["offset_guess_pdf1based_minus_printed"] = offset_guess

    return out_pdf, audit


def main():
    pdf_path = Path(PDF_PATH)
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")

    out_dir = Path(OUTPUT_DIR) / "front_matter_pdf"
    out_pdf, audit = clip_pdf_to_front_matter(pdf_path, out_dir)

    audit_path = out_dir / "_front_matter_clip_audit.json"
    audit_path.write_text(json.dumps(audit, indent=2), encoding="utf-8")

    print("========================================")
    print("FRONT MATTER PDF CLIP COMPLETE")
    print("========================================")
    print(f"Input:  {pdf_path}")
    print(f"Output: {out_pdf}")
    print(f"Audit:  {audit_path}")
    print(f"Front matter ends at PDF page: {audit['front_matter_pdf_end_page_1based']}")
    if audit["fallback_used_hd_table_detection"]:
        print("NOTE: Used HD tables heuristic fallback (printed-page mapping failed).")
    print("========================================")


if __name__ == "__main__":
    main()
