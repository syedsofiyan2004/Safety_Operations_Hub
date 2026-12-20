"""Regression tests for the deterministic local-rules extractor (fixture mode)."""
from types import SimpleNamespace
import pytest

from app.extraction import rules
from app.screening import screen

PRODUCTS = ["Biologic-X", "Biologic-Y", "Biologic-Z"]
PATTERN = r"Biologic-[XYZ]"


def _ae(text: str):
    return rules.extract(text, PRODUCTS, PATTERN).criteria.adverse_event


def test_french_plural_nausea_is_present():
    text = (
        "R-SYN-0109 mentionne qu'une connaissance a eu des nausées après Biologic-X ; "
        "aucune information sur la personne."
    )
    ae = _ae(text)
    assert ae.status == "present"
    assert "naus" in ae.evidence.lower()


def test_french_demangeaisons_is_present():
    text = (
        "Le déclarant R-SYN-0550 signale que le patient P-SYN-0500 a présenté des "
        "démangeaisons le 3 décembre après Biologic-X."
    )
    ae = _ae(text)
    assert ae.status == "present"
    assert "démangeaisons" in ae.evidence.lower()


def test_spanish_picor_is_present():
    text = (
        "El notificador R-SYN-0843 informa que el paciente P-SYN-0785 tuvo picor "
        "el 22 de noviembre tras usar Biologic-X."
    )
    ae = _ae(text)
    assert ae.status == "present"
    assert ae.evidence.lower() == "picor"


def test_unknown_clinical_experience_routes_to_uncertain_not_absent():
    # Lexicon has no "anaphylaxis"; experience wording must not become no_signal_review.
    text = "Reporter R-SYN-001 says patient P-SYN-001 experienced anaphylaxis after Biologic-X."
    out = rules.extract(text, PRODUCTS, PATTERN)
    assert out.criteria.adverse_event.status == "uncertain"
    assert out.criteria.adverse_event.evidence.lower() == "experienced"
    item = SimpleNamespace(
        receipt_status="source_timestamp",
        company_received_at=None,
        safety_received_at=None,
        language="en",
    )
    queue, _, _ = screen(item, out.model_dump(), "succeeded")
    assert queue == "uncertain"


def test_unrecognised_event_without_cue_is_uncertain_not_absent():
    # Held-out v2 finding: phrasing with no lexicon term and no experience cue was closed-world 'absent'
    # and routed to no_signal_review. Only an explicit no-event statement may yield 'absent'.
    for text in ("Reporter R-SYN-001 says patient P-SYN-001 developed persistent hiccups after Biologic-X.",
                 "Meldung von R-SYN-002: P-SYN-002 klagt über Nasenbluten seit Biologic-Y.",
                 "R-SYN-003 riferisce che P-SYN-003 ha singhiozzo dopo Biologic-Z."):
        out = rules.extract(text, PRODUCTS, PATTERN)
        assert out.criteria.adverse_event.status == "uncertain", text
        item = SimpleNamespace(id=None, item_ref="T", receipt_status="source_timestamp", company_received_at=None,
                               safety_received_at=None, language="en")
        assert screen(item, out.model_dump(), "succeeded")[0] != "no_signal_review"


def test_explicit_no_event_stays_absent():
    text = "Request from R-SYN-009: please send the updated product brochure. No adverse event is reported."
    assert _ae(text).status == "absent"


def test_vague_generic_reaction_stays_uncertain():
    text = (
        "R-SYN-002 wrote that patient P-SYN-002 maybe had some kind of reaction after "
        "Biologic-Y; details are unclear."
    )
    ae = _ae(text)
    assert ae.status == "uncertain"
    assert "reaction" in ae.evidence.lower()


@pytest.mark.parametrize('text', [
    'A nurse reports a 42-year-old woman had BLURRY VISION after Biologic-X on 3 December.',
    'Une infirmière signale une patiente de 42 ans avec vision floue après Biologic-X le 3 décembre.',
    'Una farmacéutica comunica una paciente de 42 años con visión borrosa tras Biologic-X el 3 de diciembre.',
])
def test_multilingual_concept_and_identifiable_roles(text):
    from app.extraction.lexicon import concept_for
    out = rules.extract(text, PRODUCTS, PATTERN)
    assert out.criteria.patient.status == 'present'
    assert out.criteria.reporter.status == 'present'
    assert out.criteria.adverse_event.status == 'present'
    assert any(concept_for(term.value) == 'blurred_vision' for term in out.event_terms)
    assert all(term.evidence in text for term in out.event_terms)


def test_negated_event_does_not_supply_duplicate_event_signal():
    out = rules.extract('A nurse reports P-SYN-123 denies rash after Biologic-X.', PRODUCTS, PATTERN)
    assert out.criteria.adverse_event.status == 'uncertain'
    assert not out.event_terms
    assert _ae('P-SYN-123 denies rash and reports persistent hiccups after Biologic-X.').status == 'uncertain'
    assert _ae('P-SYN-123 denies rash but developed persistent hiccups after Biologic-X.').status == 'uncertain'
    positive = rules.extract('A nurse reports P-SYN-123 denies rash but developed nausea after Biologic-X.', PRODUCTS, PATTERN)
    assert positive.criteria.adverse_event.status == 'present'
    assert [term.value for term in positive.event_terms] == ['nausea']
