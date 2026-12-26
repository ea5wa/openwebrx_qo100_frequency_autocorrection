# Vigilante de rtl_tcp para Windows (openwebrx_qo100_frequency_autocorrection)
#
# Detecta un rtl_tcp "colgado": proceso vivo y con un cliente conectado, pero sin
# enviar datos (pasa, por ejemplo, con un microcorte del USB al alimentar el LNB).
# En ese caso cierra rtl_tcp, y el bucle de rtl_tcp_loop.bat lo vuelve a lanzar.
# No hace nada si la tarea de rtl_tcp esta parada a proposito (por ejemplo, para
# usar el dongle con SDR Console).
#
# Uso (PowerShell como administrador):
#   powershell -ExecutionPolicy Bypass -File .\instalar_vigilante_rtltcp.ps1
#   Opcional: -Dir C:\RADIO -TaskName "rtl_tcp QO-100" -Port 1234

param(
    [string]$Dir = "C:\RADIO",
    [string]$TaskName = "rtl_tcp QO-100",
    [int]$Port = 1234
)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory $Dir -Force | Out-Null
$script = Join-Path $Dir "watchdog_rtltcp.ps1"

$body = @'
$TaskName = "__TASK__"
$Port     = __PORT__
$Log      = "__DIR__\watchdog_rtltcp.log"
$MinRate  = 100000     # bytes/s minimos con un cliente conectado
$Avisos   = 3          # medidas malas para darlo por colgado
$Fin      = (Get-Date).AddSeconds(45)   # la tarea se repite cada minuto

function Log($m) { "$(Get-Date -Format s) $m" | Add-Content $Log }
function Conectado { [bool](Get-NetTCPConnection -LocalPort $Port -State Established -ErrorAction SilentlyContinue) }
function IoBytes($id) {
    $c = Get-CimInstance Win32_PerfRawData_PerfProc_Process -Filter "IDProcess=$id"
    if (-not $c) { return $null }
    return [double]$c.IODataBytesPersec + [double]$c.IOOtherBytesPersec
}

$n = 0; $ultimo = 0
while ((Get-Date) -lt $Fin) {
    # Si la tarea de rtl_tcp esta parada a proposito, no tocar nada
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if (-not $task -or $task.State -ne "Running") { exit }

    $proc = Get-Process rtl_tcp -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $proc) { $n = 0; Start-Sleep 3; continue }
    if ($proc.Id -ne $ultimo) { $n = 0; $ultimo = $proc.Id }

    # Sin cliente no se puede juzgar; no se reinicia la cuenta porque
    # con rtl_tcp colgado el proxy se desconecta y reconecta sin parar
    if (-not (Conectado)) { Start-Sleep 5; continue }

    $t = [Diagnostics.Stopwatch]::StartNew()
    $a = IoBytes $proc.Id; $t0 = $t.Elapsed.TotalSeconds
    Start-Sleep 3
    $b = IoBytes $proc.Id; $t1 = $t.Elapsed.TotalSeconds
    if ($null -eq $a -or $null -eq $b) { continue }
    $rate = ($b - $a) / ($t1 - $t0)
    if ($rate -ge $MinRate) { $n = 0; continue }

    $n++
    Log ("rtl_tcp con cliente pero sin datos ({0:N0} B/s), aviso {1}/{2}" -f $rate, $n, $Avisos)
    if ($n -ge $Avisos) {
        Log "rtl_tcp colgado: se cierra (el bucle .bat lo relanzara)"
        Stop-Process -Id $proc.Id -Force
        $n = 0
        Start-Sleep 12
    }
}
'@
$body = $body.Replace("__TASK__", $TaskName).Replace("__PORT__", "$Port").Replace("__DIR__", $Dir)
Set-Content -Path $script -Value $body -Encoding UTF8
Write-Host "Creado $script" -ForegroundColor Green

$a  = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
$t1 = New-ScheduledTaskTrigger -AtStartup
$t1.Delay = "PT2M"
$t2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration (New-TimeSpan -Days 3650)
$s  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
Register-ScheduledTask -TaskName "Vigilante rtl_tcp" -Action $a -Trigger $t1,$t2 -Settings $s -User "SYSTEM" -RunLevel Highest -Force | Out-Null
Write-Host "Tarea 'Vigilante rtl_tcp' registrada (vigilancia continua, como SYSTEM)" -ForegroundColor Green

# Comprobacion: con OpenWebRX abierto, rtl_tcp deberia estar enviando ~2 MB/s
$p = Get-Process rtl_tcp -ErrorAction SilentlyContinue | Select-Object -First 1
if ($p) {
    $c1 = Get-CimInstance Win32_PerfRawData_PerfProc_Process -Filter "IDProcess=$($p.Id)"; Start-Sleep 3
    $c2 = Get-CimInstance Win32_PerfRawData_PerfProc_Process -Filter "IDProcess=$($p.Id)"
    $r = (([double]$c2.IODataBytesPersec + $c2.IOOtherBytesPersec) - ([double]$c1.IODataBytesPersec + $c1.IOOtherBytesPersec)) / 3
    Write-Host ("Trafico actual de rtl_tcp: {0:N0} B/s (con la web abierta deberia rondar 2.000.000)" -f $r) -ForegroundColor Cyan
}
