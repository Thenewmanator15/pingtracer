# Test plan: what the link favours, and what it is like over days

The question: on the satellite-type link, which traffic gets priority (voice, ping, UDP, TCP, a port, a tag), and what is the
link like hour by hour. Each step says what to run, how long, and what the result would mean. None of it has been run on
the real link yet.

Two machines: **here** (this PC, the client) and **far** (the other end of the link).

## 0. Once, before anything (about an hour)

| Step | Where | What |
|---|---|---|
| 0.1 | both | Copy `link-test-tools` to each machine. Run `notebooks\setup.cmd` (no internet needed). |
| 0.2 | here | In `notebooks\settings.py`, put the far machine's address in `SERVERS` and set `SERVER` to its name. |
| 0.3 | far | Allow in the firewall: UDP 2112 (irtt), UDP 20001 (twampy), TCP and UDP 35481 (Crusader), UDP 47900 to 47904 and 5004 (one-way and bidir), ping. The same UDP 47904 on this PC too, for bidir. Windows asks the first time each program listens; say yes. |
| 0.4 | both | Clocks: `w32tm /resync` as Administrator on both, then `w32tm /stripchart /computer:time.windows.com /samples:5` on both. The offsets should agree within a few ms, or "delay each way" is off by the difference (round trip, loss and jitter are not affected). |
| 0.5 | far | Share the `results` folder read-only to your own account (folder Properties, Sharing). Here, `robocopy \\FAR\results results\far /E /XO` copies only what is new. |
| 0.6 | both | Set each PC not to sleep while plugged in (Settings, Power). This PC sleeps after 10 minutes now. |

## 1. Prove the tools on the home network first (about an hour)

Both machines on the same home network, before the real link, so a fault in the tools is not mistaken for the link.

| Step | What | Pass if |
|---|---|---|
| 1.1 | far: `start-server.cmd`. here: notebook `00_start_here` | every program found and unchanged; the far end answers |
| 1.2 | here: `.\test-irtt FAR-IP 60` | about 1 ms, no loss |
| 1.3 | swap ends: run 1.2 from the far machine | out and back swap over; if a delay follows the machine instead, the clocks disagree (0.4) |
| 1.4 | `.\test-twampy FAR-IP` straight after 1.2 | loss and fastest delay agree with irtt |

## 2. The real link, quiet (half a day)

Nothing else using the link. One of each, then repeat at three times of day (morning, evening, night).

| Step | Notebook | Answers |
|---|---|---|
| 2.1 | `01_each_way` (10 min) | delay, jitter and loss in each direction; which way loses packets |
| 2.2 | `02_phone_call` (10 min) | call score each way; how clumped the missing packets are |
| 2.3 | `04_ping_udp_tcp` (Administrator) | are ping, UDP and TCP already treated differently when quiet? |
| 2.4 | PingTracer, 1 ping a second, then 5 a second, same host (B7) | loss only at 5 a second means pings are rationed, not the link |

## 3. The real link, full (half a day)

Priority usually only shows when the link is busy (general knowledge, not measured here). Each test runs while Crusader fills the link.

| Step | What | Answers |
|---|---|---|
| 3.1 | `03_busy_link` | how much delay grows when full (buffering); does a call survive it |
| 3.2 | `04_ping_udp_tcp` while `crusader\crusader.exe test FAR-IP` runs in another window | the protocol that gets worse least is the favoured one |

## 4. Who gets priority: voice (a day)

All one-way with MGEN (`ONEWAY_TOOL = "mgen"`), far machine receiving. Each run sends a call stream on port 5004 next to an
identical look-alike on 47902, and a probe. Run each quiet and full.

| Step | What changes | If the call stream does better, the link sorts by |
|---|---|---|
| 4.1 | nothing: call on 5004, look-alike on 47902, both untagged | port number |
| 4.2 | real voice format: `ONEWAY_TOOL = "oneway"` (genuine G.711 RTP) against the look-alike | recognising voice packets |
| 4.3 | tagged: as Administrator on this PC, `New-NetQosPolicy -Name voip-test -IPDstPortMatchCondition 5004 -DSCPAction 46`, then 4.1 again | the voice tag (DSCP 46, EF) |
| 4.4 | check the tag: Wireshark here (does the tag leave?), then on the far machine (did it arrive?) with the filter `udp.port == 5004`, column `ip.dsfield.dscp` | tag kept, or wiped on the way |

Afterwards: `Remove-NetQosPolicy -Name voip-test`.

Known catch for 4.3 (general knowledge, not checked here): on a PC that is not in a company domain, Windows may not apply the
policy at all. 4.4 at this end shows whether it did; if not, there is a registry switch for it, which I would give you
separately.

Not covered: real call set-up (SIP). That needs a real-call program (pjsua or StarTrinity SIP Tester); none is set up.

## 5. Over days, nonstop

Only programs that save as they go (see `README.md`):

| Where | Program | Saves |
|---|---|---|
| far | `start-server.cmd` (irtt, Crusader, twampy servers) | nothing; lets the step 2 to 4 tests run whenever |
| both | `bidir.cmd OTHER-IP` (MGEN sending and receiving) | every packet each way, with send and arrival times: latency forward and back, and which way each loss went |
| here | PingTracer, Log successes ticked, 1 a second | every ping to `Logs\PingTracer-Log-YYYY-MM.txt` |

Then a 10-minute `02_phone_call` by hand at set times (C2: morning, evening, night, in rain) for the call score.
Wireshark is not left running nonstop (it records every packet on the PC); only for step 4.4.

## 6. Bringing results back and reading them

- Copy at quiet times with the robocopy line in 0.5; copying uses the link being measured, so a copy shows up in the results.
- `05_pingtracer_recording` for PingTracer; `08_compare_runs` for every notebook run side by side.

## What each outcome means

| Seen | Means |
|---|---|
| call (5004) beats look-alike (47902), untagged | the link sorts by port |
| only the tagged call does better | the link honours the voice tag |
| tag missing at the far end | something on the way wipes it; tags do not help on this link |
| real voice beats look-alike, same port | the link recognises voice packets |
| no difference anywhere, quiet or full | no voice priority on this link |
| ping worse than UDP and TCP only | pings are held back; ping is a poor guide to this link |
