import inspect
import os
from pathlib import Path
from openai import OpenAI

# ---- load OPENAI_API_KEY the same way app.py does ----
PROJECT_ROOT = Path(__file__).resolve().parent
for fname in (".env", "env.txt"):
    fp = PROJECT_ROOT / fname
    if fp.exists():
        for line in fp.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("OPENAI_API_KEY="):
                os.environ["OPENAI_API_KEY"] = line.split("=", 1)[1].strip()
                break

# ---- now inspect vector search ----
client = OpenAI()

print("Signature for client.vector_stores.search:\n")
print(inspect.signature(client.vector_stores.search))

print("\nDocstring:\n")
print(inspect.getdoc(client.vector_stores.search))
