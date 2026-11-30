#!/usr/bin/env python3
"""Reads the JSON files test-trippy.cmd saves (ping, UDP and TCP to one far end) and puts them side by side.

    py -3.15 trippy_stats.py "results"

The layout was taken from Trippy 0.13.0's own source (crates/trippy-tui/src/report/types.rs): times are text with two
decimals, in ms.  Trippy does not write in the file which kind of packet was used, so that comes from the file's name:
"trippy <date>_<time> icmp.json", "... udp.json", "... tcp.json".

A hop in the middle that loses probes while later hops do not is a router that rations its replies, not a lossy link.
"""

from __future__ import annotations

import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path

KINDS = ("icmp", "udp", "tcp")
NAMES = {"icmp": "ping", "udp": "UDP", "tcp": "TCP"}
FILE_NAME = re.compile(r"trippy (?P<stamp>\S+) (?P<kind>icmp|udp|tcp)\.json$")


@dataclass
class Hop:
    ttl: int
    addresses: list[str]
    sent: int
    received: int
    loss_percent: float
    best: float
    average: float
    worst: float
    jitter: float          # Trippy's average jitter

    @property
    def answered(self) -> bool:
        return self.received > 0


@dataclass
class Trace:
    kind: str
    target: str
    hops: list[Hop]

    @property
    def far_end(self) -> Hop | None:
        """The hop that answered from the target's own address, or None if it never answered."""
        return next((h for h in self.hops if self.target in h.addresses and h.answered), None)


def read(path: str | Path, kind: str | None = None) -> Trace:
    path = Path(path)
    if kind is None:
        match = FILE_NAME.search(path.name)
        if not match:
            raise ValueError(f"{path.name}: the name does not say whether this was icmp, udp or tcp")
        kind = match["kind"]
    content = json.loads(path.read_text(encoding="utf-8-sig"))
    hops = []
    for h in content["hops"]:
        # Trippy writes 0.00 where nothing answered; that is "no figure", not 0 ms.
        best, average, worst, jitter = (float(h[key]) if h["recv"] else math.nan for key in ("best", "avg", "worst", "javg"))
        hops.append(Hop(h["ttl"], [host["ip"] for host in h["hosts"]], h["sent"], h["recv"], float(h["loss_pct"]), best, average, worst, jitter))
    return Trace(kind, content["info"]["target"]["ip"], hops)


def runs(folder: str | Path) -> dict[str, list[tuple[str, Path]]]:
    """Every saved run in a folder: {"2026-11-30_09-00-00": [("icmp", path), ...]}, leaving out empty files."""
    found: dict[str, list[tuple[str, Path]]] = {}
    for path in Path(folder).glob("trippy *.json"):
        match = FILE_NAME.search(path.name)
        if match and path.stat().st_size:
            found.setdefault(match["stamp"], []).append((match["kind"], path))
    return found


def newest_run(folder: str | Path) -> dict[str, Trace]:
    """The latest run in a folder: {"icmp": Trace, ...}, with whichever kinds were saved."""
    found = runs(folder)
    if not found:
        return {}
    paths = dict(found[max(found)])
    return {kind: read(paths[kind], kind) for kind in KINDS if kind in paths}


def rows(traces: dict[str, Trace]) -> list[tuple]:
    """One row per kind for the far end: kind, sent, answered, loss %, best, average, worst, jitter."""
    out = []
    for kind, trace in traces.items():
        h = trace.far_end
        if h is None:
            out.append((NAMES[kind], "-", 0, "no answer", "-", "-", "-", "-"))
        else:
            out.append((NAMES[kind], h.sent, h.received, *(f"{v:.2f}" for v in (h.loss_percent, h.best, h.average, h.worst, h.jitter))))
    return out


def figure(traces: dict[str, Trace], title: str = ""):
    """Average delay and loss at every hop, one line per kind."""
    import matplotlib.pyplot as plt
    from voip_score import ACCENT, AXIS, GRID, INK, INK_2, SERIES, SURFACE

    colours = {"icmp": SERIES, "udp": ACCENT, "tcp": "#1baf7a"}
    marks = {"icmp": "o", "udp": "s", "tcp": "^"}
    fig, axes = plt.subplots(2, 1, figsize=(10, 6.4), facecolor=SURFACE, sharex=True)
    fig.subplots_adjust(left=0.09, right=0.97, top=0.87, bottom=0.09, hspace=0.28)
    fig.suptitle(title or "Ping, UDP and TCP, hop by hop", x=0.09, ha="left", fontsize=13, color=INK, fontweight="bold")
    for ax, heading, value in ((axes[0], "Average round trip, ms", lambda h: h.average), (axes[1], "Loss, %", lambda h: h.loss_percent)):
        ax.set_facecolor(SURFACE)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(AXIS)
        ax.grid(True, color=GRID, linewidth=0.6)
        ax.set_axisbelow(True)
        ax.tick_params(colors=INK_2, labelsize=9)
        ax.set_title(heading, loc="left", fontsize=10.5, color=INK)
        for kind, trace in traces.items():
            hops = [h for h in trace.hops if h.answered]
            ax.plot([h.ttl for h in hops], [value(h) for h in hops], marker=marks[kind], ms=8, linewidth=2, color=colours[kind],
                    markeredgecolor=SURFACE, markeredgewidth=1.5, label=NAMES[kind])
        ax.set_ylim(bottom=0)
    axes[1].set_ylim(0, max(1.0, axes[1].get_ylim()[1]))
    axes[0].legend(frameon=False, fontsize=9, labelcolor=INK_2, loc="lower right", bbox_to_anchor=(1.0, 1.0), ncols=3)
    axes[1].set_xlabel("hop", color=INK_2, fontsize=9)
    axes[1].xaxis.get_major_locator().set_params(integer=True)
    return fig


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__)
        return 1
    traces = newest_run(argv[0])
    if not traces:
        print(f"no Trippy results in {argv[0]}", file=sys.stderr)
        return 1
    print(f"{'far end':<8}{'sent':>8}{'answered':>10}{'loss %':>11}{'best':>9}{'average':>9}{'worst':>9}{'jitter':>9}")
    for r in rows(traces):
        print(f"{r[0]:<8}{r[1]:>8}{r[2]:>10}{r[3]:>11}{r[4]:>9}{r[5]:>9}{r[6]:>9}{r[7]:>9}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
