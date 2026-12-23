# Expediente do Sales Engine: chamado pela tarefa agendada "Sales Engine - acordar no expediente"
# (scripts/agendar-despertar.ps1), nos dias úteis a partir das 8h50, de hora em hora.
#
# NUNCA liga o bot: quem liga é você, abrindo o Sales Engine. Antes este script subia tudo sozinho, e o
# bot começava a mandar mensagem logo depois de ligar o PC, sem o app aberto.
# Só faz uma coisa: se o bot JÁ estiver ligado, segura o PC acordado até as 18h05 (ES_SYSTEM_REQUIRED). A TELA pode
# apagar, e suspender na mão continua funcionando; a próxima repetição da tarefa acorda o PC, e o bot que estava ligado
# antes da suspensão continua. Bot desligado, fim de semana ou depois das 18h05: sai sem fazer nada.
param([string]$Processo = "etapa7_whatsapp.worker")

$ErrorActionPreference = "Continue"
$Log = Join-Path $env:USERPROFILE "SalesEngine\expediente.log"
New-Item -ItemType Directory -Force -Path (Split-Path $Log) | Out-Null

function Registrar($t) { Add-Content -Path $Log -Value ("{0:yyyy-MM-dd HH:mm:ss}  {1}" -f (Get-Date), $t) -Encoding utf8 }

# Olha só a lista de processos do Windows: chamar o `pm2` aqui ligaria o daemon dele.
function BotLigado {
    $achados = Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*$Processo*" }
    return [bool]$achados
}

$agora = Get-Date
$fim = $agora.Date.AddHours(18).AddMinutes(5)
$diaUtil = $agora.DayOfWeek -notin @([DayOfWeek]::Saturday, [DayOfWeek]::Sunday)

if (-not $diaUtil -or $agora -ge $fim) {
    Registrar "fora do expediente: nada a fazer"
    exit 0
}
if (-not (BotLigado)) {
    Registrar "bot desligado: nada a fazer (ele só liga quando você abre o Sales Engine)"
    exit 0
}

Add-Type -Namespace SalesEngine -Name Energia -MemberDefinition @"
[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint flags);
"@
$ES_CONTINUOUS = [uint32]"0x80000000"
$ES_SYSTEM_REQUIRED = [uint32]"0x00000001"

Registrar ("bot ligado: segurando o PC acordado até {0:HH:mm}" -f $fim)
$faltas = 0
try {
    while ((Get-Date) -lt $fim) {
        # Renova a cada minuto (a mesma thread; o pedido vale enquanto este processo viver).
        [void][SalesEngine.Energia]::SetThreadExecutionState($ES_CONTINUOUS -bor $ES_SYSTEM_REQUIRED)
        Start-Sleep -Seconds 60
        # Você desligou o bot pela tela Sistema: solta o PC. Três faltas seguidas, para não confundir com um reinício.
        if (BotLigado) { $faltas = 0 } else { $faltas++ }
        if ($faltas -ge 3) { Registrar "bot foi desligado"; break }
    }
} finally {
    [void][SalesEngine.Energia]::SetThreadExecutionState($ES_CONTINUOUS)
    Registrar "PC liberado para dormir"
}
