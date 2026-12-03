#!/usr/bin/env python3
"""Records a link without stopping, until told to stop.  Each job writes its own files as it goes.

    py -3.15 recorder.py            start (settings.py says which jobs, and where to)
    py -3.15 recorder.py --stop     ask a running recorder to stop
    py -3.15 recorder.py --status   what it is doing

Jobs, chosen by RECORD in notebooks/settings.py:

    "each way"        irtt, a probe every 100 ms, to SERVERS[SERVER]
    "call"            irtt, call-shaped (172 bytes every 20 ms), to SERVERS[SERVER]
    "server"          the far end, on the other machine: irtt's server, and Crusader's and twampy's, so that the
                      notebooks' tests can connect whenever they are run
    "oneway send"     MGEN sending probe, call and look-alike to ONEWAY_TO without end
    "oneway receive"  MGEN receiving them (on the other machine)

The server is never restarted on purpose: that would cut off the clients.

irtt writes each run's JSON only when the run ends, and its endless mode leaves out lost packets entirely, so irtt is run in
pieces of RECORD_PIECE_MINUTES, each started a little before the last ends: every file is complete, says which way each lost
probe went, and a crash loses one piece at most.  A client whose server has gone keeps running without a word, so pieces
also put a limit on that.  MGEN writes every packet as it goes (flush).  Every RECORD_FILE_MINUTES the running MGEN is told to carry on in a new file
(its run-time control, "mgen instance NAME output FILE"); restarting it instead lost up to 65 packets each time.

Every program it starts is restarted if it stops.  Files go in RECORD_FOLDER/<job>/<date>/; status.json and recorder.log
beside them say what it is doing.

Not losing data: nothing is deleted unless RECORD_MAX_GB is set (then the oldest days go first); if the disk gets down to
RECORD_MIN_FREE_GB it stops, saying so, rather than delete anything.  While it runs it asks Windows not to sleep (only while
it runs; the power settings are not changed).  Asked to stop, it lets the irtt pieces under way finish and save first.
"""

from __future__ import annotations

import argparse
import gzip
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import oneway  # noqa: E402
from twampy_stats import BOOTSTRAP  # noqa: E402
import winjob  # noqa: E402

ROOT = HERE.parent if (HERE.parent / "irtt").is_dir() else HERE.parent / "dist" / "link-test-tools"
SETTINGS = next(p for p in (ROOT / "notebooks" / "settings.py", HERE / "notebooks" / "settings.py") if p.exists())
IRTT, MGEN = ROOT / "irtt" / "irtt.exe", ROOT / "mgen" / "mgen.exe"
CRUSADER, TWAMPY_SRC = ROOT / "crusader" / "crusader.exe", ROOT / "twampy" / "src"
LOCK_PORT = 47998                       # held while a recorder runs, so that only one does
JOBS = ("each way", "call", "server", "oneway send", "oneway receive")
OVERLAP = 3                             # seconds each irtt piece starts before the last one ends


def settings():
    spec = importlib.util.spec_from_file_location("settings", SETTINGS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def folder_of(s) -> Path:
    return Path(getattr(s, "RECORD_FOLDER", "") or ROOT / "results" / "recordings")


class Recorder:
    def __init__(self) -> None:
        self.s = settings()
        self.base = folder_of(self.s)
        self.base.mkdir(parents=True, exist_ok=True)
        self.stopping = threading.Event()
        self.status: dict[str, dict] = {}
        self.lock = threading.Lock()
        self.log_file = open(self.base / "recorder.log", "a", encoding="utf-8")

    # ------------------------------------------------------------ housekeeping

    def log(self, text: str) -> None:
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}"
        with self.lock:
            try:
                self.log_file.write(line + "\n")
                self.log_file.flush()
            except (OSError, ValueError):
                pass                          # a log that cannot be written must not stop the recording

    def note(self, job: str, **fields) -> None:
        with self.lock:
            self.status.setdefault(job, {"restarts": 0}).update(fields)

    def write_status(self) -> None:
        """status.json, replaced whole.  Something else holding it open (a notebook, an editor, antivirus, OneDrive) makes the
        replace fail for a moment on Windows; that is skipped and tried again next time, never allowed to stop the recording."""
        with self.lock:
            body = {"updated": datetime.now().isoformat(timespec="seconds"), "jobs": self.status, "folder": str(self.base)}
        temporary = self.base / "status.json.tmp"
        try:
            temporary.write_text(json.dumps(body, indent=1), encoding="utf-8")
            os.replace(temporary, self.base / "status.json")
            self.status_failures = 0
        except OSError as why:
            self.status_failures = getattr(self, "status_failures", 0) + 1
            if self.status_failures in (1, 100, 1000):
                self.log(f"could not update status.json ({why}); recording carries on")

    def day_folder(self, job: str) -> Path:
        folder = self.base / job.replace(" ", "-") / f"{datetime.now():%Y-%m-%d}"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def keep_within_limit(self) -> None:
        floor = float(getattr(self.s, "RECORD_MIN_FREE_GB", 2)) * 1e9
        free = shutil.disk_usage(self.base).free
        if free < floor and not self.stopping.is_set():
            self.log(f"STOPPING: only {free / 1e9:.1f} GB left on the disk (RECORD_MIN_FREE_GB = {floor / 1e9:g}); nothing has been deleted. "
                     "Move the recordings somewhere else, then start it again.")
            self.note("recorder", last_problem="stopped: disk nearly full", last_problem_at=datetime.now().isoformat(timespec="seconds"))
            self.stopping.set()
        limit = float(getattr(self.s, "RECORD_MAX_GB", 0) or 0) * 1e9
        if not limit:
            return                            # keep everything
        days = sorted((d for job in self.base.iterdir() if job.is_dir() for d in job.iterdir() if d.is_dir()), key=lambda d: d.name)
        size = sum(f.stat().st_size for f in self.base.rglob("*") if f.is_file())
        today = f"{datetime.now():%Y-%m-%d}"
        while size > limit and days and days[0].name < today:
            oldest = days.pop(0)
            freed = sum(f.stat().st_size for f in oldest.rglob("*") if f.is_file())
            shutil.rmtree(oldest, ignore_errors=True)
            size -= freed
            self.log(f"over {limit / 1e9:g} GB: deleted {oldest.parent.name}/{oldest.name} ({freed / 1e6:.0f} MB)")

    def sleep(self, seconds: float) -> bool:
        """Waits; returns False if the recorder is stopping."""
        return not self.stopping.wait(seconds)

    def start(self, job: str, command: list, out=None) -> subprocess.Popen:
        handle = open(out, "ab") if out else subprocess.DEVNULL
        try:
            process = subprocess.Popen([str(c) for c in command], stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        finally:
            if out:
                handle.close()
        winjob.tie(process)
        return process

    # ------------------------------------------------------------------ the jobs

    def irtt_pieces(self, job: str, interval_ms: float, length: int) -> None:
        """Back-to-back irtt runs, each its own complete JSON file."""
        to = f"{self.s.FAR_END}:{self.s.IRTT_PORT}"
        minutes = float(getattr(self.s, "RECORD_PIECE_MINUTES", 5))
        running: list[tuple[subprocess.Popen, Path, float]] = []
        failures = 0
        while not self.stopping.is_set():
            folder = self.day_folder(job)
            name = folder / f"{datetime.now():%H-%M-%S}"          # irtt adds .json.gz itself
            k = 2
            while name.with_name(name.name + ".json.gz").exists() or name.with_name(name.name + ".said.txt").exists():
                name = folder / f"{datetime.now():%H-%M-%S} ({k})"   # the clock went back (summer time ending): never overwrite
                k += 1
            process = self.start(job, [IRTT, "client", "-Q", "-i", f"{interval_ms:g}ms", "-l", length, "-d", f"{minutes * 60:g}s", "-o", name, to],
                                 out=folder / f"{name.name}.said.txt")
            running.append((process, name, time.monotonic()))
            self.note(job, state="recording", to=to, piece=f"{folder.name}/{name.name}")
            # wait until it is time to start the next piece, keeping an eye on the ones still running
            due = time.monotonic() + minutes * 60 - OVERLAP
            while time.monotonic() < due and not self.stopping.is_set():
                for p, n, began in list(running):
                    if p.poll() is not None:
                        running.remove((p, n, began))
                        self.finished(job, p, n, began, minutes)
                        if p is process and time.monotonic() - began < minutes * 60 - 10:
                            failures += 1
                            due = time.monotonic() + min(60, 5 * failures)       # it stopped early: try again soon
                        elif p is process:
                            failures = 0
                    elif time.monotonic() - began > minutes * 60 + 90:
                        p.kill()
                        self.log(f"{job}: {n.name} ran on past its end and was stopped")
                self.sleep(1)
        for p, n, began in running:            # asked to stop: let each piece finish and save, as irtt only writes at the end
            try:
                p.wait(timeout=max(5, minutes * 60 + 30 - (time.monotonic() - began)))
                self.finished(job, p, n, began, minutes)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
                self.log(f"{job}: the piece {n.name} did not finish in time and was not saved")

    def finished(self, job: str, process: subprocess.Popen, name: Path, began: float, minutes: float) -> None:
        said = name.parent / f"{name.name}.said.txt"
        text = said.read_text(errors="replace").strip() if said.exists() else ""
        saved = name.with_name(name.name + ".json.gz")
        if process.returncode == 0 and saved.exists():
            said.unlink(missing_ok=True)
            self.note(job, last_saved=f"{name.parent.name}/{saved.name}", last_saved_at=datetime.now().isoformat(timespec="seconds"))
            self.keep_within_limit()
        else:
            with self.lock:
                self.status.setdefault(job, {"restarts": 0})["restarts"] += 1
            said = (text.splitlines() or ["(nothing said)"])[-1][:200]
            if "clock mismatch" in text:      # irtt panics like this when the far end never answered at all (seen when the server was still starting)
                said = "the far end did not answer (irtt then stops with a 'clock mismatch' panic); trying again"
            elif text.lstrip().startswith("panic:"):
                said = text.strip().splitlines()[0][:200]
            self.note(job, last_problem=said, last_problem_at=datetime.now().isoformat(timespec="seconds"))
            self.log(f"{job}: {name.name} ended after {time.monotonic() - began:.0f} s with code {process.returncode}: {said}")

    def keep_running(self, job: str, command_for, fresh_files: bool, out_name: str) -> None:
        """One program that should always be running.  With fresh_files, a new one (and file) every RECORD_FILE_MINUTES, started before the last stops."""
        current, failures = None, 0
        while not self.stopping.is_set():
            renew = time.monotonic() + float(getattr(self.s, "RECORD_FILE_MINUTES", 60)) * 60
            folder = self.day_folder(job)
            out = folder / f"{datetime.now():%H-%M-%S} {out_name}"
            fresh = self.start(job, command_for(out), out=folder / f"{out.stem}.said.txt")
            if current is not None:
                time.sleep(0.5)                  # the new one is listening before the old one goes
                self.stop_one(current)
            current = (fresh, out)
            self.note(job, state="running", file=f"{folder.name}/{out.name}", since=datetime.now().isoformat(timespec="seconds"))
            while not self.stopping.is_set() and fresh.poll() is None and (not fresh_files or time.monotonic() < renew):
                self.sleep(1)
            if fresh.poll() is not None and not self.stopping.is_set():
                failures += 1
                with self.lock:
                    self.status[job]["restarts"] += 1
                said = folder / f"{out.stem}.said.txt"
                self.log(f"{job}: stopped by itself (code {fresh.returncode}); restarting. {said.read_text(errors='replace').strip()[-200:] if said.exists() else ''}")
                current = None
                self.squeeze(out)
                if not self.sleep(min(60, 2 * failures)):
                    break
            else:
                failures = 0
        if current:
            self.stop_one(current)

    def mgen_receive(self, job: str, listen: list) -> None:
        """One MGEN receiving without end; every RECORD_FILE_MINUTES it is told to write to a new file, without stopping."""
        name = f"link-test-rx-{os.getpid()}"
        failures = 0
        while not self.stopping.is_set():
            folder = self.day_folder(job)
            out = folder / f"{datetime.now():%H-%M-%S} mgen.drc"
            said = folder / f"{out.stem}.said.txt"
            process = self.start(job, [MGEN, "instance", name, "ipv4", "epochtimestamp", "rxbuffer", 8000000, "flush", *listen, "output", out], out=said)
            self.note(job, state="running", file=f"{folder.name}/{out.name}", since=datetime.now().isoformat(timespec="seconds"))
            renew = time.monotonic() + float(getattr(self.s, "RECORD_FILE_MINUTES", 60)) * 60
            while not self.stopping.is_set() and process.poll() is None:
                if time.monotonic() >= renew:
                    folder = self.day_folder(job)
                    fresh = folder / f"{datetime.now():%H-%M-%S} mgen.drc"
                    told = subprocess.run([str(MGEN), "instance", name, "output", str(fresh)], capture_output=True, text=True, timeout=30,
                                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    if fresh.exists():
                        self.squeeze(out)
                        out = fresh
                        self.note(job, file=f"{folder.name}/{out.name}")
                    else:
                        self.log(f"{job}: could not move MGEN to a new file ({(told.stdout + told.stderr).strip()[-150:]}); carrying on in the old one")
                    renew = time.monotonic() + float(getattr(self.s, "RECORD_FILE_MINUTES", 60)) * 60
                self.sleep(1)
            if process.poll() is None:
                winjob.stop(process)
                self.squeeze(out)
                break
            failures += 1
            with self.lock:
                self.status[job]["restarts"] += 1
            self.log(f"{job}: stopped by itself (code {process.returncode}); restarting. {said.read_text(errors='replace').strip()[-200:] if said.exists() else ''}")
            self.squeeze(out)
            if not self.sleep(min(60, 2 * failures)):
                break

    def stop_one(self, current) -> None:
        process, out = current
        winjob.stop(process)
        self.squeeze(out)

    def squeeze(self, out: Path) -> None:
        """Compresses a finished file in the background."""
        def run() -> None:
            if out.exists() and out.stat().st_size:
                with open(out, "rb") as source, gzip.open(str(out) + ".gz", "wb") as target:
                    shutil.copyfileobj(source, target)
                out.unlink()
            said = out.parent / f"{out.stem}.said.txt"
            if said.exists() and not [l for l in said.read_text(errors="replace").splitlines() if "rror" in l]:
                said.unlink()
            self.keep_within_limit()
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------------ running

    def run(self) -> None:
        wanted = [j for j in getattr(self.s, "RECORD", []) if j in JOBS]
        unknown = [j for j in getattr(self.s, "RECORD", []) if j not in JOBS]
        if unknown:
            self.log(f"not recognised in RECORD, so left out: {unknown}")
        if not wanted:
            self.log("RECORD in settings.py names no jobs; nothing to do")
            return
        to = self.s.ONEWAY_TO
        group = getattr(self.s, "ONEWAY_GROUP", "")
        listen = getattr(self.s, "ONEWAY_LISTEN_ON", "")
        mgen_more = (f" INTERFACE {__import__('mgen_run').adapter(self.s.ONEWAY_FROM)}" if self.s.ONEWAY_FROM and oneway.is_group(to) else "") + (" TTL 16" if oneway.is_group(to) else "")
        script = self.base / "oneway-send.mgn"
        if "oneway send" in wanted:
            # no COUNT and no OFF: MGEN sends until it is stopped
            script.write_text("".join(f"1.0 ON {k} UDP DST {to}/{port} JITTER [{1000 / ms:.6f} {size} 0.49]{mgen_more}\n"
                                      for k, (name, (port, size, ms, _)) in enumerate(oneway.STREAMS.items(), 1)))
        ports = ",".join(str(s[0]) for s in oneway.STREAMS.values())
        join = [x for p in oneway.STREAMS.values() for x in ("event", f"JOIN {group} PORT {p[0]}")] if group else []
        work = {
            "each way": lambda: self.irtt_pieces("each way", 100, 0),
            "call": lambda: self.irtt_pieces("call", 20, 172),
            "server": lambda: self.keep_running("server", lambda out: [IRTT, "server", "-b", f"{getattr(self.s, 'LISTEN_ON', '')}:{self.s.IRTT_PORT}"], False, "irtt-server.txt"),
            "oneway send": lambda: self.keep_running("oneway send", lambda out: [MGEN, "ipv4", "epochtimestamp", "precise", "on", "nolog", "input", script], False, "mgen-send.txt"),
            "oneway receive": lambda: self.mgen_receive("oneway receive", ["event", f"LISTEN UDP {ports}", *join]),
            "crusader server": lambda: self.keep_running("crusader server", lambda out: [CRUSADER, "serve", "--port", self.s.CRUSADER_PORT],
                                                          False, "crusader-server.txt"),
            "twampy server": lambda: self.keep_running("twampy server", lambda out: [sys.executable, "-I", "-u", "-c", BOOTSTRAP, TWAMPY_SRC, "responder",
                                                                                        f"{getattr(self.s, 'LISTEN_ON', '')}:{self.s.TWAMPY_PORT}"],
                                                        False, "twampy-responder.txt"),
        }
        if "server" in wanted:               # the notebooks' other tests can then connect whenever they are run
            wanted += [j for j, there in (("crusader server", CRUSADER.exists()), ("twampy server", (TWAMPY_SRC / "twampy").is_dir())) if there]
        self.log(f"started: {', '.join(wanted)}; far end {self.s.FAR_END}; files in {self.base}")
        self.log("asked Windows not to sleep while recording: " + ("accepted" if awake(True) else "REFUSED; set the PC not to sleep, or it will stop recording"))
        threads = [threading.Thread(target=self.guard, args=(job, work[job]), daemon=True, name=job) for job in wanted]
        for t in threads:
            t.start()
        while not self.stopping.is_set():
            if (self.base / "STOP").exists():
                (self.base / "STOP").unlink(missing_ok=True)
                self.log("asked to stop")
                self.stopping.set()
                break
            try:
                self.write_status()
                awake(True)                   # renewed now and then, in case Windows forgot
            except Exception as why:          # noqa: BLE001 -- the jobs keep recording whatever happens here
                self.log(f"main loop: {why!r}; carrying on")
            self.sleep(5)
        if any(j in wanted for j in ("each way", "call")):
            self.log(f"waiting up to {float(getattr(self.s, 'RECORD_PIECE_MINUTES', 2)):g} minutes for the irtt pieces under way to save")
        for t in threads:
            t.join(timeout=float(getattr(self.s, "RECORD_PIECE_MINUTES", 2)) * 60 + 60)
        awake(False)
        forget_instances()
        self.note("recorder", state="stopped")
        self.write_status()
        self.log("stopped")

    def guard(self, job: str, work) -> None:
        """Keeps a job going even if its own code fails."""
        while not self.stopping.is_set():
            try:
                work()
            except Exception as why:          # noqa: BLE001 -- whatever happens, keep recording
                self.log(f"{job}: {why!r}; starting it again in 30 s")
                self.note(job, state="restarting after an error", last_problem=repr(why)[:200])
                self.sleep(30)


def awake(on: bool) -> bool:
    """Asks Windows not to sleep while recording (ES_CONTINUOUS | ES_SYSTEM_REQUIRED); the power settings are left alone."""
    if sys.platform == "win32":
        import ctypes
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x00000001 if on else 0)))   # 0 means refused
    return False


def forget_instances() -> None:
    """MGEN's run-time control notes its port in the registry; a stopped MGEN cannot take its note away, so this does."""
    if sys.platform != "win32":
        return
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Protokit", 0, winreg.KEY_ALL_ACCESS) as key:
            names = [winreg.EnumValue(key, k)[0] for k in range(winreg.QueryInfoKey(key)[1])]
            for name in names:
                if name.startswith("link-test-rx-"):
                    winreg.DeleteValue(key, name)
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record a link without stopping.")
    parser.add_argument("--stop", action="store_true", help="ask a running recorder to stop")
    parser.add_argument("--status", action="store_true", help="print what it is doing")
    args = parser.parse_args(argv)
    base = folder_of(settings())
    if args.stop:
        base.mkdir(parents=True, exist_ok=True)
        (base / "STOP").write_text("stop", encoding="utf-8")
        print("asked the recorder to stop; it lets the irtt pieces under way save first, so this can take up to RECORD_PIECE_MINUTES")
        return 0
    if args.status:
        status = base / "status.json"
        print(status.read_text(encoding="utf-8") if status.exists() else "no recorder has run here yet")
        return 0
    guard = socket.socket()
    try:
        guard.bind(("127.0.0.1", LOCK_PORT))      # only one recorder at a time on this machine
    except OSError:
        print("a recorder is already running on this machine")
        return 1
    (base / "STOP").unlink(missing_ok=True)
    forget_instances()
    Recorder().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
