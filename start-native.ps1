<#
.SYNOPSIS
    Jalankan TicketWar Microservices Cluster secara NATIVE di Windows (Tanpa Docker!).
.EXAMPLE
    .\start-native.ps1                                          # PC 1 (Primary) default
    .\start-native.ps1 -Role primary -Peer "http://192.168.1.20:8080"
    .\start-native.ps1 -Role backup                             # PC 2 (Backup / Failover)
#>
param(
    [ValidateSet("primary", "backup")]
    [string]$Role = "primary",
    [int]$Port = 8080,
    [int]$Replicas = 2,
    [string]$Peer = "",
    [ValidateSet("sqlite", "postgres")]
    [string]$Db = "sqlite"
)

$ErrorActionPreference = "Stop"

# Build frontend jika folder dist belum ada
$distIndex = Join-Path $PSScriptRoot "frontend\dist\index.html"
if (-not (Test-Path $distIndex)) {
    Write-Host "[TicketWar] Membangun Frontend Vue 3 (npm run build)..." -ForegroundColor Cyan
    Push-Location (Join-Path $PSScriptRoot "frontend")
    if (-not (Test-Path "node_modules")) {
        npm install
    }
    npm run build
    Pop-Location
}

Write-Host "[TicketWar] Menyalakan Native Microservices Cluster (Role=$Role, Port=$Port, Replicas=$Replicas, DB=$Db)..." -ForegroundColor Green

$argsList = @(
    "native_runner/cluster.py",
    "--role", $Role,
    "--port", $Port,
    "--replicas", $Replicas,
    "--db", $Db
)
if ($Peer -ne "") {
    $argsList += @("--peer", $Peer)
}

python @argsList
