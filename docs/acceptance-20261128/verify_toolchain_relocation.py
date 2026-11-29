"""Audit raw field differences caused by two actual compiler installations, retaining every original value."""
import argparse
from collections import Counter
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('fields', 'engine', 'before-tools', 'after-tools', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.engine.resolve(strict=True)))
    from ecra.common import digest
    from ecra.scan_store import EvidenceProvider
    raw = json.loads(args.fields.read_text('utf8'))
    roots = [p.resolve(strict=True) for p in (args.before_tools, args.after_tools)]
    facts = [EvidenceProvider(Path(raw[side])/'scan.db').load('facts') for side in ('before','after')]
    tus = [{u['source_file']: u for u in f['translation_units']} for f in facts]
    verified = {}
    directories = {}
    closure_checks = {}
    compiler_aliases = {}

    @lru_cache(None)
    def sha(path):
        h = hashlib.sha256()
        with path.open('rb') as s:
            for block in iter(lambda:s.read(2**20), b''):
                h.update(block)
        return h.hexdigest()

    @lru_cache(None)
    def file_pair(relative):
        a,b = [root/relative for root in roots]
        if not a.is_file() or not b.is_file() or sha(a)!=sha(b):
            return False
        verified[relative.as_posix()] = sha(a)
        return True

    @lru_cache(None)
    def same_target(relative):
        a,b = [root/relative for root in roots]
        if not (a.is_dir() and b.is_dir()):
            return file_pair(relative)
        inventories = [{v.relative_to(base) for v in base.rglob('*') if v.is_file()} for base in (a,b)]
        same = bool(inventories[0] and inventories[0]==inventories[1] and
                    all(file_pair(relative/item) for item in sorted(inventories[0])))
        directories[relative.as_posix()] = {'counts':[len(entries) for entries in inventories],'identical':same}
        return same

    def mapped_file(before, after):
        try:
            relative = Path(before).relative_to(roots[0])
            return relative == Path(after).relative_to(roots[1]) and same_target(relative)
        except (TypeError, ValueError, OSError):
            return False

    @lru_cache(None)
    def compiler_input(side, original, tu):
        """Bind the retained CMake spelling to this archive's recorded physical compiler."""
        archive = Path(raw[('before', 'after')[side]])
        path = Path(original)
        try:
            manifest = json.loads((archive/'input_manifest.json').read_text('utf-8-sig'))
            closure = json.loads((archive/'input_closure.json').read_text('utf-8-sig'))
            rows = [u for u in closure['units'] if u['source_file'] == tu]
            if len(rows) != 1 or rows[0]['original_arguments'][0] != original:
                return None
            candidates = [Path(k) for k in manifest if Path(k).name.casefold() == path.name.casefold()]
            if len(candidates) != 1:
                return None
            physical = candidates[0].resolve(strict=True)
            rel = physical.relative_to(roots[side])
            recorded = manifest[str(candidates[0])] if str(candidates[0]) in manifest else next(
                value for key, value in manifest.items() if Path(key) == candidates[0])
            if sha(physical) != recorded:
                return None
            if path == physical:
                return rel
            if os.name != 'nt' or not path.drive or len(path.parts) < 3:
                return None
            tools = roots[side].parent
            alias = tools.parent/'workspace'/'a'/path.parts[1]
            if (tools.name != 'tools' or alias.name != hashlib.sha256(str(tools).casefold().encode()).hexdigest()[:32]
                    or alias.lstat().st_reparse_tag != stat.IO_REPARSE_TAG_MOUNT_POINT
                    or not alias.samefile(tools) or not alias.joinpath(*path.parts[2:]).samefile(physical)):
                return None
            from ecra.windows_build_alias import retained_spelling
            live = retained_spelling(alias.parent)/alias.name
            if not live.joinpath(*path.parts[2:]).samefile(physical):
                return None
            compiler_aliases[original] = dict(junction=str(alias), physical_tools=str(tools),
                live_alias=str(live), compiler=str(physical), recorded_sha256=recorded)
            return rel
        except (KeyError, IndexError, ValueError, OSError, StopIteration):
            return None

    def manifest_includes(identity):
        if identity in closure_checks:
            return closure_checks[identity]
        values = [units[identity]['includes'] for units in tus]
        def key(side,name):
            p=Path(name)
            if p.is_relative_to(roots[side]):
                rel=p.relative_to(roots[side])
                if not file_pair(rel):raise ValueError('Different header '+str(rel))
                return ('compiler',rel.as_posix())
            if not p.is_file():raise ValueError('No longer available '+str(p))
            return ('source',str(p.resolve()),sha(p))
        try:
            same = Counter(key(0,p) for p in values[0])==Counter(key(1,p) for p in values[1])
        except (ValueError,OSError):
            same=False
        closure_checks[identity]=dict(counts=list(map(len,values)),identical=same)
        return closure_checks[identity]

    def access_identity(path):
        site = []
        for f in facts:
            item=f['diff_dependency_storage']
            for key in path[:-1]:
                item=item[key]
            site.append(item)
        if not mapped_file(site[0]['file'],site[1]['file']):
            return None
        initial = [{k:v for k,v in item.items() if k not in ('access_id','root_symbol_id','canonical_path')} for item in site]
        remaining_equal = ({k:v for k,v in site[0].items() if k not in ('access_id','file')} ==
                           {k:v for k,v in site[1].items() if k not in ('access_id','file')})
        if remaining_equal and all('A-'+digest(row)[:20] == item['access_id'] for row,item in zip(initial,site)):
            return '使用 context_points.union_rows 的归并记录公式，分别在两端按完整字段重新生成 access_id。两个实际 ID 都精确匹配，仅已核实的头文件安装路径不同。'
        matches = [[tu for tu in records if 'A-'+digest([tu,row])[:20]==item['access_id']]
                   for records,row,item in zip(tus,initial,site)]
        if (len(matches[0])==1 and matches[0]==matches[1] and
            {k:v for k,v in site[0].items() if k not in ('access_id','file')}==
            {k:v for k,v in site[1].items() if k not in ('access_id','file')}):
            return '在 '+matches[0][0]+' 上用原始提取公式分别重算两个 access_id，均匹配。唯一不同的输入是经过字节校验的同一编译器头文件路径。'
        return None

    evidence = []
    for diff in raw['field_differences']:
        x=dict(diff)
        name,path,before,after = [x[k] for k in ('dataset','path','before','after')]
        if x['reason']:
            evidence.append(x)
            continue
        if name=='translation_units' and len(path)>2 and path[1]=='includes':
            if manifest_includes(path[0])['identical']:
                x['reason']='Clang 对已到达头文件按绝对路径排序。两套编译器中的对应文件和项目头文件分别核对路径、字节及每个 TU 的完整多重集。'
        elif name=='diff_dependency_storage' and path[-1]=='access_id':
            x['reason']=access_identity(path)
        elif name=='translation_units' and path[1:]==['original_arguments',0]:
            left = compiler_input(0, before, path[0])
            right = compiler_input(1, after, path[0])
            if left is not None and left == right and file_pair(left):
                x['reason']='原始编译命令与该 TU 的编译输入逐项对应，两个清单中的编译器文件字节一致。'
                if before in compiler_aliases or after in compiler_aliases:
                    x['reason'] += '已核对短路径的 NTFS Junction 和当前驱动器别名，均指向所记录的物理编译器。'
        elif isinstance(before,str) and isinstance(after,str):
            if mapped_file(before,after):
                x['reason']='同一编译器相对路径，两个物理文件内容相同。目录参数同时核对目录内完整文件清单与字节。'
            elif name in ('semantic_calls','pointer_storage') and before.startswith('call:') and after.startswith('call:'):
                # PointerExtractor embeds the TU name, header location, offset and ordinal in this identity.
                fields=[re.fullmatch(r'call:(.+?):([A-Za-z]:[/\\].+):(\d+):(\d+)', value) for value in (before,after)]
                a,b=fields
                if (a and b and a[1] in tus[0] and a[1] in tus[1] and
                    (a[1],a[3],a[4]) == (b[1],b[3],b[4]) and mapped_file(a[2],b[2])):
                    x['reason']='逐项解析两个调用身份。TU、字节偏移、序号均一致，内嵌的编译器头文件相对路径和文件字节相同。'
            elif name=='pointer_storage' and path[-1]=='location':
                # A local pointer identity contains the exact string representation of its original source location.
                a=re.search(r"'file': '([^']+)'",before)
                b=re.search(r"'file': '([^']+)'",after)
                if a and b and mapped_file(a[1],b[1]) and before.replace(a[1],'<file>')==after.replace(b[1],'<file>'):
                    x['reason']='同一局部指针身份中嵌入的物理头文件已逐字节匹配，其余作用域、字段与位置相同。'
        evidence.append(x)
    counts=Counter(x['reason'] or '待解释' for x in evidence)
    summary=dict(archives=[raw['before'],raw['after']],tool_roots=list(map(str,roots)),raw=len(evidence),
                 variables=raw['variable_counts'],tu=[len(v) for v in tus],classification=raw['classification_counts'],
                 added=raw['added'],removed=raw['removed'],changed=raw['changed'],tu_status_and_macros_equal=raw['tu_status_and_macros_equal'],
                 reasons=counts,unexplained=counts['待解释'],header_closures=closure_checks,
                 dir_checks=directories,verified_files=verified,compiler_aliases=compiler_aliases)
    summary['passed']=not any([summary['unexplained'],summary['added'],summary['removed'],summary['changed']]) and summary['tu_status_and_macros_equal']
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/'fields.json').write_text(json.dumps(evidence,ensure_ascii=False,separators=(',',':')),'utf8')
    (args.output/'receipt.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),'utf8')
    print(json.dumps({k:summary[k] for k in ('raw','variables','tu','unexplained','passed')}))
    return int(not summary['passed'])


if __name__=='__main__':
    raise SystemExit(main())
