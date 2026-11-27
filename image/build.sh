#!/bin/bash
# Build on an amd64 Linux GitHub Actions runner with sudo, loop devices and binfmt.
set -euo pipefail
cd "$(dirname "$0")/.."
PROJECT=$PWD
BASE_URL=${BASE_URL:-https://downloads.raspberrypi.com/raspios_oldstable_lite_armhf/images/raspios_oldstable_lite_armhf-2026-10-06/2026-10-06-raspios-bookworm-armhf-lite.img.xz}
BASE_SHA256=${BASE_SHA256:-6332f7a232acd7d05f9499273e9a28783bbf1d23e3b1053784167793159044dd}
[[ $BASE_URL == https://downloads.raspberrypi.com/* && $BASE_SHA256 =~ ^[0-9a-f]{64}$ ]] || { echo 'Invalid base image'; exit 1; }
[[ $EUID -eq 0 ]] || { echo 'Run with sudo on the builder'; exit 1; }
WORK=$(mktemp -d); MNT=$WORK/root; LOOP=''; mkdir -p "$MNT" "$PROJECT/dist"
cleanup(){
    for p in dev/pts dev proc sys boot/firmware ''; do if mountpoint -q "$MNT/$p"; then umount -R "$MNT/$p" || true; fi; done
    if [[ -n $LOOP ]]; then losetup -d "$LOOP" || true; fi
    # Never recursively remove a tree if any host bind mount is still present.
    if findmnt -rn -o TARGET | grep -E "^${MNT}(/|$)" >/dev/null; then
        echo "Mounts remain under $MNT; leaving work tree for safe cleanup" >&2
    else
        rm -rf "$WORK"
    fi
}
trap cleanup EXIT
curl -fL --retry 4 --retry-all-errors --connect-timeout 20 "$BASE_URL" -o "$WORK/base.img.xz"
printf '%s  %s\n' "$BASE_SHA256" "$WORK/base.img.xz" | sha256sum -c -
xz -d "$WORK/base.img.xz"
IMG=$WORK/base.img
# Preserve both original partitions. Increase root by 1536 MiB and append 512+ MiB data partition.
read -r START SIZE SECTOR < <(sfdisk --json "$IMG" | python3 -c 'import json,sys;p=json.load(sys.stdin)["partitiontable"];assert p["label"]=="dos" and len(p["partitions"])==2;print(p["partitions"][1]["start"],p["partitions"][1]["size"],p["sectorsize"])')
[[ $SECTOR == 512 ]]
END=$((START+SIZE+1536*2048-1)); DATA_START=$(( (END+2048)/2048*2048 )); TOTAL=$((DATA_START+512*2048))
truncate -s "$((TOTAL*512))" "$IMG"
parted -s "$IMG" unit s resizepart 2 "${END}s"
parted -s "$IMG" unit s mkpart primary ext4 "${DATA_START}s" 100%
LOOP=$(losetup --find --show --partscan "$IMG")
udevadm settle || true
for _ in $(seq 1 50); do [[ -b ${LOOP}p3 ]] && break; sleep .1; done
[[ -b ${LOOP}p1 && -b ${LOOP}p2 && -b ${LOOP}p3 ]]
rc=0; e2fsck -pf "${LOOP}p2" || rc=$?; [[ $rc -le 1 ]]
resize2fs "${LOOP}p2"
mkfs.ext4 -F -L JAMDATA -m 0 "${LOOP}p3"
mount "${LOOP}p2" "$MNT"
mkdir -p "$MNT/boot/firmware"
mount "${LOOP}p1" "$MNT/boot/firmware"
for d in dev proc sys; do mount --rbind "/$d" "$MNT/$d"; mount --make-rslave "$MNT/$d"; done
# Chroot needs working DNS; restore the original resolver afterwards.
cp -a "$MNT/etc/resolv.conf" "$WORK/resolv.conf"; rm -f "$MNT/etc/resolv.conf"; cp -L /etc/resolv.conf "$MNT/etc/resolv.conf"
install -m 0755 /usr/bin/qemu-arm-static "$MNT/usr/bin/qemu-arm-static"
mkdir -p "$MNT/opt/jamrecorder"
cp -a "$PROJECT/jam" "$PROJECT/system" "$PROJECT/image" "$MNT/opt/jamrecorder/"
# Prevent package post-install scripts starting services on the build host.
printf '#!/bin/sh\nexit 101\n' > "$MNT/usr/sbin/policy-rc.d"; chmod 755 "$MNT/usr/sbin/policy-rc.d"
chroot "$MNT" /bin/bash /opt/jamrecorder/image/install.sh
rm -f "$MNT/usr/sbin/policy-rc.d" "$MNT/usr/bin/qemu-arm-static" "$MNT/etc/resolv.conf"; cp -a "$WORK/resolv.conf" "$MNT/etc/resolv.conf"
# Remove stock automatic root resize/init; the only partition that grows is JAMDATA.
python3 - "$MNT" <<'PY'
import sys,re
from pathlib import Path
r=Path(sys.argv[1]); boot=r/'boot/firmware'; cmd=boot/'cmdline.txt'
args=[a for a in cmd.read_text().split() if not a.startswith(('init=','boot=','rootflags=')) and a not in ('rw','ro','quiet','splash')]
assert any(a.startswith('root=') for a in args)
cmd.write_text(' '.join(args+['ro','boot=jamroot','quiet'])+'\n')
config=boot/'config.txt'; t=config.read_text(); t=re.sub(r'^\s*initramfs\s+.*$','',t,flags=re.M)
config.write_text(t+'\n[all]\narm_64bit=0\nkernel=kernel7.img\nauto_initramfs=0\ninitramfs jam-initramfs followkernel\ndtparam=audio=off\ngpu_mem=16\ndtparam=watchdog=on\n')
f=r/'etc/fstab'; lines=[]
for line in f.read_text().splitlines():
    p=line.split()
    if len(p)>=6 and not line.startswith('#'):
        if p[1]=='/': line='overlay / overlay defaults 0 0'
        elif p[1] in ('/boot','/boot/firmware'): p[3]='defaults,ro'; line=' '.join(p)
    lines.append(line)
f.write_text('\n'.join(lines)+'\n')
PY
# Verify installed content and boot configuration before exporting.
for f in "$MNT/boot/firmware/jam-initramfs" "$MNT/boot/firmware/kernel7.img" "$MNT/etc/systemd/system/jam-recorder.service" "$MNT/opt/jamrecorder/jam/index.html"; do [[ -s $f ]]; done
sync
for p in dev/pts dev proc sys boot/firmware ''; do if mountpoint -q "$MNT/$p"; then umount -R "$MNT/$p"; fi; done
losetup -d "$LOOP"; LOOP=''
# GitHub release assets use a flashable xz-compressed disk image.
VERSION=$(sed -n "s/^__version__='\(.*\)'/\1/p" "$PROJECT/jam/__init__.py")
OUT="$PROJECT/dist/jamrecorder-${VERSION}-pi2-armhf.img.xz"
xz -T0 -3 -c "$IMG" > "$OUT"
(cd "$PROJECT/dist" && sha256sum "$(basename "$OUT")" > SHA256SUMS)
chmod a+r "$OUT" "$PROJECT/dist/SHA256SUMS"
ls -lh "$PROJECT/dist"
