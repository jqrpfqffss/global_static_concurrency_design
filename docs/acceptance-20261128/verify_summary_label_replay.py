"""Replay a retained OpenCode ANALYZE response from a native failed summary repair, without writing to its scan."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'scan', 'project', 'evidence'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--finding', required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.engine.resolve()))
    from ecra.review import parse_answer
    from ecra.review_archive import review_original
    from ecra.review_hash import digest
    from ecra.review_packet import validation_packet
    from ecra.review_sources import ArchivedSources, source_scope
    from ecra.review_summary import locally_labelled_summary, summary_issues, validate_summary
    from ecra.scan_persistence import runtime
    from ecra.scan_store import EvidenceProvider

    scan = args.scan.resolve(strict=True)
    data = runtime(scan)['reviews']
    row = next(item for item in data if item['finding_id'] == args.finding)
    assert row['state'] == 'TECH_FAILED' and row['summary_fix_count'] > 0
    chosen = next(item for item in reversed(row['attempts']) if item['stage'] == 'ANALYZE')
    originals = row.get('archived_files', {})
    out = review_original(scan/'review', originals, chosen['stdout_file'], chosen['stdout_sha256'])
    packet = review_original(scan/'review', originals, chosen['packet_file'], chosen['packet_sha256'])
    params = row['summary_validation']
    provider = EvidenceProvider(scan/'scan.db')
    with source_scope(ArchivedSources(args.project, provider)):
        answer = parse_answer(out.read_text('utf8'), args.finding, args.project, packet=validation_packet(packet),
                              require_quotes=chosen.get('schema_version') == 2)
    old_errors = summary_issues(answer, params['settings'], params['variable_name'])
    updated = locally_labelled_summary(answer, params['settings'], params['variable_name'])
    assert updated is not None and len(old_errors) == 1
    validate_summary(updated, params['settings'], params['variable_name'])
    assert {k:v for k,v in updated.items() if k != 'summary'} == {k:v for k,v in answer.items() if k != 'summary'}
    assert updated['summary'].endswith(answer['summary'])
    assert runtime(scan)['reviews'] == data
    doc = dict(passed=True, scan=str(scan), finding=args.finding, engine=str(args.engine), archived_state=row['state'],
               product_operation='Replay from unchanged failed queue and SHA-verified native model stdout',
               raw_stdout_sha256=hashlib.sha256(out.read_bytes()).hexdigest(), source_answer_digest=digest(answer),
               observed_original_error=old_errors, before_summary=answer['summary'], after_summary=updated['summary'],
               status=updated['status'], citations=updated['evidence'], persisted_queue_unchanged=True)
    assert doc['raw_stdout_sha256'] == chosen['stdout_sha256']
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding='utf8')


if __name__ == '__main__':
    main()
