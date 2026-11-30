#!/usr/bin/env python3
"""Checks oneway.py: known losses and delays through the relay, a lost ending, filling traffic, multicast, the voice format
(by Wireshark's tshark, if installed), and the drift and comparison arithmetic beside SciPy.

    py -3.15 test_oneway.py
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

import oneway
from udp_delay_relay import Relay

failures = 0
BASE = 48900


def check(name: str, passed, detail: str = "") -> None:
    global failures
    failures += not passed
    print(f"  {'ok  ' if passed else 'FAIL'} {name}: {detail}")


def through_relay(seconds=5, out_ms=0.0, loss=0.0, load_mbit=0.0, closing=20, drop_control=False, seed=3):
    """Sends through one relay per port.  Returns (run, relays by stream name, what the sender says)."""
    far = {n: (BASE + 10 + k, *s[1:]) for k, (n, s) in enumerate(oneway.STREAMS.items())}
    near = {n: (BASE + 20 + k, *s[1:]) for k, (n, s) in enumerate(oneway.STREAMS.items())}
    relays = {n: Relay(near[n][0], ("127.0.0.1", far[n][0]), out_ms.get(n, 0) if isinstance(out_ms, dict) else out_ms, 0,
                       loss.get(n, 0) if isinstance(loss, dict) else loss, 0, seed=seed + k).start() for k, n in enumerate(near)}
    box = {}
    thread = threading.Thread(target=lambda: box.update(oneway.receive([p[0] for p in far.values()], "127.0.0.1", wait=20, idle=3, control_port=BASE, load_port=BASE + 1, progress=lambda s: None)))
    thread.start()
    time.sleep(1.2)
    said = oneway.send("127.0.0.1", seconds, load_mbit, near, control_port=BASE, load_port=BASE + 1, progress=lambda s: None, closing=closing)
    thread.join()
    for r in relays.values():
        r.stop()
    return oneway.build(box), relays, said


def main() -> int:
    print("1. Through the relay: 50 ms, 10% lost")
    run, relays, said = through_relay(out_ms=50, loss=0.10)
    for name, s in run.streams.items():
        lost = {oneway.unpack(d)[3] for _, d in [(w, d) for w, d in relays[name].dropped]} if all(oneway.unpack(d) for _, d in relays[name].dropped) else None
        if lost is None:         # the relay keeps 32 bytes; a voice packet's header starts 12 bytes in, so only its RTP number fits
            lost = {struct.unpack("!H", d[2:4])[0] for _, d in relays[name].dropped}
        check(f"{name}: exactly the packets the relay dropped are lost", set(np.flatnonzero(s.lost)) == lost, f"{s.lost.sum()} of {len(s.delay)}")
        check(f"{name}: delay (one clock, so absolute)", 49.9 < np.nanmin(s.delay) and np.nanmedian(s.delay) < 53, f"median {np.nanmedian(s.delay):.2f} ms (set 50)")
        check(f"{name}: sent as many as asked", abs(len(s.delay) - 5000 / s.interval_ms) <= 1 and s.end_known, str(len(s.delay)))
    check("nothing was sent back", all(r.counts["back"] == 0 for r in relays.values()), "0 packets on every port")
    check("no drift claimed on one clock", abs(run.drift_ms) < 1, f"{run.drift_ms:+.3f} ms")

    print("1b. Does it see voice being treated better, and not see what is not there?")
    run, *_ = through_relay(seconds=20, out_ms={"probe": 20, "call": 20, "look-alike": 25}, loss={"look-alike": 0.15, "call": 0.02})
    found = {d.what: d for d in oneway.compare(run)}
    check("voice 13% less lost and 5 ms quicker is seen", all(d.chance < 0.01 for d in found.values()) and 3 < found["delay above fastest, ms"].second - found["delay above fastest, ms"].first < 7,
          "; ".join(f"{d.what} {d.first:.2f} against {d.second:.2f}, chance {d.chance:.4f}" for d in found.values()))
    run, *_ = through_relay(seconds=20, out_ms=20, loss=0.05)
    found = oneway.compare(run)
    check("the same treatment is not called different", not any(oneway.matters(d) for d in found),
          "; ".join(f"{d.what} {d.first:.2f} against {d.second:.2f}, chance {d.chance:.4f}" for d in found))

    print("2. The ending lost")
    run, relays, said = through_relay(seconds=2, closing=0)
    check("says the ending is unknown", not any(s.end_known for s in run.streams.values()) and "NOT counted" in oneway.notes(run), run.stopped)

    print("3. Filling the link")
    run, relays, said = through_relay(seconds=4, load_mbit=20)
    line = oneway.load_line(run)
    check("the filling traffic left at the rate asked", abs(said["load_sent"] * oneway.LOAD_BYTES * 8 / 1e6 / 4 - 20) < 0.6, line)
    check("both phases counted", all((s.phase == 0).sum() > 0 and abs((s.phase == 0).sum() - (s.phase == 1).sum()) <= 2 for s in run.streams.values()))

    print("4. Multicast, for a link that cannot answer ARP")
    box = {}
    thread = threading.Thread(target=lambda: box.update(oneway.receive([BASE + 10], "127.0.0.1", "239.255.77.7", wait=10, idle=2, control_port=BASE, load_port=BASE + 1, progress=lambda s: None)))
    thread.start()
    time.sleep(1.2)
    oneway.send("239.255.77.7", 1, 0, {"probe": (BASE + 10, 64, 20, False)}, via="127.0.0.1", control_port=BASE, load_port=BASE + 1, progress=lambda s: None)
    thread.join()
    got = oneway.build(box) if box.get("rows") else None
    check("arrives", got and not got.streams["probe"].lost.any(), f"{len(got.streams['probe'].delay) if got else 0} packets")

    print("5. Voice format")
    tshark = shutil.which("tshark") or r"C:\Program Files\Wireshark\tshark.exe"
    if Path(tshark).exists():
        with tempfile.TemporaryDirectory() as folder:
            pcap = Path(folder) / "call.pcap"
            with open(pcap, "wb") as f:
                f.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 101))
                for k in range(50):
                    body = oneway.packet(12345, 1, 0, k, time.time_ns(), 172, True)
                    udp = struct.pack("!HHHH", 5006, 5004, 8 + len(body), 0) + body
                    ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), k, 0, 64, 17, 0, bytes([10, 0, 0, 1]), bytes([10, 0, 0, 2])) + udp
                    f.write(struct.pack("<IIII", 0, k * 20000, len(ip), len(ip)) + ip)
            out = subprocess.run([tshark, "-r", str(pcap), "-d", "udp.port==5004,rtp", "-q", "-z", "rtp,streams"], capture_output=True, text=True, errors="replace",
                                 env=os.environ | {"LC_ALL": "C"}).stdout
            line = next((x for x in out.splitlines() if "10.0.0.1" in x), "")
            check("Wireshark reads it as a G.711 call with none missing", "g711U" in line and " 50 " in line, " ".join(line.split())[:110])
    else:
        print("  skip: tshark is not installed")

    print("6. Arithmetic beside SciPy")
    rng = np.random.default_rng(5)
    t = np.sort(rng.uniform(0, 600, 4000))
    y = 40 + 0.025 * t + rng.gamma(1.2, 2.0, 4000)
    slope, height = oneway.lower_line(t, y)
    check("planted drift of 25 parts per million", abs(slope * 1000 - 25) < 0.5, f"{slope * 1000:.2f}")
    d = rng.normal(0.4, 1.0, 40)
    try:
        from scipy import stats
        from scipy.optimize import linprog
        best = linprog([t.sum(), len(t)], A_ub=np.c_[t, np.ones_like(t)] * 1.0, b_ub=y, bounds=[(None, None)] * 2) if False else \
            linprog([-t.sum(), -len(t)], A_ub=np.c_[t, np.ones_like(t)], b_ub=y, bounds=[(None, None)] * 2)
        check("drift line equals SciPy's linear program", abs(best.x[0] - slope) < 1e-9 and abs(best.x[1] - height) < 1e-6, f"{best.x[0] * 1000:.6f} against {slope * 1000:.6f}")
        ours = oneway.sign_flip_chance(d, 20000)
        theirs = stats.permutation_test((d,), np.mean, permutation_type="samples", n_resamples=20000, rng=np.random.default_rng(2)).pvalue
        check("comparison's chance equals SciPy's permutation test", abs(ours - theirs) < 0.005, f"{ours:.4f} against {theirs:.4f}")
    except ImportError:
        print("  skip: SciPy is not installed")
    alarms = sum(oneway.sign_flip_chance(rng.normal(0, 1, 60), 1000, seed=k) < 0.01 for k in range(300))
    check("no difference claimed where there is none", alarms <= 9, f"{alarms} of 300 below 1 in 100")

    print("\nTESTS PASSED" if not failures else f"\n{failures} CHECK(S) FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
