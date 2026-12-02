#!/usr/bin/env bash
# Set up a fresh Raspberry Pi OS Lite card for tinyscope. Run once on the Pi, over ssh:
#
#     sudo bash pi-setup.sh
#
# Safe to run again: each step checks what is already done. See docs/pi-setup.md for the
# steps before this one (flashing the card, saving the old card's files) and what each
# step below is for.
set -euo pipefail

REPO_URL=https://github.com/TorKip/tinyscope.git

[[ $EUID -eq 0 ]] || { echo "run with sudo: sudo bash $0" >&2; exit 1; }
USER_NAME=${SUDO_USER:?run with sudo from your own user, not as root}
HOME_DIR=$(getent passwd "$USER_NAME" | cut -d: -f6)
as_user() { sudo -u "$USER_NAME" -H "$@"; }
step() { printf '\n== %s\n' "$*"; }

# apt-get only installs a package that exists in this release; names differ between releases.
has_pkg() { apt-cache policy "$1" 2>/dev/null | grep -q 'Candidate: [0-9]'; }
first_pkg() { for p in "$@"; do has_pkg "$p" && { echo "$p"; return; }; done; }

step "1/8 What this is"
tr -d '\0' < /proc/device-tree/model; echo
. /etc/os-release; echo "$PRETTY_NAME, Python $(python3 -V | cut -d' ' -f2), user $USER_NAME"

step "2/8 Updates (takes a while on a Pi 3)"
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get -y full-upgrade

step "3/8 Packages"
camera=$(first_pkg rpicam-apps-lite libcamera-apps-lite)
gpio=$(first_pkg python3-rpi.gpio python3-rpi-lgpio)
[[ -n $camera && -n $gpio ]] || { echo "camera ($camera) or GPIO ($gpio) package not found" >&2; exit 1; }
DEBIAN_FRONTEND=noninteractive apt-get -y install git i2c-tools "$camera" "$gpio"
echo "camera tools: $camera, GPIO library: $gpio"

step "4/8 I²C on (the BMI160), user in the gpio/i2c/video groups"
raspi-config nonint do_i2c 0          # 0 = enable (raspi-config's convention)
usermod -aG gpio,i2c,video "$USER_NAME"

step "5/8 tinyscope repo in ~/tinyscope, state folder ~/.tinyscope"
if [[ -d $HOME_DIR/tinyscope/.git ]]; then
    as_user git -C "$HOME_DIR/tinyscope" pull --ff-only || echo "(pull failed; left as it is)"
else
    as_user git clone "$REPO_URL" "$HOME_DIR/tinyscope"
fi
as_user mkdir -p "$HOME_DIR/.tinyscope"
[[ -f $HOME_DIR/.tinyscope/jog.json ]] && echo "jog.json is there (restored position)" \
                                       || echo "no jog.json: home by eye with mountd.jog (h)"

step "6/8 INDI: indiserver, the camera driver (indi_pylibcamera) and the lens cap driver"
# indiserver comes from Debian's indi-bin. indi_pylibcamera is a pip package that must sit in a
# venv on top of apt's picamera2/numpy/astropy (pip must never replace those: its README).
VENV=$HOME_DIR/venv_indi_pylibcamera
if has_pkg indi-bin; then
    DEBIAN_FRONTEND=noninteractive apt-get -y install indi-bin python3-venv python3-pip \
        python3-picamera2 python3-lxml python3-astropy python3-numpy
    [[ -x $VENV/bin/python ]] || as_user python3 -m venv --system-site-packages "$VENV"
    as_user "$VENV/bin/pip" install -q --upgrade indi_pylibcamera
    "$VENV/bin/indi_pylibcamera_postinstall" >/dev/null || true   # lists it in local Ekos profiles
    as_user mkdir -p "$HOME_DIR/.indi_pylibcamera"
    for ini in "$VENV"/lib/python3*/site-packages/indi_pylibcamera/*.ini; do
        [[ -e $HOME_DIR/.indi_pylibcamera/$(basename "$ini") ]] || as_user cp "$ini" "$HOME_DIR/.indi_pylibcamera/"
    done
    cat > /usr/local/bin/indi_tinyscope_cap <<EOS
#!/bin/sh
# INDI driver for tinyscope's lens cap (mountd/python/mountd/indi_cap.py); made by pi-setup.sh
PYTHONPATH="$HOME_DIR/tinyscope/mountd/python" exec python3 -m mountd.indi_cap "\$@"
EOS
    cat > /usr/local/bin/tinyscope-indi <<EOS
#!/bin/sh
# The Pi's INDI server: camera + lens cap on port 7624. Ekos chains it with Remote: @tinyscope.local
. "$VENV/bin/activate"
exec indiserver -v indi_pylibcamera indi_tinyscope_cap
EOS
    chmod 755 /usr/local/bin/indi_tinyscope_cap /usr/local/bin/tinyscope-indi
else
    echo "indi-bin isn't packaged for this release: build INDI from source (docs/pi-setup.md, step 5)"
fi

step "7/8 Start on boot: tinyscope-mountd (the mount) and tinyscope-indi (camera + lens cap)"
# So the Pi can go straight into the garden: power on and Ekos finds both. mountd refuses to
# start until the mount is homed (mountd.jog), and exits 2 then; that is not retried. SIGINT is
# what makes mountd save its position (plain SIGTERM would skip it).
if [[ -x /usr/local/bin/tinyscope-indi ]]; then
    cat > /etc/systemd/system/tinyscope-indi.service <<EOS
[Unit]
Description=tinyscope INDI server: camera (indi_pylibcamera) + lens cap, port 7624
Wants=network-online.target
After=network-online.target

[Service]
User=$USER_NAME
ExecStart=/usr/local/bin/tinyscope-indi
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOS
    systemctl enable tinyscope-indi.service
fi
cat > /etc/systemd/system/tinyscope-mountd.service <<EOS
[Unit]
Description=tinyscope mount daemon: LX200 on port 4030 (home with mountd.jog first)
Wants=network-online.target
After=network-online.target

[Service]
User=$USER_NAME
WorkingDirectory=$HOME_DIR/tinyscope/mountd/python
ExecStart=/usr/bin/python3 -m mountd --gpio --host 0.0.0.0 -v
KillSignal=SIGINT
TimeoutStopSec=15
Restart=on-failure
RestartSec=5
RestartPreventExitStatus=2

[Install]
WantedBy=multi-user.target
EOS
systemctl daemon-reload
systemctl enable tinyscope-mountd.service
echo "enabled; they start at the next boot. Logs: journalctl -u tinyscope-mountd -f"

step "8/8 Checks"
fail=0
t=$(vcgencmd get_throttled | cut -d= -f2)
if [[ $t == 0x0 ]]; then echo "power: OK (never throttled since boot)"
else echo "power: $t  <- under-voltage seen since boot; check the 5 V feed and the resoldered joint"; fail=1; fi

if as_user python3 -c 'import RPi.GPIO' 2>/dev/null; then echo "RPi.GPIO: imports"
else echo "RPi.GPIO: does not import"; fail=1; fi

as_user bash -c "cd '$HOME_DIR/tinyscope/mountd/python' && python3 -m unittest -q" \
    && echo "mountd tests: pass" || { echo "mountd tests: FAIL"; fail=1; }

if [[ -e /dev/i2c-1 ]]; then
    echo "I²C bus 1 (expect 69 for the BMI160):"; i2cdetect -y 1
else
    echo "/dev/i2c-1 appears after the reboot"
fi

if command -v indiserver >/dev/null && [[ -x $VENV/bin/indi_pylibcamera ]]; then
    echo "INDI: indiserver $(dpkg-query -W -f='${Version}' indi-bin 2>/dev/null), indi_pylibcamera $("$VENV/bin/pip" show indi_pylibcamera 2>/dev/null | sed -n 's/^Version: //p')"
else echo "INDI: indiserver or indi_pylibcamera missing"; fail=1; fi

cam=$(command -v rpicam-hello || command -v libcamera-hello)
if systemctl is-active -q tinyscope-indi; then
    echo "cameras: tinyscope-indi holds the camera (stop it to test: sudo systemctl stop tinyscope-indi)"
else
    echo "cameras:"; "$cam" --list-cameras 2>&1 | grep -E 'imx|No cameras' || true
fi
for s in tinyscope-mountd tinyscope-indi; do
    printf '%s: %s\n' "$s" "$(systemctl is-active "$s" 2>/dev/null || true)"
done

echo
[[ $fail -eq 0 ]] && echo "Done. Reboot now: sudo reboot" || echo "Done, with problems above. Reboot, then run this again."
