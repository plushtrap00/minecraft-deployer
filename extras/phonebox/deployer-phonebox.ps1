<#
  Atajo de PhoneBox (en el PC con Windows) para encender y parar el servidor
  desde el móvil: llama a /api/phonebox/start o /api/phonebox/stop del
  Deployer con la clave PHONEBOX_ACTION_KEY, que se guarda junto a este script
  en deployer-phonebox.key (solo para tu usuario). La dirección del Deployer
  va en deployer-phonebox.url, al lado (p. ej. http://192.168.1.50:8000), o
  en -Deployer. Ver extras/phonebox/README.md.

    deployer-phonebox.ps1 -Action start -Index 2
    deployer-phonebox.ps1 -Action stop
#>
param(
    [ValidateSet('start', 'stop')][string]$Action = 'start',
    [int]$Index = -1,
    [string]$Deployer = ''
)
$ErrorActionPreference = 'Stop'
$keyFile = Join-Path $PSScriptRoot 'deployer-phonebox.key'
$log = Join-Path $PSScriptRoot 'deployer-phonebox.log'
$urlFile = Join-Path $PSScriptRoot 'deployer-phonebox.url'
try {
    if (-not $Deployer -and (Test-Path -LiteralPath $urlFile)) {
        $Deployer = (Get-Content -LiteralPath $urlFile -Raw).Trim()
    }
    if (-not $Deployer) { throw "Falta la dirección del Deployer: guárdala en $urlFile" }
    $Deployer = $Deployer.TrimEnd('/')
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
