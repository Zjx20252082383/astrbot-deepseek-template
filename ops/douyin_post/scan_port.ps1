$ip = "172.16.57.127"
$ports = 40000..40500
$open = $ports | ForEach-Object -Parallel {
    $p = $_
    $c = New-Object System.Net.Sockets.TcpClient
    $ar = $c.BeginConnect($using:ip, $p, $null, $null)
    if ($ar.AsyncWaitHandle.WaitOne(150)) {
        try { $c.EndConnect($ar); if ($c.Connected) { $p } } catch {}
    }
    $c.Close()
} -ThrottleLimit 100
if ($open) { $open | Sort-Object | ForEach-Object { "OPEN: $_" } } else { "NONE_IN_40000-40500" }
