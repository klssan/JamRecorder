"""Small LAN-only web server, separate from audio capture. No external assets."""
import os, time, secrets, hashlib, hmac, json, re, ipaddress, subprocess, threading, mimetypes
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, unquote, parse_qs
from http.cookies import SimpleCookie
from .core import Store, DEFAULT, validate, read_json, atomic_json, ID
from .daemon import ROOT, RUN

STATE=ROOT/'state'; AUTH=STATE/'auth.json'; HTML=Path(__file__).with_name('index.html'); STORE=None
SESSIONS={}; LOCK=threading.Lock(); FAILS={}

def password_hash(password,salt):
    return hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex()

def permitted_host(host):
    host=host.lower().split(':')[0]
    if host in ('jamrecorder.local','jamrecorder','localhost'): return True
    try: return ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_link_local
    except ValueError: return False

class Handler(BaseHTTPRequestHandler):
    server_version='JamRecorder/0.1'; sys_version=''; protocol_version='HTTP/1.1'
    def setup(self):
        super().setup(); self.connection.settimeout(15)
    def end_headers(self):
        self.send_header('X-Content-Type-Options','nosniff'); self.send_header('X-Frame-Options','DENY')
        self.send_header('Referrer-Policy','no-referrer'); self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; media-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        super().end_headers()
    def reply(self,obj,status=200,headers=None):
        data=json.dumps(obj,ensure_ascii=False).encode(); self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(data)))
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.end_headers(); self.wfile.write(data)
    def authorized(self):
        try:
            c=SimpleCookie(self.headers.get('Cookie','')); token=c['jam_session'].value
        except (KeyError,ValueError): return None
        with LOCK:
            val=SESSIONS.get(token)
            if not val or val[0]<time.monotonic(): SESSIONS.pop(token,None); return None
            return token
    def host_ok(self): return permitted_host(self.headers.get('Host',''))
    def write_ok(self):
        # Same-origin JSON POST, custom header blocks cross-origin HTML forms.
        return self.host_ok() and self.headers.get('Origin')=='http://'+self.headers.get('Host','') and self.headers.get('X-Jam-Request')=='1' and self.headers.get('Content-Type','').split(';')[0]=='application/json'
    def body(self):
        n=int(self.headers.get('Content-Length','0'))
        if n<1 or n>32768: raise ValueError('invalid length')
        v=json.loads(self.rfile.read(n))
        if not isinstance(v,dict): raise ValueError('JSON object required')
        return v
    def do_GET(self):
        if not self.host_ok(): self.reply({'error':'Invalid host'},403); return
        path=urlsplit(self.path).path
        if path=='/':
            data=HTML.read_bytes(); self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Content-Length',str(len(data))); self.end_headers(); self.wfile.write(data); return
        if path=='/api/auth': self.reply(dict(setup=not AUTH.exists(),logged_in=bool(self.authorized()))); return
        if not self.authorized(): self.reply({'error':'Bitte anmelden'},401); return
        if path=='/api/status':
            status=read_json(RUN/'status.json',{})
            if not isinstance(status,dict): status={}
            if time.monotonic()-status.get('updated_mono',0)>10: status.update(state='error',recording=False,error='Recorder antwortet nicht')
            self.reply(status)
        elif path=='/api/settings': self.reply(validate(read_json(STATE/'settings.json',DEFAULT)))
        elif path=='/api/recordings': self.reply(STORE.sessions())
        elif path.startswith('/audio/'):
            parts=unquote(path).split('/')
            if len(parts)!=4 or not ID.fullmatch(parts[2]) or not re.fullmatch(r'[A-Za-z0-9_-]+\.wav',parts[3]): self.reply({'error':'not found'},404); return
            p=STORE.path/parts[2]/parts[3]
            try:
                with STORE.lock():
                    m=read_json(p.parent/'session.json',{})
                    if not m.get('complete') or parts[3] not in [f['name'] for f in m.get('files',[])] or p.is_symlink() or p.parent.is_symlink(): raise FileNotFoundError()
                    f=open(p,'rb'); size=os.fstat(f.fileno()).st_size
                with f: self.audio(f,size,parts[3],parse_qs(urlsplit(self.path).query).get('download')==['1'])
            except FileNotFoundError: self.reply({'error':'Datei nicht gefunden'},404)
            except (BrokenPipeError,ConnectionResetError,TimeoutError): pass
        else: self.reply({'error':'not found'},404)
    def audio(self,f,size,name,download):
        start,end=0,size-1; rg=self.headers.get('Range'); code=200
        if rg:
            m=re.fullmatch(r'bytes=(\d*)-(\d*)',rg)
            if not m or not any(m.groups()): self.reply({'error':'range'},416,{'Content-Range':f'bytes */{size}'}); return
            if m[1]: start=int(m[1]); end=min(end,int(m[2])) if m[2] else end
            else: start=max(0,size-int(m[2]))
            if start>end or start>=size: self.reply({'error':'range'},416,{'Content-Range':f'bytes */{size}'}); return
            code=206
        self.send_response(code); self.send_header('Content-Type','audio/wav'); self.send_header('Accept-Ranges','bytes'); self.send_header('Content-Length',str(end-start+1))
        if code==206: self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
        if download: self.send_header('Content-Disposition',f'attachment; filename="{name}"')
        self.end_headers(); f.seek(start); left=end-start+1
        while left:
            data=f.read(min(65536,left))
            if not data: break
            self.wfile.write(data); left-=len(data)
    def do_POST(self):
        if not self.write_ok(): self.close_connection=True; self.reply({'error':'Invalid origin'},403,{'Connection':'close'}); return
        path=urlsplit(self.path).path
        try:
            b=self.body()
            if path in ('/api/setup','/api/login'):
                with LOCK:
                    ip=self.client_address[0]; until=FAILS.get(ip,0)
                    if until>time.monotonic(): self.reply({'error':'Bitte kurz warten'},429); return
                    password=b.get('password','')
                    if not isinstance(password,str) or not 1<=len(password)<=128 or '\n' in password or '\r' in password or '\0' in password: raise ValueError('Passwort ungültig')
                    if path=='/api/setup':
                        if AUTH.exists(): self.reply({'error':'Bereits eingerichtet'},409); return
                        if len(password)<12: raise ValueError('Mindestens 12 Zeichen')
                        salt=secrets.token_hex(16); record=dict(salt=salt,hash=password_hash(password,salt))
                        subprocess.run(['sudo','-n','/usr/local/sbin/jam-samba-password'],input=password+'\n',text=True,check=True,timeout=15,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                        atomic_json(AUTH,record); os.chmod(AUTH,0o600)
                    else:
                        a=read_json(AUTH,{})
                        if not a or not hmac.compare_digest(a['hash'],password_hash(password,a['salt'])):
                            FAILS[ip]=time.monotonic()+3; self.reply({'error':'Falsches Passwort'},401); return
                    now=time.monotonic()
                    for old in list(SESSIONS):
                        if SESSIONS[old][0]<now: SESSIONS.pop(old,None)
                    if len(SESSIONS)>128: SESSIONS.pop(next(iter(SESSIONS)))
                    token=secrets.token_urlsafe(32); SESSIONS[token]=(now+43200,)
                self.reply({'ok':True},headers={'Set-Cookie':f'jam_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200'}); return
            token=self.authorized()
            if not token: self.reply({'error':'Bitte anmelden'},401); return
            if path=='/api/logout':
                with LOCK: SESSIONS.pop(token,None)
                self.reply({'ok':True},headers={'Set-Cookie':'jam_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0'}); return
            if path=='/api/settings': atomic_json(STATE/'settings.json',validate(b)); self.reply({'ok':True})
            elif path=='/api/record':
                if type(b.get('record')) is not bool: raise ValueError('record boolean required')
                atomic_json(RUN/'command.json',dict(id=secrets.token_hex(12),record=b['record']),False); self.reply({'ok':True})
            elif path=='/api/favorite':
                if type(b.get('favorite')) is not bool: raise ValueError('favorite boolean required')
                STORE.favorite(b.get('id',''),b['favorite']); self.reply({'ok':True})
            elif path=='/api/rename': STORE.rename(b.get('id',''),b.get('title','')); self.reply({'ok':True})
            elif path=='/api/delete': STORE.remove(b.get('id','')); self.reply({'ok':True})
            else: self.reply({'error':'not found'},404)
        except (ValueError,TypeError,KeyError) as e: self.reply({'error':str(e)},400)
        except (OSError,subprocess.SubprocessError) as e: self.reply({'error':'Speicher oder Samba nicht verfügbar: '+str(e)},503)

class Server(ThreadingHTTPServer):
    daemon_threads=True
    request_queue_size=16
    slots=threading.BoundedSemaphore(12)
    def process_request(self,request,client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request); return
        try: super().process_request(request,client_address)
        except BaseException:
            self.slots.release(); raise
    def process_request_thread(self,request,client_address):
        try: super().process_request_thread(request,client_address)
        finally: self.slots.release()

def main():
    global STORE
    STORE=Store(ROOT/'recordings'); STATE.mkdir(parents=True,exist_ok=True)
    Server(('0.0.0.0',int(os.getenv('JAM_PORT','80'))),Handler).serve_forever()

if __name__=='__main__': main()
