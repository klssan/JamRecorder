import unittest, tempfile, hashlib, wave, os
from pathlib import Path
from jam.core import Store, SegmentWriter, DEFAULT, split_pcm

@unittest.skipUnless(os.getenv('JAM_FULL_TEST')=='1','Enable JAM_FULL_TEST=1 for 15-minute boundary test')
class RealBoundaryTest(unittest.TestCase):
    def test_real_48k_24bit_15_minute_boundary(self):
        # Simulate 900 s + 12345 frames, irregular blocks, independently compare track bytes.
        with tempfile.TemporaryDirectory() as td:
            store=Store(Path(td)/'rec'); w=SegmentWriter(store,48000,4,DEFAULT)
            n=48000*900+12345; block=65537; expected=[hashlib.sha256(),hashlib.sha256()]
            # Deterministic nonzero sample sequence; use independently constructed interleave.
            samples=[(i*7919+c*137).to_bytes(4,'little')[:3] for i in range(1021) for c in range(4)]
            raw=b''.join(samples); off=0
            stereo=[b''.join(samples[i*4+c] for i in range(1021) for c in pair) for pair in ((0,1),(2,3))]
            while off<n:
                count=min(block,n-off); start=(off%1021)*12; data=(raw*((start+count*12+len(raw)-1)//len(raw)))[start:start+count*12]
                # Independently generate each expected stereo stream from the original sample sequence.
                for i,pattern in enumerate(stereo):
                    st=(off%1021)*6; expected[i].update((pattern*((st+count*6+len(pattern)-1)//len(pattern)))[st:st+count*6])
                w.write(data); off+=count
            w.close(); sess=list(reversed(store.sessions())); self.assertEqual([x['frames'] for x in sess],[43200000,12345]); self.assertEqual(sess[1]['offset'],43200000)
            actual=[hashlib.sha256(),hashlib.sha256()]
            for m in sess:
                for i,f in enumerate(m['files']):
                    with wave.open(str(store.path/m['id']/f['name']),'rb') as wav:
                        self.assertEqual((wav.getframerate(),wav.getsampwidth(),wav.getnchannels(),wav.getnframes()),(48000,3,2,m['frames']))
                        while b:=wav.readframes(65536): actual[i].update(b)
            self.assertEqual([x.hexdigest() for x in actual],[x.hexdigest() for x in expected])
