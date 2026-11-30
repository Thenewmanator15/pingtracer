"""Shared by the notebooks: finds the tools, starts or checks the far end, shows tables and pictures, keeps the results."""

from __future__ import annotations

import sys

if sys.version_info < (3, 15):
    raise RuntimeError(f"These notebooks need Python 3.15; this kernel is {sys.version.split()[0]}. Choose 3.15 at the top right (Select Kernel).")

import atexit
import contextlib
import csv
import hashlib
import html
import importlib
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
PINGTRACER = ROOT / "pingtracer" / "PingTracer.exe"
BASE = ROOT / "results" / "notebooks"
RUNS = BASE / "all_runs.csv"
RUN_COLUMNS = ("when", "label", "server", "far_end", "test", "measure", "value")

STARTED = datetime.now()
FOLDER: Path | None = None
TEST = ""
_pictures = 0


def rehearsal() -> bool:
    """True when both ends are on this PC."""
    return settings.FAR_END in ("127.0.0.1", "localhost")


def begin(test: str, link: bool = True) -> Path:
    """Makes this run's results folder and says what is about to be tested.  link=False: nothing is sent to the far end."""
    global FOLDER, TEST, STARTED, _pictures
    importlib.reload(settings)          # so a saved change to settings.py counts from the next run of this cell
    if link and not settings.FAR_END:
        raise ValueError(f"SERVER = {settings.SERVER!r} in settings.py is not one of the names in SERVERS ({', '.join(settings.SERVERS)}), or has no address.")
    STARTED, TEST, _pictures = datetime.now(), test, 0
    FOLDER = BASE / f"{STARTED:%Y-%m-%d %H-%M-%S} {test}"
    FOLDER.mkdir(parents=True, exist_ok=True)
    (FOLDER / "settings.json").write_text(json.dumps({k: v for k, v in vars(settings).items() if k.isupper()}, indent=2), encoding="utf-8")
    if link and rehearsal():
        print("REHEARSAL: both ends are on this PC, so these figures say nothing about a link. Choose another SERVER in settings.py for a real run.")
    if link:
        print(f"server: {settings.SERVER} at {settings.FAR_END}" + (f"   label: {settings.LABEL}" if settings.LABEL else ""))
    print(f"results: {FOLDER}")
    return FOLDER


def record(measures: dict[str, float], server: str | None = None, far: str | None = None, label: str | None = None) -> None:
    """Adds this run's headline figures to all_runs.csv, which 08_compare_runs.ipynb reads."""
    new = not RUNS.exists()
    with open(RUNS, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if new:
            writer.writerow(RUN_COLUMNS)
        for name, value in measures.items():
            writer.writerow((f"{STARTED:%Y-%m-%d %H:%M:%S}", settings.LABEL if label is None else label,
                             settings.SERVER if server is None else server, settings.FAR_END if far is None else far, TEST, name, "" if value is None else f"{value:.4f}"))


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
    options = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, **options}
    process = subprocess.Popen([str(c) for c in command], **options)
    _tie_to_kernel(process)
    _running.append(process)
    return process


_job = None


def _tie_to_kernel(process: subprocess.Popen) -> None:
    """Asks Windows to end the process when this kernel ends, however it ends, so nothing is left holding a port."""
    global _job
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes as w
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = w.HANDLE
    kernel32.CreateJobObjectW.argtypes = (w.LPVOID, w.LPCWSTR)
    kernel32.SetInformationJobObject.argtypes = (w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD)
    kernel32.AssignProcessToJobObject.argtypes = (w.HANDLE, w.HANDLE)
    if _job is None:
        class Basic(ctypes.Structure):
            _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", w.DWORD), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t),
                        ("e", w.DWORD), ("f", ctypes.c_size_t), ("g", w.DWORD), ("h", w.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("Basic", Basic), ("io", ctypes.c_uint64 * 6), ("i", ctypes.c_size_t), ("j", ctypes.c_size_t), ("k", ctypes.c_size_t), ("l", ctypes.c_size_t)]

        limits = Extended()
        limits.Basic.LimitFlags = 0x2000          # end the processes when the job's last handle closes
        _job = kernel32.CreateJobObjectW(None, None)
        kernel32.SetInformationJobObject(_job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
    kernel32.AssignProcessToJobObject(_job, w.HANDLE(int(process._handle)))


def programs() -> tuple[list[tuple], list[str]]:
    """Is every program in the folder, the same as when it was packed, and does it start?  (rows for a table, what is wrong)"""
    from twampy_stats import BOOTSTRAP
    packed = {}
    listing = ROOT / "programs.sha256"
    if listing.exists():
        packed = {name: digest for digest, name in (line.split("  ", 1) for line in listing.read_text().splitlines() if line.strip())}
    wanted = (("irtt", IRTT, [IRTT, "version"]), ("Crusader", CRUSADER, [CRUSADER, "--version"]), ("Trippy", TRIPPY, [TRIPPY, "--version"]),
              ("twampy", TWAMPY_SRC / "twampy" / "__main__.py", [sys.executable, "-I", "-c", BOOTSTRAP, TWAMPY_SRC, "--version"]), ("PingTracer", PINGTRACER, None))
    rows, wrong = [], []
    for name, path, command in wanted:
        if not path.exists():
            rows.append((name, "MISSING", "", "", str(path)))
            wrong.append(f"{name} is missing: copy the whole link-test-tools folder again (the programs are not in the git repository)")
            continue
        relative = path.relative_to(ROOT).as_posix()
        same = "not listed" if relative not in packed else "yes" if hashlib.sha256(path.read_bytes()).hexdigest() == packed[relative] else "NO"
        says = "not tried (a window)"
        if command:
            try:
                done = subprocess.run([str(c) for c in command], capture_output=True, text=True, errors="replace", timeout=30, stdin=subprocess.DEVNULL)
                says = ((done.stdout or done.stderr).strip().splitlines() or [""])[0] if done.returncode == 0 else f"FAILED: {(done.stderr or done.stdout).strip()[:80]}"
            except (OSError, subprocess.TimeoutExpired) as why:
                says = f"FAILED: {why}"
        if same == "NO":
            wrong.append(f"{name} is not the file that was packed: copy the folder again")
        if says.startswith("FAILED"):
            wrong.append(f"{name} does not start ({says}). Windows or antivirus may be blocking it")
        rows.append((name, "found", same, says, str(path)))
    return rows, wrong


PROGRAM_HEADINGS = ("program", "", "as packed", "it says", "where")


# ----------------------------------------------------------- being the server


class Server:
    """Runs all three far ends on this machine, for server.ipynb."""

    def __init__(self) -> None:
        self.processes: dict[str, subprocess.Popen] = {}
        self.logs: dict[str, Path] = {}
        self.began: dict[str, datetime] = {}

    def start(self) -> None:
        from twampy_stats import BOOTSTRAP
        importlib.reload(settings)
        listen = settings.LISTEN_ON.strip()
        if listen and listen not in addresses():
            raise ValueError(f"LISTEN_ON = {listen!r} in settings.py is not an address of this machine ({', '.join(addresses())}).")
        folder = Path(tempfile.gettempdir()) / "link-test-server"
        folder.mkdir(exist_ok=True)
        commands = {"irtt": [IRTT, "server", "-b", f"{listen}:{settings.IRTT_PORT}"],
                    "twampy": [sys.executable, "-I", "-u", "-c", BOOTSTRAP, TWAMPY_SRC, "responder", f"{listen}:{settings.TWAMPY_PORT}"],
                    "crusader": [CRUSADER, "serve", "--port", settings.CRUSADER_PORT]}
        for name, command in commands.items():
            if name in self.processes and self.processes[name].poll() is None:
                continue
            self.logs[name] = folder / f"{name}.log"
            with open(self.logs[name], "wb") as log:
                self.processes[name] = start(command, stdout=log, stderr=subprocess.STDOUT)
            self.began[name] = datetime.now()
        time.sleep(2)
        self.status()

    def status(self) -> None:
        ports = {"irtt": f"UDP {settings.IRTT_PORT}", "twampy": f"UDP {settings.TWAMPY_PORT}", "crusader": f"TCP and UDP {settings.CRUSADER_PORT}"}
        rows = []
        for name, process in self.processes.items():
            lines = [line.strip() for line in self.logs[name].read_text(encoding="utf-8", errors="replace").splitlines() if line.strip() and "NoDSCPSupport" not in line]
            running = process.poll() is None
            rows.append((name, ports[name], f"running since {self.began[name]:%H:%M:%S}" if running else "STOPPED: is it already running in another window?",
                         lines[-1][:90] if lines else ""))
        table(("", "port", "", "last thing it said"), rows)

    def stop(self) -> None:
        for process in self.processes.values():
            if process.poll() is None:
                process.kill()
                process.wait()
        self.processes.clear()
        print("stopped")


def addresses() -> list[str]:
    """This machine's IPv4 addresses, the one it uses for its network first (others are often virtual adapters such as WSL's)."""
    found = sorted({info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)})
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))          # a documentation address; connecting a UDP socket sends nothing
        main = probe.getsockname()[0]
        found = [main] + [a for a in found if a != main]
    return found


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


def crusader_answers(address: str) -> str:
    try:
        socket.create_connection((address, settings.CRUSADER_PORT), timeout=5).close()
        return ""
    except OSError as why:
        return str(why)


@contextlib.contextmanager
def far_end(tool: str):
    """In a rehearsal starts the tool's far end here and stops it afterwards; otherwise checks that the real one answers."""
    process = None
    if rehearsal():
        process = {"irtt": lambda: irtt_server(settings.IRTT_PORT), "twampy": lambda: twampy_responder(settings.TWAMPY_PORT),
                   "crusader": lambda: start([CRUSADER, "serve"])}[tool]()
        time.sleep(1.5)
    try:
        problem = check(tool)
        if problem:
            raise RuntimeError(f"{tool} did not answer at {settings.SERVER}, {settings.FAR_END} ({problem}). On the far machine run server.ipynb (or far-end-{tool}.cmd), and allow it through the firewall there.")
        yield
    finally:
        if process is not None:
            process.kill()
            process.wait()


def check(tool: str, address: str | None = None) -> str:
    """Empty if the server's far end of this tool answers, else why not."""
    address = address or settings.FAR_END
    if tool == "irtt":
        return irtt_answers(f"{address}:{settings.IRTT_PORT}")
    if tool == "twampy":
        return twampy_answers(f"{address}:{settings.TWAMPY_PORT}")
    return crusader_answers(address)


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


def run_trippy() -> bool:
    """Starts test-trippy.cmd (Windows asks for Administrator) and waits for its three files."""
    import trippy_stats
    results = ROOT / "results"
    results.mkdir(exist_ok=True)
    before = set(trippy_stats.runs(results))
    subprocess.Popen(["cmd", "/c", "start", "", str(ROOT / "test-trippy.cmd"), settings.FAR_END, str(settings.TRIPPY_ROUNDS), str(settings.TRIPPY_TCP_PORT)])
    print("Choose Yes when Windows asks. Waiting for Trippy to finish (Interrupt stops the waiting)...")
    deadline = time.monotonic() + settings.TRIPPY_ROUNDS + 90       # at most 1 s a round
    while time.monotonic() < deadline:
        for stamp, kinds in trippy_stats.runs(results).items():
            if stamp not in before and len(kinds) == 3:
                print(f"finished: {stamp}")
                return True
        for problem in results.glob("trippy *.err"):
            if problem.stat().st_mtime > STARTED.timestamp() and problem.stat().st_size:
                print(f"{problem.name}: {problem.read_text(errors='replace').strip()}")
                return False
        time.sleep(1)
    print("Nothing was saved. Was the Administrator question answered with No?")
    return False


def two(value: float | None) -> str:
    return "-" if value is None or value != value else f"{value:.2f}"


def summary_rows(sides: dict) -> list[tuple]:
    return [(name, s.pings, f"{s.loss_percent:.2f}", two(s.baseline), two(s.median), two(s.p95), two(s.p99), two(s.maximum), two(s.jitter))
            for name, (s, _) in sides.items()]


SUMMARY_HEADINGS = ("", "probes", "loss %", "fastest", "median", "95%", "worst 1%", "max", "jitter")


def bars(groups: list[str], series: dict[str, list[float]], title: str, unit: str, places: int = 2):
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
        rows_at = [r + (i - (len(series) - 1) / 2) * height for r in range(rows)]
        ax.barh(rows_at, values, height=height, color=colours[i], edgecolor=SURFACE, linewidth=2, label=name)
        for y, v in zip(rows_at, values):
            ax.text((v if v == v else 0) + top * 0.01, y, f"{v:.{places}f}" if v == v else "-", va="center", fontsize=8.5, color=INK_2)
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


def analyse(csv_path: Path) -> None:
    """Histograms, spikes and the deeper analysis of one recording, shown in the notebook."""
    import ping_deep
    import ping_export
    import ping_histogram
    import ping_spikes
    hosts = ping_export.read_export(csv_path)
    spikes = ping_spikes.analyse(hosts)
    # How hosts moved together is only worth printing for separate hosts: a round trip contains its own outbound and inbound.
    one_link = all(host.endswith(("outbound", "inbound", "round trip")) for host in hosts)
    print(ping_spikes.report(spikes, [] if one_link else ping_spikes.relate(hosts, spikes)))
    show(ping_spikes.figure_spikes(hosts, spikes), "spikes")
    for host, pings in hosts.items():
        if one_link and host.endswith("round trip"):
            continue                    # the two directions say everything the round trip does
        times = ping_export.choose_times(pings)
        show(ping_histogram.figure_host(ping_export.summarise(host, pings), pings, times), f"histogram {host}")
        deep = ping_deep.analyse_host(host, pings, times)
        print(ping_deep.report(deep))
        show(ping_deep.figure_host(deep), f"deep {host}")
