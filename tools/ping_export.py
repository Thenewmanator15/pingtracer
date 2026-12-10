"""Reads a PingTracer CSV export and works out the statistics.

This is the shared part: it has no command line of its own.  The scripts that
use it are:

    ping_report.py      prints the numbers, drop-outs and altered replies
    ping_histogram.py   draws a histogram of ping times for each host
    test_ping_tools.py  checks all of this against known data and NumPy

Only the standard library is needed here.

The numbers are worked out the same way PingTracer works out its own, so the
two can be compared:

* baseline  = the shortest ping time (the path with nothing queued)
* worst 1%  = the smallest time that at least 99% of pings were at or below
* jitter    = the mean change between one ping and the next; a lost ping
              breaks the pairing
* loss      = pings with a result that was not a success; pings still waiting
              for a reply are never written to the export

PingTracer's on-screen figures cover only the pings visible in its window.
These cover every ping in the file.
"""

from __future__ import annotations

import csv
import math
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Written for, and only checked on, the latest Python.
REQUIRED_PYTHON = (3, 15)
if sys.version_info < REQUIRED_PYTHON:
    raise SystemExit(f"These scripts need Python {REQUIRED_PYTHON[0]}.{REQUIRED_PYTHON[1]} or newer; this is {sys.version.split()[0]}. Run them with: py -{REQUIRED_PYTHON[0]}.{REQUIRED_PYTHON[1]}")

SUCCESS_RESULTS = ("Success", "DataMismatch")
LATE_RESULT = "Late"    # timed out, but the reply came afterwards (PingTracer's Late replies setting); counted as lost


@dataclass
class Ping:
    sent: datetime
    result: str
    rtt_ms: float | None = None        # the operating system's figure, whole ms
    measured_ms: float | None = None   # the app's own Received - Sent
    received: datetime | None = None
    payload_bytes: int | None = None
    sent_data: str = ""
    received_data: str = ""

    @property
    def replied(self) -> bool:
        return self.result in SUCCESS_RESULTS

    @property
    def late(self) -> bool:
        """Counted as lost because it missed the timeout, but the reply did come; rtt_ms says when."""
        return self.result == LATE_RESULT


@dataclass
class Outage:
    start: datetime
    end: datetime
    lost: int
    ongoing: bool = False
    late: int = 0          # of the lost pings, those whose reply came after the timeout

    @property
    def seconds(self) -> float:
        return (self.end - self.start).total_seconds()


@dataclass
class Mismatch:
    sent: datetime
    sent_bytes: int
    received_bytes: int
    differing_offsets: list[int]


@dataclass
class Summary:
    host: str
    pings: int = 0
    replies: int = 0
    lost: int = 0
    late: int = 0                   # of the lost pings, those whose reply came after the timeout
    late_median: float = math.nan   # when those replies came, ms after sending
    late_maximum: float = math.nan
    first: datetime | None = None
    last: datetime | None = None
    baseline: float = math.nan
    median: float = math.nan
    mean: float = math.nan
    p95: float = math.nan
    p99: float = math.nan
    maximum: float = math.nan
    jitter: float = math.nan
    queueing_mean: float = math.nan
    outages: list[Outage] = field(default_factory=list)
    mismatches: list[Mismatch] = field(default_factory=list)
    failure_kinds: dict[str, int] = field(default_factory=dict)
    payload_checked: bool = False   # True if the export records what data each ping carried

    @property
    def loss_percent(self) -> float:
        return 100.0 * self.lost / self.pings if self.pings else math.nan


# ------------------------------------------------------------------------ reading


def parse_time(text: str) -> datetime | None:
    """Reads a time as it stands in the file, with its offset from UTC if one is written (exports from 1 December 2026 on).

    With the offset, times on either side of the clocks changing subtract correctly; without it, they are taken as they read.
    """
    text = (text or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"unrecognised time: {text!r}") from None


def parse_number(text: str) -> float | None:
    text = (text or "").strip()
    return float(text) if text else None


def read_export(path: str | Path) -> dict[str, list[Ping]]:
    """Reads an export into {host: [pings in file order]}.

    Older exports without the Received, MeasuredMs or data columns are accepted;
    the missing values are simply left empty.
    """
    hosts: dict[str, list[Ping]] = {}
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or "Host" not in reader.fieldnames:
            raise ValueError(f"{path}: not a PingTracer export (no Host column)")
        time_column = "Sent" if "Sent" in reader.fieldnames else "Time"
        for row in reader:
            size = parse_number(row.get("PayloadBytes", ""))
            ping = Ping(
                sent=parse_time(row[time_column]),
                result=(row.get("Result") or "").strip(),
                rtt_ms=parse_number(row.get("RoundTripMs", "")),
                measured_ms=parse_number(row.get("MeasuredMs", "")),
                received=parse_time(row.get("Received", "")),
                payload_bytes=int(size) if size is not None else None,
                sent_data=(row.get("SentData") or "").strip(),
                received_data=(row.get("ReceivedData") or "").strip(),
            )
            hosts.setdefault(row["Host"], []).append(ping)
    return hosts


# --------------------------------------------------------------------- statistics


def percentile(values: list[float], fraction: float) -> float:
    """The smallest value that at least `fraction` of the values are at or below.

    This is the "inverted CDF" definition, and the one PingTracer uses for its
    worst 1% figure.  With fewer than 100 values the 0.99 percentile is the
    largest value.
    """
    if not values:
        return math.nan
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[rank - 1]


def jitter(pings: list[Ping], times: list[float | None]) -> float:
    """Mean absolute change between consecutive replies; a loss breaks the pair."""
    total = 0.0
    pairs = 0
    previous = None
    for ping, value in zip(pings, times):
        if not ping.replied or value is None:
            previous = None
            continue
        if previous is not None:
            total += abs(value - previous)
            pairs += 1
        previous = value
    return total / pairs if pairs else math.nan


def find_outages(pings: list[Ping], min_lost: int = 2) -> list[Outage]:
    """Runs of at least `min_lost` lost pings in a row.

    An outage starts when its first lost ping was sent and ends when the first
    ping that got through afterwards was sent.
    """
    outages: list[Outage] = []
    current: Outage | None = None
    for ping in pings:
        if ping.replied:
            if current is not None:
                current.end = ping.sent
                if current.lost >= min_lost:
                    outages.append(current)
                current = None
        else:
            if current is None:
                current = Outage(start=ping.sent, end=ping.sent, lost=0)
            current.end = ping.sent
            current.lost += 1
            current.late += ping.late
    if current is not None and current.lost >= min_lost:
        current.ongoing = True
        outages.append(current)
    return outages


def differing_offsets(sent_hex: str, received_hex: str) -> list[int]:
    """Byte offsets at which two hex strings differ (compared up to the shorter)."""
    count = min(len(sent_hex), len(received_hex)) // 2
    return [i for i in range(count) if sent_hex[2 * i:2 * i + 2].lower() != received_hex[2 * i:2 * i + 2].lower()]


def find_mismatches(pings: list[Ping]) -> list[Mismatch]:
    """Replies whose data was not what was sent.

    A matching reply is exported with only the start of its data, so the two
    columns are only compared in full when the app itself flagged the ping.
    """
    found: list[Mismatch] = []
    for ping in pings:
        flagged = ping.result == "DataMismatch"
        visibly_different = (
            ping.replied and ping.sent_data and ping.received_data
            and ping.sent_data.lower() != ping.received_data.lower()
        )
        if flagged or visibly_different:
            found.append(Mismatch(
                sent=ping.sent,
                sent_bytes=ping.payload_bytes if ping.payload_bytes is not None else len(ping.sent_data) // 2,
                received_bytes=len(ping.received_data) // 2,
                differing_offsets=differing_offsets(ping.sent_data, ping.received_data),
            ))
    return found


def choose_times(pings: list[Ping], use_measured: bool = False) -> list[float | None]:
    """The latency of each ping: the operating system's figure unless asked otherwise."""
    if use_measured:
        return [p.measured_ms if p.replied else None for p in pings]
    return [p.rtt_ms if p.replied else None for p in pings]


def summarise(host: str, pings: list[Ping], min_outage: int = 2, use_measured: bool = False) -> Summary:
    summary = Summary(host=host, pings=len(pings))
    if not pings:
        return summary
    summary.first, summary.last = pings[0].sent, pings[-1].sent
    times = choose_times(pings, use_measured)
    values = [t for t in times if t is not None]
    summary.replies = sum(1 for p in pings if p.replied)
    summary.lost = summary.pings - summary.replies
    for ping in pings:
        if not ping.replied:
            kind = ping.result or "(blank)"
            summary.failure_kinds[kind] = summary.failure_kinds.get(kind, 0) + 1
    if values:
        summary.baseline = min(values)
        summary.maximum = max(values)
        summary.mean = sum(values) / len(values)
        summary.median = percentile(values, 0.5)
        summary.p95 = percentile(values, 0.95)
        summary.p99 = percentile(values, 0.99)
        summary.queueing_mean = summary.mean - summary.baseline
        summary.jitter = jitter(pings, times)
    late_times = [p.rtt_ms for p in pings if p.late and p.rtt_ms is not None]
    summary.late = sum(1 for p in pings if p.late)
    if late_times:
        summary.late_median = percentile(late_times, 0.5)
        summary.late_maximum = max(late_times)
    summary.outages = find_outages(pings, min_outage)
    summary.mismatches = find_mismatches(pings)
    summary.payload_checked = any(p.payload_bytes is not None or p.sent_data for p in pings)
    return summary


def histogram(values: list[float], bin_ms: float | None = None) -> tuple[list[float], list[int], float]:
    """Counts per bin.  Returns (left edges, counts, bin width).

    Windows reports whole milliseconds, so for whole numbers the natural bin is 1 ms,
    widening for a large spread to keep about 120 bins at most.  Finer figures, as from
    a two-way tool, get the smallest round bin that keeps the count to about 60.
    """
    if not values:
        return [], [], bin_ms or 1.0
    low, high = min(values), max(values)
    if bin_ms is None:
        if all(float(v).is_integer() for v in values):
            bin_ms = max(1.0, math.ceil((high - low + 1) / 120))
        else:
            spread = max(high - low, 1e-9)
            bin_ms = next((step for step in (0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 100.0)
                           if spread / step <= 60), math.ceil(spread / 60))
    start = math.floor(low / bin_ms) * bin_ms
    # The small allowance keeps a value sitting exactly on an edge (30.1 with 0.1 bins) in its own bin
    # despite binary rounding.
    bins = int(math.floor((high - start) / bin_ms + 1e-9)) + 1
    counts = [0] * bins
    for value in values:
        counts[min(bins - 1, int((value - start) / bin_ms + 1e-9))] += 1
    return [round(start + i * bin_ms, 6) for i in range(bins)], counts, bin_ms


# ----------------------------------------------------------------------- wording


def duration_text(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f} s" if seconds < 10 else f"{seconds:.0f} s"
    if seconds < 3600:
        return f"{int(seconds // 60)} min {int(seconds % 60):02d} s"
    return f"{int(seconds // 3600)} h {int(seconds % 3600 // 60):02d} min"


def ms(value: float) -> str:
    if math.isnan(value):
        return "-"
    return f"{value:.0f}" if float(value).is_integer() else f"{value:.2f}"
