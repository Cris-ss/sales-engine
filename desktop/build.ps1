# Gera o app de desktop (desktop\dist\SalesEngine\SalesEngine.exe) e o atalho "Sales Engine" na Área de Trabalho.
# Uso (a partir da raiz do sales-engine):  powershell -ExecutionPolicy Bypass -File desktop\build.ps1
# Primeira vez: o ambiente desktop\.venv precisa existir (veja desktop\README.md).

$ErrorActionPreference = "Stop"
$Desktop = $PSScriptRoot
$Py = Join-Path $Desktop ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { throw "Ambiente desktop\.venv não encontrado. Veja desktop\README.md." }

Push-Location $Desktop
try {
    & $Py gerar_icone.py
    if ($LASTEXITCODE -ne 0) { throw "Falha ao gerar o ícone." }
    # Caminhos absolutos: com --specpath, o PyInstaller resolveria os relativos a partir de build\.
    & $Py -m PyInstaller --noconfirm --clean --windowed --onedir --name SalesEngine --icon (Join-Path $Desktop "icone.ico") `
        --distpath (Join-Path $Desktop "dist") --workpath (Join-Path $Desktop "build") --specpath (Join-Path $Desktop "build") `
        (Join-Path $Desktop "app.py")
    if ($LASTEXITCODE -ne 0) { throw "Falha no PyInstaller." }
} finally { Pop-Location }

$Exe = Join-Path $Desktop "dist\SalesEngine\SalesEngine.exe"
$Atalho = Join-Path ([Environment]::GetFolderPath("Desktop")) "Sales Engine.lnk"
$sh = New-Object -ComObject WScript.Shell
$lnk = $sh.CreateShortcut($Atalho)
$lnk.TargetPath = $Exe
$lnk.WorkingDirectory = Split-Path $Exe
$lnk.IconLocation = "$Exe,0"
$lnk.Description = "Sales Engine"
$lnk.Save()
Write-Host "Pronto: $Exe"
Write-Host "Atalho: $Atalho"
