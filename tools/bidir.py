#!/usr/bin/env python3
"""Reads the two logs from bidir.cmd and gives latency each way, packet by packet.

    py -3.15 bidir.py HERE.drc FAR.drc [--out FOLDER]

bidir.cmd runs on both machines.  Each sends packet after packet to the other and writes every packet it receives, with the
time it was sent (the sender's clock) and the time it arrived (its own clock).  So the far machine's log is the forward way
(here to there) and this machine's log is the way back.  A packet is lost if a later number from the same run arrived; the
way it was lost is always known, as each way is its own stream.

Latency each way = arrival time - sending time, on two different clocks: an offset between the clocks adds to one way and
takes from the other.  The round trip of the two together is not affected by it.  The logs can be read while being written.

Writes, beside the first log (or in --out):  <name>.csv, one row per packet each way (way, run, number, sent, arrived,
latency ms, or "lost"); <name>.png, both ways over time; and prints a summary per hour.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import math
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

import mgen_run

RESTART_GAP = 1000          # a number this far below what came before is a restarted sender, not a late packet


@dataclass
class Way:
    name: str
    runs: list            # per run: {number: (sent s, arrived s)}

    def rows(self):
        """(run, number, sent s, arrived s or nan) for every packet, lost ones included."""
        for k, packets in enumerate(self.runs, 1):
            if not packets:
                continue
            numbers = sorted(packets)
            have = set(numbers)
            for n in range(numbers[0], numbers[-1] + 1):
                if n in have:
                    sent, arrived = packets[n]
                    yield k, n, sent, arrived
                else:
                    yield k, n, math.nan, math.nan


def read_way(path: Path, name: str) -> Way:
    runs: list[dict] = [{}]
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", errors="replace") as handle:
        for line in handle:
            found = mgen_run.parse(line)
            if not found:
                continue                  # a line being written, or not a received packet
            _, number, sent_ns, arrived_ns = found[:4]
            current = runs[-1]
            # a restarted sender numbers from 0 again: a number far below the rest, or one already seen but sent well later
            if current and (number < max(current) - RESTART_GAP or (number in current and sent_ns / 1e9 - current[number][0] > 10)):
                current = {}
                runs.append(current)
            current[number] = (sent_ns / 1e9, arrived_ns / 1e9)
    return Way(name, runs)


def summary(way: Way) -> list[dict]:
    hours: dict[datetime, list] = {}
    last_sent = math.nan
    for _, _, sent, arrived in way.rows():
        when = sent if sent == sent else last_sent          # a lost packet counts in the hour of the one before it
        if when != when:
            continue
        last_sent = when
        hour = datetime.fromtimestamp(when).replace(minute=0, second=0, microsecond=0)
        hours.setdefault(hour, []).append((arrived - sent) * 1000 if sent == sent else math.nan)
    out = []
    for hour in sorted(hours):
        ms = np.array(hours[hour])
        got = ms[~np.isnan(ms)]
        out.append({"hour": hour, "packets": len(ms), "lost": int(np.isnan(ms).sum()),
                    "median ms": float(np.median(got)) if got.size else math.nan,
                    "worst 1% ms": float(np.percentile(got, 99)) if got.size else math.nan})
    return out


def figure(ways: list[Way], title: str):
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from voip_score import ACCENT, AXIS, GRID, INK, INK_2, SERIES, SURFACE

    fig, axes = plt.subplots(len(ways), 1, figsize=(12, 3.2 * len(ways) + 0.8), facecolor=SURFACE, sharex=True, squeeze=False)
    fig.suptitle(title, x=0.07, ha="left", fontsize=13, color=INK, fontweight="bold")
    for ax, way, colour in zip(axes[:, 0], ways, (SERIES, ACCENT)):
        rows = list(way.rows())
        sent = np.array([r[2] for r in rows])
        ms = np.array([(r[3] - r[2]) * 1000 for r in rows])
        ok = ~np.isnan(ms)
        ax.set_facecolor(SURFACE)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(AXIS)
        ax.grid(True, color=GRID, linewidth=0.6)
        ax.tick_params(colors=INK_2, labelsize=9)
        ax.plot([datetime.fromtimestamp(t) for t in sent[ok]], ms[ok], ".", ms=2, color=colour)
        lost_at = [datetime.fromtimestamp(t) for t in _fill(sent)[~ok]]
        if lost_at:
            ax.plot(lost_at, [ax.get_ylim()[0]] * len(lost_at), "|", ms=10, color=INK, label=f"lost ({len(lost_at)})")
            ax.legend(frameon=False, fontsize=8.5, labelcolor=INK_2, loc="upper right")
        ax.set_title(f"{way.name}: latency, ms (each dot a packet; marks along the bottom are lost packets)", loc="left", fontsize=10, color=INK)
    axes[-1, 0].xaxis.set_major_formatter(mdates.ConciseDateFormatter(axes[-1, 0].xaxis.get_major_locator()))
    fig.tight_layout()
    return fig


def _fill(sent: np.ndarray) -> np.ndarray:
    """Sending times, with each lost packet placed where it would have been sent: evenly between the packets either side."""
    out = sent.copy()
    known = np.flatnonzero(~np.isnan(out))
    if known.size:
        out[np.isnan(out)] = np.interp(np.flatnonzero(np.isnan(out)), known, out[known])
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Latency each way from the two bidir.cmd logs.")
    parser.add_argument("here", help="this machine's log: the way back")
    parser.add_argument("far", help="the far machine's log: the forward way")
    parser.add_argument("--out", help="folder for the CSV and picture (default: beside the first log)")
    args = parser.parse_args(argv)
    here, far = Path(args.here), Path(args.far)
    ways = [read_way(far, "Forward (here to far)"), read_way(here, "Back (far to here)")]
    out = Path(args.out) if args.out else here.parent
    out.mkdir(parents=True, exist_ok=True)
    stem = here.name.split(".")[0]
    with open(out / f"{stem} both ways.csv", "w", newline="", encoding="utf-8") as handle:
        w = csv.writer(handle)
        w.writerow(["way", "run", "number", "sent (sender's clock, UTC)", "arrived (receiver's clock, UTC)", "latency ms"])
        for way, label in zip(ways, ("forward", "back")):
            for run, n, sent, arrived in way.rows():
                if sent == sent:
                    w.writerow([label, run, n, f"{datetime.fromtimestamp(sent, timezone.utc):%Y-%m-%d %H:%M:%S.%f}",
                                f"{datetime.fromtimestamp(arrived, timezone.utc):%Y-%m-%d %H:%M:%S.%f}", f"{(arrived - sent) * 1000:.3f}"])
                else:
                    w.writerow([label, run, n, "", "", "lost"])
    for way in ways:
        print(way.name)
        for r in summary(way):
            print(f"  {r['hour']:%Y-%m-%d %H:00}  {r['packets']:7d} packets  lost {r['lost']:5d}  "
                  f"median {r['median ms']:8.2f} ms  worst 1% {r['worst 1% ms']:8.2f} ms")
    fig = figure(ways, f"Latency each way: {far.name} and {here.name}")
    fig.savefig(out / f"{stem} both ways.png", dpi=110)
    print(f"wrote {out / (stem + ' both ways.csv')} and .png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
