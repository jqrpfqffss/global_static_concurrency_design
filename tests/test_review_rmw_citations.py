"""A safety claim and a literal C operand must agree with the archived preempting update sites."""
import json
from pathlib import Path
from subprocess import CompletedProcess
from unittest import TestCase
from unittest.mock import patch

from ecra.review import build_variable_review_packet, parse_answer, review_all, verify_receipt
from ecra.review_contract import RMWFactConflictError
from ecra.review_packet import validation_packet
from tests import test_ecra as fixtures
from tests.test_review_contract import answer_for
from tests.review_fixtures import mock_runtime


class DirectRMWCitations(TestCase):
    setUp = fixtures.ProjectTest.setUp
    project = fixtures.ProjectTest.project
    extract = fixtures.ProjectTest.extract

    def packet(self, *, protected=False):
        source='''volatile unsigned events;
volatile unsigned ticks;
void TIM2_IRQHandler(void)
{
    ++ticks;
    ++events;
}
int main(void)
{
    for (;;) {
        MASK
        ++ticks;
        ++events;
        RESTORE
    }
}
'''
        code=source.replace('MASK','__asm volatile("cpsid i");' if protected else '').replace(
            'RESTORE','__asm volatile("cpsie i");' if protected else '')
        contexts=[dict(id='irq',kind='ISR',functions=['TIM2_IRQHandler']),dict(id='main',kind='MAIN',functions=['main'])]
        config=self.project({'app.c':code},contexts=contexts)
        facts,report=self.extract(config)
        var=next(v for v in facts['variables'] if v['name']=='events')
        from ecra.cli import safe_review_samples
        findings=report['findings']+safe_review_samples(facts,len(facts['variables']))
        finding=next(f for f in findings if f['symbol_id']==var['symbol_id'])
        packet=build_variable_review_packet(self.root,facts,finding,facts_path='facts',shared_path='shared',report_path='report')
        return packet,config,facts,dict(report,findings=[finding])

    def reply(self,packet,status,locations):
        answer=answer_for(status,packet['finding_id'],'events')
        answer['evidence']=[dict(file='app.c',line=n,claim=c) for n,c in locations]
        return answer

    def test_conflicting_locations_and_safe_without_counterevidence_get_a_semantic_challenge(self):
        packet,*_=self.packet()
        pair=packet['unprotected_rmw_pair']
        self.assertEqual({(a['context'],a['line']) for a in pair['sites']},{('main',13),('irq',6)})
        path=Path(self.root)/'packet.json'
        path.write_text(json.dumps(packet),'utf8')
        self.assertEqual(validation_packet(path)['unprotected_rmw_pair'],pair)
        for status,locations in [
            ('REVIEWED_SAFE',[(1,'变量定义'),(6,'中断 ++events'),(13,'前台 ++events')]),
            ('FALSE_POSITIVE',[(1,'一个写入者')]),
            ('REVIEWED_SAFE',[(1,'声明'),(3,'中断入口'),(8,'主函数入口'),(10,'循环'),(12,'另一个计数')]),
            ('CONFIRMED',[(5,'++events; 中断中的确切写入'),(12,'前台 ++events')]),
        ]:
            with self.subTest(status=status):
                answer=self.reply(packet,status,locations)
                with self.assertRaises(RMWFactConflictError):
                    parse_answer(json.dumps(answer),packet['finding_id'],self.root,packet=packet)
        for status,locations in [
            ('CONFIRMED',[(6,'中断 ++events'),(13,'前台 ++events')]),
            ('NEED_MORE_CONTEXT',[(1,'还需运行期条件')]),
            ('LIKELY',[(5,'++ticks 后才发生 ++events')]),
        ]:
            answer=self.reply(packet,status,locations)
            self.assertEqual(parse_answer(json.dumps(answer),packet['finding_id'],self.root,packet=packet),answer)
        # The already-signed historical answer retains its original protocol.
        historic={k:v for k,v in packet.items() if k!='unprotected_rmw_pair'}
        answer=self.reply(packet,'REVIEWED_SAFE',[(1,'以前的单生产者判断')])
        self.assertEqual(parse_answer(json.dumps(answer),packet['finding_id'],self.root,packet=historic),answer)
        previous=dict(packet,unprotected_rmw_pair={k:v for k,v in pair.items() if k!='proof_version'})
        old=self.reply(packet,'REVIEWED_SAFE',[(3,'中断入口'),(8,'主函数入口')])
        self.assertEqual(parse_answer(json.dumps(old),packet['finding_id'],self.root,packet=previous),old)
        (self.root/'contract.c').write_text('/* events is a best-effort activity indicator. The consumer explicitly permits dropped increments. */\n','utf8')
        supported=self.reply(packet,'REVIEWED_SAFE',[(13,'计数可能丢增量')])
        supported['evidence'].append(dict(file='contract.c',line=1,claim='调用方明确定义为可丢更新的活动指示器'))
        self.assertEqual(parse_answer(json.dumps(supported),packet['finding_id'],self.root,packet=packet),supported)

    def test_proven_masks_do_not_impose_an_additional_safe_answer_requirement(self):
        packet,*_=self.packet(protected=True)
        self.assertNotIn('unprotected_rmw_pair',packet)
        answer=self.reply(packet,'REVIEWED_SAFE',[(11,'前台临界区开始'),(14,'临界区结束')])
        self.assertEqual(parse_answer(json.dumps(answer),packet['finding_id'],self.root,packet=packet),answer)

    def test_delimiters_cannot_substantiate_a_claim_of_two_literal_updates(self):
        packet,*_=self.packet()
        # A real response placed both updates on braces and cited a different variable's declaration.
        wrong=self.reply(packet,'CONFIRMED',[(2,'events 为全局 volatile 变量'),
            (7,'主循环执行 ++events 读改写'),(9,'中断执行 ++events 读改写')])
        with self.assertRaises(RMWFactConflictError):
            parse_answer(json.dumps(wrong),packet['finding_id'],self.root,packet=packet)
        legacy=dict(packet,unprotected_rmw_pair=dict(packet['unprotected_rmw_pair'],proof_version=2))
        self.assertEqual(parse_answer(json.dumps(wrong),packet['finding_id'],self.root,packet=legacy),wrong)
        # A scope boundary is legitimate supplementary evidence for the two actual updates.
        supported=self.reply(packet,'CONFIRMED',[(6,'中断执行 ++events'),(13,'前台执行 ++events'),(7,'++events 所在中断函数的结束位置')])
        self.assertEqual(parse_answer(json.dumps(supported),packet['finding_id'],self.root,packet=packet),supported)

    def test_function_entry_cannot_substitute_for_the_missing_member_of_a_confirmed_pair(self):
        packet,*_=self.packet()
        locations=[(1,'变量定义'),(3,'访问点 1：++events; - ISR 上下文 RMW 操作，无保护'),
                   (13,'访问点 2：++events; - Main 上下文 RMW 操作，无保护')]
        answer=self.reply(packet,'CONFIRMED',locations)
        with self.assertRaises(RMWFactConflictError):
            parse_answer(json.dumps(answer),packet['finding_id'],self.root,packet=packet)
        old=dict(packet,unprotected_rmw_pair=dict(packet['unprotected_rmw_pair'],proof_version=3))
        self.assertEqual(parse_answer(json.dumps(answer),packet['finding_id'],self.root,packet=old),answer)

        # A genuine different line can explain e.g. an independent access or a caller's application contract.
        (self.root/'consumer.c').write_text('void record_lost_event(void) { errors++; }\n','utf8')
        independent=self.reply(packet,'CONFIRMED',[(13,'前台更新')])
        independent['evidence'].append(dict(file='consumer.c',line=1,claim='独立的消费端错误处理'))
        self.assertEqual(parse_answer(json.dumps(independent),packet['finding_id'],self.root,packet=packet),independent)
        uncertain=self.reply(packet,'NEED_MORE_CONTEXT',[(1,'只核实了声明')])
        self.assertEqual(parse_answer(json.dumps(uncertain),packet['finding_id'],self.root,packet=packet),uncertain)

    def test_response_is_reread_once_and_accepted_only_with_the_new_evidence(self):
        packet,cfg,facts,report=self.packet()
        cfg['review'].update(enabled=True,workers=1,retries=0)
        bad=self.reply(packet,'REVIEWED_SAFE',[(1,'声明'),(6,'普通自增'),(13,'普通自增')])
        good=self.reply(packet,'CONFIRMED',[(6,'中断 ++events'),(13,'前台 ++events')])
        for case,answers in [('corrected',[bad,good]),('still-invalid',[bad,bad])]:
            with self.subTest(case=case):
                responses=[CompletedProcess([],0,json.dumps(answer,ensure_ascii=False),'') for answer in answers]
                with mock_runtime(['synthetic-cli']),patch('ecra.review.execute',side_effect=responses):
                    out=self.root/'.ecra'/case
                    row,=review_all(self.root,out,cfg,facts,report,'scan',lambda _:None)
                self.assertEqual(row['format_fix_count'],0)
                if case=='corrected':
                    self.assertEqual([a['stage'] for a in row['attempts']],['ANALYZE','RMW_FACT_CHALLENGE'])
                    self.assertEqual(row['state'],'DONE',row.get('error'))
                    self.assertEqual(verify_receipt(self.root,out/'review',row)['status'],'CONFIRMED')
                else:
                    self.assertEqual(row['state'],'TECH_FAILED')
                    self.assertEqual((row['attempt_count'], row['failure_stage']), (2,'RMW_FACT_CHALLENGE'))
                    self.assertNotIn('answer',row)

    def test_unavailable_citation_gets_one_source_read_instead_of_a_format_only_request(self):
        packet,cfg,facts,report=self.packet()
        cfg['review'].update(enabled=True,workers=1,retries=0)
        bad=self.reply(packet,'CONFIRMED',[(6,'中断 ++events')])
        bad['evidence'][0]['file']='other_project/app.c'
        good=self.reply(packet,'CONFIRMED',[(6,'中断 ++events'),(13,'前台 ++events')])
        for final,expected in ((good,'DONE'),(bad,'TECH_FAILED')):
            answers=[CompletedProcess([],0,json.dumps(x,ensure_ascii=False),'') for x in (bad,final)]
            with mock_runtime(['synthetic-cli']),patch('ecra.review.execute',side_effect=answers) as calls:
                row,=review_all(self.root,self.root/'.ecra'/expected,cfg,facts,report,'scan',lambda _:None)
            self.assertEqual(row['state'],expected,row.get('error'))
            if expected == 'DONE':
                self.assertEqual([a['stage'] for a in row['attempts']],['ANALYZE','SOURCE_CITATION_CHALLENGE'])
            else:
                self.assertEqual((row['attempt_count'],row['failure_stage']), (2,'SOURCE_CITATION_CHALLENGE'))
            self.assertEqual(row['format_fix_count'],0)
            prompt=calls.call_args.kwargs.get('input') or calls.call_args.args[0][-1]
            self.assertIn('app.c',prompt)
