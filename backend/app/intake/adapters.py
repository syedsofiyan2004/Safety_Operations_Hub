"""Channel adapters for local synthetic export formats.

The real CRM, mailbox, call-centre, social-listening and sales-form export specifications were not
supplied; these are documented synthetic formats. Every adapter yields one ParsedRow per source
record, preserving the exact original record text. A row that cannot be parsed is yielded with an
error so it is quarantined (visible, reviewable), never dropped.
"""
import csv
import email
import email.policy
import io
import json
from dataclasses import dataclass, field

CHANNELS = ("email", "call_transcript", "crm_export", "social_vendor", "sales_report")
LANGUAGES = ("de", "fr", "it", "en", "es")


@dataclass
class ParsedRow:
    row_number: int
    raw: str
    envelope: dict | None = None
    error_code: str | None = None
    error_detail: str = ""
    extra: dict = field(default_factory=dict)


def _err(n: int, raw: str, code: str, detail: str) -> ParsedRow:
    return ParsedRow(n, raw, None, code, detail)


def _envelope(n: int, raw: str, *, source_id, channel, language, company_received_at, safety_received_at,
              narrative, receipt_evidence=None) -> ParsedRow:
    if not source_id or not str(source_id).strip():
        return _err(n, raw, "missing_source_id", "Record has no source identifier")
    if narrative is None or not str(narrative).strip():
        return _err(n, raw, "missing_content", "Record has no narrative content")
    text = str(narrative)
    if "\x00" in text or "\x00" in raw:
        return _err(n, raw[:2000], "binary_or_null_bytes", "Record contains null bytes and cannot be trusted as text")
    if channel not in CHANNELS:
        return _err(n, raw, "unknown_channel", f"Channel '{channel}' is not one of the configured channels")
    lang = (language or "").strip().lower() or None
    if lang and lang not in LANGUAGES:
        return _err(n, raw, "unsupported_language", f"Language '{lang}' is outside the configured languages")
    return ParsedRow(n, raw, {
        "source_id": str(source_id).strip(),
        "channel": channel,
        "language": lang,
        "company_received_at": company_received_at,
        "safety_received_at": safety_received_at,
        "receipt_evidence": receipt_evidence,
        "narrative": text,
    })


def parse_envelope_jsonl(data: str) -> list[ParsedRow]:
    rows = []
    for n, line in enumerate(data.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            if not isinstance(obj, dict):
                raise ValueError("not an object")
        except ValueError as exc:
            rows.append(_err(n, line, "malformed_json", f"Line is not a JSON object ({type(exc).__name__})"))
            continue
        if obj.get("synthetic") is not True:
            rows.append(_err(n, line, "not_marked_synthetic", "Pilot accepts only records marked synthetic=true"))
            continue
        rows.append(_envelope(
            n, line, source_id=obj.get("source_id"), channel=obj.get("channel"), language=obj.get("language"),
            company_received_at=obj.get("company_received_at"), safety_received_at=obj.get("safety_received_at"),
            narrative=obj.get("narrative"), receipt_evidence=obj.get("receipt_evidence"),
        ))
    return rows


def _csv_rows(data: str, channel: str, mapping: dict[str, str]) -> list[ParsedRow]:
    rows = []
    reader = csv.DictReader(io.StringIO(data))
    missing = [c for c in mapping.values() if c not in (reader.fieldnames or [])]
    if missing:
        return [_err(1, data[:2000], "missing_columns", f"CSV header lacks columns: {', '.join(missing)}")]
    for n, rec in enumerate(reader, start=2):
        raw = json.dumps(rec, ensure_ascii=False, sort_keys=True)
        if "synthetic" not in rec or not str(rec.get("synthetic") or "").strip():
            rows.append(_err(n, raw, "not_marked_synthetic",
                             "Pilot requires an explicit synthetic=true marker; missing marker is not accepted"))
            continue
        if str(rec.get("synthetic")).strip().lower() != "true":
            rows.append(_err(n, raw, "not_marked_synthetic", "Pilot accepts only rows marked synthetic=true"))
            continue
        rows.append(_envelope(
            n, raw, source_id=rec.get(mapping["source_id"]), channel=channel, language=rec.get(mapping["language"]),
            company_received_at=rec.get(mapping["company_received_at"]) or None,
            safety_received_at=rec.get(mapping["safety_received_at"]) or None,
            narrative=rec.get(mapping["narrative"]),
            receipt_evidence={"kind": f"{channel}_field", "reference": mapping["company_received_at"]},
        ))
    return rows


def parse_crm_csv(data: str) -> list[ParsedRow]:
    return _csv_rows(data, "crm_export", {
        "source_id": "crm_record_id", "language": "language", "company_received_at": "created_at",
        "safety_received_at": "forwarded_to_safety_at", "narrative": "request_text"})


def parse_sales_csv(data: str) -> list[ParsedRow]:
    return _csv_rows(data, "sales_report", {
        "source_id": "form_id", "language": "language", "company_received_at": "rep_contact_at",
        "safety_received_at": "submitted_to_safety_at", "narrative": "report_text"})


def parse_social_json(data: str) -> list[ParsedRow]:
    try:
        doc = json.loads(data)
        posts = doc["posts"]
        if not isinstance(posts, list):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return [_err(1, data[:2000], "malformed_vendor_file", "Expected a JSON object with a 'posts' array")]
    rows = []
    for n, post in enumerate(posts, start=1):
        raw = json.dumps(post, ensure_ascii=False, sort_keys=True)
        if not isinstance(post, dict):
            rows.append(_err(n, raw, "malformed_post", "Post entry is not an object"))
            continue
        if post.get("synthetic") is not True:
            rows.append(_err(n, raw, "not_marked_synthetic", "Pilot accepts only posts marked synthetic=true"))
            continue
        rows.append(_envelope(
            n, raw, source_id=post.get("post_id"), channel="social_vendor", language=post.get("lang"),
            company_received_at=post.get("delivered_to_company_at"), safety_received_at=post.get("routed_to_safety_at"),
            narrative=post.get("text"),
            receipt_evidence={"kind": "vendor_delivery_timestamp", "reference": doc.get("delivery_id")},
        ))
    return rows


def parse_call_transcripts(data: str) -> list[ParsedRow]:
    """Blocks start with '=== CALL <id> ===' followed by 'Key: value' headers, a blank line and text."""
    rows = []
    blocks = [b for b in data.split("=== CALL ") if b.strip()]
    for n, block in enumerate(blocks, start=1):
        raw = "=== CALL " + block.rstrip("\n")
        head, _, body = block.partition("\n")
        call_id = head.replace("===", "").strip()
        headers, text_lines, in_body = {}, [], False
        for line in body.splitlines():
            if not in_body and not line.strip():
                in_body = True
                continue
            if in_body:
                text_lines.append(line)
            elif ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
            else:
                in_body = True
                text_lines.append(line)
        if headers.get("synthetic", "").lower() != "true":
            rows.append(_err(n, raw, "not_marked_synthetic", "Transcript block lacks 'Synthetic: true'"))
            continue
        rows.append(_envelope(
            n, raw, source_id=call_id, channel="call_transcript", language=headers.get("language"),
            company_received_at=headers.get("call-started") or None,
            safety_received_at=headers.get("routed-to-safety") or None,
            narrative="\n".join(text_lines).strip(),
            receipt_evidence={"kind": "telephony_call_start", "reference": call_id},
        ))
    return rows


def parse_email_eml(data: str) -> list[ParsedRow]:
    msg = email.message_from_string(data, policy=email.policy.default)
    if msg.get("X-Synthetic", "").lower() != "true":
        return [_err(1, data[:4000], "not_marked_synthetic", "Message lacks 'X-Synthetic: true'")]
    body = msg.get_body(preferencelist=("plain",))
    text = body.get_content() if body else ""
    return [_envelope(
        1, data, source_id=msg.get("X-Source-Id") or msg.get("Message-ID"), channel="email",
        language=msg.get("Content-Language"),
        company_received_at=msg.get("X-Company-Received") or None,
        safety_received_at=msg.get("X-Safety-Received") or None,
        narrative=text.strip(),
        receipt_evidence={"kind": "mailbox_first_received_header", "reference": msg.get("Message-ID")},
    )]


ADAPTERS = {
    "envelope_jsonl": parse_envelope_jsonl,
    "email_eml": parse_email_eml,
    "call_transcript_txt": parse_call_transcripts,
    "crm_csv": parse_crm_csv,
    "social_vendor_json": parse_social_json,
    "sales_form_csv": parse_sales_csv,
}
