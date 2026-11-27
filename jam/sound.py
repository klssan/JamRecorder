"""Direct ALSA capture; never conceal overruns with synthesized silence."""
import ctypes as C, ctypes.util, re, glob, os
from pathlib import Path


def devices():
    result=[]
    try: lines=Path('/proc/asound/pcm').read_text().splitlines()
    except OSError: return result
    for line in lines:
        m=re.match(r'(\d+)-(\d+):\s*(.*?)\s*:\s*.*capture\s+[1-9]',line)
        if not m: continue
        card,dev=int(m[1]),int(m[2]); sys=Path(f'/sys/class/sound/card{card}/device')
        if 'usb' not in str(sys.resolve()).lower(): continue
        try: cid=Path(f'/proc/asound/card{card}/id').read_text().strip()
        except OSError: continue
        chans=set()
        for stream in glob.glob(f'/proc/asound/card{card}/stream*'):
            try:
                for cap in re.findall(r'Capture:\s*(.*?)(?=\nPlayback:|\Z)',Path(stream).read_text(),re.S):
                    chans.update(int(x) for x in re.findall(r'Channels:\s*(\d+)',cap))
            except OSError: pass
        result.append(dict(id=f'hw:CARD={cid},DEV={dev}',name=m[3],card=card,channels=sorted(chans,reverse=True)))
    return result


def to24(data,fmt):
    if fmt=='S24_3LE': return data
    stride=2 if fmt=='S16_LE' else 4
    out=bytearray(len(data)//stride*3)
    if fmt=='S16_LE': out[1::3]=data[0::2]; out[2::3]=data[1::2]
    else:
        start=1 if fmt=='S32_LE' else 0
        for i in range(3): out[i::3]=data[start+i::4]
    return bytes(out)

class PCM:
    def __init__(self,dev,cfg):
        self.lib=C.CDLL('libasound.so.2'); self.handle=C.c_void_p()
        a=self.lib
        a.snd_pcm_open.argtypes=[C.POINTER(C.c_void_p),C.c_char_p,C.c_int,C.c_int]; a.snd_pcm_open.restype=C.c_int
        a.snd_pcm_close.argtypes=[C.c_void_p]; a.snd_pcm_close.restype=C.c_int
        a.snd_pcm_set_params.argtypes=[C.c_void_p,C.c_int,C.c_int,C.c_uint,C.c_uint,C.c_int,C.c_uint]; a.snd_pcm_set_params.restype=C.c_int
        a.snd_pcm_readi.argtypes=[C.c_void_p,C.c_void_p,C.c_ulong]; a.snd_pcm_readi.restype=C.c_long
        a.snd_pcm_format_value.argtypes=[C.c_char_p]; a.snd_pcm_format_value.restype=C.c_int
        a.snd_strerror.argtypes=[C.c_int]; a.snd_strerror.restype=C.c_char_p
        a.snd_pcm_hw_params_malloc.argtypes=[C.POINTER(C.c_void_p)]; a.snd_pcm_hw_params_malloc.restype=C.c_int
        a.snd_pcm_hw_params_free.argtypes=[C.c_void_p]; a.snd_pcm_hw_params_free.restype=None
        a.snd_pcm_hw_params_current.argtypes=[C.c_void_p,C.c_void_p]; a.snd_pcm_hw_params_current.restype=C.c_int
        a.snd_pcm_hw_params_get_rate.argtypes=[C.c_void_p,C.POINTER(C.c_uint),C.POINTER(C.c_int)]; a.snd_pcm_hw_params_get_rate.restype=C.c_int
        a.snd_pcm_hw_params_get_channels.argtypes=[C.c_void_p,C.POINTER(C.c_uint)]; a.snd_pcm_hw_params_get_channels.restype=C.c_int
        channels=[cfg['channels']] if cfg['channels'] else (dev['channels'] or list(dict.fromkeys([2,1,4,6,8,16,32]+list(range(3,33)))))
        channels=[n for n in channels if 1<=n<=32]
        # Do not silently resample or mix. Try native requested rate first.
        for rate in dict.fromkeys([cfg['rate'],48000,44100,96000,88200]):
            for ch in channels:
                for fmt in ('S24_3LE','S32_LE','S24_LE','S16_LE'):
                    rc=a.snd_pcm_open(C.byref(self.handle),dev['id'].encode(),1,0)
                    if rc<0: raise OSError(a.snd_strerror(rc).decode())
                    rc=a.snd_pcm_set_params(self.handle,a.snd_pcm_format_value(fmt.encode()),3,ch,rate,0,500000)
                    if rc>=0 and self.actual_params()==(rate,ch):
                        self.channels=ch; self.rate=rate; self.fmt=fmt; self.frames=max(128,rate//20); self.width={'S24_3LE':3,'S32_LE':4,'S24_LE':4,'S16_LE':2}[fmt]
                        self.buf=C.create_string_buffer(self.frames*ch*self.width); return
                    self.close()
        raise OSError('No supported native PCM combination')
    def actual_params(self):
        a=self.lib; p=C.c_void_p(); rate=C.c_uint(); ch=C.c_uint(); direction=C.c_int()
        if a.snd_pcm_hw_params_malloc(C.byref(p))<0: return None
        try:
            if a.snd_pcm_hw_params_current(self.handle,p)<0 or a.snd_pcm_hw_params_get_rate(p,C.byref(rate),C.byref(direction))<0 or a.snd_pcm_hw_params_get_channels(p,C.byref(ch))<0: return None
            return rate.value,ch.value
        finally: a.snd_pcm_hw_params_free(p)
    def read(self):
        n=self.lib.snd_pcm_readi(self.handle,self.buf,self.frames)
        if n<0: raise OSError('ALSA discontinuity: '+self.lib.snd_strerror(n).decode())
        return to24(self.buf.raw[:n*self.channels*self.width],self.fmt)
    def close(self):
        if self.handle.value: self.lib.snd_pcm_close(self.handle); self.handle=C.c_void_p()
