"""End-to-end daemon test with a paced fake USB device and fake MIDI input."""
import os, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from jam.core import Store, DEFAULT, atomic_json, read_json

FAKE=r'''
import time,os
from pathlib import Path
from jam import daemon as d
from jam.core import read_json
P=d.RUN/'present'
D={'id':'hw:CARD=Fake,DEV=0','name':'Fake USB','channels':[4],'card':1}
d.devices=lambda:[D] if P.exists() else []
class FakePCM:
    def __init__(self,dev,cfg): self.rate=cfg['rate'];self.channels=4;self.fmt='S24_3LE';self.frames=2400
    def read(self):
        time.sleep(.025)
        if not P.exists(): raise OSError('simulated USB disconnect')
        return b'\x11\x22\x33\x44\x55\x66\x77\x88\x99\x01\x02\x03'*self.frames
    def close(self): pass
d.PCM=FakePCM
def midi(q,control):
    seen=None;control['connected']=True
    while True:
        m=read_json(d.RUN/'test-midi.json',{})
        if m.get('id') and m['id']!=seen: seen=m['id'];q.put(m['event'])
        time.sleep(.01)
d.midi_loop=midi
d.main()
'''
class DaemonIntegration(unittest.TestCase):
    def test_modes_restart_and_hotplug(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/'data'; run=Path(td)/'run'; (root/'state').mkdir(parents=True); run.mkdir(); store=Store(root/'recordings'); (run/'present').touch(); cfg=DEFAULT|{'seconds':1}; atomic_json(root/'state/settings.json',cfg)
            env=os.environ|{'JAM_DATA':str(root),'JAM_RUN':str(run),'PYTHONUNBUFFERED':'1'}
            log=Path(td)/'daemon.log'; procs=[]
            def start():
                with log.open('ab') as f: p=subprocess.Popen([sys.executable,'-c',FAKE],env=env,stdout=f,stderr=f)
                procs.append(p);return p
            def wait(pred,timeout=8):
                until=time.monotonic()+timeout
                while time.monotonic()<until:
                    s=read_json(run/'status.json',{})
                    if pred(s):return s
                    time.sleep(.05)
                self.fail(f'Timeout; status={read_json(run/"status.json",{})}; log={log.read_text()[-3000:]}')
            def command(id,record): atomic_json(run/'command.json',{'id':str(id),'record':record},False)
            def midi(id,event):atomic_json(run/'test-midi.json',{'id':str(id),'event':event},False)
            try:
                p=start(); first=wait(lambda s:s.get('recording') and s.get('active')); boot=first['boot_id']; wait(lambda s:len(store.sessions())>=1 and bool(s.get('active')) and read_json(store.path/('.open-'+s['active'])/'session.json',{}).get('checkpoint',0)>0)
                # Simulate hard power loss at the process boundary; actual flash power cuts require the Pi.
                p.kill();p.wait(timeout=3);p=start(); wait(lambda s:s.get('boot_id')!=boot and s.get('recording')); wait(lambda s:any(m.get('recovered') for m in store.sessions()))
                command(1,False);wait(lambda s:s.get('state')=='ready');
                cfg['mode']='midi';atomic_json(root/'state/settings.json',cfg);wait(lambda s:s.get('mode')=='midi' and s.get('state')=='ready');midi(1,'start');wait(lambda s:s.get('recording'));midi(2,'stop');wait(lambda s:s.get('state')=='ready')
                # Device disappears while recording, then automatically returns.
                cfg['mode']='continuous';atomic_json(root/'state/settings.json',cfg);wait(lambda s:s.get('mode')=='continuous' and s.get('recording'));(run/'present').unlink();wait(lambda s:s.get('state') in ('error','waiting') and not s.get('recording'));(run/'present').touch();wait(lambda s:s.get('recording') and s.get('last_gap'))
                cfg['mode']='manual';atomic_json(root/'state/settings.json',cfg);wait(lambda s:s.get('mode')=='manual' and s.get('state')=='ready');command(2,True);wait(lambda s:s.get('recording'));command(3,False);wait(lambda s:s.get('state')=='ready')
                p.terminate();self.assertEqual(p.wait(timeout=5),0)
            finally:
                for p in procs:
                    if p.poll() is None:p.kill();p.wait(timeout=3)
