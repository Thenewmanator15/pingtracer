"""Shared by the notebooks: finds the tools, starts or checks the far end, shows tables and pictures, keeps the results."""

from __future__ import annotations

import sys

if sys.version_info < (3, 15):
    raise RuntimeError(f"These notebooks need Python 3.15; this kernel is {sys.version.split()[0]}. Choose 3.15 at the top right (Select Kernel).")

import atexit
import contextlib
import csv
import html
import json
import socket
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Two layouts: link-test-tools/notebooks beside link-test-tools/scripts, or tools/notebooks inside the repository.
PACKAGED = (HERE.parent / "scripts").is_dir()
SCRIPTS = HERE.parent / "scripts" if PACKAGED else HERE.parent
ROOT = HERE.parent if PACKAGED else HERE.parents[1] / "dist" / "link-test-tools"
sys.path.insert(0, str(SCRIPTS))

import settings

IRTT, CRUSADER, TRIPPY, TWAMPY_SRC = (ROOT / "irtt" / "irtt.exe", ROOT / "crusader" / "crusader.exe", ROOT / "trippy" / "trip.exe", ROOT / "twampy" / "src")
REHEARSAL = settings.FAR_END in ("127.0.0.1", "localhost")
BASE = ROOT / "results" / "notebooks"
RUNS = BASE / "all_runs.csv"
RUN_COLUMNS = ("when", "label", "far_end", "test", "measure", "value")

STARTED = datetime.now()
FOLDER: Path | None = None
TEST = ""
_pictures = 0


def begin(test: str, link: bool = True) -> Path:
    """Makes this run's results folder and says what is about to be tested.  link=False: nothing is sent to the far end."""
    global FOLDER, TEST, STARTED, _pictures
    STARTED, TEST, _pictures = datetime.now(), test, 0
    FOLDER = BASE / f"{STARTED:%Y-%m-%d %H-%M-%S} {test}"
    FOLDER.mkdir(parents=True, exist_ok=True)
    (FOLDER / "settings.json").write_text(json.dumps({k: v for k, v in vars(settings).items() if k.isupper()}, indent=2), encoding="utf-8")
    if link and REHEARSAL:
        print("REHEARSAL: both ends are on this PC, so these figures say nothing about a link. Set FAR_END in settings.py for a real run.")
    if link:
        print(f"far end {settings.FAR_END}   label: {settings.LABEL}")
    print(f"results: {FOLDER}")
    return FOLDER


def record(measures: dict[str, float]) -> None:
    """Adds this run's headline figures to all_runs.csv, which 08_compare_runs.ipynb reads."""
    new = not RUNS.exists()
    with open(RUNS, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if new:
            writer.writerow(RUN_COLUMNS)
        for name, value in measures.items():
            writer.writerow((f"{STARTED:%Y-%m-%d %H:%M:%S}", settings.LABEL, settings.FAR_END, TEST, name, "" if value is None else f"{value:.4f}"))


# ---------------------------------------------------------------------- the far end

_running: list[subprocess.Popen] = []


def stop_all() -> None:
    for process in _running:
        if process.poll() is None:
            process.kill()
            process.wait()
    _running.clear()


atexit.register(stop_all)


def start(command: list, **options) -> subprocess.Popen:
    process = subprocess.Popen([str(c) for c in command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
    _running.append(process)
    return process


def irtt_server(port: int) -> subprocess.Popen:
    # Not bound to 127.0.0.1: tied to that address, irtt's Windows server stops at the first call-sized packet (see NOTES.md).
    return start([IRTT, "server", "-b", f":{port}"])


def twampy_responder(port: int) -> subprocess.Popen:
    from twampy_stats import BOOTSTRAP
    return start([sys.executable, "-I", "-c", BOOTSTRAP, TWAMPY_SRC, "responder", f":{port}", "-q"])


def irtt_answers(address: str) -> str:
    """Empty if irtt's server answered, else why not."""
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "check.json"
        done = subprocess.run([str(IRTT), "client", "-Q", "-i", "100ms", "-d", "500ms", "-o", str(out), address], capture_output=True, text=True, timeout=60)
    return "" if done.returncode == 0 else (done.stderr or done.stdout).strip().splitlines()[-1]


def twampy_answers(address: str) -> str:
    from twampy_stats import ANSWERED, parse_log, run_twampy
    probes, _ = parse_log(run_twampy(address, ":20000", 5, 100, TWAMPY_SRC, echo=False))
    return "" if any(p.fate == ANSWERED for p in probes) else "no reply"


def crusader_answers() -> str:
    try:
        socket.create_connection((settings.FAR_END, settings.CRUSADER_PORT), timeout=5).close()
        return ""
    except OSError as why:
        return str(why)


@contextlib.contextmanager
def far_end(tool: str):
    """In a rehearsal starts the tool's far end here and stops it afterwards; otherwise checks that the real one answers."""
    process = None
    if REHEARSAL:
        process = {"irtt": lambda: irtt_server(settings.IRTT_PORT), "twampy": lambda: twampy_responder(settings.TWAMPY_PORT),
                   "crusader": lambda: start([CRUSADER, "serve"])}[tool]()
        time.sleep(1.5)
    try:
        problem = check(tool)
        if problem:
            raise RuntimeError(f"{tool} did not answer at {settings.FAR_END} ({problem}). On the far machine start far-end-{tool}.cmd and allow it through the firewall.")
        yield
    finally:
        if process is not None:
            process.kill()
            process.wait()


def check(tool: str) -> str:
    if tool == "irtt":
        return irtt_answers(f"{settings.FAR_END}:{settings.IRTT_PORT}")
    if tool == "twampy":
        return twampy_answers(f"{settings.FAR_END}:{settings.TWAMPY_PORT}")
    return crusader_answers()


# ------------------------------------------------------------------ running the tools


def run_irtt(name: str, seconds: float, interval_ms: float = 100, length: int = 0, address: str | None = None):
    """Runs irtt and returns (probes, path of the CSV)."""
    import irtt_stats
    from twampy_stats import write_csv
    address = address or f"{settings.FAR_END}:{settings.IRTT_PORT}"
    csv_path = FOLDER / f"{name}.csv"
    probes, far = irtt_stats.read_result(irtt_stats.run_irtt(address, seconds, interval_ms, IRTT, csv_path.with_suffix(".json"), length))
    write_csv(probes, far, csv_path)
    return probes, csv_path


def run_twampy(name: str, probes: int, address: str | None = None):
    import twampy_stats
    address = address or f"{settings.FAR_END}:{settings.TWAMPY_PORT}"
    lines = twampy_stats.run_twampy(address, ":20000", probes, 100, TWAMPY_SRC, echo=False)
    (FOLDER / f"{name}.log").write_text("\n".join(lines), encoding="utf-8")
    result, far = twampy_stats.parse_log(lines)
    csv_path = FOLDER / f"{name}.csv"
    twampy_stats.write_csv(result, far or address, csv_path)
    return result, csv_path


def run_crusader(name: str, *options, port: int | None = None) -> tuple[list, Path]:
    """Runs one Crusader test and returns (probes, path of its picture)."""
    import crusader_stats
    from twampy_stats import write_csv
    before = set(FOLDER.rglob("*.crr"))
    done = subprocess.run([str(CRUSADER), "test", "--out-name", name, "--port", str(port or settings.CRUSADER_PORT), *map(str, options), settings.FAR_END],
                          cwd=FOLDER, capture_output=True, text=True, encoding="utf-8", errors="replace")
    new = sorted(set(FOLDER.rglob("*.crr")) - before)
    if done.returncode or not new:
        raise RuntimeError(f"Crusader did not finish: {(done.stderr or done.stdout).strip()[-400:]}")
    saved = new[-1]
    probes, _ = crusader_stats.read_result(crusader_stats.load(saved, CRUSADER), datetime.fromtimestamp(saved.stat().st_mtime))
    write_csv(probes, name, FOLDER / f"crusader {name}.csv")
    return probes, next(saved.parent.glob(f"{saved.stem}*.png"), None)


def directions(csv_path: Path) -> dict:
    """{"outbound": (summary, pings), "inbound": ..., "round trip": ...} from a CSV any of the tools saved."""
    import ping_export
    out = {}
    for host, pings in ping_export.read_export(csv_path).items():
        name = next((d for d in ("outbound", "inbound", "round trip") if host.endswith(d)), host)
        out[name] = (ping_export.summarise(host, pings), pings)
    return out


def losses(probes) -> dict[str, int]:
    from twampy_stats import ANSWERED, LOST_BACK, LOST_OUT, LOST_UNKNOWN
    return {fate: sum(1 for p in probes if p.fate == fate) for fate in (ANSWERED, LOST_OUT, LOST_BACK, LOST_UNKNOWN)}


# ------------------------------------------------------------------------- showing


def table(headings, rows, note: str = "") -> None:
    from IPython.display import HTML, display
    cells = lambda tag, row: "".join(f"<{tag} style='text-align:{'left' if i == 0 else 'right'};padding:3px 12px'>{html.escape(str(v))}</{tag}>" for i, v in enumerate(row))
    body = "".join(f"<tr>{cells('td', row)}</tr>" for row in rows)
    display(HTML(f"<table><thead><tr>{cells('th', headings)}</tr></thead><tbody>{body}</tbody></table>" + (f"<p>{html.escape(note)}</p>" if note else "")))


def show(figure, name: str) -> None:
    """Saves a figure in this run's folder and shows the saved picture."""
    global _pictures
    import matplotlib.pyplot as plt
    if figure is None:
        print(f"{name}: nothing to draw")
        return
    _pictures += 1
    path = FOLDER / f"{_pictures:02d} {''.join(c if c.isalnum() or c in ' -._' else '_' for c in name)}.png"
    figure.savefig(path, dpi=130, facecolor=figure.get_facecolor())
    plt.close(figure)
    show_file(path)


def show_file(path: Path | None) -> None:
    from IPython.display import Image, display
    if path is None:
        print("no picture was saved")
    else:
        display(Image(filename=str(path), width=900))


def two(value: float | None) -> str:
    return "-" if value is None or value != value else f"{value:.2f}"


def summary_rows(sides: dict) -> list[tuple]:
    return [(name, s.pings, f"{s.loss_percent:.2f}", two(s.baseline), two(s.median), two(s.p95), two(s.p99), two(s.maximum), two(s.jitter))
            for name, (s, _) in sides.items()]


SUMMARY_HEADINGS = ("", "probes", "loss %", "fastest", "median", "95%", "worst 1%", "max", "jitter")


def bars(groups: list[str], series: dict[str, list[float]], title: str, unit: str):
    """Grouped horizontal bars with the value at the end of each."""
    import matplotlib.pyplot as plt
    from voip_score import ACCENT, AXIS, GRID, INK, INK_2, SERIES, SURFACE
    colours = (SERIES, ACCENT, "#1baf7a")
    rows, height = len(groups), 0.8 / len(series)
    fig, ax = plt.subplots(figsize=(9, 1.5 + 0.34 * rows * len(series)), facecolor=SURFACE)
    fig.subplots_adjust(left=0.22, right=0.94, top=1 - 0.75 / fig.get_figheight(), bottom=0.5 / fig.get_figheight())
    ax.set_facecolor(SURFACE)
    top = max((v for values in series.values() for v in values if v == v), default=1) or 1
    for i, (name, values) in enumerate(series.items()):
        places = [r + (i - (len(series) - 1) / 2) * height for r in range(rows)]
        ax.barh(places, values, height=height, color=colours[i], edgecolor=SURFACE, linewidth=2, label=name)
        for y, v in zip(places, values):
            ax.text((v if v == v else 0) + top * 0.01, y, two(v), va="center", fontsize=8.5, color=INK_2)
    ax.set_yticks(range(rows), groups)
    ax.invert_yaxis()
    ax.set_xlim(0, top * 1.15)
    ax.set_title(title, loc="left", fontsize=11, color=INK, pad=20)
    ax.set_xlabel(unit, color=INK_2, fontsize=9)
    ax.grid(axis="x", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.tick_params(colors=INK_2, labelsize=9, length=0)
    if len(series) > 1:
        ax.legend(frameon=False, fontsize=8.5, labelcolor=INK_2, loc="lower right", bbox_to_anchor=(1.0, 1.0), ncols=len(series))
    return fig


def analyse(csv_path: Path, only: str | None = None) -> None:
    """Histograms, spikes and the deeper analysis of one recording, shown in the notebook."""
    import ping_deep
    import ping_export
    import ping_histogram
    import ping_spikes
    hosts = ping_export.read_export(csv_path)
    spikes = ping_spikes.analyse(hosts)
    print(ping_spikes.report(spikes, ping_spikes.relate(hosts, spikes)))
    show(ping_spikes.figure_spikes(hosts, spikes), "spikes")
    for host, pings in hosts.items():
        if only and only not in host:
            continue
        times = ping_export.choose_times(pings)
        show(ping_histogram.figure_host(ping_export.summarise(host, pings), pings, times), f"histogram {host}")
        deep = ping_deep.analyse_host(host, pings, times)
        print(ping_deep.report(deep))
        show(ping_deep.figure_host(deep), f"deep {host}")
