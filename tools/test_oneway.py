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


def made_up(seconds=60, load=0.0, delay=None, lost=None, told=True, end_extra=None, streams=None, jitter=0.0, seed=4):
    """A result as a receiver would return it, without any network."""
    streams = streams or oneway.STREAMS
    parts = 2 if load else 1
    config = {"run": "a", "began_ns": 10**18, "streams": {n: list(s) for n, s in streams.items()}, "seconds": seconds, "load_mbit": load, "load_bytes": 1200, "label": "", "to": "x"}
    rng = np.random.default_rng(seed)
    rows = []
    one = oneway.send_times(streams, seconds, 77)
    for k, name in enumerate(streams):
        due = np.concatenate([one[name] + part * seconds for part in range(parts)])
        if jitter:             # as MGEN's JITTER: a steady grid, each packet moved about on it; the streams' grids 3 ms apart
            gap = streams[name][2] / 1000
            due = (np.arange(len(due)) + 0.5 + rng.uniform(-jitter, jitter, len(due))) * gap + 0.003 * k
        for n, when in enumerate(due):
            phase = int(n >= len(one[name]))
            if lost and lost(name, phase, n, rng):
                continue
            ms = (delay or (lambda *a: 20.0))(name, phase, when, rng) + rng.gamma(2, 0.05)
            sent = 10**18 + int(when * 1e9)
            rows.append((k, phase, n, sent, sent + int(ms * 1e6)))
    if told:
        config |= {"ended": True, "sent": {n: len(one[n]) * parts for n in streams}, "sent_in_phase": {n: [len(one[n]), len(one[n]) * (parts - 1)] for n in streams}, "load_sent": 0} | (end_extra or {})
    return {"config": config, "rows": rows, "load": {}, "stopped": "made up", "strangers": 0}


def review() -> None:
    for frame in (5, 10, 20, 40):
        wrong = 0
        wait = lambda name, phase, when, rng: 20 + frame - (when * 1000 + 3.3) % frame
        for d in oneway.compare(oneway.build(made_up(delay=wait))):
            wrong += oneway.matters(d)
        check(f"a link with {frame} ms time slots treats both alike, and is not called different", wrong == 0)
    for frame in (5, 10, 20, 40):
        wait = lambda name, phase, when, rng: 20 + frame - (when * 1000 + 3.3) % frame
        wrong = sum(oneway.matters(d) for seed in range(12) for d in oneway.compare(oneway.build(made_up(delay=wait, jitter=0.49, seed=seed))))
        check(f"the same with MGEN's timing, {frame} ms time slots, 12 runs", wrong == 0)
    found = oneway.compare(oneway.build(made_up(delay=lambda n, p, w, r: 20 + 5 * (n == "look-alike") - (w * 1000) % 10)))
    check("a real 5 ms difference is still seen through 10 ms time slots", any(oneway.matters(d) for d in found), f"{found[-1].first:.2f} against {found[-1].second:.2f}, chance {found[-1].chance:.4f}")
    run = oneway.build(made_up(load=10, delay=lambda n, p, w, r: 60.0 if p else 20.0))
    check("filling the link is not taken for clock drift", abs(run.drift_ppm) < 5, f"{run.drift_ppm:+.2f} parts per million")
    run = oneway.build(made_up(delay=lambda n, p, w, r: 20 + 0.025 * w))
    check("real drift is", abs(run.drift_ppm - 25) < 2, f"{run.drift_ppm:+.2f} (set 25)")
    for told in (True, False):
        run = oneway.build(made_up(lost=lambda n, p, k, r: n == "call", told=told))
        found = oneway.compare(run)
        check(f"a stream blocked entirely is called different{'' if told else ', with no closing message'}", any(d.what == "loss, %" and d.first == 100 and oneway.matters(d) for d in found)
              and run.streams["call"].lost.sum() >= 2990, f"{run.streams['call'].lost.sum()} lost")
    result = made_up()
    result["config"]["sent"] = {n: v // 2 for n, v in result["config"]["sent"].items()}
    run = oneway.build(result)
    check("a sender's count that is too low is noticed", len(run.warnings) == 3 and len(run.streams["call"].delay) == 3000, run.warnings[0] if run.warnings else "no warning")
    run = oneway.build(made_up(lost=lambda n, p, k, r: n == "call" and 100 <= k < 130, end_extra={"unsent": {"call": [[100, 25]]}}))
    check("packets never sent are not called lost", run.streams["call"].lost.sum() == 5, f"{run.streams['call'].lost.sum()} lost of 30 missing, 25 never sent")
    result = made_up(seconds=20)
    old = [(0, 0, n, 10**18 - 5 * 10**9, 10**18) for n in range(50)]
    result["rows"] = old + result["rows"]
    run = oneway.build(result)
    check("packets from an earlier run are not mixed in", all(s.duplicates == 0 and np.nanmax(s.delay) < 30 for s in run.streams.values()))
    good = made_up(told=False)["config"]
    bad = [[1], "x", 5, None, {}, good | {"seconds": -1}, good | {"streams": {"a": [1, 2, 0, False]}}, good | {"streams": {"a": ["1", "2", "3", 4]}}, good | {"seconds": 1e12}, good | {"began_ns": "x"}]
    check("messages a sender would not write are refused", oneway.valid(good) and not any(oneway.valid(b) for b in bad))
    ends = [{"ended": True, "run": "a", "sent": {n: 10**12 for n in good["streams"]}}, {"ended": True, "run": "b", "sent": {n: 1 for n in good["streams"]}}, {"ended": True, "run": "a"}, {"ended": True, "run": "a", "sent": [1]}]
    check("closing messages likewise", oneway.valid_end({"ended": True, "run": "a", "sent": {n: 5 for n in good["streams"]}}, good) and not any(oneway.valid_end(e, good) for e in ends))
    run = oneway.build(made_up(seconds=20, lost=lambda n, p, k, r: n == "call" and k < 100))
    with tempfile.TemporaryDirectory() as folder:
        import ping_export
        oneway.write_csv(run, Path(folder) / "x.csv")
        pings = ping_export.read_export(Path(folder) / "x.csv")["call"]
    check("a burst lost at the start keeps its length", 1.9 < (pings[99].sent - pings[0].sent).total_seconds() < 2.1, f"{(pings[99].sent - pings[0].sent).total_seconds():.2f} s for 100 packets")

    box = {}
    far = {n: (BASE + 10 + k, *s[1:]) for k, (n, s) in enumerate(oneway.STREAMS.items())}
    thread = threading.Thread(target=lambda: box.update(oneway.receive([s[0] for s in far.values()], "127.0.0.1", wait=20, idle=5, control_port=BASE, load_port=BASE + 1, progress=lambda s: None)))
    thread.start()
    time.sleep(1.5)
    import socket as so
    with so.socket(so.AF_INET, so.SOCK_DGRAM) as s:            # rubbish, and the end of a run that is over
        for body in (b"junk", oneway.HEADER.pack(oneway.MAGIC, 9, oneway.CONTROL, 0, 0, 0) + b"[1]", oneway.HEADER.pack(oneway.MAGIC, 9, oneway.CONTROL, 0, 0, 0) + b'{"ended": true}',
                     oneway.HEADER.pack(oneway.MAGIC, 9, 0, 0, 2**32 - 1, 0)):
            s.sendto(body, ("127.0.0.1", BASE))
    first = threading.Thread(target=lambda: oneway.send("127.0.0.1", 2, 0, far, control_port=BASE, load_port=BASE + 1, progress=lambda s: None, closing=0, label="one"))
    first.start()
    first.join()
    oneway.send("127.0.0.1", 3, 0, far, control_port=BASE, load_port=BASE + 1, progress=lambda s: None, label="two")
    thread.join()
    run = oneway.build(box)
    check("rubbish is ignored, and a sender started again gives the second run only", run.config["label"] == "two" and len(run.streams["call"].delay) == 150 and not run.streams["call"].lost.any()
          and run.streams["call"].duplicates == 0, f"{run.config['label']}: {len(run.streams['call'].delay)} packets, {run.streams['call'].duplicates} duplicates")
    with so.socket(so.AF_INET, so.SOCK_DGRAM) as s:
        s.setsockopt(so.SOL_SOCKET, so.SO_REUSEADDR, 1)
        s.bind(("", BASE + 10))
        try:
            oneway.receive([BASE + 10], wait=1, control_port=BASE, load_port=BASE + 1, progress=lambda s: None)
            check("a receiver left running is noticed", False)
        except RuntimeError as why:
            check("a receiver left running is noticed", "still running" in str(why))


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

    print("4b. Found by review, 30 November 2026")
    review()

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
        ours = oneway.sign_flip_chance(d, 4)
        theirs = stats.permutation_test((d.reshape(-1, 4).sum(axis=1),), np.sum, permutation_type="samples", n_resamples=2000).pvalue
        check("comparison's chance equals SciPy's exact permutation test of the same blocks", abs(ours - theirs) < 1e-9, f"{ours:.6f} against {theirs:.6f}")
    except ImportError:
        print("  skip: SciPy is not installed")
    for alike, most in ((0.0, 12), (0.3, 18), (0.6, 40)):
        alarms = 0
        for k in range(2000):
            e = rng.normal(0, 1, 60)
            for n in range(1, 60):
                e[n] = alike * e[n - 1] + np.sqrt(1 - alike**2) * e[n]
            alarms += oneway.sign_flip_chance(e) < 0.0025
        check(f"no difference claimed where there is none, one second {alike:g} like the next", alarms <= most, f"{alarms} of 2000 below 1 in 400")

    print("\nTESTS PASSED" if not failures else f"\n{failures} CHECK(S) FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
