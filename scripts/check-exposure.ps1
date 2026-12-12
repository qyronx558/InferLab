# Fails if the local API, database or a GPU engine can be reached from outside this PC.
# Read-only: it inspects listening sockets, port forwards and tunnel processes.
[CmdletBinding()]
param([int[]]$Port = @(5173, 8000, 11434, 55432))

$ErrorActionPreference = "Stop"
$engines = @("ollama", "llama-server")
$tunnels = @("cloudflared", "ngrok", "tailscaled", "frpc")
$loopback = @("127.0.0.1", "::1")
$problems = @()

foreach ($socket in Get-NetTCPConnection -State Listen) {
    $process = Get-Process -Id $socket.OwningProcess -ErrorAction SilentlyContinue
    $name = if ($process) { $process.ProcessName } else { "unknown" }
    $watched = ($Port -contains $socket.LocalPort) -or ($engines -contains $name)
    if ($watched -and $loopback -notcontains $socket.LocalAddress) {
        $problems += "$name listens on $($socket.LocalAddress):$($socket.LocalPort), not loopback only."
    }
}
foreach ($process in Get-Process -Name $tunnels -ErrorAction SilentlyContinue) {
    $problems += "Tunnel process $($process.ProcessName) is running. Confirm what it publishes."
}
$forwards = netsh interface portproxy show all | Where-Object { $_ -match "^\S+\s+\d+\s+\S+\s+\d+" }
foreach ($forward in $forwards) { $problems += "Windows port forward: $($forward.Trim())" }

if ($problems) {
    $problems | ForEach-Object { Write-Host "FAIL  $_" }
    exit 1
}
Write-Host "PASS  InferLab ports ($($Port -join ', ')) and GPU engines are loopback only; no tunnel or port forward found."
