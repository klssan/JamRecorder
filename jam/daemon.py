import os, sys, time, socket, queue, threading, subprocess, re, select, shutil, logging, signal
from pathlib import Path
from .core import Store, SegmentWriter, DEFAULT, validate, read_json, atomic_json
from .sound import devices, PCM

ROOT=Path(os.environ.get('JAM_DATA','/srv/jam')); RUN=Path(os.environ.get('JAM_RUN','/run/jamrecorder'))
LOG=logging.getLogger('jam')

def notify(msg):
    address=os.getenv('NOTIFY_SOCKET')
    if address:
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as s:
            try: s.sendto(msg.encode(),('\0'+address[1:]) if address.startswith('@') else address)
            except OSError: pass

def midi_ports():
    try:
        r=subprocess.run(['aseqdump','-l'],capture_output=True,text=True,timeout=2)
        return [dict(id=m[1],name=m[2].strip()) for line in r.stdout.splitlines() if (m:=re.match(r'\s*(\d+:\d+)\s+(.+)',line)) and not m[1].startswith(('0:','14:')) and 'aseqdump' not in m[2].lower()]
    except (OSError,subprocess.TimeoutExpired): return []

def midi_loop(events,control):
    p=None; selected=None; checked=0; tail=""
    while True:
        try:
            if time.monotonic()-checked>2:
                checked=time.monotonic(); ports=midi_ports(); control['ports']=ports
                pref=control.get('midi',''); target=next((x for x in ports if x['id']==pref or x['name']==pref),None) if pref else next(iter(ports),None)
                key=(target['id'],target['name']) if target else None
                if p and (p.poll() is not None or key!=selected): p.terminate(); p.wait(timeout=2); p=None; control['connected']=False; events.put('disconnect')
                if key and not p:
                    p=subprocess.Popen(['stdbuf','-oL','aseqdump','-p',key[0]],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL); selected=key; tail=""; control['connected']=True
            if not p: time.sleep(.25); continue
            if select.select([p.stdout],[],[],.25)[0]:
                # Read available bytes, not buffered readline (which can hide additional events).
                data=os.read(p.stdout.fileno(),8192).decode(errors='replace')
                if not data:
                    p.wait(timeout=1); p=None; control['connected']=False; events.put('disconnect'); time.sleep(.25); continue
                parts=(tail+data).split("\n"); tail=parts.pop()
                for line in parts:
                    m=re.search(r'^\s*\d+:\d+\s+(Start|Stop|Continue)\s*$',line,re.I)
                    if m: events.put(m[1].lower())
        except (OSError,subprocess.TimeoutExpired):
            if p:
                p.kill()
                try: p.wait(timeout=1)
                except subprocess.TimeoutExpired: pass
                p=None
            control['connected']=False; events.put('disconnect'); time.sleep(1)

class Maintenance:
    """Storage housekeeping outside the audio writer; bounded to one worker."""
    def __init__(self,store,cfg):
        self.store=store; self.cfg=cfg; self.error=None; self.metrics={}; self.done=threading.Event(); self.stop=threading.Event(); self.wake=threading.Event(); self.heartbeat=time.monotonic()
        self.worker=threading.Thread(target=self.run,daemon=True); self.worker.start()
    def run(self):
        while not self.stop.is_set():
            try: self.metrics=self.store.cleanup(self.cfg) or {}; self.error=None
            except Exception as e: self.error=str(e)
            self.heartbeat=time.monotonic(); self.done.set(); self.wake.wait(2); self.wake.clear()
    def close(self): self.stop.set(); self.wake.set(); self.worker.join(1)

def capture(pcm,q,stop,fault):
    try:
        while not stop.is_set():
            data=pcm.read()
            if data: q.put(data,timeout=.5)
    except Exception as e: fault.append(str(e)); stop.set()
    finally: pcm.close()

def level(data,ch):
    # Sample a subset for a low-cost peak approximation; recording is untouched.
    stride=ch*3; step=max(1,len(data)//stride//300)*stride
    return [round(max((abs(int.from_bytes(data[i+c*3:i+c*3+3],'little',signed=True)) for i in range(0,len(data),step)),default=0)/8388608,4) for c in range(ch)]

def main():
    logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s'); RUN.mkdir(parents=True,exist_ok=True)
    store=Store(ROOT/'recordings'); recovery_problems=store.recover(); cfg=validate(read_json(ROOT/'state/settings.json',DEFAULT)); events=queue.Queue(); midi={'ports':[],'connected':False,'midi':cfg['midi']}
    threading.Thread(target=midi_loop,args=(events,midi),daemon=True).start()
    old=store.sessions(); last_success=old[0]['created']+old[0]['frames']/old[0]['rate'] if old else None
    maintenance=Maintenance(store,cfg)
    command_seen=read_json(RUN/'command.json',{}).get('id'); requested=cfg['mode']=='continuous'; last_error=''; last_poll=0; last_status=0; pcm=None; writer=None; worker=None; stop=None; faults=[]; q=None; current=None; levels=[]; last_audio=0; last_disk=0; last_sync=0; boot_id=os.urandom(8).hex(); state='waiting'; retry=0; last_gap=read_json(ROOT/'state/last-gap.json'); durable_mono=None; total_durable=0; gap_count=0; last_notice=None
    def publish():
        d=shutil.disk_usage(store.path)
        status=dict(state=state,error=last_error,mode=cfg['mode'],recording=state=='recording',device=current,devices=devices(),midi_ports=midi['ports'],midi_connected=midi['connected'],rate=pcm.rate if pcm else None,channels=pcm.channels if pcm else None,native_format=pcm.fmt if pcm else None,levels=levels,last_success=last_success,last_gap=last_gap,recovery_problems=recovery_problems,clock_synced=Path('/run/systemd/timesync/synchronized').exists(),storage=read_json(RUN/'storage.json',{}),used=round(100*d.used/d.total,1),free=d.free,capacity=d.total,boot_id=boot_id,updated=time.time(),updated_mono=time.monotonic(),led=read_json(RUN/'led.json',{}),active=writer.meta['id'] if writer and writer.p else None, durable_age=round(time.monotonic()-durable_mono,2) if durable_mono is not None else None, queue_blocks=q.qsize() if pcm and q else 0, gap_count=gap_count, maintenance_error=maintenance.error,ring=maintenance.metrics)
        atomic_json(RUN/'status.json',status,False)
    def disconnect(reason):
        nonlocal pcm,writer,worker,current,stop,levels,last_gap,durable_mono,gap_count
        if writer:
            try:
                if reason in ('settings','stop'): writer.close(reason)
                else: writer.abort(); recovery_problems.extend(x for x in store.recover() if x not in recovery_problems)
            except Exception: writer.abort(); recovery_problems.extend(x for x in store.recover() if x not in recovery_problems)
            writer=None
        if stop: stop.set()
        if worker: worker.join(2)
        if worker and worker.is_alive():
            # systemd kills the entire process and reopens the device, never hang on capture.
            os._exit(2)
        pcm=None; worker=None; current=None; levels=[]; durable_mono=None
        if reason not in ('settings','stop'):
            gap_count+=1; last_gap=dict(at=time.time(),reason=reason)
            try: atomic_json(ROOT/'state/last-gap.json',last_gap)
            except OSError: LOG.warning('Could not persist discontinuity')
    shutdown=threading.Event()
    for sig in (signal.SIGTERM,signal.SIGINT): signal.signal(sig,lambda *_: shutdown.set())
    notify('READY=1')
    last_clock=0
    while not shutdown.is_set():
        now=time.monotonic(); notify('WATCHDOG=1')
        try:
            if now-last_poll>.5:
                last_poll=now
                new=validate(read_json(ROOT/'state/settings.json',cfg))
                if new!=cfg:
                    mode_changed=new['mode']!=cfg['mode']; reconnect=any(new[k]!=cfg[k] for k in ('rate','device','channels','seconds','names','enabled'))
                    if reconnect: disconnect('settings')
                    if mode_changed: requested=new['mode']=='continuous'
                    cfg=new; midi['midi']=cfg['midi']; maintenance.cfg=cfg; maintenance.wake.set()
                    if writer: writer.cfg=cfg
                command=read_json(RUN/'command.json',{})
                if command.get('id') and command['id']!=command_seen:
                    command_seen=command['id']; requested=command.get('record') is True
                if maintenance.error: raise OSError(maintenance.error)
                if now-maintenance.heartbeat>12: raise OSError('Speicherpflege blockiert')
                if now-last_disk>1:
                    last_disk=now
                    d=shutil.disk_usage(store.path)
                    if d.free<max(1024*1024, (pcm.rate*pcm.channels*3*10 if pcm else 0)):
                        raise OSError('Zu wenig freier Speicher fuer sichere Aufnahme')
            # Drain MIDI independently of the slower settings poll. Transport latency is one audio block, not 500 ms.
            while not events.empty():
                ev=events.get_nowait()
                if cfg['mode']=='midi': requested=ev in ('start','continue')
            if now-last_clock>60 and time.time()>1700000000:
                last_clock=now; atomic_json(ROOT/'state/clock.json',{'epoch':int(time.time())})
            if pcm is None and now>=retry and maintenance.done.is_set():
                available=devices(); chosen=next((x for x in available if x['id']==cfg['device']),None) if cfg['device'] else next(iter(available),None)
                if chosen is None:
                    state='waiting'; last_error='Kein USB-Audiogeraet gefunden'; retry=now+1
                else:
                    pcm=PCM(chosen,cfg); last_notice=None; current=chosen; stop=threading.Event(); q=queue.Queue(maxsize=160); faults=[]; worker=threading.Thread(target=capture,args=(pcm,q,stop,faults),daemon=True); worker.start(); last_audio=now; state='ready'; last_error=''
            if pcm:
                if faults: raise OSError(faults[0])
                try: data=q.get(timeout=.1)
                except queue.Empty: data=None
                if data:
                    # A Start/Stop can arrive while awaiting the next audio block.
                    while not events.empty():
                        ev=events.get_nowait()
                        if cfg['mode']=='midi': requested=ev in ('start','continue')
                    last_audio=time.monotonic()
                    if requested:
                        if writer is None: writer=SegmentWriter(store,pcm.rate,pcm.channels,cfg,cleanup_on_open=False); last_sync=0
                        writer.write(data)
                        if writer.durable_mono is not None:
                            durable_mono=writer.durable_mono; last_success=writer.durable_wall; state='recording'; last_error=''
                        else: state='ready'
                    else:
                        if writer: writer.close('stop'); last_success=writer.durable_wall; writer=None; last_sync=0; durable_mono=None
                        state='ready'; last_error=''
                    if now-last_status>.5: levels=level(data,pcm.channels)
                elif time.monotonic()-last_audio>8: raise OSError('Keine Audiodaten seit 8 Sekunden')
            else: time.sleep(.1)
        except Exception as e:
            message=str(e)
            if message!=last_notice: LOG.exception('Capture/storage failure'); last_notice=message
            last_error=message; state='error'
            if pcm or writer: disconnect(last_error)
            last_sync=0; retry=time.monotonic()+2; shutdown.wait(.5)
        if now-last_status>=.5:
            last_status=now
            try: publish()
            except OSError: LOG.exception('status write failed')
    notify('STOPPING=1')
    disconnect('stop'); maintenance.close(); state='waiting'; last_error='Recorder beendet'
    try: publish()
    except OSError: pass

if __name__=='__main__': main()
