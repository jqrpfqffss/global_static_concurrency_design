"""Failure storage, transaction boundaries and retry selection in private native scans."""
from collections import Counter
from contextlib import closing, ExitStack
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest.mock import patch

import pytest

from ecra import review_archive
from ecra.common import read_json, write_json
from ecra.human_reviews import ReviewStore
from ecra.report_package import export_report, import_report, sha256
from ecra.review import review_all, validate_result_receipt
from ecra.review_integrity import assert_review_archive
from ecra.scan_persistence import ai_page, append_runtime, archive_audit, runtime
from ecra.scan_store import EvidenceProvider, publish_scan
from tests.review_fixtures import mock_runtime
from tests.test_review_contract import answer_for


FID = 'GS-017cde26380baaf4'
SOURCE = 'src_tmfc/adapter/adapter_para_eeprom.c'
VARIABLE = 'g_adaptvalvePara'


def make_scan(root, count):
    out = root/'data/scans/private'
    variables, findings = [], []
    for i in range(count):
        name = VARIABLE if i == 0 else f'var{i}'
        fid = FID if i == 0 else f'F{i:03}'
        variables.append(dict(symbol_id=name, name=name, qualified_name=name, definition_file=SOURCE,
                              definition_line=46, static_classification='SUSPECT'))
        findings.append(dict(finding_id=fid, symbol_id=name, variable_name=name, static_classification='SUSPECT',
                             accesses=[]))
    source = '\n'*45+'int '+', '.join(row['name'] for row in variables)+';\n'
    publish_scan(out/'scan.db', dict(variables=variables, contexts=[], functions=[], calls=[]),
                 dict(findings=findings, coverage={}, limitations=[]), scan_id=out.name, project_id='fixture',
                 provenance=dict(archived_sources=[dict(file=SOURCE,text=source,sha256=hashlib.sha256(source.encode()).hexdigest())]))
    metadata = EvidenceProvider(out/'scan.db').metadata()
    ReviewStore(out/'reviews.db', metadata)
    write_json(out/'manifest.json', dict(metadata, format='ECRA_LOCAL_SCAN', scan_sha256=sha256(out/'scan.db')))
    append_runtime(out, {}, [dict(finding_id=f['finding_id'], state='PENDING', static_classification='SUSPECT')
                             for f in findings])
    return out


def run(out, model, *, mode='review-resume', workers=1, selected=None, on_result=None, progress=lambda _: None):
    provider = EvidenceProvider(out/'scan.db')
    settings = dict(enabled=True, retries=0, workers=workers)
    if selected is not None:
        settings['finding_ids'] = selected
    with mock_runtime(['synthetic-test-executor']), patch('ecra.review.execute', side_effect=model):
        return review_all(out.parent.parent, out, dict(review=settings, analysis={}), {}, provider.load('report'),
                          'fixed', mode=mode, on_result=on_result, progress=progress)


def answer(argv, *, stdout_path, language_failure=False, **options):
    fid = stdout_path.name.split('.')[0]
    variable = VARIABLE if fid == FID else 'var'+str(int(fid[1:]))
    value = answer_for(fid=fid, variable=variable)
    value['evidence'] = [dict(file=SOURCE, line=46, claim='已核对变量定义。') for _ in range(3)]
    if language_failure:
        value['evidence'][2]['claim'] = 'The interrupt updates the shared value.'
    return subprocess.CompletedProcess(argv, 0, json.dumps(value, ensure_ascii=False), '')


def fail(argv, **options):
    return subprocess.CompletedProcess(argv, 1, 'unused partial output', 'fixture provider failed')


def recover(out):
    targets = EvidenceProvider(out/'scan.db').load('report')['findings']
    return review_archive.reconcile_reviews(out.parent.parent, out, targets, runtime(out)['reviews'], 'fixed')


def test_language_failure_then_failed_only_retry_and_package(tmp_path):
    out = make_scan(tmp_path, 2)
    seen = []
    def model(argv, **options):
        failed = options['stdout_path'].name.startswith(FID+'.')
        if failed:
            seen.append(options['stdout_path'].name)
        return answer(argv, language_failure=failed, **options)

    static = sha256(out/'scan.db')
    db = EvidenceProvider(out/'scan.db')
    human = ReviewStore(out/'reviews.db', db.metadata())
    human.append(VARIABLE, db.fingerprint(VARIABLE), decision='NEED_MORE_EVIDENCE', reviewer='fixture')
    history = human.history()
    failed, done = run(out, model)
    assert len(seen) == failed['attempt_count'] == 3
    assert failed['state'] == 'TECH_FAILED' and failed['error_type'] == 'ReviewExecutionError'
    assert failed['failure_stage'] == 'LANGUAGE_FIX' and 'evidence.2.claim' in failed['error']
    assert not {'archived_files','attempts','execution','packet_file','prompt_file','answer'} & failed.keys()
    with pytest.raises(ValueError, match='复核账本'):
        review_archive.archive_receipt(out, out/'review'/(FID+'.result.json'), failed)
    with pytest.raises(ValueError, match='没有可归档的执行原件'):
        review_archive.archive_review_files(out, failed)
    assert not list((out/'review').glob(FID+'.*'))
    assert set(p.name for p in (out/'evidence').iterdir()) == {
        *(v['sha256'] for v in done['archived_files'].values()), sha256(review_archive.archived_file(out, 'F001.result.json', 'F001'))}
    page = ai_page(out, finding_id=FID)
    item, = page['items']
    assert (item['name'], item['symbol_id'], item['definition_file'], item['definition_line']) == (VARIABLE, VARIABLE, SOURCE, 46)
    assert item['error'] == failed['error'] and page['retry_failed_count'] == 1

    package = tmp_path/'failure.ecra-report'
    export_report(out, package)
    imported = import_report(package, tmp_path/'offline')
    restored = tmp_path/'offline/scans'/imported['scan_id']
    restored_static = sha256(restored/'scan.db')  # SQLite backup may change header counters.
    assert EvidenceProvider(restored/'scan.db').metadata() == db.metadata()
    assert runtime(restored)['reviews'] == [failed, done]
    assert ReviewStore(restored/'reviews.db', db.metadata()).history() == history
    assert ai_page(restored)['progress'] == dict(total=2, done=1, tech_failed=1, pending=0)
    assert_review_archive(db.load('report'), [failed, done], restored/'review')
    retry_packets = []
    def retry(argv, **options):
        packet = Path(argv[argv.index('--file')+1])
        retry_packets.append(read_json(packet)['finding_id'])
        assert packet.name != seen[0] and options['input']
        return answer(argv, **options)
    fixed, untouched = run(restored, retry, mode='review-failed')
    assert retry_packets == [FID] and fixed['state'] == 'DONE' and untouched == done
    assert sha256(restored/'scan.db') == restored_static and sha256(out/'scan.db') == static
    assert ReviewStore(restored/'reviews.db', db.metadata()).history() == history


def test_one_hundred_consecutive_failures_clean_before_next_item(tmp_path):
    out = make_scan(tmp_path, 100)
    checkpoints = []
    def checkpoint(rows):
        fid = rows[-1]['finding_id']
        assert not list((out/'review').glob(fid+'.*'))
        with closing(sqlite3.connect(out/'reviews.db')) as conn:
            assert conn.execute("SELECT count(*) FROM ai_events WHERE state='TECH_FAILED'").fetchone()[0] == len(rows)
        checkpoints.append(fid)
        if len(rows) in {1, 50, 100}:
            archive_audit(out)
            assert len(list((out/'evidence').iterdir())) == 1  # Only the global audit index.
    rows = run(out, fail, on_result=checkpoint)
    assert len(set(checkpoints)) == len(rows) == 100
    assert ai_page(out)['progress'] == dict(total=100, done=0, tech_failed=100, pending=0)
    retried = []
    def again(argv, **options):
        retried.append(read_json(argv[argv.index('--file')+1])['finding_id'])
        return fail(argv, **options)
    second = run(out, again, mode='review-failed', workers=4)
    assert Counter(retried) == Counter(checkpoints)
    assert all(r['state'] == 'TECH_FAILED' and r['attempt_count'] == 1 for r in second)
    assert len(list((out/'evidence').iterdir())) == 1


def test_mixed_eight_workers_and_done_history_survive(tmp_path):
    out = make_scan(tmp_path, 100)
    provider = EvidenceProvider(out/'scan.db')
    ids = [f['finding_id'] for f in provider.load('report')['findings']]
    failed_ids = set(ids[60:90])
    def mixed(argv, **options):
        fid = read_json(argv[argv.index('--file')+1])['finding_id']
        return (fail if fid in failed_ids else answer)(argv, **options)
    folder = out/'review'
    folder.mkdir(exist_ok=True)
    pending = folder/(ids[-1]+'.not-owned.prompt.txt')
    pending.write_bytes(b'pending fixture')
    first = run(out, mixed, selected=ids[:90], workers=8)
    assert ai_page(out)['progress'] == dict(total=100, done=60, tech_failed=30, pending=10)
    for row in first[:60]:
        validate_result_receipt(tmp_path, folder, row, row['finding_id'], 'fixed', 'SUSPECT')
    assert all(not list(folder.glob(fid+'.*')) for fid in failed_ids)
    calls = []
    def retry(argv, **options):
        calls.append(read_json(argv[argv.index('--file')+1])['finding_id'])
        return answer(argv, **options)
    second = run(out, retry, mode='review-failed', workers=4)
    assert Counter(calls) == Counter(failed_ids)
    assert first[:60] == second[:60] and first[90:] == second[90:]
    assert pending.read_bytes() == b'pending fixture'
    failed = run(out, fail, mode='review', selected=[FID])[0]
    assert failed['attempt_count'] == 1 and 'previous_reviews' not in failed
    previous, = ai_page(out, finding_id=FID)['items'][0]['previous_reviews']
    assert previous['answer'] == first[0]['answer']
    validate_result_receipt(tmp_path, folder, first[0], FID, 'fixed', 'SUSPECT')


@pytest.mark.parametrize('stage', ['sealed-temp','before-commit','after-commit','during-cleanup'])
def test_hard_exit_at_failure_publication(tmp_path, stage):
    out = make_scan(tmp_path, 1)
    child = subprocess.run([sys.executable, '-m', 'tests.test_failed_review_retention', str(out), stage],
                           capture_output=True, timeout=90)
    assert child.returncode == 42, child.stderr
    before, = runtime(out)['reviews']
    assert before['state'] == ('PENDING' if stage in {'sealed-temp','before-commit'} else 'TECH_FAILED')
    assert list((out/'review').glob(FID+'.*.execution.json*'))
    recovered, = recover(out)
    assert recovered['state'] == 'TECH_FAILED' and recovered['attempt_count'] == 1
    assert not list((out/'review').glob(FID+'.*'))
    assert recover(out) == [recovered]
    with closing(sqlite3.connect(out/'reviews.db')) as conn:
        assert conn.execute("SELECT count(*) FROM ai_events WHERE state='TECH_FAILED'").fetchone() == (1,)
        assert conn.execute('PRAGMA integrity_check').fetchone() == ('ok',)


def test_locked_sqlite_commit_preserves_intent_and_files(tmp_path):
    out = make_scan(tmp_path, 1)
    from ecra.scan_persistence import commit_review_result
    def locked(conn, ordinal, row):
        conn.execute('PRAGMA busy_timeout=1')
        with closing(sqlite3.connect(out/'reviews.db')) as other:
            other.execute('BEGIN IMMEDIATE')
            return commit_review_result(conn, ordinal, row)
    with patch('ecra.scan_persistence.commit_review_result', side_effect=locked), pytest.raises(sqlite3.OperationalError, match='locked'):
        run(out, fail, on_result=lambda _: pytest.fail('uncommitted result reported'))
    assert runtime(out)['reviews'][0]['state'] == 'PENDING'
    assert list((out/'review').glob('*.jsonl')) and list((out/'review').glob('*.input.json'))
    assert recover(out)[0]['state'] == 'TECH_FAILED'
    assert not list((out/'review').glob(FID+'.*'))


def test_pause_retry_preserves_unstarted_failures_and_done(tmp_path):
    out = make_scan(tmp_path, 4)
    def first(argv, **options):
        return (answer if options['stdout_path'].name.startswith('F003.') else fail)(argv, **options)
    original = run(out, first)
    def stop_after_one(_):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        run(out, answer, mode='review-failed', on_result=stop_after_one)
    paused = runtime(out)['reviews']
    assert paused[0]['state'] == 'DONE' and paused[1:] == original[1:]
    assert ai_page(out)['progress'] == dict(total=4, done=2, tech_failed=2, pending=0)
    def interrupt(argv, **options):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        run(out, interrupt, mode='review-failed')
    page = ai_page(out)
    assert page['progress'] == dict(total=4, done=2, tech_failed=1, pending=1)
    assert page['retry_failed_count'] == 2
    finished = run(out, answer, mode='review-failed')
    assert finished[0] == paused[0] and finished[-1] == original[-1]
    assert [r['attempt_count'] for r in finished[1:3]] == [2, 2]


def test_historical_failure_duplicate_requires_a_resolvable_immutable_original(tmp_path):
    from ecra import garbage_collection as gc
    from ecra.review_integrity import set_review_state
    out = make_scan(tmp_path, 1)
    folder = out/'review'
    folder.mkdir()
    stem = FID+'.20261101T120000000000-01234567'
    log = folder/(stem+'.attempt1.ANALYZE.jsonl')
    error = folder/(stem+'.attempt1.ANALYZE.stderr.txt')
    log.write_bytes(b'historical failed provider output')
    error.write_bytes(b'only remaining historical copy')
    ref = review_archive.archive_object(out, log)
    audit = dict(version=1, files={'review/'+log.name: ref})
    index = review_archive.archive_object(out, json.dumps(audit).encode())
    write_json(out/'manifest.json', dict(read_json(out/'manifest.json'), audit_indices=[index['sha256']]))
    attempt = dict(stdout_file=log.name, stdout_sha256=ref['sha256'],
                   stderr_file=error.name, stderr_sha256=sha256(error))
    row = set_review_state(dict(finding_id=FID, scan_fingerprint='fixed', static_classification='SUSPECT',
                                receipt_version=1, error='旧版执行异常', failure_stage='ANALYZE',
                                attempts=[attempt], execution=attempt, attempt_count=1), 'TECH_FAILED')
    review_archive.write_receipt(folder/(FID+'.result.json'), row)
    append_runtime(out, {}, [row])
    data = out.parent.parent
    plan = gc.preview(data)
    assert [Path(item['relative']).name for item in plan['items']] == [log.name]
    gc.quarantine(data, plan['id'])
    gc.purge(data, plan['id'])
    assert not log.exists() and error.is_file()
    assert sha256(out/'evidence'/ref['sha256']) == ref['sha256']
    assert runtime(out)['reviews'] == [row]
    projected, = ai_page(out)['items']
    assert projected['error'] == row['error'] and 'execution' not in projected


def test_preparation_failure_does_not_fabricate_attempt_or_support_files(tmp_path):
    out = make_scan(tmp_path, 1)
    with patch('ecra.native_review_packet.build_packet', side_effect=OSError(28, 'disk full')):
        row, = run(out, lambda *a, **kw: pytest.fail('model was not reached'))
    assert row['failure_stage'] == 'prepare' and row['attempt_count'] == 0
    assert 'disk full' in row['error'] and not list((out/'review').glob(FID+'.*'))


def test_full_diagnostic_volume_after_commit_does_not_stop_next_worker(tmp_path):
    out = make_scan(tmp_path, 2)
    def diagnostic(path, value, **kwargs):
        if path.name == 'opencode-capabilities.json' and path.exists():
            raise OSError(28, 'diagnostic volume full')
        return write_json(path, value, **kwargs)
    notices = []
    resolve = review_archive.local_name
    def old_export(folder, name):
        if name == FID+'.input.json':
            raise KeyError('invalid historical manual export')
        return resolve(folder, name)
    with patch('ecra.review.write_json', side_effect=diagnostic), patch.object(review_archive, 'local_name', old_export):
        rows = run(out, fail, on_result=lambda saved: notices.append(saved[-1]['finding_id']))
    assert [row['finding_id'] for row in rows] == notices
    assert all(row['state'] == 'TECH_FAILED' for row in rows)
    assert not list((out/'review').glob('*.jsonl'))


def test_wrong_failure_identity_and_tampered_base_preserve_work(tmp_path):
    out = make_scan(tmp_path, 1)
    with patch('ecra.scan_persistence.commit_review_result', side_effect=OSError('commit unavailable')), pytest.raises(OSError):
        run(out, fail)
    journal, = (out/'review').glob('*.execution.json')
    saved = read_json(journal)
    wrong = dict(saved['failure_receipt'], review_request='0'*32)
    validate = validate_result_receipt
    for key, value in [('finding_id', 'another'), ('scan_fingerprint', 'other'), ('state', 'DONE'), ('attempt_count', -1)]:
        with pytest.raises(ValueError):
            validate(tmp_path, out/'review', dict(wrong, **{key: value}), FID, 'fixed', 'SUSPECT')
    altered = dict(saved, work_owner=dict(saved['work_owner'], request='0'*32), failure_receipt=wrong)
    write_json(journal, altered)
    assert recover(out)[0]['state'] == 'PENDING' and journal.is_file()
    write_json(journal, dict(saved, failure_receipt=dict(saved['failure_receipt'], error='changed')))
    assert recover(out)[0]['state'] == 'PENDING' and journal.is_file()
    write_json(journal, saved)
    assert recover(out)[0]['state'] == 'TECH_FAILED'


def test_studio_restart_reaps_only_published_rounds(tmp_path):
    import time
    from fastapi.testclient import TestClient
    from ecra.studio.server import create_app
    out = make_scan(tmp_path, 2)
    with patch('ecra.review_archive.release_failure_work'):
        run(out, fail, selected=[FID])
        with patch('ecra.scan_persistence.commit_review_result', side_effect=OSError('not committed')), pytest.raises(OSError):
            run(out, fail, selected=['F001'])
    folder = out/'review'
    initial = runtime(out)['reviews']
    assert list(folder.glob(FID+'.*.jsonl')) and list(folder.glob('F001.*.jsonl'))
    with TestClient(create_app(out.parent.parent)):
        until = time.monotonic()+20
        while list(folder.glob(FID+'.*.execution.json')) and time.monotonic()<until:
            time.sleep(.05)
    assert not list(folder.glob(FID+'.*')) and list(folder.glob('F001.*.jsonl'))
    assert runtime(out)['reviews'] == initial


def test_success_after_compact_failure_exposes_the_original_done_history(tmp_path):
    out = make_scan(tmp_path, 1)
    original, = run(out, answer)
    failed, = run(out, fail, mode='review')
    restored, = run(out, answer, mode='review-failed')
    assert (original['state'], failed['state'], restored['state']) == ('DONE', 'TECH_FAILED', 'DONE')
    previous, = ai_page(out, finding_id=FID)['items'][0]['previous_reviews']
    assert previous['answer'] == original['answer'] and previous['execution'] == original['execution']
    assert 'previous_reviews' not in failed


@pytest.mark.skipif(os.name != 'nt', reason='requires Windows sharing violations')
def test_locked_failed_stream_survives_successful_retry_without_archival(tmp_path):
    out = make_scan(tmp_path, 2)
    with ExitStack() as held:
        locked = []
        def model(argv, **options):
            path = options['stdout_path']
            if path.name.startswith(FID+'.'):
                held.enter_context(path.open('rb'))
                locked.append(path)
                return fail(argv, **options)
            return answer(argv, **options)
        messages = []
        failed, done = run(out, model, workers=2, progress=messages.append)
        assert failed['state'] == 'TECH_FAILED' and done['state'] == 'DONE'
        assert any('待补偿清理' in message for message in messages)
        assert locked[0].exists()
        fixed, other = run(out, answer, mode='review-failed')
        assert other == done and fixed['state'] == 'DONE'
        assert locked[0].name not in fixed['archived_files']
    assert recover(out) == [fixed, done] and not locked[0].exists()


if __name__ == '__main__':
    from ecra.scan_persistence import commit_review_result
    out, stage = Path(sys.argv[1]), sys.argv[2]
    def commit(conn, ordinal, row):
        if stage == 'sealed-temp':
            journal, = (out/'review').glob('*.execution.json')
            journal.replace(journal.with_suffix('.json.tmp'))
            os._exit(42)
        if stage == 'before-commit':
            os._exit(42)
        commit_review_result(conn, ordinal, row)
        if stage == 'after-commit':
            os._exit(42)
    unlink = Path.unlink
    def interrupt(path, **kwargs):
        unlink(path, **kwargs)
        if stage == 'during-cleanup' and path.suffix == '.jsonl':
            os._exit(42)
    with patch('ecra.scan_persistence.commit_review_result', side_effect=commit), patch.object(Path, 'unlink', interrupt):
        run(out, fail)
