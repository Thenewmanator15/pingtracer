# Notes: forward and backward latency

Things to check out, kept beside the notebook. Each line says whether it has been
**checked** (against a source or by a test here) or is **from memory** and still
needs checking.

## What Windows gives you: round trip only

Checked against Microsoft's documentation on 26 November 2026.

| Layer | What it reports | Source |
|---|---|---|
| The `ping` command | Replies "along with round-trip times" | <https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/ping> |
| The Windows function underneath (`IcmpSendEcho`, which PingTracer uses) | Address, status, round trip time in whole milliseconds, the returned data and its size, header options. No outbound time, no return time, no "received at" stamp. | <https://learn.microsoft.com/en-us/windows/win32/api/ipexport/ns-ipexport-icmp_echo_reply> |
| .NET `PingReply.RoundtripTime` (what PingTracer's code reads) | One value: milliseconds to send the request and get the reply. Reported as 0 on failure, which is also a valid success value, so the status must be checked. | <https://learn.microsoft.com/en-us/dotnet/api/system.net.networkinformation.pingreply.roundtriptime> |

So an ordinary ping cannot be split into forward and backward. Windows never has
those two numbers.

Not checked: the full list of other members on .NET's `PingReply`. From the code
they are address, status, returned data and options; none is a time.

## What a ping round trip contains

1. the trip out
2. the far end turning it round (usually a fraction of a millisecond; longer on a busy router)
3. the trip back

All timed by the sender alone, so the three cannot be separated.

Checked here against a Wireshark capture (180 pings): Windows' round trip figure was
within 0.9 ms of the wire. PingTracer's own `Sent` and `Received` stamps were within
3.4 ms of the wire.

## The exception: the timestamp option

`ping /s` asks each hop to write its arrival time into the packet (count 1 to 4).

Checked here: the router (192.168.1.1) and the Home Assistant box (192.168.1.233)
answered with their clock times. Cloudflare, Google, a host in Australia and the BBC
did not reply at all. So it works on your own network only.

The separate ICMP *timestamp request* (type 13) needs administrator rights on
Windows. Checked here: refused without them.

## How to get forward and backward: four timestamps

Needs something running at **both** ends.

1. sender notes the time and sends
2. far end notes when it arrived
3. far end notes when it sends the reply
4. sender notes when the reply arrived

Forward = 2 − 1. Backward = 4 − 3.

### The limit

Times 2 and 3 are on the other machine's clock. If that clock is 5 ms ahead, forward
reads 5 ms long and backward 5 ms short. The sum is always right.

- **Valid even when the clocks disagree:** loss in each direction, jitter in each
  direction, which direction a spike was in. A constant clock error cancels out of
  anything that is a change.
- **Only as good as the clock agreement:** the actual milliseconds each way. Fine for
  a 600 ms satellite hop on machines sharing a time server; not for a 4 ms line.

This is reasoning, not something measured here yet.

## Our own two-way script: built and tested

`ping_twoway.py` does the four timestamps. Run `reflect` on the far machine and `send`
on this one. It writes the same CSV shape as PingTracer's export, with forward,
backward and round trip as three "hosts", so the report, histogram and spike scripts
work on it unchanged.

Checked here on 26 November 2026 by running both ends on this PC, where there is only
one clock, with known delays and losses injected (`test_ping_twoway.py`):

| Injected | Measured |
|---|---|
| nothing | forward 0.4 ms, backward 0.2 ms |
| 30 ms out, 80 ms back | forward 31.8 ms, backward 81.0 ms |
| 80 ms out, 30 ms back | forward 82.0 ms, backward 31.3 ms |
| every 4th probe lost on the way out | 10 of 40 lost out, 0 back |
| every 5th reply lost on the way back | 0 lost out, 8 of 40 back |
| both at once | 10 lost out, 6 back |

A made-up link with a 60 ms burst on the way back only, one second in every eight:
the spike script found 5 spikes on backward, none on forward, spaced every 8.0 s, and
a correlation between the two directions of +0.01.

Not checked: two separate machines. That needs the reflector running on a far end,
and brings in the clock difference between the two.

To run the reflector on the far machine (any Python 3.8 or newer, nothing to install):

    python ping_twoway.py reflect

It listens on UDP port 47800, which must be allowed through to that machine.

## Existing apps that do this

Checked against each project's own page on 26 November 2026, except where marked.

| App | Each direction separately? | Windows | Far end needs | Notes |
|---|---|---|---|---|
| **twampy** (Python, BSD-3-Clause) <https://github.com/nokia/twampy> | Yes: Outbound, Inbound and Roundtrip rows, each with delay, jitter and loss | Yes, listed as fully supported | `twampy responder` | Implements TWAMP, TWAMP Light and STAMP. Python 3.11 or newer, tested with 3.11 and 3.14, standard library only. Software timestamps, stated accuracy 100 µs to 2 ms. |
| **irtt** (Go, GPL-2.0) <https://github.com/heistp/irtt> | Yes: one-way delay, and loss split into upstream and downstream | Not stated outright; the code has Windows timing support | an irtt server | One-way delay needs synchronised clocks; round trip and jitter do not. Version 0.9.2. |
| **perfSONAR** <https://docs.perfsonar.net/> | Not confirmed from the page read | Not stated | its own servers | A collection of measurement software used by research networks. The page links to OWAMP configuration; TWAMP was not mentioned on it. |

TWAMP itself is an internet standard: RFC 5357, "A Two-Way Active Measurement Protocol
(TWAMP)", <https://www.rfc-editor.org/rfc/rfc5357>.

### twampy tried here, 27 November 2026

Downloaded from <https://github.com/nokia/twampy> (version 1.3.2, commit 885b986, 5 March
2026) into `dist\third-party\twampy`. Its code was read first: one file, standard
library sockets only. It ran on Python 3.15 without being installed.

Both ends were run on this PC with `udp_delay_relay.py` (in this folder) between them,
holding packets for a known time each way and losing a known share. Our own
`ping_twoway.py` was run over the same relay for comparison. 100 probes each.

| Set on the relay | twampy: out / back | ping_twoway: out / back | Loss reported |
|---|---|---|---|
| nothing | 0.40 / 0.28 ms | 1.76 / 1.47 ms | none, both |
| 30 ms out, 80 ms back | 30.8 / 80.8 ms | 32.3 / 82.2 ms | none, both |
| 80 ms out, 30 ms back | 80.7 / 30.7 ms | 82.6 / 32.6 ms | none, both |
| 30/80 ms, 21 lost on the way out | 31.3 / 81.1 ms | 32.6 / 82.4 ms | both: 21 out, 0 back |
| 30/80 ms, 18 lost on the way back | 31.2 / 81.0 ms | 32.6 / 82.3 ms | both: 0 out, 18 back |

Both tools put the delay and the loss in the right direction every time.

ping_twoway reads about 1.3 ms higher each way in this table. That is the test
arrangement, not the tool: its sender, reflector and the relay all ran inside one
Python process and took turns, while twampy's two ends were separate processes. Run
directly with no relay, ping_twoway measured 0.4 / 0.2 ms and twampy 0.11 / 0.10 ms.

Things to know about twampy, from reading its code:

- It never reports a negative delay: anything below zero is shown as zero. With two
  machines whose clocks disagree, one direction can read 0 and so hide the clock error.
  Its own README example shows an inbound of 0. ping_twoway prints the raw figure and
  an estimate of the clock difference.
- Jitter is the smoothed kind from RFC 1889, not the plain mean change used by
  PingTracer and the scripts here, so the two jitter figures are not comparable.
- The reflector stamps arrival and departure with the same reading.
- It prints a summary table. Per-probe figures only appear as log lines in verbose
  mode; there is no CSV. To use the histogram and spike scripts on a twampy run, those
  log lines would need converting.
- Probe interval is 100 ms or more, at most 9,999 probes per run.

To run it from the download without installing, from inside its `src` folder
(responder on the far machine, sender here; the addresses are far end, then near end):

    python -m twampy responder :20001
    python -m twampy sender FAR-IP:20001 :20000 -c 600 -i 100

Not checked: two separate machines.

### Full statistics from a twampy run

twampy prints one summary table. `twampy_stats.py` (in this folder) runs its sender in
verbose mode, reads the line it logs for each probe, and reports full statistics for the
way out, the way back and the round trip: baseline, median, mean, 95%, worst 1%, max,
jitter, loss and outages. It saves a CSV the histogram and spike scripts read as they are.

    py -3.15 twampy_stats.py FAR-IP:20001 --count 600 --interval 100 --plots

Checked on 27 November 2026 (`test_twampy_stats.py`):

- On a made-up log with known contents: each missing probe placed in the right direction,
  and the one lost after the last reply reported as "direction unknown".
- On a real twampy run of 150 probes over the relay (30 ms out, 80 ms back, 10% loss each
  way): losses matched the relay's own count exactly (19 out, 10 back), the medians were
  30.9 and 80.8 ms, and the means agreed with twampy's own table to 0.01 ms.
- It warns when a direction piles up at exactly 0, which is how a clock difference shows
  in twampy's figures.

Limits: figures come from twampy's log, rounded to 0.01 ms. Between two answered probes
the number lost each way is known, but not which individual probe went which way.

### irtt, built and tried

Checked on 27 November 2026. irtt's author publishes source only, no Windows program
(its install page says: install Go, then build). Built here as version 0.9.2 with Go
1.27.4 (unpacked in `G:\dev\tools\go`, not installed); the program is
`dist\third-party\irtt\irtt.exe`. Ubuntu and Debian carry irtt as a package.

`irtt_stats.py` (in this folder) runs it, or reads a result it saved, and gives the same
report, CSV and pictures as `twampy_stats.py`.

    far machine:   irtt server
    this machine:  py -3.15 irtt_stats.py FAR-IP --seconds 60 --interval 100 --plots

Both tools over the same emulated link, one after the other (30 ms out, 80 ms back, 3%
and 5% loss, same random seed, probes every 100 ms for 30 s):

| | Set on the link | irtt 0.9.2 | twampy 1.3.2 |
|---|---|---|---|
| Lost on the way out | 13 | 13 | 13 |
| Lost on the way back | 15 | 15 | 15 |
| Way out, fastest / median | 30 | 30.48 / 32.50 ms | 30.46 / 30.86 ms |
| Way back, fastest / median | 80 | 80.50 / 82.25 ms | 80.34 / 80.77 ms |
| Jitter out / back | none set | 0.68 / 0.61 ms | 0.35 / 0.29 ms |

- Losses: both exact. irtt marks every lost probe with its direction; twampy only gives
  the count for each direction.
- The fastest probes agree. irtt's medians read about 1.5 ms higher each way. Not
  explained: with no emulated link in between irtt read a median of 0.34 ms out and
  0.27 ms back, so irtt's own overhead does not cover it. Hypothesis, untested: the
  emulator (a Python program that sleeps) held packets longer during the irtt run.
- irtt saves every probe as JSON with all four time stamps from both a wall clock and a
  steady clock, and does not clamp a negative delay to zero. `irtt_stats.py` says so
  when a direction reads below zero.
- `test_irtt_stats.py`: a made-up result with known contents, then a real run (149
  probes, 10% loss each way): 19 lost out, 10 back, the emulator's count exactly.

Not tested: two separate machines, an irtt server on the router.

### Crusader, tried

Checked on 27 November 2026. Free, open source (MIT or Apache-2.0), ready-made Windows
program: <https://github.com/Zoxc/crusader>, version 0.3.2 (October 2024), unpacked in
`dist\third-party\crusader`. A different job from irtt: it loads the link with traffic
(download, upload, both) and plots speed, latency up and down, and loss while loaded.
`crusader test --idle` measures latency only.

One run, both ends on this PC, latency only, 10 s: round trip 1.0 ms (0.4 down, 0.7
up), 0% loss, picture saved as `dist\analysis-demo\crusader-idle-demo.png`. It uses one
port for both TCP and UDP, so the UDP-only emulator here cannot sit in between; its
figures have not been checked against known delays. `crusader export` turns a result
into JSON (not tried).

### Deeper analysis: ping_deep.py

Added 27 November 2026, for links that change over time (a satellite-type link is the
case in mind). Five measurements per host, each with a figure for how sure it is. It
reads a PingTracer export and the CSVs the irtt, twampy and Crusader scripts save;
`analyse.py` runs it after the ordinary report.

    py -3.15 ping_deep.py export.csv

| Measurement | Method | What a positive result looks like |
|---|---|---|
| Rhythm | Lomb-Scargle periodogram; each peak judged against its local background, and against 200 shuffled copies of the record; repeat time found by folding | "repeats every 15.0 s, chance in shuffled data less than 1 in 200" |
| Loss bursts | Two-state (Gilbert) model and a runs test | "after a lost ping the next is lost 73% of the time, overall 3.4%" |
| Baseline steps | Fastest ping in each 2 s block, split by binary segmentation | "+6.01 ms at 7 min 28 s" |
| Stability | Overlapping Allan deviation | "steadiest averaged over 13 s; wanders beyond that" |
| Delay levels | Peaks of the smoothed distribution | "3 levels: 39 ms (49%), 45 ms (37%), 54 ms (14%)" |

Checked (`test_ping_deep.py`, all pass):

- Made-up records with known contents: a 0.6 s bump every 15 s reported as 15.00 s; a
  smooth 42 s swing as 41.98 s; loss made with bursts averaging 4 pings measured at
  4.06; steps of +6 and -3 ms found at the right times as +5.99 and -2.97; two delay
  levels at 70% / 30% found as 70% / 30%.
- False alarms, 20 made-up records each with nothing planted: 0 rhythms in bursty noise,
  0 clumped verdicts on independent loss, 0 steps on a level record. Whole-millisecond
  data (Windows ping) is not read as steps or as many levels.
- Against published packages (Astropy 8.0.3, AllanTools 2024.06, SciPy 1.18.1, installed
  into Python 3.15 that day): the periodogram equals Astropy's to 1e-15, the Allan
  deviation equals AllanTools' to 1e-15, the runs-test chance equals SciPy's normal tail.

On the real 15-minute recording (`dist/analysis-demo/long-export.csv`, home network,
not a satellite link): no loss, no baseline steps, one delay level per host. One rhythm
out of eight tests passed, on the provider's first hop: 0.4% of the variation, strongest
at 1.6 s. With eight tests at 1 in 200 each, one false pass has about a 4% chance, so
this is weak. Not followed up.

Limits, as measured or known:

- A rhythm "found" means a narrow peak that shuffled data does not produce. It says
  something repeats, not what. Repeat times tested run from 1 s to an eighth of the
  record (at most 300 s) unless set otherwise.
- The delay-levels count depends on a rule (a dip to half the lower peak separates two
  levels). On the made-up satellite-like record it reported 3 levels where 6 were
  planted close together.
- Stability fills lost pings in with straight lines, and says how many.
- irtt named the direction of every lost probe in most runs; in one run a probe lost at
  the very end came back as "direction unknown". `irtt_stats.py` also prints irtt's
  count of out-of-order replies and duplicates (0 and 0 over the emulator).
- Never run on a real satellite link. `dist/analysis-demo/made-up-satellite-like.csv`
  is a made-up record with a rhythm, steps, clumped loss and a second level planted,
  for seeing what the pictures look like when something is there.

### Large recordings

Timed on 27 November 2026 on this PC, on made-up recordings at 5 pings a second with a
15 s rhythm, two steps and clumped loss planted (file sizes 9 MB and 88 MB):

| Script | 100,000 pings (5.5 hours) | 1,000,000 pings (55 hours) | Peak memory at 1,000,000 |
|---|---|---|---|
| `ping_report.py` | 1.3 s | 10.8 s | 0.4 GB |
| `ping_histogram.py` | not timed | 12.4 s | 0.5 GB |
| `ping_spikes.py` | not timed | 10.2 s | 0.4 GB |
| `ping_deep.py` | 9.6 s (was 54 s) | 99 s | 0.6 GB |

The planted rhythm (15.0 s) and steps (+6.00, -3.00 ms) came back the same at both
sizes. To get there, `ping_deep.py` uses the fast Fourier transform for records over
20,000 replies; a test checks it against the direct sum on the same record (same repeat
time, share of variation 0.27% against 0.28%). The whole file is held in memory, so
about 0.5 GB per million pings. Not tried beyond a million, and not on a file with
several hosts of that size (memory then adds up across hosts).

## Call quality: voip_score.py

Sends a stream shaped like a phone call with irtt (a 172-byte packet every 20 ms: 160 bytes of G.711 speech
and a 12-byte RTP header) and scores each direction with the simplified E-model: R (0 to 100) and MOS (1 to 4.5).

- Checked: the form R = Ro - Id - Ie,eff, the MOS formula, and Bpl = 4.3 for G.711 (the default in the ITU's
  own online E-model calculator); MOS 4.41 for R 93.2. Sources: ITU E-model tutorial and calculator pages.
- Not checked against the ITU text: the delay term. It is Cole and Rosenbluth's short form
  (0.024 d + 0.11 (d - 177.3) above 177.3 ms), widely quoted, not the ITU's full formula. The ITU's online
  calculator would settle it; it has not been used.
- From memory, not checked: Bpl = 25.1 for G.711 with loss concealment; the wording of the bands below R 80.
- Assumed, because a ping-like test cannot see it: the receiving phone's buffer (the best one is picked unless
  given), echo fully cancelled, one-way delay = half the fastest round trip unless --trust-clocks.
- Measured on this PC (28 November 2026), irtt through the relay: 30 ms out, 80 ms back, 2% and 4% loss set;
  lost 16 out and 44 back, the same as the relay's own count; delays read 30.28 and 80.28 ms.
- Measured: this PC to itself scores R 92.6 (MOS 4.40). A made-up link of 270 ms each way with 0.5% and 1% loss
  scores R 57.9 and 53.4; about 21 of the points lost are delay alone.
- Found: irtt's server on Windows stops at the first call-sized packet when started as `irtt server -b 127.0.0.1:port`.
  Tied to the loopback address it sizes its buffer from that interface's packet limit, which Windows gives as
  4294967295. Started plainly (`irtt server`, as far-end-irtt.cmd does) it works.
- Not done: a marked ("this is voice") stream. Windows ignores a program's request to mark packets
  (Microsoft: "Deprecating old QoS APIs"); it needs an Administrator QoS policy. irtt's Windows server also
  answers "no IPv4 DSCP support available". Never run across two machines or a real link.

## Loss counts and the relay (30 November 2026)

The relay's own count can be one or two above a tool's. Measured with the relay keeping what it dropped (four seeds each):
the difference was always the tool's session messages (irtt's open or close, the two-way script's closing question), never a
probe. Counting probes only, every run matched, with one irtt probe at the very end given as "direction unknown".

## Crusader with the link full (30 November 2026)

First loaded runs, both ends on this PC: about 95 Gbit/s each way, round trip median 0.12 to 0.16 ms, idle or loaded. A
call-shaped stream beside that load: R 92.6 quiet, 92.1 full, jitter 0.02 against 1.6 ms. This is one PC talking to itself
and says nothing about a link; it shows the test runs.

## Other protocols: Trippy

Trippy 0.13.0 (Apache-2.0) probes with ping, UDP or TCP. Measured: on Windows it refuses to run without
Administrator ("privileges are required"; its no-privilege mode says "not supported on this platform").
test-trippy.cmd asks for Administrator and runs all three at once; it has not been run elevated (without it, all
three start and refuse as expected). `trippy_stats.py` reads its JSON; checked only on made-up files in the layout of
Trippy 0.13.0's source. Its release has no published checksum to compare the download against.

## Noted for later: StarTrinity's testers (28 November 2026)

Mathew asked for a note of these. Read from StarTrinity's own pages; nothing downloaded or tried.
His point: a test that sends real VoIP messages is treated by the network as VoIP, so that is what to send.

- StarTrinity SIP Tester: places real calls (SIP set-up and RTP voice) and scores each one (G.107 MOS and R,
  jitter, loss). Windows. Not open source. Free version with limits: its FAQ gives 150 attempted and received
  calls and 50 at once, dated March 2015; paid version differs only in those limits. Whether the limits are
  per run or in total, and whether they still hold, is not checked.
  https://startrinity.com/VoIP/SipTester/SipTester.aspx
- StarTrinity Multiprotocol Network Tester: its page calls it "freeware, open source". Windows and Linux,
  run on both machines. Sends UDP streams sized like G.711 calls and reports loss, jitter and G.107 MOS.
  From its page these are plain UDP streams, not real call set-up, so a network that looks for real VoIP
  messages may not recognise them. Where its source code and licence are published is not found.
  https://startrinity.com/VoIP/NetworkTester/NetworkTester.aspx
- Other real-call option, free and open source: pjsua (PJSIP project), a command-line phone; no ready
  Windows download, would need building.
- voip_score.py here sends a call-shaped stream, not real VoIP messages.

## Open-source tools not yet tried: review of 28 November 2026

From web searches of each project's pages that day. Nothing here was downloaded or run, and where a
line says "not found" the search did not settle it.

| Tool | What it would add | Licence | Windows | Source |
|---|---|---|---|---|
| **PJSUA2 Python wheels** (PJSIP) | Real calls (SIP set-up and RTP voice) driven from Python | not found in the search (PJSIP: GPL, from memory) | ready-made wheels on PyPI, for Python 3.9 to 3.12 only, so not 3.15 | <https://pypi.org/project/pjsua2-wheel/> |
| **SIPp** 3.7.7 | Real SIP calls with RTP echo or replay of a recorded call | GPL | Cygwin build only; no current native build found | <https://github.com/SIPp/sipp> |
| **baresip** | A command-line phone | BSD-3-Clause | listed as supported; no official ready-made program found | <https://github.com/baresip/baresip/> |
| **Wireshark** RTP stream analysis | Jitter (RFC 3550), loss and gaps of a real call from a capture: Telephony > RTP > RTP Stream Analysis | GPL (from memory) | yes, already on this PC | <https://www.wireshark.org/docs/wsug_html_chunked/ChTelRTP> |
| **Wehe** | Built for the priority question: replays recorded traffic, then the same with the bits inverted, and compares the two | server Apache; Python 3 version "CRAPL" | Python; own server can be run | <https://github.com/NEU-SNS/wehe-server> |
| **Nping** (comes with Nmap) | Ping, UDP and TCP probes from one tool; its echo mode shows how a packet was changed on the way, such as a mark removed | "free and open source"; licence name not found | yes | <https://nmap.org/book/nping-man.html> |
| **tracebox** | Which hop changed a packet's header | GPL-2.0 per a third-party index | not found; likely Linux only | <https://github.com/tracebox/tracebox> |
| **clumsy** | A pretend bad link on Windows for any traffic, TCP included (the relay here is UDP only): lag, drop, throttle | MIT | yes; uses the WinDivert driver, so needs Administrator. Its manual says the lag figure is not exact | <https://jagt.github.io/clumsy/manual.html> |
| **Flent** | Ready-made tests of a call-sized stream beside a full link (`voip-1up`, `voip-rrul`), using irtt | open source; name not found | Mac and Linux per older pages | <https://github.com/tohojo/flent> |
| **D-ITG** | Traffic shaped like G.711, G.723 or G.729 calls, with one-way delay | not found | listed as supported; no download found | <https://traffic.comics.unina.it/software/ITG/manual> |
| **iperf3** | UDP jitter and loss at a set rate | BSD-3-Clause | no official build since 3.1.3 (2016, per a third party); a Microsoft community reply says its voice mark does not work on Windows | <https://software.es.net/iperf/faq.html> |
| **goresponsiveness** | Delay while the link is full, as one score (round trips per minute, IETF draft) | open source; name not found | not found | <https://datatracker.ietf.org/doc/draft-ietf-ippm-responsiveness/> |

Reading of it (mine, not measured): for "does the network treat real VoIP differently", the closest fits are
Wehe (made for exactly that comparison) and a real call from PJSUA2 or SIPp measured with Wireshark.
A paper found Wehe's HTTPS replays were not classified correctly by one commercial shaper
(<https://arxiv.org/pdf/2102.04196.pdf>), so its verdicts need the same care as ours.

## One-way links: oneway.py (30 November 2026)

Looked for first: MGEN (US Naval Research Laboratory, open source) sends and logs UDP one way. Its page mentions only building
for Windows (<https://www.nrl.navy.mil/itd/ncs/products/mgen>); its GitHub release V5.1.1 does have a Windows program.
Mathew then chose MGEN; see the next section. iperf2 has one-way UDP; whether it copes with no
return path at all was not found. irtt, twampy, Crusader and Trippy need replies.

Measured on this PC (`test_oneway.py`): through the relay, exactly the packets dropped are reported lost, in all three
streams; delay 50.6 ms for 50 set; no packet sent back on any port; 20 Mbit/s asked, 20.0 left and arrived; multicast
arrives; Wireshark reads the call stream as G.711 RTP with none missing. Drift line equals SciPy's linear program, the
comparison's chance equals SciPy's permutation test (0.0041 against 0.0040). A voice stream set 13% less lossy and 5 ms
quicker is seen; equal treatment is not called different.
Found: on one PC a difference of 0.02 ms between the two equal streams came out at chance 0.0002, so a difference in delay
counts only from 0.5 ms up. That figure is a choice, not derived; the two machines joined by a cable would give a better one.
The drift method is Moon, Skelly and Towsley (1999), from memory; the arithmetic is checked, the paper was not re-read.
From memory, not checked here: that Windows will not send to a neighbour whose ARP answer never comes.
Not done: two machines, a real one-way link, a truly missing return path.

## MGEN (30 November 2026)

Release V5.1.1 (July 2021) from <https://github.com/USNavalResearchLaboratory/mgen>: NRL's Windows program (unsigned, no
published checksum, needs the Visual C++ runtime) and its source.

- Measured, NRL's program on this PC: "every 20 ms" left within 1 ms of its slot 5 to 8% of the time (gaps 2.7 to 36 ms), with
  or without `precise on`. Its source waits on the Windows tick and never asks for a finer one.
- Built here with `build_mgen.py` (its changes are listed there): 91 to 100%.
- Freezing. Measured: NRL's program and an early build of ours froze together for 0.1 to 0.7 s at irregular times while a Python
  sender beside them did not; it was not the clock (watched against the steady counter: no jump) nor the PC (a watching thread
  was never held up). Changing only the wait, from MsgWaitForMultipleObjectsEx to WaitForMultipleObjectsEx: over 40 minutes
  side by side (25 of them an early fixed build, 15 the final one) 254 freezes against 0. What in Windows' message system causes it is not known.
- NRL's program also stopped by itself after 927 of 6,000 packets in one run; not looked into.
- Measured: listening on 40 ports crashed NRL's code (0xC0000374); the array of handles never recorded its new size. 60 run now.
- Asking Windows for the fine tick around each wait, instead of once, gave 0 to 1% on time: do not.
- Measured (`test_mgen_run.py`): through the relay, exactly the packets dropped are reported lost in all three streams; delay
  50.9 ms for 50 set; nothing sent back; 40 Mbit/s asked, sent and arrived; 100 Mbit/s was tried once for 3 s, 31,229 packets
  arrived of 31,229 numbered; multicast by a chosen adapter arrives.
- Beside oneway.py over the same pretend link: same losses (16.13% both), medians within 0.3 ms.
- Without `flush` MGEN's log loses its tail when it is stopped, which looks like packet loss. mgen_run.py always uses it.
- MGEN's packets carry its own header, not RTP, so it cannot send real voice format. Its TOS (priority mark) option is not
  used: Windows ignores a program's own mark.
- Not done: two machines, a real one-way link.

## Review of the one-way code (30 November 2026)

An independent read of oneway.py, mgen_run.py and the MGEN changes found 15 things; each is fixed with a check, except as noted.
The worst: a restarted sender's run was reported as the old one; a link with 5, 10, 20 or 40 ms time slots was called "voice
treated differently" though it treated both alike (call always left 6.67 ms before look-alike); the drift line took a filled link
for clock drift; a receiver left running silently took all the traffic; a stream blocked entirely gave no verdict; the chance
assumed every second independent. MGEN counts as lost only what its own log says it sent.
With MGEN each packet leaves at a random moment within its interval (JITTER 0.49): no false alarm in 210 simulated runs over
5 to 100 ms time slots with the streams 1, 3 and 8 ms apart; at 0.25 there were up to 10 in 10. Many short flows instead, one a
second, made MGEN send some 30 s late in a 40 s run; 15 s runs did not show it, so the checks now include a 90 s run.
Left as it is: MGEN stamps packets with Windows' clock, so a correction of the clock mid-run looks like a change of delay; it is
now watched for at both ends and reported. MGEN cannot choose an adapter for an ordinary address; the sender now refuses. The
checks on neighbouring seconds are on made-up data (9 false alarms in 2000 at a likeness of 0.6).

## Times in PingTracer's CSV, and Linux (1 December 2026)

Mathew's build writes the offset from UTC after each local time (`2026-11-30 23:58:45.330431+00:00`) in the ping and outage CSVs.
Checked: a real 76-ping export; the hour the clocks go back (01:59:59.9+01:00 then 01:00:00.1+00:00); the Python scripts read
both forms. The version bp2008 merged has no offset. Not run: saving the outage CSV (same format string).
Not changed: the app's own outage durations subtract local times, so one spanning a clock change would be an hour out.

NRL's current source with and without our fixes, Ubuntu 26.04 under WSL: protolib (CMake) and mgen (Makefile.linux) both build;
500 of 500 unicast and 50 of 50 multicast-by-adapter packets arrive either way; 99 to 100% of gaps within 1 ms; nothing from the
address checker in the changed lines (it reports memory not freed at exit; whether unchanged code does too was not checked). Mac not built.
oneway.py runs on Linux (sender, receiver, statistics); the ping_ scripts need Python 3.15, which that Ubuntu lacks.
Windows sending to Linux in WSL on the same PC: 4,400 of 4,400 packets, 10 of 10 Mbit/s. Two systems, one PC.

## irtt's server on Windows (1 December 2026)

Corrects the earlier note about `-b 127.0.0.1`: Go reports the loopback limit as -1 on Windows, and irtt uses it unchecked.
Found with it: one UDP packet over 1,500 bytes stops an irtt server on Windows however it is started (1600, 3000, 9000 and 60000
tried, sent only to this PC). irtt.exe in the folder is current master plus a fix: 200 strays of up to 60,000 bytes during a test,
every reply arrived. Before it, a test server could be stopped by a stray packet: if a server had gone, that may be why.
A test artefact on the way: a server whose output nobody reads blocks after about 4 KB of log and goes silent.

## Other systems (1 December 2026)

NRL's own checks on protolib#62: macOS, Ubuntu, Windows MSVC and MinGW all build. mgen with both changes, on GitHub's machines from
a throwaway branch of the fork: macOS 15 (Intel) and FreeBSD 15.1 build, and 200 of 200 packets arrive, the same as without them.
mgen on Apple-silicon Mac: still queued when written. irtt: the unfixed server on Linux is not stopped by strays up to 65,507 bytes, so the
bug is Windows only as far as tested; the fix builds for ten systems and runs on Windows and Linux, not run on Mac or FreeBSD.

Still to check:

- [ ] irtt for OpenWrt 25.12. The OpenWrt package page refused an automated read.
- [ ] **Scapy** and **ntplib** (from memory): Scapy builds the ICMP timestamp request
      but needs administrator rights; ntplib measures how far apart two clocks are.
- [ ] **netem** (from memory): a link emulator in Linux, said to be available for
      OpenWrt. Adds a chosen delay, loss and jitter to a normal connection, giving a
      satellite-like link on the desk.

## A fault found in PingTracer while testing, and fixed

Closing PingTracer while it is pinging crashed it on the way out, with exit codes
0xC0000005 (access violation) and 0xC0000374 (heap corruption), both inside Windows'
ntdll. It was in the author's untouched 2.1 as well, so it did not come from the
changes here.

**Cause, checked on 26 and 27 November 2026.** The process must not end while pings
are still waiting for replies. A 40-line program with nothing of PingTracer in it,
which starts 20 pings and exits, crashed 4 times in 5; the same program waiting for
the replies first was clean 5 times in 5. Disposing the Ping objects, or suppressing
their finalizers, before exiting did not help. A trace of PingTracer itself showed it
exiting with 2 to 5 pings in flight.

Why Windows or .NET crashes in that situation was not investigated; only the
condition was pinned down.

**Fix, in the modified build.** On close the app stops pinging, hides its windows at
once, and closes for real when the last ping has completed. It gives up after the ping
timeout plus two seconds.

| Situation | Author's 2.1 | With the fix |
|---|---|---|
| Closed by the X while pinging four hosts | crashed 5 of 6 | clean 10 of 10 |
| Task Manager style close | crashed | clean 6 of 6 |
| A host that never answers | crashed 1 of 4 | clean 4 of 4, exits when the timeout expires |
| Closed during the startup route trace | clean 4 of 4 | clean 4 of 4 |
| Stop, then close | clean 10 of 10 | clean 4 of 4 |
| Closed without ever pinging | clean 3 of 3 | clean 4 of 4 |

A lesson from getting there: the first test of the fix "failed" because the script's
way of closing the window looks to the app like a Task Manager close, which the first
version of the fix skipped. Closing must be tested the way a person does it (the
system menu's Close), not only with a bare close message.

Built here against .NET Framework 4.7.2; the official download was not tested.
## Related things already found

- ICMP can be rate-limited or given low priority by routers, so a ping shows how the
  network treats *pings*. Tests: does the loss carry on to later hops, does halving
  the ping rate remove it, does a normal connection (Tools > Network Tests in the
  modified PingTracer) agree? From memory; the PingTracer README makes the same point
  about rate limiting.
- Some links compress data. A payload of zeros shrinks to almost nothing, so a large
  ping of zeros may not test a large packet. Random payload avoids that. A hypothesis
  for satellite links, not measured.
