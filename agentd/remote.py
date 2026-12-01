"""Private remote interface for Friday.

Binds only to loopback. Use Tailscale Serve to expose it privately over HTTPS.
"""
from __future__ import annotations

import json
import mimetypes
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import screen


_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#111318">
<title>Friday</title>
<style>
:root{color-scheme:dark;--bg:#111318;--panel:#1b1e25;--panel2:#242832;--line:#303541;--text:#f2f3f5;--muted:#a3a9b5;--accent:#8ca9ff;--green:#67d6a0}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:16px system-ui,-apple-system,Segoe UI,sans-serif}
header{height:60px;padding:0 16px;display:flex;align-items:center;gap:10px;border-bottom:1px solid var(--line);position:sticky;top:0;background:#111318ed;backdrop-filter:blur(12px);z-index:2}
.dot{width:9px;height:9px;border-radius:50%;background:var(--green);box-shadow:0 0 12px #67d6a077}
h1{font-size:18px;margin:0;font-weight:650}#status{margin-left:auto;color:var(--muted);font-size:12px}
main{max-width:760px;margin:auto;padding:16px 14px 120px}
.tabs{display:flex;gap:8px;margin-bottom:16px}.tab{border:1px solid var(--line);background:var(--panel);color:var(--muted);border-radius:20px;padding:8px 15px;font-size:14px}.tab.active{background:#29344e;color:#fff;border-color:#536b9d}
#chat{display:flex;flex-direction:column;gap:12px}.msg{max-width:88%;padding:12px 14px;border-radius:17px;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.4}.user{align-self:flex-end;background:#33476c;border-bottom-right-radius:5px}.friday{align-self:flex-start;background:var(--panel2);border-bottom-left-radius:5px}.small{color:var(--muted);font-size:12px;margin:3px 4px}
#composer{position:fixed;bottom:0;left:0;right:0;background:#111318ee;border-top:1px solid var(--line);padding:12px max(14px,calc((100vw - 732px)/2)) calc(12px + env(safe-area-inset-bottom));display:flex;gap:8px;z-index:3}
textarea{flex:1;resize:none;min-height:46px;max-height:140px;border-radius:14px;border:1px solid var(--line);background:var(--panel);color:var(--text);padding:12px;font:inherit;outline:none}
button{border:0;border-radius:13px;background:#7898ed;color:#101522;font-weight:650;padding:0 17px;font-size:15px}
button:disabled{opacity:.5} .action{background:var(--panel2);color:var(--text);border:1px solid var(--line);padding:9px 13px}
#login,#filesPanel{max-width:520px;margin:10vh auto;padding:22px;background:var(--panel);border:1px solid var(--line);border-radius:18px}
input{width:100%;padding:13px;border-radius:10px;border:1px solid var(--line);background:var(--bg);color:var(--text);font:inherit;margin:10px 0}
.hidden{display:none!important}.shot{display:block;width:100%;border-radius:12px;margin-top:10px;border:1px solid var(--line)}
.file{display:flex;align-items:center;gap:10px;padding:13px 4px;border-bottom:1px solid var(--line);overflow-wrap:anywhere}.file span{flex:1}.file button{padding:8px 11px}
.hint{color:var(--muted);font-size:13px;line-height:1.5}.toolbar{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}
</style>
</head>
<body>
<header><span class="dot"></span><h1>Friday</h1><span id="status">Connecting…</span></header>
<section id="login"><h2>Connect to Friday</h2><p class="hint">Enter the private pairing token from your PC.</p><input id="token" type="password" placeholder="Pairing token" autocomplete="current-password"><button id="loginBtn" style="width:100%;height:46px">Connect</button><p id="loginError" class="hint"></p></section>
<main id="app" class="hidden">
<div class="tabs"><button class="tab active" data-tab="chatView">Chat</button><button class="tab" data-tab="filesView">Files</button></div>
<section id="chatView"><div class="toolbar"><button class="action" id="screenBtn">Send screenshot</button><button class="action" id="refreshBtn">PC status</button></div><div id="chat"><div class="msg friday">I'm connected. What would you like me to do?</div></div></section>
<section id="filesView" class="hidden"><div class="toolbar"><button class="action" id="upBtn">Up one folder</button><button class="action" id="homeBtn">Home folders</button></div><div id="filePath" class="small"></div><div id="files"></div></section>
</main>
<div id="composer" class="hidden"><textarea id="message" rows="1" placeholder="Message Friday…"></textarea><button id="send">Send</button></div>
<script>
const $=id=>document.getElementById(id);let token=localStorage.getItem('friday_token')||'',currentPath='';
function authHeaders(){return {'Authorization':'Bearer '+token}}
async function api(url,opts={}){opts.headers={...(opts.headers||{}),...authHeaders()};let r=await fetch(url,opts);if(r.status===401){logout();throw Error('Authentication expired')}if(!r.ok)throw Error(await r.text());return r}
function showApp(){ $('login').classList.add('hidden');$('app').classList.remove('hidden');$('composer').classList.remove('hidden');$('status').textContent='Connected';}
function logout(){$('login').classList.remove('hidden');$('app').classList.add('hidden');$('composer').classList.add('hidden');$('status').textContent='Disconnected';localStorage.removeItem('friday_token');token='';}
$('loginBtn').onclick=async()=>{token=$('token').value.trim();try{await api('/api/status');localStorage.setItem('friday_token',token);showApp()}catch(e){$('loginError').textContent='Could not connect. Check the token and connection.';token=''}};
function addMessage(text,who='friday',shot=false){let d=document.createElement('div');d.className='msg '+who;d.textContent=text||'';if(shot){let img=document.createElement('img');img.className='shot';img.alt='Screenshot from your PC';api('/api/screenshot').then(r=>r.blob()).then(b=>img.src=URL.createObjectURL(b)).catch(()=>{});d.appendChild(img)}$('chat').appendChild(d);window.scrollTo(0,document.body.scrollHeight)}
async function send(){let text=$('message').value.trim();if(!text)return;$('message').value='';$('send').disabled=true;addMessage(text,'user');let wait=document.createElement('div');wait.className='msg friday';wait.textContent='Working…';$('chat').appendChild(wait);try{let r=await api('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text})});let data=await r.json();wait.remove();addMessage(data.reply||'Done.', 'friday',!!data.screenshot)}catch(e){wait.textContent='Error: '+e.message}finally{$('send').disabled=false}}
$('send').onclick=send;$('message').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();send()}});
$('screenBtn').onclick=()=>addMessage('Here is your current PC screen.','friday',true);
$('refreshBtn').onclick=async()=>{try{let d=await (await api('/api/status')).json();addMessage(`PC is online. Friday is running. ${d.hostname||''}`)}catch(e){addMessage('Could not reach the PC: '+e.message)}};
document.querySelectorAll('.tab').forEach(b=>b.onclick=()=>{document.querySelectorAll('.tab').forEach(x=>x.classList.toggle('active',x===b));$('chatView').classList.toggle('hidden',b.dataset.tab!=='chatView');$('filesView').classList.toggle('hidden',b.dataset.tab!=='filesView');$('composer').classList.toggle('hidden',b.dataset.tab!=='chatView');if(b.dataset.tab==='filesView')loadFiles('')});
async function loadFiles(path){currentPath=path;$('filePath').textContent=path||'Available folders';$('files').textContent='Loading…';try{let d=await (await api('/api/files?path='+encodeURIComponent(path))).json();$('files').innerHTML='';for(let x of d.entries){let row=document.createElement('div');row.className='file';let label=document.createElement('span');label.textContent=(x.directory?'📁 ':'📄 ')+x.name;row.appendChild(label);let b=document.createElement('button');b.className='action';b.textContent=x.directory?'Open':'Download';b.onclick=()=>x.directory?loadFiles(x.path):downloadFile(x.path,x.name);row.appendChild(b);$('files').appendChild(row)}if(!d.entries.length)$('files').textContent='No files here.'}catch(e){$('files').textContent='Could not load files: '+e.message}}
async function downloadFile(path,name){try{let r=await api('/api/download?path='+encodeURIComponent(path));let blob=await r.blob();let a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=name;a.click();URL.revokeObjectURL(a.href)}catch(e){alert('Download failed: '+e.message)}}
$('upBtn').onclick=()=>{if(!currentPath)return;let p=currentPath.replace(/[\\/][^\\/]+$/,'');loadFiles(p)};$('homeBtn').onclick=()=>loadFiles('');
if(token){api('/api/status').then(showApp).catch(()=>{})}
</script>
</body></html>"""


class RemoteServer:
    def __init__(self, host, data_dir: Path, config: dict | None = None):
        self.host = host
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config = config or {}
        self.enabled = bool(self.config.get("enabled", True))
        self.port = int(self.config.get("port", 8765))
        self.token_path = self.data_dir / "remote_token.txt"
        self.token = self._load_token()
        self.roots = self._allowed_roots()
        self.server = None
        self.thread = None
        if self.enabled:
            self._start()

    def _load_token(self) -> str:
        try:
            token = self.token_path.read_text(encoding="utf-8").strip()
            if len(token) >= 32:
                return token
        except OSError:
            pass
        token = secrets.token_urlsafe(36)
        self.token_path.write_text(token, encoding="utf-8")
        try:
            os.chmod(self.token_path, 0o600)
        except OSError:
            pass
        return token

    def _allowed_roots(self) -> list[Path]:
        home = Path.home()
        candidates = self.config.get("folders", ["Desktop", "Documents", "Downloads"])
        roots = []
        for item in candidates:
            p = Path(item).expanduser()
            if not p.is_absolute():
                p = home / p
            try:
                p = p.resolve()
                if p.exists() and p.is_dir() and p not in roots:
                    roots.append(p)
            except OSError:
                continue
        return roots

    def _start(self) -> None:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "FridayRemote/1.0"

            def log_message(self, fmt, *args):
                print(f"{time.strftime('%H:%M:%S')} remote: {fmt % args}", flush=True)

            def _send(self, code: int, body: bytes, content_type: str, extra: dict | None = None):
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(body)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def _json(self, code: int, value: dict):
                self._send(code, json.dumps(value).encode("utf-8"), "application/json; charset=utf-8")

            def _authorized(self) -> bool:
                supplied = self.headers.get("Authorization", "")
                return secrets.compare_digest(supplied, "Bearer " + outer.token)

            def _safe_path(self, raw: str) -> Path | None:
                try:
                    candidate = Path(raw).expanduser().resolve()
                    for root in outer.roots:
                        try:
                            candidate.relative_to(root)
                            return candidate
                        except ValueError:
                            pass
                except (OSError, RuntimeError):
                    pass
                return None

            def do_GET(self):
                parsed = urlparse(self.path)
                if parsed.path == "/":
                    return self._send(200, _PAGE.encode(), "text/html; charset=utf-8")
                if not self._authorized():
                    return self._json(401, {"error": "unauthorized"})
                if parsed.path == "/api/status":
                    import socket
                    return self._json(200, {"ok": True, "hostname": socket.gethostname()})
                if parsed.path == "/api/screenshot":
                    try:
                        return self._send(200, screen.grab(), "image/png", {"Content-Disposition": 'inline; filename="friday-screen.png"'})
                    except Exception as e:
                        return self._json(500, {"error": f"screenshot failed: {type(e).__name__}: {e}"})
                if parsed.path == "/api/files":
                    q = parse_qs(parsed.query)
                    raw = q.get("path", [""])[0]
                    if not raw:
                        entries = [{"name": p.name, "directory": True, "path": str(p)} for p in outer.roots]
                        return self._json(200, {"entries": entries})
                    folder = self._safe_path(raw)
                    if folder is None or not folder.is_dir():
                        return self._json(403, {"error": "folder is outside the shared folders"})
                    try:
                        entries = []
                        for p in sorted(folder.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:300]:
                            try:
                                if p.is_symlink():
                                    continue
                                entries.append({"name": p.name, "directory": p.is_dir(), "path": str(p)})
                            except OSError:
                                continue
                        return self._json(200, {"entries": entries})
                    except OSError as e:
                        return self._json(500, {"error": str(e)})
                if parsed.path == "/api/download":
                    raw = parse_qs(parsed.query).get("path", [""])[0]
                    p = self._safe_path(raw)
                    if p is None or not p.is_file() or p.is_symlink():
                        return self._json(403, {"error": "file is outside the shared folders or unavailable"})
                    try:
                        size = p.stat().st_size
                        if size > 100 * 1024 * 1024:
                            return self._json(413, {"error": "file exceeds the 100 MB transfer limit"})
                        data = p.read_bytes()
                        name = p.name.replace('"', "")
                        return self._send(200, data, mimetypes.guess_type(name)[0] or "application/octet-stream",
                                          {"Content-Disposition": f'attachment; filename="{name}"'})
                    except OSError as e:
                        return self._json(500, {"error": str(e)})
                return self._json(404, {"error": "not found"})

            def do_POST(self):
                parsed = urlparse(self.path)
                length = int(self.headers.get("Content-Length", "0"))
                if length > 1024 * 1024:
                    return self._json(413, {"error": "request too large"})
                body = self.rfile.read(length)
                if parsed.path == "/api/auth":
                    try:
                        supplied = json.loads(body or b"{}").get("token", "")
                    except (ValueError, AttributeError):
                        supplied = ""
                    if isinstance(supplied, str) and secrets.compare_digest(supplied, outer.token):
                        return self._json(200, {"ok": True})
                    return self._json(401, {"error": "invalid token"})
                if not self._authorized():
                    return self._json(401, {"error": "unauthorized"})
                if parsed.path == "/api/chat":
                    try:
                        payload = json.loads(body or b"{}")
                        text = payload.get("text", "")
                        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
                            return self._json(400, {"error": "message must be 1–4000 characters"})
                        reply = outer.host.remote_chat(text.strip())
                        wants_screen = any(term in text.lower() for term in ("screenshot", "screen grab", "screen capture", "send me a screen", "show me your screen"))
                        return self._json(200, {"reply": reply, "screenshot": wants_screen})
                    except Exception as e:
                        return self._json(500, {"error": f"{type(e).__name__}: {e}"})
                return self._json(404, {"error": "not found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, name="FridayRemote", daemon=True)
        self.thread.start()
        print(f"{time.strftime('%H:%M:%S')} remote: listening on 127.0.0.1:{self.port}", flush=True)
        print(f"{time.strftime('%H:%M:%S')} remote: pairing token stored at {self.token_path}", flush=True)

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
