#!/usr/bin/env python3
"""Tests a link that carries traffic one way only: a sender at one end, a receiver at the other, and nothing comes back.

    receiving machine:   py -3.15 oneway.py receive --out run.json
    sending machine:     py -3.15 oneway.py send 10.0.0.2 --seconds 60

Several streams are sent side by side, so they meet the link in the same moments:

    probe       64 bytes every 100 ms
    call        172 bytes every 20 ms in real voice format (RTP, G.711), on port 5004
    look-alike  the same size and rate as the call, but not in voice format and on another port

The two swap places in their 20 ms slot at random every second, so that a link with a beat of its own (time slots, say) cannot
favour one by where it falls.  Only the form and the port differ between "call" and "look-alike", so a difference between them is the link treating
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
import math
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

import numpy as np

import winjob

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


# -------------------------------------------------------------- shared by both tools


def offsets(streams: dict, seconds: int, seed: int) -> dict[str, list[float]]:
    """For each stream, how far into its interval it is sent (ms), for each second of the run.

    Streams with the same interval share it out between them and swap places at random every second.
    """
    chance = random.Random(seed)
    out: dict[str, list[float]] = {n: [] for n in streams}
    groups: dict[float, list[str]] = {}
    for name, (_, _, interval, _) in streams.items():
        groups.setdefault(interval, []).append(name)
    for _ in range(seconds):
        for interval, names in groups.items():
            order = names[:]
            chance.shuffle(order)
            for place, name in enumerate(order):
                out[name].append(interval * place / len(names))
    return out


def send_times(streams: dict, seconds: float, seed: int) -> dict[str, np.ndarray]:
    """When each packet of each stream is due, in seconds from the start."""
    places = offsets(streams, math.ceil(seconds) + 1, seed)
    out = {}
    for name, (_, _, interval, _) in streams.items():
        base = np.arange(round(seconds * 1000 / interval)) * interval / 1000
        out[name] = base + np.array(places[name])[(base + 1e-9).astype(int)] / 1000
    return out


def valid(config) -> bool:
    """Is this a message a sender would write?  Anything can arrive on an open port."""
    number = lambda v, low, high: isinstance(v, (int, float)) and not isinstance(v, bool) and low <= v <= high
    try:
        return (isinstance(config, dict) and isinstance(config["run"], str) and number(config["began_ns"], 1, 2**63) and number(config["seconds"], 0.5, 86400)
                and number(config["load_mbit"], 0, 100000) and isinstance(config["label"], str) and isinstance(config["to"], str) and number(config.get("jitter", 0), 0, 0.5)
                and 1 <= len(config["streams"]) <= 8
                and all(isinstance(n, str) and len(s) == 4 and number(s[0], 1, 65535) and number(s[1], 1, 9000) and number(s[2], 1, 60000) for n, s in config["streams"].items()))
    except (KeyError, TypeError, AttributeError):
        return False


def valid_end(end, config: dict) -> bool:
    try:
        most = {n: planned(config, n) for n in config["streams"]}
        return (end.get("ended") is True and end["run"] == config["run"] and set(end["sent"]) == set(most) and 0 <= int(end.get("load_sent", 0)) < 10**9
                and all(isinstance(v, int) and 0 <= v <= most[n] + 1 for n, v in end["sent"].items())
                and all(isinstance(v, list) and len(v) == 2 and all(isinstance(x, int) and x >= 0 for x in v) for v in end.get("sent_in_phase", {}).values())
                and all(isinstance(a, int) and isinstance(b, int) and 0 <= a and 0 <= b <= most[n] for n, gaps in end.get("unsent", {}).items() if n in most for a, b in gaps))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def parts_of(config: dict) -> int:
    return 2 if config["load_mbit"] > 0 else 1


def planned(config: dict, name: str) -> int:
    return round(config["seconds"] * 1000 / config["streams"][name][2]) * parts_of(config)


def ports_free(ports, address: str = "") -> None:
    """Raises if another program, such as a receiver left running, holds one of these ports and would take the traffic."""
    for port in ports:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            try:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):          # Windows only; elsewhere a plain bind already refuses
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                sock.bind((address, port))
            except OSError as why:
                raise RuntimeError(f"UDP port {port} cannot be used here ({why.strerror}). Another receiver is probably still running: restart its kernel, or end mgen.exe.") from None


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
    parts = 2 if load_mbit > 0 else 1
    sent = {name: 0 for name in streams}
    in_phase = {name: [0, 0] for name in streams}
    failed = 0
    config = {"run": f"{session:x}", "began_ns": clock.now(), "streams": {n: list(s) for n, s in streams.items()}, "seconds": seconds, "load_mbit": load_mbit,
              "load_bytes": LOAD_BYTES, "label": label[:60], "to": to, "session": str(session), "began": datetime.now().isoformat(timespec="seconds")}

    def control(message: dict) -> None:
        body = HEADER.pack(MAGIC, session, CONTROL, 0, 0, clock.now()) + json.dumps(message).encode()
        try:
            sock.sendto(body, (to, control_port))
        except OSError:
            pass

    load = None
    try:
        for _ in range(5):
            control(config)
            time.sleep(0.1)
        begin = time.perf_counter() + 1.5
        if parts == 2:          # started now, so that it is ready and waiting when the second part begins
            load = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "load", to, "--mbit", str(load_mbit), "--seconds", str(seconds), "--session", str(session),
                                     "--port", str(load_port), "--via", via, "--at", repr(begin + seconds)], stdout=subprocess.PIPE, text=True)
            winjob.tie(load)
        names = list(streams)
        one = send_times(streams, seconds, session)
        due = {n: np.concatenate([one[n] + part * seconds for part in range(parts)]) for n in names}
        order = sorted((float(when), k, n >= len(one[name])) for k, name in enumerate(names) for n, when in enumerate(due[name]))
        next_control = begin + 1
        progress(f"sending to {to}: {', '.join(streams)} for {seconds:g} s" + (f", then {seconds:g} s more with {load_mbit:g} Mbit/s beside them" if parts == 2 else ""))
        for when, k, loaded in order:
            name = names[k]
            port, size, _, voice = streams[name]
            wait_until(begin + when)
            phase = LOADED if loaded else QUIET
            try:
                sock.sendto(packet(session, k, phase, sent[name], clock.now(), size, voice), (to, port))
                sent[name] += 1
                in_phase[name][phase] += 1
            except OSError:
                failed += 1                     # never left this machine: not a loss on the link, so no number is used up
            if begin + when >= next_control:
                control(config)
                next_control += random.uniform(0.6, 1.8)      # irregular, so that it cannot put a rhythm of its own into the delays
        load_sent = 0
        if load:
            winjob.wait(load, 60)
            load_sent = int(load.stdout.read().strip() or 0)
        time.sleep(0.5)
        for _ in range(closing):
            control({"run": config["run"], "ended": True, "sent": sent, "sent_in_phase": in_phase, "load_sent": load_sent})
            time.sleep(0.1)
    finally:
        winjob.stop(load)
        sock.close()
    if failed:
        progress(f"{failed} packet(s) could not leave this machine (no route, or the network is down); they are not counted as sent")
    return config | {"sent": sent, "sent_in_phase": in_phase, "load_sent": load_sent, "could_not_send": failed}


def send_load(to: str, port: int, mbit: float, seconds: float, session: int, via: str = "", at: float = 0) -> int:
    sock, clock = sending_socket(to, via), Clock()
    per_second = mbit * 1e6 / 8 / LOAD_BYTES
    if at:
        wait_until(at)               # the steady counter is the same in every process on this PC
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
    """Listens, sends nothing, and returns everything that arrived from the newest sender heard."""
    ports = [s[0] for s in STREAMS.values()] if ports is None else list(ports)
    everything = [control_port, *ports]
    ports_free([*everything, load_port], "" if group else address)
    clock, chooser = Clock(), selectors.DefaultSelector()
    sockets = [listening_socket(p, address, group) for p in everything]
    for sock in sockets:
        chooser.register(sock, selectors.EVENT_READ)
    # The filling traffic goes to its own process, so reading it does not delay the time stamps here.
    load = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "receive-load", "--port", str(load_port), "--address", address, "--group", group],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    winjob.tie(load)
    progress(f"listening on UDP {', '.join(str(p) for p in (*everything, load_port))}; waiting up to {wait:g} s for the sender")
    config, session, strangers = None, None, 0
    heard: dict[int, list] = {}          # rows by session; only a session that announces itself properly is used
    began, last, ending = time.monotonic(), None, None
    load_seen: dict = {}
    stopped = "nothing arrived"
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
                    if stream == CONTROL:
                        try:
                            said = json.loads(data[HEADER.size:])
                        except ValueError:
                            strangers += 1
                            continue
                        if valid(said) and who != session and (config is None or said["began_ns"] > config["began_ns"]):
                            progress(f"{'hearing a sender' if session is None else 'the sender was started again: earlier packets are set aside'}, {datetime.now():%H:%M:%S}")
                            session, config, ending = who, said, None
                        elif who == session and config and valid_end(said, config):
                            config = config | said
                            ending = ending or time.monotonic() + 3
                        elif who != session:
                            strangers += 1
                        if who == session:
                            last = time.monotonic()
                    elif stream != LOAD and (who in heard or len(heard) < 8):
                        heard.setdefault(who, []).append((stream, phase, sequence, sent_ns, at))
                        if who == session:
                            last = time.monotonic()
            now = time.monotonic()
            if ending and now > ending:
                stopped = "the sender's closing message arrived"
                break
            if last and now - last > idle:
                stopped = f"nothing arrived for {idle:g} s"
                break
            if last is None and now - began > wait:
                break
    except KeyboardInterrupt:
        stopped = "stopped by hand"
    except Exception as why:              # keep what was recorded, whatever happened
        stopped = f"of an error: {why!r}"
    finally:
        for sock in sockets:
            sock.close()
        try:
            load_seen = json.loads(load.communicate("stop\n", timeout=10)[0] or "{}")
        except (subprocess.TimeoutExpired, ValueError):
            pass
        winjob.stop(load)
    rows = heard.get(session, [])
    strangers += sum(len(v) for k, v in heard.items() if k != session)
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
    numbers: dict[str, set] = {}
    ending = None
    while ending is None or time.monotonic() < ending:          # after "stop", empty what is still waiting in the socket
        if stop.is_set() and ending is None:
            ending = time.monotonic() + 2
        try:
            data = sock.recv(65535)
        except TimeoutError:
            if ending is not None:
                break
            continue
        except OSError:
            continue
        found = unpack(data)
        if found and found[1] == LOAD and (str(found[0]) in seen or len(seen) < 8):
            now, who = time.perf_counter(), str(found[0])
            s = seen.setdefault(who, {"packets": 0, "highest": -1, "first": now, "last": now, "bytes": 0})
            if found[3] in numbers.setdefault(who, set()):
                continue                    # a duplicate is not one more arrival
            numbers[who].add(found[3])
            s["packets"] += 1
            s["bytes"] += len(data)
            s["highest"] = max(s["highest"], found[3])
            s["last"] = now
    return {k: s | {"seconds": s["last"] - s["first"]} for k, s in seen.items()}


# ----------------------------------------------------------------------- analysing

ABSENT = -9                      # a packet the sender planned but did not send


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
        """Sent and never arrived."""
        return np.isnan(self.delay) & (self.phase != ABSENT)

    @property
    def arrived(self) -> np.ndarray:
        return ~np.isnan(self.delay)

    def sent_at(self) -> np.ndarray:
        """When each packet was sent, ns.  A lost packet's time is worked out from its neighbours, or, at the ends, from its number."""
        known, index = np.flatnonzero(self.arrived), np.arange(len(self.sent))
        if not len(known):
            return np.full(len(index), np.nan)
        return np.interp(index, known, self.sent[known]) + (np.minimum(index - known[0], 0) + np.maximum(index - known[-1], 0)) * self.interval_ms * 1e6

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
    warnings: list[str] = field(default_factory=list)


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
    told_all = config.get("sent")
    data = np.array([row for row in result["rows"] if row[3] >= config["began_ns"] - 10**6 and row[0] < len(config["streams"])], dtype=np.int64).reshape(-1, 5)
    warnings = []
    highest = {n: int(data[data[:, 0] == k, 2].max(initial=-1)) for k, n in enumerate(config["streams"])}
    covered = max((highest[n] + 1) * s[2] for n, s in config["streams"].items())         # ms of run that something arrived from
    streams: dict[str, Stream] = {}
    for number, (name, (_, size, interval, voice)) in enumerate(config["streams"].items()):
        mine = data[data[:, 0] == number]
        most = planned(config, name)
        told = None if told_all is None else told_all[name]
        wild = mine[:, 2] >= most + 1
        if wild.any():
            warnings.append(f"{name}: {int(wild.sum())} packet(s) had numbers beyond anything planned and were left out")
            mine = mine[~wild]
            highest[name] = int(mine[:, 2].max(initial=-1))
        if told is None:
            total = min(most, max(highest[name] + 1, int(covered / interval)))
        else:
            total = max(told, highest[name] + 1)
            if highest[name] + 1 > told:
                warnings.append(f"{name}: the sender says it sent {told}, but number {highest[name]} arrived; counting {total}")
        sent, delay, phase = np.full(total, np.nan), np.full(total, np.nan), np.full(total, -1)
        duplicates = reordered = 0
        top = -1
        for _, ph, sequence, sent_ns, at in mine:
            if sequence >= total:
                continue
            if not np.isnan(delay[sequence]):
                duplicates += 1
                continue
            reordered += sequence < top
            top = max(top, sequence)
            sent[sequence], delay[sequence], phase[sequence] = sent_ns, (at - sent_ns) / 1e6, ph
        split = config.get("sent_in_phase", {}).get(name)          # the sender knows; what is guessed at arrival may be a few packets out
        if split and sum(split) == total:
            phase[:split[0]], phase[split[0]:] = QUIET, LOADED
        else:                                    # a lost packet's part is worked out from its number
            half = most // parts_of(config)
            unknown = phase < 0
            phase[unknown] = np.where(np.arange(total)[unknown] < half, QUIET, LOADED)
        for start, length in config.get("unsent", {}).get(name, []):
            never = np.arange(start, min(start + length, total))
            phase[never[np.isnan(delay[never])]] = ABSENT
        streams[name] = Stream(name, size, interval, bool(voice), sent, delay, phase, told is not None, int(reordered), duplicates)
    heard = [s for s in streams.values() if s.arrived.any()]
    if not heard:
        raise ValueError("nothing usable arrived: every packet was from an earlier run")
    run = Run(streams, config, result["stopped"], result.get("load", {}), start_ns=min(float(np.nanmin(s.sent)) for s in heard), warnings=warnings)
    if config["load_mbit"]:
        run.phases = [QUIET, LOADED]
    if abs(result.get("clock_moved_ms", 0)) > 0.5:
        warnings.append(f"this machine's clock moved by {result['clock_moved_ms']:+.1f} ms against its steady counter during the run, which looks like a change of delay")
    if abs(config.get("clock_moved_ms", 0)) > 0.5:
        warnings.append(f"the sender's clock moved by {config['clock_moved_ms']:+.1f} ms against its steady counter during the run, which looks like a change of delay")
    # Only the quiet part: filling a link raises even the fastest packets, which is not drift.
    best = max(heard, key=lambda s: int((s.arrived & s.in_phase(QUIET)).sum()))
    ok = best.arrived & best.in_phase(QUIET)
    if ok.sum() >= 100:
        seconds = (best.sent[ok] - run.start_ns) / 1e9
        slope, _ = lower_line(seconds, best.delay[ok])           # ms per second
        run.drift_ppm, run.drift_ms = slope * 1000, slope * float(seconds.max() - seconds.min())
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
            if not len(delay):
                out.append((f"{s.name}, {'quiet' if phase == QUIET else 'link filled'}", 0, "-", "-", "-", "-", "-", "-", "-", "-", "-"))
                continue
            if not len(kept):
                out.append((f"{s.name}, {'quiet' if phase == QUIET else 'link filled'}", len(delay), len(delay), "100.00", len(delay), "-", "-", "-", "-", "-", "-"))
                continue
            above = kept - np.nanmin(s.delay)
            steps = np.abs(np.diff(delay))
            sent = s.sent[here]
            spread = run.config.get("jitter", 0) * s.interval_ms          # MGEN moves each packet about on a steady grid, on purpose
            gaps = np.diff(sent) / 1e6
            if spread:
                place = sent / 1e6 - np.flatnonzero(here) * s.interval_ms
                gaps = place - np.nanmedian(place) + s.interval_ms
            gaps = gaps[~np.isnan(gaps)]
            lost = int(np.isnan(delay).sum())
            out.append((f"{s.name}, {'quiet' if phase == QUIET else 'link filled'}", len(delay), lost, f"{100 * lost / len(delay):.2f}", longest_gap(np.isnan(delay)),
                        f"{np.median(above):.2f}", f"{np.percentile(above, 99):.2f}", f"{np.nanmean(steps):.2f}" if (~np.isnan(steps)).any() else "-",
                        s.reordered, s.duplicates, f"{100 * np.mean(np.abs(gaps - s.interval_ms) < 1 + spread):.1f}" if len(gaps) else "-"))
    return out


@dataclass
class Difference:
    what: str
    phase: int
    first: float
    second: float
    chance: float
    seconds: int
    alike: float           # how alike one second's difference is to the next's (lag-1 correlation); far above 0 means fewer independent looks


def sign_flip_chance(differences: np.ndarray, block: int | None = None) -> float:
    """How often random signs give a mean at least this far from 0: the paired permutation test, done exactly.

    Seconds near each other are alike on most links, so signs are flipped for whole blocks of them: about ten blocks in a run.
    """
    d = np.asarray(differences, dtype=float)
    if not len(d) or not d.any():
        return 1.0
    block = max(1, len(d) // 10) if block is None else block
    sums = np.array([d[k:k + block].sum() for k in range(0, len(d), block)])
    if len(sums) > 1 and len(d) % block and len(sums) > len(d) // block:      # a short last block joins the one before
        sums = np.append(sums[:-2], sums[-2] + sums[-1])
    totals = np.zeros(1)
    for value in sums:
        totals = np.concatenate([totals + value, totals - value])
    return float((np.abs(totals) >= abs(sums.sum()) - 1e-9 * np.abs(sums).sum()).mean())


def compare(run: Run, first: str = "call", second: str = "look-alike") -> list[Difference]:
    """Second by second, do two streams fare differently?  Loss in %, and mean delay above the faster of their two fastest packets."""
    if first not in run.streams or second not in run.streams:
        return []
    a, b = run.streams[first], run.streams[second]
    floor = min((float(np.nanmin(s.delay)) for s in (a, b) if s.arrived.any()), default=math.nan)
    out = []
    for phase in run.phases:
        per = {}
        for s in (a, b):
            index = np.flatnonzero(s.in_phase(phase))
            times = s.sent_at()[index]
            second_of = (index * s.interval_ms / 1000 + 1e-9).astype(int) if np.isnan(times).any() else np.maximum((times - run.start_ns) / 1e9, 0).astype(int)
            per[s.name] = {int(k): s.delay[index[second_of == k]] for k in np.unique(second_of)}
        shared = sorted(set(per[a.name]) & set(per[b.name]))
        loss = np.array([[100 * np.isnan(per[s.name][k]).mean() for s in (a, b)] for k in shared]).reshape(-1, 2)
        delay = np.array([[np.nanmean(per[s.name][k]) - floor for s in (a, b)] for k in shared
                          if not (np.isnan(per[a.name][k]).all() or np.isnan(per[b.name][k]).all())]).reshape(-1, 2)
        for what, values in (("loss, %", loss), ("delay above fastest, ms", delay)):
            if len(values) >= 10:
                d = values[:, 0] - values[:, 1]
                alike = float(np.corrcoef(d[:-1], d[1:])[0, 1]) if d[:-1].std() > 0 and d[1:].std() > 0 else 0.0
                out.append(Difference(what, phase, float(values[:, 0].mean()), float(values[:, 1].mean()), sign_flip_chance(d), len(values), alike))
    return out


def matters(d: Difference) -> bool:
    """Unlikely by chance (1 in 400, as up to four comparisons are made in a run) and big enough not to be the two machines.

    0.5 ms and half a percent are choices, not derived: below them the two machines themselves can make the difference.
    """
    return d.chance < 0.0025 and abs(d.first - d.second) >= 0.5


def load_line(run: Run) -> str:
    if not run.config.get("load_mbit"):
        return ""
    sent, seen = run.config.get("load_sent"), run.load
    if not seen:
        return f"Filling traffic: {run.config['load_mbit']:g} Mbit/s was asked for; none arrived."
    rate = seen["bytes"] * 8 / 1e6 / seen["seconds"] if seen["seconds"] else 0
    total = max(sent or 0, seen["highest"] + 1)
    asked = total * LOAD_BYTES * 8 / 1e6 / run.config["seconds"]
    return f"Filling traffic: {asked:.1f} Mbit/s left the sender ({run.config['load_mbit']:g} asked), {rate:.1f} Mbit/s arrived, {100 * (1 - seen['packets'] / total):.2f}% lost."


def notes(run: Run) -> str:
    out = [f"The receiver stopped because {run.stopped}.", *(f"WARNING: {w}." for w in run.warnings)]
    never = {s.name: int((s.phase == ABSENT).sum()) for s in run.streams.values()}
    if any(never.values()):
        out.append("Planned but never sent, so not counted as lost: " + ", ".join(f"{n} {k}" for n, k in never.items() if k) + ".")
    if not all(s.end_known for s in run.streams.values()):
        out.append("The sender's closing count never arrived, so packets lost after the last one received are NOT counted.")
    if not math.isnan(run.drift_ms):
        out.append(f"Straight-line drift in the fastest packets{' of the quiet part' if len(run.phases) > 1 else ''}: {run.drift_ppm:+.1f} parts per million, {run.drift_ms:+.2f} ms over it. "
                   "That is the two clocks drifting apart, or the link's delay really ramping; a one-way test cannot tell which.")
    return "\n".join(out)


def write_csv(run: Run, path: str | Path, trust_clocks: bool = False) -> None:
    """A PingTracer-style CSV, one host per stream, for the histogram, spike and deeper analysis scripts."""
    stamp = "%Y-%m-%d %H:%M:%S.%f"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Host", "Sent", "Received", "Result", "RoundTripMs", "MeasuredMs", "PayloadBytes", "SentData", "ReceivedData"])
        for s in run.streams.values():
            if not s.arrived.any():
                continue
            floor = 0.0 if trust_clocks else float(np.nanmin(s.delay))
            sent = s.sent_at()
            for k in np.flatnonzero(s.phase != ABSENT):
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
    top = max(float(np.nanpercentile(s.delay - np.nanmin(s.delay), 99.9)) for s in run.streams.values() if s.arrived.any())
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
        if s.arrived.any():
            ok = s.arrived
            ax.plot((s.sent[ok] - run.start_ns) / 1e9, s.delay[ok] - np.nanmin(s.delay), ".", ms=2.5, color=colours[s.name], rasterized=True)
        ax.set_ylim(0, max(1.0, 1.15 * top))
    for s in run.streams.values():
        if not len(s.delay):
            continue
        when = (s.sent_at() - run.start_ns) / 1e9 if s.arrived.any() else np.arange(len(s.delay)) * s.interval_ms / 1000
        total, _ = np.histogram(when[s.phase != ABSENT], edges)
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
    load.add_argument("--at", type=float, default=0)
    rl = modes.add_parser("receive-load")
    rl.add_argument("--port", type=int, default=LOAD_PORT)
    rl.add_argument("--address", default="")
    rl.add_argument("--group", default="")
    args = parser.parse_args(argv)
    if args.mode == "load":
        print(send_load(args.to, args.port, args.mbit, args.seconds, args.session, args.via, args.at))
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
