#!/usr/bin/env python3
"""Tests a link that carries traffic one way only: a sender at one end, a receiver at the other, and nothing comes back.

    receiving machine:   py -3.15 oneway.py receive --out run.json
    sending machine:     py -3.15 oneway.py send 10.0.0.2 --seconds 60

Several streams are sent side by side, so they meet the link in the same moments:

    probe       64 bytes every 100 ms
    call        172 bytes every 20 ms in real voice format (RTP, G.711), on port 5004
    look-alike  the same size and rate as the call, but not in voice format and on another port

Only the form and the port differ between "call" and "look-alike", so a difference between them is the link treating
voice differently.  It is RTP without SIP call set-up: a network that recognises calls by their set-up would not see one
(set-up needs replies, which a one-way link cannot carry).

What a one-way test can and cannot say:

* Loss, order, duplicates, jitter and changes of delay: yes.
* The delay itself: only if the two clocks are synchronised.  Otherwise delay is given above the fastest packet.
* Two free-running clocks also drift apart, which looks like delay slowly rising or falling.  The drift is estimated and can
  be taken out, but a link whose delay really ramps steadily looks the same.  They cannot be told apart from here.
* Packets lost at the very end are only known if at least one of the sender's closing messages arrives.
"""

from __future__ import annotations

import argparse
import csv
import ipaddress
import json
import random
import selectors
import socket
import struct
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

MAGIC = b"OWL1"
HEADER = struct.Struct("!4sQBBIq")           # magic, session, stream, phase, sequence, time sent (ns)
RTP = struct.Struct("!BBHII")
RTP_SAMPLES = 160
CONTROL_PORT = 47900
LOAD_PORT = 47903
LOAD_BYTES = 1200
CONTROL, LOAD = 254, 255                     # stream numbers
# name: (port, bytes, ms between packets, real voice format?)
STREAMS = {"probe": (47901, 64, 100, False), "call": (5004, 172, 20, True), "look-alike": (47902, 172, 20, False)}
QUIET, LOADED = 0, 1


class Clock:
    """Wall-clock time that does not jump if Windows corrects the clock during a run."""

    def __init__(self) -> None:
        self.base = time.time_ns() - time.perf_counter_ns()

    def now(self) -> int:
        return self.base + time.perf_counter_ns()


def is_group(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_multicast
    except ValueError:
        return False


def wait_until(when: float) -> None:
    """Sleeps to within about 1 ms of a perf_counter time, then spins, because Windows sleeps are coarse."""
    while (left := when - time.perf_counter()) > 0:
        if left > 0.002:
            time.sleep(left - 0.0015)


def sending_socket(to: str, via: str = "") -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 << 20)
    if via:
        sock.bind((via, 0))
    if is_group(to):
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 16)
        if via:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(via))
    return sock


def packet(session: int, stream: int, phase: int, sequence: int, sent_ns: int, size: int, voice: bool) -> bytes:
    body = HEADER.pack(MAGIC, session, stream, phase, sequence, sent_ns)
    if voice:
        front = RTP.pack(0x80, 0, sequence & 0xFFFF, (sequence * RTP_SAMPLES) & 0xFFFFFFFF, session & 0xFFFFFFFF)
        return front + body + b"\xff" * (size - RTP.size - HEADER.size)      # 0xff is silence in G.711 mu-law
    return body + bytes(size - HEADER.size)


def unpack(data: bytes) -> tuple | None:
    for start in (0, RTP.size):
        if data[start:start + 4] == MAGIC and len(data) >= start + HEADER.size:
            return HEADER.unpack_from(data, start)[1:]
    return None


# ------------------------------------------------------------------------- sending


def send(to: str, seconds: float = 60, load_mbit: float = 0, streams: dict | None = None, via: str = "", control_port: int = CONTROL_PORT,
         load_port: int = LOAD_PORT, label: str = "", progress=print, closing: int = 20, session: int | None = None) -> dict:
    """Sends every stream for `seconds`; with load_mbit, for `seconds` again while filling the link.  Returns what was sent."""
    streams = STREAMS if streams is None else streams
    for name, (_, size, _, voice) in streams.items():
        if size < HEADER.size + (RTP.size if voice else 0):
            raise ValueError(f"stream {name}: at least {HEADER.size + (RTP.size if voice else 0)} bytes are needed")
    session = session or random.getrandbits(63) | 1
    clock = Clock()
    sock = sending_socket(to, via)
    sent = {name: 0 for name in streams}
    in_phase = {name: [0, 0] for name in streams}
    failed = 0
    config = {"streams": {n: list(s) for n, s in streams.items()}, "seconds": seconds, "load_mbit": load_mbit, "load_bytes": LOAD_BYTES, "label": label, "to": to,
              "session": str(session), "began": datetime.now().isoformat(timespec="seconds")}

    def control(extra: dict | None = None) -> None:
        body = HEADER.pack(MAGIC, session, CONTROL, 0, 0, clock.now()) + json.dumps(config | (extra or {})).encode()
        try:
            sock.sendto(body, (to, control_port))
        except OSError:
            pass

    for _ in range(5):
        control()
        time.sleep(0.1)
    load = None
    begin = time.perf_counter() + 0.1
    phases = 2 if load_mbit > 0 else 1
    # Equal streams are spread across their interval, so they do not leave in the same instant.
    due = {name: begin + 0.001 * (k * s[2] / len(streams)) for k, (name, s) in enumerate(streams.items())}
    next_control, end = begin + 1, begin + phases * seconds
    progress(f"sending to {to}: {', '.join(streams)} for {seconds:g} s" + (f", then {seconds:g} s more with {load_mbit:g} Mbit/s beside them" if phases == 2 else ""))
    numbers = {name: k for k, name in enumerate(streams)}
    while True:
        name = min(due, key=due.get)
        when = due[name]
        if when >= end:
            break
        wait_until(when)
        phase = LOADED if when >= begin + seconds else QUIET
        if phase == LOADED and load is None:
            load = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "load", to, "--mbit", str(load_mbit), "--seconds", str(seconds), "--session", str(session),
                                     "--port", str(load_port), "--via", via], stdout=subprocess.PIPE, text=True)
        port, size, interval, voice = streams[name]
        try:
            sock.sendto(packet(session, numbers[name], phase, sent[name], clock.now(), size, voice), (to, port))
            sent[name] += 1
            in_phase[name][phase] += 1
        except OSError:
            failed += 1                     # never left this machine: not a loss on the link, so no number is used up
        due[name] = when + interval / 1000
        if when >= next_control:
            control()
            next_control += random.uniform(0.6, 1.8)      # irregular, so that it cannot put a rhythm of its own into the delays
    load_sent = int(load.communicate(timeout=seconds + 30)[0].strip() or 0) if load else 0
    time.sleep(0.5)
    for _ in range(closing):
        control({"ended": True, "sent": sent, "sent_in_phase": in_phase, "load_sent": load_sent})
        time.sleep(0.1)
    sock.close()
    if failed:
        progress(f"{failed} packet(s) could not leave this machine (no route, or the network is down); they are not counted as sent")
    return config | {"sent": sent, "sent_in_phase": in_phase, "load_sent": load_sent, "could_not_send": failed}


def send_load(to: str, port: int, mbit: float, seconds: float, session: int, via: str = "") -> int:
    sock, clock = sending_socket(to, via), Clock()
    per_second = mbit * 1e6 / 8 / LOAD_BYTES
    begin, count = time.perf_counter(), 0
    while (passed := time.perf_counter() - begin) < seconds:
        while count < passed * per_second:
            try:
                sock.sendto(packet(session, LOAD, LOADED, count, clock.now(), LOAD_BYTES, False), (to, port))
                count += 1
            except OSError:
                time.sleep(0.001)
        time.sleep(0.0005)
    return count


# ----------------------------------------------------------------------- receiving


def listening_socket(port: int, address: str = "", group: str = "") -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 16 << 20)
    sock.bind(("" if group else address, port))
    if group:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(group) + socket.inet_aton(address or "0.0.0.0"))
    sock.setblocking(False)
    return sock


def receive(ports=None, address: str = "", group: str = "", wait: float = 600, idle: float = 15, control_port: int = CONTROL_PORT,
            load_port: int = LOAD_PORT, progress=print) -> dict:
    """Listens, sends nothing, and returns everything that arrived from the first sender heard."""
    ports = [s[0] for s in STREAMS.values()] if ports is None else list(ports)
    clock, chooser = Clock(), selectors.DefaultSelector()
    sockets = [listening_socket(p, address, group) for p in (control_port, *ports)]
    for sock in sockets:
        chooser.register(sock, selectors.EVENT_READ)
    # The filling traffic goes to its own process, so reading it does not delay the time stamps here.
    load = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "receive-load", "--port", str(load_port), "--address", address, "--group", group],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    progress(f"listening on UDP {', '.join(str(p) for p in (control_port, *ports, load_port))}; waiting up to {wait:g} s for the sender")
    config, session, rows, strangers = None, None, [], 0
    began, last, ending = time.monotonic(), None, None
    try:
        while True:
            for key, _ in chooser.select(0.2):
                while True:
                    try:
                        data = key.fileobj.recv(65535)
                    except BlockingIOError:
                        break
                    except OSError:
                        continue
                    at = clock.now()
                    found = unpack(data)
                    if found is None:
                        strangers += 1
                        continue
                    who, stream, phase, sequence, sent_ns = found
                    if session is None:
                        session = who
                        progress(f"hearing a sender since {datetime.now():%H:%M:%S}")
                    if who != session:
                        strangers += 1
                        continue
                    last = time.monotonic()
                    if stream == CONTROL:
                        config = (config or {}) | json.loads(data[HEADER.size:])
                        if config.get("ended") and ending is None:
                            ending = last + 1.5
                    elif stream != LOAD:
                        rows.append((stream, phase, sequence, sent_ns, at))
            now = time.monotonic()
            if ending and now > ending:
                stopped = "the sender's closing message arrived"
                break
            if last and now - last > idle:
                stopped = f"nothing arrived for {idle:g} s"
                break
            if last is None and now - began > wait:
                stopped = "nothing arrived"
                break
    except KeyboardInterrupt:
        stopped = "stopped by hand"
    finally:
        for sock in sockets:
            sock.close()
        try:
            load_seen = json.loads(load.communicate("stop\n", timeout=10)[0] or "{}")
        except (subprocess.TimeoutExpired, ValueError):
            load.kill()
            load_seen = {}
    progress(f"{len(rows)} packets arrived; stopped because {stopped}")
    return {"config": config, "rows": rows, "load": load_seen.get(str(session), {}), "stopped": stopped, "strangers": strangers,
            "received": datetime.now().isoformat(timespec="seconds")}


def receive_load(port: int, address: str, group: str) -> dict:
    import threading
    sock = listening_socket(port, address, group)
    sock.setblocking(True)
    sock.settimeout(0.3)
    stop = threading.Event()
    threading.Thread(target=lambda: (sys.stdin.readline(), stop.set()), daemon=True).start()
    seen: dict[str, dict] = {}
    while not stop.is_set():
        try:
            data = sock.recv(65535)
        except (TimeoutError, OSError):
            continue
        found = unpack(data)
        if found and found[1] == LOAD:
            now = time.perf_counter()
            s = seen.setdefault(str(found[0]), {"packets": 0, "highest": -1, "first": now, "last": now, "bytes": 0})
            s["packets"] += 1
            s["bytes"] += len(data)
            s["highest"] = max(s["highest"], found[3])
            s["last"] = now
    return {k: s | {"seconds": s["last"] - s["first"]} for k, s in seen.items()}


# ----------------------------------------------------------------------- analysing

import math  # noqa: E402

import numpy as np  # noqa: E402


@dataclass
class Stream:
    name: str
    size: int
    interval_ms: float
    voice: bool
    sent: np.ndarray             # ns, by sequence number; NaN where it never arrived
    delay: np.ndarray            # ms, clocks' difference included; NaN where it never arrived
    phase: np.ndarray            # 0 quiet, 1 loaded, by sequence number
    end_known: bool              # the sender's own count arrived
    reordered: int = 0
    duplicates: int = 0

    @property
    def lost(self) -> np.ndarray:
        return np.isnan(self.delay)

    def in_phase(self, phase: int) -> np.ndarray:
        return self.phase == phase


@dataclass
class Run:
    streams: dict[str, Stream]
    config: dict
    stopped: str
    load: dict
    drift_ppm: float = math.nan
    drift_ms: float = math.nan       # over the whole run
    start_ns: float = 0.0
    phases: list[int] = field(default_factory=lambda: [QUIET])

    @property
    def fastest(self) -> float:
        return min(float(np.nanmin(s.delay)) for s in self.streams.values() if not s.lost.all())


def lower_line(t: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """The straight line lying under every point and closest to them in total: (slope, height at t = 0).

    This is the linear-programming estimate of clock drift of Moon, Skelly and Towsley (1999); the best line is the edge
    of the lower convex hull below the mean time.
    """
    order = np.lexsort((y, t))
    hull: list[tuple[float, float]] = []
    for x, v in zip(t[order], y[order]):
        while len(hull) > 1 and (hull[-1][0] - hull[-2][0]) * (v - hull[-2][1]) <= (hull[-1][1] - hull[-2][1]) * (x - hull[-2][0]):
            hull.pop()
        if hull and hull[-1][0] == x:
            continue
        hull.append((float(x), float(v)))
    if len(hull) < 2:
        return 0.0, hull[0][1] if hull else 0.0
    middle = float(t.mean())
    for (x0, y0), (x1, y1) in zip(hull, hull[1:]):
        if x0 <= middle <= x1:
            slope = (y1 - y0) / (x1 - x0)
            return slope, y0 - slope * x0
    return 0.0, float(y.min())


def build(result: dict, remove_drift: bool = False) -> Run:
    """Sorts what arrived into streams."""
    config = result["config"]
    if not config or not result["rows"]:
        raise ValueError("nothing usable arrived: " + result["stopped"] + (" (packets came, but no message saying what they were)" if result["rows"] else ""))
    rows = np.array(result["rows"], dtype=np.int64)
    streams: dict[str, Stream] = {}
    for number, (name, (_, size, interval, voice)) in enumerate(config["streams"].items()):
        mine = rows[rows[:, 0] == number]
        told = config.get("sent", {}).get(name)
        total = told if told is not None else (int(mine[:, 2].max()) + 1 if len(mine) else 0)
        sent, delay, phase = np.full(total, np.nan), np.full(total, np.nan), np.full(total, -1)
        duplicates = reordered = 0
        highest = -1
        for _, ph, sequence, sent_ns, at in mine:
            if sequence >= total:
                continue
            if not np.isnan(delay[sequence]):
                duplicates += 1
                continue
            reordered += sequence < highest
            highest = max(highest, sequence)
            sent[sequence], delay[sequence], phase[sequence] = sent_ns, (at - sent_ns) / 1e6, ph
        split = config.get("sent_in_phase", {}).get(name)
        if split:
            phase[:split[0]], phase[split[0]:] = QUIET, LOADED
        else:                                    # take a lost packet's phase from the one before it
            current = QUIET
            for k in range(total):
                current = phase[k] = phase[k] if phase[k] >= 0 else current
        streams[name] = Stream(name, size, interval, bool(voice), sent, delay, phase, told is not None, int(reordered), duplicates)
    heard = [s for s in streams.values() if not s.lost.all()]
    run = Run(streams, config, result["stopped"], result.get("load", {}), start_ns=min(float(np.nanmin(s.sent)) for s in heard))
    if config.get("load_mbit"):
        run.phases = [QUIET, LOADED]
    most = max(heard, key=lambda s: (~s.lost).sum())
    ok = ~most.lost
    if ok.sum() >= 100:
        t = (most.sent[ok] - run.start_ns) / 1e9
        slope, _ = lower_line(t, most.delay[ok])           # ms per second
        run.drift_ppm, run.drift_ms = slope * 1000, slope * float(t.max() - t.min())
        if remove_drift:
            for s in streams.values():
                s.delay = s.delay - slope * (s.sent - run.start_ns) / 1e9
    return run


def longest_gap(lost: np.ndarray) -> int:
    best = now = 0
    for value in lost:
        now = now + 1 if value else 0
        best = max(best, now)
    return best


HEADINGS = ("stream", "sent", "lost", "lost %", "longest gap", "median above fastest", "worst 1%", "jitter", "out of order", "duplicates", "left on time %")


def rows(run: Run) -> list[tuple]:
    """One row per stream and phase.  Delays in ms above that stream's own fastest packet."""
    out = []
    for phase in run.phases:
        for s in run.streams.values():
            here = s.in_phase(phase)
            delay = s.delay[here]
            kept = delay[~np.isnan(delay)]
            if not len(kept):
                out.append((f"{s.name}, {'quiet' if phase == QUIET else 'link filled'}", len(delay), len(delay), "100.00", "-", "-", "-", "-", "-", "-", "-"))
                continue
            above = kept - np.nanmin(s.delay)
            steps = np.abs(np.diff(delay))
            sent = s.sent[here]
            gaps = np.diff(sent) / 1e6
            gaps = gaps[~np.isnan(gaps)]
            lost = int(np.isnan(delay).sum())
            out.append((f"{s.name}, {'quiet' if phase == QUIET else 'link filled'}", len(delay), lost, f"{100 * lost / len(delay):.2f}", longest_gap(np.isnan(delay)),
                        f"{np.median(above):.2f}", f"{np.percentile(above, 99):.2f}", f"{np.nanmean(steps):.2f}" if (~np.isnan(steps)).any() else "-",
                        s.reordered, s.duplicates, f"{100 * np.mean(np.abs(gaps - s.interval_ms) < 1):.1f}" if len(gaps) else "-"))
    return out


@dataclass
class Difference:
    what: str
    phase: int
    first: float
    second: float
    chance: float
    seconds: int


def sign_flip_chance(differences: np.ndarray, flips: int = 4000, seed: int = 1) -> float:
    """How often random signs give a mean at least this far from 0.  The usual paired permutation test."""
    d = differences[differences != 0]
    if not len(d):
        return 1.0
    signs = np.random.default_rng(seed).integers(0, 2, (flips, len(d)), dtype=np.int8) * 2 - 1
    reached = np.abs((signs * d).sum(axis=1)) >= abs(d.sum()) - 1e-12 * np.abs(d).sum()
    return float((reached.sum() + 1) / (flips + 1))


def compare(run: Run, first: str = "call", second: str = "look-alike") -> list[Difference]:
    """Second by second, do two streams fare differently?  Loss in %, and mean delay above the faster of their two fastest packets."""
    if first not in run.streams or second not in run.streams:
        return []
    a, b = run.streams[first], run.streams[second]
    if a.lost.all() or b.lost.all():
        return []
    floor = min(np.nanmin(a.delay), np.nanmin(b.delay))
    out = []
    for phase in run.phases:
        per = {}
        for s in (a, b):
            index = np.flatnonzero(s.in_phase(phase))
            second_of = ((index - index[0]) * s.interval_ms / 1000).astype(int) if len(index) else index
            per[s.name] = {k: s.delay[index[second_of == k]] for k in np.unique(second_of)}
        shared = sorted(set(per[a.name]) & set(per[b.name]))
        loss = np.array([[100 * np.isnan(per[s.name][k]).mean() for s in (a, b)] for k in shared])
        delay = np.array([[np.nanmean(per[s.name][k]) - floor for s in (a, b)] for k in shared
                          if not (np.isnan(per[a.name][k]).all() or np.isnan(per[b.name][k]).all())])
        for what, values in (("loss, %", loss), ("delay above fastest, ms", delay)):
            if len(values) >= 5:
                out.append(Difference(what, phase, float(values[:, 0].mean()), float(values[:, 1].mean()), sign_flip_chance(values[:, 0] - values[:, 1]), len(values)))
    return out


def matters(d: Difference) -> bool:
    """Unlikely by chance, and big enough not to be the two machines themselves (which take the packets in turn)."""
    return d.chance < 0.01 and (d.what.startswith("loss") or abs(d.first - d.second) >= 0.5)


def load_line(run: Run) -> str:
    if not run.config.get("load_mbit"):
        return ""
    sent, seen = run.config.get("load_sent"), run.load
    if not seen:
        return f"Filling traffic: {run.config['load_mbit']:g} Mbit/s was asked for; none arrived."
    rate = seen["bytes"] * 8 / 1e6 / seen["seconds"] if seen["seconds"] else 0
    total = sent if sent else seen["highest"] + 1
    asked = total * LOAD_BYTES * 8 / 1e6 / run.config["seconds"]
    return f"Filling traffic: {asked:.1f} Mbit/s left the sender ({run.config['load_mbit']:g} asked), {rate:.1f} Mbit/s arrived, {100 * (1 - seen['packets'] / total):.2f}% lost."


def notes(run: Run) -> str:
    out = [f"The receiver stopped because {run.stopped}."]
    if not all(s.end_known for s in run.streams.values()):
        out.append("The sender's closing count never arrived, so packets lost after the last one received are NOT counted.")
    if not math.isnan(run.drift_ms):
        out.append(f"Straight-line drift in the fastest packets: {run.drift_ppm:+.1f} parts per million, {run.drift_ms:+.2f} ms over the run. "
                   "That is the two clocks drifting apart, or the link's delay really ramping; a one-way test cannot tell which.")
    return "\n".join(out)


def write_csv(run: Run, path: str | Path, trust_clocks: bool = False) -> None:
    """A PingTracer-style CSV, one host per stream, for the histogram, spike and deeper analysis scripts."""
    stamp = "%Y-%m-%d %H:%M:%S.%f"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Host", "Sent", "Received", "Result", "RoundTripMs", "MeasuredMs", "PayloadBytes", "SentData", "ReceivedData"])
        for s in run.streams.values():
            if s.lost.all():
                continue
            floor = 0.0 if trust_clocks else float(np.nanmin(s.delay))
            known = np.flatnonzero(~s.lost)
            sent = np.interp(np.arange(len(s.sent)), known, s.sent[known])       # a lost packet's time is worked out from its neighbours
            for k in range(len(sent)):
                at = datetime.fromtimestamp(sent[k] / 1e9).strftime(stamp)
                if s.lost[k]:
                    writer.writerow([s.name, at, "", "TimedOut", "", "", "", "", ""])
                else:
                    value = s.delay[k] - floor
                    writer.writerow([s.name, at, datetime.fromtimestamp(sent[k] / 1e9 + s.delay[k] / 1e3).strftime(stamp), "Success", f"{value:.3f}", f"{value:.3f}", s.size, "", ""])


def figure(run: Run, title: str = "One-way link"):
    import matplotlib.pyplot as plt
    from voip_score import ACCENT, AXIS, GRID, INK, INK_2, MUTED, SERIES, SURFACE

    colours = dict(zip(run.streams, (SERIES, ACCENT, "#1baf7a", "#8a5cd0", MUTED)))
    fig, axes = plt.subplots(len(run.streams) + 1, 1, figsize=(11, 2.1 * len(run.streams) + 3), facecolor=SURFACE, sharex=True)
    height = fig.get_figheight()
    fig.subplots_adjust(left=0.08, right=0.97, top=1 - 0.95 / height, bottom=0.55 / height, hspace=0.42)
    fig.suptitle(title, x=0.08, ha="left", fontsize=13, color=INK, fontweight="bold")
    length = run.config["seconds"] * len(run.phases)
    edges = np.linspace(0, length, 61)
    top = max(float(np.nanpercentile(s.delay - np.nanmin(s.delay), 99.9)) for s in run.streams.values() if not s.lost.all())
    for ax in axes:
        ax.set_facecolor(SURFACE)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(AXIS)
        ax.grid(True, color=GRID, linewidth=0.6)
        ax.set_axisbelow(True)
        ax.tick_params(colors=INK_2, labelsize=9)
        if len(run.phases) > 1:
            ax.axvspan(run.config["seconds"], length, color=GRID, alpha=0.45, linewidth=0)
    for ax, s in zip(axes, run.streams.values()):
        ax.set_title(f"{s.name}: ms later than its fastest packet" + ("   (shaded: link filled)" if len(run.phases) > 1 else ""), loc="left", fontsize=10, color=INK)
        if not s.lost.all():
            ok = ~s.lost
            ax.plot((s.sent[ok] - run.start_ns) / 1e9, s.delay[ok] - np.nanmin(s.delay), ".", ms=2.5, color=colours[s.name], rasterized=True)
        ax.set_ylim(0, max(1.0, 1.15 * top))
    for s in run.streams.values():
        if not len(s.delay):
            continue
        when = np.arange(len(s.delay)) * s.interval_ms / 1000
        total, _ = np.histogram(when, edges)
        lost, _ = np.histogram(when[s.lost], edges)
        axes[-1].step(edges[:-1], np.where(total > 0, 100 * lost / np.maximum(total, 1), np.nan), where="post", linewidth=2, color=colours[s.name], label=s.name)
    axes[-1].set_title("Packets lost, %", loc="left", fontsize=10, color=INK)
    axes[-1].set_ylim(0, max(1.0, 1.1 * axes[-1].get_ylim()[1]))
    axes[-1].set_xlim(0, length)
    axes[-1].set_xlabel("seconds into the test", color=INK_2, fontsize=9)
    axes[-1].legend(frameon=False, fontsize=8.5, labelcolor=INK_2, loc="lower right", bbox_to_anchor=(1.0, 1.0), ncols=len(run.streams))
    return fig


# ---------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Test a link that carries traffic one way only.")
    modes = parser.add_subparsers(dest="mode", required=True)
    s = modes.add_parser("send")
    s.add_argument("to", help="the receiver's address, or a multicast or broadcast address")
    s.add_argument("--seconds", type=float, default=60)
    s.add_argument("--load-mbit", type=float, default=0, help="afterwards, the same again with this much traffic filling the link")
    s.add_argument("--via", default="", help="this machine's address to send from")
    r = modes.add_parser("receive")
    r.add_argument("--address", default="", help="this machine's address to listen on (default: all)")
    r.add_argument("--group", default="", help="multicast address, if the sender uses one")
    r.add_argument("--wait", type=float, default=600, help="seconds to wait for the sender")
    r.add_argument("--out", default="oneway.json")
    load = modes.add_parser("load")
    load.add_argument("to")
    load.add_argument("--port", type=int, default=LOAD_PORT)
    load.add_argument("--mbit", type=float, required=True)
    load.add_argument("--seconds", type=float, required=True)
    load.add_argument("--session", type=int, required=True)
    load.add_argument("--via", default="")
    rl = modes.add_parser("receive-load")
    rl.add_argument("--port", type=int, default=LOAD_PORT)
    rl.add_argument("--address", default="")
    rl.add_argument("--group", default="")
    args = parser.parse_args(argv)
    if args.mode == "load":
        print(send_load(args.to, args.port, args.mbit, args.seconds, args.session, args.via))
    elif args.mode == "receive-load":
        print(json.dumps(receive_load(args.port, args.address, args.group)))
    elif args.mode == "send":
        print(json.dumps(send(args.to, args.seconds, args.load_mbit, via=args.via), indent=1))
    else:
        result = receive(address=args.address, group=args.group, wait=args.wait)
        Path(args.out).write_text(json.dumps(result), encoding="utf-8")
        run = build(result)
        print("  ".join(HEADINGS))
        for row in rows(run):
            print("  ".join(str(v) for v in row))
        print(load_line(run) + "\n" + notes(run) + f"\nsaved {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
