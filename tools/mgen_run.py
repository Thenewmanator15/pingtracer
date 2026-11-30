#!/usr/bin/env python3
"""Runs the one-way link test with MGEN (US Naval Research Laboratory) as sender and receiver, and reads its log.

    receiving machine:   py -3.15 mgen_run.py receive --out run.json
    sending machine:     py -3.15 mgen_run.py send 10.0.0.2 --seconds 60

The result has the same shape as oneway.py's, so oneway.py's tables, comparison and pictures work on it.  MGEN sends the same
sizes and rates on the same ports as oneway.py.  It puts its own header in every packet, not RTP, so its "call" and "look-alike"
differ by port only; use oneway.py itself to compare real voice format with a look-alike.

Each stream is one MGEN flow with MGEN's JITTER pattern at 0.49: each packet leaves at a random moment within its own interval
(MGEN keeps a steady grid and moves each packet up to 49% of the interval either side).  Every stream starts at the same moment, so
all fall the same way across any time slots the link has, and none is favoured by where it falls.  (Many short flows, one a
second, were tried: MGEN sent some of them 30 s late.)  What is called lost is worked out from MGEN's own log of what it sent.

mgen.exe here is NRL's MGEN 5.1.1 built by build_mgen.py with changes; see there.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import oneway
import winjob

_HERE = Path(__file__).resolve().parent
DEFAULT_MGEN = next((c for c in (_HERE.parent / "mgen" / "mgen.exe", _HERE.parent / "dist" / "link-test-tools" / "mgen" / "mgen.exe") if c.exists()),
                    _HERE.parent / "dist" / "third-party" / "mgen" / "built" / "mgen.exe")
CONTROL_FLOW, END_FLOW, LOAD_FLOW = 90, 91, 95
JITTER = 0.49                    # each packet is moved from its place on the grid by up to this much of the interval, either way
LOAD_BYTES = 1200
MOST_GAPS = 25                   # how many unsent stretches fit in the closing message
RECV = re.compile(r"^(\d+)\.(\d{6}) RECV proto>UDP flow>(\d+) seq>(\d+) src>(\S+) dst>(\S+) sent>(\d+)\.(\d{6}) size>(\d+)(?:.* data>\d+:([0-9A-Fa-f]+))?")
SEND = re.compile(r"^([0-9.]+) SEND proto>UDP flow>(\d+) seq>(\d+) ")


def adapter(address: str) -> str:
    """The identifier Windows gives the network adapter that has this address, which is what MGEN asks for."""
    import winreg
    root = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as interfaces:
        for k in range(winreg.QueryInfoKey(interfaces)[0]):
            name = winreg.EnumKey(interfaces, k)
            with winreg.OpenKey(interfaces, name) as one:
                for value in ("DhcpIPAddress", "IPAddress"):
                    try:
                        held = winreg.QueryValueEx(one, value)[0]
                    except OSError:
                        continue
                    if address in ([held] if isinstance(held, str) else held):
                        return name.upper()
    raise ValueError(f"no network adapter on this machine has the address {address}")


def parse(line: str) -> tuple | None:
    """(flow, sequence, sent ns, received ns, size, source host, destination host, data) from one line of MGEN's log."""
    m = RECV.match(line)
    if not m:
        return None
    at, sent = int(m[1]) * 10**9 + int(m[2]) * 1000, int(m[7]) * 10**9 + int(m[8]) * 1000
    host = lambda text: text.rsplit("/", 1)[0]
    return int(m[3]), int(m[4]), sent, at, int(m[9]), host(m[5]), host(m[6]), bytes.fromhex(m[10]) if m[10] and len(m[10]) % 2 == 0 else b""


def sent_log(path: Path) -> dict[int, dict[int, float]]:
    """When each packet of each flow left, by MGEN's own transmit log."""
    out: dict[int, dict[int, float]] = {}
    if path.exists():
        for line in path.read_text(errors="replace").splitlines():
            m = SEND.match(line)
            if m:
                out.setdefault(int(m[2]), {})[int(m[3])] = float(m[1])
    return out


def stretches(numbers: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for n in numbers:
        if out and n == out[-1][0] + out[-1][1]:
            out[-1][1] += 1
        else:
            out.append([n, 1])
    return out


def _start(command: list, log: Path) -> subprocess.Popen:
    with open(log, "wb") as out:
        process = subprocess.Popen([str(c) for c in command], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
    winjob.tie(process)
    return process


class _Clock:
    """Watches whether Windows' clock, which MGEN stamps its packets with, moves against the steady counter."""

    def __init__(self) -> None:
        self.start, self.most = time.time_ns() - time.perf_counter_ns(), 0.0

    def look(self) -> None:
        moved = (time.time_ns() - time.perf_counter_ns() - self.start) / 1e6
        if abs(moved) > abs(self.most):
            self.most = moved


def send(to: str, seconds: float = 60, load_mbit: float = 0, streams: dict | None = None, via: str = "", control_port: int = oneway.CONTROL_PORT,
         load_port: int = oneway.LOAD_PORT, label: str = "", progress=print, closing: int = 20, mgen: Path = DEFAULT_MGEN) -> dict:
    streams = oneway.STREAMS if streams is None else streams
    streams = {n: (p, size, ms, False) for n, (p, size, ms, _) in streams.items()}
    if via and not oneway.is_group(to):
        raise ValueError('MGEN can only choose which adapter to send from for a multicast address. Clear ONEWAY_FROM, or use ONEWAY_TOOL = "oneway".')
    parts = 2 if load_mbit > 0 else 1
    total_seconds = seconds * parts
    planned = {n: round(seconds * 1000 / s[2]) * parts for n, s in streams.items()}
    load_sent = round(load_mbit * 1e6 / 8 / LOAD_BYTES * seconds)
    run = f"{random.getrandbits(48):x}"
    config = {"tool": "MGEN", "run": run, "began_ns": time.time_ns(), "streams": {n: list(s) for n, s in streams.items()}, "seconds": seconds, "load_mbit": load_mbit,
              "jitter": JITTER, "load_bytes": LOAD_BYTES, "label": label[:60], "to": to, "began": datetime.now().isoformat(timespec="seconds")}
    more = (f" INTERFACE {adapter(via)}" if via else "") + (" TTL 16" if oneway.is_group(to) else "")
    start, finish = 1.0, 1.0 + total_seconds
    size = lambda body: max(64 + len(body), 128)
    pack = lambda message: json.dumps(message, separators=(",", ":")).encode()
    first = pack(config)
    if len(first) > 900:
        raise ValueError("too many streams to describe in one message")
    lines = [f"{start:.1f} ON {k} UDP DST {to}/{port} JITTER [{1000 / ms:.6f} {nbytes} {JITTER}]{more} COUNT {planned[name]},off"
             for k, (name, (port, nbytes, ms, _)) in enumerate(streams.items(), 1)]
    late = 3.0 + 0.1 * total_seconds                 # if MGEN runs late, let it finish rather than cut packets off
    progress(f"MGEN sending to {to}: {', '.join(streams)} for {seconds:g} s" + (f", then {seconds:g} s more with {load_mbit:g} Mbit/s beside them" if parts == 2 else ""))
    process = load = control = None
    clock = _Clock()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        work = Path(folder)
        (work / "control.mgn").write_text(f"0.0 ON {CONTROL_FLOW} UDP DST {to}/{control_port} POISSON [2.0 {size(first)}]{more} DATA [{first.hex()}]\n")
        (work / "send.mgn").write_text("\n".join(lines) + "\n")
        try:
            # Three MGENs, so that neither the messages about the run nor filling the link disturbs the timing of the streams.
            control = _start([mgen, "ipv4", "epochtimestamp", "nolog", "input", work / "control.mgn"], work / "control_said.txt")
            process = _start([mgen, "ipv4", "epochtimestamp", "precise", "on", "txlog", "flush", "txbuffer", 1000000, "input", work / "send.mgn", "output", work / "sent.drc"], work / "said.txt")
            if load_sent:
                (work / "load.mgn").write_text(f"{start + seconds:.3f} ON {LOAD_FLOW} UDP DST {to}/{load_port} PERIODIC [{load_sent / seconds:.4f} {LOAD_BYTES}]{more} COUNT {load_sent},off\n")
                load = _start([mgen, "ipv4", "epochtimestamp", "precise", "on", "txlog", "txbuffer", 4000000, "input", work / "load.mgn", "output", work / "load.drc"], work / "load_said.txt")
            end = time.monotonic() + finish + late
            while any(p is not None and p.poll() is None for p in (process, load)) and time.monotonic() < end:
                time.sleep(0.1)
                clock.look()
        finally:
            overran = process is not None and process.poll() is None
            winjob.stop(process, load, control)
        log, load_log = sent_log(work / "sent.drc"), sent_log(work / "load.drc")
        begun = min((when for k in range(1, len(streams) + 1) for when in log.get(k, {}).values()), default=0.0)
        unsent, really, in_phase = {}, {}, {}
        for k, name in enumerate(streams, 1):
            left = {q: when for q, when in log.get(k, {}).items() if q < planned[name]}
            really[name] = len(left)
            unsent[name] = stretches([q for q in range(planned[name]) if q not in left])
            quiet = planned[name] if parts == 1 else next((q for q in sorted(left) if left[q] >= begun + seconds), planned[name])
            in_phase[name] = [quiet, planned[name] - quiet]
        load_really = len(load_log.get(LOAD_FLOW, ()))
        few = sum(len(v) for v in unsent.values()) <= MOST_GAPS
        ended = {"run": run, "ended": True, "sent": planned, "sent_in_phase": in_phase,
                 "load_sent": load_really, "clock_moved_ms": round(clock.most, 2), "unsent": {n: v for n, v in unsent.items() if v} if few else {}}
        never = sum(b for v in unsent.values() for _, b in v)
        if closing and few:              # only now, so that it carries what MGEN's own log says was sent, not what was planned
            last = pack(ended)
            (work / "end.mgn").write_text(f"0.0 ON {END_FLOW} UDP DST {to}/{control_port} PERIODIC [10.0 {size(last)}]{more} DATA [{last.hex()}] COUNT {closing},off\n")
            closer = _start([mgen, "ipv4", "epochtimestamp", "nolog", "input", work / "end.mgn"], work / "end_said.txt")
            try:
                winjob.wait(closer, closing / 10 + 10)
            finally:
                winjob.stop(closer)
        trouble = [x.strip() for x in (work / "said.txt").read_text(errors="replace").splitlines() if "rror" in x]
    if trouble:
        progress(f"MGEN reported {len(trouble)} problem(s) sending; the first: {trouble[0]}")
    if overran:
        progress("Note: MGEN had not finished well after it should have, and was stopped.")
    if never and few:
        progress(f"Note: {never} packet(s) planned were never sent. The receiver was told which, so they are not counted as lost.")
    elif never:
        progress(f"WARNING: {never} packet(s) planned were never sent, in too many places to tell the receiver. No closing message was sent: do not use this run's loss figures.")
    return config | {"sent": really, "sent_in_phase": in_phase, "load_sent": load_really, "could_not_send": never}


def receive(ports=None, address: str = "", group: str = "", wait: float = 600, idle: float = 20, control_port: int = oneway.CONTROL_PORT,
            load_port: int = oneway.LOAD_PORT, progress=print, mgen: Path = DEFAULT_MGEN) -> dict:
    ports = [s[0] for s in oneway.STREAMS.values()] if ports is None else list(ports)
    everything = [control_port, *ports]
    oneway.ports_free([*everything, load_port])
    via = f" INTERFACE {adapter(address)}" if group and address else ""
    join = lambda these: [x for p in these if group for x in ("event", f"JOIN {group}{via} PORT {p}")]
    wanted = group or address                # what packets must have been addressed to; MGEN itself listens on every address
    config: dict | None = None
    source, strangers, stopped = "", 0, "nothing arrived"
    raw: list[tuple] = []
    seen: dict = {}
    main = load = None
    clock = _Clock()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        work = Path(folder)
        base = [mgen, "ipv4", "epochtimestamp", "rxbuffer", 8000000, "flush"]
        try:
            main = _start([*base, "event", "LISTEN UDP " + ",".join(map(str, everything)), *join(everything), "output", work / "main.drc"], work / "said.txt")
            load = _start([*base, "event", f"LISTEN UDP {load_port}", *join([load_port]), "output", work / "load.drc"], work / "load_said.txt")
            time.sleep(1)
            for process, said in ((main, "said.txt"), (load, "load_said.txt")):
                text = (work / said).read_text(errors="replace")
                if process.poll() is not None or "rror" in text:
                    raise RuntimeError(f"MGEN could not listen: {text.strip()[-300:]}")
            progress(f"MGEN listening on UDP {', '.join(map(str, [*everything, load_port]))}; waiting up to {wait:g} s for the sender")
            began, last, ending, left = time.monotonic(), None, None, ""
            try:
                with open(work / "main.drc", encoding="utf-8", errors="replace") as log:
                    while True:
                        *lines, left = (left + log.read()).split("\n")
                        for line in lines:
                            found = parse(line)
                            if not found:
                                continue
                            flow, sequence, sent_ns, at, _, host, to, data = found
                            if wanted and to != wanted:
                                strangers += 1
                                continue
                            if flow in (CONTROL_FLOW, END_FLOW):
                                try:
                                    said = json.loads(data)
                                except ValueError:
                                    strangers += 1
                                    continue
                                if oneway.valid(said) and (config is None or (said["run"] != config["run"] and said["began_ns"] > config["began_ns"])):
                                    progress(f"{'hearing a sender' if config is None else 'the sender was started again: earlier packets are set aside'}, {datetime.now():%H:%M:%S}")
                                    config, source, ending = said, host, None
                                    last = time.monotonic()
                                elif config and host == source and oneway.valid_end(said, config):
                                    config = config | said
                                    ending = ending or time.monotonic() + 3
                                elif config and host == source and isinstance(said, dict) and said.get("run") == config["run"]:
                                    last = time.monotonic()
                                else:
                                    strangers += 1
                            else:
                                raw.append((host, flow, sequence, sent_ns, at))
                                if host == source:
                                    last = time.monotonic()
                        clock.look()
                        now = time.monotonic()
                        if ending and now > ending:
                            stopped = "the sender's closing message arrived"
                            break
                        if last and now - last > idle:
                            stopped = f"nothing arrived for {idle:g} s"
                            break
                        if last is None and now - began > wait:
                            break
                        if main.poll() is not None:
                            stopped = f"MGEN ended by itself (code {main.returncode})"
                            break
                        time.sleep(0.2)
            except KeyboardInterrupt:
                stopped = "stopped by hand"
            except Exception as why:              # keep what was recorded, whatever happened
                stopped = f"of an error: {why!r}"
        finally:
            winjob.stop(main, load)
        rows = []
        if config:
            names = list(config["streams"])
            for host, flow, sequence, sent_ns, at in raw:
                if host != source or not 1 <= flow <= len(names):
                    strangers += 1
                    continue
                half = oneway.planned(config, names[flow - 1]) // oneway.parts_of(config)
                rows.append([flow - 1, oneway.QUIET if sequence < half else oneway.LOADED, sequence, sent_ns, at])
            numbers: set[int] = set()
            size = 0
            first = final = None
            for line in (work / "load.drc").read_text(errors="replace").splitlines() if (work / "load.drc").exists() else ():
                found = parse(line)
                if found and found[0] == LOAD_FLOW and found[5] == source and found[2] >= config["began_ns"] and found[1] not in numbers:
                    numbers.add(found[1])
                    size += found[4]
                    first, final = found[3] if first is None else first, found[3]
            if numbers:
                seen = {"packets": len(numbers), "highest": max(numbers), "bytes": size, "seconds": (final - first) / 1e9}
    progress(f"{len(rows)} packets arrived; stopped because {stopped}")
    return {"config": config, "rows": rows, "load": seen, "stopped": stopped, "strangers": strangers, "clock_moved_ms": round(clock.most, 2),
            "received": datetime.now().isoformat(timespec="seconds")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Test a one-way link with MGEN.")
    modes = parser.add_subparsers(dest="mode", required=True)
    s = modes.add_parser("send")
    s.add_argument("to")
    s.add_argument("--seconds", type=float, default=60)
    s.add_argument("--load-mbit", type=float, default=0)
    s.add_argument("--via", default="")
    r = modes.add_parser("receive")
    r.add_argument("--address", default="")
    r.add_argument("--group", default="")
    r.add_argument("--wait", type=float, default=600)
    r.add_argument("--out", default="mgen.json")
    args = parser.parse_args(argv)
    if args.mode == "send":
        print(json.dumps(send(args.to, args.seconds, args.load_mbit, via=args.via), indent=1))
        return 0
    result = receive(address=args.address, group=args.group, wait=args.wait)
    Path(args.out).write_text(json.dumps(result), encoding="utf-8")
    run = oneway.build(result)
    for row in (oneway.HEADINGS, *oneway.rows(run)):
        print("  ".join(str(v) for v in row))
    print(oneway.load_line(run) + "\n" + oneway.notes(run))
    return 0


if __name__ == "__main__":
    sys.exit(main())
