"""Compare native OpenCode JSONL, immutable receipts, per-invocation ownership and the actual external database."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys


def readonly(path):
    return closing(sqlite3.connect(path.resolve(strict=True).as_uri()+'?mode=ro',uri=True))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for field in ('engine','archive','database','sequence','evidence'):
        parser.add_argument('--'+field,required=True,type=Path)
    args=parser.parse_args()
    sys.path.insert(0,str(args.engine.resolve(strict=True)))
    from ecra.scan_persistence import runtime
    from ecra.review_archive import archived_file
    from ecra.review_opencode_sessions import session_from_jsonl

    history=json.loads(args.sequence.read_text('utf-8-sig'))
    assert history['previous_results_identical'] and history['unrelated_sessions_unchanged']
    assert history['owned_model_unloaded'] and len(history['before'])==4
    assert all(x['previous_session_count']==x['preserved_previous'] and not x['previous_removed'] for x in history['operations'])
    assert history['operations'][-1]['stages'][-1]['progress']==dict(total=4,done=4,tech_failed=0,pending=0)
    assert history['operations'][2]['passed'] and len(history['operations'][2]['unselected_untouched'])==3
    assert [r['progress']['done'] for r in history['operations'][3]['stages']]==[2,3]
    rows={r['finding_id']:r for r in runtime(args.archive)['reviews']}
    assert set(rows)==set(history['after']) and all(r['state']=='DONE' for r in rows.values())
    with readonly(args.database) as tx:
        present={v[0] for v in tx.execute('SELECT id FROM session')}
    ledgers={}
    trace=[]
    for path in (args.archive/'opencode-session-cleanup').glob('*/ownership.sqlite3'):
        with readonly(path) as tx:
            tx.row_factory=sqlite3.Row
            for entry in tx.execute('SELECT * FROM calls'):
                row=rows[entry['finding_id']]
                sid=entry['session_id']
                current=entry['review_request']==row['review_request']
                if current and sid:
                    assert entry['review_state']=='DONE' and entry['cleanup_state']=='DELETED' and sid not in present
                    group='成功归档并删除'
                elif entry['review_state']=='TECH_FAILED':
                    assert not current and entry['cleanup_state']=='RETAINED' and sid in present
                    group='技术失败保留诊断'
                elif sid:
                    assert not current and entry['review_state']=='PENDING' and entry['cleanup_state']=='WAITING_FOR_ARCHIVE' and sid in present
                    group='中断请求未获有效归档，保留'
                else:
                    assert not current and entry['cleanup_state']=='SKIPPED_UNVERIFIABLE' and entry['reason']
                    group='无可确认会话身份，保留'
                if sid:
                    assert sid not in ledgers
                    ledgers[sid]=group
                trace.append(dict(finding=row['finding_id'],request=entry['review_request'],session_hash=hashlib.sha256(sid.encode()).hexdigest() if sid else None,process=entry['process_state'],ledger=entry['cleanup_state'],in_database=(sid in present) if sid else None,observed=group))
    answers={}
    for fid,row in rows.items():
        own=[]
        for attempt in row['attempts'][row['attempt_start']:]:
            name=attempt['stdout_file']
            stream=archived_file(args.archive,name,fid)
            contents=stream.read_bytes()
            assert hashlib.sha256(contents).hexdigest()==attempt['stdout_sha256']
            sid,candidates,error=session_from_jsonl(contents.decode('utf-8-sig'))
            assert sid and candidates=={sid} and not error
            state=ledgers.get(sid)
            if state is None:
                assert sid in present and not any(r['finding']==fid for r in trace)
                state='关闭清理时按原约定保留'
            else:
                assert state=='成功归档并删除'
            own.append(dict(session_hash=hashlib.sha256(sid.encode()).hexdigest(),state=state))
        assert own and row['answer']['finding_id']==fid and row['answer']['evidence']
        answers[fid]=dict(verdict=row['answer']['status'],source_evidence=row['answer']['evidence'],stdout=history['after'][fid]['stdout'],current_calls=own)
    counts=Counter(x['observed'] for x in trace)
    assert set(counts)=={'成功归档并删除','技术失败保留诊断','中断请求未获有效归档，保留','无可确认会话身份，保留'}
    assert sum(y['state']=='关闭清理时按原约定保留' for x in answers.values() for y in x['current_calls'])==1
    doc=dict(passed=True,sha256=history['sha256'],engine=history['engine'],scan=history['scan'],sequence=str(args.sequence),database=str(args.database),operations=history['operations'],previous_results_identical=True,unrelated_sessions_unchanged=True,cleanup_counts=dict(counts),calls=trace,answers=answers,
             initial_harness_result='The earlier all-sessions-absent expectation also counted failed, interrupted and cleanup-disabled calls. This independent check reads each actual archive and external session row, enforcing the documented policy for that invocation.')
    with args.evidence.open('x',encoding='utf8') as out:json.dump(doc,out,ensure_ascii=False,indent=2)


if __name__=='__main__':
    main()
