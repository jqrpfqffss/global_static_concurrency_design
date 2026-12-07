"""Direct selection is evidence-backed, bidirectional and independent of impact."""
import copy
from collections import Counter
from pathlib import Path
import subprocess
import types
import unittest
from unittest.mock import patch

from ecra.common import digest
from ecra.git_diff import compare, summarize, presentation_view, selected_findings
from ecra.diff_impact import classify_impacts
from ecra.diff_selection import SELECTION_SCOPE, selection_status, require_direct
from ecra.human_reviews import ReviewStore
from ecra.scan_store import EvidenceProvider, publish_scan
from ecra.report_package import sha256
from ecra.review_integrity import review_targets
from ecra.studio.query import QueryService
from tests import test_diff_impact_contract as fixtures


class DirectSelectionTests(unittest.TestCase):
    setUp = fixtures.ImpactContractTests.setUp
    project = fixtures.ImpactContractTests.project
    snapshot = fixtures.ImpactContractTests.snapshot

    def delta(self, before, after, files=()):
        self.base, self.bf, self.br = self.snapshot(before)
        self.head, self.hf, self.hr = self.snapshot(after)
        self.pin = dict(files=list(files), base_sha='b'*40, head_sha='h'*40, base_ref='base', current_ref='head')
        self.diff = compare(self.base, self.head, self.pin)
        self.hr['git_diff'] = self.diff
        return self.diff

    def selected(self):
        return {r['name'] for r in self.diff['comparison_objects']}

    def archive(self):
        out = self.root/'archive'; (out/'evidence').mkdir(parents=True)
        baseline = out/'evidence/base.db'
        publish_scan(baseline, self.bf, self.br, scan_id='base-'+self.pin['base_sha'], project_id='p')
        hashed = sha256(baseline); baseline.rename(out/'evidence'/hashed)
        self.pin['base_facts_sha256'] = hashed
        publish_scan(out/'scan.db', self.hf, self.hr, scan_id=out.name, project_id='p')
        provider = EvidenceProvider(out/'scan.db')
        ReviewStore(out/'reviews.db', provider.metadata())
        return out, QueryService(out)

    def test_T1_T10_own_type_layout_and_initializer_change_preserves_class(self):
        before = {'a.c':'#include "h.h"\nWord x=1;void main(void){}', 'h.h':'typedef int Word;'}
        result = self.delta(before, dict(before, **{'h.h':'typedef long long Word;'}), [dict(status='M',new_path='h.h')])
        self.assertEqual(self.selected(), {'x'})
        self.assertEqual(result['impacts']['c:@x']['impact_class'], 'DEFINITE')
        self.assertIn('OWN_DECLARATION_CHANGED', {e['reason'] for e in result['impacts']['c:@x']['direct_evidence']})
        self.assertIn('BUILD_SEMANTICS_CHANGED', result['impacts']['c:@x']['reasons'])

    def test_T2_T3_reads_writes_rmw_keep_unchanged_direct_accesses(self):
        code = 'int r,w,m;void main(void){w=r;m++;}'
        result = self.delta({'a.c':code}, {'a.c':code.replace('m++','m+=2')})
        self.assertEqual(self.selected(), {'r','w','m'})
        for sid, kind in [('c:@r','READ'),('c:@w','WRITE'),('c:@m','RMW')]:
            evidence = result['impacts'][sid]['direct_evidence']
            accesses = [e for e in evidence if e['reason']=='CHANGED_FUNCTION_ACCESS']
            self.assertEqual({e['side'] for e in accesses}, {'base','head'})
            self.assertTrue(any(e['access_kind']==kind and e['access_id'] and e['line'] for e in accesses))

    def test_own_declaration_does_not_inherit_comma_siblings_or_hide_same_size_type_change(self):
        source='int changed=1,untouched;void main(void){}'
        self.delta({'a.c':source},{'a.c':source.replace('changed=1','changed=2')})
        self.assertEqual(self.selected(),{'changed'})
        before={'h.h':'typedef int Word;', 'a.c':'#include "h.h"\nWord value;void main(void){}'}
        self.delta(before,dict(before,**{'h.h':'typedef float Word;'}),[dict(status='M',new_path='h.h')])
        self.assertEqual(self.selected(),{'value'})

    def test_T4_T16_indirect_definite_remains_in_full_accounting(self):
        code = 'int a,b,c;void Leaf(void){b=a;}void Other(void){c++;}void main(void){a=1;Leaf();Other();}'
        result = self.delta({'a.c':code}, {'a.c':code.replace('a=1','a=2')})
        self.assertEqual(self.selected(), {'a'})
        self.assertEqual(result['impacts']['c:@b']['impact_class'], 'DEFINITE')
        self.assertEqual(result['impacts']['c:@c']['impact_class'], 'EXCLUDED')
        self.assertEqual(len(result['object_accounting']), 3)
        self.assertNotIn('c:@b', result['conservative_symbol_ids'])
        self.assertTrue(result['impacts']['c:@b']['impact_evidence'])

    def test_T5_T6_T9_global_incomplete_graph_does_not_seed_direct(self):
        code = ('int direct;' + ''.join(f'int g{i};void F{i}(void){{for(int j=0;j<1;j++)g{i}++;}}' for i in range(12))
                + 'void SysTick_Handler(void){' + ''.join(f'F{i}();' for i in range(12)) + '}'
                + 'void main(void){for(int j=0;j<1;j++)direct++;SysTick_Handler();}')
        result = self.delta({'a.c':code}, {'a.c':code.replace('direct++;','direct+=2;')}, [dict(status='M',new_path='opaque.h')])
        self.assertEqual(self.selected(), {'direct'})
        self.assertEqual(result['impacts']['c:@direct']['impact_class'], 'UNCERTAIN')
        self.assertEqual(result['selected_impact_counts'], dict(DEFINITE=0,UNCERTAIN=1,EXCLUDED=0))
        self.assertEqual(len(result['conservative_symbol_ids']),12)
        self.assertFalse(set(result['selected_symbol_ids']) & set(result['conservative_symbol_ids']))
        self.assertEqual(len(result['object_accounting']),13)
        self.assertTrue(all('BUILD_SEMANTICS_CHANGED' in r['reasons'] for r in result['object_accounting']))

    def test_T7_nested_containers_are_unique_and_never_select_siblings(self):
        code = 'struct I {int a,b;};struct O{struct I in;int spare;} state;void main(void){state.in.a=1;state.in.b++;}void Other(void){state.spare++;}'
        result = self.delta({'a.c':code}, {'a.c':code.replace('a=1','a=2')})
        self.assertEqual(self.selected(), {'state','state.in','state.in.a','state.in.b'})
        self.assertEqual(result['selected_row_count'],4)
        self.assertEqual(result['selected_object_count'],2)
        self.assertEqual(result['selected_container_count'],2)
        self.assertEqual(len(result['direct_container_ids']),len(set(result['direct_container_ids'])))
        _, query = self.archive()
        self.assertEqual(query.symbols(diff='selected',search='spare')['total'],0)
        self.assertEqual(query.current_summary(diff='selected')['total'],4)
        from ecra.html_report import write_html as html
        # Rendering the nested selected container must not reject its omitted siblings.
        (self.root/'html').mkdir()
        html(self.root/'html', self.hf, self.hr, [])
        content = (self.root/'html/index.html').read_text('utf-8')
        self.assertNotIn('href="#var-'+digest('c:@state::field::spare')[:16],content)

    def test_T8_deleted_variable_field_function_and_access_use_baseline(self):
        cases = [
            ('int gone;void main(void){gone++;}', 'void main(void){}', 'gone'),
            ('struct S{int keep,gone;}s;void main(void){s.gone++;}', 'struct S{int keep;}s;void main(void){}','s.gone'),
            ('int v;void Old(void){v++;}void main(void){Old();}', 'int v;void main(void){}','v'),
            ('int v,w;void main(void){v++;w++;}', 'int v,w;void main(void){w++;}','v'),
        ]
        for before, after, name in cases:
            with self.subTest(name=name,after=after):
                result=self.delta({'a.c':before},{'a.c':after})
                self.assertIn(name,self.selected())
                row=next(r for r in result['object_accounting'] if r['name']==name)
                impact=(result['impacts'].get(row['symbol_id']) or next(r['impact'] for r in result['baseline_only_variables'] if r['symbol_id']==row['symbol_id']))
                self.assertTrue(any(e['side']=='base' for e in impact['direct_evidence']))
                if row['evidence_side']=='baseline':
                    self.assertEqual(row['object_event'],'ABSENT_IN_BUILD')
                    self.assertNotIn(row['symbol_id'], {r.get('symbol_id') for r in review_targets(self.hr)})
        result=self.delta({'a.c':'void main(void){}','gone.c':'int gone;'}, {'a.c':'void main(void){}'},
                          [dict(status='D',old_path='gone.c',new_path='gone.c')])
        self.assertEqual(result['deleted_variables'][0]['name'],'gone')
        self.assertIn('gone',self.selected())

    def test_identity_rename_and_same_static_names_do_not_merge(self):
        before={'a.c':'static int x;void main(void){x++;}', 'b.c':'static int x;void ISR(void){x++;}'}
        self.delta(before,dict(before,**{'a.c':before['a.c'].replace('x++','x+=2')}))
        self.assertEqual(len(self.diff['selected_symbol_ids']),1)
        self.assertIn('a.c', self.diff['selected_symbol_ids'][0])
        self.delta({'a.c':'int old;void main(void){old++;}'},{'a.c':'int new;void main(void){new++;}'})
        self.assertEqual(self.selected(),{'old','new'})
        self.assertEqual({r['object_event'] for r in self.diff['comparison_objects']},{'MATCH_UNCERTAIN'})

    def test_file_move_uses_canonical_identity_instead_of_name_or_line(self):
        source='static int x;void main(void){x++;}'
        _,bf,br=self.snapshot({'a.c':source})
        head,_,_=self.snapshot({'moved.c':'\n\n'+source})
        base=summarize(bf,br,{'a.c':'moved.c'})
        result=compare(base,head,dict(files=[dict(status='R100',old_path='a.c',new_path='moved.c')],base_sha='b',head_sha='h'))
        self.assertEqual(result['selected_symbol_ids'],[])
        self.assertEqual(len(result['object_accounting']),1)

    def test_T11_empty_direct_is_not_missing_or_all(self):
        code='int g;void main(void){g++;}'
        result=self.delta({'a.c':code},{'a.c':code},[dict(status='M',new_path='CMakeLists.txt')])
        self.assertEqual(result['selected_symbol_ids'],[])
        self.assertEqual(result['selected_impact_counts'],dict(DEFINITE=0,UNCERTAIN=0,EXCLUDED=0))
        self.assertEqual(review_targets(self.hr),[])
        self.assertEqual(len(result['conservative_objects']),1)
        _,query=self.archive()
        self.assertEqual(query.symbols(diff='selected')['total'],0)
        self.assertEqual(query.diff_changes('objects')['total'],0)

    def test_T12_T13_API_filters_export_projection_and_baseline_scope(self):
        code='int a,b,gone;void main(void){for(int j=0;j<1;j++)a++;gone++;}void ISR(void){b++;}'
        self.delta({'a.c':code},{'a.c':code.replace('int a,b,gone','int a,b').replace('a++;','a+=2;').replace('gone++;','')})
        out,query=self.archive()
        for options in ({},{'sort':'name','order':'desc','limit':1},{'search':'a','file':'a.c'},
                        {'classification':'UNKNOWN'}, {'review_scope':'pending'}, {'filters':{'types':['int']}}):
            self.assertEqual(query.symbols(diff='selected',**options),query.symbols(diff='direct',**options))
        self.assertEqual(query.diff_changes('objects'),query.diff_changes('objects',scope='direct'))
        self.assertEqual(query.diff_changes('objects')['total'],self.diff['selected_row_count'])
        self.assertEqual(query.current_summary(diff='selected')['total'],self.diff['selected_row_count'])
        self.assertEqual(query.diff_summary()['selected_impact_counts'],self.diff['selected_impact_counts'])
        with self.assertRaisesRegex(ValueError,'scope'):query.diff_changes('objects',scope='unknown')
        selected={r['symbol_id'] for r in query.symbols(diff='selected')['items']}
        conservative={r['symbol_id'] for r in query.symbols(diff='conservative')['items']}
        self.assertFalse(selected & conservative)
        from ecra.studio.excel import rows, spec
        self.assertEqual({r['symbol_id'] for r,_ in rows(query,spec({}))},selected)
        self.assertEqual({r['symbol_id'] for r,_ in rows(query,spec({'query':{'diff':'conservative'}}))},conservative)
        from ecra.native_consumers import status_report, runtime_inputs
        for report in (status_report(out),runtime_inputs(out)[1]):
            self.assertEqual(selection_status(report['git_diff']),'DIRECT')
            self.assertEqual({f['finding_id'] for f in review_targets(report)}, {f['finding_id'] for f in review_targets(self.hr)})

    def test_HTTP_selected_direct_conservative_and_invalid_scope(self):
        import shutil
        from tests.test_studio_api import StudioAPITests
        code='int a,b,gone;void main(void){for(int j=0;j<1;j++)a++;gone++;}void ISR(void){for(int j=0;j<1;j++)b++;}'
        self.delta({'a.c':code},{'a.c':code.replace('a++;','a+=2;').replace('a,b,gone','a,b').replace('gone++;','')})
        out,_=self.archive()
        api=StudioAPITests();api.setUp();self.addCleanup(api.doCleanups)
        shutil.copytree(out,api.data/'scans'/out.name)
        root='/api/scans/'+out.name
        for suffix in ('/symbols?diff=','/diff/changes?scope='):
            selected=api.client.get(root+suffix+'selected&limit=1')
            direct=api.client.get(root+suffix+'direct&limit=1')
            self.assertEqual(selected.status_code,200,selected.text)
            self.assertEqual(selected.json(),direct.json())
        self.assertEqual(api.client.get(root+'/diff/changes?scope=conservative').json()['total'],len(self.diff['conservative_objects']))
        self.assertEqual(api.client.get(root+'/diff/changes?scope=typo').status_code,400)
        self.assertEqual(api.client.get(root+'/symbol?symbol_id=c:@b&diff=conservative').status_code,200)
        # Default filtered export must pin baseline evidence too. Its persisted
        # request/receipt carries the selection schema, so retries cannot reuse
        # an old broad selection under the same operation ID.
        from tests.test_team_excel import wait
        import uuid
        started=api.client.post(root+'/excel/jobs',json=dict(operation_id=uuid.uuid4().hex,spec={}))
        self.assertEqual(started.status_code,202,started.text)
        job=wait(api.client,started.json()['id'])
        self.assertEqual(job['state'],'COMPLETE',job)
        self.assertEqual(job['receipt']['count'],self.diff['selected_row_count'])
        self.assertEqual(job['receipt']['diff_selection']['selection_scope'],SELECTION_SCOPE)

    def test_missing_parse_observation_is_not_a_deleted_function_or_declaration(self):
        base,_,_=self.snapshot({'a.c':'int g;void main(void){g++;}'})
        head=copy.deepcopy(base)
        head['variables'].clear();head['functions'].clear()
        for unit in head['comparison_scope']['units']:unit['parse_status']='FAILED'
        result=compare(base,head,dict(files=[],base_sha='b',head_sha='h'))
        self.assertEqual(result['selected_symbol_ids'],[])
        self.assertEqual(result['conservative_symbol_ids'],['c:@g'])
        self.assertEqual(result['baseline_only_variables'][0]['impact']['object_change']['event'],'EXISTENCE_UNCERTAIN')
        self.assertEqual(len(result['object_accounting']),1)
        # Compact baseline navigation must obey scope before counting/paging.
        self.base,self.head=base,head;self.diff=result;self.pin=result['pin']
        _,self.bf,self.br=self.snapshot({'a.c':'int g;void main(void){g++;}'})
        _,self.hf,self.hr=self.snapshot({'a.c':'void main(void){}'})
        self.hr['git_diff']=result
        _,query=self.archive()
        self.assertEqual(query.diff_changes('baseline_only')['total'],0)
        self.assertEqual(query.diff_changes('baseline_only',scope='conservative')['total'],1)
        self.assertEqual(query.diff_changes('baseline_only',scope='all')['total'],1)

    def test_T14_legacy_readable_direct_rejected_and_new_incomplete_rejected(self):
        self.delta({'a.c':'int g;void main(void){g++;}'},{'a.c':'int g;void main(void){g+=2;}'})
        complete=copy.deepcopy(self.diff)
        for field in ('selected_symbol_ids','selection_scope','selected_impact_counts','comparison_objects'):
            incomplete=copy.deepcopy(complete);incomplete.pop(field)
            with self.assertRaisesRegex(ValueError,'不完整'):selection_status(incomplete)
        old_summary=copy.deepcopy(self.base);old_summary['schema']=11
        for row in old_summary['variables'].values():row.pop('direct_accesses')
        with self.assertRaisesRegex(ValueError,'直接证据'):compare(old_summary,self.head,self.pin)
        self.diff.pop('summary_schema');self.diff['impact_schema']=1
        self.diff.pop('selection_scope')
        out,query=self.archive()
        self.assertEqual(query.diff_summary()['selection_status'],'LEGACY')
        self.assertIn('legacy',query.diff_summary()['selection_note'])
        self.assertEqual(query.symbols(diff='selected')['total'],1)
        with self.assertRaisesRegex(ValueError,'legacy'):query.symbols(diff='direct')
        with self.assertRaisesRegex(ValueError,'legacy'):require_direct(self.diff)
        self.assertTrue((out/'scan.db').is_file())

    def test_resume_and_failed_queue_modes_use_selected_and_keep_other_receipts(self):
        from ecra.common import write_json, read_json
        from ecra.review import review_all
        code=('int a,b;void main(void){for(int j=0;j<1;j++)a++;}'
              'void ISR(void){a++;for(int j=0;j<1;j++)b++;}')
        self.delta({'a.c':code},{'a.c':code.replace('j<1;j++)a','j<2;j++)a')})
        expected={f['finding_id'] for f in review_targets(self.hr)}
        self.assertTrue(expected)
        out=self.root/'queue';out.mkdir();(out/'review').mkdir()
        other=out/'review/unselected.result.json';other.write_text('{"history":"retained"}',encoding='utf-8')
        cfg=dict(review=dict(enabled=False,prepare_packets=False))
        for mode in ('run','review-resume','review-failed'):
            result=review_all(self.root,out,cfg,self.hf,self.hr,'fingerprint',progress=lambda _:None,mode=mode)
            self.assertEqual({r['finding_id'] for r in result},expected)
            self.assertEqual({r['finding_id'] for r in read_json(out/'review/queue.json')},expected)
            self.assertEqual(other.read_text('utf-8'),'{"history":"retained"}')
        legacy=copy.deepcopy(self.hr);legacy['git_diff']=dict(selected_symbol_ids=list(self.diff['impacts']))
        previous=(out/'review/queue.json').read_bytes()
        with self.assertRaisesRegex(ValueError,'legacy'):
            review_all(self.root,out,cfg,self.hf,legacy,'fingerprint',progress=lambda _:None,mode='review-resume')
        self.assertEqual((out/'review/queue.json').read_bytes(),previous)

    def test_T15_full_classification_matches_pre_fix_algorithm(self):
        code='int a,b,c;void main(void){for(int j=0;j<1;j++)a++;}void Copy(void){b=a;}void ISR(void){c++;}'
        result=self.delta({'a.c':code},{'a.c':code.replace('a++;','a+=2;')},[dict(status='M',new_path='CMakeLists.txt')])
        # Independent oracle: the checked-in classifier, with no selection edits.
        source=subprocess.check_output(['git','show','HEAD:ecra/diff_impact.py'],text=True,encoding='utf-8',cwd=Path(__file__).resolve().parents[1])
        module=types.ModuleType('ecra._pre_direct_impact');module.__package__='ecra';exec(compile(source,'pre_direct_impact','exec'),module.__dict__)
        captured={}
        def oracle(*args,**kwargs):
            kwargs.pop('pinned',None)
            old=module.classify_impacts(*args,**kwargs)
            captured.update(old)
            return dict(old,direct_symbol_ids=[],direct_container_ids=[],direct_evidence={},conservative_symbol_ids=[])
        with patch('ecra.diff_impact.classify_impacts',side_effect=oracle):compare(self.base,self.head,self.pin)
        self.assertEqual(result['impact_counts'],captured['counts'])
        self.assertEqual({r['object_id']:r['impact_class'] for r in result['object_accounting']},captured['categories'])
        self.assertEqual(result['identified_object_count'],captured['identified_object_count'])


if __name__=='__main__':unittest.main()
