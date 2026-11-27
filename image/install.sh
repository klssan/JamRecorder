#!/bin/bash
# Runs inside the mounted armhf image, not on the host.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -o Acquire::Retries=3
apt-get install -y --no-install-recommends -o Acquire::Retries=3 python3 libasound2 alsa-utils samba samba-common-bin avahi-daemon libnss-mdns sudo cloud-guest-utils e2fsprogs initramfs-tools ntfs-3g exfatprogs
getent group jamrecorder >/dev/null || groupadd --system jamrecorder
id jamrecorder >/dev/null 2>&1 || useradd --system --gid jamrecorder --groups audio --home-dir /nonexistent --shell /usr/sbin/nologin jamrecorder
usermod -aG audio jamrecorder
install -d /srv/jam /opt/jamrecorder /etc/systemd/system/smbd.service.d /etc/systemd/system.conf.d /etc/systemd/journald.conf.d /etc/tmpfiles.d
for f in /opt/jamrecorder/system/*.service; do install -m 0644 "$f" /etc/systemd/system/; done
install -m 0755 /opt/jamrecorder/system/jam-data /usr/local/sbin/jam-data
install -m 0755 /opt/jamrecorder/system/jam-samba-password /usr/local/sbin/jam-samba-password
install -m 0644 /opt/jamrecorder/system/smb.conf /etc/samba/smb.conf
printf 'jamrecorder ALL=(root) NOPASSWD: /usr/local/sbin/jam-samba-password ""\n' > /etc/sudoers.d/jamrecorder
chmod 0440 /etc/sudoers.d/jamrecorder
visudo -cf /etc/sudoers.d/jamrecorder
cat > /etc/systemd/system/smbd.service.d/jam.conf <<'CONF'
[Unit]
Requires=jam-data.service
After=jam-data.service
[Service]
Nice=5
CPUWeight=25
IOWeight=25
TasksMax=48
CONF
cat > /etc/systemd/journald.conf.d/jam.conf <<'CONF'
[Journal]
Storage=volatile
RuntimeMaxUse=24M
RateLimitIntervalSec=30s
RateLimitBurst=1000
CONF
cat > /etc/systemd/system.conf.d/jam.conf <<'CONF'
[Manager]
RuntimeWatchdogSec=15s
CONF
printf 'jamrecorder\n' > /etc/hostname
sed -i '/^127\.0\.1\.1[[:space:]]/d' /etc/hosts
printf '127.0.1.1 jamrecorder\n' >> /etc/hosts
# Remove first-boot prompts and unnecessary services. Keep DHCP, mDNS and time sync.
for service in userconfig.service ssh.service ssh.socket nmbd.service winbind.service apt-daily.timer apt-daily-upgrade.timer man-db.timer dphys-swapfile.service rpi-zram-swap.service NetworkManager-wait-online.service systemd-networkd-wait-online.service hciuart.service bluetooth.service triggerhappy.service serial-getty@ttyAMA0.service; do
    systemctl disable "$service" 2>/dev/null || true
    systemctl mask "$service" 2>/dev/null || true
done
# Never activate a known OS password or SSH; first browser visit claims the local app account.
if id pi >/dev/null 2>&1; then passwd -l pi; fi
systemctl enable jam-data.service jam-recorder.service jam-web.service jam-led.service smbd.service avahi-daemon.service
systemctl enable NetworkManager.service || systemctl enable systemd-networkd.service
systemctl enable systemd-timesyncd.service || true
install -m 0644 /opt/jamrecorder/image/jamroot /etc/initramfs-tools/scripts/jamroot
for mod in overlay ext4; do grep -qx "$mod" /etc/initramfs-tools/modules || echo "$mod" >> /etc/initramfs-tools/modules; done
# Pi 2 needs the ARMv7 kernel and matching initramfs, not the host kernel reported by QEMU.
k=$(find /lib/modules -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | grep -E '(-rpi-v7|v7\+)$' | sort -V | tail -1)
[[ -n "$k" && -f /boot/firmware/kernel7.img ]] || { echo 'No Pi 2 ARMv7 kernel found'; exit 1; }
mkinitramfs -o /boot/firmware/jam-initramfs "$k"
# Confirm required boot script made it into initramfs.
lsinitramfs /boot/firmware/jam-initramfs | grep -E '(^|/)scripts/jamroot$' > /dev/null
# Reset volatile identity; no duplicated SSH keys or first boot prompts.
truncate -s 0 /etc/machine-id
rm -f /etc/ssh/ssh_host_* /boot/firmware/userconf /boot/firmware/userconf.txt /boot/firmware/ssh /boot/firmware/ssh.txt
apt-get clean
rm -rf /var/lib/apt/lists/*
python3 -m compileall -q /opt/jamrecorder/jam
