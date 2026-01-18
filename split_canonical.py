import os
import json
from collections import defaultdict

# -------------------------------------------------------------------
# CONFIG – update paths if needed
# -------------------------------------------------------------------
OUTPUT_DIR = r"C:\Users\airma\OneDrive\Desktop\Regulations\output"
CANONICAL_JSONL_PATH = os.path.join(OUTPUT_DIR, "hd_rules_canonical.jsonl")

HD_OUTPUT_DIR = os.path.join(OUTPUT_DIR, "HD")


# -------------------------------------------------------------------
# MAIN
# -------------------------------------------------------------------
def main():
    if not os.path.exists(CANONICAL_JSONL_PATH):
        raise FileNotFoundError(f"Canonical JSONL not found: {CANONICAL_JSONL_PATH}")

    os.makedirs(HD_OUTPUT_DIR, exist_ok=True)

    records_by_hd: dict[str, list[dict]] = defaultdict(list)

    # ----------------------------------------------------------------
    # Load canonical rules and group by HD
    # ----------------------------------------------------------------
    with open(CANONICAL_JSONL_PATH, "r", encoding="utf-8") as f:
        for line_num, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue

            try:
                rec = json.loads(line)
            except json.JSONDecodeError as e:
                raise ValueError(f"Invalid JSON on line {line_num}") from e

            hd_number = rec.get("hd_number")
            if not hd_number:
                continue

            records_by_hd[hd_number].append(rec)

    if not records_by_hd:
        print("No HD records found. Nothing to write.")
        return

    # ----------------------------------------------------------------
    # Write one TRUE JSON file (array) per HD
    # ----------------------------------------------------------------
    written_files = 0
    total_records = 0

    for hd_number, records in sorted(
        records_by_hd.items(),
        key=lambda x: int(x[0].replace("HD ", "")) if x[0].startswith("HD ") else x[0]
    ):
        safe_hd = hd_number.replace(" ", "_")  # "HD 170" -> "HD_170"
        out_path = os.path.join(HD_OUTPUT_DIR, f"{safe_hd}.json")

        with open(out_path, "w", encoding="utf-8") as f_out:
            json.dump(records, f_out, ensure_ascii=False, indent=2)

        written_files += 1
        total_records += len(records)

    # ----------------------------------------------------------------
    # Summary
    # ----------------------------------------------------------------
    print("========================================")
    print("HD CANONICAL SPLIT COMPLETE")
    print("========================================")
    print(f"Input file: {CANONICAL_JSONL_PATH}")
    print(f"Output dir: {HD_OUTPUT_DIR}")
    print(f"HD files written: {written_files}")
    print(f"Total canonical records written: {total_records}")
    print("========================================")


if __name__ == "__main__":
    main()
