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


def differing_fields(old, new, path=()):
    if old == new:
        return
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(old.keys() | new.keys()):
            if key not in old or key not in new:
                yield path+(key,), old.get(key), new.get(key), 'field added or removed'
            else:
                yield from differing_fields(old[key], new[key], path+(key,))
    elif isinstance(old, list) and isinstance(new, list) and len(old)==len(new):
        for i,(first,second) in enumerate(zip(old,new)):
            yield from differing_fields(first, second, path+(i,))
    else:
        yield path,old,new,None


def environment_reason(dataset, path, old, new, aliases):
    if not aliases or not isinstance(old,str) or not isinstance(new,str):
        return None
    if dataset=='translation_units' and path in (('directory',),('ecra_build_root',)):
        try:
            owners=[Path((Path(value)/'.ecra-build-owner').read_text('utf-8').strip()).resolve(strict=True)
                    for value in (old,new)]
        except (OSError, ValueError):
            return None
        if owners==[aliases[0].resolve()]*2:
            return 'same verified firmware; independent owned CMake build directories'
    allowed=(dataset=='translation_units' and path and path[0] in
             ('arguments','original_arguments','removed_arguments') or
             dataset=='functions' and path and path[-1]=='type' and '(unnamed at ' in old)
    if allowed:
        for names in ((str(aliases[0]),str(aliases[1])),(aliases[0].as_posix(),aliases[1].as_posix())):
            if names[0] in old and names[1] in new and old.replace(names[0],'$FIRMWARE')==new.replace(names[1],'$FIRMWARE'):
                return 'same verified source junction target; identical remaining spelling'
    return None


def compare(left, right, aliases=None):
    if aliases and aliases[0].resolve(strict=True)!=aliases[1].resolve(strict=True):
        raise ValueError('The proposed firmware aliases resolve to different inputs')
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
    field_differences=[]
    for name in sorted(set(a) | set(b)):
        datasets[name] = dict(before=checksum(a[name]) if name in a else None,
                              after=checksum(b[name]) if name in b else None)
        if datasets[name]['before']==datasets[name]['after']:
            continue
        first,second=a.get(name),b.get(name)
        if name == 'unknowns' and isinstance(first, list) and isinstance(second, list):
            # Classification looks these up by their fields. Preserve duplicates,
            # list order and both full records in the audit of a pure permutation.
            original = [checksum(item) for item in first]
            current = [checksum(item) for item in second]
            if Counter(original) == Counter(current):
                for index, (before, after) in enumerate(zip(first, second)):
                    if before != after:
                        field_differences.append(dict(dataset=name, path=[index], before=before, after=after,
                            reason='record order only; full original and current record multisets, including duplicates, are identical'))
                continue
        identity={'functions':'function_id','translation_units':'source_file','variables':'symbol_id'}.get(name)
        if identity and isinstance(first,list) and isinstance(second,list):
            first,second=indexed(first,identity),indexed(second,identity)
            if list(first)!=list(second):
                field_differences.append(dict(dataset=name,path=['order'],before=list(first),after=list(second),reason=None))
        for path,before,after,structural in differing_fields(first,second):
            reason=environment_reason(name,path[1:] if identity else path,before,after,aliases) if not structural else None
            field_differences.append(dict(dataset=name,path=path,before=before,after=after,reason=reason))
    tu = []
    for facts in (a, b):
        tu.append([{k:v for k, v in item.items() if k in ('file', 'source_file', 'source', 'parse_status',
                   'status', 'semantic_macros_digest', 'dynamic_predefined_inputs', 'diagnostics')}
                   for item in facts['translation_units']])
    return dict(before=str(left), after=str(right), variable_counts=[len(old),len(new)],
                classification_counts=[dict(Counter(v.get('static_classification') for v in vs.values())) for vs in (old,new)],
                added=sorted(new.keys()-old.keys()), removed=sorted(old.keys()-new.keys()), changed=changes,
                inventory=inventory, tu=tu, tu_status_and_macros_equal=tu[0]==tu[1], datasets=datasets,
                verified_aliases=[str(p) for p in aliases] if aliases else [],
                field_differences=field_differences,unexplained=sum(not row['reason'] for row in field_differences))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--source-aliases', type=Path, nargs=2, metavar=('BEFORE','AFTER'))
    args = parser.parse_args()
    report = compare(args.before, args.after, args.source_aliases)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
    print(json.dumps({k:len(report[k]) for k in ('added','removed','changed')}))
    raise SystemExit(int(bool(report['added'] or report['removed'] or report['changed'] or report['unexplained'] or not report['tu_status_and_macros_equal'])))
