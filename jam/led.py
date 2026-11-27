import time, subprocess
from pathlib import Path
from .core import read_json, atomic_json
from .daemon import RUN

def find(names):
    for name in names:
        p=Path('/sys/class/leds')/name
        if p.exists():
            try: (p/'trigger').write_text('none'); return p
            except OSError: pass
    return None

def set_led(p,on):
    if p:
        try: (p/'brightness').write_text((p/'max_brightness').read_text().strip() if on else '0')
        except OSError: pass

def main():
    green=find(('ACT','act','led0')); red=find(('PWR','pwr','led1')); boot=time.monotonic(); tick=0; undervolt=False
    while True:
        s=read_json(RUN/'status.json',{})
        fresh=time.monotonic()-s.get('updated_mono',0)<5
        if tick%20==0:
            try:
                x=subprocess.check_output(['vcgencmd','get_throttled'],text=True,timeout=1); undervolt=bool(int(x.strip().split('=')[-1],16)&1)
            except (OSError,ValueError,subprocess.SubprocessError): undervolt=False
            try:
                path=RUN/'led.json'; atomic_json(path,{'green_control':green is not None,'red_control':red is not None,'undervoltage':undervolt},False)
            except OSError: pass
        state=s.get('state') if fresh else 'boot' if time.monotonic()-boot<30 else 'error'
        if undervolt or (state=='recording' and (s.get('durable_age') is None or s['durable_age']+max(0,time.monotonic()-s.get('updated_mono',0))>8)): state='error'
        g=state=='recording' or state in ('boot','ready') and tick%4<2
        r=state=='waiting' or state=='error' and tick%2==0
        set_led(green,g); set_led(red,r); time.sleep(.25); tick+=1

if __name__=='__main__': main()
