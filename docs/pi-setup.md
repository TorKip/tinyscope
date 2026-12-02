# Setting up the Pi's SD card

From a blank card to a Pi that runs `mountd`, the jog tool and the camera. Written
2026-11-16, when the OctoPi/Bullseye card stopped booting after a power cut.

## 1. Flash the new card (on the Mac)

Raspberry Pi Imager → device *Raspberry Pi 3*, OS *Raspberry Pi OS (other) → Lite (64-bit)*.
In the customisation (*Edit settings*):

| Setting | Value | Why |
|---|---|---|
| Hostname | `tinyscope` | Ekos and ssh find it as `tinyscope.local` |
| User + password | your choice | |
| Wi-Fi | network, country NO | |
| Locale | Europe/Oslo, keyboard `no` | |
| SSH | on, public key from the Mac | no password logins |

Boot the Pi from it and wait a couple of minutes, then `ssh tinyscope.local` from the Mac.

## 2. Save files from the old card (optional, before flashing)

The boot partition (`config.txt`) shows up in Finder. The home folder is on the ext4 root
partition, which macOS can't read. **Reusing the same card:** image it before flashing, and
read the image later on Linux (`debugfs` reads an ext4 image without mounting it):

    diskutil list                                  # the card: FAT "boot" + "Linux", e.g. /dev/disk7
    diskutil unmountDisk /dev/disk7
    sudo dd if=/dev/rdisk7s1 of=boot.img bs=4m status=progress   # boot partition
    sudo dd if=/dev/rdisk7s2 of=root.img bs=4m status=progress   # ext4 root, ~10 min for 16 GB
    sudo chown $USER boot.img root.img

One image per partition, because `debugfs` reads a partition image directly
(`debugfs -R 'rdump /home/<user>/.tinyscope out/' root.img`, no root needed). Put them under
`~/bot-hobby` and the sandbox can copy the files out for you.

**On any Linux machine** (a Debian laptop, or the Pi running a second card): put the old
card in its reader. `lsblk` shows which device it is: `sda`/`sdb` in a USB reader, or
`mmcblk0p1`/`mmcblk0p2` in a built-in one. Use those names below:

    lsblk                                          # the old card is sda: sda1 boot, sda2 root
    sudo mkdir -p /mnt/old /mnt/oldboot
    sudo mount -o ro,noload /dev/sda2 /mnt/old     # read-only, doesn't replay the journal: writes nothing
    sudo mount -o ro /dev/sda1 /mnt/oldboot
    mkdir -p ~/old-card
    cp -a /mnt/old/home/pi/.tinyscope /mnt/oldboot/config.txt ~/old-card/
    ls -la /mnt/old/home/pi                        # frames, recordings: copy what isn't on the Mac yet
    sudo umount /mnt/old /mnt/oldboot

If the mount fails, run `sudo fsck -f /dev/sda2`, which writes repairs to the card, then mount again.
After that the old card can be wiped and kept as a spare.

`jog.json` is only worth restoring if the mount hasn't been moved by hand since, and its
`moving` flag is `false`. Otherwise home again by eye.

    cp ~/old-card/.tinyscope/jog.json ~/.tinyscope/   # after step 3, which makes the folder

## 3. Run the setup script

The script is the one file the Pi needs from the Mac: it clones the rest of the repo
(`mountd`, `tools/focus.py`) into `~/tinyscope` itself.

    scp tools/pi-setup.sh tinyscope.local:
    ssh tinyscope.local sudo bash pi-setup.sh
    ssh tinyscope.local sudo reboot

What it does:

1. Prints the board, OS and Python version.
2. Installs updates.
3. Installs git, `i2c-tools`, the camera tools (`rpicam-*`) and RPi.GPIO (whichever package
   provides it on this release).
4. Turns on I²C for the BMI160 and adds the user to the `gpio`, `i2c` and `video` groups.
5. Clones the repo to `~/tinyscope` (or pulls if it's there) and makes `~/.tinyscope`.
6. Installs INDI: `indiserver` (Debian's `indi-bin`), the camera driver `indi_pylibcamera` in
   `~/venv_indi_pylibcamera`, and two commands: `indi_tinyscope_cap` (the lens cap driver) and
   `tinyscope-indi` (starts the INDI server with both).
7. Start on boot: two systemd services, `tinyscope-mountd` (the mount, LX200 on port 4030) and
   `tinyscope-indi` (camera + lens cap, port 7624). See section 7.
8. Checks: under-voltage since boot, RPi.GPIO imports, mountd's tests pass, INDI is installed, the BMI160
   on the I²C bus (address 69, after the reboot), the camera, and whether the services run.

It can be run again any time. The second run after the reboot shows the I²C check too.

## 4. After the reboot

    ssh tinyscope.local
    sudo bash pi-setup.sh                         # all checks should say OK now
    vcgencmd get_throttled                        # 0x0 = no under-voltage since boot
    cd ~/tinyscope/mountd/python
    sudo systemctl stop tinyscope-mountd          # never run the jog tool and mountd at once
    python3 -m mountd.jog                         # check directions, home (h), i = IMU, then q
    sudo systemctl start tinyscope-mountd         # Ekos: LX200 Basic, Network, tinyscope.local:4030
    journalctl -u tinyscope-mountd -f             # what it does (Ctrl-C leaves it running)

On the first boot `tinyscope-mountd` fails with "not homed": that is expected until the jog tool
has homed the mount once.

Differences from the old OctoPi card:

- `raspistill`/`raspiyuv` are gone. Use `rpicam-still`, e.g.
  `rpicam-still --shutter 10000000 --gain 8 --raw -o frame.jpg` (10 s, raw DNG next to the JPEG).
- No `webcamd` holding the camera.
- `config.txt` needs no camera lines: `camera_auto_detect=1` finds the IMX219.

## 5. Camera and lens cap in Ekos

The camera and the cap are INDI devices on the Pi. Ekos on the Mac connects to them over the
network, next to the LX200 Basic driver it already runs locally for `mountd`. On the Pi both
run as services from boot (section 7): `tinyscope-mountd` and `tinyscope-indi`.

In KStars, **Ekos → profile → Edit**:

| Field | Value |
|---|---|
| Mode | Local (as now) |
| Mount | LX200 Basic (as now: Network, `tinyscope.local:4030`) |
| Remote | `@tinyscope.local` — chains every driver the Pi's server runs |

Start the profile. The INDI Control Panel should show *pylibcamera Main* and *tinyscope Cap*
as well as the mount. Then in **Capture → Optical Train** pick *pylibcamera Main* as the camera
and *tinyscope Cap* as the **Dust Cap**. Ekos only uses the cap when it is in the train.

What Ekos does with the cap (KStars source, `capture/sequencejobstate.cpp`):

- **Before darks and bias** it parks the cap (closes it) and waits until the driver says Ok.
- **Before lights** it unparks it (opens it).
- The first time darks are taken it asks whether the camera has a shutter. Answer **No**.

The cap is a servo with no feedback, so "closed" is the last command and not a measurement
(`~/.tinyscope/cap.json`). To move it by hand, use

    cd ~/tinyscope/mountd/python && python3 -m mountd.cap close     # or open, status

while the driver is running too. Ekos sees the change within a second.

**Fitting the printed cap:** run `python3 -m mountd.cap close` *before* pressing the arm onto
the spline, then press it on in the covering position. Closed = 0° then holds by construction,
and open is the other end of the 180° swing. If it sits a few degrees off, change `closed_deg`
or `open_deg` in `~/.tinyscope/cap.json` instead of re-seating it.

**Testing at the desk:** `tinyscope-indi` and Ekos, cap fitted. In the cap's INDI panel click
Park and Unpark, then make a 1-frame dark sequence and a 1-frame light sequence and watch it
close and open by itself.

## 6. If indi_pylibcamera doesn't work

Check the camera without INDI first: `rpicam-hello --list-cameras` should list `imx219`, and
`rpicam-still -r --immediate -o test.jpg` must work. If that works but the driver doesn't, the
fallback is INDI's own C++ driver `indi_libcamera` from indi-3rdparty, built from source on the
Pi. That takes hours on a Pi 3B: build with `make -j1` and give it more swap, or it runs out of
its 1 GB. The scripts at https://gitea.nouspiro.space/nou/astro-soft-build automate it.

## 7. Straight into the garden

Both services start when the Pi boots, so in the garden it only needs power and Wi-Fi.

| | Command (on the Pi) |
|---|---|
| Status | `systemctl status tinyscope-mountd tinyscope-indi` |
| Logs | `journalctl -u tinyscope-mountd -f` (or `-u tinyscope-indi`) |
| Stop / start | `sudo systemctl stop tinyscope-mountd` / `start` |
| Camera by hand (`rpicam-*`, `tools/focus.py`) | `sudo systemctl stop tinyscope-indi` first: only one program can hold the camera |
| Jog tool | `sudo systemctl stop tinyscope-mountd` first |
| Off | `sudo poweroff`, wait for the green LED to stop, then unplug |

**Indoors, before:** home with the jog tool, start `tinyscope-mountd`, and in Ekos connect, park,
take one light and one dark (the cap should open and close), and check the longest exposure the
camera really gives (`ExposureTime` in the FITS header or the `rpicam-still` metadata). Then park
and `sudo poweroff`. Stopping saves the position in `~/.tinyscope/jog.json`; if nobody turns the
axes while carrying it out, the mount is still homed at the next boot.

**Outdoors:** level the tripod, point the RA axis north (the wedge sets 60°), power on, wait
a couple of minutes, start the Ekos profile. Capture & Solve, then Sync, before the first GoTo.

**Never just pull the power.** A power cut mid-write killed the last card. mountd saves its
position whenever the motors pause (while tracking, after every step), so it survives a power
cut while tracking; if power goes during a slew it refuses to start next time and the jog tool
has to check the position.
