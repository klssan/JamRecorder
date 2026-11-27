import errno, tempfile, unittest, threading, time
from unittest.mock import patch
from pathlib import Path
from jam.storage import candidates, mount_options, SUPPORTED
from jam.core import Store, SegmentWriter, DEFAULT, syncdir
from jam.daemon import Maintenance

class StorageTests(unittest.TestCase):
    def row(self,name,fs='ext4',**kw):
        return dict(name=name,fstype=fs,ro=False,type='part',mountpoints=[None])|kw
    def test_select_only_usb_supported_rw_unmounted(self):
        rows=[self.row('/dev/mmcblk0p3'),self.row('/dev/sda1','vfat'),self.row('/dev/sdb1','crypto_LUKS'),self.row('/dev/sdc1','exfat',ro=True),self.row('/dev/sdd1','ntfs',mountpoints=['/mnt/existing'])]
        self.assertEqual([r['name'] for r in candidates(rows,lambda n:n.startswith('/dev/sd'))],['/dev/sda1'])
    def test_label_disambiguates_but_no_arbitrary_choice(self):
        a=self.row('/dev/sda1','ntfs'); b=self.row('/dev/sdb1','exfat',label='JAMREC'); usb=lambda n:True
        self.assertEqual(candidates([a,b],usb),[b]);self.assertEqual(len(candidates([a,b|{'label':None}],usb)),2)
    def test_all_mount_options_no_format(self):
        for fs in SUPPORTED:
            driver,options=mount_options(fs,100,101)
            self.assertIn('noexec',options); self.assertIn('nodev',options)
            if fs in ('ntfs','ntfs3','exfat','vfat'): self.assertIn('uid=100',options)
            if fs in ('ntfs','ntfs3'): self.assertEqual(driver,'ntfs-3g')
        with self.assertRaises(ValueError): mount_options('crypto_LUKS',1,1)
    def test_syncdir_does_not_ignore_io_error(self):
        with tempfile.TemporaryDirectory() as td, patch('jam.core.os.fsync',side_effect=OSError(errno.EIO,'disk error')):
            with self.assertRaises(OSError): syncdir(td)
    def test_checkpoint_state_and_no_inline_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            store=Store(Path(td)/'recordings');w=SegmentWriter(store,100,4,DEFAULT|{'seconds':1},cleanup_on_open=False)
            with patch.object(store,'cleanup',side_effect=AssertionError('inline cleanup')):
                self.assertIsNone(w.durable_mono);w.write(bytes(12*25));self.assertEqual(w.durable_frames,25);self.assertIsNotNone(w.durable_mono);w.write(bytes(12*100));w.close()
            self.assertEqual([m['frames'] for m in reversed(store.sessions())],[100,25])
    def test_maintenance_runs_off_caller_thread(self):
        class MockStore:
            calls=[]
            def cleanup(self,cfg): self.calls.append(threading.get_ident())
        store=MockStore();m=Maintenance(store,DEFAULT)
        try:
            self.assertTrue(m.done.wait(1));self.assertNotEqual(store.calls[0],threading.get_ident());self.assertIsNone(m.error)
        finally:m.close()
