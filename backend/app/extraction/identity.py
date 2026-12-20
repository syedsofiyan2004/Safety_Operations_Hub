"""Explicit demographic evidence for triage and weak duplicate-candidate signals."""
import re

# Explicit adjacent age/sex phrases in the pilot languages. A match is a weak signal,
# and ambiguous reports with multiple descriptors stay out of this candidate path.
DEMOGRAPHICS = (
    ("f", re.compile(r"\b(?:(\d{1,3})[- ]year[- ]old woman|(\d{1,3})[- ]j[äa]hrige Patientin|"
                     r"(?:une|una) (?:patiente?|paciente|paziente) (?:de|di) (\d{1,3}) (?:ans|anni|a[ñn]os))\b", re.I)),
    ("m", re.compile(r"\b(?:(\d{1,3})[- ]year[- ]old man|(\d{1,3})[- ]j[äa]hriger Patient|"
                     r"un (?:patient|paciente|paziente) (?:de|di) (\d{1,3}) (?:ans|anni|a[ñn]os))\b", re.I)),
)


def demographic(narrative: str) -> tuple[str, int] | None:
    matches = {(sex, int(next(g for g in match.groups() if g is not None)))
               for sex, pattern in DEMOGRAPHICS for match in pattern.finditer(narrative)}
    if len(matches) != 1:
        return None
    sex, age = matches.pop()
    return (sex, age) if age <= 120 else None
