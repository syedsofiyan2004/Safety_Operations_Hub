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
MAX_SOURCE_ID = 128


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


def _valid_unicode(value: str) -> bool:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _envelope(n: int, raw: str, *, source_id, channel, language, company_received_at, safety_received_at,
              narrative, receipt_evidence=None) -> ParsedRow:
    if isinstance(source_id, bool) or (source_id is not None and not isinstance(source_id, (str, int))):
        return _err(n, raw, "invalid_field_type", "source_id must be text or an integer")
    if source_id is None or not str(source_id).strip():
        return _err(n, raw, "missing_source_id", "Record has no source identifier")
    if len(str(source_id).strip()) > MAX_SOURCE_ID:
        return _err(n, raw, "source_id_too_long", f"Source identifier exceeds {MAX_SOURCE_ID} characters")
    if narrative is not None and not isinstance(narrative, str):
        return _err(n, raw, "invalid_field_type", "Narrative must be text")
    if narrative is None or not narrative.strip():
        return _err(n, raw, "missing_content", "Record has no narrative content")
    if "\x00" in narrative or "\x00" in raw:
        return _err(n, raw, "binary_or_null_bytes", "Record contains null bytes and cannot be trusted as text")
    for name, value in (("company_received_at", company_received_at), ("safety_received_at", safety_received_at)):
        if value is not None and not isinstance(value, str):
            return _err(n, raw, "invalid_field_type", f"{name} must be a text timestamp")
    if language is not None and not isinstance(language, str):
        return _err(n, raw, "invalid_field_type", "Language must be a text code")
    if receipt_evidence is not None and not isinstance(receipt_evidence, dict):
        return _err(n, raw, "invalid_field_type", "receipt_evidence must be an object")
    texts = [str(source_id), narrative, language or "", company_received_at or "", safety_received_at or ""]
    if not all(_valid_unicode(t) for t in texts) or \
            not _valid_unicode(json.dumps(receipt_evidence, ensure_ascii=False)):
        return _err(n, raw, "invalid_unicode", "Record contains invalid Unicode (unpaired surrogate)")
    if not isinstance(channel, str) or channel not in CHANNELS:
        return _err(n, raw, "unknown_channel", f"Channel '{str(channel)[:40]}' is not one of the configured channels")
    lang = (language or "").strip().lower() or None
    if lang and lang not in LANGUAGES:
        return _err(n, raw, "unsupported_language", f"Language '{lang[:16]}' is outside the configured languages")
    text = narrative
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
        except (ValueError, RecursionError) as exc:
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
    reader = csv.DictReader(io.StringIO(data), restkey="__extra_fields__")
    try:
        fieldnames = reader.fieldnames or []
    except csv.Error as exc:
        return [_err(1, data[:2000], "malformed_csv", f"CSV header cannot be parsed ({exc})")]
    missing = [c for c in mapping.values() if c not in fieldnames]
    if missing:
        return [_err(1, data[:2000], "missing_columns", f"CSV header lacks columns: {', '.join(missing)}")]
    it = iter(reader)
    while True:
        line_before = reader.line_num
        try:
            rec = next(it)
        except StopIteration:
            break
        except csv.Error as exc:
            # The reader cannot resynchronise reliably; keep everything from this point as one visible record.
            rest = "\n".join(data.splitlines()[line_before:])
            rows.append(_err(line_before + 1, rest, "malformed_csv",
                             f"CSV parsing stopped at line {line_before + 1} ({exc}); remainder quarantined"))
            break
        n = reader.line_num
        raw = json.dumps({k: v for k, v in rec.items()}, ensure_ascii=False, sort_keys=True)
        if "__extra_fields__" in rec:
            rows.append(_err(n, raw, "extra_columns", "Row has more fields than the CSV header"))
            continue
        if any(v is None for k, v in rec.items() if k in mapping.values()):
            rows.append(_err(n, raw, "missing_fields", "Row has fewer fields than the CSV header"))
            continue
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
    except (ValueError, KeyError, TypeError, RecursionError):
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
    try:
        msg = email.message_from_string(data, policy=email.policy.default)
        if str(msg.get("X-Synthetic", "")).lower() != "true":
            return [_err(1, data[:4000], "not_marked_synthetic", "Message lacks 'X-Synthetic: true'")]
        body = msg.get_body(preferencelist=("plain",))
        text = body.get_content() if body else ""
        headers = {k: (str(msg.get(k)) if msg.get(k) is not None else None) for k in (
            "X-Source-Id", "Message-ID", "Content-Language", "X-Company-Received", "X-Safety-Received")}
    except Exception as exc:  # any parser failure keeps the message visible in quarantine
        return [_err(1, data, "malformed_email", f"Message cannot be parsed ({type(exc).__name__})")]
    return [_envelope(
        1, data, source_id=headers["X-Source-Id"] or headers["Message-ID"], channel="email",
        language=headers["Content-Language"],
        company_received_at=headers["X-Company-Received"] or None,
        safety_received_at=headers["X-Safety-Received"] or None,
        narrative=text.strip() if isinstance(text, str) else None,
        receipt_evidence={"kind": "mailbox_first_received_header", "reference": headers["Message-ID"]},
    )]


ADAPTERS = {
    "envelope_jsonl": parse_envelope_jsonl,
    "email_eml": parse_email_eml,
    "call_transcript_txt": parse_call_transcripts,
    "crm_csv": parse_crm_csv,
    "social_vendor_json": parse_social_json,
    "sales_form_csv": parse_sales_csv,
}
