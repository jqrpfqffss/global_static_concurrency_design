"""Compare published native archive indexes without materializing either full graph."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


def read_json(path):
    return json.loads(path.read_text('utf-8-sig'))


def archive(path):
    manifest = read_json(path/'manifest.json')
    if manifest.get('state') != 'STATIC_VALIDATED':
        raise ValueError(f'Archive has no published static result: {path}')
    database = path/'scan.db'
    with closing(sqlite3.connect(database.resolve().as_uri()+'?mode=ro&immutable=1', uri=True)) as db:
        db.row_factory = sqlite3.Row
        sid, = db.execute('SELECT scan_id FROM scans').fetchone()
        if sid != manifest['scan_id']:
            raise ValueError(f'Archive binding differs from its manifest: {path}')
        symbols = {r['symbol_id']: dict(r) for r in db.execute(
            'SELECT s.symbol_id,s.name,s.static_classification,s.resource_kind,s.definition_file,'
            's.definition_line,s.analysis_coverage,n.hash AS record_hash FROM symbols s '
            'JOIN nodes n ON n.id=s.node ORDER BY s.symbol_id')}
        evidence = {}
        for row in db.execute("SELECT dataset,relation,COUNT(*) AS count FROM records GROUP BY dataset,relation"):
            evidence[(row['dataset'],row['relation'])] = row['count']
    closure = read_json(path/'input_closure.json')
    units = {}
    for unit in closure['units']:
        filename = unit['source_file']
        ident = unit['tu_id']
        # One source file may legitimately have several compilation variants.
        units[(filename, ident)] = dict(source_file=filename,tu_id=ident,
            arguments=unit.get('arguments'),original_arguments=unit.get('original_arguments'),
            parse_status=unit.get('parse_status'),dynamic_predefined_inputs=unit.get('dynamic_predefined_inputs'),
            preprocessor=closure['preprocessor_signatures'].get(ident),
            dependencies=closure['dependency_sets'].get(ident))
    if len(units) != len(closure['units']):
        raise ValueError(f'Duplicate translation-unit identity in {path}')
    return dict(path=str(path), manifest=manifest, symbols=symbols, records=evidence,
                units=units, inputs=read_json(path/'input_manifest.json'), environment=closure['environment'])


def compare(first, second):
    a, b = (archive(p) for p in (first, second))
    sa, sb = a['symbols'], b['symbols']
    ids = sorted(sa.keys() | sb.keys())
    inventory = []
    for sid in ids:
        before, after = sa.get(sid), sb.get(sid)
        changes = ({k: [before.get(k), after.get(k)] for k in before.keys() | after.keys() if before.get(k)!=after.get(k)}
                   if before is not None and after is not None else None)
        inventory.append(dict(symbol_id=sid, before=before, after=after, changed_fields=changes))
    ua, ub = a['units'], b['units']
    units = []
    for key in sorted(ua.keys() | ub.keys()):
        old, new = ua.get(key), ub.get(key)
        fields = sorted(k for k in old.keys() | new.keys() if old.get(k)!=new.get(k)) if old and new else None
        units.append(dict(identity=key, changed_fields=fields, before=old, after=new))
    ia, ib = a['inputs'], b['inputs']
    sources = [dict(path=k, before=ia.get(k), after=ib.get(k)) for k in sorted(ia.keys() | ib.keys())
               if ia.get(k)!=ib.get(k)]
    return dict(archives=[a['path'],b['path']], manifest_bindings=[a['manifest'],b['manifest']],
                symbol_counts=[len(sa),len(sb)],counts_by_class=[dict(Counter(v['static_classification'] for v in graph.values())) for graph in (sa,sb)],
                added=[s for s in ids if s not in sa], removed=[s for s in ids if s not in sb],
                changed=[i['symbol_id'] for i in inventory if i['changed_fields']],inventory=inventory,
                record_counts=[{'/'.join(k):v for k,v in x['records'].items()} for x in (a,b)],
                units=units, unit_counts=[len(ua),len(ub)], input_manifest_changes=sources,
                environment_digests=[digest(a['environment']),digest(b['environment'])],
                meaning='An identical per-symbol node hash includes the full stored symbol. Translation-unit commands, macros and dependency hashes are retained; this index comparison alone does not establish equivalent build inputs or access and call graphs.')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for n in ('before','after','output'):
        p.add_argument(n,type=Path)
    args = p.parse_args()
    result = compare(args.before,args.after)
    with args.output.open('x',encoding='utf-8') as stream:
        json.dump(result,stream,ensure_ascii=False,separators=(',',':'))
    print(json.dumps({k:(len(result[k]) if k in ('added','removed','changed') else result[k])
                      for k in ('symbol_counts','unit_counts','added','removed','changed')}))
