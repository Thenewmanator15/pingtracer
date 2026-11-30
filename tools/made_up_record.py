#!/usr/bin/env python3
"""Writes a made-up recording with known contents, to see whether ping_deep.py finds what was planted.

    py -3.15 made_up_record.py made-up.csv --pings 6000

Planted, at 5 pings a second: a 12 ms bump for 0.6 s every 15 s; the fastest ping steps from 38 to 44 ms a third
of the way through and to 41 ms at two thirds; losses that come in clumps (3.3 pings long on average).
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

INTERVAL, PERIOD, LEVELS = 0.2, 15.0, (38.0, 44.0, 41.0)
LOSS_STARTS, LOSS_ENDS = 0.008, 0.3


def write(path: str | Path, pings: int = 6000, host: str = "made-up link", seed: int = 42) -> int:
    """Writes the recording and returns how many pings were lost."""
    rng = np.random.default_rng(seed)
    t = np.arange(pings) * INTERVAL
    third = t[-1] / 3
    level = np.select([t < third, t < 2 * third], LEVELS[:2], LEVELS[2])
    delay = level + rng.gamma(2.0, 0.6, pings)
    delay[(t % PERIOD) < 0.6] += 12.0
    lost, state, chance = np.zeros(pings, bool), False, rng.random(pings)
    for i in range(pings):
        state = bool(chance[i] >= LOSS_ENDS) if state else bool(chance[i] < LOSS_STARTS)
        lost[i] = state
    start, stamp = datetime(2026, 11, 1), "%Y-%m-%d %H:%M:%S.%f"
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write("Host,Sent,Received,Result,RoundTripMs,MeasuredMs,PayloadBytes,SentData,ReceivedData\r\n")
        for i in range(pings):
            sent = start + timedelta(seconds=float(t[i]))
            if lost[i]:
                f.write(f"{host},{sent.strftime(stamp)},,TimedOut,,,,,\r\n")
            else:
                received = sent + timedelta(milliseconds=float(delay[i]))
                f.write(f"{host},{sent.strftime(stamp)},{received.strftime(stamp)},Success,{delay[i]:.2f},{delay[i]:.2f},,,\r\n")
    return int(lost.sum())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write a made-up recording with known contents.")
    parser.add_argument("path")
    parser.add_argument("--pings", type=int, default=6000)
    args = parser.parse_args(argv)
    print(f"saved {args.path}: {args.pings} pings, {write(args.path, args.pings)} lost")
    return 0


if __name__ == "__main__":
    sys.exit(main())
