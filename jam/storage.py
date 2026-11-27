"""Boot-time USB storage selection. Never repartition or format external media."""
import json, os, pwd, subprocess, time
from pathlib import Path
from .core import atomic_json

NATIVE = {'ext2','ext3','ext4','btrfs','xfs','f2fs'}
PORTABLE = {'vfat','exfat','ntfs','ntfs3'}
SUPPORTED = NATIVE | PORTABLE

def candidates(rows, usb):
    """Return supported USB block filesystems; explicit JAMREC label wins."""
    found = [r for r in rows if r.get('name') and usb(r['name']) and r.get('fstype') in SUPPORTED
             and not r.get('ro') and not any(r.get('mountpoints') or []) and r.get('type') in ('disk','part')]
    preferred = [r for r in found if r.get('label') == 'JAMREC']
    return preferred or found

def mount_options(fs, uid, gid):
    base = 'rw,noatime,nodev,nosuid,noexec'
    if fs in PORTABLE:
        return ('ntfs-3g' if fs in ('ntfs','ntfs3') else fs, base+f',uid={uid},gid={gid},fmask=0137,dmask=0027')
    if fs in NATIVE: return fs,base
    raise ValueError('unsupported filesystem')

def usb_device(name):
    if not name.startswith('/dev/'): return False
    p = Path('/sys/class/block')/Path(name).name
    return p.exists() and any(x.startswith('usb') for x in p.resolve().parts)

def cmd(*args, timeout=10):
    return subprocess.run(args,check=True,timeout=timeout,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)

def scan():
    data=json.loads(cmd('lsblk','-Jlp','-o','NAME,FSTYPE,TYPE,LABEL,RO,MOUNTPOINTS').stdout)
    return data['blockdevices']

def main():
    run=Path('/run/jamrecorder'); root=Path('/srv/jam/recordings'); mnt=Path('/mnt/jam-usb')
    user=pwd.getpwnam('jamrecorder'); status={'type':'SD','filesystem':'ext4','message':''}
    try:
        rows=scan(); found=candidates(rows,usb_device)
        # USB may enumerate a little later than the SD. Allow a bounded additional enumeration interval.
        if not found:
            time.sleep(1); rows=scan(); found=candidates(rows,usb_device)
        if len(found)>1: status['message']='Mehrere USB-Volumes gefunden; bitte nur eines anschliessen (oder eines JAMREC nennen). SD wird verwendet.'
        elif not found:
            if any(usb_device(r.get('name','')) for r in rows): status['message']='USB-Speicher nicht beschreibbar oder Dateisystem nicht unterstuetzt. SD wird verwendet.'
        else:
            r=found[0]; fs,options=mount_options(r['fstype'],user.pw_uid,user.pw_gid)
            mnt.mkdir(mode=0o755,exist_ok=True); mounted=False
            try:
                cmd('mount','-t',fs,'-o',options,r['name'],str(mnt)); mounted=True
                if not os.path.ismount(mnt): raise OSError('USB mount missing')
                target=mnt/'jamrecordings'
                if target.is_symlink(): raise OSError('Unsafe USB recording directory')
                target.mkdir(mode=0o750,exist_ok=True)
                if not target.is_dir(): raise OSError('Invalid USB recording directory')
                if r['fstype'] in NATIVE: os.chown(target,user.pw_uid,user.pw_gid); target.chmod(0o750)
                # Probe as service user, not root. O_EXCL/no symlink and fsync.
                cmd('runuser','-u','jamrecorder','--','python3','-c',
                    'import os,tempfile,sys; f,p=tempfile.mkstemp(prefix=".probe-",dir=sys.argv[1]); os.write(f,b"JAM"); os.fsync(f); os.close(f); os.unlink(p)',str(target))
                cmd('mount','--bind',str(target),str(root))
                status={'type':'USB','filesystem':r['fstype'],'device':r['name'],'label':r.get('label') or '', 'message':''}
            except (OSError,ValueError,subprocess.SubprocessError) as e:
                if os.path.ismount(root): raise RuntimeError('Unexpected USB bind; refusing unsafe fallback') from e
                if mounted: cmd('umount',str(mnt))
                status['message']='USB-Speicher konnte nicht sicher eingebunden werden. SD wird verwendet. '+str(e)[:200]
    except (OSError,ValueError,subprocess.SubprocessError) as e:
        if os.path.ismount(root): raise
        status['message']='USB-Erkennung fehlgeschlagen. SD wird verwendet. '+str(e)[:200]
    atomic_json(run/'storage.json',status,False)
    os.chmod(run/'storage.json',0o644)

if __name__=='__main__': main()
