import tempfile, unittest, wave, shutil, struct, random, os
from pathlib import Path
from collections import namedtuple
from jam.core import Store, SegmentWriter, DEFAULT, validate, split_pcm, read_json
from jam.sound import to24, PCM


def frames(n,ch=4,offset=0):
    return b''.join(((i+offset)*100+c-1000).to_bytes(3,'little',signed=True) for i in range(n) for c in range(ch))

def wavread(p):
    with wave.open(str(p),'rb') as f: return f.getparams(),f.readframes(f.getnframes())

class RecordingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.store=Store(Path(self.tmp.name)/'rec')
    def tearDown(self): self.tmp.cleanup()
    def writer(self,**kwargs): return SegmentWriter(self.store,100,4,validate(DEFAULT|{'seconds':1}|kwargs))
    def record(self,n=100,**kwargs):
        w=self.writer(**kwargs); w.write(frames(n)); w.close(); return self.store.sessions()[0]
    def test_exact_split_and_channel_order_irregular_reads(self):
        w=self.writer(names=['Circuit','MiniFreak']); data=frames(351); pos=0; rng=random.Random(3)
        while pos<351:
            count=min(rng.randint(1,151),351-pos); w.write(data[pos*12:(pos+count)*12]); pos+=count
        w.close(); sessions=list(reversed(self.store.sessions()))
        self.assertEqual([m['frames'] for m in sessions],[100,100,100,51]); self.assertEqual([m['offset'] for m in sessions],[0,100,200,300]); self.assertEqual(len({m['stream'] for m in sessions}),1)
        expected=[bytearray(),bytearray()]
        for i in range(351):
            expected[0]+=data[i*12:i*12+6]; expected[1]+=data[i*12+6:i*12+12]
        actual=[bytearray(),bytearray()]
        for m in sessions:
            for i,f in enumerate(m['files']):
                self.assertIn(m['id'],f['name']); par,b=wavread(self.store.path/m['id']/f['name']); self.assertEqual((par.nchannels,par.sampwidth,par.framerate,par.nframes),(2,3,100,m['frames'])); actual[i]+=b
        self.assertEqual(actual,expected)
    def test_recover_at_common_durable_checkpoint(self):
        w=self.writer(); data=frames(64); w.write(data[:30*12]); w.checkpoint(); w.write(data[30*12:]); p=w.p; meta=w.meta.copy(); w.abort()
        self.assertFalse(self.store.sessions()); self.assertTrue(p.exists()); self.assertEqual(self.store.recover(),[])
        m=self.store.sessions()[0]; self.assertTrue(m['recovered']); self.assertEqual(m['frames'],30); self.assertEqual(m['id'],meta['id'])
        for i,f in enumerate(m['files']): self.assertEqual(wavread(self.store.path/m['id']/f['name'])[1],split_pcm(data[:30*12],4,[(0,1),(2,3)])[i])
    def test_recover_truncated_track_stays_synchronized(self):
        w=self.writer(); w.write(frames(60)); w.checkpoint(); p=w.p; f=w.meta['files'][1]; w.abort(); os.truncate(p/f['name'],44+17*6+2)
        self.assertEqual(self.store.recover(),[]); m=self.store.sessions()[0]; self.assertEqual(m['frames'],17)
        for f in m['files']: self.assertEqual(wavread(self.store.path/m['id']/f['name'])[0].nframes,17)
    def test_uncheckpointed_audio_preserved_for_manual_recovery(self):
        w=self.writer(); w.open(); p=w.p; w.handles[0].write(frames(10,2)); w.handles[1].write(frames(10,2)); w.abort()
        self.assertEqual(self.store.recover(),[p.name]); self.assertTrue(p.exists()); self.assertEqual(self.store.sessions(),[])
    def test_mono_padding_and_odd_channel_count(self):
        w=SegmentWriter(self.store,100,3,validate(DEFAULT|{'seconds':1})); data=frames(5,3); w.write(data); w.close(); m=self.store.sessions()[0]
        self.assertEqual([f['channels'] for f in m['files']],[2,1]); fp=self.store.path/m['id']/m['files'][1]['name']; self.assertEqual(fp.stat().st_size,44+15+1)
        raw=fp.read_bytes(); self.assertEqual(struct.unpack_from('<I',raw,4)[0],len(raw)-8); self.assertEqual(wavread(fp)[1],b''.join(data[i*9+6:i*9+9] for i in range(5)))
    def test_disabled_pair(self):
        m=self.record(enabled=[False,True]); self.assertEqual(len(m['files']),1); self.assertEqual(m['files'][0]['inputs'],[3,4]); self.assertEqual(wavread(self.store.path/m['id']/m['files'][0]['name'])[1],split_pcm(frames(100),4,[(2,3)])[0])
    def test_ring_deletes_oldest_unprotected_and_keeps_pairs(self):
        a=self.record(); b=self.record(); c=self.record(); self.store.favorite(a['id'],True)
        Usage=namedtuple('Usage','total used free')
        def usage():
            n=len(self.store.sessions()); return Usage(100000,100000-(100 if n>1 else 20000),100 if n>1 else 20000)
        self.store.cleanup(DEFAULT,usage=usage)
        self.assertEqual([m['id'] for m in self.store.sessions()],[a['id']]); self.assertFalse((self.store.path/b['id']).exists()); self.assertFalse((self.store.path/c['id']).exists())
    def test_below_threshold_does_not_delete(self):
        a=self.record(); U=namedtuple('U','total used free'); self.store.cleanup(DEFAULT,usage=lambda:U(100000,90000,10000)); self.assertEqual(len(self.store.sessions()),1)
    def test_full_protected_disk_fails_safely(self):
        a=self.record(); self.store.favorite(a['id'],True); U=namedtuple('U','total used free')
        with self.assertRaises(OSError): self.store.cleanup(DEFAULT,usage=lambda:U(100,95,5))
        self.assertTrue((self.store.path/a['id']).exists())
        with self.assertRaises(ValueError): self.store.remove(a['id'])
    def test_never_deletes_active_or_unrelated(self):
        a=self.record(); w=self.writer(); w.write(frames(20)); p=w.p; (self.store.path/'other.txt').write_text('keep')
        U=namedtuple('U','total used free')
        def usage(): return U(100000,99900 if self.store.sessions() else 70000,100 if self.store.sessions() else 30000)
        self.store.cleanup(DEFAULT,usage=usage); self.assertTrue(p.exists()); self.assertTrue((self.store.path/'other.txt').exists()); w.abort()
    def test_clock_goes_backward_order_still_correct(self):
        w=SegmentWriter(self.store,100,4,validate(DEFAULT|{'seconds':1}),clock=lambda:10000); w.write(frames(100)); w.close()
        old=self.store.sessions()[0]; w=SegmentWriter(self.store,100,4,validate(DEFAULT|{'seconds':1}),clock=lambda:200); w.write(frames(100)); w.close(); self.assertGreater(self.store.sessions()[0]['order'],old['order'])
    def test_invalid_settings_and_traversal(self):
        for data in ({'high':90,'low':90},{'seconds':0},{'rate':1},{'enabled':[False,False]},{'channels':True}):
            with self.assertRaises(ValueError): validate(data)
        with self.assertRaises(ValueError): self.store.remove('../x')
    def test_alsa_formats(self):
        self.assertEqual(to24(bytes.fromhex('3412ffff0080'),'S16_LE'),bytes.fromhex('00341200ffff000080'))
        self.assertEqual(to24(bytes.fromhex('0011223300ffffff'),'S32_LE'),bytes.fromhex('112233ffffff'))
        self.assertEqual(to24(bytes.fromhex('11223300ffffff00'),'S24_LE'),bytes.fromhex('112233ffffff'))
    def test_alsa_null_device_smoke_if_available(self):
        try: p=PCM({'id':'null','channels':[2]},DEFAULT)
        except (OSError,ValueError): self.skipTest('No ALSA null device on runner')
        try:
            b=p.read(); self.assertEqual(p.rate,48000); self.assertEqual(p.channels,2); self.assertEqual(len(b),p.frames*6)
        finally:p.close()

    def test_renamed_wav_protects_pair_and_excludes_bytes(self):
        m=self.record(); p=self.store.path/m['id']
        first=p/m['files'][0]['name']; second=p/m['files'][1]['name']
        first.rename(p/'My best jam.wav')
        U=namedtuple('U','total used free')
        stats,_=self.store.ring_metrics(lambda:U(100000,90000,10000))
        self.assertEqual(stats['ring_bytes'],0); self.assertGreater(stats['protected_bytes'],0)
        self.assertEqual(stats['ring_percent'],0)
        self.assertTrue(self.store.sessions()[0]['protected'])
        other=self.record()
        self.store.cleanup(DEFAULT,usage=lambda:U(100000,99900 if (self.store.path/other['id']).exists() else 80000,100 if (self.store.path/other['id']).exists() else 20000))
        self.assertTrue((p/'My best jam.wav').exists()); self.assertTrue(second.exists())
        self.assertFalse((self.store.path/other['id']).exists())
        with self.assertRaises(ValueError): self.store.remove(m['id'])

    def test_web_name_protection_is_persistent(self):
        m=self.record(); self.store.rename(m['id'],'Good take')
        self.store.favorite(m['id'],False); self.store.rename(m['id'],'')
        self.assertTrue(self.store.sessions()[0]['protected'])
        with self.assertRaises(ValueError): self.store.remove(m['id'])

    def test_legacy_manifest_still_detects_rename(self):
        from jam.core import atomic_json
        m=self.record(); p=self.store.path/m['id']; meta=read_json(p/'session.json')
        meta.pop('filename_hash'); atomic_json(p/'session.json',meta)
        self.assertFalse(self.store.sessions()[0]['protected'])
        (p/m['files'][0]['name']).rename(p/'old-but-good.wav')
        self.assertTrue(self.store.sessions()[0]['protected'])

    def test_restart_does_not_purge_renamed_file_in_pending_deletion(self):
        m=self.record(); p=self.store.path/m['id']; tomb=self.store.path/('.delete-'+m['id'])
        p.rename(tomb); (tomb/m['files'][0]['name']).rename(tomb/'keep.wav')
        self.store.recover()
        self.assertTrue((p/'keep.wav').exists()); self.assertTrue((p/m['files'][1]['name']).exists())

    def test_ring_ratio_ignores_saved_and_foreign_bytes(self):
        a=self.record(); self.store.favorite(a['id'],True); b=self.record()
        (self.store.path/'foreign.bin').write_bytes(bytes(1024))
        managed=next(m['bytes'] for m in self.store.sessions() if m['id']==b['id'])
        U=namedtuple('U','total used free')
        stats,_=self.store.ring_metrics(lambda:U(100000,100000-managed,managed))
        self.assertEqual(stats['ring_bytes'],managed)
        self.assertEqual(stats['ring_percent'],50)
