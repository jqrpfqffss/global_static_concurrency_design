"""Exercise real launch, port conflict and retry with independent Studio data."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import Request, urlopen
from uuid import uuid4

def run(engine, evidence):
    from playwright.sync_api import sync_playwright, expect
    sys.path.insert(0, str(engine))
    from ecra.studio.process_budget import ProcessBudget
    from ecra.studio.write_guard import OwnedProcess
    from ecra.opencode_command import WindowsCommand
    evidence.mkdir(parents=True, exist_ok=False)
    logdir = evidence / 'logs'
    logdir.mkdir()
    receipt = dict(engine=str(engine), steps=[], passed=False)
    def start(slot, port, label, stack):
        name = 'port-' + slot
        data = engine / 'workspace/data-roots' / name
        session = data / ('work/' + label + '.json')
        env = dict(os.environ, PYTHONIOENCODING='utf-8')
        cmd = [os.environ['COMSPEC'], '/d', '/s', '/c']
        tail = [str(engine/'ECRA.cmd'), '--no-browser', '--data-root', str(data), '--port', str(port), '--session-file', str(session)]
        args = WindowsCommand(cmd + tail)
        args.windows_command_line = subprocess.list2cmdline(cmd) + ' "' + subprocess.list2cmdline(tail) + '"'
        output = stack.enter_context((logdir/(label+'.log')).open('wb'))
        child = OwnedProcess(args, env=env, cwd=evidence, log=output)
        stack.callback(child.close)
        budget=ProcessBudget(768*1024**2)
        stack.callback(budget.close)
        budget.assign(child)
        child.resume()
        return child, session
    def ready(child, session):
        end = time.monotonic()+60
        while time.monotonic()<end and child.poll() is None:
            if session.is_file():
                try:
                    info=json.loads(session.read_text('utf-8'))
                    request=Request('http://'+info['authority']+'/api/bootstrap', headers={'X-ECRA-Session':info['token']})
                    with urlopen(request,timeout=2) as response: payload=json.load(response)
                    return info,payload
                except (OSError,ValueError):
                    pass
            time.sleep(.1)
        raise RuntimeError('Studio did not become ready; see the corresponding diagnostic')
    try:
        with sync_playwright() as runtime, ExitStack() as stack:
            browser=runtime.chromium.launch(channel='chrome',headless=True)
            stack.callback(browser.close)
            first_slot=uuid4().hex[:12]
            second_slot=uuid4().hex[:12]
            first, first_session=start(first_slot,0,'original',stack)
            original,_=ready(first,first_session)
            page=browser.new_page();page.goto(original['url'])
            expect(page.get_by_role('link',name='工程配置',exact=True)).to_be_visible()
            occupied=int(original['authority'].rsplit(':',1)[1])
            second, rejected=start(second_slot,occupied,'occupied',stack)
            end=time.monotonic()+30
            while second.poll() is None and time.monotonic()<end:time.sleep(.1)
            code=second.poll()
            diagnostic=(logdir/'occupied.log').read_bytes()
            assert code is not None and code!=0 and not rejected.exists()
            assert b'10048' in diagnostic or b'10013' in diagnostic, diagnostic[-512:]
            ready(first,first_session)
            receipt['steps'].append(dict(step='occupied port rejected; first instance still responds',exit=code,port=occupied))
            retry,retry_session=start(second_slot,0,'retry',stack)
            new,_=ready(retry,retry_session)
            assert new['authority']!=original['authority']
            second_page=browser.new_page();second_page.goto(new['url'])
            second_page.get_by_role('link',name='工程配置',exact=True).click()
            expect(second_page.get_by_label('工程名称',exact=True)).to_be_visible()
            page.get_by_role('link',name='历史与对比',exact=True).click()
            second_page.screenshot(path=str(evidence/'retry-project.png'))
            page.screenshot(path=str(evidence/'first-history.png'))
            receipt['steps'].append(dict(step='two active sessions use separate slots and accept different navigation',distinct=True))
            receipt['passed']=True
    finally:
        (evidence/'receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),'utf8')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine',required=True,type=Path)
    parser.add_argument('--evidence',required=True,type=Path)
    opts=parser.parse_args()
    run(opts.engine.resolve(),opts.evidence.resolve())
