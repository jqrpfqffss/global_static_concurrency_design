"""Replay archived OpenCode summary responses and verify every non-summary field and source citation."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


def digest(path):
    with path.open('rb') as stream:
        checksum = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(block)
    return checksum.hexdigest()


def verify(args):
    sys.path.insert(0, str(args.engine.resolve(strict=True)))
    from ecra.review import collect_evidence, parse_answer, parse_answer_object
    from ecra.review_archive import archived_file
    from ecra.review_packet import validation_packet
    from ecra.review_sources import ArchivedSources, source_scope
    from ecra.review_summary import apply_summary_response, summary_issues, SummaryValidationError
    from ecra.scan_persistence import ai_page, runtime
    from ecra.scan_store import EvidenceProvider

    scan = args.scan.resolve(strict=True)
    project = args.project.resolve(strict=True)
    database = scan / 'scan.db'
    source_hash = digest(database)
    original_rows = runtime(scan)['reviews']
    names = {item['finding_id']: item['name'] for item in ai_page(scan)['items']}
    lines = (project / 'main.c').read_text('utf8').splitlines()
    rows = []
    for key in args.finding_id:
        row, = [r for r in original_rows if r['finding_id'] == key]
        assert row['state'] == 'TECH_FAILED'
        analyze = next(a for a in row['attempts'] if a['stage'] == 'ANALYZE')
        repair = next(a for a in row['attempts'] if a['stage'] == 'SUMMARY_FIX')

        def original(attempt, stream):
            path = Path(archived_file(scan, attempt[stream + '_file'], key))
            assert digest(path) == attempt[stream + '_sha256']
            return path

        packet = validation_packet(original(analyze, 'packet'))
        with source_scope(ArchivedSources(project, EvidenceProvider(database))):
            base = parse_answer(original(analyze, 'stdout').read_text('utf8'), key, project, packet=packet)
            patch = parse_answer_object(original(repair, 'stdout').read_text('utf8'), key)
            assert set(patch) == {'summary'} and base['status'] in {'CONFIRMED', 'LIKELY'}
            expected = {i for i, text in enumerate(lines, 1) if text.strip() == '++' + names[key] + ';'}
            cited = {s['line'] for s in base['evidence'] if (project / s['file']).resolve() == project / 'main.c'}
            assert len(expected) == 2 and expected <= cited
            settings = row['summary_validation']['settings']
            result = dict(finding=key, variable=names[key], status=base['status'], original_state=row['state'],
                          packet=analyze['packet_sha256'], original=analyze['stdout_sha256'],
                          patch=repair['stdout_sha256'], source_lines=sorted(cited), expected_lines=sorted(expected))
            try:
                merged = apply_summary_response(base, patch, settings, names[key])
            except SummaryValidationError as error:
                assert args.expect == 'rejected' and str(error) == 'summary 句尾不完整，须以中文句末标点结束'
                result.update(outcome='rejected', error=str(error))
            else:
                assert args.expect == 'accepted'
                assert merged == dict(base, summary=patch['summary'])
                assert not summary_issues(merged, settings, names[key])
                assert collect_evidence(project, merged) == collect_evidence(project, base)
                result.update(outcome='accepted', unchanged_non_summary_fields=sorted(set(base) - {'summary'}),
                              provider_summary=merged['summary'])
            rows.append(result)
    assert digest(database) == source_hash and runtime(scan)['reviews'] == original_rows
    proof = dict(engine=str(args.engine.resolve()), scan=str(scan), static_sha256=source_hash,
                 zip_sha256=args.zip_sha256, expectation=args.expect, rows=rows,
                 original_history_unchanged=True, passed=True)
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    with args.evidence.open('x', encoding='utf8') as receipt:
        json.dump(proof, receipt, ensure_ascii=False, indent=2)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('engine', 'scan', 'project', 'evidence'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--finding-id', action='append', required=True)
    parser.add_argument('--expect', choices=('rejected', 'accepted'), required=True)
    parser.add_argument('--zip-sha256')
    verify(parser.parse_args())
