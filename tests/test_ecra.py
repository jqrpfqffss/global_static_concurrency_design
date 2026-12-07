import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest

from ecra.analysis import analyze, merge, preemption_relations
from ecra.cli import run, safe_review_samples
from ecra.compilation import normalize, prepare
from ecra.config import load_config
from ecra.extract import Extractor
from ecra.review import parse_answer, review_all
from tests.review_fixtures import completed_jsonl, mock_runtime, structured_fields


ROOT = Path(__file__).resolve().parents[1]


class ProjectTest(unittest.TestCase):
    @property
    def out(self):
        from ecra.workspace import WorkspaceResolver
        folder = Path(WorkspaceResolver.resolve(self.root, {}).results_root)
        return folder

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ecra test ")
        self.root = Path(self.tmp.name).resolve()
        self.addCleanup(self.tmp.cleanup)
        self.original_cwd = Path.cwd()
        self.addCleanup(lambda: __import__("os").chdir(self.original_cwd))
        (self.root / ".ecra").mkdir()

    def project(self, sources, contexts=None, review=None):
        entries = []
        for name, text in sources.items():
            if isinstance(text, bytes):
                (self.root / name).write_bytes(text)
            else:
                (self.root / name).write_text(text, encoding="utf-8")
            if name.endswith((".c", ".cpp")):
                entries.append(dict(directory=str(self.root), file=name,
                                    arguments=["arm-none-eabi-gcc", "-mcpu=cortex-m7", "-mthumb", "-c", name, "-o", name + ".o"]))
        (self.root / "compile_commands.json").write_text(json.dumps(entries), encoding="utf-8")
        cfg = dict(version=1, analysis=dict(compile_database="compile_commands.json", output=dict(location='tool')),
                   contexts=contexts or [dict(id="isr", kind="ISR", functions=["ISR"]), dict(id="task", kind="TASK", functions=["Task"])],
                   review=review or dict(enabled=False))
        (self.root / ".ecra/semantics.yaml").write_text(json.dumps(cfg), encoding="utf-8")
        cfg = load_config(self.root)[0]
        # Fixtures that preseed review caches claim their runtime directory
        # explicitly, just as run() does before writing owned state.
        from ecra.workspace import WorkspaceResolver
        WorkspaceResolver.resolve(self.root, cfg['analysis']).initialize()
        return cfg

    def extract(self, cfg, *, retain_units=False):
        units, audit = prepare(self.root, cfg)
        parts = [Extractor(dict(root=str(self.root), unit=u, config=cfg)).run() for u in units]
        for part in parts:
            self.assertEqual(part["parse_status"], "PARSED", part["diagnostics"])
        facts = merge(parts)
        coverage = dict(translation_units_failed=0, **audit)
        if retain_units:
            self.assertTrue(units, "A design case must actually parse its firmware")
            for unit, part in zip(units, parts, strict=True):
                unit.update(parse_status=part["parse_status"], diagnostics=part["diagnostics"],
                            includes=part.get("includes", []))
            facts["translation_units"] = units
            parsed = sum(unit["parse_status"] == "PARSED" for unit in units)
            coverage.update(translation_units_total=len(units), translation_units_parsed=parsed,
                            parse_coverage_percent=100 * parsed / len(units))
        report = analyze(facts, cfg, coverage)
        return facts, report

    def test_identity_headers_extern_shadow_and_calls(self):
        cfg = self.project({
            "h.h": "extern int g; static int hs; static inline void H(void){hs++;}",
            "a.c": '#include "h.h"\nint g; static int state; const int table[2]={1,2};\nstatic void F(void){static int s; s++; {static int s; s++;}}\nvoid ISR(void){g++; state++; F(); H();}',
            "b.c": '#include "h.h"\nstatic int state; void Task(void){g+=1; state++; H();}'})
        facts, report = self.extract(cfg)
        variables = facts["variables"]
        self.assertEqual(len([v for v in variables if v["name"] == "g"]), 1)
        self.assertEqual(len([v for v in variables if v["name"] == "state"]), 2)
        self.assertEqual(len([v for v in variables if v["name"] == "hs"]), 2)
        self.assertEqual(len([v for v in variables if v["name"] == "s"]), 2)
        g = next(v for v in variables if v["name"] == "g")
        self.assertEqual(g["size_bytes"], 4)
        self.assertEqual(set(g["writers"]), {"isr", "task"})
        self.assertTrue(next(v for v in variables if v["name"] == "table")["is_const"])
        self.assertIn("GS-MULTI-WRITER", next(f for f in report["findings"] if f["symbol_id"] == g["symbol_id"])["rules"])

    def test_access_classification_and_aliases(self):
        cfg = self.project({"a.c": """int g, idx, arr[8]; int *gp;
struct S {int field;} s;
void ISR(void) {g++;}
void Task(void){
 g = g + 1;
 arr[idx] = g;
 s.field = 3;
 int *p = &g;
 *p = 7;
 *gp = 9;
 int n = sizeof(g);
}
"""})
        facts, report = self.extract(cfg)
        vs = {v["name"]: v for v in facts["variables"]}
        self.assertEqual([a["access_kind"] for a in vs["idx"]["accesses"]], ["READ"])
        self.assertIn("WRITE", [a["access_kind"] for a in vs["arr"]["accesses"]])
        member = next(v for v in facts['variables'] if v['qualified_name'] == 's.field')
        self.assertIn("WRITE", [a["access_kind"] for a in member["accesses"]])
        self.assertEqual([a["access_kind"] for a in vs["gp"]["accesses"]], ["READ"])
        self.assertTrue(any(a.get("via_alias") == "interprocedural points-to"
                            and a["access_kind"] == "WRITE" for a in vs["g"]["accesses"]))
        self.assertFalse(any(a["line"] == 10 for a in vs["g"]["accesses"]))
        self.assertIn("INCOMPLETE", report["analysis_status"])

    def test_snapshot_and_local_static_reentrancy(self):
        cfg = self.project({"a.c": """int g;
static void F(void){static int s; s++;}
void ISR(void){g=5; F();}
void Task(void){int old=g; F(); g=old;}
"""})
        facts, report = self.extract(cfg)
        by_name = {f["variable_name"]: f for f in report["findings"]}
        self.assertIn("GS-STALE-SNAPSHOT", by_name["g"]["rules"])
        self.assertIn("GS-LOCAL-STATIC-REENTRANT", by_name["F::s"]["rules"])
        s = next(v for v in facts["variables"] if v["name"] == "s")
        self.assertEqual(set(s["contexts"]), {"isr", "task"})
        self.assertTrue(all(len(p) == 2 for a in s["accesses"] for p in a["call_chains"].values()))

    def test_access_preserves_all_resolved_call_paths(self):
        """A diamond must not collapse two valid routes into one shortest path."""
        cfg = self.project({"a.c": """int g;
void Use(void){ g++; }
void Left(void){ Use(); }
void Right(void){ Use(); }
void main(void){ Left(); Right(); }
"""}, contexts=[dict(id='main', kind='MAIN', functions=['main'])])
        facts, _ = self.extract(cfg)
        g = next(v for v in facts['variables'] if v['name'] == 'g')
        access = next(a for a in g['accesses'] if a['function_id'].endswith('Use'))
        self.assertEqual(len(access['all_call_chains']['main']), 2)
        self.assertEqual({tuple(path) for path in access['all_call_chains']['main']}, {
            (next(f['function_id'] for f in facts['functions'] if f['name'] == 'main'),
             next(f['function_id'] for f in facts['functions'] if f['name'] == 'Left'),
             next(f['function_id'] for f in facts['functions'] if f['name'] == 'Use')),
            (next(f['function_id'] for f in facts['functions'] if f['name'] == 'main'),
             next(f['function_id'] for f in facts['functions'] if f['name'] == 'Right'),
             next(f['function_id'] for f in facts['functions'] if f['name'] == 'Use')),
        })

    def test_struct_members_are_canonical_resources_with_all_context_paths(self):
        """Regression: fields never merge into the record root or each other."""
        cfg = self.project({'a.c': '''
typedef unsigned int uint32_t;
void *memset(void *, int, unsigned long);
struct Control { uint32_t mode; uint32_t timeout; };
struct Config { uint32_t period; uint32_t limit; struct Control control; };
static volatile struct Config active_config;
void Service_Rx(void) { active_config.limit = 2U * active_config.period; }
void Config_Update(void) { active_config.period = 7U; active_config.period++; }
void Control_Check(void) { (void)active_config.period; }
void Main_A(void) { Service_Rx(); }
void Main_B(void) { Control_Check(); }
void Clear_Config(void) { memset((void *)&active_config, 0, sizeof(active_config)); }
void Clear_Period(void) { memset((void *)&active_config.period, 0, sizeof(active_config.period)); }
void USART1_IRQHandler(void) { Service_Rx(); Config_Update(); }
void TIM4_IRQHandler(void) { Control_Check(); }
void main(void) { Main_A(); Main_B(); Clear_Config(); Clear_Period(); }
'''}, contexts=[dict(id='main', kind='MAIN', functions=['main']),
                 dict(id='usart', kind='ISR', functions=['USART1_IRQHandler']),
                 dict(id='tim4', kind='ISR', functions=['TIM4_IRQHandler'])])
        facts, report = self.extract(cfg)
        by_name = {v['qualified_name']: v for v in facts['variables']}
        root = by_name['active_config']
        period, limit = by_name['active_config.period'], by_name['active_config.limit']
        self.assertEqual(root['resource_kind'], 'STRUCT_CONTAINER')
        self.assertEqual(period['canonical_path'], 'active_config.period')
        self.assertNotEqual(period['symbol_id'], root['symbol_id'])
        self.assertEqual({a['access_kind'] for a in limit['accesses'] if a.get('access_scope') == 'MEMBER_ACCESS'}, {'WRITE'})
        limit_write = next(a for a in limit['accesses'] if a['function_id'].endswith('Service_Rx')
                           and a.get('access_scope') == 'MEMBER_ACCESS')
        same_statement_period = [a for a in period['accesses'] if a['function_id'].endswith('Service_Rx')
                                 and a['line'] == limit_write['line'] and a.get('access_scope') == 'MEMBER_ACCESS']
        self.assertEqual([a['access_kind'] for a in same_statement_period], ['READ'])
        self.assertIn('READ', {a['access_kind'] for a in period['accesses'] if a.get('access_scope') == 'MEMBER_ACCESS'})
        self.assertIn('WRITE', {a['access_kind'] for a in period['accesses'] if a.get('access_scope') == 'MEMBER_ACCESS'})
        self.assertIn('RMW', {a['access_kind'] for a in period['accesses'] if a.get('access_scope') == 'MEMBER_ACCESS'})
        self.assertEqual(set(period['contexts']), {'main', 'usart', 'tim4'})
        service_read = next(a for a in period['accesses'] if a['function_id'].endswith('Service_Rx')
                            and a['access_kind'] == 'READ')
        self.assertEqual({tuple(path) for path in service_read['all_call_chains']['main']}, {
            tuple(next(f['function_id'] for f in facts['functions'] if f['name'] == name)
                  for name in ('main', 'Main_A', 'Service_Rx'))})
        self.assertEqual({tuple(path) for path in service_read['all_call_chains']['usart']}, {
            tuple(next(f['function_id'] for f in facts['functions'] if f['name'] == name)
                  for name in ('USART1_IRQHandler', 'Service_Rx'))})
        self.assertTrue(any(a.get('access_scope') == 'INHERITED_WHOLE_OBJECT_ACCESS'
                            and a['access_kind'] == 'WRITE' for a in period['accesses']))
        self.assertTrue(any(a.get('via_api') == 'memset' and a.get('access_scope') == 'MEMBER_ACCESS'
                            for a in period['accesses']))
        self.assertEqual(period['access_count'], len(period['accesses']))
        self.assertEqual(period['resolved_call_path_count'], sum(
            len(paths) for a in period['accesses'] for paths in a['all_call_chains'].values()))
        pair = next(pair for pair in period['conflict_pairs'] if pair['may_concurrent'] and pair['has_write_conflict']
                    and {pair['participant_a']['context_id'], pair['participant_b']['context_id']} == {'main', 'usart'})
        self.assertGreater(pair['participant_a']['call_path_count'], 0)
        self.assertGreater(pair['participant_b']['call_path_count'], 0)
        self.assertEqual(pair['path_combination_count'],
                         pair['participant_a']['call_path_count'] * pair['participant_b']['call_path_count'])
        self.assertTrue(any(f['symbol_id'] == period['symbol_id'] for f in report['findings']))
        from ecra.html_report import write_html
        write_html(self.out, facts, report, [])
        page = (self.out / 'index.html').read_text(encoding='utf-8')
        self.assertIn('active_config.period', page)
        self.assertIn('执行上下文摘要', page)
        self.assertIn('全部源码访问与调用链', page)
        self.assertIn('高级静态分析信息', page)
        self.assertNotIn('优先排查：并发调用链组合', page)
        self.assertIn('整对象访问及对成员的继承影响', page)
        self.assertIn('主循环 main', page)
        self.assertIn('中断 USART1_IRQHandler', page)
        self.assertIn('展开全部调用链', page)

    def test_html_source_access_view_groups_multi_irq_paths_without_losing_members(self):
        """One source expression is rendered once even when four IRQs reach it."""
        from copy import deepcopy
        from ecra.html_report import anchor, source_access_views, write_html
        cfg = self.project({'a.c': '''
typedef unsigned short uint16_t;
typedef unsigned int uint32_t;
struct Command { uint32_t sequence; };
struct Config { uint32_t period; uint32_t limit; };
static volatile struct Command command_image;
static volatile struct Config active_config;
static volatile uint16_t g_msgSp;
void Service_Rx(void) {
    command_image.sequence++;
    command_image.sequence = 1U;
    active_config.limit = 2U * active_config.period;
}
void TIM4_IRQHandler(void) { g_msgSp = 1800U; }
void ECAT_Task(void) { uint16_t snapshot = g_msgSp; g_msgSp = snapshot; }
void DMA1_Channel4_IRQHandler(void) { Service_Rx(); }
void DMA1_Channel5_IRQHandler(void) { Service_Rx(); }
void USART1_IRQHandler(void) { Service_Rx(); }
void USART2_IRQHandler(void) { Service_Rx(); }
void main(void) { ECAT_Task(); }
'''}, contexts=[dict(id='main', kind='MAIN', functions=['main']),
                 dict(id='tim4', kind='ISR', functions=['TIM4_IRQHandler']),
                 dict(id='dma4', kind='ISR', functions=['DMA1_Channel4_IRQHandler']),
                 dict(id='dma5', kind='ISR', functions=['DMA1_Channel5_IRQHandler']),
                 dict(id='usart1', kind='ISR', functions=['USART1_IRQHandler']),
                 dict(id='usart2', kind='ISR', functions=['USART2_IRQHandler'])])
        facts, report = self.extract(cfg)
        by_name = {v['qualified_name']: v for v in facts['variables']}
        sequence = by_name['command_image.sequence']
        period, limit, message = (by_name['active_config.period'], by_name['active_config.limit'], by_name['g_msgSp'])
        sequence_views = source_access_views(sequence['accesses'])
        self.assertEqual([view['access_kind'] for view in sequence_views], ['RMW', 'WRITE'])
        self.assertTrue(all(set(view['context_ids']) == {'dma4', 'dma5', 'usart1', 'usart2'}
                            for view in sequence_views))
        # Model an older Access × Context projection: the same source fact is
        # duplicated, but no source row or resolved path may be duplicated.
        duplicate = deepcopy(sequence['accesses'][0])
        duplicate['access_id'] += ':context-copy'
        sequence['accesses'].append(duplicate)
        sequence['access_count'] += 1
        sequence['resolved_call_path_count'] += sum(len(paths) for paths in duplicate['all_call_chains'].values())
        sequence_views = source_access_views(sequence['accesses'])
        self.assertEqual(len(sequence_views), 2)
        self.assertEqual(sum(len(paths) for view in sequence_views for paths in view['call_paths'].values()), 8)
        self.assertEqual({a['access_kind'] for a in limit['accesses'] if a.get('access_scope') == 'MEMBER_ACCESS'}, {'WRITE'})
        same_line_period = [a for a in period['accesses'] if a.get('access_scope') == 'MEMBER_ACCESS'
                            and a['line'] == next(a['line'] for a in limit['accesses']
                                                  if a.get('access_scope') == 'MEMBER_ACCESS')]
        self.assertEqual({a['access_kind'] for a in same_line_period}, {'READ'})
        self.assertEqual([view['access_kind'] for view in source_access_views(message['accesses'])],
                         ['WRITE', 'WRITE', 'READ'])
        out = self.out
        write_html(out, facts, report, [])
        page = (out / 'index.html').read_text(encoding='utf-8')
        self.assertIn('执行上下文摘要', page)
        self.assertIn('全部源码访问与调用链', page)
        self.assertIn('高级静态分析信息', page)
        self.assertIn('4 个入口', page)
        for view in sequence_views:
            source_id = anchor('source-access-inventory-' + sequence['symbol_id'] + '-', view['key'])
            self.assertEqual(page.count('id="' + source_id + '"'), 1)
            start = page.index('id="' + source_id + '"')
            source_row = page[start:page.index('</tr>', start)]
            self.assertEqual(source_row.count('data-resolved-call-path="1"'), 4)
            for paths in view['call_paths'].values():
                for path in paths:
                    for function_id in path:
                        name = next(f['name'] for f in facts['functions'] if f['function_id'] == function_id)
                        self.assertIn(name, source_row)

    def test_isr_preemption_requires_grouping_and_literal_priorities(self):
        facts = dict(functions=[
            dict(function_id='main', name='main'),
            dict(function_id='tim', name='TIM4_IRQHandler'),
            dict(function_id='uart', name='USART1_IRQHandler')],
            accesses=[], calls=[],
            context_bindings=[dict(context_id='main', function_id='main', call_depth=0),
                              dict(context_id='tim', function_id='tim', call_depth=0),
                              dict(context_id='uart', function_id='uart', call_depth=0)],
            irq_priority_events=[
                dict(function_id='main', api_name='HAL_NVIC_SetPriorityGrouping', arguments=['3']),
                dict(function_id='main', api_name='HAL_NVIC_SetPriority', arguments=['TIM4_IRQn', '1', '0']),
                dict(function_id='main', api_name='HAL_NVIC_SetPriority', arguments=['USART1_IRQn', '3', '0'])])
        contexts = dict(tim=dict(id='tim', kind='ISR'), uart=dict(id='uart', kind='ISR'))
        relation = preemption_relations(facts, contexts, dict(project=dict(nvic_priority_bits=4)))[0]
        self.assertEqual(relation['relation'], 'CAN_PREEMPT')
        self.assertEqual(relation['higher'], 'tim')
        facts['irq_priority_events'] = facts['irq_priority_events'][1:]
        self.assertEqual(preemption_relations(facts, contexts)[0]['relation'], 'UNKNOWN_PREEMPTION')

    def test_safe_review_sample_is_separate_from_risk_findings(self):
        facts = dict(variables=[dict(symbol_id='b', qualified_name='safe_b', static_classification='SAFE_PROVEN',
                                     accesses=[], definition_file='b.c', definition_line=2),
                                dict(symbol_id='a', qualified_name='safe_a', static_classification='SAFE_PROVEN',
                                     accesses=[], definition_file='a.c', definition_line=1),
                                dict(symbol_id='c', qualified_name='unknown', static_classification='UNKNOWN')])
        samples = safe_review_samples(facts, 1)
        self.assertEqual([s['variable_name'] for s in samples], ['safe_a'])
        self.assertTrue(samples[0]['review_safe_sample'])
        self.assertEqual(samples[0]['rules'], ['SAFE_SAMPLE'])

    def test_private_unobserved_writes_are_safe_but_volatile_and_readers_stay_queued(self):
        cfg = self.project({'a.c': '''static int unused_state;
            static volatile int device_signal;
            static int observed;
            static int escaped;
            static int incremented;
            extern void opaque(int *);
            void USART2_IRQHandler(void) { unused_state = 1; device_signal = 1; (void)observed;
                                            escaped = 1; opaque(&escaped); incremented++; }
            int main(void) { unused_state = 2; device_signal = 2; observed = 2;
                             escaped = 2; incremented++; return 0; }'''},
                           contexts=[dict(id='main', kind='MAIN', functions=['main'])])
        facts, report = self.extract(cfg)
        variables = {v['name']: v for v in facts['variables']}
        self.assertEqual('SAFE_PROVEN', variables['unused_state']['static_classification'])
        self.assertEqual('SAFE_UNOBSERVED_WRITES', variables['unused_state']['safe_reason_code'])
        self.assertEqual('COMPLETE', variables['unused_state']['analysis_coverage'])
        self.assertEqual('SUSPECT', variables['device_signal']['static_classification'])
        self.assertEqual('SUSPECT', variables['observed']['static_classification'])
        self.assertNotEqual('SAFE_PROVEN', variables['escaped']['static_classification'])
        self.assertEqual('SUSPECT', variables['incremented']['static_classification'])
        self.assertEqual(4, report['coverage']['opencode_review_queue'])

    def test_write_only_task_state_is_not_auto_safe(self):
        cfg = self.project({'a.c': '''static int shared;
            void ISR(void) { shared = 1; }
            void Task(void) { shared = 2; }'''})
        facts, _ = self.extract(cfg)
        shared = next(v for v in facts['variables'] if v['name'] == 'shared')
        self.assertEqual('SUSPECT', shared['static_classification'])

    def test_task_registration_is_not_direct_call(self):
        cfg = self.project({"a.c": """int g; int xTaskCreate(void (*f)(void*), const char*, int, void*, int, void*);
void Job(void *p){g++;}
void TIM4_IRQHandler(void){g++;}
int main(void){xTaskCreate(Job,"job",10,0,1,0);return 0;}
"""}, contexts=[dict(id="main", kind="MAIN", functions=["main"])])
        facts, _ = self.extract(cfg)
        g = facts["variables"][0]
        self.assertNotIn("main", g["contexts"])
        self.assertTrue(any(c.startswith("auto:task:") for c in g["contexts"]))
        self.assertTrue(any(c.startswith("auto:TIM4_IRQHandler:") for c in g["contexts"]))

    def test_recursion_and_unreachable_access(self):
        cfg = self.project({"a.c": "int g; void Rec(void){g++; Rec();} void ISR(void){Rec();} void Task(void){} void Lost(void){g++;}"})
        facts, report = self.extract(cfg)
        self.assertTrue(facts["recursive_edges"])
        self.assertEqual(report["coverage"]["unknown_accesses"], 0)
        self.assertEqual(report['coverage']['unreachable_accesses'], 1)

    def test_protection_does_not_suppress(self):
        cfg = self.project({"a.c": "int g; void enter(void); void leave(void); void ISR(void){g++;} void Task(void){enter();g++;leave();}"})
        cfg["api_patterns"] = dict(lock_enter=["enter"], lock_exit=["leave"])
        _, report = self.extract(cfg)
        finding = next(f for f in report["findings"] if f["variable_name"] == "g")
        self.assertEqual(finding["protection_status"], "PARTIAL")
        self.assertIn("GS-MULTI-WRITER", finding["rules"])

    def test_critical_section_macro_evidence(self):
        cfg = self.project({"a.c": """int g;void vPortEnterCritical(void);void vPortExitCritical(void);
#define taskENTER_CRITICAL() vPortEnterCritical()
#define taskEXIT_CRITICAL() vPortExitCritical()
void ISR(void){g++;}
void Task(void){taskENTER_CRITICAL();g++;taskEXIT_CRITICAL();}
"""})
        cfg["api_patterns"] = dict(lock_enter=["taskENTER_CRITICAL"], lock_exit=["taskEXIT_CRITICAL"])
        facts, report = self.extract(cfg)
        self.assertEqual(len([e for e in facts["protection_events"] if e.get("macro")]), 2)
        self.assertEqual(next(f for f in report["findings"] if f["variable_name"] == "g")["protection_status"], "PARTIAL")

    def test_primask_complete_window_is_static_safe(self):
        cfg = self.project({"a.c": """int g; void __disable_irq(void); void __enable_irq(void);
void ISR(void){ g++; }
void main(void){ __disable_irq(); g++; __enable_irq(); }
"""}, contexts=[dict(id='main', kind='MAIN', functions=['main']),
                  dict(id='isr', kind='ISR', functions=['ISR'])])
        facts, report = self.extract(cfg)
        g = next(v for v in facts["variables"] if v['name'] == 'g')
        self.assertEqual(g['protection_status'], 'EFFECTIVE')
        self.assertEqual(g['static_classification'], 'SAFE_PROVEN')
        self.assertEqual(g['analysis_coverage'], 'COMPLETE')
        self.assertEqual(report['coverage']['static_classification'],
                         dict(total=1, safe_proven=1, shared_no_review=0, suspect=0, unknown=0))

    def test_primask_save_restore_keeps_complete_window_effective(self):
        cfg = self.project({"a.c": """int g; typedef unsigned int uint32_t;
uint32_t __get_PRIMASK(void); void __set_PRIMASK(uint32_t); void __disable_irq(void);
void ISR(void){ g++; }
void main(void){ uint32_t key=__get_PRIMASK(); __disable_irq(); g++; __set_PRIMASK(key); }
"""}, contexts=[dict(id='main', kind='MAIN', functions=['main']),
                  dict(id='isr', kind='ISR', functions=['ISR'])])
        facts, _ = self.extract(cfg)
        g = next(v for v in facts['variables'] if v['name'] == 'g')
        self.assertEqual(g['protection_status'], 'EFFECTIVE')

    def test_partial_primask_and_basepri_are_not_safe(self):
        cfg = self.project({"a.c": """int g; void __disable_irq(void); void __enable_irq(void); void __set_BASEPRI(unsigned);
void ISR(void){ g++; }
void main(void){ int old; __disable_irq(); old=g; __enable_irq(); g=old+1; }
"""}, contexts=[dict(id='main', kind='MAIN', functions=['main']),
                  dict(id='isr', kind='ISR', functions=['ISR'])])
        facts, report = self.extract(cfg)
        g = next(v for v in facts['variables'] if v['name'] == 'g')
        self.assertEqual(g['protection_status'], 'PARTIAL')
        self.assertEqual(g['static_classification'], 'SUSPECT')
        # Unknown BASEPRI effectiveness cannot erase an already known conflict.
        cfg = self.project({"b.c": """int b; void __set_BASEPRI(unsigned);
void ISR(void){ b++; } void main(void){ __set_BASEPRI(0x50); b++; }
"""}, contexts=[dict(id='main', kind='MAIN', functions=['main']),
                  dict(id='isr', kind='ISR', functions=['ISR'])])
        facts, _ = self.extract(cfg)
        b = next(v for v in facts['variables'] if v['name'] == 'b')
        self.assertEqual(b['protection_status'], 'UNRESOLVED')
        self.assertEqual(b['static_classification'], 'SUSPECT')
        self.assertTrue(b['conflict_pairs'])

    def test_basepri_literal_threshold_is_effective_only_with_complete_nvic_facts(self):
        cfg = self.project({'a.c': '''enum { TIM4_IRQn = 30 };
int g; void __set_BASEPRI(unsigned); void HAL_NVIC_SetPriorityGrouping(unsigned);
void HAL_NVIC_SetPriority(unsigned, unsigned, unsigned);
void TIM4_IRQHandler(void){ g++; }
void main(void){ HAL_NVIC_SetPriorityGrouping(3); HAL_NVIC_SetPriority(TIM4_IRQn, 5, 0); __set_BASEPRI(0x50); g++; __set_BASEPRI(0); }
'''}, contexts=[dict(id='main', kind='MAIN', functions=['main']),
                  dict(id='tim', kind='ISR', functions=['TIM4_IRQHandler'])])
        cfg['project']['nvic_priority_bits'] = 4
        facts, _ = self.extract(cfg)
        g = next(v for v in facts['variables'] if v['name'] == 'g')
        self.assertEqual(g['protection_status'], 'EFFECTIVE')
        self.assertEqual(g['static_classification'], 'SAFE_PROVEN')

    def test_conditional_irq_mask_never_becomes_effective(self):
        cfg = self.project({"a.c": """int g; void __disable_irq(void); void __enable_irq(void);
void ISR(void){ g++; }
void main(int ready){ if (ready) __disable_irq(); g++; __enable_irq(); }
"""}, contexts=[dict(id='main', kind='MAIN', functions=['main']),
                  dict(id='isr', kind='ISR', functions=['ISR'])])
        facts, _ = self.extract(cfg)
        g = next(v for v in facts['variables'] if v['name'] == 'g')
        self.assertNotEqual(g['protection_status'], 'EFFECTIVE')
        self.assertEqual(g['static_classification'], 'SUSPECT')

    def test_pipeline_partial_parse_and_sqlite(self):
        self.project({"a.c": "int g; void ISR(void){g++;} void Task(void){g++;}", "bad.c": '#include "missing.h"\nint hidden;'})
        code = run(self.root, no_review=True)
        self.assertEqual(code, 2)
        out = self.out
        report = json.loads((out / "reports/global_static_concurrency.json").read_text(encoding="utf-8"))
        self.assertEqual(report["coverage"]["translation_units_failed"], 1)
        self.assertEqual(report["run_status"], "INCOMPLETE")
        self.assertFalse(report['review_integrity']['complete'])
        self.assertGreater(report['review_integrity']['pending'], 0)
        self.assertFalse(report['review_summary']['complete'])
        self.assertFalse(report['review_summary']['all_done'])
        self.assertIn('复核结果不完整', (out / 'opencode_review.html').read_text(encoding='utf-8'))
        with sqlite3.connect(out / "facts.db") as db:
            self.assertGreater(db.execute("SELECT count(*) FROM variables").fetchone()[0], 0)
        db.close()
        self.assertTrue((out / "index.html").is_file())
        self.assertTrue((out / "opencode_review.html").is_file())
        self.assertTrue((out / "review/queue.json").is_file())

        # A later fatal run must invalidate BOTH user-facing reports.
        from unittest.mock import patch
        with patch('ecra.cli.prepare', side_effect=ValueError('broken build database')):
            self.assertEqual(run(self.root, no_review=True), 3)
        for name in ('index.html', 'opencode_review.html'):
            self.assertIn('本次扫描失败', (out/name).read_text(encoding='utf-8'))

    def test_missing_sources_and_expected_define(self):
        cfg = self.project({"a.c": "int g;"})
        (self.root / "forgotten.c").write_text("int forgotten;", encoding="utf-8")
        cfg["analysis"]["expected_defines"] = ["STM32H747xx"]
        units, audit = prepare(self.root, cfg)
        self.assertEqual(audit["unlisted_sources"], [])
        self.assertIn('forgotten.c', audit['excluded_from_build'])
        self.assertEqual(units[0]["missing_defines"], ["STM32H747xx"])

    def test_response_file_and_paths_with_spaces(self):
        (self.root / "flags.rsp").write_text('-I"include dir" -DSTM32H747xx -mcpu=cortex-m7', encoding="utf-8")
        unit = normalize(dict(directory=str(self.root), file="a.c", arguments=["arm-none-eabi-gcc", "@flags.rsp", "-c", "a.c", "-o", "out.o"]), self.root, {})
        self.assertIn("-Iinclude dir", unit["arguments"])
        self.assertIn("--target=arm-none-eabi", unit["arguments"])
        self.assertNotIn("out.o", unit["arguments"])

    def test_review_validation(self):
        (self.root / "a.c").write_text("int x;", encoding="utf-8")
        answer = dict(finding_id="GS-1", status="REVIEWED_SAFE", evidence=[dict(file="a.c", line=1)],
                      **{k: "evidence" for k in ("reason", "interleaving", "protection", "impact", "fix", "verification")})
        raw = json.dumps(dict(type="text", part=dict(text=json.dumps(answer))))
        self.assertEqual(parse_answer(raw, "GS-1", self.root)["status"], "REVIEWED_SAFE")
        with self.assertRaises(ValueError):
            parse_answer(raw, "GS-2", self.root)
        answer["evidence"][0]["line"] = 99
        with self.assertRaises(ValueError):
            parse_answer(json.dumps(dict(type="text", part=dict(text=json.dumps(answer)))), "GS-1", self.root)

    def test_macro_array_escape_and_initializer(self):
        cfg = self.project({"a.c": """int g, arr[8]; int *saved=&g;
#define INC(x) ((x)++)
void ISR(void){INC(g);}
void Task(void){int *p=arr; p[0]=1;}
"""})
        facts, _ = self.extract(cfg)
        vs = {v["name"]: v for v in facts["variables"]}
        self.assertTrue(any(a["access_kind"] == "RMW" for a in vs["g"]["accesses"]))
        self.assertTrue(any(a["access_kind"] == "ADDRESS_TAKEN" for a in vs["arr"]["accesses"]))
        self.assertTrue(any(u["kind"] == "STATIC_INITIALIZER_REFERENCE" for u in facts["resolved_pointer_facts"]))

    def test_cpp_namespaces_and_static_members(self):
        cfg = self.project({"a.cpp": """namespace A {int state;} namespace B {int state;}
struct S {static int counter; int ordinary;}; int S::counter;
void ISR(){A::state++;S::counter++;} void Task(){B::state++;S::counter++;}
"""})
        facts, _ = self.extract(cfg)
        self.assertEqual(len([v for v in facts["variables"] if v["name"] == "state"]), 2)
        counter = [v for v in facts["variables"] if v["name"] == "counter"]
        self.assertEqual(len(counter), 1)
        self.assertIn(counter[0]["kind"], {"GLOBAL", "FILE_STATIC", "LOCAL_STATIC"})
        # A non-static data member is not an independent shared object.
        self.assertFalse(any(v["name"] == "ordinary" for v in facts["variables"]))

    def test_opencode_process_queue_cache_and_failures(self):
        cfg = self.project({"a.c": "int g;void ISR(void){g++;}void Task(void){g++;}"})
        facts, report = self.extract(cfg)
        out = self.out
        fake = out / "fake_opencode.py"
        fake.write_text('''import sys,json,os
from pathlib import Path
args=sys.argv[1:]
p=Path(args[args.index('--file')+1])
packet=json.loads(p.read_text(encoding='utf-8'))
cfg=json.loads(os.environ['OPENCODE_CONFIG_CONTENT'])
assert cfg['agent']['ecra-review']['permission']['*']=='deny'
answer=dict(finding_id=packet['finding']['finding_id'],status='CONFIRMED',evidence=[dict(file='a.c',line=1,quote=Path('a.c').read_text().splitlines()[0])])
answer.update({k:'已核对证据' for k in ('reason','interleaving','protection','impact','fix','verification')})
answer.update(__V2__)
answer['summary']='已确认并发风险：'+packet['finding']['variable_name']+' 的模拟访问存在冲突，仅用于协议测试。'
answer['review_type']='VARIABLE' if packet['finding'].get('symbol_id') else 'EVIDENCE_GAP'
answer['evidence'][0]['claim']='协议测试说明'
answer['investigation']=[dict(id=r['id'],assessment='仅用于协议测试',evidence_refs=[1]) for r in packet.get('investigation_requirements', [])]
sys.path.insert(0, __TEST_HELPERS__)
from review_fixtures import completed_jsonl
print(completed_jsonl(answer))
'''.replace('__TEST_HELPERS__',repr(str(ROOT/'tests'))).replace('__V2__',repr(structured_fields())), encoding="utf-8")
        cfg["review"] = dict(enabled=True, command=[sys.executable, str(fake)], retries=0)
        first = review_all(self.root, out, cfg, facts, report, "source1", lambda _: None)
        self.assertTrue(all(r["state"] == "DONE" for r in first), first)
        second = review_all(self.root, out, cfg, facts, report, "source1", lambda _: None)
        self.assertTrue(all(r.get("cached") for r in second))
        damaged = out/'review'/(first[0]['finding_id']+'.result.json')
        content = json.loads(damaged.read_text(encoding='utf-8'))
        content['answer']['evidence'] = []
        damaged.write_text(json.dumps(content), encoding='utf-8')
        repaired = review_all(self.root, out, cfg, facts, report, 'source1', lambda _: None)
        self.assertFalse(repaired[0].get('cached'))
        self.assertTrue(repaired[0]['answer']['evidence'])
        third = review_all(self.root, out, cfg, facts, report, "source2", lambda _: None)
        self.assertFalse(any(r.get("cached") for r in third))
        fake.write_text('print("not JSON events")', encoding="utf-8")
        from ecra.review import ReviewExecutionError
        with self.assertRaises(ReviewExecutionError):
            review_all(self.root, out, cfg, facts, report, "source3", lambda _: None)
        failed = json.loads((out/'review/queue.json').read_text('utf-8'))
        self.assertTrue(all(r["state"] == "TECH_FAILED" for r in failed))

    def test_opencode_timeout_continues_to_next_batch(self):
        cfg = self.project({"a.c": "int g, h;void ISR(void){g++;h++;}void Task(void){g++;h++;}"})
        facts, report = self.extract(cfg)
        fake = self.out/"fake_opencode.py"
        fake.write_text("import time; print('partial-review-evidence',flush=True); time.sleep(5)", encoding="utf-8")
        cfg["review"] = dict(enabled=True, command=[sys.executable, str(fake)], retries=0,
                             timeout_seconds=0.5)
        def checkpoint(results):
            queue = json.loads((self.out/'review/queue.json').read_text(encoding='utf-8'))
            self.assertEqual(len(queue), len(report['findings']))
        results = review_all(self.root, self.out, cfg, facts, report, "fingerprint", lambda _: None, checkpoint)
        self.assertTrue(all(r["state"] == "TECH_FAILED" for r in results))
        self.assertTrue(all('单次调用超过 0.5 秒' in r['error'] for r in results))
        self.assertTrue(all(r['attempt_count'] == 1 and len(r['error']) < 100 for r in results))
        self.assertFalse(list((self.out/'review').glob('*.jsonl')))
        self.assertTrue(all('execution' not in r and 'attempts' not in r for r in results))

    def test_run_command_reviews_all_targets_without_manual_review(self):
        from subprocess import CompletedProcess
        from unittest.mock import patch
        self.project({'a.c': 'int g,h;void ISR(void){g++;h++;}void Task(void){g++;h++;}'},
                     review=dict(enabled=True, command=[sys.executable], workers=1,
                                 retries=0))
        called = []

        def respond(argv, **kwargs):
            packet = json.loads(Path(argv[argv.index('--file')+1]).read_text(encoding='utf-8'))
            fid = packet['finding']['finding_id']
            called.append(fid)
            answer = dict(finding_id=fid, status='CONFIRMED',
                          evidence=[dict(file='a.c', line=1,
                                         quote=(self.root/'a.c').read_text().splitlines()[0],
                                         claim='协议测试说明')],
                          **{k:'已核对源码证据' for k in
                             ('reason','interleaving','protection','impact','fix','verification')})
            answer.update(structured_fields(review_type='VARIABLE'))
            answer['summary'] = '已确认并发风险：' + packet['finding']['variable_name'] + ' 的模拟访问存在冲突，仅用于协议测试。'
            answer['investigation'] = [dict(id=r['id'], assessment='仅用于协议测试',
                                            evidence_refs=[1]) for r in packet.get('investigation_requirements', [])]
            return CompletedProcess(argv, 0, completed_jsonl(answer), '')

        with patch('ecra.review.execute', side_effect=respond):
            self.assertEqual(run(self.root), 1)
        queue = json.loads((self.out/'review/queue.json').read_text(encoding='utf-8'))
        self.assertEqual(len(called), 2)
        self.assertEqual(len(set(called)), 2)
        self.assertTrue(all(r['state'] == 'DONE' for r in queue))
        self.assertIn('复核成功 2', (self.out/'run.log').read_text(encoding='utf-8'))

    def test_review_cache_survives_different_process_hash_seeds(self):
        import os
        from ecra.common import execute
        self.project({'a.c': 'int g; void H(void){g++;} void ISR(void){H();} void Task(void){H();}'})
        fake = self.out/'fake_opencode.py'
        fake.write_text('''import sys,json
from pathlib import Path
p=Path(sys.argv[sys.argv.index('--file')+1])
packet=json.loads(p.read_text(encoding='utf-8'))
finding=packet['finding']
answer=dict(finding_id=finding['finding_id'],status='CONFIRMED',evidence=[dict(file='a.c',line=1,quote=Path('a.c').read_text().splitlines()[0])])
answer.update({k:'已核对源码' for k in ('reason','interleaving','protection','impact','fix','verification')})
answer.update(__V2__)
answer['summary']='已确认并发风险：'+finding['variable_name']+' 的模拟访问存在冲突，仅用于协议测试。'
answer['review_type']='VARIABLE' if finding.get('symbol_id') else 'EVIDENCE_GAP'
answer['evidence'][0]['claim']='协议测试说明'
answer['investigation']=[dict(id=r['id'],assessment='仅用于协议测试',evidence_refs=[1]) for r in packet.get('investigation_requirements', [])]
sys.path.insert(0, __TEST_HELPERS__)
from review_fixtures import completed_jsonl
print(completed_jsonl(answer))
'''.replace('__TEST_HELPERS__',repr(str(ROOT/'tests'))).replace('__V2__',repr(structured_fields())), encoding='utf-8')
        cfg, path = load_config(self.root)
        cfg['review'] = dict(enabled=True, command=[sys.executable, str(fake)], retries=0)
        path.write_text(json.dumps(cfg), encoding='utf-8')
        self.assertEqual(run(self.root, no_review=True), 2)
        for index, seed in enumerate(('1', '2', '3')):
            env = dict(os.environ, PYTHONHASHSEED=seed)
            command = 'run' if index == 1 else 'review'
            proc = execute([sys.executable, str(ROOT/'run_ecra.py'), command, '--legacy-output', '--project', str(self.root)],
                           # This tests cache identity, not scan latency. Full
                           # Clang input verification starts extra processes;
                           # allow loaded Windows CI hosts to finish them.
                           env=env, timeout=120)
            self.assertEqual(proc.returncode, 1, proc.stdout+proc.stderr)
            queue = json.loads((self.out/'review/queue.json').read_text(encoding='utf-8'))
            self.assertTrue(queue)
            self.assertTrue(all(r['state']=='DONE' for r in queue))
            if command == 'run':
                self.assertTrue(all(r.get('cached') for r in queue), queue)
            else:
                self.assertFalse(any(r.get('cached') for r in queue), queue)

    def test_need_more_context_is_cached_on_run_and_review_explicitly_reruns(self):
        from subprocess import CompletedProcess
        from unittest.mock import patch
        cfg = self.project({'a.c': 'int g;void ISR(void){g++;}void Task(void){g++;}'})
        facts, report = self.extract(cfg)
        cfg['review'] = dict(enabled=True, command=[sys.executable], retries=0)
        fid = report['findings'][0]['finding_id']
        answer = dict(finding_id=fid, status='NEED_MORE_CONTEXT', evidence=[],
                      **{k:'尚需补充调度证据' for k in ('reason','interleaving','protection','impact','fix','verification')})
        answer.update(structured_fields('NEED_MORE_CONTEXT'))
        answer['summary'] = '证据不足，暂无法判断：g 的模拟调度条件尚缺证据，需要进一步核实。'
        result = CompletedProcess([], 0, completed_jsonl(answer), '')
        with patch('ecra.review.execute', return_value=result) as execute:
            review_all(self.root, self.out, cfg, facts, report, 'same-input', lambda _:None)
            second = review_all(self.root, self.out, cfg, facts, report, 'same-input', lambda _:None)
            self.assertEqual(execute.call_count, 1)
            self.assertTrue(second[0].get('cached'))
            third = review_all(self.root, self.out, cfg, facts, report, 'same-input', lambda _:None, mode='review')
        self.assertEqual(execute.call_count, 2)
        self.assertFalse(third[0].get('cached'))

    def test_stable_ids_when_lines_are_inserted(self):
        source = "int g;static void F(void){static int s;s++;}void ISR(void){g++;F();}void Task(void){g++;F();}"
        cfg = self.project({"a.c": source})
        facts1, report1 = self.extract(cfg)
        (self.root / "a.c").write_text("\n\n/* New comment */\n" + source, encoding="utf-8")
        facts2, report2 = self.extract(cfg)
        self.assertEqual([v["symbol_id"] for v in facts1["variables"]], [v["symbol_id"] for v in facts2["variables"]])
        self.assertEqual([f["finding_id"] for f in report1["findings"]], [f["finding_id"] for f in report2["findings"]])

    def test_clean_run_excludes_headers_outside_current_build(self):
        self.project({"a.c": "const int table=3; int main(void){return table;}"},
                     contexts=[dict(id="main", kind="MAIN", functions=["main"])])
        self.assertEqual(run(self.root, no_review=True), 0)
        (self.root / "orphan.h").write_text("static int hidden;", encoding="utf-8")
        self.assertEqual(run(self.root, no_review=True), 0)
        report = json.loads((self.out/"reports/global_static_concurrency.json").read_text(encoding="utf-8"))
        self.assertEqual(report["coverage"]["unlisted_headers"], [])
        self.assertEqual(report['findings'], [])
        quality = self.out/'classification_quality.html'
        self.assertTrue(quality.is_file())
        quality_text = quality.read_text(encoding='utf-8')
        self.assertIn('Pre-OpenCode 四分类质量', quality_text)
        self.assertIn('SAFE_PROVEN', quality_text)
        self.assertIn('复核比例', quality_text)
        self.assertTrue(list((self.out/"snapshots").iterdir()))

    def test_corrupt_review_cache_is_reprocessed(self):
        cfg = self.project({"a.c": "int g;void ISR(void){g++;}void Task(void){g++;}"})
        facts, report = self.extract(cfg)
        folder = self.out/"review"
        folder.mkdir()
        (folder / (report["findings"][0]["finding_id"] + ".result.json")).write_text("{broken", encoding="utf-8")
        from subprocess import CompletedProcess
        from unittest.mock import patch
        cfg["review"] = dict(enabled=True, retries=0)
        with mock_runtime(['fixture']), patch('ecra.review.execute', return_value=CompletedProcess([], 1, '', 'item failed')) as invoke:
            results = review_all(self.root, self.out, cfg, facts, report, "x", lambda _: None)
        self.assertTrue(invoke.called)
        self.assertTrue(all(r["state"] == "TECH_FAILED" for r in results))

    def test_review_reuses_facts_and_reruns_completed_candidates(self):
        from subprocess import CompletedProcess
        from unittest.mock import patch
        from ecra.workflow import saved_run, status, checked_scan
        self.project({'a.c': 'int g,h;void ISR(void){g++;h++;}void Task(void){g++;h++;}'},
                     review=dict(enabled=True,command=[sys.executable],retries=0))
        self.assertEqual(run(self.root,no_review=True),2)
        out=self.out
        saved_facts = (out/'facts.json').read_bytes()
        from ecra.cli import execute as real_execute
        validations = []
        def dependency_only(argv, **kwargs):
            request = json.loads(Path(argv[-2]).read_text(encoding='utf-8'))
            self.assertTrue(request.get('dependencies_only'), 'Resume must not extract facts again')
            validations.append(request['unit']['tu_id'])
            return real_execute(argv, **kwargs)
        calls=[]
        interrupt_after_first = True
        def respond(argv, **kwargs):
            nonlocal interrupt_after_first
            packet=json.loads(Path(argv[argv.index('--file')+1]).read_text(encoding='utf-8'))
            if interrupt_after_first and len(calls) == 1:
                interrupt_after_first = False
                raise KeyboardInterrupt
            fid=packet['finding']['finding_id']; calls.append(fid)
            answer=dict(finding_id=fid,status='CONFIRMED',evidence=[dict(file='a.c',line=1,quote=(self.root/'a.c').read_text().splitlines()[0])],
                **{k:'已核对源码证据' for k in ('reason','interleaving','protection','impact','fix','verification')})
            answer.update(structured_fields(review_type='VARIABLE' if packet['finding'].get('symbol_id') else 'EVIDENCE_GAP'))
            answer['summary'] = '已确认并发风险：' + packet['finding']['variable_name'] + ' 的模拟访问存在冲突，仅用于协议测试。'
            answer['evidence'][0]['claim']='协议测试说明'
            answer['investigation']=[dict(id=r['id'],assessment='仅用于协议测试',evidence_refs=[1]) for r in packet.get('investigation_requirements', [])]
            return CompletedProcess(argv,0,completed_jsonl(answer), '')
        with patch('ecra.cli.execute',side_effect=dependency_only), patch('ecra.review.execute',side_effect=respond):
            self.assertEqual(saved_run(self.root),130)
            self.assertEqual(len(calls),1)
            self.assertEqual(status(self.root)['unresolved'],1)
            self.assertFalse((out/'scan.lock').exists())
            cfg,path=load_config(self.root)
            cfg['review']['timeout_seconds']=600
            path.write_text(json.dumps(cfg),encoding='utf-8')
            self.assertEqual(saved_run(self.root),1)
            self.assertEqual(len(calls),3)
            self.assertEqual(saved_run(self.root,render_only=True),1)
            self.assertEqual(len(calls),3)
            self.assertEqual(status(self.root)['unresolved'],0)
        self.assertTrue(validations)
        self.assertEqual((out/'facts.json').read_bytes(), saved_facts)
        self.assertEqual(len(set(calls)),2)
        cfg,path=load_config(self.root)
        cfg['review']['timeout_seconds']=600
        path.write_text(json.dumps(cfg),encoding='utf-8')
        checked_scan(self.root,out,cfg,path)  # review-only settings do not re-extract or reclassify facts
        (self.root/'a.c').write_text('int changed;',encoding='utf-8')
        self.assertEqual(saved_run(self.root), 2)
        stale=json.loads((out/'review/queue.json').read_text(encoding='utf-8'))
        self.assertTrue(all(r['state']=='TECH_FAILED' and '变化' in r['error'] for r in stale))
        self.assertFalse((out/'scan.lock').exists())

    def test_review_failed_cli_retries_only_the_failed_variable(self):
        from subprocess import CompletedProcess
        from unittest.mock import patch
        from ecra.cli import main
        self.project({'a.c': 'int g,h;void ISR(void){g++;h++;}void Task(void){g++;h++;}'},
                     review=dict(enabled=True, command=[sys.executable], retries=0))
        self.assertEqual(run(self.root, no_review=True), 2)
        calls = []
        fail = True

        def respond(argv, **kwargs):
            packet = json.loads(Path(argv[argv.index('--file') + 1]).read_text(encoding='utf-8'))
            fid = packet['finding_id']
            calls.append(fid)
            if fail and len(calls) == 2:
                return CompletedProcess(argv, 1, '', 'synthetic provider error')
            answer = dict(finding_id=fid, status='REVIEWED_SAFE', reason='模拟协议回答。',
                          summary='已验证当前条件下安全：' + packet['finding']['variable_name'] + ' 的模拟访问条件已排除冲突，仅用于协议测试。',
                          evidence=[dict(file='a.c', line=1, claim='模拟测试源码')])
            answer.update(structured_fields('REVIEWED_SAFE'))
            answer.update(interleaving='已核实测试时序。', protection='已核实测试保护。', impact='测试状态不变。',
                          fix='保持现有保护。', verification='已重复检查测试访问。')
            answer['investigation'] = [dict(id=r['id'], assessment='已核实测试证据', evidence_refs=[1])
                                       for r in packet.get('investigation_requirements', [])]
            return CompletedProcess(argv, 0, completed_jsonl(answer), '')

        with patch('ecra.review.execute', side_effect=respond):
            self.assertEqual(main(['review', '--project', str(self.root)]), 2)
            self.assertEqual(len(calls), 2)
            failed_id = calls[-1]
            fail = False
            self.assertEqual(main(['review-failed', '--project', str(self.root)]), 1)
            self.assertEqual(calls, [calls[0], failed_id, failed_id])
            self.assertEqual(main(['review-failed', '--project', str(self.root)]), 1)
            self.assertEqual(len(calls), 3)

    def test_status_reports_empty_review_queue_complete_when_model_disabled(self):
        from ecra.workflow import status
        self.project({'a.c': 'int main(void){return 0;}'},
                     contexts=[dict(id='main', kind='MAIN', functions=['main'])],
                     review=dict(enabled=False))
        self.assertEqual(run(self.root, no_review=True), 0)
        state = status(self.root)
        self.assertTrue(state['review_complete'])
        self.assertFalse(state['review_enabled'])
        self.assertIn('逐项复核已完成', state['next_action'])

    def test_status_rejects_done_label_without_verified_receipt(self):
        from ecra.workflow import status
        self.project({'a.c': 'int shared; void ISR(void){shared++;} '
                             'void Task(void){shared++;}'})
        self.assertEqual(run(self.root, no_review=True), 2)
        queue_file = self.out/'review/queue.json'
        queue = json.loads(queue_file.read_text(encoding='utf-8'))
        self.assertTrue(queue)
        queue[0].update(state='DONE', status='REVIEWED_SAFE',
                        answer=dict(status='REVIEWED_SAFE'))
        queue_file.write_text(json.dumps(queue), encoding='utf-8')
        state = status(self.root)
        self.assertFalse(state['review_complete'])
        self.assertTrue(state['review_receipt_errors'])
        self.assertIn('收据未通过校验', state['next_action'])

    def test_run_rejects_engine_change_during_scan(self):
        from unittest.mock import patch
        self.project({'a.c': 'static int value; int main(void){value=1;return 0;}'},
                     contexts=[dict(id='main', kind='MAIN', functions=['main'])])
        with patch('ecra.workflow.engine_digest', side_effect=['before', 'after']):
            self.assertEqual(run(self.root, no_review=True), 3)
        self.assertFalse((self.out/'scan_state.json').exists())
        failure = json.loads((self.out/'run.json').read_text(encoding='utf-8'))
        self.assertIn('扫描期间分析实现已变化', failure['error'])

    def test_resume_rejects_changed_response_file_but_accepts_unbuilt_source(self):
        from ecra.workflow import saved_run
        self.project({'a.c': 'int g;void ISR(void){g++;}void Task(void){g++;}'})
        (self.root/'outer.rsp').write_text('@inner.rsp',encoding='utf-8')
        (self.root/'inner.rsp').write_text('-DFEATURE=1',encoding='utf-8')
        db=self.root/'compile_commands.json'
        entries=json.loads(db.read_text()); entries[0]['arguments'].insert(1,'@outer.rsp')
        db.write_text(json.dumps(entries))
        self.assertEqual(run(self.root,no_review=True),2)
        manifest=json.loads((self.out/'input_manifest.json').read_text(encoding='utf-8'))
        self.assertIn('inner.rsp',manifest)
        (self.root/'inner.rsp').write_text('-DFEATURE=2',encoding='utf-8')
        self.assertEqual(saved_run(self.root,render_only=True), 2)
        self.assertTrue(all(r['state']=='TECH_FAILED' for r in json.loads((self.out/'review/queue.json').read_text(encoding='utf-8'))))
        (self.root/'inner.rsp').write_text('-DFEATURE=1',encoding='utf-8')
        (self.root/'new.c').write_text('int missed;',encoding='utf-8')
        from ecra.workflow import checked_scan
        cfg, config_file = load_config(self.root)
        checked_scan(self.root, self.out, cfg, config_file)
        # A file outside the selected firmware's compile closure is not a new
        # input. Adding its DB entry would change the manifest and fail closed.
        self.assertNotIn('new.c', manifest)

    def test_doctor_preserves_previous_run_and_reports_even_on_failure(self):
        from unittest.mock import patch
        self.project({'a.c':'int g;void ISR(void){g++;}void Task(void){g++;}'})
        run(self.root,no_review=True)
        out=self.out
        before={name:(out/name).read_bytes() for name in ('run.json','run.log','index.html','opencode_review.html','scan_state.json')}
        self.assertEqual(run(self.root,doctor_only=True),0)
        with patch('ecra.cli.prepare',side_effect=ValueError('missing database')):
            self.assertEqual(run(self.root,doctor_only=True),3)
        cfg,path=load_config(self.root)
        cfg['review']=dict(enabled=True,command=['ecra-missing-opencode-for-test'])
        path.write_text(json.dumps(cfg),encoding='utf-8')
        self.assertEqual(run(self.root,doctor_only=True),2)
        self.assertEqual(before,{name:(out/name).read_bytes() for name in before})

    def test_saved_report_rejects_damaged_facts(self):
        from ecra.workflow import saved_run
        self.project({'a.c':'int g;void ISR(void){g++;}void Task(void){g++;}'})
        run(self.root,no_review=True)
        facts=self.out/'facts.json'
        data=json.loads(facts.read_text(encoding='utf-8')); data['accesses']=[]
        facts.write_text(json.dumps(data),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'事实'):
            saved_run(self.root,render_only=True)

    def test_saved_report_does_not_trust_an_unmatched_safe_receipt(self):
        from ecra.workflow import saved_run
        self.project({'a.c':'int g;void ISR(void){g++;}void Task(void){g++;}'})
        run(self.root,no_review=True)
        out=self.out
        queue=out/'review/queue.json'
        rows=json.loads(queue.read_text(encoding='utf-8'))
        rows[0].update(state='DONE',status='REVIEWED_SAFE',answer={'reason':'old receipt from another scan'})
        queue.write_text(json.dumps(rows),encoding='utf-8')
        self.assertEqual(saved_run(self.root,render_only=True),2)
        rows=json.loads(queue.read_text(encoding='utf-8'))
        self.assertEqual(rows[0]['state'],'TECH_FAILED')
        self.assertNotIn('answer',rows[0])
        report=json.loads((out/'reports/global_static_concurrency.json').read_text(encoding='utf-8'))
        self.assertEqual(report['review_summary']['reviewed_safe_or_false_positive'],0)


if __name__ == "__main__":
    unittest.main()
