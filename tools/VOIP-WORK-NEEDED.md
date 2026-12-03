# VoIP testing: what still needs doing

What we have now is a call-shaped test, not a real call. It sends 172-byte UDP packets every 20 ms each way, the size and rate of a G.711 call, and scores the result with the E-model (R and MOS). There's also a busy-link version that runs the same call while Crusader fills the link, and a one-way test that sends a call stream on port 5004 next to an identical stream on another port, to see if the call gets treated differently. On a pretend link on my desk (270 ms each way, 1% loss) it gave R 63. None of it has been run on the real link yet.

What needs work:

1. Nothing we send is tagged as voice. Phones normally mark voice packets with DSCP 46 (EF), and that's what a network would look for if it gives voice priority. Windows ignores a program asking to tag its packets, so it needs a QoS policy set as Administrator. I've read that Windows may not apply these on a PC that isn't in a domain, but I haven't checked. The irtt server on Windows has no DSCP support either, so the tagged test has to be the one-way MGEN test. Work needed: a script to add and remove the policy, a Wireshark check that the tag actually leaves my PC, then a capture at the far end to see if it arrives or gets wiped.

2. There's no real call set-up. A network that spots SIP signalling won't see our packets as a call at all. Work needed: a real-call tool alongside the call-shaped test on the same link. pjsua is free and open source but would need building. StarTrinity SIP Tester is free with limits but isn't open source.

3. Only one of our tools sends real voice packets. MGEN can't send RTP, so its "call" is just the right size and rate. oneway.py sends genuine G.711 RTP, but it stops after 15 s of silence and only saves at the end, so it can't run for days. Work needed: either make oneway.py save as it goes and keep running, or accept MGEN's look-alike for the long runs and use oneway.py for short tests.

4. The call score can't run nonstop. irtt only writes its results when a run ends, and its streaming mode leaves out lost packets, so you can't tell which way they were lost. For now that means 10-minute call tests at set times of day. Work needed: a change to irtt so it saves as it goes, which I'd raise once the author has replied about the Windows fix.

5. The score itself isn't fully checked. The delay part uses Cole and Rosenbluth's short form, not the ITU's full G.107 formula. The G.711 loss figure without concealment (Bpl 4.3) was checked against ITU pages, but the one with concealment (25.1) is from memory. Work needed: run the same delay and loss through the ITU's own E-model calculator and compare.

6. Only G.711 is modelled. Most call apps now use Opus or similar, with different packet sizes and rates. Work needed: add at least one of those packet shapes if we want the score to match what people actually use.

7. The basics haven't been done on two machines. Before any of the above means anything on the real link, the tools need proving on the home network, and the clocks on both PCs need to agree, or the delay each way is off by the difference.

The order I'd do it in: 7, then 1, then 2. Those answer the main question of whether the link gives voice priority. 3 to 6 make the results better, but they can wait.
