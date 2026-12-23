"""Backup automático do banco: pg_dump de verdade no banco _test, rotação dos últimos 7, falha visível e a API da tela Sistema."""

from __future__ import annotations

import os
import subprocess
import time
from datetime import datetime, timedelta

import pytest

from api.services import backup_service as bk
from tests.conftest import _url_teste


def _ok(cmd, **kw):  # pg_dump falso: grava o arquivo pedido em -f
    destino = cmd[cmd.index("-f") + 1]
    with open(destino, "wb") as f:
        f.write(b"PGDMP-falso")
    return subprocess.CompletedProcess(cmd, 0, "", "")


@pytest.mark.skipif(bk.localizar_pg_dump() is None, reason="pg_dump não instalado nesta máquina")
def test_backup_real_do_banco_de_teste_e_restauravel(tmp_path, engine):
    r = bk.fazer_backup(_url_teste(), tmp_path)
    assert r["ok"], r
    arq = tmp_path / os.path.basename(r["arquivo"])
    assert arq.read_bytes()[:5] == b"PGDMP"                      # formato custom do pg_dump (restaura com pg_restore)
    assert not list(tmp_path.glob("*.parcial"))
    e = bk.estado(tmp_path)
    assert e["quantidade"] == 1 and e["atrasado"] is False and e["ultimo_erro"] is None


def test_mantem_so_os_7_mais_recentes(tmp_path):
    t0 = datetime(2026, 11, 1, 3, 0)
    for i in range(10):
        r = bk.fazer_backup("postgresql+psycopg2://u:s@127.0.0.1:5434/sales_engine", tmp_path, agora=t0 + timedelta(days=i),
                            executar=_ok, pg_dump="pg_dump")
        assert r["ok"]
        # mtime em ordem, como se cada um tivesse sido feito num dia
        os.utime(r["arquivo"], (time.time() - (10 - i) * 86400,) * 2)
    nomes = sorted(p.name for p in bk.listar(tmp_path))
    assert len(nomes) == 7 and nomes[0] == "sales_engine-2026-11-04_030000.dump" and nomes[-1].startswith("sales_engine-2026-11-10")


def test_senha_vai_por_variavel_de_ambiente_e_nunca_na_linha_de_comando(tmp_path):
    vistos = {}

    def espiao(cmd, **kw):
        vistos["cmd"], vistos["env"] = cmd, kw["env"]
        return _ok(cmd)

    bk.fazer_backup("postgresql+psycopg2://operador:s3gr3d0@127.0.0.1:5434/sales_engine", tmp_path, executar=espiao, pg_dump="pg_dump")
    assert "s3gr3d0" not in " ".join(vistos["cmd"]) and vistos["env"]["PGPASSWORD"] == "s3gr3d0"
    assert vistos["cmd"][vistos["cmd"].index("-p") + 1] == "5434"


def test_falha_nao_conta_como_backup_e_aparece_na_tela(tmp_path):
    def falha(cmd, **kw):
        open(cmd[cmd.index("-f") + 1], "wb").write(b"meio arquivo")
        return subprocess.CompletedProcess(cmd, 1, "", 'pg_dump: error: connection to server failed: Connection refused\nmais linhas')

    r = bk.fazer_backup("postgresql+psycopg2://u:s@127.0.0.1:5434/x", tmp_path, executar=falha, pg_dump="pg_dump")
    assert r == {"ok": False, "erro": "pg_dump: error: connection to server failed: Connection refused"}
    e = bk.estado(tmp_path)
    assert e["quantidade"] == 0 and e["atrasado"] is True and "Connection refused" in e["ultimo_erro"]
    assert not list(tmp_path.iterdir()) or [p.name for p in tmp_path.iterdir()] == ["ultimo-erro.txt"]  # o .parcial foi apagado

    assert bk.fazer_backup("postgresql+psycopg2://u:s@h/x", tmp_path, executar=_ok, pg_dump="pg_dump")["ok"]
    assert bk.estado(tmp_path)["ultimo_erro"] is None           # o sucesso seguinte limpa o aviso


def test_automatico_so_faz_quando_o_ultimo_tem_mais_de_24h(tmp_path, monkeypatch):
    feitos = []
    monkeypatch.setattr(bk, "fazer_backup", lambda url, pasta=None, **kw: feitos.append(1) or {"ok": False, "erro": "x"})
    a = bk.BackupAutomatico("url", verificar_a_cada_seg=600, pasta=tmp_path, escrever=lambda t: None)
    assert a.talvez(agora=0) is True                            # nunca houve backup
    a._thread.join()
    assert a.talvez(agora=100) is False                         # só verifica de 10 em 10 min
    (tmp_path / "sales_engine-2026-11-28_030000.dump").write_bytes(b"PGDMP")
    assert a.talvez(agora=700) is False                         # backup recente: não refaz
    velho = time.time() - 25 * 3600
    os.utime(tmp_path / "sales_engine-2026-11-28_030000.dump", (velho, velho))
    assert a.talvez(agora=1400) is True and len(feitos) == 2


def test_api_da_tela_sistema(client, tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path))
    e = client.get("/api/v1/sistema/backup").json()
    assert e["pasta"] == str(tmp_path) and e["quantidade"] == 0 and e["atrasado"] is True
    monkeypatch.setattr(bk, "fazer_backup", lambda url, pasta=None, **kw: {"ok": True, "arquivo": "x"})
    r = client.post("/api/v1/sistema/backup").json()
    assert r["ok"] is True and r["estado"]["pasta"] == str(tmp_path)
