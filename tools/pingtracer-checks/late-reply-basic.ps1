param([string]$Exe, [string]$OutDir, [int]$Seconds = 8)
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$asm = [Reflection.Assembly]::LoadFrom($Exe)
function New-Obj($n) { [Activator]::CreateInstance($asm.GetType($n)) }
$tCfg = $asm.GetType('PingTracer.Tracer.PingConfiguration'); $tMain = $asm.GetType('PingTracer.MainForm')
$fl = [Reflection.BindingFlags]'NonPublic,Instance'

# limits and saving
$c = New-Obj 'PingTracer.Tracer.PingConfiguration'
"new profile: late wait $($c.lateReplyWaitMs) (off)"
$c.pingTimeoutMs = 5000; $c.lateReplyWaitMs = 99999; "timeout 5000 + asked 99999 -> uses $($c.GetLateReplyWaitMs()) (total capped at 30000)"
$c.lateReplyWaitMs = 4000
$xs = New-Object System.Xml.Serialization.XmlSerializer($tCfg); $w = New-Object System.IO.StringWriter; $xs.Serialize($w, $c)
"saved 4000 -> loaded $($xs.Deserialize([System.IO.StringReader]::new($w.ToString())).lateReplyWaitMs); old file without the field -> $($xs.Deserialize([System.IO.StringReader]::new(($w.ToString() -replace '<lateReplyWaitMs>4000</lateReplyWaitMs>', ''))).lateReplyWaitMs)"

# editor picture
$dir = Join-Path $OutDir 'late'; if (Test-Path $dir) { Remove-Item -Recurse -Force $dir }; New-Item -ItemType Directory -Force $dir | Out-Null
$s = New-Obj 'PingTracer.Settings'; $s.logTextOutputToFile = $true; [void]$s.Save((Join-Path $dir 'settings.cfg'))
[Environment]::CurrentDirectory = $dir
$cf = [Activator]::CreateInstance($asm.GetType('PingTracer.ConfigurationForm'), @($null))
$cf.StartPosition = 'Manual'; $cf.Location = New-Object System.Drawing.Point(-3000, -3000); $cf.Show(); [System.Windows.Forms.Application]::DoEvents()
$bmp = New-Object System.Drawing.Bitmap($cf.Width, $cf.Height); $cf.DrawToBitmap($bmp, (New-Object System.Drawing.Rectangle(0, 0, $cf.Width, $cf.Height))); $bmp.Save((Join-Path $OutDir 'late-editor.png')); $cf.Close()

# real runs
$runs = @(
  @('far, late off', '139.130.4.5', 100, 0),
  @('far, late on', '139.130.4.5', 100, 2000),
  @('far, late too short', '139.130.4.5', 100, 100),
  @('near, late on', '1.1.1.1', 1000, 2000)
)
$all = New-Obj 'PingTracer.PingConfigurations'
foreach ($r in $runs) {
    $k = New-Obj 'PingTracer.Tracer.PingConfiguration'; $k.displayName = $r[0]
    $o = New-Obj 'PingTracer.Tracer.Host'; $o.hostname = $r[1]; $k.hosts.Add($o)
    $k.doTraceRoute = $false; $k.reverseDnsLookup = $false; $k.rate = 2; $k.pingsPerSecond = $true
    $k.pingTimeoutMs = $r[2]; $k.lateReplyWaitMs = $r[3]; $k.logSuccesses = $true; $k.logFailures = $true
    $all.configurations.Add($k)
}
[void]$all.Save((Join-Path $dir 'hosts.cfg'))
[System.Windows.Forms.Application]::EnableVisualStyles()
foreach ($r in $runs) {
    $form = [Activator]::CreateInstance($tMain, [object[]]@(, [string[]]@('-h', $r[0], '-s')))
    $form.Show(); $end = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $end) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 20 }
    # stop sending, then let late replies arrive
    $btn = $tMain.GetMethod('btnStart_Click', $fl); $btn.Invoke($form, @($form, [EventArgs]::Empty))
    $end = (Get-Date).AddSeconds(3)
    while ((Get-Date) -lt $end) { [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 20 }
    $ok = $tMain.GetField('successfulPings', $fl).GetValue($form); $bad = $tMain.GetField('failedPings', $fl).GetValue($form)
    $graphs = $tMain.GetField('pingGraphs').GetValue($null)
    $sw = New-Object System.IO.StringWriter
    foreach ($g in $graphs.Values) { [void]$g.WriteCsvRows($sw) }
    $csvPath = Join-Path $OutDir "late-$($r[0] -replace '[ ,]+', '-').csv"
    Set-Content $csvPath ($asm.GetType('PingTracer.PingGraphControl').GetField('CsvHeader').GetValue($null) + "`r`n" + $sw.ToString())
    $rows = Import-Csv $csvPath
    $bmp = New-Object System.Drawing.Bitmap($form.Width, $form.Height); $form.DrawToBitmap($bmp, (New-Object System.Drawing.Rectangle(0, 0, $form.Width, $form.Height))); $bmp.Save((Join-Path $OutDir "late-$($r[0] -replace '[ ,]+', '-').png"))
    $groups = ($rows | Group-Object Result | ForEach-Object { "$($_.Name)=$($_.Count)" }) -join ' '
    $lateTimes = ($rows | Where-Object Result -eq 'Late' | Select-Object -First 3 | ForEach-Object { $_.RoundTripMs }) -join ','
    "'$($r[0])' (timeout $($r[2]), late wait $($r[3])): counters $ok ok / $bad failed; CSV: $groups; first late RTTs: $lateTimes"
    $form.Close(); $form.Dispose()
}
"--- log ---"
Get-ChildItem (Join-Path $dir 'Logs') -Filter *.txt | Get-Content | Select-String 'Late reply' | Select-Object -First 3
(Get-ChildItem (Join-Path $dir 'Logs') -Filter *.txt | Get-Content | Select-String 'TimedOut').Count
