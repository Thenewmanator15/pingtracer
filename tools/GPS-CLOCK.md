# A GPS clock at each end, for true one-way latency

Why: forward and back delay are arrival time minus send time, read on two different clocks. Syncing both PCs over the
internet goes across the link being measured and assumes it is equally long each way, which is what we want to find out.
A GPS clock at each site does not use the link, so the two clocks agree whatever the link does.

Chosen set-up: a Raspberry Pi with a GPS board that has a PPS output (one exact tick a second) at each site. Each PC syncs
to the Pi next to it over a short wired cable. Accuracy figures below are general knowledge, not measured here.

## Parts, one set per site (two sets)

| Part | Notes |
|---|---|
| Raspberry Pi 4 or 5, power supply, microSD card (16 GB or more) | any recent Pi |
| GPS HAT with PPS, e.g. Adafruit Ultimate GPS HAT, or a u-blox based HAT | PPS must be wired to a GPIO pin (Adafruit: GPIO 4) |
| Active GPS antenna with a long lead, and the adapter for the HAT's socket (uFL to SMA) | needs a view of the sky: roof or window |
| Ethernet cable | Pi to the same switch or router as the PC; wired, not Wi-Fi |

## Pi set-up (about an hour each)

1. Put Raspberry Pi OS Lite on the card (Raspberry Pi Imager; set a username, enable SSH).
2. `sudo raspi-config`: Interface Options, Serial Port: login shell **no**, serial hardware **yes**.
3. Add to `/boot/firmware/config.txt`:
   ```
   dtoverlay=pps-gpio,gpiopin=4
   enable_uart=1
   ```
4. `sudo apt install gpsd gpsd-clients pps-tools chrony`, then reboot.
5. In `/etc/default/gpsd`: `DEVICES="/dev/serial0 /dev/pps0"` and `GPSD_OPTIONS="-n"`. `sudo systemctl restart gpsd`.
6. Check: `cgps` shows a 3D fix; `sudo ppstest /dev/pps0` prints a line every second.
7. Add to `/etc/chrony/chrony.conf`:
   ```
   refclock SHM 0 refid NMEA offset 0.2 delay 0.2 noselect
   refclock PPS /dev/pps0 refid PPS lock NMEA prefer
   allow 192.168.0.0/16
   ```
   (change `allow` to your LAN's range). `sudo systemctl restart chrony`.
8. Check: `chronyc sources` shows `#* PPS`, and `chronyc tracking` shows a system time offset in microseconds.

## Each PC

Right-click `sync-clock.cmd`, Run as administrator, with the Pi's address:

```
sync-clock.cmd PI-ADDRESS
```

The offset it prints should be well under 1 ms. Windows by default checks its clock rarely; if the offset drifts between
checks, it can be told to check every 64 seconds (a registry setting, given separately on request).

## How to tell it worked

Rerun `irtt-test.cmd`. `sd` and `rd` both positive, adding up to `rtt`. Then swap ends (step 1.3 in `TEST-PLAN.md`): out
and back should swap over with the ends.
