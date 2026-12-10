param([string]$Exe, [string]$OutDir, [string]$Only = '')
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$asm = [Reflection.Assembly]::LoadFrom($Exe)
function New-Obj($n) { [Activator]::CreateInstance($asm.GetType($n)) }
$tMain = $asm.GetType('PingTracer.MainForm'); $tGraph = $asm.GetType('PingTracer.PingGraphControl')
$fl = [Reflection.BindingFlags]'NonPublic,Instance'
$dir = Join-Path $OutDir 'cases'; if (Test-Path $dir) { Remove-Item -Recurse -Force $dir }; New-Item -ItemType Directory -Force $dir | Out-Null
$s = New-Obj 'PingTracer.Settings'; $s.logTextOutputToFile = $true; [void]$s.Save((Join-Path $dir 'settings.cfg'))
[Environment]::CurrentDirectory = $dir
[System.Windows.Forms.Application]::EnableVisualStyles()

function New-Cfg($name, [string[]]$hosts, $timeout, $late, $rate, $trace) {
    $k = New-Obj 'PingTracer.Tracer.PingConfiguration'; $k.displayName = $name
    foreach ($h in $hosts) { $o = New-Obj 'PingTracer.Tracer.Host'; $o.hostname = $h; $k.hosts.Add($o) }
    $k.doTraceRoute = $trace; $k.reverseDnsLookup = $false; $k.rate = $rate; $k.pingsPerSecond = $true
    $k.pingTimeoutMs = $timeout; $k.lateReplyWaitMs = $late; $k.logFailures = $true; $k.monitorUnresponsiveHops = $true
    return $k
}
function Pump($seconds) { $end = (Get-Date).AddSeconds($seconds); while ((Get-Date) -lt $end) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 10 } }
function Graphs { @($tMain.GetField('pingGraphs').GetValue($null).Values) }
# For every graph: pings sent, how many have a result, and the results by kind
function Tally {
    $sent = 0; $rows = @()
    foreach ($g in Graphs) {
        $sent += [long]$tGraph.GetField('_nextIndexOffset', $fl).GetValue($g) + 1
        $sw = New-Object System.IO.StringWriter; [void]$g.WriteCsvRows($sw)
        $rows += ($tGraph.GetField('CsvHeader').GetValue($null) + "`r`n" + $sw.ToString()) | ConvertFrom-Csv
    }
    $kinds = ($rows | Group-Object Result | Sort-Object Name | ForEach-Object { "$($_.Name)=$($_.Count)" }) -join ' '
    [pscustomobject]@{ Sent = $sent; Done = $rows.Count; Waiting = $sent - $rows.Count; Kinds = $kinds; Rows = $rows }
}
function Counters($form) { "$($tMain.GetField('successfulPings', $fl).GetValue($form)) ok / $($tMain.GetField('failedPings', $fl).GetValue($form)) failed" }
function Stop-Pinging($form) { $tMain.GetMethod('btnStart_Click', $fl).Invoke($form, @($form, [EventArgs]::Empty)) }
function Status-Text($g) { $g.GetType().GetMethod('GetMouseoverHintText') | Out-Null; $tGraph.GetField('lastStatusString', $fl) }

$cases = [ordered]@{
  'stop'      = (New-Cfg 'stop'      @('139.130.4.5') 100 2000 10 $false)
  'live'      = (New-Cfg 'live'      @('139.130.4.5') 100 0    5  $false)
  'trace'     = (New-Cfg 'trace'     @('139.130.4.5') 100 2000 2  $true)
  'ipv6'      = (New-Cfg 'ipv6'      @('2606:4700:4700::1111', '2001:4860:4860::8888') 100 2000 5 $false)
  'outage'    = (New-Cfg 'outage'    @(1..10 | ForEach-Object { "192.0.2.$_" }) 100 29900 10 $false)
  'mixed'     = (New-Cfg 'mixed'     @('139.130.4.5', '1.1.1.1') 200 2000 5 $false)
}
$all = New-Obj 'PingTracer.PingConfigurations'
foreach ($c in $cases.Values) { $all.configurations.Add($c) }
[void]$all.Save((Join-Path $dir 'hosts.cfg'))

foreach ($name in $cases.Keys) {
    if ($Only -and $name -ne $Only) { continue }
    "=== $name ==="
    $form = [Activator]::CreateInstance($tMain, [object[]]@(, [string[]]@('-h', $name, '-s')))
    $form.Show()
    $errors = @()
    try {
        switch ($name) {
            'stop' {
                Pump 6
                $t = Tally; "before Stop: sent $($t.Sent), done $($t.Done), waiting $($t.Waiting) [$($t.Kinds)]"
                Stop-Pinging $form; $stopAt = Get-Date
                Pump 0.3; $t = Tally; "0.3 s after Stop: sent $($t.Sent), waiting $($t.Waiting) [$($t.Kinds)]"
                Pump 3; $t = Tally; "3 s after Stop: sent $($t.Sent), waiting $($t.Waiting) [$($t.Kinds)]; $(Counters $form); running $($form.isRunning)"
                $sentAfter = @($t.Rows | Where-Object { [DateTime]::Parse($_.Sent.Substring(0, 26)) -gt $stopAt }).Count
                "pings sent after Stop: $sentAfter"
                $tMain.GetMethod('btnStart_Click', $fl).Invoke($form, @($form, [EventArgs]::Empty)); Pump 5
                Stop-Pinging $form; Pump 3
                $t = Tally; "after Start again and Stop: sent $($t.Sent), waiting $($t.Waiting) [$($t.Kinds)]; $(Counters $form)"
            }
            'live' {
                Pump 5; $a = Tally; "late off: [$($a.Kinds)]"
                $cfg = $cases['live']; $cfg.lateReplyWaitMs = 2000; $form.ApplyLiveConfigChanges($cfg)
                Pump 5; $b = Tally; "turned on live: [$($b.Kinds)]"
                $cfg.lateReplyWaitMs = 0; $form.ApplyLiveConfigChanges($cfg)
                Pump 5; Stop-Pinging $form; Pump 3; $c = Tally; "turned off again: [$($c.Kinds)], waiting $($c.Waiting)"
            }
            'trace' {
                Pump 25; Stop-Pinging $form; Pump 3; $t = Tally
                "$((Graphs).Count) graphs (route hops); sent $($t.Sent), waiting $($t.Waiting) [$($t.Kinds)]; $(Counters $form)"
                $slow = $t.Rows | Where-Object Result -eq 'Late' | Group-Object Host | ForEach-Object { "$($_.Name) $($_.Count)" }
                "hops with late replies: $($slow -join '; ')"
            }
            'ipv6' {
                Pump 8; Stop-Pinging $form; Pump 3; $t = Tally; "sent $($t.Sent), waiting $($t.Waiting) [$($t.Kinds)]; $(Counters $form)"
            }
            'outage' {
                $p = [Diagnostics.Process]::GetCurrentProcess(); $p.Refresh()
                $before = "handles $($p.HandleCount), threads $($p.Threads.Count), memory $([int]($p.WorkingSet64/1MB)) MB"
                $worstWaiting = 0
                for ($i = 0; $i -lt 30; $i++) { Pump 1; $t = Tally; if ($i -ge 2 -and $t.Waiting -gt $worstWaiting) { $worstWaiting = $t.Waiting } }
                $p.Refresh()
                "before: $before"
                "after 30 s, 10 dead hosts at 10 a second, listening up to 30 s: handles $($p.HandleCount), threads $($p.Threads.Count), memory $([int]($p.WorkingSet64/1MB)) MB"
                "most pings without a result at any moment: $worstWaiting (should stay near 10 hosts x 10/s x 0.1 s timeout = 10, plus timer lag)"
                "[$($t.Kinds)]; $(Counters $form)"
                Stop-Pinging $form; Pump 33; [GC]::Collect(); [GC]::WaitForPendingFinalizers(); [GC]::Collect(); $p.Refresh()
                "33 s after Stop (every wait over): handles $($p.HandleCount), threads $($p.Threads.Count), memory $([int]($p.WorkingSet64/1MB)) MB"
            }
            'mixed' {
                Pump 15; Stop-Pinging $form; Pump 3; $t = Tally
                "sent $($t.Sent), waiting $($t.Waiting) [$($t.Kinds)]"
                foreach ($g in Graphs) {
                    $bmp = New-Object System.Drawing.Bitmap($g.Width, [Math]::Max(1, $g.Height)); $g.DrawToBitmap($bmp, (New-Object System.Drawing.Rectangle(0, 0, $g.Width, $g.Height)))
                }
                $bmp = New-Object System.Drawing.Bitmap($form.Width, $form.Height); $form.DrawToBitmap($bmp, (New-Object System.Drawing.Rectangle(0, 0, $form.Width, $form.Height))); $bmp.Save((Join-Path $OutDir 'mixed.png'))
            }
        }
    } catch { $errors += $_.Exception.GetBaseException().Message }
    if ($errors) { "ERROR: $errors" }
    $form.Close(); $form.Dispose(); Pump 0.5
}
"=== log: late lines $(@(Get-ChildItem (Join-Path $dir 'Logs') -Filter *.txt | Get-Content | Select-String 'Late reply').Count), errors $(@(Get-ChildItem (Join-Path $dir 'Logs') -Filter *.txt | Get-Content | Select-String 'Error|Exception').Count) ==="
Get-ChildItem (Join-Path $dir 'Logs') -Filter *.txt | Get-Content | Select-String 'Error|Exception' | Select-Object -First 3
