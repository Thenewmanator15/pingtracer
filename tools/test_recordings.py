"""Tests for recordings.py, on made-up MGEN logs.  py -3.15 -m pytest test_recordings.py"""

from datetime import datetime
from pathlib import Path

import recordings

T0 = datetime(2026, 12, 2, 10, 0, 0).timestamp()


def line(flow: int, seq: int, t: float, delay: float = 0.010) -> str:
    sent, at = f"{t:.6f}", f"{t + delay:.6f}"
    return f"{at} RECV proto>UDP flow>{flow} seq>{seq} src>10.0.0.1/5000 dst>10.0.0.2/47901 sent>{sent} size>64 gps>INVALID,999.000000,999.000000,-999 \n"


def write(tmp: Path, lines: list[str]) -> Path:
    folder = tmp / "oneway-receive" / "2026-12-02"
    folder.mkdir(parents=True)
    (folder / "10-00-00 mgen.drc").write_text("".join(lines))
    return tmp


def test_gaps_are_counted_as_lost(tmp_path):
    seqs = [s for s in range(100) if s not in (10, 11, 50)]
    hours = recordings.read_oneway(write(tmp_path, [line(1, s, T0 + s / 10) for s in seqs]))
    assert len(hours) == 1
    expected, lost, _ = hours[0].streams["probe"]
    assert (expected, lost) == (100, 3)


def test_sender_restart_is_a_new_run_not_lost_or_overwritten(tmp_path):
    first = [line(1, s, T0 + s / 10) for s in range(2000)]
    second = [line(1, s, T0 + 300 + s / 10) for s in range(500)]       # sender restarted, numbers from 0 again
    expected, lost, _ = recordings.read_oneway(write(tmp_path, first + second))[0].streams["probe"]
    assert (expected, lost) == (2500, 0)


def test_reordering_is_not_a_restart(tmp_path):
    seqs = list(range(3000))
    seqs[1500], seqs[1501] = seqs[1501], seqs[1500]
    expected, lost, _ = recordings.read_oneway(write(tmp_path, [line(2, s, T0 + s / 100) for s in seqs]))[0].streams["call"]
    assert (expected, lost) == (3000, 0)


def test_short_run_restart_is_a_new_run(tmp_path):
    first = [line(1, s, T0 + s / 10) for s in range(300)]
    second = [line(1, s, T0 + 60 + s / 10) for s in range(200)]        # restarted after a short run: numbers overlap the first run's
    expected, lost, _ = recordings.read_oneway(write(tmp_path, first + second))[0].streams["probe"]
    assert (expected, lost) == (500, 0)
