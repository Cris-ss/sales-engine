"""Atalho de inicialização (Windows): confere que os arquivos existem e que o PowerShell não tem erro de sintaxe. Nada é executado."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
PS1 = RAIZ / "scripts" / "iniciar-sistema.ps1"
BAT = RAIZ / "iniciar-sistema.bat"

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="atalho de Windows")


def test_arquivos_existem_e_o_bat_chama_o_script_sem_reiniciar_nada():
    assert PS1.exists() and BAT.exists()
    bat = BAT.read_text(encoding="utf-8")
    assert "scripts\\iniciar-sistema.ps1" in bat and "ExecutionPolicy Bypass" in bat
    assert "(" not in bat.split("echo Algo deu errado", 1)[1].splitlines()[0]  # parêntese dentro do bloco `if (...)` quebra o cmd


DESPERTAR = RAIZ / "scripts" / "acordar-expediente.ps1"
AGENDAR = RAIZ / "scripts" / "agendar-despertar.ps1"


@pytest.mark.parametrize("ps1", [PS1, DESPERTAR, AGENDAR], ids=lambda p: p.name)
def test_powershell_tem_bom_utf8_para_os_acentos_e_sintaxe_valida(ps1):
    assert ps1.read_bytes().startswith(b"\xef\xbb\xbf")  # PowerShell 5.1 lê UTF-8 sem BOM como ANSI
    cmd = ("$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile("
           f"'{ps1}',[ref]$null,[ref]$e); if($e){{ $e | ForEach-Object {{ $_.Message }}; exit 1 }}")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_dados_ficam_fora_do_appdata():
    """O Windows redireciona o AppData de apps empacotados (o Claude desktop): o banco foi parar dentro da pasta do app e
    o .exe e a tarefa agendada, que rodam fora dele, não achavam o PostgreSQL."""
    for ps1 in (PS1, DESPERTAR):
        texto = ps1.read_text(encoding="utf-8-sig")
        assert "LOCALAPPDATA" not in texto and '$env:USERPROFILE "SalesEngine' in texto
    from api.services import backup_service

    assert backup_service.pasta_de_dados() == Path.home() / "SalesEngine"


def test_despertar_acorda_o_pc_e_segura_so_no_expediente():
    agendar = AGENDAR.read_text(encoding="utf-8-sig")
    assert "-WakeToRun" in agendar and "MultipleInstances IgnoreNew" in agendar and "--headless" in agendar
    despertar = DESPERTAR.read_text(encoding="utf-8-sig")
    assert "ES_SYSTEM_REQUIRED" in despertar and "AddHours(18)" in despertar
    assert "ES_DISPLAY_REQUIRED" not in despertar  # a tela pode apagar


def test_despertar_nunca_liga_o_bot():
    """O bot começou a trabalhar sozinho depois de ligar o PC, sem o Sales Engine aberto."""
    codigo = "\n".join(l for l in DESPERTAR.read_text(encoding="utf-8-sig").splitlines() if not l.lstrip().startswith("#"))
    assert "iniciar-sistema" not in codigo and "pm2" not in codigo and "Start-Process" not in codigo
    assert codigo.index("if (-not (BotLigado))") < codigo.index("SetThreadExecutionState($ES_CONTINUOUS -bor")


def test_o_script_e_idempotente_por_desenho_so_sobe_o_que_nao_esta_no_ar():
    ps1 = PS1.read_text(encoding="utf-8-sig")
    assert "já estava rodando (não foi reiniciado)" in ps1 and "pm2 pid" in ps1.replace("`pm2 pid <nome>`", "pm2 pid")
    assert "restart" not in ps1.lower().replace("reinici", "")  # nunca chama `pm2 restart`
    assert "pg_ctl.exe" in ps1 and "BancoPronto" in ps1 and "docker start" not in ps1 and "Docker Desktop.exe" not in ps1  # PostgreSQL local, sem Docker
    # O -Wait do Start-Process espera os filhos (o postgres.exe nunca termina): o script travava para sempre no pg_ctl.
    linha_pg_ctl = next(l for l in ps1.splitlines() if "Start-Process" in l and "pg_ctl.exe" in l)
    assert "-Wait" not in linha_pg_ctl
    assert "$NaoAbrirNavegador" in ps1 and "http://127.0.0.1:8010" in ps1
