#!/usr/bin/env python3
"""Reads what recorder.py has saved and sums it up, piece by piece and hour by hour.

    py -3.15 recordings.py [FOLDER] [--days 2]
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

import irtt_stats
import mgen_run
import oneway
import voip_score
from twampy_stats import ANSWERED, LOST_BACK, LOST_OUT, LOST_UNKNOWN


@dataclass
class Piece:
    """One irtt file."""
    job: str
    start: datetime
    probes: int = 0
    lost_out: int = 0
    lost_back: int = 0
    lost_unknown: int = 0
    out_ms: float = math.nan          # medians; out and back include any difference between the two clocks
    back_ms: float = math.nan
    round_ms: float = math.nan
    worst_ms: float = math.nan        # worst 1% of the round trip
    jitter_ms: float = math.nan
    far_end_lost: bool = False        # every probe from some point to the end was lost: usually the far end restarting
    r_out: float = math.nan           # call score, call job only
    r_back: float = math.nan


@dataclass
class OneWayHour:
    start: datetime
    streams: dict = field(default_factory=dict)     # name: (packets expected, lost, median delay above the fastest of the day)


def irtt_piece(path: Path, job: str) -> Piece | None:
    try:
        result = json.load(gzip.open(path))
    except (OSError, ValueError, EOFError):
        return None                   # being written, or cut short
    probes, _ = irtt_stats.read_result(result)
    if not probes:
        return None
    start = next((p.sent for p in probes if p.sent), datetime.strptime(f"{path.parent.name} {path.name[:8]}", "%Y-%m-%d %H-%M-%S"))
    piece = Piece(job, start, len(probes))
    fates = [p.fate for p in probes]
    piece.lost_out, piece.lost_back, piece.lost_unknown = fates.count(LOST_OUT), fates.count(LOST_BACK), fates.count(LOST_UNKNOWN)
    answered = [p for p in probes if p.fate == ANSWERED]
    if answered:
        trips = np.array([p.round_trip_ms for p in answered])
        piece.out_ms = float(np.median([p.outbound_ms for p in answered]))
        piece.back_ms = float(np.median([p.inbound_ms for p in answered]))
        piece.round_ms, piece.worst_ms = float(np.median(trips)), float(np.percentile(trips, 99))
        piece.jitter_ms = float(np.mean(np.abs(np.diff(trips)))) if len(trips) > 1 else math.nan
    tail = 0
    for p in reversed(probes):
        if p.fate == ANSWERED:
            break
        tail += 1
    piece.far_end_lost = answered != [] and tail >= max(20, len(probes) // 10)
    if job == "call" and answered:
        out, back = voip_score.score_call(probes)
        piece.r_out, piece.r_back = out.r, back.r
    return piece


def read_irtt(base: Path, job: str, since: datetime | None = None) -> list[Piece]:
    pieces = []
    for path in sorted((base / job).glob("*/*.json.gz")):
        if since and path.parent.name < f"{since:%Y-%m-%d}":
            continue
        piece = irtt_piece(path, job)
        if piece and (since is None or piece.start >= since):
            pieces.append(piece)
    return pieces


def read_oneway(base: Path, since: datetime | None = None) -> list[OneWayHour]:
    """Every packet MGEN received, summed up per hour.  A packet is lost if a later number from the same flow arrived."""
    names = list(oneway.STREAMS)
    # per flow, a list of runs; a restarted sender numbers from 0 again, which starts a new run
    runs: dict[int, list[dict[int, tuple[float, float]]]] = {}
    for path in sorted((base / "oneway-receive").glob("*/*mgen.drc*")):
        if since and path.parent.name < f"{since:%Y-%m-%d}":
            continue
        opener = gzip.open if path.suffix == ".gz" else open
        try:
            with opener(path, "rt", errors="replace") as handle:
                for line in handle:
                    found = mgen_run.parse(line)
                    if not found or not 1 <= found[0] <= len(names):
                        continue
                    flow = runs.setdefault(found[0], [{}])
                    current = flow[-1]
                    # a restart numbers from 0 again: far below anything seen, or a number already seen but sent well later
                    if current and (found[1] < max(current) - 1000 or (found[1] in current and found[2] / 1e9 - current[found[1]][0] > 10)):
                        current = {}
                        flow.append(current)
                    current[found[1]] = (found[2] / 1e9, (found[3] - found[2]) / 1e6)
        except (OSError, EOFError):
            continue
    hours: dict[datetime, OneWayHour] = {}
    for flow, parts in runs.items():
        floor = min(d for part in parts for _, d in part.values())
        for packets in parts:
            numbers = np.array(sorted(packets))
            missing_before = np.concatenate(([0], np.diff(numbers) - 1))     # lost packets are counted at the next one that arrived
            for k, n in enumerate(numbers):
                sent, delay = packets[n]
                hour = datetime.fromtimestamp(sent).replace(minute=0, second=0, microsecond=0)
                entry = hours.setdefault(hour, OneWayHour(hour))
                got, lost, delays = entry.streams.get(names[flow - 1], (0, 0, []))
                delays.append(delay - floor)
                entry.streams[names[flow - 1]] = (got + 1, lost + int(missing_before[k]), delays)
    out = []
    for hour in sorted(hours):
        if since and hour < since.replace(minute=0, second=0, microsecond=0):
            continue
        entry = hours[hour]
        entry.streams = {n: (got + lost, lost, float(np.median(d))) for n, (got, lost, d) in entry.streams.items()}
        out.append(entry)
    return out


def by_hour(pieces: list[Piece]) -> list[dict]:
    rows: dict[datetime, list[Piece]] = {}
    for p in pieces:
        rows.setdefault(p.start.replace(minute=0, second=0, microsecond=0), []).append(p)
    table = []
    for hour in sorted(rows):
        ps = rows[hour]
        probes = sum(p.probes for p in ps)
        median = lambda name: float(np.nanmedian([getattr(p, name) for p in ps])) if any(not math.isnan(getattr(p, name)) for p in ps) else math.nan
        table.append({"hour": hour, "pieces": len(ps), "probes": probes,
                      "lost out %": 100 * sum(p.lost_out for p in ps) / probes, "lost back %": 100 * sum(p.lost_back for p in ps) / probes,
                      "lost, way unknown %": 100 * sum(p.lost_unknown for p in ps) / probes, "far end lost": sum(p.far_end_lost for p in ps),
                      "round trip ms": median("round_ms"), "worst 1% ms": float(np.nanmax([p.worst_ms for p in ps])) if probes else math.nan,
                      "jitter ms": median("jitter_ms"), "R out": median("r_out"), "R back": median("r_back")})
    return table


def figure(each: list[Piece], call: list[Piece], hours: list[OneWayHour], title: str):
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from voip_score import ACCENT, AXIS, GRID, INK, INK_2, MUTED, SERIES, SURFACE

    panels = [p for p in ("delay", "loss", "call", "oneway") if (p in ("delay", "loss") and each) or (p == "call" and call) or (p == "oneway" and hours)]
    if not panels:
        return None
    fig, axes = plt.subplots(len(panels), 1, figsize=(12, 2.6 * len(panels) + 1), facecolor=SURFACE, sharex=True, squeeze=False)
    axes = axes[:, 0]
    fig.subplots_adjust(left=0.08, right=0.97, top=1 - 0.9 / fig.get_figheight(), bottom=0.6 / fig.get_figheight(), hspace=0.45)
    fig.suptitle(title, x=0.08, ha="left", fontsize=13, color=INK, fontweight="bold")
    for ax in axes:
        ax.set_facecolor(SURFACE)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(AXIS)
        ax.grid(True, color=GRID, linewidth=0.6)
        ax.set_axisbelow(True)
        ax.tick_params(colors=INK_2, labelsize=9)
    legend = dict(frameon=False, fontsize=8.5, labelcolor=INK_2, loc="lower right", bbox_to_anchor=(1.0, 1.0), ncols=3)
    at = lambda ps: [p.start for p in ps]
    for ax, panel in zip(axes, panels):
        if panel == "delay":
            ax.plot(at(each), [p.round_ms for p in each], ".", ms=4, color=SERIES, label="median round trip")
            ax.plot(at(each), [p.worst_ms for p in each], ".", ms=3, color=ACCENT, label="worst 1%")
            ax.set_title("Each way, every 100 ms: round trip, ms (a dot per piece)", loc="left", fontsize=10, color=INK)
            ax.set_ylim(bottom=0)
            ax.legend(**legend)
        elif panel == "loss":
            share = lambda name: [100 * getattr(p, name) / p.probes for p in each]
            ax.plot(at(each), share("lost_out"), ".", ms=4, color=SERIES, label="lost on the way out")
            ax.plot(at(each), share("lost_back"), ".", ms=4, color=ACCENT, label="lost on the way back")
            unknown = [p for p in each if p.lost_unknown]
            ax.plot(at(unknown), [100 * p.lost_unknown / p.probes for p in unknown], "x", ms=5, color=MUTED, label="way unknown (x: often the far end restarting)")
            ax.set_title("Loss, % of probes in each piece", loc="left", fontsize=10, color=INK)
            ax.set_ylim(bottom=0)
            ax.legend(**legend)
        elif panel == "call":
            ax.plot(at(call), [p.r_out for p in call], ".", ms=4, color=SERIES, label="to the far end")
            ax.plot(at(call), [p.r_back for p in call], ".", ms=4, color=ACCENT, label="from the far end")
            for floor in (80, 70, 60):
                ax.axhline(floor, color=AXIS, linewidth=0.8)
            ax.set_ylim(0, 100)
            ax.set_title("Call score, R (80 and above: satisfied; below 60: many dissatisfied)", loc="left", fontsize=10, color=INK)
            ax.legend(**legend)
        else:
            colours = dict(zip(oneway.STREAMS, (SERIES, ACCENT, "#1baf7a")))
            for name in oneway.STREAMS:      # a level across each hour, rather than a dot that could sit past the end of the data
                spans = [(h.start, 100 * h.streams[name][1] / h.streams[name][0]) for h in hours if name in h.streams]
                if spans:
                    ax.hlines([v for _, v in spans], [s for s, _ in spans], [s + timedelta(hours=1) for s, _ in spans], linewidth=2.5, color=colours[name], label=name)
            pieces = each or call
            if pieces:
                ax.set_xlim(min(p.start for p in pieces) - timedelta(minutes=2), max(p.start for p in pieces) + timedelta(minutes=8))
            ax.set_title("One way: packets lost, % per hour", loc="left", fontsize=10, color=INK)
            ax.set_ylim(bottom=0)
            ax.legend(**legend)
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%d %b %H:%M"))
    return fig


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sum up what the recorder has saved.")
    parser.add_argument("folder", nargs="?", default=str(Path(__file__).resolve().parent.parent / "results" / "recordings"))
    parser.add_argument("--days", type=float, default=2)
    args = parser.parse_args(argv)
    base = Path(args.folder)
    since = datetime.now() - timedelta(days=args.days)
    for row in by_hour(read_irtt(base, "each-way", since)):
        print(f"{row['hour']:%Y-%m-%d %H:00}  {row['probes']:6d} probes  lost out {row['lost out %']:.2f}%  back {row['lost back %']:.2f}%  "
              f"unknown {row['lost, way unknown %']:.2f}%  round trip {row['round trip ms']:.2f} ms  worst 1% {row['worst 1% ms']:.2f} ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
