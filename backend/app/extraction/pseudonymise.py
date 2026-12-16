"""Local outbound gate for the external extraction adapter.

Synthetic subject/reporter tokens are replaced by per-request placeholders. Text containing direct
identifier patterns that the gate cannot safely redact is blocked (fail closed). Pseudonymisation is
risk reduction, not anonymisation.
"""
import re
from dataclasses import dataclass, field

TOKEN_PATTERNS = {
    "PATIENT": re.compile(r"\bP-SYN-\d{3,}\b"),
    "REPORTER": re.compile(r"\bR-SYN-\d{3,}\b"),
}

PHONE_CANDIDATE = re.compile(r"(?<![\w-])\+?\d[\d ()./-]{6,}\d(?![\w-])")
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$")


def _has_phone(text: str) -> bool:
    for m in PHONE_CANDIDATE.finditer(text):
        candidate = m.group(0).strip()
        if ISO_DATE.match(candidate):
            continue
        if sum(ch.isdigit() for ch in candidate) >= 9:
            return True
    return False


BLOCK_PATTERNS = {
    "email_address": re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    "long_numeric_identifier": re.compile(r"(?<![\w-])\d{6,}(?![\w-])"),
    "iban_like": re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"),
    "url": re.compile(r"https?://", re.I),
    "date_of_birth": re.compile(r"\b(geboren|born|n[ée]e? le|nat[oa] il|nacid[oa]|date of birth|geburtsdatum|DOB)\b", re.I),
    "honorific_name": re.compile(
        r"\b(Herr|Frau|Mr\.?|Mrs\.?|Ms\.?|Dr\.?|Mme|Monsieur|Madame|Sig\.?|Sig\.ra|Signor|Signora|Señor|Señora|Sr\.?|Sra\.?)\s+[A-ZÀ-Ý][a-zà-ÿ]+"
    ),
    "name_label": re.compile(r"\b(name|nom|nome|nombre)\s*:", re.I),
}


@dataclass
class Projection:
    text: str
    mapping: dict[str, str] = field(default_factory=dict)
    blocked_reasons: list[str] = field(default_factory=list)

    @property
    def allowed(self) -> bool:
        return not self.blocked_reasons


def project(narrative: str, max_chars: int = 4000) -> Projection:
    reasons = [name for name, pat in BLOCK_PATTERNS.items() if pat.search(narrative)]
    if _has_phone(narrative):
        reasons.append("phone_number")
    if len(narrative) > max_chars:
        reasons.append("payload_too_large")
    mapping: dict[str, str] = {}
    out = narrative
    for kind, pat in TOKEN_PATTERNS.items():
        seen: dict[str, str] = {}
        for tok in pat.findall(out):
            if tok not in seen:
                seen[tok] = f"[{kind}_{len(seen) + 1}]"
        for tok, placeholder in seen.items():
            out = out.replace(tok, placeholder)
            mapping[placeholder] = tok
    return Projection(text=out, mapping=mapping, blocked_reasons=reasons)


def restore(value: str, mapping: dict[str, str]) -> str:
    for placeholder, original in mapping.items():
        value = value.replace(placeholder, original)
    return value
