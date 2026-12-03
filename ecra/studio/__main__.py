import argparse
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import webbrowser


def main(argv=None):
    import sys
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description='ECRA Studio 本地归档与人工确认工作台（开发预览）')
    parser.add_argument('--data-root', type=Path)
    parser.add_argument('--port', type=int, default=None)
    parser.add_argument('--mode', choices=['local','team'])
    parser.add_argument('--team-name')
    parser.add_argument('--new-team', action='store_true', help='将工作区副本建立为独立团队，撤销复制的访问凭据')
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--session-file', type=Path, help='自动验收使用；包含临时会话凭据')
    args = parser.parse_args(argv)
    from ..workspace import managed_path
    from ..studio_preferences import startup_selection
    from ..runtime_storage import initialize
    try:
        selection = startup_selection(args.data_root)
        target = (managed_path(args.session_file, label='--session-file') if args.session_file else None)
        if target is not None and not target.is_relative_to(selection['root']/'work'):
            raise ValueError(f'--session-file 必须位于当前数据目录的 work 下: {target}')
        initialize(selection['root'])
        return _serve(args, selection, target)
    except (ValueError, OSError, ImportError) as exc:
        print(f'ECRA Studio: {exc}', file=sys.stderr)
        return 3


def _serve(args, selection, target):
    import uvicorn
    from .server import _create_app
    from ..config import TOOL_ROOT
    from .team import Team
    from .instance import InstanceLease, lan_addresses
    lease = InstanceLease(selection['root'])
    if not lease.acquire():
        import time
        existing = None
        for _ in range(40):
            existing = lease.existing()
            if existing: break
            time.sleep(.1)
        lease.close(owned=False)
        if existing:
            print('此工作目录已有服务：'+existing['url'],flush=True)
            if not args.no_browser: webbrowser.open(existing['url'])
            return 0
        raise ValueError('同一工作目录的服务正在启动；请稍后再次打开启动器。')
    try:
        team = Team(selection['root'])
        if args.new_team: team.fork()
        mode = args.mode or team.setting('mode')
        port = team.setting('port') if args.port is None else args.port
        team.configure(dict(name=args.team_name or team.setting('name'),mode=mode,port=port))
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            host = '0.0.0.0' if mode=='team' else '127.0.0.1'
            try: sock.bind((host,port))
            except OSError:
                sock.bind((host,0))
                print(f'端口 {port} 不可用，已自动选择空闲端口。',flush=True)
            sock.listen(128)
            actual = sock.getsockname()[1]
            authority = '127.0.0.1:' + str(actual)
            addresses = lan_addresses() if mode=='team' else []
            authorities = [authority, 'localhost:'+str(actual), *[ip+':'+str(actual) for ip in addresses]]
            app = _create_app(selection['root'], token=None, authority=authority, startup=selection,
                              authorities=authorities, serving_mode=mode)
            lease.publish(dict(url='http://'+authority+'/#session='+app.state.session_token,pid=os.getpid()))
            for ip in addresses: print('成员访问地址：http://'+ip+':'+str(actual)+' （个人邀请在网页“团队服务”创建）',flush=True)
            return _run_server(uvicorn, sock, authority, app, TOOL_ROOT, target, args.no_browser)
    finally:
        lease.close()


def _run_server(uvicorn, sock, authority, app, tool, target, no_browser):
    url = 'http://' + authority + '/#session=' + app.state.session_token
    if target is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        from ..common import replace_file
        pending=None
        try:
            with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=target.parent,
                    prefix=target.name+'.',suffix='.pending',delete=False) as stream:
                pending=Path(stream.name)
                json.dump(dict(url=url,authority=authority,token=app.state.session_token),stream,ensure_ascii=False)
                stream.flush();os.fsync(stream.fileno())
            replace_file(pending,target)
        finally:
            if pending is not None:pending.unlink(missing_ok=True)
    print('ECRA Studio；完整发布门禁状态见 docs/rearchitecture。', flush=True)
    print('工具目录：' + str(tool), flush=True)
    print('数据目录：' + str(app.state.data_root), flush=True)
    if app.state.preference_warning:
        print('启动设置恢复提示：' + app.state.preference_warning, flush=True)
    print('浏览器入口：' + url, flush=True)
    print('关闭本启动窗口或按 Ctrl+C 结束本地服务。', flush=True)
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=sock.getsockname()[1], log_level='warning'))
    if not no_browser:
        # Wait for actual server startup; no fixed fake startup delay.
        def open_when_ready():
            while not server.started and not server.should_exit:
                threading.Event().wait(0.05)
            if server.started:
                webbrowser.open(url)
        threading.Thread(target=open_when_ready, daemon=True).start()
    try:
        server.run(sockets=[sock])
    finally:
        app.state.task_manager.close()
        if target is not None:
            target.unlink(missing_ok=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
