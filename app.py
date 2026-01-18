from __future__ import annotations

import json
import os
from pathlib import Path

import streamlit as st
from openai import OpenAI

from regsConfig import CFG, year_filter_variants
from regsQuery import (
    load_hd_rows_local,
    filter_rows_by_species,
    build_debug_payload,
    build_llm_payload,
)

# -----------------------------
# API KEY LOADING (FOOLPROOF)
# -----------------------------
PROJECT_ROOT = Path(__file__).resolve().parent
ENV_CANDIDATES = [
    PROJECT_ROOT / ".env",      # preferred
    PROJECT_ROOT / "env.txt",   # fallback
]

# Your harvest JSONs live here (relative to project root):
# C:\Users\airma\OneDrive\Desktop\Regulations\output\hdHarvest
HD_HARVEST_DIR = Path("output") / "hdHarvest"


def _parse_env_line(line: str) -> tuple[str, str] | None:
    """
    Accepts lines like:
      OPENAI_API_KEY=sk-...
    Ignores comments (#) and blank lines.
    Strips optional surrounding quotes.
    """
    s = line.strip()
    if not s or s.startswith("#"):
        return None
    if "=" not in s:
        return None
    k, v = s.split("=", 1)
    k = k.strip()
    v = v.strip().strip('"').strip("'")
    if not k or not v:
        return None
    return k, v


def ensure_openai_api_key() -> str:
    """
    Ensures OPENAI_API_KEY is present.
    1) Use existing env var if set
    2) Else load from .env or env.txt in project root
    """
    existing = os.getenv("OPENAI_API_KEY")
    if existing and existing.strip():
        return existing.strip()

    for fp in ENV_CANDIDATES:
        if fp.exists():
            try:
                for line in fp.read_text(encoding="utf-8").splitlines():
                    parsed = _parse_env_line(line)
                    if not parsed:
                        continue
                    k, v = parsed
                    if k == "OPENAI_API_KEY" and v.strip():
                        os.environ["OPENAI_API_KEY"] = v.strip()
                        return v.strip()
            except Exception:
                pass

    return ""


def _extract_text_from_content_items(content_items) -> str:
    """
    Vector store search results return `content` items that may be typed objects
    (with attributes like .type/.text) or dicts. This extracts all text blocks.
    """
    texts: list[str] = []
    for c in (content_items or []):
        c_type = getattr(c, "type", None)
        c_text = getattr(c, "text", None)

        if isinstance(c, dict):
            c_type = c.get("type", c_type)
            c_text = c.get("text", c_text)

        if c_type == "text" and c_text:
            t = str(c_text).strip()
            if t:
                texts.append(t)

    return "\n".join(texts).strip()


def _find_harvest_json_for_hd(hd_number: int) -> Path | None:
    """
    Find a harvest report JSON for the given HD under output/hdHarvest/.

    Strategy:
    - Look for any *.json file whose filename contains the HD number.
      Example: harvest_estimates_hd_290_2010_2024.json
    - Prefer the most recently modified match.
    """
    if not HD_HARVEST_DIR.exists():
        return None

    matches = []
    for fp in HD_HARVEST_DIR.glob("*.json"):
        if str(hd_number) in fp.name:
            try:
                matches.append((fp.stat().st_mtime, fp))
            except Exception:
                matches.append((0, fp))

    if not matches:
        return None

    matches.sort(key=lambda x: x[0], reverse=True)
    return matches[0][1]


def _load_harvest_json(fp: Path) -> dict:
    return json.loads(fp.read_text(encoding="utf-8"))


# ---- UI ----
st.set_page_config(page_title="Regulations Summary", layout="wide")
st.title("🎯 Regulations Summary")

with st.sidebar:
    st.header("Inputs")
    state = st.selectbox("State", ["MT"], index=0)
    year = st.number_input("Year", min_value=2000, max_value=2100, value=2025, step=1)
    hd_number = st.text_input("Hunting District (HD)", value="290").strip()

    species = st.selectbox("Species (filter HD rows)", ["Deer", "Elk"], index=0)
    include_statewide = st.checkbox("Include statewide regs (PDF context)", value=False)

    st.divider()
    model_name = st.text_input("Model", value="gpt-4o").strip()
    st.caption("HD rules summary is deterministic from local HD JSON. Statewide is optional context.")


# ---- Ensure API Key ----
api_key = ensure_openai_api_key()
if not api_key:
    st.error(
        "OPENAI_API_KEY not found.\n\n"
        "Fix (recommended): create a file named `.env` in:\n"
        f"{PROJECT_ROOT}\n\n"
        "With this single line (NO quotes):\n"
        "OPENAI_API_KEY=sk-...\n\n"
        "Then restart Streamlit."
    )
    st.stop()

client = OpenAI(api_key=api_key)


# ---- Load deterministic HD rows ----
if not hd_number.isdigit():
    st.warning("HD must be a number like 290.")
    st.stop()

hd_int = int(hd_number)

try:
    hd_rows_all = load_hd_rows_local(hd_int)
except Exception as e:
    st.error(str(e))
    st.stop()

hd_rows = filter_rows_by_species(hd_rows_all, species)

if not hd_rows:
    st.warning(f"No '{species}' rows found in HD_{hd_int}.json")
    st.stop()


# ---- Show canonical payload (authoritative) ----
colA, colB = st.columns([1, 1])

with colA:
    st.subheader("🔍 Regulations")
    debug_payload = build_debug_payload(hd_rows)
    st.json(debug_payload, expanded=True)

with colB:
    st.subheader("📋 Summary")
    st.caption("Generated from deterministic HD payload. No hallucinations allowed.")

    if st.button("Generate Summary", type="primary"):
        llm_payload = build_llm_payload(
            hd_rows,
            species=species,
            include_raw_rows=True,
            strip_noise_fields=True,
        )

        system_prompt = f"""
You are a hunting regulations *presenter*.

You will receive:
1) An authoritative JSON payload for a single Hunting District (HD) and species.
2) Optional statewide context text (if provided).

Your job is to PRESENT the HD JSON in a clear, human-readable format.
This is NOT a summary: do not omit, compress, or generalize entries. Do not invent anything.

Rules:
- Use ONLY the information present in the JSON (and the optional statewide context).
- Preserve the exact wording of licenses, opportunities, and notes.
- Keep dates exactly as given (e.g., "Sep 06-Nov 30").
- If a field is empty or missing, write "Not specified" for that field (do not guess).
- Do not add new seasons/licenses/notes that are not in the JSON.
"""

        user_prompt = f"""
State={state} | Year={year} | HD={hd_int} | Species={species}

Authoritative HD rules JSON (DO NOT override):
{json.dumps(llm_payload, indent=2)}

Statewide context included: {include_statewide}
If statewide context text is provided below, you may reference it to fill generic statewide items,
but do not overwrite any HD-specific dates/licenses/opportunities.

STATEWIDE_CONTEXT_TEXT:
(none provided)

Produce the response in EXACTLY this structure (Markdown):

## Season Types and Dates
For each season row, list bullets in this format:
- <season_type>: <season_dates_text> - <license> — <opportunity> 

Rules:
- <Season_Type> MUST be capitalized (first letter uppercase).
- Use standardized capitalization: Archery, General, Muzzleloader, Late.
- Do NOT invent new season types.
- If the source season_type is lowercase, convert it to the capitalized form.

## License or Tag Requirements
- (list each license once)

## Weapon Restrictions
- Use ONLY restrictions that are explicitly about weapons/equipment/seasons being restricted by weapon.
- Pull these from hd_rules.raw_rows[*].conditions, hd_rules.raw_rows[*].notes, and hd_rules.unit_notes IF AND ONLY IF the text is clearly weapon-related.
- Weapon-related keywords include: ArchEquip, archery equipment, bow, arrow, crossbow, firearm(s), muzzleloader, "Weapons Restriction", "restricted to", "only".
- Do NOT include private land access notes, closures, or geographic area notes here.
- If none are present, write: Not specified in provided data.

## Unit-Specific Closures or Notes
- Include unit closures, access limitations, and area-specific notes such as: private land only, WMA restrictions, named area closures, boundary descriptions.
- Do NOT repeat anything already listed under Weapon Restrictions.
- If none are present, write: Not specified in provided data.

At the end add:
Total season entries listed: <N>
"""

        # -------------------------
        # Call 1: HD presenter call
        # -------------------------
        try:
            resp = client.responses.create(
                model=model_name,
                input=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0,
            )
            st.markdown(resp.output_text)
        except Exception as e:
            st.error(f"OpenAI call failed: {e}")
            st.stop()

        # ---------------------------------------------------------
        # NEW: Call (between existing Call 1 and Call 2)
        #       Harvest report JSON summary/presentation
        # ---------------------------------------------------------
        harvest_fp = _find_harvest_json_for_hd(hd_int)
        if harvest_fp is None:
            st.markdown("---")
            st.subheader("📈 Harvest Estimates (HD)")
            st.warning(
                f"No harvest JSON found for HD {hd_int} \n\n"
                "Expected a filename containing the HD number (e.g., '...290...json')."
            )
        else:
            try:
                harvest_json = _load_harvest_json(harvest_fp)
            except Exception as e:
                st.error(f"Failed to load harvest JSON: {harvest_fp} | error={e}")
                st.stop()

            st.markdown("---")
            st.subheader("📈 Harvest Estimates (HD)")
            st.caption(f"Source: {harvest_fp}")

            harvest_system = """
You are a hunting harvest report analyst.

You will receive an authoritative harvest estimates JSON for a single Hunting District (HD).
Your job is to summarize trends and key takeaways using ONLY the JSON provided.
Do NOT guess, infer beyond the data, or add external context.

Rules:
- Use ONLY numbers/fields present in the JSON.
- If a value is missing or not present, say "Not specified in provided data."
- Be explicit about which deer species category and residency group you are referring to.
- If the data spans multiple years, highlight the most recent year(s) present and overall direction/trends.
"""

            harvest_user = f"""
State={state} | HD={hd_int} | Species filter in UI={species}

Authoritative Harvest Estimates JSON:
{json.dumps(harvest_json, indent=2)}

Produce the response in EXACTLY this structure (Markdown):

## Coverage
- Years covered: <min_year>–<max_year> (from JSON)
- Deer species categories present: <list>
- Residency groups present: <list>

## Most Recent Year Snapshot
For the most recent year in the JSON:
- For each deer_species + residency combination present, list:
  - hunters, total_harvest, bucks, does, fawns, bow, rifle
-Ensure the word at the beginning of each sentence is properly capitalized. 

## Trend Notes (Across Years)
- Call out notable increases/decreases in:
  - hunters
  - total_harvest
  - bucks vs does composition (when present)
  - bow vs rifle harvest (when present)
- If trends differ by residency (R vs N vs SUM) or deer_species category, state that.
- When stating a trend, you MUST name at least two years and their values. If mentioning a trend, you need evidence to support your claim.
- The most notable trend we're interested in is whether hunting pressure is increasing in this unit and if so, by how much? From mostly R or NR hunters?

## Data Caveats
- Note any apparent gaps (e.g., hunters=0 for certain years/groups) strictly as observed in the JSON.
"""

            try:
                harvest_resp = client.responses.create(
                    model=model_name,
                    input=[
                        {"role": "system", "content": harvest_system},
                        {"role": "user", "content": harvest_user},
                    ],
                    temperature=0,
                )
                st.markdown(harvest_resp.output_text)
            except Exception as e:
                st.error(f"Harvest OpenAI call failed: {e}")
                st.stop()

        # ---------------------------------------------------------------
        # Call 2 (optional): Statewide regs via VECTOR STORE SEARCH (code)
        # ---------------------------------------------------------------
        if include_statewide:
            st.markdown("---")
            st.subheader("Statewide Regulations")

            filters = {
                "type": "and",
                "filters": [
                    {"type": "eq", "key": CFG.attr_doc_type, "value": CFG.doc_type_front_matter},
                    {"type": "eq", "key": CFG.attr_state, "value": state},
                    {"type": "in", "key": CFG.attr_year, "value": year_filter_variants(int(year))},
                ],
            }

            # Targeted queries (per section) for deterministic retrieval.
            # NOTE: Removed "Species Licenses and Permits (Statewide)" and replaced with "Laws & Rules".
            section_queries = [
                ("Statewide Highlights and Regulatory Updates",
                 f"highlights updates regulatory changes {state} {int(year)}"),
                ("Chronic Wasting Disease (CWD) and Transport Rules",
                 f"Chronic Wasting Disease CWD transport carcass disposal spinal column brain material {state} {int(year)}"),
                ("Official Species Definitions",
                 f"definitions {species} antlered antlerless definition {state} {int(year)}"),
                ("Application and Purchase Timeline",
                 f"application purchase deadlines drawing results April 1 June 1 {state} {int(year)}"),
                ("License and Permit Costs",
                 f"license cost resident nonresident {state} {int(year)} {species} combination Deer B Elk B"),
                ("Prerequisites and Eligibility Requirements",
                 f"prerequisite eligibility hunter education AISPP conservation license base hunting license {state} {int(year)}"),
                ("Hunter Orange and Visibility Requirements",
                 f"Hunter Orange Requirement MCA 87-6-414 400 square inches fluorescent above the waist Firearm Hunters Archery Hunters {state} {int(year)}"),
                ("Laws & Rules (MCA / CR / ARM)",
                 # Anchors from your screenshot + common follow-on subsections
                 f"Laws & Rules Statute denoted by MCA Commission Rule denoted by CR Administrative Rule denoted by ARM "
                 f"Aircraft- Unlawful Use MCA 87-6-208 drones UAV Archery Equipment MCA 87-6-401 "
                 f"Hunter harassment MCA 87-6-215 baiting carcass disposal check stations {state} {int(year)}"),
            ]

            max_num_results_per_query = 25
            max_chunks_per_section = 6
            seen = set()
            retrieved_blocks = []

            try:
                for section_title, q in section_queries:
                    res_page = client.vector_stores.search(
                        vector_store_id=CFG.vector_store_id,
                        query=q,
                        filters=filters,
                        max_num_results=max_num_results_per_query,
                        rewrite_query=True,
                    )

                    chunks = []
                    for r in (getattr(res_page, "data", []) or [])[:max_chunks_per_section]:
                        content_items = getattr(r, "content", None)
                        if content_items is None and isinstance(r, dict):
                            content_items = r.get("content", [])

                        text_blob = _extract_text_from_content_items(content_items)
                        if not text_blob or text_blob in seen:
                            continue
                        seen.add(text_blob)

                        filename = getattr(r, "filename", None)
                        score = getattr(r, "score", None)
                        if isinstance(r, dict):
                            filename = r.get("filename", filename)
                            score = r.get("score", score)

                        chunks.append({
                            "filename": filename,
                            "score": score,
                            "text": text_blob,
                        })

                    retrieved_blocks.append({
                        "section": section_title,
                        "query": q,
                        "chunks": chunks,
                    })
            except Exception as e:
                st.error(f"Vector store search failed: {e}")
                st.stop()

            # Build a context packet for the model to summarize (no tools).
            lines = []
            for block in retrieved_blocks:
                lines.append(f"[SECTION] {block['section']}")
                lines.append(f"[QUERY] {block['query']}")
                if not block["chunks"]:
                    lines.append("[NO_RESULTS]")
                else:
                    for i, ch in enumerate(block["chunks"], start=1):
                        fn = ch.get("filename") or "unknown_file"
                        sc = ch.get("score")
                        sc_str = f"{sc:.3f}" if isinstance(sc, (int, float)) else "n/a"
                        lines.append(f"[CHUNK {i}] file={fn} score={sc_str}")
                        lines.append(ch["text"])
                lines.append("")
            statewide_context_text = "\n".join(lines).strip()

            with st.expander("Debug: statewide retrieval (vector search results)", expanded=False):
                st.text(statewide_context_text[:20000])

            statewide_system = """
You are a hunting regulations analyst.

You will be given a block of retrieved context from the official regulations PDF front matter.
Your job is to extract and summarize only what is explicitly present in that context.
Do NOT infer or generalize beyond the provided context.

If information is not present in the provided context, explicitly state:
"Not specified in the retrieved context."
"""

            statewide_user = f"""
State={state} | Year={year} | Species={species}

You are given the retrieved context below (front matter only).
Use ONLY this context to answer.

PROVIDED_CONTEXT:
{statewide_context_text}

Produce the response in EXACTLY this structure (Markdown):

## Statewide Highlights and Regulatory Updates
- (key statewide changes or notes for the current year)

## Chronic Wasting Disease (CWD) and Transport Rules
- (statewide CWD management, carcass transport, testing, or disposal rules)

## Official Species Definitions
### {species} Definitions
- (definitions used to determine legal classification, e.g., antlered vs antlerless)
-For elk only, also include Brow-tined and Spike Bull definitions.

## Application and Purchase Timeline
- (application deadlines, license purchase windows, draw result timing)

## License and Permit Costs
- (general license costs; distinguish resident vs nonresident if stated)

## Prerequisites and Eligibility Requirements
- (hunter education, age, residency, prior licenses, or other prerequisites)

## Hunter Orange and Visibility Requirements
- (statewide clothing or visibility rules; include exact requirements if present)

## Laws & Rules (MCA / CR / ARM)
- Summarize key statewide “Laws & Rules” items found in PROVIDED_CONTEXT.
- Include the rule name and citation where present (e.g., “Aircraft – Unlawful Use (MCA 87-6-208)”).
- Only include what is explicitly present in PROVIDED_CONTEXT.

Rules:
- Use ONLY information found in PROVIDED_CONTEXT.
- Do NOT include HD-specific seasons or quotas.
- If a section is not addressed in PROVIDED_CONTEXT, write:
  "Not specified in the retrieved context."
"""

            try:
                statewide_resp = client.responses.create(
                    model=model_name,
                    input=[
                        {"role": "system", "content": statewide_system},
                        {"role": "user", "content": statewide_user},
                    ],
                    temperature=0,
                )
                st.markdown(statewide_resp.output_text)
            except Exception as e:
                st.error(f"Statewide OpenAI call failed: {e}")
