# Cria (ou recria) a tarefa agendada que ACORDA o PC da suspensão nos dias úteis para o Sales Engine trabalhar no
# horário de envio (seg-sex 9h-18h). Roda como o seu usuário, sem senha e sem admin.
# A tarefa NÃO liga o bot: só mantém o PC acordado se ele já estiver ligado (você liga abrindo o Sales Engine).
#   Criar/atualizar:  powershell -ExecutionPolicy Bypass -File scripts\agendar-despertar.ps1
#   Remover:          powershell -ExecutionPolicy Bypass -File scripts\agendar-despertar.ps1 -Remover
# Gatilho: seg-sex às 08:50 e de hora em hora até 17:50 (se você suspender o PC no meio do dia, ele acorda na próxima
# hora cheia). Só uma execução por vez. Acorda da SUSPENSÃO; PC totalmente DESLIGADO só liga sozinho pela BIOS
# (opção "RTC Alarm" / "Power On by RTC"), que é configuração da placa-mãe, fora do Windows.
param([switch]$Remover)

$ErrorActionPreference = "Stop"
$Nome = "Sales Engine - acordar no expediente"
$Raiz = Split-Path -Parent $PSScriptRoot
$Script = Join-Path $Raiz "scripts\acordar-expediente.ps1"

if ($Remover) {
    Unregister-ScheduledTask -TaskName $Nome -Confirm:$false -ErrorAction SilentlyContinue
    # Encerra uma execução em andamento (parar a tarefa só fecha o conhost; o PowerShell dele seguiria segurando o PC).
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object CommandLine -like "*acordar-expediente.ps1*" |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Write-Host "Tarefa '$Nome' removida."
    exit 0
}

# conhost --headless: roda o PowerShell sem abrir (nem piscar) janela de terminal.
$acao = New-ScheduledTaskAction -Execute "conhost.exe" -WorkingDirectory $Raiz `
    -Argument "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$Script`""

$dias = @("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
$gatilho = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $dias -At "08:50"
# Repetição de hora em hora por 9h (08:50 ... 17:50), emprestada de um gatilho -Once.
$repeticao = (New-ScheduledTaskTrigger -Once -At "08:50" -RepetitionInterval (New-TimeSpan -Hours 1) `
    -RepetitionDuration (New-TimeSpan -Hours 9)).Repetition
$gatilho.Repetition = $repeticao

$config = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 10)

$usuario = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $Nome -Action $acao -Trigger $gatilho -Settings $config -Principal $usuario `
    -Description "Seg-sex no horário de envio: se o bot do Sales Engine já estiver ligado, mantém o PC acordado até 18h05. Não liga o bot." -Force | Out-Null
Write-Host "Tarefa '$Nome' criada: seg-sex 08:50, repete de hora em hora até 17:50, acorda o PC."
