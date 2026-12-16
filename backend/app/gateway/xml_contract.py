"""Build and validate SOH-ICSR-DEMO-1.0 XML (demonstrator contract, not E2B(R3))."""
import hashlib
from functools import lru_cache
from pathlib import Path

from lxml import etree

CONTRACT = "SOH-ICSR-DEMO-1.0"
NS = "urn:soh:icsr-demo:1.0"
XSD_PATH = Path(__file__).with_name("soh-icsr-demo-1.0.xsd")
NOTICE = ("Synthetic pilot data. Limited demonstrator contract for a local SafetyOne import simulator; "
          "not ICH E2B(R3) and not a regulatory submission.")
E2B_STATUS = "not_performed: official ICH E2B(R3) schema package and SafetyOne import specification not supplied"


@lru_cache
def schema() -> etree.XMLSchema:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    return etree.XMLSchema(etree.parse(str(XSD_PATH), parser))


def safe_parse(xml_bytes: bytes) -> etree._Element:
    if b"<!DOCTYPE" in xml_bytes or b"<!ENTITY" in xml_bytes:
        raise ValueError("DTDs and entity declarations are not accepted")
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    return etree.fromstring(xml_bytes, parser)


def validate(xml_bytes: bytes) -> list[str]:
    try:
        doc = safe_parse(xml_bytes)
    except (ValueError, etree.XMLSyntaxError) as exc:
        return [f"parse: {exc}"]
    s = schema()
    if s.validate(doc):
        return []
    return [f"line {e.line}: {e.message}" for e in s.error_log][:20]


def _el(parent, name, text=None, **attrs):
    e = etree.SubElement(parent, f"{{{NS}}}{name}", **attrs)
    if text is not None:
        e.text = str(text)
    return e


def build(export_ref: str, created_at, case, rev, clock, assessment, assessor_name, signature, sources) -> bytes:
    root = etree.Element(f"{{{NS}}}icsrMessage", nsmap={None: NS})
    h = _el(root, "header")
    _el(h, "messageId", export_ref)
    _el(h, "contract", CONTRACT)
    _el(h, "createdAt", created_at.isoformat())
    _el(h, "syntheticData", "true")
    _el(h, "notice", NOTICE)
    c = _el(root, "case")
    _el(c, "caseRef", case.case_ref)
    _el(c, "revision", rev.revision)
    _el(c, "revisionHash", rev.content_hash)
    if clock is not None and clock.day_zero_local_date is not None:
        _el(c, "dayZero", clock.day_zero_local_date.isoformat(),
            basisItem=str(clock.basis.get("completing_item") or clock.basis.get("followup_item") or "unknown"),
            ruleVersion=clock.rule_version)
    f = rev.data["fields"]
    _el(_el(c, "patient"), "token", f.get("patient_token") or "")
    _el(_el(c, "reporter"), "token", f.get("reporter_token") or "")
    _el(_el(c, "suspectProduct"), "nameAsReported", f.get("suspect_product") or "")
    terms = f.get("event_terms") or []
    for i, term in enumerate(terms or [""]):
        r = _el(c, "reaction")
        _el(r, "reportedTerm", term)
        if i == 0 and f.get("event_date_text"):
            _el(r, "eventDateAsReported", f["event_date_text"])
    m = _el(c, "medicalAssessment")
    _el(m, "seriousness", assessment.seriousness)
    for crit in assessment.seriousness_criteria or []:
        _el(m, "seriousnessCriterion", crit)
    _el(m, "expectedness", assessment.expectedness)
    _el(m, "causality", assessment.causality)
    _el(m, "assessorName", assessor_name)
    _el(m, "signatureId", signature.id)
    _el(m, "signedAt", signature.signed_at.isoformat())
    for s in sources:
        e = _el(c, "source")
        _el(e, "sourceId", s["source_id"])
        _el(e, "channel", s["channel"])
        _el(e, "language", s["language"])
        _el(e, "linkType", s["link_type"])
        if s.get("company_received_at"):
            _el(e, "companyReceivedAt", s["company_received_at"])
        elif s.get("company_received_date"):
            _el(e, "companyReceivedDate", s["company_received_date"])
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True)


def sha256(xml_bytes: bytes) -> str:
    return hashlib.sha256(xml_bytes).hexdigest()
