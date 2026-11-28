"""Compare complete variable records and static evidence between native scans."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecra.scan_store import EvidenceProvider


def checksum(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def indexed(rows, key):
    result = {}
    for row in rows:
        identity = row[key]
        if identity in result:
            raise ValueError(f'Duplicate {key}: {identity}')
        result[identity] = row
    return result


def compare(left, right):
    providers = [EvidenceProvider(p / 'scan.db') for p in (left, right)]
    for provider in providers:
        provider.validate(deep=True)
    a, b = (provider.load('facts') for provider in providers)
    old, new = (indexed(f['variables'], 'symbol_id') for f in (a, b))
    changes = []
    for symbol in sorted(old.keys() & new.keys()):
        before, after = old[symbol], new[symbol]
        changed = {k: {'before':before.get(k), 'after':after.get(k)}
                   for k in before.keys() | after.keys() if before.get(k) != after.get(k) or (k in before) != (k in after)}
        if changed:
            changes.append(dict(symbol_id=symbol, fields=changed))
    inventory = [dict(symbol_id=s, name=v.get('name'), classification=v.get('static_classification'),
                      before=checksum(v), after=checksum(new[s]) if s in new else None)
                 for s, v in sorted(old.items())]
    datasets = {}
    for name in sorted(set(a) | set(b)):
        datasets[name] = dict(before=checksum(a[name]) if name in a else None,
                              after=checksum(b[name]) if name in b else None)
    tu = []
    for facts in (a, b):
        tu.append([{k:v for k, v in item.items() if k in ('file', 'source_file', 'source', 'parse_status',
                   'status', 'semantic_macros_digest', 'dynamic_predefined_inputs', 'diagnostics')}
                   for item in facts['translation_units']])
    return dict(before=str(left), after=str(right), variable_counts=[len(old),len(new)],
                classification_counts=[dict(Counter(v.get('static_classification') for v in vs.values())) for vs in (old,new)],
                added=sorted(new.keys()-old.keys()), removed=sorted(old.keys()-new.keys()), changed=changes,
                inventory=inventory, tu=tu, tu_status_and_macros_equal=tu[0]==tu[1], datasets=datasets)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    report = compare(args.before, args.after)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
    print(json.dumps({k:len(report[k]) for k in ('added','removed','changed')}))
    raise SystemExit(int(bool(report['added'] or report['removed'] or report['changed'] or not report['tu_status_and_macros_equal'])))
