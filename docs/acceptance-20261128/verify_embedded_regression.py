"""Run selected existing source tests using the final ZIP's interpreter, ECRA modules, DLL and compilers."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
from xml.etree import ElementTree as ET


GROUPS={
    'design':['test_design_acceptance'],
    'timing':['test_dynamic_predefined','test_macro_semantics'],
    'irq':['test_nvic_recovery','test_preopencode_classification','test_protection_index','test_vector_contexts'],
    'git':['test_independent_git'],
    'legacy':['test_multicore_publication'],
    'targets':['test_object_firmware_target','test_mingw_cmake_target'],
    'generated':['test_working_cmake_full'],
    'dependencies':['test_build_preflight'],
    'archive':['test_human_reviews']
}


def parse():
    parser=argparse.ArgumentParser(description=__doc__)
    for field in ('engine','source','evidence'):
        parser.add_argument('--'+field,type=Path,required=True)
    parser.add_argument('--group',choices=list(GROUPS),action='append')
    parser.add_argument('--worker',choices=list(GROUPS))
    parser.add_argument('--work',type=Path)
    return parser.parse_args()


def worker(args):
    engine=args.engine.resolve(strict=True)
    work=args.work.resolve(strict=True)
    assert Path(sys.executable).resolve()==(engine/'runtime/python.exe').resolve()
    sys.path.insert(0,str(work/'test-driver'))
    sys.path.insert(0,str(work/'cases'))
    sys.path.insert(0,str(engine))
    import pytest
    import ecra
    import yaml
    from clang import cindex
    from ecra.portable import tool_environment,tool_path
    env=tool_environment()
    local_git=str(Path(tool_path('git')).parent)
    os.environ['PATH']=os.pathsep.join((local_git,env['PATH']))
    group=args.worker
    tools={tool:str(Path(shutil.which(tool)).resolve(strict=True)) for tool in ('git','cmake','ninja','mingw32-make','arm-none-eabi-gcc')}
    assert all(Path(p).is_relative_to(engine/'tools') for p in tools.values()),tools
    dll=Path(cindex.conf.lib._name).resolve(strict=True)
    paths={k:str(Path(m.__file__).resolve(strict=True)) for k,m in [('ecra',ecra),('clang',cindex),('yaml',yaml)]}
    assert dll.is_relative_to(engine) and all(Path(p).is_relative_to(engine) for p in paths.values())
    receipt=dict(engine=str(engine),python=sys.executable,libclang=str(dll),tools=tools,modules=paths,tests=GROUPS[group])
    evidence=args.evidence.resolve(strict=True)
    selected=[str(work/'cases/tests'/(m+'.py')) for m in GROUPS[group]]
    invocation=['-q','--tb=short','-p','no:cacheprovider','--rootdir='+str(work/'cases'),'--junitxml='+str(evidence/(group+'.xml')),*selected]
    receipt.update(arguments=invocation,pytest=str(Path(pytest.__file__).resolve()),passed=False)
    path=evidence/(group+'.json')
    path.write_text(json.dumps(receipt,ensure_ascii=False,indent=2),'utf8')
    started=time.monotonic()
    result=pytest.main(invocation)
    counts=dict(tests=0,failures=0,errors=0,skipped=0)
    for suite in ET.parse(evidence/(group+'.xml')).getroot().iter('testsuite'):
        for key in counts:counts[key]+=int(suite.get(key,0))
    wrong={name:m.__file__ for name,m in list(sys.modules.items()) if (name=='ecra' or name.startswith('ecra.')) and getattr(m,'__file__',None) and not Path(m.__file__).resolve().is_relative_to(engine)}
    receipt.update(exit=int(result),seconds=round(time.monotonic()-started,2),counts=counts,foreign_product_modules=wrong)
    receipt['passed']=bool(int(result)==0 and counts['tests']>0 and not any(counts[k] for k in ('failures','errors','skipped')) and not wrong)
    path.write_text(json.dumps(receipt,ensure_ascii=False,indent=2),'utf8')
    return int(not receipt['passed'])


def main():
    args=parse()
    if args.worker:return worker(args)
    root=args.engine.resolve(strict=True)
    source=args.source.resolve(strict=True)
    output=args.evidence.resolve()
    output.mkdir(parents=True,exist_ok=False)
    work=root/'workspace/acceptance'/('embedded-tests-'+uuid.uuid4().hex[:10])
    work.mkdir(parents=True,exist_ok=False)
    driver=work/'test-driver';driver.mkdir()
    cases=work/'cases';cases.mkdir()
    # Only the test framework comes from the development interpreter. Keep its imports
    # separate from product dependencies; never add the developer's site-packages directory.
    for name in ('pytest','_pytest','iniconfig','packaging','pluggy','pygments','colorama','exceptiongroup','tomli','typing_extensions','py'):
        spec=importlib.util.find_spec(name)
        if spec is None:continue
        if spec.submodule_search_locations:
            shutil.copytree(next(iter(spec.submodule_search_locations)),driver/name,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        else:
            module=Path(spec.origin)
            shutil.copyfile(module,driver/module.name)
    # D01–D20 are the test input firmware supplied by the source handoff.
    for name,base in [('tests',source),('examples',source),('config',root)]:
        shutil.copytree(base/name,cases/name,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    windows=Path(os.environ['SystemRoot'])
    env=dict(os.environ,PATH=os.pathsep.join(map(str,(windows/'System32',windows))),PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1',
             PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',ECRA_PORTABLE_ROOT=str(root),TEMP=str(work),TMP=str(work))
    for key in ('PYTHONPATH','PYTHONHOME','OPENCODE_DB'):env.pop(key,None)
    rows={}
    for group in args.group or list(GROUPS):
        cmd=[root/'runtime/python.exe','-B','-X','utf8',Path(__file__).resolve(),'--engine',root,'--source',source,
             '--evidence',output,'--worker',group,'--work',work]
        with (output/(group+'.log')).open('xb') as log:
            # Existing CLI integration cases run the public relative run_ecra.py entry.
            code=subprocess.run(list(map(str,cmd)),env=env,cwd=root,stdout=log,stderr=subprocess.STDOUT).returncode
        rows[group]=dict(code=code,command=list(map(str,cmd)))
        (output/'receipt.json').write_text(json.dumps(dict(passed=all(x['code']==0 for x in rows.values()) and len(rows)==len(args.group or GROUPS),actions=rows,work=str(work)),ensure_ascii=False,indent=2),'utf8')
    return int(any(item['code']!=0 for item in rows.values()))


if __name__=='__main__':
    raise SystemExit(main())
