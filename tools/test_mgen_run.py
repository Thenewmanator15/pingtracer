#!/usr/bin/env python3
"""Checks MGEN through the relay (known losses and delays), and beside oneway.py's own sender and receiver.

    py -3.15 test_mgen_run.py
"""

from __future__ import annotations

import socket
import struct
import sys
import threading
import time

import numpy as np

import mgen_run
import oneway
from udp_delay_relay import Relay

failures = 0
BASE = 49100
quiet = lambda s: None


def check(name: str, passed, detail: str = "") -> None:
    global failures
    failures += not passed
    print(f"  {'ok  ' if passed else 'FAIL'} {name}: {detail}")


def through_relay(tool, seconds=5, out_ms=0.0, loss=0.0, load_mbit=0.0, seed=3, closing=20):
    far = {n: (BASE + 10 + k, *s[1:]) for k, (n, s) in enumerate(oneway.STREAMS.items())}
    near = {n: (BASE + 20 + k, *s[1:]) for k, (n, s) in enumerate(oneway.STREAMS.items())}
    pick = lambda v, n: v.get(n, 0) if isinstance(v, dict) else v
    relays = {n: Relay(near[n][0], ("127.0.0.1", far[n][0]), pick(out_ms, n), 0, pick(loss, n), 0, seed=seed + k).start() for k, n in enumerate(near)}
    box = {}
    thread = threading.Thread(target=lambda: box.update(tool.receive([p[0] for p in far.values()], wait=25, idle=4, control_port=BASE, load_port=BASE + 1, progress=quiet)))
    thread.start()
    time.sleep(2)
    said = tool.send("127.0.0.1", seconds, load_mbit, near, control_port=BASE, load_port=BASE + 1, progress=quiet, closing=closing)
    thread.join()
    for r in relays.values():
        r.stop()
    return oneway.build(box), relays, said


def main() -> int:
    if not mgen_run.DEFAULT_MGEN.exists():
        print(f"skip: {mgen_run.DEFAULT_MGEN} not found")
        return 0
    print("1. Through the relay: 50 ms, 10% lost")
    run, relays, said = through_relay(mgen_run, out_ms=50, loss=0.10)
    for name, s in run.streams.items():
        lost = {struct.unpack("!I", d[8:12])[0] for _, d in relays[name].dropped}         # MGEN's header: size, version, flags, flow, sequence
        check(f"{name}: exactly the packets the relay dropped are lost", set(np.flatnonzero(s.lost)) == lost, f"{s.lost.sum()} of {len(s.delay)}")
        check(f"{name}: delay (one clock, so absolute)", 49.5 < np.nanmin(s.delay) and np.nanmedian(s.delay) < 53, f"median {np.nanmedian(s.delay):.2f} ms (set 50)")
        check(f"{name}: as many as planned, by MGEN's own log", said["sent"][name] == len(s.delay) == round(5000 / s.interval_ms) and s.end_known, str(len(s.delay)))
    check("nothing was sent back", all(r.counts["back"] == 0 for r in relays.values()))

    print("1b. If MGEN sends fewer than planned, the rest are not called lost")
    real_text = mgen_run.Path.write_text
    try:
        def shorter(self, text, *a, **k):      # make MGEN really send 3 fewer packets in every stream
            if self.name == "send.mgn":
                text = "\n".join(l.rsplit(" COUNT ", 1)[0] + f" COUNT {int(l.rsplit(' COUNT ', 1)[1].split(',')[0]) - 3},off" for l in text.splitlines()) + "\n"
            return real_text(self, text, *a, **k)
        mgen_run.Path.write_text = shorter
        run2, _, said2 = through_relay(mgen_run, seconds=3)
    finally:
        mgen_run.Path.write_text = real_text
    check("the receiver is told which", all(s.end_known and not s.lost.any() and int((s.phase == oneway.ABSENT).sum()) == 3 for s in run2.streams.values()),
          ", ".join(f"{n} {int((s.phase == oneway.ABSENT).sum())} never sent, {int(s.lost.sum())} lost" for n, s in run2.streams.items()))

    print("1c. A sender started again; a receiver left running; a wrong address")
    far = {n: (BASE + 10 + k, *s[1:]) for k, (n, s) in enumerate(oneway.STREAMS.items())}
    box = {}
    thread = threading.Thread(target=lambda: box.update(mgen_run.receive([p[0] for p in far.values()], wait=25, idle=6, control_port=BASE, load_port=BASE + 1, progress=quiet)))
    thread.start()
    time.sleep(2)
    try:
        mgen_run.receive([BASE + 10], wait=1, control_port=BASE, load_port=BASE + 1, progress=quiet)
        check("a receiver left running is noticed", False)
    except RuntimeError as why:
        check("a receiver left running is noticed", "still running" in str(why))
    mgen_run.send("127.0.0.1", 3, 0, far, control_port=BASE, load_port=BASE + 1, progress=quiet, closing=0, label="one")
    mgen_run.send("127.0.0.1", 4, 0, far, control_port=BASE, load_port=BASE + 1, progress=quiet, label="two")
    thread.join()
    again = oneway.build(box)
    check("only the second run is reported", again.config["label"] == "two" and len(again.streams["call"].delay) == 200 and not again.streams["call"].lost.any() and again.streams["call"].duplicates == 0,
          f"{again.config['label']}: {len(again.streams['call'].delay)} packets, {again.streams['call'].duplicates} duplicates")
    try:
        mgen_run.send("127.0.0.1", 2, via="127.0.0.1", progress=quiet)
        check("an address MGEN cannot honour is refused", False)
    except ValueError as why:
        check("an address MGEN cannot honour is refused", "ONEWAY_FROM" in str(why))

    print("2. A minute and a half, with the link filled for half of it")
    long, _, said = through_relay(mgen_run, seconds=45, load_mbit=5)
    for name, s in long.streams.items():
        at = (s.sent - long.start_ns) / 1e9
        steps = np.diff(s.sent) / 1e6
        place = s.sent / 1e6 - np.arange(len(s.sent)) * s.interval_ms
        away = np.abs(place - np.median(place)) - mgen_run.JITTER * s.interval_ms
        check(f"{name}: in order, none lost, spread over the whole time", s.reordered == 0 and not s.lost.any() and 85 < at.max() < 95 and steps.max() < s.interval_ms * 4,
              f"{len(s.sent)} packets over {at.max():.1f} s, longest gap {steps.max():.0f} ms, {100 * np.mean(away < 1):.1f}% left within 1 ms of where MGEN's pattern allows")
        check(f"{name}: about half in each part, split by time", abs((s.phase == 0).sum() - (s.phase == 1).sum()) < 0.06 * len(s.sent) and abs(at[s.phase == 1].min() - 45) < 0.3,
              f"{(s.phase == 0).sum()} and {(s.phase == 1).sum()}; the second part starts at {at[s.phase == 1].min():.2f} s")
    for name in ("call", "look-alike"):
        s = long.streams[name]
        place = s.sent / 1e6 - np.arange(len(s.sent)) * 20
        check(f"{name}: keeps to its grid", np.mean(np.abs(place - np.median(place)) < 1 + mgen_run.JITTER * 20) > 0.97, f"{100 * np.mean(np.abs(place - np.median(place)) < 10.8):.1f}%")
    starts = [np.median(long.streams[n].sent / 1e6 - np.arange(len(long.streams[n].sent)) * 20) for n in ("call", "look-alike")]
    print(f"       their grids ended {abs(starts[0] - starts[1]):.2f} ms apart (does not matter at this jitter: test_oneway.py, 4b)")

    print("3. Beside oneway.py's own sender and receiver, same pretend link")
    theirs, *_ = through_relay(mgen_run, seconds=15, out_ms={"probe": 20, "call": 20, "look-alike": 25}, loss={"look-alike": 0.15})
    ours, *_ = through_relay(oneway, seconds=15, out_ms={"probe": 20, "call": 20, "look-alike": 25}, loss={"look-alike": 0.15})
    for name in oneway.STREAMS:
        a, b = theirs.streams[name], ours.streams[name]
        check(f"{name}: loss and median delay", abs(a.lost.mean() - b.lost.mean()) < 0.03 and abs(np.nanmedian(a.delay) - np.nanmedian(b.delay)) < 1,
              f"MGEN {100 * a.lost.mean():.2f}%, {np.nanmedian(a.delay):.2f} ms; oneway {100 * b.lost.mean():.2f}%, {np.nanmedian(b.delay):.2f} ms")
    found = oneway.compare(theirs)
    check("a port treated better is seen", len(found) == 2 and all(oneway.matters(d) for d in found), "; ".join(f"{d.what} {d.first:.2f} against {d.second:.2f}, chance {d.chance:.4f}" for d in found))

    print("4. Filling the link")
    run, _, said = through_relay(mgen_run, seconds=5, load_mbit=40)
    check("rate asked, sent and arrived", abs(said["load_sent"] * 1200 * 8 / 1e6 / 5 - 40) < 1 and run.load and run.load["packets"] >= 0.99 * said["load_sent"], oneway.load_line(run))
    check("both parts counted", all((s.phase == 0).sum() > 0.8 * (s.phase == 1).sum() > 0 for s in run.streams.values()))

    print("5. The ending lost")
    run, *_ = through_relay(mgen_run, seconds=3, closing=0)
    check("says the ending is unknown", not any(s.end_known for s in run.streams.values()) and "NOT counted" in oneway.notes(run), run.stopped)

    print("6. Multicast by this machine's own address")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            here = probe.getsockname()[0]
        except OSError:
            here = ""
    if here:
        box = {}
        thread = threading.Thread(target=lambda: box.update(mgen_run.receive([BASE + 10], here, "239.255.77.7", wait=12, idle=3, control_port=BASE, load_port=BASE + 1, progress=quiet)))
        thread.start()
        time.sleep(2)
        mgen_run.send("239.255.77.7", 2, 0, {"probe": (BASE + 10, 64, 20, False)}, via=here, control_port=BASE, load_port=BASE + 1, progress=quiet)
        thread.join()
        got = oneway.build(box) if box.get("rows") else None
        check("arrives", got and not got.streams["probe"].lost.any(), f"{len(got.streams['probe'].delay) if got else 0} packets")
    else:
        print("  skip: no network")

    print("\nTESTS PASSED" if not failures else f"\n{failures} CHECK(S) FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
