param([string]$Exe, [int]$Rounds = 20000)
$asm = [Reflection.Assembly]::LoadFrom($Exe)
$src = @"
using System;
using System.Reflection;
using System.Threading;
public static class LateRace
{
    static MethodInfo start, claim; static Type t;
    static void Init(Assembly a) { t = a.GetType("PingTracer.MainForm+LateReplyWatch", true); start = t.GetMethod("Start"); claim = t.GetMethod("ClaimForReply"); }
    // Timer set for timeoutMs, reply claimed after a random spin of up to about 2 ms: exactly one of the two must win, every time.
    public static string Race(Assembly a, int rounds)
    {
        Init(a);
        Random rnd = new Random(1);
        int[] fired = new int[rounds]; bool[] claimed = new bool[rounds];
        int replyWon = 0;
        for (int i = 0; i < rounds; i++)
        {
            object w = Activator.CreateInstance(t, true);
            int k = i;
            Action onTimeout = delegate { Interlocked.Increment(ref fired[k]); };
            start.Invoke(w, new object[] { 1, onTimeout });
            long until = System.Diagnostics.Stopwatch.GetTimestamp() + (long)(System.Diagnostics.Stopwatch.Frequency * (8 + rnd.NextDouble() * 16) / 1000); while (System.Diagnostics.Stopwatch.GetTimestamp() < until) { }
            claimed[i] = (bool)claim.Invoke(w, null);
            if (claimed[i]) replyWon++;
        }
        Thread.Sleep(500);
        int bad = 0, double_ = 0;
        for (int i = 0; i < rounds; i++)
        {
            int outcomes = fired[i] + (claimed[i] ? 1 : 0);
            if (outcomes == 0) bad++;
            if (outcomes > 1) double_++;
        }
        return rounds + " rounds: reply first " + replyWon + ", timeout first " + (rounds - replyWon) + "; neither " + bad + ", both " + double_;
    }
    // A reply that comes before Start is even called: the timeout must never fire.
    public static string ReplyBeforeStart(Assembly a, int rounds)
    {
        Init(a);
        int fired = 0;
        for (int i = 0; i < rounds; i++)
        {
            object w = Activator.CreateInstance(t, true);
            bool c = (bool)claim.Invoke(w, null);
            if (!c) return "claim refused at round " + i;
            Action onTimeout = delegate { Interlocked.Increment(ref fired); };
            start.Invoke(w, new object[] { 0, onTimeout });
        }
        Thread.Sleep(300);
        return rounds + " replies before the timer started: timeout fired " + fired + " times (must be 0)";
    }
    // Many watches started at once with no reply: every one must fire, once, on time.
    public static string AllFire(Assembly a, int count, int timeoutMs)
    {
        Init(a);
        int fired = 0; long lateSum = 0; long worst = 0;
        System.Diagnostics.Stopwatch sw = System.Diagnostics.Stopwatch.StartNew();
        long[] started = new long[count];
        for (int i = 0; i < count; i++)
        {
            object w = Activator.CreateInstance(t, true);
            int k = i;
            started[k] = sw.ElapsedMilliseconds;
            Action onTimeout = delegate {
                long overdue = sw.ElapsedMilliseconds - started[k] - timeoutMs;
                Interlocked.Add(ref lateSum, overdue);
                long cur; do { cur = Interlocked.Read(ref worst); } while (overdue > cur && Interlocked.CompareExchange(ref worst, overdue, cur) != cur);
                Interlocked.Increment(ref fired);
            };
            start.Invoke(w, new object[] { timeoutMs, onTimeout });
        }
        Thread.Sleep(timeoutMs + 2000);
        return count + " timers of " + timeoutMs + " ms: fired " + fired + ", mean overdue " + (fired == 0 ? 0 : lateSum / fired) + " ms, worst " + worst + " ms";
    }
}
"@
Add-Type -TypeDefinition $src
[LateRace]::Race($asm, 4000)
[LateRace]::ReplyBeforeStart($asm, 5000)
[LateRace]::AllFire($asm, 5000, 300)
