"""Reproduce selection/consumer counts from real C extraction, without a model call."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
parent = ROOT/'workspace/data-roots'
parent.mkdir(parents=True, exist_ok=True)
work = Path(tempfile.mkdtemp(prefix='direct-sample-', dir=parent))
(work/'tmp').mkdir(); (work/'data').mkdir()
tempfile.tempdir = str(work/'tmp')
for key in ('TEMP','TMP','SQLITE_TMPDIR'):
    os.environ[key] = str(work/'tmp')
os.environ['ECRA_DATA_ROOT'] = str(work/'data')

from tests.test_diff_direct_selection import DirectSelectionTests
from ecra.review_integrity import review_targets
from ecra.review import review_all
from ecra.html_report import write_html
from ecra.studio.excel import rows, spec

case = DirectSelectionTests()
case.setUp()
try:
    source = ('struct S{int read,written,spare;}state;int source=1,indirect,untouched;'
        + ''.join(f'int g{i};void F{i}(void){{for(int j=0;j<1;j++)g{i}++;}}' for i in range(12))
        + 'void Copy(void){indirect=source;}void Other(void){untouched++;state.spare++;}'
        + 'void SysTick_Handler(void){state.written++;' + ''.join(f'F{i}();' for i in range(12)) + '}'
        + 'void main(void){for(int j=0;j<1;j++)state.written=state.read;SysTick_Handler();Copy();Other();}')
    changed = source.replace('source=1','source=2').replace('state.written=state.read','state.written=state.read+1')
    diff = case.delta({'a.c':source}, {'a.c':changed}, [dict(status='M',new_path='opaque.h')])
    _, query = case.archive()
    html = case.root/'html'; html.mkdir(); write_html(html, case.hf, case.hr, [])
    from html.parser import HTMLParser
    class InventoryRows(HTMLParser):
        depth = 0
        count = 0
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == 'table' and (self.depth or attrs.get('id') == 'inventory-table'):
                self.depth += 1
            if tag == 'tr' and self.depth == 1 and attrs.get('id'):
                self.count += 1
        def handle_endtag(self, tag):
            if tag == 'table' and self.depth:
                self.depth -= 1
    inventory = InventoryRows(); inventory.feed((html/'index.html').read_text('utf-8'))
    previous = [row for row in diff['object_accounting'] if row['impact_class'] != 'EXCLUDED']
    previous_ids = {row['symbol_id'] for row in previous}
    queue_dir = case.root/'queue'; queue_dir.mkdir()
    queue = review_all(case.root, queue_dir, dict(review=dict(enabled=False,prepare_packets=False)),
                       case.hf, case.hr, 'fixture', progress=lambda _:None)
    result = dict(
        before=dict(selected_rows=len(previous), selected_objects=sum(not r['container'] for r in previous),
            selected_containers=sum(r['container'] for r in previous),
            conservative_rows=sum(r['impact_class']=='UNCERTAIN' for r in diff['object_accounting']),
            review_candidates=sum(f.get('symbol_id') in previous_ids for f in case.hr['findings'])),
        after={key:diff[key] for key in ('selected_row_count','selected_object_count','selected_container_count',
            'selected_impact_counts','selected_static_counts','impact_counts','identified_object_count','container_count')},
        full_ledger_rows=len(diff['object_accounting']), conservative_rows=len(diff['conservative_objects']),
        intersection=len(set(diff['selected_symbol_ids']) & set(diff['conservative_symbol_ids'])),
        review_candidates=len(review_targets(case.hr)), deduplicated_queue_tasks=len({r['finding_id'] for r in queue}),
        external_model_calls=0,
        consumer_rows=dict(studio=query.current_summary(diff='selected')['total'],
            api_selected=query.symbols(diff='selected')['total'], api_direct=query.symbols(diff='direct')['total'],
            diff_changes=query.diff_changes('objects')['total'], html=inventory.count,
            excel=len(list(rows(query,spec({}))))),
        selected=[(r['name'],r['impact_class'],r['container']) for r in diff['comparison_objects']],
        source_before=source, source_after=changed)
    assert len(set(result['consumer_rows'].values())) == 1, result['consumer_rows']
    assert result['consumer_rows']['studio'] == diff['selected_row_count']
    destination = work/'counts.json'
    destination.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if not k.startswith('source_')},indent=2,ensure_ascii=False))
    print('Evidence:', destination)
finally:
    case.doCleanups()
