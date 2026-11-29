from pathlib import Path
import argparse, hashlib, json, re, xml.etree.ElementTree as ET


def main():
    arg=argparse.ArgumentParser(description='Check the identities of all requested pytest nodes and count reported subtests separately.')
    for name in ('execution','xml','log','evidence'):
        arg.add_argument('--'+name,type=Path,required=True)
    args=arg.parse_args()
    d=json.loads(args.execution.read_text('utf8'))
    nodes=[n for n in d['command'] if n.startswith('tests/') and '::' in n]
    expected={n.split('::')[-2]+'.'+n.split('::')[-1] for n in nodes}
    assert len(expected)==len(nodes)==d['test_node_count']
    root=ET.parse(args.xml).getroot()
    cases=list(root.iter('testcase'))
    actual={c.attrib['classname'].split('.')[-1]+'.'+c.attrib['name'] for c in cases}
    assert actual==expected,(sorted(expected-actual),sorted(actual-expected))
    for case in cases:
        assert not any(case.find(tag) is not None for tag in ('failure','error','skipped'))
    suites=list(root.iter('testsuite'))
    counts={k:sum(int(s.attrib.get(k,0)) for s in suites) for k in ('tests','errors','failures','skipped')}
    log=args.log.read_text('utf8',errors='replace')
    match=re.search(r'(\d+) passed, (\d+) subtests passed in',log)
    assert match and int(match.group(1))==len(nodes)
    subs=int(match.group(2))
    assert counts=={'tests':len(nodes)+subs,'errors':0,'failures':0,'skipped':0} and d['exit']==0
    result=dict(passed=True,root=d['root'],source=d['exact_source'],requested_nodes=sorted(expected),
                tests=len(nodes),subtests=subs,seconds=d['seconds'],actual_pytest_exit=d['exit'],junit_counts=counts,
                xml_sha256=hashlib.sha256(args.xml.read_bytes()).hexdigest(),log_sha256=hashlib.sha256(args.log.read_bytes()).hexdigest())
    args.evidence.write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf8')


if __name__=='__main__':
    main()
