#!/usr/bin/env python3
"""Builds MGEN 5.1.1 for Windows from NRL's source, with changes.  Needs Visual Studio's C++ tools.

    py -3.15 build_mgen.py SOURCE-FOLDER OUTPUT.exe

The changes (the source folder itself is not touched; a patched copy is built):

protolib/src/common/protoDispatcher.cpp
  1. a dispatcher with no message window waits with WaitForMultipleObjectsEx instead of MsgWaitForMultipleObjectsEx.  Measured,
     40 minutes side by side on one PC: 254 freezes of 0.1 to 0.7 s with the old wait, 0 with the new
  2. with precise timing, asks Windows for a 1 ms tick while running, wakes 2 ms early and waits out the rest.  Measured: 95 to
     100% of "every 20 ms" packets within 1 ms of their slot; NRL's own Windows program 5 to 8%
  3. the array of wait handles records its new size when it grows (it did not, and more than 32 sockets corrupted memory), and
     one SetIndex(-1) that should be SetOutdex(-1)
protolib/include/protoDefs.h
  4. stamps packets with GetSystemTimePreciseAsFileTime (Windows 8 or newer)
protolib/src/common/protoApp.cpp
  5. never makes the message window or waits for Enter (this build is always run by a script)
protolib/src/common/protoPipe.cpp
  6a. "mgen instance NAME" keeps its registry entry under the current user, so it works without Administrator
include/mgen*.h, src/common/mgen*.cpp
  6. lets a network adapter's whole Windows identifier (38 characters) be given; 15 was the limit

It is built as a console program with the C++ runtime inside, so nothing else has to be installed to run it.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROTOLIB = ("Address App Bitmask Cap Channel Debug Dispatcher Event File Graph LFSR List Net Pipe Pkt PktARP PktETH PktIP PktRTP Queue RouteMgr "
            "RouteTable Serial Socket Space String Time Timer Tree Vif").split()
MGEN = "mgen mgenAnalytic mgenApp mgenAppSinkTransport mgenEvent mgenFlow mgenMsg mgenPattern mgenPayload mgenSequencer mgenTransport".split()
NAME = "(strncpy({0}, {1}, 63), {0}[63] = 0)"
EDITS = {
    "protolib/include/protoDefs.h": (
        ("        GetSystemTimeAsFileTime(&ft);\n#endif // if/else _WIN32_WCE\n        ULARGE_INTEGER usecTotal",
         "#if (_WIN32_WINNT >= 0x0602)\n        GetSystemTimePreciseAsFileTime(&ft);  // well under a microsecond, rather than the system tick\n"
         "#else\n        GetSystemTimeAsFileTime(&ft);\n#endif // if/else Windows 8 or newer\n#endif // if/else _WIN32_WCE\n        ULARGE_INTEGER usecTotal"),),
    "protolib/src/common/protoDispatcher.cpp": (
        ("#include <process.h>  // for _beginthreadex() and _endthreadex()\n",
         "#include <process.h>  // for _beginthreadex() and _endthreadex()\n#include <mmsystem.h>  // for timeBeginPeriod()\n#pragma comment(lib, \"winmm.lib\")\n"),
        ("    // If (false == precise_timing) enforce minimum delay of 1 msec\n    // (Note the busy-wait",
         "    // With precise timing, wake early and let the zero-length waits that follow use up the remainder\n"
         "    if (precise_timing && (INFINITE != msec)) msec = (msec > 2) ? (msec - 2) : 0;\n"
         "    // If (false == precise_timing) enforce minimum delay of 1 msec\n    // (Note the busy-wait"),
        ("    wait_status =  MsgWaitForMultipleObjectsEx(stream_count,   // number of handles in array\n",
         "    if (NULL == msg_window)\n"
         "    {\n"
         "        // No message window, so there are no window messages to wait for\n"
         "#ifndef _WIN32_WCE\n"
         "        static bool fineTick = false;\n"
         "        if (precise_timing && !fineTick)\n"
         "        {\n"
         "            timeBeginPeriod(1);  // kept until the process ends; asking afresh for every wait does not work\n"
         "            fineTick = true;\n"
         "        }\n"
         "        if (stream_count > 0)\n"
         "        {\n"
         "            wait_status = WaitForMultipleObjectsEx(stream_count, stream_handles_array, FALSE, msec, TRUE);\n"
         "        }\n"
         "        else\n"
         "        {\n"
         "            SleepEx(msec, TRUE);\n"
         "            wait_status = WAIT_TIMEOUT;\n"
         "        }\n"
         "        return;\n"
         "#endif // !_WIN32_WCE\n"
         "    }\n"
         "    wait_status =  MsgWaitForMultipleObjectsEx(stream_count,   // number of handles in array\n"),
        ("        stream_handles_array = hPtr;\n        stream_ptrs_array = iPtr;\n        return true;",
         "        stream_handles_array = hPtr;\n        stream_ptrs_array = iPtr;\n        stream_array_size = newSize;\n        return true;"),
        ("                Win32RemoveStream(stream.GetOutdex());\n                stream.SetIndex(-1);\n            }  \n            stream.ClearNotifyFlags();",
         "                Win32RemoveStream(stream.GetOutdex());\n                stream.SetOutdex(-1);\n            }  \n            stream.ClearNotifyFlags();")),
    "protolib/src/common/protoApp.cpp": (
        ("    return ProtoMain(argc, argv, pauseForUser);\n}  // end Win32ProtoMainConsole()", "    return ProtoMain(argc, argv, false);\n}  // end Win32ProtoMainConsole()"),),
    # "mgen instance NAME ..." (run-time control) records its port per user, so it works without Administrator
    "protolib/src/common/protoPipe.cpp": (("RegOpenKeyEx(HKEY_LOCAL_MACHINE", "RegOpenKeyEx(HKEY_CURRENT_USER"),
                                          ("RegCreateKeyEx(HKEY_LOCAL_MACHINE", "RegCreateKeyEx(HKEY_CURRENT_USER")),
    # room for a whole adapter identifier (38 characters), always ended properly
    "include/mgen.h": (
        ("strncpy(interface_name, interfaceName, 16)", NAME.format("interface_name", "interfaceName")), ("interface_name[16]", "interface_name[64]"),
        ("strncpy(default_interface, interfaceName, 16)", NAME.format("default_interface", "interfaceName")), ("default_interface[16]", "default_interface[64]")),
    "include/mgenEvent.h": (("interface_name[16]", "interface_name[64]"),),
    "include/mgenTransport.h": (("interface_name[16]", "interface_name[64]"), ("strcpy(interface_name,interfaceName)", NAME.format("interface_name", "interfaceName"))),
    "src/common/mgenEvent.cpp": (("strncpy(interface_name, fieldBuffer, 15)", "strncpy(interface_name, fieldBuffer, 63)"), ("interface_name[15]", "interface_name[63]")),
    "src/common/mgenTransport.cpp": (("strncpy(interface_name, interfaceName, 16);\n    }\n    else\n    {\n        interface_name[0]", NAME.format("interface_name", "interfaceName") + ";\n    }\n    else\n    {\n        interface_name[0]"),),
    "src/common/mgen.cpp": (("        strncpy(interface_name, interfaceName, 16);\n", "        " + NAME.format("interface_name", "interfaceName") + ";\n"),
                            ("interfaceName, 16)", "interfaceName, 64)"), ("next->GetMulticastInterface(), 16)", "next->GetMulticastInterface(), 64)")),
}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print(__doc__)
        return 1
    source, output = Path(argv[0]).resolve(), Path(argv[1]).resolve()
    vswhere = Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe")
    studio = subprocess.run([str(vswhere), "-latest", "-property", "installationPath"], capture_output=True, text=True).stdout.strip()
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder) / "mgen"
        for part in ("src/common", "src/win32", "include", "protolib/src/common", "protolib/src/win32", "protolib/include"):
            if (source / part).is_dir():
                shutil.copytree(source / part, work / part)
        for name, changes in EDITS.items():
            text = (work / name).read_bytes().decode("latin-1").replace("\r\n", "\n")
            for old, new in changes:
                if old not in text:
                    raise SystemExit(f"{name}: expected text not found; is this MGEN 5.1.1?  {old[:80]!r}")
                text = text.replace(old, new)
            (work / name).write_bytes(text.encode("latin-1"))
        files = [work / "src/common" / f"{n}.cpp" for n in MGEN] + [work / "protolib/src/common" / f"proto{n}.cpp" for n in PROTOLIB]
        files += [work / "protolib/src/win32" / n for n in ("win32Net.cpp", "win32RouteMgr.cpp")]
        (work / "obj").mkdir()
        output.parent.mkdir(parents=True, exist_ok=True)
        flags = "/nologo /O2 /MT /EHsc /vmg /W0 /MP /D_WIN32_WINNT=0x0602 /DNDEBUG /DPROTO_DEBUG /DHAVE_IPV6 /DHAVE_ASSERT /DWIN32 /D_CONSOLE /D_CRT_SECURE_NO_WARNINGS /D_WINSOCK_DEPRECATED_NO_WARNINGS"
        lines = [flags, f'/I"{work / "include"}"', f'/I"{work / "protolib/include"}"', f'/Fo"{work / "obj"}\\\\"', f'/Fe"{output}"']
        lines += [f'"{f}"' for f in files]
        lines.append("/link /SUBSYSTEM:CONSOLE iphlpapi.lib ws2_32.lib winmm.lib user32.lib gdi32.lib advapi32.lib")
        (work / "args.rsp").write_text("\n".join(lines))
        script = work / "build.cmd"
        script.write_text(f'@call "{studio}\\VC\\Auxiliary\\Build\\vcvars64.bat" >nul\r\n@cl @"{work / "args.rsp"}"\r\n')
        done = subprocess.run(["cmd", "/c", str(script)], capture_output=True, text=True, errors="replace", cwd=work)
        if done.returncode:
            print("\n".join(line for line in done.stdout.splitlines() if "error" in line)[:4000] or done.stderr)
            return done.returncode
    print(f"built {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
