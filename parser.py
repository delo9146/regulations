import os
import re
import json
import pdfplumber
import pandas as pd
from collections import defaultdict

# --------------------------------------------------------------------------------------
# CONFIG
# --------------------------------------------------------------------------------------
pdfPath = r"C:\Users\airma\OneDrive\Desktop\Hunting\HuntingRegs\data\input\Montana\2025-deer-elk-antelope-regulations-final-for-web.pdf"

PREVIEW_HD_TABLES = 2
PREVIEW_NON_HD_TABLES = 2
PREVIEW_ROWS = 10
TABLE_SETTINGS = None

ROW_EVENT_PREVIEW = 25
NORMALIZED_RECORD_PREVIEW = 15

OUTPUT_DIR = r"C:\Users\airma\OneDrive\Desktop\Regulations\output"  # change if you want
RULES_JSONL_PATH = os.path.join(OUTPUT_DIR, "hd_rules.jsonl")
AUDIT_JSON_PATH = os.path.join(OUTPUT_DIR, "hd_audit.json")

REVIEW_DIR = os.path.join(OUTPUT_DIR, "review")
REVIEW_XLSX_PATH = os.path.join(REVIEW_DIR, "hd_rules_review.xlsx")

CANONICAL_JSONL_PATH = os.path.join(OUTPUT_DIR, "hd_rules_canonical.jsonl")
CANONICAL_REVIEW_XLSX_PATH = os.path.join(REVIEW_DIR, "hd_rules_canonical_review.xlsx")

INCLUDE_RAW_CELLS = True

from mt_regs_parser_lib import (
    _table_to_df,
    _norm_cell,
    _norm_cell_lower,
    is_hd_table,
    print_table_preview,
    classify_hd_table_rows,
    parse_hd_number,
    to_canonical_rules,
)

# --------------------------------------------------------------------------------------
# MAIN
# --------------------------------------------------------------------------------------
def main():
    if not os.path.exists(pdfPath):
        raise FileNotFoundError(
            f"PDF not found at '{pdfPath}'.\n"
            f"Update pdfPath at the top of parser.py."
        )

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    all_tables = []
    hd_tables = []
    non_hd_tables = []
    hd_pages = set()

    with pdfplumber.open(pdfPath) as pdf:
        total_pages = len(pdf.pages)
        print(f"PDF: {pdfPath}")
        print(f"Total pages: {total_pages}")
        print("Scanning ALL pages with page.find_tables() ...\n")

        for page_idx, page in enumerate(pdf.pages):
            page_1based = page_idx + 1
            table_objs = page.find_tables(table_settings=TABLE_SETTINGS) if TABLE_SETTINGS else (page.find_tables() or [])

            if not table_objs:
                continue

            for t_idx, t in enumerate(table_objs):
                bbox = getattr(t, "bbox", None)
                extracted = t.extract()
                df = _table_to_df(extracted)

                rec = {
                    "page_0based": page_idx,
                    "page_1based": page_1based,
                    "table_index": t_idx,
                    "rows": int(df.shape[0]),
                    "cols": int(df.shape[1]),
                    "bbox": bbox,
                    "df": df,
                }
                all_tables.append(rec)

                if is_hd_table(df):
                    hd_tables.append(rec)
                    hd_pages.add(page_1based)
                else:
                    non_hd_tables.append(rec)

    hd_tables.sort(key=lambda x: (x["page_1based"], x["table_index"]))

    print("\n====================")
    print("TABLE AUDIT RESULTS")
    print("====================")
    print(f"Total tables found: {len(all_tables)}")
    print(f"Total tables classified as HD tables: {len(hd_tables)}")

    hd_pages_sorted = sorted(hd_pages)
    print(f"Pages where HD tables occur ({len(hd_pages_sorted)} pages):")
    if hd_pages_sorted:
        ranges = []
        start = prev = hd_pages_sorted[0]
        for p in hd_pages_sorted[1:]:
            if p == prev + 1:
                prev = p
            else:
                ranges.append((start, prev))
                start = prev = p
        ranges.append((start, prev))
        formatted = [f"{a}" if a == b else f"{a}-{b}" for a, b in ranges]
        print("  " + ", ".join(formatted))
    else:
        print("  (none)")

    print("\n====================")
    print("PREVIEWS")
    print("====================")

    print(f"\n--- First {min(PREVIEW_HD_TABLES, len(hd_tables))} HD tables ---")
    for rec in hd_tables[:PREVIEW_HD_TABLES]:
        print_table_preview("HD", rec["page_1based"], rec["table_index"], rec["df"], bbox=rec["bbox"], n_rows=PREVIEW_ROWS)

    print(f"\n--- First {min(PREVIEW_NON_HD_TABLES, len(non_hd_tables))} non-HD tables ---")
    for rec in non_hd_tables[:PREVIEW_NON_HD_TABLES]:
        print_table_preview("NON-HD", rec["page_1based"], rec["table_index"], rec["df"], bbox=rec["bbox"], n_rows=PREVIEW_ROWS)


    print("\n====================")
    print("WRITING OUTPUT FILES")
    print("====================")
    print(f"Rules JSONL: {RULES_JSONL_PATH}")
    print(f"Audit JSON:  {AUDIT_JSON_PATH}")
    print(f"Canonical JSONL: {CANONICAL_JSONL_PATH}")

    # Audit counters
    records_written = 0
    per_page_counts = defaultdict(int)
    per_hd_counts = defaultdict(int)
    per_species_counts = defaultdict(int)
    hd_title_first_seen = {}
    hd_raw_variants = defaultdict(set)

    current_region_global = None

    # Collect rows for Excel review (exclude raw_cells)
    review_rows = []

    # Collect canonical rows for Excel review
    canonical_review_rows = []

    with open(RULES_JSONL_PATH, "w", encoding="utf-8") as f_out, open(CANONICAL_JSONL_PATH, "w", encoding="utf-8") as f_can:
        for tbl in hd_tables:
            page_1based = tbl["page_1based"]
            t_idx = tbl["table_index"]
            bbox = tbl["bbox"]

            events, normalized_records, ending_region = classify_hd_table_rows(
                tbl["df"],
                starting_region=current_region_global
            )
            current_region_global = ending_region

            for rec in normalized_records:
                out_rec = dict(rec)
                out_rec["page_1based"] = page_1based
                out_rec["table_index"] = t_idx
                out_rec["bbox"] = bbox
                out_rec["hd_number"] = parse_hd_number(out_rec.get("hd"))

                f_out.write(json.dumps(out_rec, ensure_ascii=False) + "\n")

                review_rec = {k: v for k, v in out_rec.items() if k != "raw_cells"}
                review_rows.append(review_rec)

                # Write canonical rules (one per populated season cell)
                for can_rec in to_canonical_rules(out_rec):
                    f_can.write(json.dumps(can_rec, ensure_ascii=False) + "\n")
                    canonical_review_rows.append(can_rec)

                records_written += 1
                per_page_counts[page_1based] += 1
                hd_key = out_rec.get("hd_number") or out_rec.get("hd") or "UNKNOWN_HD"
                per_hd_counts[hd_key] += 1
                if out_rec.get("hd"):
                    hd_raw_variants[hd_key].add(out_rec["hd"])
                    if hd_key not in hd_title_first_seen:
                        hd_title_first_seen[hd_key] = out_rec["hd"]
                if out_rec.get("species"):
                    per_species_counts[out_rec["species"]] += 1

    audit = {
        "pdfPath": pdfPath,
        "total_pages": total_pages,
        "total_tables_found": len(all_tables),
        "total_hd_tables": len(hd_tables),
        "total_rule_records_written": records_written,
        "hd_pages_sorted": hd_pages_sorted,
        "records_per_page": dict(sorted(per_page_counts.items(), key=lambda x: x[0])),
        "records_per_species": dict(sorted(per_species_counts.items(), key=lambda x: x[0])),
        "hd_title_first_seen": dict(sorted(hd_title_first_seen.items(), key=lambda x: x[0])),
        "hd_raw_variants": {k: sorted(list(v)) for k, v in sorted(hd_raw_variants.items(), key=lambda x: x[0])},
        # This can be large; but it's very useful for checking if any HD is missing.
        "records_per_hd": dict(sorted(per_hd_counts.items(), key=lambda x: (int(re.search(r"\d+", x[0]).group()) if re.search(r"\d+", x[0]) else 9999, x[0]))),
    }

    with open(AUDIT_JSON_PATH, "w", encoding="utf-8") as f_audit:
        json.dump(audit, f_audit, indent=2, ensure_ascii=False)

    # --------------------------------------------------------------------------
    # REVIEW WORKFLOW: write an Excel file for easy human QA
    # --------------------------------------------------------------------------
    os.makedirs(REVIEW_DIR, exist_ok=True)

    if review_rows:
        df_review = pd.DataFrame(review_rows)

        preferred_cols = [
            "hd_number",
            "hd",
            "region",
            "species",
            "license",
            "opportunity",
            "archery_only",
            "general_season",
            "muzzleloader",
            "late_season",
            "early_season",
            "apply_by",
            "quota",
            "quota_range",
            "details",
            "page_1based",
            "table_index",
            "source_row_index",
            "bbox",
        ]
        ordered = [c for c in preferred_cols if c in df_review.columns] + [c for c in df_review.columns if c not in preferred_cols]
        df_review = df_review[ordered]
        df_review.to_excel(REVIEW_XLSX_PATH, index=False)
    else:
        pd.DataFrame(columns=[
            "hd_number","hd","region","species","license","opportunity","archery_only","general_season",
            "muzzleloader","late_season","early_season","apply_by","quota","quota_range","details",
            "page_1based","table_index","source_row_index","bbox"
        ]).to_excel(REVIEW_XLSX_PATH, index=False)

    print(f"Review Excel: {REVIEW_XLSX_PATH}\n")

    if canonical_review_rows:
        df_can = pd.DataFrame(canonical_review_rows)
        preferred_cols_can = [
            "hd_number","hd","region","species","license","opportunity",
            "season_type","season_dates_text","conditions","details",
            "apply_by","quota","quota_range",
            "page_1based","table_index","source_row_index","bbox",
        ]
        ordered_can = [c for c in preferred_cols_can if c in df_can.columns] + [c for c in df_can.columns if c not in preferred_cols_can]
        df_can = df_can[ordered_can]
        df_can.to_excel(CANONICAL_REVIEW_XLSX_PATH, index=False)
    else:
        pd.DataFrame(columns=[
            "hd_number","hd","region","species","license","opportunity",
            "season_type","season_dates_text","conditions","details",
            "apply_by","quota","quota_range",
            "page_1based","table_index","source_row_index","bbox",
        ]).to_excel(CANONICAL_REVIEW_XLSX_PATH, index=False)

    print(f"Canonical Review Excel: {CANONICAL_REVIEW_XLSX_PATH}\n")

    print(f"\nDone. Wrote {records_written} rule records to JSONL.")
    print("Tip: Open hd_audit.json and search for a specific HD number to verify it appears.")


if __name__ == "__main__":
    main()
