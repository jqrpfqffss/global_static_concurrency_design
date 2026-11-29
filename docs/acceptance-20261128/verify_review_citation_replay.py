"""Replay a real misplaced RMW citation against the original receipt and a newly constructed packet."""
import argparse
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'scan', 'project', 'evidence'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--finding-id', required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.engine.resolve(strict=True)))
    from ecra.native_review_packet import build_packet
    from ecra.review import parse_answer, verify_receipt
    from ecra.review_archive import review_original
    from ecra.review_contract import RMWFactConflictError
    from ecra.review_packet import validation_packet
    from ecra.review_sources import ArchivedSources, source_scope
    from ecra.scan_persistence import runtime
    from ecra.scan_store import EvidenceProvider

    scan = args.scan.resolve(strict=True)
    project = args.project.resolve()
    database = scan/'scan.db'
    row, = (r for r in runtime(scan)['reviews'] if r['finding_id'] == args.finding_id)
    answer = verify_receipt(project, scan/'review', row)
    execution = row['execution']
    original = review_original(scan/'review', row['archived_files'], execution['packet_file'], execution['packet_sha256'])
    previous = validation_packet(original)['unprotected_rmw_pair']
    updated = build_packet(database, project, args.finding_id,
                           facts_path=str(database), shared_path=str(database), report_path=str(database))
    selected = updated['unprotected_rmw_pair']
    summary = dict(passed=False, engine=str(args.engine), scan=str(scan), finding=args.finding_id,
                   original_packet=execution['packet_sha256'], original_answer=execution['stdout_sha256'],
                   archive_verdict=answer['status'], old_version=previous.get('proof_version'),
                   current_version=selected['proof_version'], static_sites=selected['sites'])
    assert {k:v for k,v in selected.items() if k != 'proof_version'} == {
        k:v for k,v in previous.items() if k != 'proof_version'}
    try:
        with source_scope(ArchivedSources(project, EvidenceProvider(database))):
            parse_answer(json.dumps(answer, ensure_ascii=False), args.finding_id, project, packet=updated)
    except RMWFactConflictError as exc:
        summary.update(passed=True, new_outcome='RMW_FACT_CHALLENGE', reason=str(exc))
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    with args.evidence.open('x', encoding='utf8') as stream:
        json.dump(summary, stream, indent=2, ensure_ascii=False)
    return int(not summary['passed'])


if __name__ == '__main__':
    raise SystemExit(main())
