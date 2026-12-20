"""Exercise real ingestion, stored extraction features, SQL blocking and candidate persistence."""
import hashlib
import itertools
import json
import os
from pathlib import Path

import pytest
from sqlalchemy import select

from app import duplicates
from app.db import get_sessionmaker
from app.models import Case, DuplicateCandidate, ExtractionRun, IntakeItem
from conftest import FIXTURES, run_worker_extraction


@pytest.mark.parametrize('dataset', ['heldout-v2', 'holdout-v3', 'holdout-v4'])
def test_database_backed_duplicate_evaluation(login, dataset, tmp_path):
    root = FIXTURES / 'synthetic' / dataset
    manifest = json.loads((root / 'MANIFEST.json').read_text(encoding='utf8'))
    for path, digest in manifest['files'].items():
        assert hashlib.sha256((root / path).read_bytes()).hexdigest() == (digest['sha256'] if isinstance(digest, dict) else digest)
    if dataset == 'heldout-v2':
        path = root / 'inputs/intake-heldout-v2.jsonl'
        labels = json.loads((root / 'labels/expected-heldout-v2.json').read_text(encoding='utf8'))
        groups = {row['source_id']: row['synthetic_case_group'] for row in labels['labels']}
        positives = {frozenset((a, b)) for a, b in itertools.combinations(groups, 2) if groups[a] and groups[a] == groups[b]}
        pairs = labels['duplicate_pairs']
    else:
        path = root / 'inputs.jsonl'
        labels = json.loads((root / 'labels.json').read_text(encoding='utf8'))
        positives = {frozenset((p['left'], p['right'])) for p in labels['pairs'] if p['same_case']}
        pairs = labels['pairs']
    api = login('proc.anna')
    rows = [json.loads(line) for line in path.read_text(encoding='utf8').splitlines() if line.strip()]
    if dataset == 'holdout-v3':
        # Transport-only adaptation: author supplied a textual receipt reference. Preserve it verbatim.
        for row in rows:
            if isinstance(row.get('receipt_evidence'), str):
                row['receipt_evidence'] = {'kind': 'synthetic_source_metadata', 'reference': row['receipt_evidence']}
        transport = tmp_path / 'holdout-v3-envelope.jsonl'
        transport.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf8')
    else:
        transport = path
    uploaded = api.upload(transport, 'envelope_jsonl')
    assert uploaded.status_code == 200
    batch = uploaded.json()
    assert batch['reconciled']
    assert batch['quarantined'] == (12 if dataset == 'heldout-v2' else 0)
    run_worker_extraction()
    with get_sessionmaker()() as session:
        items = {i.id: i for i in session.scalars(select(IntakeItem))}
        assert len(items) == batch['accepted']
        predicted = {frozenset((items[c.left_item_id].source_id, items[c.right_item_id].source_id))
                     for c in session.scalars(select(DuplicateCandidate))}
        runs = {run.id: run for run in session.scalars(select(ExtractionRun))}
        feature_map = {item.id: duplicates.features(runs[item.latest_extraction_id].suggestions, item.narrative)
                       for item in items.values()}
        expected = set()
        for a, b in itertools.combinations(items.values(), 2):
            fa = feature_map[a.id]
            fb = feature_map[b.id]
            if duplicates.blocked(fa, fb) and duplicates.score(fa, fb)[0] >= duplicates.THRESHOLD:
                expected.add(frozenset((a.source_id, b.source_id)))
        assert predicted == expected, 'Database blocking must reproduce scoring on the complete input set'
        assert session.scalar(select(Case.id).limit(1)) is None
        assert all(i.case_id is None and i.status == 'in_review' for i in items.values())
    all_positives = positives
    accepted_ids = {item.source_id for item in items.values()}
    positives = {pair for pair in positives if pair <= accepted_ids}
    true_positive = len(predicted & positives)
    criteria_accuracy = {}
    unsafe = 0
    uncertain = 0
    record_labels = {row['source_id']: row for row in (labels['labels'] if dataset == 'heldout-v2' else labels['records'])}
    with get_sessionmaker()() as session:
        for item in session.scalars(select(IntakeItem)):
            run = session.get(ExtractionRun, item.latest_extraction_id)
            label = record_labels[item.source_id]
            criteria = label.get('criteria', label.get('criteria_in_this_item'))
            for name, wanted in criteria.items():
                wanted = ('present' if wanted else 'absent') if isinstance(wanted, bool) else wanted
                criteria_accuracy[name] = criteria_accuracy.get(name, 0) + (run.suggestions['criteria'][name]['status'] == wanted)
            signal = criteria['adverse_event'] not in (False, 'absent')
            unsafe += signal and item.screening_category == 'no_signal_review'
            uncertain += item.screening_category == 'uncertain'

    negative_pairs = {frozenset((p['left'], p['right'])) for p in pairs
                      if p.get('stratum') == 'hard_negative' or p.get('same_case') is False}
    report = {'dataset': dataset, 'records': len(items), 'input_records': len(rows),
              'quarantined': batch['quarantined'],
              'positive_pairs_with_quarantined_source': len(all_positives - positives), 'positive_pairs': len(positives),
              'predicted': len(predicted), 'true_positive': true_positive,
              'recall': true_positive / len(positives),
              'precision': true_positive / len(predicted) if predicted and dataset == 'heldout-v2' else None,
              'criteria_accuracy': {k: v / len(items) for k, v in criteria_accuracy.items()},
              'unsafe_signal_routes': unsafe, 'uncertain_records': uncertain,
              'false_positive_pairs': [sorted(pair) for pair in predicted - positives],
              'missed_pairs': [sorted(pair) for pair in positives - predicted],
              'labelled_negative_false_candidates': len(predicted & negative_pairs),
              'labelled_negative_pairs': len(negative_pairs), 'sql_scoring_parity': True,
              'auto_merged_cases': 0}
    if dataset != 'heldout-v2':
        false_positive = len(predicted & negative_pairs)
        report['labelled_pair_precision'] = true_positive / (true_positive + false_positive) if true_positive + false_positive else None
        report['unlabelled_predicted_pairs'] = [sorted(pair) for pair in predicted - positives - negative_pairs]
        report['false_positive_pairs'] = [sorted(pair) for pair in predicted & negative_pairs]
    output = Path(os.environ.get('SOH_DUP_REPORT_DIR', '/tmp/duplicate-evaluation'))
    output.mkdir(parents=True, exist_ok=True)
    (output / f'{dataset}-database.json').write_text(json.dumps(report, indent=2), encoding='utf8')
    print(json.dumps(report))
    if os.environ.get('SOH_DUP_BASELINE') != '1':
        assert report['recall'] >= 0.95
        assert report['labelled_negative_false_candidates'] == 0
        assert report['unsafe_signal_routes'] == 0
    # Candidate decisions remain explicit and audited; they never create or merge cases.
    candidates = api.get('/api/duplicates').json()['candidates']
    if candidates:
        candidate = candidates[0]
        response = api.post(f"/api/duplicates/{candidate['id']}/decide", {
            'decision': 'confirmed_same_case', 'reason': 'Synthetic evaluation: reviewed candidate, preserve original sources'})
        assert response.status_code == 200
        audit = login('sup.lena').get('/api/audit', params={'action': 'duplicate_decided'}).json()
        assert any(event['entity_id'] == candidate['id'] for event in audit)
        with get_sessionmaker()() as session:
            assert session.scalar(select(Case.id).limit(1)) is None


def test_database_retrieval_does_not_hide_match_behind_recent_nonpatients(login, tmp_path):
    def row(source, narrative):
        return {'source_id': source, 'channel': 'email', 'language': 'en', 'synthetic': True,
                'company_received_at': '2026-12-10T10:00:00+01:00', 'narrative': narrative}
    initial = 'A nurse reports a 42-year-old woman had rash after Biologic-X on 2026-12-03.'
    rows = [row('OLDEST', initial)]
    rows += [row(f'INFO-{i}', 'Biologic-X product brochure. No clinical information is given.') for i in range(2001)]
    rows += [row('NEWEST', 'Une infirmière rapporte une patiente de 42 ans avec éruption cutanée après Biologic-X le 2026-12-03.')]
    path = tmp_path / 'retrieval.jsonl'
    path.write_text(''.join(json.dumps(record, ensure_ascii=False) + '\n' for record in rows), encoding='utf8')
    api = login('proc.anna')
    assert api.upload(path, 'envelope_jsonl').status_code == 200
    run_worker_extraction()
    candidates = api.get('/api/duplicates').json()['candidates']
    assert any({c['left']['source_id'], c['right']['source_id']} == {'OLDEST', 'NEWEST'} for c in candidates)
