Checks for the Late replies setting, run against a built PingTracer.exe with Windows PowerShell 5.1:

    powershell -File late-reply-race.ps1 -Exe PATH\PingTracer.exe
    powershell -File late-reply-cases.ps1 -Exe PATH\PingTracer.exe -OutDir SOMEWHERE [-Only stop|live|trace|ipv6|outage|mixed]
    powershell -File late-reply-basic.ps1 -Exe PATH\PingTracer.exe -OutDir SOMEWHERE -Seconds 22

They ping 139.130.4.5 (Australia, about 262 ms), 1.1.1.1, two IPv6 resolvers and 192.0.2.1-10 (unused addresses, for the outage case).
