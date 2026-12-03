# What each program does for me

Everything is in `link-test-tools`. "Nonstop" means it can be left running for days and saves as it goes, so stopping it,
a crash or a power cut loses nothing already recorded.

## Watching the link all the time

| Program | What it does for me | Nonstop | Start it with |
|---|---|---|---|
| bidir (MGEN both ways) | Latency in each direction, packet by packet, with the exact send and arrival times, and which way each lost packet went | yes | `bidir.cmd OTHER-IP` on both machines; read with `py -3.15 scripts\bidir.py HERE.drc FAR.drc` |
| PingTracer | Round trip and loss to every hop on the route, as a live graph; outages | yes, with Log successes ticked (Options, then the host's settings) | `pingtracer\PingTracer.exe`, or `-h HOST -s` to start pinging straight away |

## Measuring delay and loss each way

| Program | What it does for me | Nonstop | Start it with |
|---|---|---|---|
| irtt | Delay, jitter and loss in each direction, and which way lost packets went; the main two-way test | no, saves when it ends (its streaming mode `-s` runs nonstop but leaves lost packets out) | notebook `01_each_way`, or `test-irtt.cmd FAR-IP SECONDS` |
| twampy | The same as irtt by a different method (the TWAMP standard), to check irtt is right | no, 9999 probes at most | notebook `01_each_way` runs it after irtt |

## Calls

| Program | What it does for me | Nonstop | Start it with |
|---|---|---|---|
| irtt, call-shaped | Sends call-sized packets (172 bytes every 20 ms) both ways and scores the call (R and MOS) | no | notebook `02_phone_call`, or `test-voip.cmd FAR-IP` |
| MGEN or oneway.py, one way | A call on the voice port next to identical packets on another port, to see if the link favours the call; oneway.py sends real voice packets (G.711 RTP) | MGEN yes, oneway.py no | the one-way notebooks |

## A busy link

| Program | What it does for me | Nonstop | Start it with |
|---|---|---|---|
| Crusader | Fills the link and measures how much the delay grows when it is full (buffering), and the speed up and down | no, fixed tests | notebook `03_busy_link`, or `crusader\crusader-gui.exe` |

## Which traffic the link favours

| Program | What it does for me | Nonstop | Start it with |
|---|---|---|---|
| Trippy | Ping, UDP and TCP side by side to every hop, to see if one is favoured or held back | yes in its stream mode | notebook `04_ping_udp_tcp` (needs Administrator) |
| Wireshark | Shows every packet, including whether the voice tag (DSCP) is on it when it leaves and when it arrives | yes (its capture program, dumpcap, can keep rolling files) | installed on this PC, not in the folder |

## The far end

| Program | What it does for me | Start it with |
|---|---|---|
| irtt, Crusader and twampy servers | Answer the tests above from the far machine, whenever they are run | `start-server.cmd` on the far machine (or notebook `server`) |

## Reading the results

| What | What it does for me |
|---|---|
| `analyse.cmd` | Drag any result file onto it: report, histogram, spikes |
| notebook `05_pingtracer_recording` | A PingTracer CSV: report, rhythm, steps in the baseline, clumped loss |
| notebook `08_compare_runs` | Every notebook run so far, side by side |
| notebook `06_desk_rehearsal` | A pretend link on one PC with known delays and losses, to check the tools read them right |
| notebook `07_check_the_tools` | All the built-in checks |

## Things to know

- Latency in one direction needs both clocks to agree. If they are 5 ms apart, one way reads 5 ms long and the other 5 ms
  short. The round trip, jitter and loss are not affected. See step 0.4 in `TEST-PLAN.md`.
- None of these restart themselves after a crash.
- Nothing is tagged as voice unless a QoS policy is set as Administrator (step 4.3 in `TEST-PLAN.md`).
