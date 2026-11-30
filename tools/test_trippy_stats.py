#!/usr/bin/env python3
"""Checks trippy_stats.py on made-up files in the layout of Trippy 0.13.0's source.  No real Trippy file has been read yet.

    py -3.15 test_trippy_stats.py
"""

from __future__ import annotations

import json
import math
import sys
import tempfile
from pathlib import Path

import trippy_stats

failures = 0


def check(name: str, passed: bool, detail: str = "") -> None:
    global failures
    failures += not passed
    print(f"  {'ok  ' if passed else 'FAIL'} {name}: {detail}")


def hop(ttl, ip, sent, recv, best, avg, worst):
    loss = 100 * (sent - recv) / sent
    return {"ttl": ttl, "hosts": [{"ip": ip, "hostname": ip}] if ip else [], "extensions": [], "loss_pct": f"{loss:.2f}", "sent": sent,
            "last": f"{avg:.2f}", "recv": recv, "avg": f"{avg:.2f}", "best": f"{best:.2f}", "worst": f"{worst:.2f}", "stddev": "0.10",
            "jitter": "0.10", "javg": "0.20", "jmax": "0.30", "jinta": "0.10", "nat": None, "tos": 0}


def made_up(target, hops):
    return {"info": {"target": {"ip": target, "hostname": target}, "start_timestamp": "2026-11-30T00:00:00Z",
                     "end_timestamp": "2026-11-30T00:01:00Z"}, "hops": hops}


def write_run(folder: Path, stamp: str) -> None:
    first = hop(1, "10.0.0.1", 240, 240, 0.5, 0.9, 3)
    for kind, last in (("icmp", hop(3, "10.9.9.9", 240, 216, 20, 24.5, 80)), ("udp", hop(3, "10.9.9.9", 240, 240, 19, 21.25, 40)),
                       ("tcp", hop(3, None, 240, 0, 0, 0, 0))):
        content = made_up("10.9.9.9", [first, hop(2, None, 240, 0, 0, 0, 0), last])
        (folder / f"trippy {stamp} {kind}.json").write_text(json.dumps(content, indent=2), encoding="utf-8")


def main() -> int:
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        check("an empty folder gives nothing", trippy_stats.newest_run(folder) == {})
        write_run(folder, "2026-11-29_10-00-00")
        write_run(folder, "2026-11-30_09-00-00")
        (folder / "trippy 2026-11-30_09-00-00 tcp.json").write_text("")
        latest = trippy_stats.newest_run(folder)
        check("the newest run is chosen, empty files left out", list(latest) == ["icmp", "udp"], str(list(latest)))
        for path in folder.glob("*09-00-00*"):
            path.unlink()
        traces = trippy_stats.newest_run(folder)
    icmp, udp, tcp = (traces[k] for k in trippy_stats.KINDS)
    check("ping loss and delay at the far end", icmp.far_end.received == 216 and icmp.far_end.loss_percent == 10 and icmp.far_end.average == 24.5,
          f"{icmp.far_end.loss_percent}% lost, average {icmp.far_end.average} ms")
    check("UDP at the far end", udp.far_end.loss_percent == 0 and udp.far_end.best == 19)
    check("a kind the far end never answers has no figures", tcp.far_end is None and trippy_stats.rows(traces)[2][3] == "no answer")
    check("a silent hop reads as no figure, not 0 ms", math.isnan(icmp.hops[1].average) and not icmp.hops[1].answered)
    try:
        import matplotlib
        matplotlib.use("Agg")
        check("the picture draws", trippy_stats.figure(traces) is not None)
    except ImportError:
        print("  skip the picture: Matplotlib is not installed")
    print("\nTESTS PASSED" if not failures else f"\n{failures} CHECK(S) FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
