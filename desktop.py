"""One-click local control panel. No PID adoption, global kill, or external model unload."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'app'))
from owned_process import OwnedProcess
from avatar_config import deployment_settings

HOST = '127.0.0.1'
PORT = 7861
URL = f'http://{HOST}:{PORT}'
SERVICES = {'网页': (7860, '/health'), '记忆与转发': (8790, '/health'),
            '语音合成': (8791, '/health'), '语音识别': (8766, '/v1/pool'),
            '本地模型服务': (11434, '/api/version')}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def request(port, path):
    try:
        with OPENER.open(f'http://{HOST}:{port}{path}', timeout=8 if port == PORT else 1) as r:
            return json.load(r)
    except Exception:
        return None


def occupied(port):
    with socket.socket() as sock:
        sock.settimeout(.2)
        return sock.connect_ex((HOST, port)) == 0


class Manager:
    def __init__(self):
        self.lock = threading.RLock()
        self.state = 'stopped'; self.error = ''; self.children = []; self.streams = []
        self.own_model = False
        self.generation = 0
        self.avatar = None

    def start(self):
        with self.lock:
            if self.state != 'stopped' and self.state != 'error':
                return
            if self.children:
                raise ValueError('请先停止上次启动的服务')
            # Never attach to an already-running service, including an older project launch.
            busy = [p for p in (7860, 8790, 8791, 8766) if occupied(p)]
            if busy:
                self.error = f'端口 {busy} 已占用；未接管、未停止任何进程。请先关闭原启动窗口。'
                raise ValueError(self.error)
            self.state = 'starting'; self.error = ''
            self.generation += 1
            threading.Thread(target=self.worker, args=(self.generation,), daemon=True).start()

    def spawn(self, name, command, env=None):
        log = ROOT / 'app/logs'; log.mkdir(parents=True, exist_ok=True)
        stream = (log / f'desktop-{name}.log').open('ab'); self.streams.append(stream)
        child = OwnedProcess(command, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT)
        self.children.append(child)
        return child

    def spawn_avatar(self):
        if occupied(8383):
            raise ValueError('数字人端口 8383 已占用；不接管、不停止该服务。')
        from wsl_process import OwnedWslProcess, linux_mount_path
        overlay=ROOT/'runtime/avatar-config/config.ini'
        if not overlay.is_file():raise ValueError('数字人配置未准备，请先运行 tools/prepare-avatar-overlay.py')
        data=ROOT/'app/heygem-data';output=ROOT/'app/output'
        data.mkdir(parents=True,exist_ok=True);output.mkdir(parents=True,exist_ok=True)
        log=ROOT/'app/logs';log.mkdir(parents=True,exist_ok=True)
        stream=(log/'desktop-avatar.log').open('ab');self.streams.append(stream)
        child=OwnedWslProcess(ROOT,['/usr/bin/python',linux_mount_path(ROOT/'app/avatar_vendor_entry.py')],
            stdout=stream,mounts=[{'source':data,'target':'/code/data'},
                {'source':output,'target':'/code/output'},
                {'source':overlay,'target':'/code/config/config.ini','read_only':True}])
        self.children.append(child);self.avatar=child
        return child

    def avatar_ready(self):
        result=request(8383,'/easy/query?code=project-readiness-probe') if self.avatar else None
        return isinstance(result,dict) and result.get('code')==10004

    def worker(self, generation):
        try:
            with self.lock:
                if self.generation != generation or self.state != 'starting': return
                if not occupied(11434):
                    import importlib.util
                    spec = importlib.util.spec_from_file_location('local_llm_launcher', ROOT / 'tools/local-llm.py')
                    llm = importlib.util.module_from_spec(spec); spec.loader.exec_module(llm)
                    portable = ROOT / 'runtime/ollama/ollama.exe'
                    executable = str(portable) if portable.is_file() else shutil.which('ollama')
                    if not executable:
                        raise RuntimeError('未找到 Ollama；安装后再启动，或先启动自己的模型服务')
                    self.spawn('ollama', [executable, 'serve'], env=llm.environment()); self.own_model = True
                # The UI owns the selected avatar lifecycle, so hot switching
                # does not restart voice/memory or require adopting old controllers.
                self.spawn('launcher', [sys.executable, '-u', 'run.py', '--voice', '--no-browser'])
            deadline = time.monotonic() + 360
            while True:
                with self.lock:
                    if self.generation != generation or self.state not in ('starting', 'running'):
                        return
                    if any(c.process.poll() is not None for c in self.children):
                        raise RuntimeError('后台进程退出；查看 app/logs/desktop-*.log 与 source-*.log')
                ready = all(request(p, path) is not None for p, path in SERVICES.values())
                if self.avatar:ready=ready and self.avatar_ready()
                with self.lock:
                    if self.generation != generation or self.state not in ('starting', 'running'): return
                    self.state = 'running' if ready else 'starting'
                if not ready and time.monotonic() > deadline:
                    raise RuntimeError('服务未全部就绪；查看 source 日志后停止重试')
                time.sleep(2)
        except Exception as exc:
            with self.lock:
                if self.generation != generation: return
                self.error = str(exc)
                self.cleanup()
                self.state = 'error'

    def cleanup(self):
        errors = []
        for child in reversed(self.children):
            try: child.stop()
            except Exception as exc: errors.append(str(exc))
        self.children = [c for c in self.children if c.process.poll() is None
                         or (c is self.avatar and c.state().get('state')!='stopped')]
        if self.avatar and self.avatar not in self.children and self.avatar.state().get('state')=='stopped':
            self.avatar=None
        for stream in self.streams: stream.close()
        self.streams = []; self.own_model = False
        if errors: self.error = '; '.join(errors)

    def stop(self):
        with self.lock:
            self.generation += 1
            self.state = 'stopping'
            # Only live handles created by this Manager. No /api/generate keep_alive=0:
            # that would unload models from a potentially user-managed Ollama server.
            self.cleanup()
            self.state = 'error' if self.children or self.avatar else 'stopped'

    def status(self):
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = dict(zip(SERVICES, pool.map(lambda v: request(*v), SERVICES.values())))
        with self.lock:
            owned = bool(self.children)
            model = request(11434, '/api/ps') if self.own_model else None
            bridge = results['记忆与转发'] or {}
            tts = (results['语音合成'] or {}) if owned else {}
            ui_avatar=((results['网页'] or {}).get('avatarRuntime') or {}) if owned else {}
            return {'app': 'ai-assistant-desktop-v1', 'root': str(ROOT), 'state': self.state,
                    'error': self.error, 'owned': owned,
                    'modelOwnership': '本面板独占启动，停止时结束其服务并释放模型' if self.own_model else '外部或未运行；停止不会修改它的模型',
                    'services': {k: ('就绪' if v is not None else '未就绪') for k,v in results.items()},
                    'models': [{'name': m.get('name'), 'vramGiB': round(m.get('size_vram', 0)/1024**3,2)} for m in (model or {}).get('models',[])],
                    'ttsResources': {'gpuAllocator': tts.get('gpu_allocator'),
                                     'voicePromptCacheEntries': tts.get('voice_prompt_cache_entries'),
                                     'idleTrimSeconds': tts.get('idle_cache_trim_seconds'),
                                     'idleTrimCount': tts.get('idle_cache_trim_count')},
                    'avatar': {'enabled':bool(ui_avatar.get('owned')) or self.avatar is not None,
                               'selected':ui_avatar.get('selected','none'),
                               'state':ui_avatar.get('state') or (self.avatar.state().get('state') if self.avatar else 'disabled'),
                               'scope':'仅项目专用 Linux 进程；不 shutdown/terminate WSL 发行版'},
                    'routing': (bridge.get('routing') or {}).get('effectiveMode', '未知'),
                    'dot': (bridge.get('routing') or {}).get('dot', '未知')}


MANAGER = Manager()
TOKEN = secrets.token_urlsafe(32)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def send(self, code, body, mime='application/json'):
        data = body.encode('utf-8') if isinstance(body, str) else json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(code); self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Cache-Control','no-store'); self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Length',str(len(data))); self.end_headers(); self.wfile.write(data)
    def valid_host(self):
        return self.headers.get('Host') == f'{HOST}:{PORT}'
    def do_GET(self):
        if not self.valid_host(): return self.send(403, {'error':'Invalid host'})
        if self.path == '/':
            html = (ROOT / 'app/desktop-panel.html').read_text(encoding='utf-8').replace('__TOKEN__', TOKEN)
            return self.send(200, html, 'text/html')
        if self.path == '/status': return self.send(200, MANAGER.status())
        return self.send(404, {})
    def do_POST(self):
        if (not self.valid_host() or not secrets.compare_digest(self.headers.get('X-Control-Token',''),TOKEN)
                or self.headers.get('Origin', URL) != URL):
            return self.send(403, {'error':'Invalid control request'})
        try:
            if self.path == '/start': MANAGER.start()
            elif self.path == '/stop': MANAGER.stop()
            else: return self.send(404,{})
            self.send(200, {'ok':True})
        except ValueError as exc: self.send(409, {'error':str(exc)})


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('action', choices=['start','stop','status','serve'], default='start', nargs='?')
    args = parser.parse_args()
    if args.action == 'serve':
        server = ThreadingHTTPServer((HOST,PORT), Handler)
        try: server.serve_forever()
        finally: MANAGER.stop(); server.server_close()
        return
    if not occupied(PORT):
        if args.action != 'start': print('控制面板未运行；未操作任何进程。'); return
        out = ROOT/'app/logs'; out.mkdir(parents=True, exist_ok=True)
        with (out/'desktop-control.log').open('ab') as log:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'serve'], cwd=ROOT,
                             stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0,
                             start_new_session=os.name!='nt')
        for _ in range(50):
            if request(PORT,'/status'): break
            time.sleep(.2)
    s = request(PORT,'/status')
    if not s or s.get('app')!='ai-assistant-desktop-v1' or s.get('root')!=str(ROOT):
        raise SystemExit('7861 被其他服务占用；未操作任何进程。')
    if args.action == 'status': print(json.dumps(s,ensure_ascii=False,indent=2)); return
    html = OPENER.open(URL).read().decode('utf-8')
    import re
    token = re.search(r'const token = "([A-Za-z0-9_-]+)"',html).group(1)
    req = urllib.request.Request(URL+'/'+args.action,data=b'',headers={'X-Control-Token':token,'Origin':URL},method='POST')
    try: OPENER.open(req,timeout=60).close()
    except urllib.error.HTTPError as exc:
        print(exc.read().decode('utf-8'))
        if args.action == 'start': webbrowser.open(URL)
        raise SystemExit(1)
    if args.action=='start': webbrowser.open(URL)


if __name__ == '__main__': main()
