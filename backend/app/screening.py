"""Conservative screening. Every item gets a reviewable category; nothing is excluded automatically.

Categories: potential, potential_urgent_date, incomplete, uncertain, no_signal_review. Failed or
blocked extraction always lands in 'uncertain' for human handling.
"""
from .clocks import KNOWN_RECEIPT
from .intake.adapters import LANGUAGES


def screen(item, suggestions: dict | None, extraction_status: str) -> tuple[str, list[str], bool]:
    reasons: list[str] = []
    urgent = False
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

    if item.receipt_status not in KNOWN_RECEIPT and item.receipt_status != "date_only":
        urgent = True
        reasons.append(f"company receipt {item.receipt_status}: verify original receipt evidence")
        if category == "potential":
            category = "potential_urgent_date"
    elif item.receipt_status == "date_only":
        reasons.append("company receipt has date precision only")
    if item.safety_received_at and item.company_received_at and item.company_received_at > item.safety_received_at:
        urgent = True
        reasons.append("company receipt is later than Safety handover: inconsistent evidence")
    if item.language not in LANGUAGES:
        reasons.append(f"language '{item.language}' outside configured languages")
        if category == "potential":
            category = "uncertain"
    return category, reasons, urgent
