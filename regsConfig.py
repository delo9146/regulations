"""
regs_config.py

Fresh project config for the Regulations app (new project).
Centralizes vector store + defaults + filter normalization.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class RegsConfig:
    # --- OpenAI ---
    # Pick the model you want to use for Responses API.
    # You can change this later without touching the rest of the code.
    model_name: str = "gpt-4o"

    # --- Vector Store ---
    # From your VSaudit.py output
    vector_store_id: str = "vs_695c19318ca48191b6141137bc75f0b7"

    # --- Defaults for UI ---
    default_state: str = "MT"
    default_year: int = 2025

    # --- Attribute keys (must match what you uploaded) ---
    attr_doc_type: str = "doc_type"
    attr_state: str = "state"
    attr_year: str = "year"
    attr_hd_number: str = "hd_number"

    # --- Attribute values (must match what you uploaded) ---
    doc_type_front_matter: str = "pdf_front_matter"
    doc_type_canonical_rules: str = "canonical_rules"


CFG = RegsConfig()


def year_filter_variants(year: int):
    """
    Your vector store attributes currently show year stored as 2025.0 (float).
    Some APIs/serializers preserve numeric types; to be safe we allow both.
    """
    return [int(year), float(year)]


def hd_filter_variants(hd_number: int):
    """
    Same problem as year: hd_number appears as 100.0 etc in attributes.
    """
    return [int(hd_number), float(hd_number)]
