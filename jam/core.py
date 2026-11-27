"""Pure recording/storage logic. PCM signed packed 24-bit little-endian."""
import os, json, shutil, struct, time, uuid, re, threading, fcntl, errno, ctypes
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timezone

DEFAULT = dict(mode='continuous', seconds=900, high=90, low=85, retention_hours=0,
               rate=48000, device='', midi='', names=[], enabled=[], channels=0)
ID = re.compile(r'^\d{8}T\d{6}Z-[a-f0-9]{12}-\d{6}$')

def syncdir(p):
    fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY)
    try:
        try: os.fsync(fd)
        except OSError as e:
            if e.errno not in (errno.EINVAL,errno.EOPNOTSUPP): raise
            # Some removable filesystems lack directory fsync. Flush the filesystem instead.
            libc=ctypes.CDLL(None,use_errno=True)
            if libc.syncfs(fd)!=0:
                code=ctypes.get_errno(); raise OSError(code,os.strerror(code))
    finally: os.close(fd)

def atomic_json(path, obj, durable=True):
    path=Path(path); tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with open(tmp,'w') as f:
            json.dump(obj,f,ensure_ascii=False); f.flush()
            if durable: os.fsync(f.fileno())
        os.replace(tmp,path)
        if durable: syncdir(path.parent)
    finally: tmp.unlink(missing_ok=True)

def read_json(path, fallback=None):
    try: return json.loads(Path(path).read_text())
    except (OSError,ValueError): return fallback

def validate(raw):
    if not isinstance(raw,dict): raise ValueError('settings object required')
    c=DEFAULT|{k:v for k,v in raw.items() if k in DEFAULT}
    if c['mode'] not in ('continuous','midi','manual'): raise ValueError('invalid mode')
    for key,lo,hi in [('seconds',1,3600),('high',50,95),('low',40,94),('retention_hours',0,8760),('channels',0,32)]:
        if type(c[key]) is not int or not lo<=c[key]<=hi: raise ValueError(key)
    if c['low']>=c['high']: raise ValueError('low must be below high')
    if type(c['rate']) is not int or c['rate'] not in (44100,48000,88200,96000): raise ValueError('rate')
    for k in ('device','midi'):
        if not isinstance(c[k],str) or len(c[k])>240 or any(ord(x)<32 for x in c[k]): raise ValueError(k)
    if not isinstance(c['names'],list) or len(c['names'])>32 or any(not isinstance(x,str) or len(x)>40 for x in c['names']): raise ValueError('names')
    if not isinstance(c['enabled'],list) or len(c['enabled'])>32 or any(type(x) is not bool for x in c['enabled']): raise ValueError('enabled')
    if c['enabled'] and not any(c['enabled']): raise ValueError('At least one track must be enabled')
    return c

def header(ch, rate, size):
    if size+(size&1)>0xffffffff-36: raise ValueError('WAV too large')
    return struct.pack('<4sI4s4sIHHIIHH4sI',b'RIFF',size+36+(size&1),b'WAVE',b'fmt ',16,1,ch,rate,rate*ch*3,ch*3,24,b'data',size)

def split_pcm(data, channels, groups):
    if len(data)%(channels*3): raise ValueError('partial frame')
    if len(groups)==1 and groups[0]==tuple(range(channels)): return [data]
    stride=channels*3; frames=len(data)//stride; out=[]
    for group in groups:
        dest=bytearray(frames*len(group)*3); step=len(group)*3
        for i,c in enumerate(group):
            for b in range(3): dest[i*3+b::step]=data[c*3+b::stride]
        out.append(dest)
    return out

def safe_name(s):
    return re.sub(r'[^A-Za-z0-9_-]+','_',s).strip('_')[:40] or 'Stereo'

class Store:
    def __init__(self, path):
        self.path=Path(path); self.path.mkdir(parents=True,exist_ok=True); self._mutex=threading.RLock(); self._depth=0
    @contextmanager
    def lock(self):
        with self._mutex:
            if self._depth==0:
                self._fd=os.open(self.path/'.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
                try: fcntl.flock(self._fd,fcntl.LOCK_EX)
                except BaseException: os.close(self._fd); raise
            self._depth+=1
            try: yield
            finally:
                self._depth-=1
                if self._depth==0: fcntl.flock(self._fd,fcntl.LOCK_UN); os.close(self._fd)
    def sessions(self):
        result=[]
        for p in self.path.iterdir():
            if not p.is_dir() or p.is_symlink() or not ID.fullmatch(p.name) or (p/'session.json').is_symlink(): continue
            m=read_json(p/'session.json')
            if isinstance(m,dict) and m.get('id')==p.name and m.get('complete') is True:
                m=m.copy(); m['favorite']=(p/'favorite').exists(); result.append(m)
        return sorted(result,key=lambda m:(m.get('order',0),m['id']),reverse=True)
    def cleanup(self,cfg,now=None,usage=None):
        # Only complete, owned sessions, grouped so stereo pairs stay together.
        now=time.time() if now is None else now
        usage=usage or (lambda: shutil.disk_usage(self.path))
        def pct():
            d=usage(); return 100*d.used/d.total if d.total else 100
        if not cfg['retention_hours'] and pct()<cfg['high']: return
        candidates=[m for m in reversed(self.sessions()) if not m['favorite']]
        for m in candidates[:]:
            age=cfg['retention_hours']
            if age and now>=m['created'] and now-m['created']>age*3600:
                self.try_remove(m['id']); candidates.remove(m)
        if pct()>=cfg['high']:
            for m in candidates:
                if pct()<=cfg['low']: break
                self.try_remove(m['id'])
            if pct()>=cfg['high']: raise OSError('Storage full: no deletable recordings')
    def try_remove(self,sid):
        # A concurrent web request may have protected or already deleted this session.
        try: self.remove(sid)
        except (ValueError,FileNotFoundError): return False
        return True
    def remove(self,sid):
        if not ID.fullmatch(sid): raise ValueError('id')
        with self.lock():
            p=self.path/sid; m=read_json(p/'session.json',{})
            if p.is_symlink() or not m.get('complete') or m.get('id')!=sid or (p/'favorite').exists(): raise ValueError('protected or incomplete')
            tomb=self.path/('.delete-'+sid); os.replace(p,tomb); syncdir(self.path)
        try: shutil.rmtree(tomb)
        except FileNotFoundError: pass
        syncdir(self.path)
    def favorite(self,sid,flag):
        if not ID.fullmatch(sid): raise ValueError('id')
        with self.lock():
            p=self.path/sid; m=read_json(p/'session.json',{})
            if p.is_symlink() or m.get('id')!=sid or not m.get('complete'): raise ValueError('unknown session')
            if flag:
                with open(p/'favorite','a') as f: f.flush(); os.fsync(f.fileno())
            else: (p/'favorite').unlink(missing_ok=True)
            syncdir(p)
    def rename(self,sid,title):
        if not ID.fullmatch(sid) or not isinstance(title,str) or len(title)>100 or any(ord(c)<32 for c in title): raise ValueError('invalid title')
        with self.lock():
            p=self.path/sid; m=read_json(p/'session.json',{})
            if p.is_symlink() or m.get('id')!=sid or not m.get('complete'): raise ValueError('unknown session')
            m['title']=title.strip(); atomic_json(p/'session.json',m)
    def recover(self):
        problems=[]
        with self.lock():
            for p in self.path.iterdir():
                if p.is_symlink() or not p.is_dir(): continue
                if p.name.startswith('.delete-') and ID.fullmatch(p.name[8:]):
                    try: shutil.rmtree(p)
                    except FileNotFoundError: pass
                    continue
                if not p.name.startswith('.open-') or not ID.fullmatch(p.name[6:]): continue
                if (p/'session.json').is_symlink(): problems.append(p.name); continue
                m=read_json(p/'session.json')
                if not isinstance(m,dict) or m.get('id')!=p.name[6:]:
                    # No audio can be written before the durable metadata is created.
                    if not list(p.glob('*.wav')): shutil.rmtree(p)
                    else: problems.append(p.name)
                    continue
                try:
                    files=m['files']; rate=m['rate']; counts=[]
                    for f in files:
                        if not re.fullmatch(r'[A-Za-z0-9_-]+\.wav',f['name']): raise ValueError('name')
                        b=f['channels']*3; fp=p/f['name']
                        if fp.is_symlink() or b not in (3,6): raise ValueError('unsafe track')
                        counts.append(max(0,(fp.stat().st_size-44)//b) if fp.exists() else 0)
                    n=min(counts)
                    # Only use a common checkpoint confirmed durable on all tracks.
                    if 'checkpoint' in m: n=min(n,int(m['checkpoint']))
                    if n==0:
                        if any(counts): problems.append(p.name)
                        else: shutil.rmtree(p)
                        continue
                    for f in files:
                        size=n*f['channels']*3
                        with open(p/f['name'],'r+b') as out:
                            out.truncate(44+size); out.seek(0); out.write(header(f['channels'],rate,size)); out.seek(44+size)
                            if size&1: out.write(b'\0')
                            out.flush(); os.fsync(out.fileno())
                    m.update(frames=n,complete=True,recovered=True,reason='power-loss/restart')
                    atomic_json(p/'session.json',m); os.replace(p,self.path/m['id']); syncdir(self.path)
                except (OSError,ValueError,KeyError,TypeError):
                    # Keep unrepairable data, never silently delete it.
                    problems.append(p.name)
        return problems

class SegmentWriter:
    def __init__(self,store,rate,channels,cfg,clock=time.time,cleanup_on_open=True):
        self.store=store; self.rate=rate; self.channels=channels; self.cfg=cfg; self.clock=clock; self.cleanup_on_open=cleanup_on_open; self.durable_frames=0; self.durable_mono=None; self.durable_wall=None
        self.groups=[tuple(range(i,min(i+2,channels))) for i in range(0,channels,2)]
        self.groups=[g for i,g in enumerate(self.groups) if i>=len(cfg['enabled']) or cfg['enabled'][i]]
        if not self.groups: raise ValueError('no enabled tracks')
        self.limit=rate*cfg['seconds']; self.seq=0; self.session=uuid.uuid4().hex[:12]; self.frame_offset=0; self.p=None; self.handles=[]; self.frames=0; self.last_sync=0
    def open(self):
        if self.cleanup_on_open: self.store.cleanup(self.cfg)
        created=self.clock(); self.seq+=1
        stamp=datetime.fromtimestamp(created,timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        sid=f'{stamp}-{self.session}-{self.seq:06d}'; self.p=self.store.path/('.open-'+sid)
        self.p.mkdir(mode=0o750); files=[]
        for g in self.groups:
            i=g[0]//2; label=self.cfg['names'][i] if i<len(self.cfg['names']) else f'Input_{g[0]+1}'+(f'_{g[-1]+1}' if len(g)>1 else '')
            files.append(dict(name=f'{sid}_{i+1:02d}_{safe_name(label)}.wav',channels=len(g),inputs=[x+1 for x in g]))
        # A monotonic sequence persisted via the previous highest order, even without RTC/NTP.
        existing=self.store.sessions(); order=max([x.get('order',0) for x in existing]+[0])+1
        self.meta=dict(id=sid,created=created,order=order,stream=self.session,segment=self.seq,offset=self.frame_offset,rate=self.rate,bits=24,files=files,frames=0,checkpoint=0,complete=False)
        atomic_json(self.p/'session.json',self.meta); syncdir(self.store.path)
        self.handles=[]; self.frames=0
        for f in files:
            h=open(self.p/f['name'],'w+b',buffering=0); self.handles.append(h); h.write(header(f['channels'],self.rate,0))
        self.last_sync=time.monotonic()
    def checkpoint(self):
        for h,f in zip(self.handles,self.meta['files']):
            size=self.frames*f['channels']*3
            h.seek(0); h.write(header(f['channels'],self.rate,size)); h.seek(44+size); os.fsync(h.fileno())
        self.meta['checkpoint']=self.frames
        atomic_json(self.p/'session.json',self.meta)
        self.last_sync=time.monotonic()
        self.durable_frames=self.frame_offset; self.durable_mono=self.last_sync; self.durable_wall=time.time()
    def write(self,data):
        stride=self.channels*3
        if len(data)%stride: raise ValueError('partial audio frame')
        pos=0
        while pos<len(data):
            if self.p is None: self.open()
            n=min((len(data)-pos)//stride,self.limit-self.frames); end=pos+n*stride
            for h,payload in zip(self.handles,split_pcm(data[pos:end],self.channels,self.groups)):
                if h.write(payload)!=len(payload): raise OSError('short disk write')
            self.frames+=n; self.frame_offset+=n; pos=end
            if self.frames==self.limit: self.close('split')
            elif self.meta['checkpoint']==0 or time.monotonic()-self.last_sync>=3: self.checkpoint()
    def close(self,reason='stop'):
        if self.p is None: return
        self.checkpoint()
        for h,f in zip(self.handles,self.meta['files']):
            size=self.frames*f['channels']*3
            h.truncate(44+size); h.seek(44+size)
            if size&1: h.write(b'\0')
            os.fsync(h.fileno()); h.close()
        self.handles=[]
        self.meta.update(frames=self.frames,complete=True,recovered=False,reason=reason)
        atomic_json(self.p/'session.json',self.meta)
        with self.store.lock():
            os.replace(self.p,self.store.path/self.meta['id']); syncdir(self.store.path)
        self.p=None; self.frames=0
    def abort(self):
        for h in self.handles:
            try: h.close()
            except OSError: pass
        self.handles=[]; self.p=None
