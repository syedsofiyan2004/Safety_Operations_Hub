"""Run the full local synthetic walkthrough and verify its handoff and audit evidence."""
import argparse
import hashlib
import io
import json
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request
from urllib.parse import urlsplit

from seed_demo import API, ROOT, render, seed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:8080')
    parser.add_argument('--credentials', type=Path, default=ROOT / '.local/demo-credentials.txt')
    args = parser.parse_args()
    target = urlsplit(args.base_url)
    if target.scheme != 'http' or target.hostname not in ('127.0.0.1', 'localhost') or target.username or target.password:
        parser.error('Only a local demo stack is supported')
    credentials = {}
    for line in args.credentials.read_text(encoding='utf8').splitlines():
        if line and not line.startswith('#'):
            user, _, password = line.split('\t')
            credentials[user] = password
    proc, med, sup = (API(args.base_url, user, credentials)
                      for user in ('proc.anna', 'med.rhea', 'sup.lena'))
    assert proc.call('/api/system')['extraction']['mode'] == 'fixture'
    run = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + uuid.uuid4().hex[:4]
    result = seed(proc, med, render(datetime.now(timezone.utc), run), run)
    candidates = proc.call('/api/duplicates')['candidates']
    pair = next(c for c in candidates if c['left']['source_id'].startswith('DEMO-' + run)
                and c['right']['source_id'].startswith('DEMO-' + run) and c['status'] == 'open')
    proc.call(f"/api/duplicates/{pair['id']}/decide", {
        'decision': 'confirmed_same_case', 'reason': 'AUTOMATED SYNTHETIC DEMO: generated sources refer to the same case'})
    cid = result['cases']['near_due']
    detail = proc.call(f'/api/cases/{cid}')
    export = proc.call(f'/api/cases/{cid}/exports', {'expected_revision': detail['case']['current_revision']})
    assert export['validation_status'] == 'valid_demo_contract'
    sup.call(f"/api/gateway/exports/{export['id']}/release", {'password': sup.password})
    proc.call(f"/api/gateway/exports/{export['id']}/submit", {})
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        detail = proc.call(f'/api/cases/{cid}')
        if detail['case']['status'] == 'import_accepted':
            break
        time.sleep(2)
    else:
        raise RuntimeError('Synthetic simulator handoff did not complete')
    assert detail['clocks'][0]['completion_basis'] == 'simulated_import_ack'
    for path in (f'/api/cases/{cid}/evidence-pack', '/api/inspection-pack'):
        request = Request(sup.base + path, data=b'', headers={'x-csrf-token': sup.csrf})
        with sup.opener.open(request, timeout=30) as response:
            content = response.read()
            assert hashlib.sha256(content).hexdigest() == response.headers['x-content-sha256']
        with zipfile.ZipFile(io.BytesIO(content)) as pack:
            manifest = json.loads(pack.read('MANIFEST.json'))
            for file in manifest['files']:
                assert hashlib.sha256(pack.read(file['path'])).hexdigest() == file['sha256']
    assert sup.call('/api/audit/verify')['valid'] is True
    print(json.dumps({'label': 'AUTOMATED SYNTHETIC DEMO', 'run_id': run, **result,
                      'duplicate_decision': pair['id'], 'export_id': export['id'],
                      'handoff': 'simulated_import_accepted', 'evidence_manifest_hashes': 'verified',
                      'audit_chain': 'valid'}, indent=2))


if __name__ == '__main__':
    main()
