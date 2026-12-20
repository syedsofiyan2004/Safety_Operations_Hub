"""Prepare one clean, isolated capstone dataset. Refuses to add to an existing batch."""
import argparse
import json
import secrets
import time
from urllib.error import URLError
from urllib.request import urlopen
from datetime import datetime, timezone
from pathlib import Path

from seed_demo import API, ROOT, render, seed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    ports = {'capstone': 8081, 'rehearsal': 8082, 'study': 8083}
    parser.add_argument('--instance', choices=ports, default='capstone')
    parser.add_argument('--check', action='store_true', help='Verify the clean baseline without modifying data')
    parser.add_argument('--init', action='store_true', help='Create a separate ignored Compose env file')
    args = parser.parse_args()
    if args.instance == 'study' and not args.init:
        parser.error('Study preparation supports --init only; upload the timing-study intake through the UI')
    directory = ROOT / '.local' / args.instance
    directory.mkdir(parents=True, exist_ok=True)
    env = directory / 'compose.env'
    if args.init:
        if not env.exists():
            env.write_text(f'SOH_OWNER_DB_PASSWORD={secrets.token_hex(24)}\n'
                           f'SOH_APP_DB_PASSWORD={secrets.token_hex(24)}\n'
                           f'CAPSTONE_LOCAL_DIR={directory.as_posix()}\n'
                           f'CAPSTONE_PORT={ports[args.instance]}\n'
                           'SOH_EXTRACTION_MODE=fixture\n', encoding='utf8')
        print(f'Local environment ready for {args.instance}; values withheld')
        return
    base = f'http://127.0.0.1:{ports[args.instance]}'
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            with urlopen(base + '/api/health', timeout=2) as response:
                if json.load(response).get('status') == 'ok':
                    break
        except (URLError, OSError, ValueError):
            pass
        time.sleep(1)
    else:
        raise SystemExit('Demo API did not become ready within 60 seconds. Check the isolated stack status.')
    credentials = {}
    for line in (directory / 'demo-credentials.txt').read_text(encoding='utf8').splitlines():
        if line and not line.startswith('#'):
            user, _, password = line.split('\t')
            credentials[user] = password
    proc = API(base, 'proc.anna', credentials)
    assert proc.call('/api/system')['extraction']['mode'] == 'fixture'
    if args.check:
        batches = proc.call('/api/intake/batches')
        cases = proc.call('/api/cases')
        assert len(batches) == 1 and len(cases) == 5, 'Expected the clean one-batch/five-case baseline'
        batch = batches[0]
        assert batch['filename'] == 'demo-CAPSTONE.jsonl'
        assert batch['rows_received'] == 9 and batch['accepted'] == 8 and batch['quarantined'] == 1
        assert batch['exact_repeats'] == 0 and batch['reconciled']
        refs = {case['id'] for case in cases}
        expected = json.loads((directory / 'baseline.json').read_text(encoding='utf8'))
        assert refs == set(expected['cases'].values())
        supervisor = API(base, 'sup.lena', credentials)
        assert supervisor.call('/api/audit/verify')['valid']
        assert supervisor.call('/api/gateway/simulator')['reachable']
        assert not supervisor.call('/api/gateway/exports')['exports']
        print(json.dumps({'instance': args.instance, 'baseline': 'verified', 'batches': 1,
                          'cases': 5, 'accepted': 8, 'quarantined': 1, 'exports': 0,
                          'audit_chain': 'valid', 'simulator': 'reachable', 'mode': 'fixture'}))
        return
    existing = proc.call('/api/intake/batches')
    if existing:
        raise SystemExit('This instance already has batches. Resume it; preparation never resets data.')
    now = datetime.now(timezone.utc)
    live_rows = [
        {"source_id": "CAPSTONE-LIVE-INITIAL", "channel": "email", "language": "de",
         "narrative": "Meldung von R-SYN-701: Patient P-SYN-701 meldete einen Hautausschlag nach Einnahme von Biologic-X."},
        {"source_id": "CAPSTONE-LIVE-DUPLICATE", "channel": "call_transcript", "language": "fr",
         "narrative": "R-SYN-702 rapporte une éruption cutanée chez P-SYN-701 après Biologic-X."},
        {"source_id": "CAPSTONE-LIVE-ENQUIRY", "channel": "crm_export", "language": "it",
         "narrative": "Richiesta R-SYN-703: orari del servizio. Non viene segnalato alcun evento avverso."},
    ]
    for row in live_rows:
        row.update(synthetic=True, company_received_at=now.isoformat(), safety_received_at=now.isoformat(),
                   receipt_evidence={"kind": "synthetic_source_metadata", "reference": row["source_id"] + "-receipt"})
    (directory / 'live-intake.jsonl').write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in live_rows), encoding='utf8')
    rows = render(now, 'CAPSTONE')
    channels = ['email', 'call_transcript', 'sales_report', 'email', 'crm_export', 'call_transcript', 'email', 'social_vendor', 'crm_export']
    # The accepted envelope channel names are the same as the normal intake adapters.
    for row, channel in zip(rows, channels):
        row['channel'] = channel
    result = seed(proc, API(base, 'med.rhea', credentials), rows, 'CAPSTONE')
    (directory / 'baseline.json').write_text(json.dumps(result, indent=2), encoding='utf8')
    print(json.dumps({'instance': args.instance, 'base_url': base, **result}, indent=2))


if __name__ == '__main__':
    main()
