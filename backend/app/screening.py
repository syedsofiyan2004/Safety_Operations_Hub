"""Conservative screening. Every item gets a reviewable category; nothing is excluded automatically.

Categories: potential, potential_urgent_date, incomplete, uncertain, no_signal_review. Failed or
blocked extraction always lands in 'uncertain' for human handling. When an external extraction failed
and local-rules fallback suggestions are shown, 'no_signal_review' is raised to 'uncertain'.
"""
from zoneinfo import ZoneInfo

from .clocks import KNOWN_RECEIPT, handover_precedes_receipt
from .config import get_settings
from .intake.adapters import LANGUAGES


def receipt_flags(item) -> tuple[list[str], bool]:
    """Receipt-evidence reasons and urgency, independent of any extraction result."""
    reasons: list[str] = []
    urgent = False
    if item.receipt_status not in KNOWN_RECEIPT and item.receipt_status != "date_only":
        urgent = True
        reasons.append(f"company receipt {item.receipt_status}: verify original receipt evidence")
    elif item.receipt_status == "date_only":
        reasons.append("company receipt has date precision only")
    if handover_precedes_receipt(item, ZoneInfo(get_settings().pilot_timezone)):
        urgent = True
        reasons.append("company receipt is later than Safety handover: inconsistent evidence; clocks use the "
                       "earlier Safety handover time until the receipt is corrected")
    safety_status = getattr(item, "safety_receipt_status", None)
    if safety_status and safety_status not in ("source_timestamp", "unknown"):
        reasons.append(f"Safety handover time {safety_status}: handover delay cannot be measured")
    return reasons, urgent


def screen(item, suggestions: dict | None, extraction_status: str,
           fallback: bool = False) -> tuple[str, list[str], bool]:
    reasons: list[str] = []
    if suggestions is None:
        category = "uncertain"
        reasons.append(f"extraction_{extraction_status}: human extraction required")
    else:
        st = {k: v["status"] for k, v in suggestions["criteria"].items()}
        if all(s == "present" for s in st.values()):
            category = "potential"
        elif any(s == "uncertain" for s in st.values()):
            category = "uncertain"
        elif st["adverse_event"] == "absent":
            category = "no_signal_review"
        else:
            category = "incomplete"
        missing = [k for k, s in st.items() if s != "present"]
        if missing:
            reasons.append("criteria not established: " + ", ".join(missing))
        if fallback:
            reasons.append(f"external extraction {extraction_status}: local-rules fallback suggestions shown")
            if category == "no_signal_review":
                category = "uncertain"

    receipt_reasons, urgent = receipt_flags(item)
    reasons.extend(receipt_reasons)
    if urgent and item.receipt_status not in KNOWN_RECEIPT and item.receipt_status != "date_only" \
            and category == "potential":
        category = "potential_urgent_date"
    if item.language not in LANGUAGES:
        reasons.append(f"language '{item.language}' outside configured languages")
        if category == "potential":
            category = "uncertain"
    return category, reasons, urgent
