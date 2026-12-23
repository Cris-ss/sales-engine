# Sobe o Sales Engine (PostgreSQL local + PM2 com API, worker, gateway e prévias) e abre o navegador.
# Seguro para rodar de novo a qualquer momento: NÃO reinicia o que já está rodando; só sobe o que estiver parado ou faltando.
# Uso: duplo clique em iniciar-sistema.bat.
param([switch]$NaoAbrirNavegador)

$ErrorActionPreference = "Stop"
$Raiz = Split-Path -Parent $PSScriptRoot
Set-Location $Raiz
$Url = "http://127.0.0.1:8010"
# %USERPROFILE%\SalesEngine, e NUNCA AppData: o Windows redireciona o AppData de apps empacotados (ex.: o Claude desktop)
# para a pasta do próprio app, e cada programa enxergaria uma pasta diferente.
$PgBase = Join-Path $env:USERPROFILE "SalesEngine"
$PgBin = Join-Path $PgBase "pgsql\bin"
$PgDados = Join-Path $PgBase "pgdata"
$PgLog = Join-Path $PgBase "postgres.log"
$PgIsReady = Join-Path $PgBin "pg_isready.exe"
$PgPorta = 5434
$Processos = @("sales-api", "sales-worker", "sales-gateway", "sales-previas")

function Passo($t)  { Write-Host "`n>> $t" -ForegroundColor Cyan }
function Ok($t)     { Write-Host "   OK  $t" -ForegroundColor Green }
function Aviso($t)  { Write-Host "   !!  $t" -ForegroundColor Yellow }
function Parar($t)  { Write-Host "`n   ERRO  $t" -ForegroundColor Red; exit 1 }

function Esperar([scriptblock]$Condicao, [int]$Segundos, [string]$Mensagem) {
    $fim = (Get-Date).AddSeconds($Segundos)
    while ((Get-Date) -lt $fim) {
        try { if (& $Condicao) { return $true } } catch { }
        Start-Sleep -Seconds 2
    }
    return $false
}

Write-Host "=== Sales Engine: iniciando ===" -ForegroundColor White

# ---------------------------------------------------------------- 1) Banco de dados (PostgreSQL local, sem Docker)
# PostgreSQL 16 na pasta do usuário: ~80 MB de RAM, contra ~1,4 GB da máquina virtual do Docker.
# Sobe com pg_ctl (e não direto pelo PM2): o Postgres recusa rodar com permissão de administrador, e o pg_ctl a reduz sozinho.
Passo "Banco de dados (PostgreSQL local, porta $PgPorta)"
function BancoPronto { & $PgIsReady -h 127.0.0.1 -p $PgPorta *> $null; return ($LASTEXITCODE -eq 0) }
if (-not (Test-Path (Join-Path $PgBin "pg_ctl.exe"))) { Parar "PostgreSQL não encontrado em $PgBin. Veja docs/operacao.md." }
if (-not (BancoPronto)) {
    # Start-Process: o Postgres não herda a saída deste script (senão seguraria o log aberto).
    # SEM -Wait: no PowerShell 5.1 o -Wait espera também os processos FILHOS, e o postgres.exe é filho do pg_ctl e
    # fica no ar para sempre, então o script travava aqui. Quem espera o banco ficar pronto é o pg_isready abaixo.
    Start-Process -FilePath (Join-Path $PgBin "pg_ctl.exe") -WindowStyle Hidden `
        -ArgumentList @("start", "-D", "`"$PgDados`"", "-l", "`"$PgLog`"")
    if (-not (Esperar { BancoPronto } 60)) { Parar "O PostgreSQL não ficou pronto em 60 s. Veja o log: $PgLog" }
}
Ok "Banco pronto"

# ---------------------------------------------------------------- 2) PM2
Passo "PM2"
$pm2 = (Get-Command pm2.cmd -ErrorAction SilentlyContinue).Source
if (-not $pm2) { $pm2 = (Get-Command pm2 -ErrorAction SilentlyContinue).Source }
if (-not $pm2 -and $env:APPDATA) { $c = Join-Path $env:APPDATA "npm\pm2.cmd"; if (Test-Path $c) { $pm2 = $c } }
if (-not $pm2) { Parar "PM2 não encontrado. Instale uma vez com:  npm install -g pm2   (veja docs\pm2.md)" }

# gateway precisa estar compilado
if (-not (Test-Path (Join-Path $Raiz "services\whatsapp-gateway\dist\src\index.js"))) {
    Aviso "Gateway ainda não compilado: compilando (uma vez)..."
    Push-Location (Join-Path $Raiz "services\whatsapp-gateway")
    try { npm run build | Out-Null; if ($LASTEXITCODE -ne 0) { Parar "Falha ao compilar o gateway (npm run build)." } } finally { Pop-Location }
}

function EstadoDoProcesso($nome) {
    # `pm2 pid <nome>` imprime o pid quando o processo está no ar e nada quando está parado/ausente (evita parsear o JSON grande do jlist).
    $saida = (& $pm2 pid $nome 2>$null | Out-String).Trim()
    if ($saida -match '^\d+$' -and [int]$saida -gt 0) { return "online" } else { return "" }
}

foreach ($nome in $Processos) {
    $st = EstadoDoProcesso $nome
    if ($st -eq "online") { Ok "$nome já estava rodando (não foi reiniciado)"; continue }
    Aviso "$nome não está rodando: subindo..."
    & $pm2 start (Join-Path $Raiz "ecosystem.config.cjs") --only $nome | Out-Null
    if ($LASTEXITCODE -ne 0) { Aviso "Não consegui subir $nome (veja: pm2 logs $nome)" } else { Ok "$nome iniciado" }
}

# ---------------------------------------------------------------- 3) Espera a API e abre o navegador
Passo "Aguardando a API responder"
$pronta = Esperar { (Invoke-WebRequest -UseBasicParsing -Uri "$Url/api/v1/health" -TimeoutSec 3).StatusCode -eq 200 } 60
if (-not $pronta) {
    & $pm2 status
    Write-Host ""
    if (Test-Path (Join-Path $Raiz "logs\api.err.log")) { Get-Content (Join-Path $Raiz "logs\api.err.log") -Tail 15 }
    Parar "A API não respondeu em 60 s. Veja as últimas linhas do log acima (ou: pm2 logs sales-api)."
}
Ok "API respondendo em $Url"

Write-Host ""
& $pm2 status
if (-not $NaoAbrirNavegador) { Start-Process $Url }
Write-Host "`nTudo no ar. Esta janela fecha sozinha em alguns segundos." -ForegroundColor Green
Start-Sleep -Seconds 6
exit 0
