"""Accent-insensitive literal matching that retains exact source offsets."""
import re
import unicodedata
from dataclasses import dataclass


def fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


@dataclass(frozen=True)
class SourceMatch:
    text: str
    begin: int
    finish: int

    def start(self):
        return self.begin

    def end(self):
        return self.finish

    def group(self, index=0):
        return self.text[self.begin:self.finish]


def matches(text: str, phrases: list[str]) -> list[SourceMatch]:
    normalized, offsets = [], []
    for i, char in enumerate(text):
        value = fold(char)
        normalized.extend(value)
        offsets.extend([i] * len(value))
    normalized = "".join(normalized)
    occupied = []
    found = []
    for phrase in sorted({fold(p) for p in phrases}, key=len, reverse=True):
        for match in re.finditer(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", normalized):
            start, end = offsets[match.start()], offsets[match.end() - 1] + 1
            if any(start < right and end > left for left, right in occupied):
                continue
            occupied.append((start, end))
            found.append(SourceMatch(text, start, end))
    return sorted(found, key=lambda match: match.start())


def negated(text: str, match: SourceMatch) -> bool:
    # Negation must directly qualify this mention within the current clause.
    before = re.split(r"[;,.!?\n]|\b(?:but|aber|mais|pero|ma)\b", fold(text[:match.start()]))[-1]
    after = re.split(r"[;,.!?\n]|\b(?:but|aber|mais|pero|ma)\b", fold(text[match.end():]))[0]
    if re.match(r"\s+(?:and all other adverse events\s+)?(?:(?:explicitly|ausdrucklich|ausdruecklich|explicitement|espressamente|explicitamente)\s+)?(?:denied|absent|negated|verneint|nie|nié|negato|negada|negado)\b", after):
        return True
    return bool(re.search(r"\b(?:no|not|denies|denied|without|kein\w*|ohne|sans|aucun\w*|nie|nessun\w*|nega|sin|niega)\s+(?:\w+\s+){0,3}$", before))
