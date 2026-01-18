import os
from dotenv import load_dotenv
from openai import OpenAI
from datetime import datetime

load_dotenv()

VECTOR_STORE_ID = "vs_695c19318ca48191b6141137bc75f0b7"


def ts(unix_ts):
    if not unix_ts:
        return None
    return datetime.fromtimestamp(unix_ts).isoformat()


def main():
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY not found in env/.env")

    client = OpenAI(api_key=api_key)

    print("=" * 80)
    print("VECTOR STORE AUDIT")
    print("=" * 80)
    print(f"Vector store ID: {VECTOR_STORE_ID}\n")

    vs = client.vector_stores.retrieve(VECTOR_STORE_ID)
    print("Vector store status:", getattr(vs, "status", None))
    print("File counts:", getattr(vs, "file_counts", None))
    print()

    all_files = []
    after = None

    while True:
        page = client.vector_stores.files.list(
            vector_store_id=VECTOR_STORE_ID,
            limit=100,
            after=after
        )

        for vs_file in page.data:
            file_id = vs_file.id
            f = client.files.retrieve(file_id)

            record = {
                "file_id": file_id,
                "filename": getattr(f, "filename", None),
                "purpose": getattr(f, "purpose", None),
                "bytes": getattr(f, "bytes", None),
                "created_at": ts(getattr(f, "created_at", None)),
                # vector-store–specific attributes (VERY important)
                "attributes": getattr(vs_file, "attributes", None),
                "status": getattr(vs_file, "status", None),
            }
            all_files.append(record)

        if not getattr(page, "has_more", False):
            break
        after = page.data[-1].id

    # Sort by filename for readability
    all_files.sort(key=lambda x: (x["filename"] or "").lower())

    print(f"Total files attached to vector store: {len(all_files)}")
    print("\n" + "=" * 80)

    for i, f in enumerate(all_files, start=1):
        print(f"[{i}] {f['filename']}")
        print(f"    file_id:   {f['file_id']}")
        print(f"    purpose:   {f['purpose']}")
        print(f"    bytes:     {f['bytes']}")
        print(f"    created:   {f['created_at']}")
        print(f"    status:    {f['status']}")
        print(f"    attributes:{f['attributes']}")
        print("-" * 80)


if __name__ == "__main__":
    main()
