<#
  Atajo de PhoneBox (en el PC con Windows) para encender y parar el servidor
  desde el móvil: llama a /api/phonebox/start o /api/phonebox/stop del
  Deployer con la clave PHONEBOX_ACTION_KEY, que se guarda junto a este script
  en deployer-phonebox.key (solo para tu usuario). Ver extras/phonebox/README.md.

    deployer-phonebox.ps1 -Action start -Index 2
    deployer-phonebox.ps1 -Action stop
#>
param(
    [ValidateSet('start', 'stop')][string]$Action = 'start',
    [int]$Index = -1,
    [string]$Deployer = 'http://192.168.1.100:8000'
)
$ErrorActionPreference = 'Stop'
$keyFile = Join-Path $PSScriptRoot 'deployer-phonebox.key'
$log = Join-Path $PSScriptRoot 'deployer-phonebox.log'
try {
    $key = (Get-Content -LiteralPath $keyFile -Raw).Trim()
    $body = @{}
    if ($Action -eq 'start') {
        if ($Index -lt 0) { throw 'Falta -Index' }
        $body.index = $Index
    }
    Invoke-RestMethod -Method Post -Uri "$Deployer/api/phonebox/$Action" -Headers @{ 'X-PhoneBox-Key' = $key } `
        -Body $body -TimeoutSec 60 | Out-Null
} catch {
    # El Deployer ya manda al widget el motivo (EULA, mods pendientes...); esto es para lo demás.
    "$(Get-Date -Format s) $Action $Index : $($_.Exception.Message)" | Add-Content -LiteralPath $log
    exit 1
}
