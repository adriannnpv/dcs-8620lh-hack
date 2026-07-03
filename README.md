# D-Link DCS-8620LH — Local RTSP Without the App

Getting a **D-Link DCS-8620LH** IP camera (manufactured by Aoni, rebranded by
D-Link) to stream RTSP on your LAN **without** the mydlink app or cloud, using
serial-console root access and a few binary patches.

## Background — why this was needed

This camera shipped with **broken firmware** (V1.02.05, Nov 11 2022):

- **The mydlink app setup never completed.** The camera could not be registered
  through the app, so it was never told its own IP or WiFi credentials. Many
  fields in its config were left empty/default as a result, which is the root
  cause of several bugs below (e.g. the camera advertising `127.0.0.1` in its
  RTSP URLs).
- **The RTSP credentials did not work.** Even with the correct username and
  password, RTSP Digest Authentication *always* failed — no standard client
  (VLC, ffplay) could connect. This turned out to be a nonce-handling bug in the
  camera's RTSP server, not a wrong password.

Because the normal app flow was a dead end, the only way to get video off the
camera was to get root over the serial console and fix the firmware directly.
This repo documents that process end to end.

> ⚠️ **For your own hardware only.** This is documentation of reverse-engineering
> a device the author physically owns, for interoperability/local use. Personal
> device identifiers (MAC, serial number) have been redacted. Your camera's
> values — including the RTSP password derived below — will differ. No D-Link or
> Aoni proprietary firmware is redistributed here.

## Table of Contents

- [Hardware Overview](#hardware-overview)
- [What's in This Repo](#whats-in-this-repo)
- [Getting Serial Access](#getting-serial-access)
- [Preventing Reboot Loops](#preventing-reboot-loops)
- [Connecting to WiFi](#connecting-to-wifi)
- [RTSP Streaming](#rtsp-streaming)
  - [Authentication Bug & Binary Patch](#authentication-bug--binary-patch)
  - [Content-Base Bug & Binary Patch](#content-base-bug--binary-patch)
  - [Content-Length Bug & Binary Patch](#content-length-bug--binary-patch)
- [Complete boot.sh](#complete-bootsh)
- [Quick Start](#quick-start)
- [Technical Details](#technical-details)

---

## Hardware Overview

| Property | Value |
|----------|-------|
| Model | D-Link DCS-8620LH |
| Manufacturer | Aoni (rebranded by D-Link) |
| SoC | MIPS32 Little-Endian |
| WiFi Chipset | Realtek RTL88x2CU (USB) |
| Firmware Version | V1.02.05 (Nov 11 2022) |
| Resolution | 2560x1440 (2K) |
| Video Codec | H.264 High profile |
| Audio Codec | AAC-LC, 16kHz mono |
| MAC Address | `xx:xx:xx:xx:xx:xx` (redacted) |
| Serial Number | `<redacted>` |
| Default Account | admin / admin |
| RTSP Port | 554 |
| Telnet Port | 23 |

## What's in This Repo

```
dcs-8620lh-hack/
  README.md         # This guide
  rtsp_proxy.py     # Optional proxy that fixes broken RTSP headers on the fly
  aomi_ipc.log      # Redacted boot log from the camera, for reference
```

The camera's firmware is divided into several MTD flash partitions. The relevant
paths on the device:

| Path | Description |
|------|-------------|
| `/mnt/mtd/aoni_ipc` | Main camera binary (MIPS32 LE ELF, ~1MB). Handles RTSP, ONVIF, motion detection, everything. |
| `/mnt/mtd/boot.sh` | Boot script executed on startup. We modify this for WiFi and patches. |
| `/mnt/mtd/aoni_ipc.sh` | Service manager for aoni_ipc (start/stop/restart). |
| `/mnt/conf/SystemConfig.ini` | Main configuration file (INI format). |
| `/mydlink/mydlink/mydlink_watchdog.sh` | mydlink cloud watchdog — **must be disabled** or camera reboots. |
| `/usr/bin/wpa_supplicant` | WPA supplicant binary (NOT at `/mnt/mtd/` as boot.sh expects). |
| `/mnt/mtd/hosts` | Custom hosts file copied to `/var/conf/`. |
| `/mnt/mtd/lib/` | Shared libraries for aoni_ipc. |

### Configuration: SystemConfig.ini

Key settings in `/mnt/conf/SystemConfig.ini`:

```ini
[System]
DevAccount = admin
DevPassWord = admin           # Device password
Mac = xx:xx:xx:xx:xx:xx       # (redacted)
SN = <redacted>

[Net]
Dhcp = on
WIFI_SECURITY_TYPE = -1       # WiFi not configured (never set up via app)

[Onvif]
OnvifRTSPEnable = 1
OnvifRTSPSizePort_0 = 554

[Mydlink]
pin_code = <base64>           # Base64-encoded PIN, used as the RTSP password
register_st = 0               # Not registered with mydlink cloud
```

> The RTSP password is the base64-**decoded** value of `pin_code` (a 6-digit
> number, e.g. `echo NTU1NTU1 | base64 -d` → `555555`). **Your camera's PIN will
> be different** — decode your own `pin_code` to get your password.

## Getting Serial Access

Connect to the camera's serial UART (115200 baud). On boot, `boot.sh` gives a
2-second window:

```
=======================Press q -> Entry ?
```

Press `q` within 2 seconds to drop into a root shell instead of starting the
daemon.

## Preventing Reboot Loops

**Problem**: The `mydlink_watchdog.sh` script causes the camera to reboot in a
loop, printing "TZ WILL CHANGE!!" because the camera was never registered with
the mydlink cloud.

**Fix**: Add `exit` on line 2 of the watchdog script:

```bash
# On the camera:
vi /mydlink/mydlink/mydlink_watchdog.sh
```

Add `exit` after `#!/bin/sh`:

```bash
#!/bin/sh
exit
# ... rest of script never runs
```

## Connecting to WiFi

The camera's WiFi was never configured through the app, so `WIFI_SSID` and
`WIFI_PWD` are empty in `SystemConfig.ini`. We set up WiFi manually.

### Key discoveries:
- `wpa_supplicant` is at `/usr/bin/wpa_supplicant`, NOT `/mnt/mtd/` where boot.sh expects it
- The `-Dnl80211` driver flag does **not** work — use plain `wpa_supplicant` without `-D`
- DHCP does not work (no DHCP client responds) — must use static IP
- WiFi interface is `wlan0` (Realtek RTL88x2CU USB adapter)

### Manual WiFi Setup

```bash
# Create WPA configuration
cat > /tmp/wpa.conf << 'EOF'
ctrl_interface=/var/run/wpa_supplicant
network={
    ssid="YOUR_SSID"
    psk="YOUR_PASSWORD"
}
EOF

# Start WPA supplicant
wpa_supplicant -B -i wlan0 -c /tmp/wpa.conf

# Wait for association
sleep 5

# Set static IP (DHCP doesn't work)
ifconfig wlan0 10.0.0.200 netmask 255.255.255.0
route add default gw 10.0.0.1
```

## RTSP Streaming

The camera runs an RTSP server on port 554 via the `aoni_ipc` binary. Available
streams:

| URL | Description |
|-----|-------------|
| `rtsp://<ip>/live/profile.0` | Main stream (2560x1440) |
| `rtsp://<ip>/live/profile.1` | Sub stream (2560x1440, 20fps) |

**Three bugs** prevent standard RTSP clients (VLC, ffplay) from connecting.

### Authentication Bug & Binary Patch

**Problem**: RTSP Digest Authentication always fails, even with the correct
credentials. This is the "RTSP credentials don't work" symptom — it's a server
bug, not a wrong password.

**Root cause**: The RTSP server regenerates the nonce from a monotonic counter on
every request. When the client receives a `401 Unauthorized` with nonce N, it
computes the correct digest. But by the time the client sends the authenticated
request, the server validates against nonce N+1 (which has incremented), so the
digest never matches.

The server has a localhost bypass: connections from `127.0.0.1` skip auth
entirely (log shows "From IP 127.0.0.1, pass !!"). But external clients always
fail.

**Fix**: Binary patch the auth validation function to always return success
(return 0).

```
File:   /mnt/mtd/aoni_ipc
Offset: 700192 (0xAAF20)
Virtual address: 0x4AAF20

Original bytes (function prologue):
  f8 fd bd 27  04 02 bf af
  (addiu $sp, $sp, -0x208; sw $ra, 0x204($sp))

Patched bytes (return 0 immediately):
  08 00 e0 03  00 00 02 24
  (jr $ra; addiu $v0, $zero, 0)
```

**Applying the patch on camera**:

```bash
# Stop the running process first (otherwise "Text file busy")
killall aoni_ipc

# Apply patch using printf + dd
printf '\x08\x00\xe0\x03\x00\x00\x02\x24' | dd of=/mnt/mtd/aoni_ipc bs=1 seek=700192 count=8 conv=notrunc

# Verify with base64 (xxd/od not available on camera)
dd if=/mnt/mtd/aoni_ipc bs=1 skip=700192 count=8 2>/dev/null | base64
# Expected output: CADgAwAAAiQ=
# Decodes to: 08 00 e0 03 00 00 02 24
```

### Content-Base Bug & Binary Patch

**Problem**: The camera was never configured via the app, so it doesn't know its
own IP. DESCRIBE responses contain `Content-Base: rtsp://127.0.0.1/...` which
causes clients to send SETUP requests to localhost.

**Fix**: Patch the hardcoded URL strings in the binary.

```
File:   /mnt/mtd/aoni_ipc

Offset 1012288 (0xF7240):
  Original: rtsp://127.0.0.1/live/profile.0/
  Patched:  rtsp://10.0.0.200/live/profile.0/

Offset 1012324 (0xF7264):
  Original: rtsp://127.0.0.1/live/profile.1/
  Patched:  rtsp://10.0.0.200/live/profile.1/
```

**Note**: Both strings must be the same length as the original. `10.0.0.200`
(10 chars) replaces `127.0.0.1` (9 chars) by consuming the `/` separator, so the
URL becomes `rtsp://10.0.0.200live/profile.X/` — which still works because the
Content-Base is used for relative URL resolution. If your camera IP is a
different length, pad with appropriate characters or adjust accordingly.

**Applying the patch**:

```bash
killall aoni_ipc

# Patch profile.0 URL
echo -n 'rtsp://10.0.0.200/live/profile.0/' | dd of=/mnt/mtd/aoni_ipc bs=1 seek=1012288 conv=notrunc

# Patch profile.1 URL
echo -n 'rtsp://10.0.0.200/live/profile.1/' | dd of=/mnt/mtd/aoni_ipc bs=1 seek=1012324 conv=notrunc
```

### Content-Length Bug & Binary Patch

**Problem**: The DESCRIBE response contains an empty `Content-Length:` header (no
value). The actual bytes sent are `Content-Length: \r\n\r\n` followed by a valid
SDP body. This causes VLC and ffmpeg to ignore the SDP body, resulting in
"459 Aggregate Option Not Allowed" errors because clients never learn about the
video/audio tracks.

**Root cause**: Inside `RtspGenerateSDP` (at vaddr `0x4a9d10`), the code does:

```c
sprintf(buf, format_string, strlen(sdp_body));   // format_string is at vaddr 0x4FAE98
AddResponseHeader(response, "Content-Length", buf);
```

The format string at offset 1027736 (vaddr `0x4FAE98`) is **empty** (all null
bytes) instead of `"%d"`. So `sprintf` produces an empty string, and the
Content-Length header gets an empty value. The backchannel and alexa DESCRIBE
handlers use complete response templates with `Content-Length: %d` baked in and
work fine — only the main `/live/profile.X` handler has this bug.

**Fix**: Write `%d` at offset 1027736 in the binary.

```
File:   /mnt/mtd/aoni_ipc
Offset: 1027736 (0xFAE98)
Virtual address: 0x4FAE98

Original bytes: 00 00 (empty string "")
Patched bytes:  25 64 (format string "%d")
```

**Applying the patch on camera**:

```bash
killall aoni_ipc
echo -n '%d' | dd of=/mnt/mtd/aoni_ipc bs=1 seek=1027736 count=2 conv=notrunc

# Verify
dd if=/mnt/mtd/aoni_ipc bs=1 skip=1027736 count=2 2>/dev/null | base64
# Expected: JWQ= (which decodes to "%d")
```

With this patch, the camera sends a proper `Content-Length: 638` (or similar)
header, and VLC/ffplay connect directly without needing a proxy.

**Fallback — RTSP Proxy**: If you prefer not to patch the binary, an RTSP proxy
(`rtsp_proxy.py`) is also included that fixes the Content-Length header on the
fly. Run it on your PC and connect through `rtsp://localhost:8554/live/profile.1`.

## Complete boot.sh

Modified `/mnt/mtd/boot.sh` with WiFi auto-connect and all fixes:

```bash
export LD_LIBRARY_PATH=/mnt/mtd/lib:$LD_LIBRARY_PATH
export PATH=$PATH:/mnt/mtd/

amixer cset numid=8 55
amixer cset numid=11 50

rm -rf /mydlink/cert
ln -s  /mnt/conf/cert /mydlink/cert

rm -rf /mydlink/config
ln -s  /mnt/conf/config /mydlink/config

cp /mnt/mtd/hosts /var/conf/

if [ -f "/mnt/mtd/userdata.bin" ];then
    rm /mnt/mtd/userdata.bin
    sync
fi

if [ -f "/mnt/mtd/bluetoothd" ];then
    BLE_MD5=`md5sum /usr/sbin/bluetoothd | cut -d " " -f 1`
    if [ $BLE_MD5 == "7f52fa63eeb7e124c38557c77069aa43" ];then
        rm /mnt/mtd/bluetoothd
    else
        mv /mnt/mtd/bluetoothd /usr/sbin/bluetoothd
    fi
    sync
fi

# Fix UDP flood DoS
echo 0 > /proc/net/rtl88x2cu/wlan0/rx_ampdu
echo 1 1 > /proc/net/rtl88x2cu/wlan0/rx_ampdu

# --- WiFi Auto-Connect ---
# wpa_supplicant is at /usr/bin/, not /mnt/mtd/ as expected
ln -sf /usr/bin/wpa_supplicant /mnt/mtd/wpa_supplicant

cat > /tmp/wpa.conf << 'WPAEOF'
ctrl_interface=/var/run/wpa_supplicant
network={
    ssid="YOUR_SSID"
    psk="YOUR_PASSWORD"
}
WPAEOF

wpa_supplicant -B -i wlan0 -c /tmp/wpa.conf
sleep 5
ifconfig wlan0 10.0.0.200 netmask 255.255.255.0
route add default gw 10.0.0.1
# --- End WiFi ---

socket_system_server &

echo "If you want to run app by yourself, please input q "
read -t 2 -p "=======================Press q -> Entry ?" exit_cmd
if [ "$exit_cmd" == "q" ] ; then
exit
fi

daemon &
date -s "2000-1-1 00:00:00"
```

## Quick Start

### One-time setup on camera (via serial console):

```bash
# 1. Disable mydlink watchdog (prevents reboot loop)
sed -i '2i exit' /mydlink/mydlink/mydlink_watchdog.sh

# 2. Apply all binary patches (auth bypass + Content-Base + Content-Length)
killall aoni_ipc

# Auth bypass (offset 700192)
printf '\x08\x00\xe0\x03\x00\x00\x02\x24' | dd of=/mnt/mtd/aoni_ipc bs=1 seek=700192 count=8 conv=notrunc

# Content-Base URLs (change 10.0.0.200 to your camera's IP)
echo -n 'rtsp://10.0.0.200/live/profile.0/' | dd of=/mnt/mtd/aoni_ipc bs=1 seek=1012288 conv=notrunc
echo -n 'rtsp://10.0.0.200/live/profile.1/' | dd of=/mnt/mtd/aoni_ipc bs=1 seek=1012324 conv=notrunc

# Content-Length fix (offset 1027736)
echo -n '%d' | dd of=/mnt/mtd/aoni_ipc bs=1 seek=1027736 count=2 conv=notrunc

# 3. Update boot.sh with WiFi settings (edit YOUR_SSID and YOUR_PASSWORD)
vi /mnt/mtd/boot.sh

# 4. Reboot
reboot
```

### Connect directly (no proxy needed!):

```bash
# With ffplay
ffplay -rtsp_transport tcp rtsp://10.0.0.200/live/profile.1

# With VLC: Media -> Open Network Stream -> rtsp://10.0.0.200/live/profile.1
# (Set VLC to use TCP: Tools -> Preferences -> All -> Input/Codecs -> Demuxers -> RTP/RTSP -> RTP over RTSP (TCP))
```

### To record video:

```bash
ffmpeg -rtsp_transport tcp -i rtsp://10.0.0.200/live/profile.1 -c copy output.mp4
```

## Technical Details

### RTSP Digest Authentication (how it should work)

The camera uses standard HTTP Digest Auth for RTSP with realm `RtpRtspServer`:

```
HA1 = MD5(username:RtpRtspServer:password)     # admin:RtpRtspServer:<your PIN>
HA2 = MD5(method:uri)                           # DESCRIBE:rtsp://10.0.0.200/live/profile.1
response = MD5(HA1:nonce:HA2)
```

The password is the base64-decoded value of `pin_code` in SystemConfig.ini.

### Binary Patch Details (MIPS32 LE)

The auth bypass patch replaces the function prologue with a return-0:

```asm
# Original (function entry):
addiu   $sp, $sp, -0x208    # f8 fd bd 27 - allocate stack frame
sw      $ra, 0x204($sp)     # 04 02 bf af - save return address

# Patched (return 0 immediately):
jr      $ra                  # 08 00 e0 03 - jump to return address
addiu   $v0, $zero, 0       # 00 00 02 24 - set return value to 0 (delay slot)
```

The function `ValidateAuthorizationHeader` at vaddr `0x4AAF20` is called from both
the DESCRIBE handler (at `0x4AB68C`) and the SETUP handler (at `0x4AB9E0`).
Patching the function entry point bypasses auth for all RTSP methods.

### Camera Network Services

| Port | Service |
|------|---------|
| 23 | Telnet (root shell) |
| 554 | RTSP server |
| 6000 | Unknown (aoni_ipc) |
| 7000 | Unknown (aoni_ipc) |

### SDP Response (from DESCRIBE)

```
v=0
o=- 946685156422 1 IN IP4 0.0.0.0
s=Session streamed by D-Link
i=live/profile.1
t=0 0
a=type:broadcast
a=control:*
c=IN IP4 0.0.0.0
a=tool: RtpRtspServer
a=range:npt=now-
m=video 0 RTP/AVP 96
c=IN IP4 0.0.0.0
b=AS:1024
a=rtpmap:96 H264/90000
a=fmtp:96 packetization-mode=1;profile-level-id=4d0028;sprop-parameter-sets=Z2QAMqzSAKAC1puAgICgAAB9AAATiACA,aOqPLA==
a=control:video
a=recvonly
m=audio 0 RTP/AVP 97
c=IN IP4 0.0.0.0
b=AS:128
a=rtpmap:97 MPEG4-GENERIC/16000/1
a=fmtp:97 streamtype=5;profile-level-id=1;mode=AAC-hbr;sizelength=13;indexlength=3;indexdeltalength=3;config=1408
a=control:audio
a=recvonly
```

### Tools NOT Available on Camera

The camera's busybox is minimal. These common tools are **missing**:

- `xxd`, `od` (use `base64` for binary verification)
- `socat`, `nc`/`netcat`
- `gcc`, any compiler
- `iptables` (binary listed but not actually present)
- `tcpdump`
- DHCP client (dhclient/udhcpc not responding)

### Known Quirks

- **Date resets to 2000-01-01** on every boot (`date -s "2000-1-1 00:00:00"` in boot.sh). NTP is configured but server `ntp1.dlink.com` may not be reachable.
- **Camera never configured via app**: Many fields in SystemConfig.ini are empty/default. The camera doesn't know its own IP, leading to `127.0.0.1` in RTSP URLs.
- **`Text file busy`** error when patching: Must `killall aoni_ipc` before writing to the binary since it's the running executable.
- **ONVIF** is enabled (`OnvifRTSPEnable = 1`) but wasn't tested.
- Binary patches to `/mnt/mtd/aoni_ipc` are **persistent** across reboots (MTD is writable flash).

## Disclaimer

This is educational documentation of interoperability work on hardware the author
owns. It redistributes **no** D-Link or Aoni firmware, binaries, or proprietary
code — only original notes, a boot log, and an independently written proxy
script. Use on your own devices, at your own risk. Names and trademarks belong to
their respective owners.

## License

Documentation and `rtsp_proxy.py` are released under the [MIT License](LICENSE).
