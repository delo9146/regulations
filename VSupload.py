from dotenv import load_dotenv
import os
import re
from pathlib import Path
from typing import Dict, Any, List, Tuple, Optional

from openai import OpenAI

# ----------------------------
# USER CONFIG
# ----------------------------
load_dotenv()  
VECTOR_STORE_ID = "vs_695c19318ca48191b6141137bc75f0b7"

# Your HD JSON folder (same as before)
HD_DIR = Path(r"C:\Users\airma\OneDrive\Desktop\Regulations\output\HD")

# NEW: front-matter-only PDF you created with the clipper
FRONT_MATTER_PDF_PATH = Path(
    r"C:\Users\airma\OneDrive\Desktop\Regulations\output\front_matter_pdf\front_matter_only.pdf"
)

STATE = "MT"
YEAR = 2025
SPECIES_SET = "Deer,Elk"  # keep whatever you want here for attributes

# Optional: limit for quick testing (e.g., 5 uploads)
LIMIT_HD_FILES = None  # e.g. 10

# Optional: If True, we will update attributes even for already-present files
UPDATE_ATTRIBUTES_FOR_EXISTING = False

# ----------------------------
# HELPERS
# ----------------------------
HD_FILENAME_RE = re.compile(r"^HD_(\d+)\.json$", re.IGNORECASE)


def attributes_for_hd_file(hd_number: int) -> Dict[str, Any]:
    return {
        "doc_type": "canonical_rules",
        "state": STATE,
        "year": YEAR,
        "hd_number": hd_number,
        "species_set": SPECIES_SET,
    }


def attributes_for_front_matter_pdf() -> Dict[str, Any]:
    return {
        "doc_type": "pdf_front_matter",
        "state": STATE,
        "year": YEAR,
        "species_set": SPECIES_SET,
    }


def gather_hd_files(hd_dir: Path) -> List[Tuple[int, Path]]:
    if not hd_dir.exists():
        raise FileNotFoundError(f"HD directory not found: {hd_dir}")

    pairs: List[Tuple[int, Path]] = []
    for p in hd_dir.iterdir():
        if not p.is_file():
            continue
        m = HD_FILENAME_RE.match(p.name)
        if not m:
            continue
        hd_number = int(m.group(1))
        pairs.append((hd_number, p))

    pairs.sort(key=lambda x: x[0])
    if LIMIT_HD_FILES is not None:
        pairs = pairs[:LIMIT_HD_FILES]
    return pairs


def build_vector_store_filename_index(client: OpenAI, vector_store_id: str) -> Dict[str, str]:
    """
    Returns: { filename_lower : file_id }
    We list vector store files, then retrieve each File to get its filename.
    """
    index: Dict[str, str] = {}

    # Pagination
    after: Optional[str] = None
    while True:
        page = client.vector_stores.files.list(
            vector_store_id=vector_store_id,
            limit=100,
            after=after
        )

        for vs_file in page.data:
            file_id = vs_file.id  # VectorStoreFile id is the underlying file_id in this API surface
            try:
                f = client.files.retrieve(file_id)
                fname = (getattr(f, "filename", None) or "").strip()
                if fname:
                    index[fname.lower()] = file_id
            except Exception:
                # If retrieve fails for some reason, just skip indexing that one.
                pass

        if not getattr(page, "has_more", False):
            break
        after = page.data[-1].id

    return index


def ensure_attached_and_set_attrs(
    client: OpenAI,
    vector_store_id: str,
    file_id: str,
    attrs: Dict[str, Any],
) -> None:
    """
    Attach file to vector store (poll until ingested), then set attributes.
    """
    vs_file = client.vector_stores.files.create_and_poll(
        vector_store_id=vector_store_id,
        file_id=file_id,
    )

    if vs_file.status != "completed":
        raise RuntimeError(f"Vector store ingest not completed (status={vs_file.status})")

    client.vector_stores.files.update(
        vector_store_id=vector_store_id,
        file_id=file_id,
        attributes=attrs,
    )


def upload_if_missing(
    client: OpenAI,
    vector_store_id: str,
    existing_index: Dict[str, str],
    local_path: Path,
    attrs: Dict[str, Any],
) -> str:
    """
    If filename already exists in this vector store, skip upload.
    Otherwise upload, attach, set attributes, and update the index.
    Returns the file_id (existing or newly uploaded).
    """
    if not local_path.exists():
        raise FileNotFoundError(f"File not found: {local_path}")

    fname_key = local_path.name.lower()
    if fname_key in existing_index:
        file_id = existing_index[fname_key]
        print(f"SKIP (already in vector store): {local_path.name}  file_id={file_id}")

        if UPDATE_ATTRIBUTES_FOR_EXISTING:
            try:
                client.vector_stores.files.update(
                    vector_store_id=vector_store_id,
                    file_id=file_id,
                    attributes=attrs,
                )
                print(f"  Updated attributes for existing file: {local_path.name}")
            except Exception as e:
                print(f"  WARN: could not update attributes for {local_path.name}: {e}")

        return file_id

    print(f"UPLOAD: {local_path.name}")
    with open(local_path, "rb") as f:
        uploaded = client.files.create(file=f, purpose="assistants")
    file_id = uploaded.id

    ensure_attached_and_set_attrs(client, vector_store_id, file_id, attrs)

    existing_index[fname_key] = file_id
    print(f"OK: uploaded + attached + attributes set: {local_path.name}  file_id={file_id}")
    return file_id


# ----------------------------
# MAIN
# ----------------------------
def main():
    # Prefer env var; you said you’ll paste the key back in before running if needed.
    # You can do either:
    #   setx OPENAI_API_KEY "sk-..."
    # or temporarily:
    #   $env:OPENAI_API_KEY="sk-..."
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "OPENAI_API_KEY not found. "
            "Ensure it exists in your .env file or environment variables."
        )

    client = OpenAI(api_key=api_key)


    # Make sure vector store exists
    vs = client.vector_stores.retrieve(VECTOR_STORE_ID)
    print("========================================")
    print("VECTOR STORE TARGET")
    print("========================================")
    print(f"vector_store_id: {VECTOR_STORE_ID}")
    print(f"name: {getattr(vs, 'name', None)}")
    print(f"status: {getattr(vs, 'status', None)}")
    print("========================================")

    # Build "already uploaded" filename index
    print("\nIndexing existing vector store files (by filename)...")
    existing = build_vector_store_filename_index(client, VECTOR_STORE_ID)
    print(f"Found {len(existing)} files already in the vector store.\n")

    # 1) Upload front matter PDF (clipped)
    print("========================================")
    print("FRONT MATTER PDF")
    print("========================================")
    upload_if_missing(
        client=client,
        vector_store_id=VECTOR_STORE_ID,
        existing_index=existing,
        local_path=FRONT_MATTER_PDF_PATH,
        attrs=attributes_for_front_matter_pdf(),
    )

    # 2) Upload HD JSONs
    print("\n========================================")
    print("HD JSON FILES")
    print("========================================")
    hd_files = gather_hd_files(HD_DIR)
    if not hd_files:
        raise RuntimeError(f"No HD_*.json files found in: {HD_DIR}")

    print(f"HD directory: {HD_DIR}")
    print(f"HD files found: {len(hd_files)}")
    if LIMIT_HD_FILES is not None:
        print(f"LIMIT_HD_FILES active: uploading only first {LIMIT_HD_FILES}")

    successes = 0
    failures: List[Tuple[int, str]] = []

    for i, (hd_number, path) in enumerate(hd_files, start=1):
        try:
            print(f"\n[{i}/{len(hd_files)}] {path.name} (HD {hd_number})")
            upload_if_missing(
                client=client,
                vector_store_id=VECTOR_STORE_ID,
                existing_index=existing,
                local_path=path,
                attrs=attributes_for_hd_file(hd_number),
            )
            successes += 1
        except Exception as e:
            failures.append((hd_number, str(e)))
            print(f"ERROR: HD {hd_number} failed: {e}")

    print("\n========================================")
    print("UPLOAD SUMMARY")
    print("========================================")
    print(f"Vector Store ID:   {VECTOR_STORE_ID}")
    print(f"Front matter PDF:  {FRONT_MATTER_PDF_PATH.name}")
    print(f"HD processed:      {successes}/{len(hd_files)}")
    if failures:
        print("\nFailures:")
        for hd_number, err in failures:
            print(f"  - HD {hd_number}: {err}")
    else:
        print("All files processed successfully (uploads skipped when already present).")

    vs_latest = client.vector_stores.retrieve(VECTOR_STORE_ID)
    print("\nVector store status:", getattr(vs_latest, "status", None))
    print("Vector store file_counts:", getattr(vs_latest, "file_counts", None))
    print("========================================")


if __name__ == "__main__":
    main()
