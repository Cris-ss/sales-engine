"""Backup automático do banco (pg_dump), um por dia, mantendo os últimos MANTER.

- Quem dispara: o worker (verifica a cada 10 min e faz o backup se o último tiver mais de 24 h) e o botão
  "Fazer backup agora" da tela Sistema. Só roda com o sistema no ar: nada é agendado no Windows.
- Onde fica: `BACKUP_DIR` do .env ou, por padrão, `%USERPROFILE%\\SalesEngine\\backups`. Para ter cópia fora deste
  computador, aponte `BACKUP_DIR` para uma pasta sincronizada (OneDrive, Google Drive...).
- Formato custom (`-Fc`): restaura com pg_restore (veja docs/operacao.md). O arquivo é gravado como `.parcial` e só
  ganha o nome final quando o pg_dump termina com sucesso: um backup interrompido nunca conta como backup.
- A senha do banco vai para o pg_dump pela variável PGPASSWORD do processo filho, nunca pela linha de comando.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from sqlalchemy.engine import make_url

MANTER = 7
INTERVALO_H = 24
ATRASADO_H = 36          # a tela avisa quando o último backup passou disso (ou quando nunca houve)
TIMEOUT_SEG = 600
PREFIXO = "sales_engine-"
SUFIXO = ".dump"
_ERRO = "ultimo-erro.txt"
_TRAVA = threading.Lock()  # botão da tela e worker no mesmo processo não rodam dois dumps ao mesmo tempo


def pasta_de_dados() -> Path:
    """%USERPROFILE%\\SalesEngine: PostgreSQL, dados, backups e logs. NUNCA dentro de AppData: o Windows redireciona o
    AppData de apps empacotados (o Claude desktop, por exemplo) para a pasta do próprio app, e aí cada programa enxergava
    uma pasta diferente (e reinstalar o app apagaria o banco junto)."""
    return Path.home() / "SalesEngine"


def pasta_padrao() -> Path:
    if os.environ.get("BACKUP_DIR"):
        return Path(os.environ["BACKUP_DIR"])
    return pasta_de_dados() / "backups"


def localizar_pg_dump() -> str | None:
    if os.environ.get("PG_DUMP"):
        return os.environ["PG_DUMP"]
    local = pasta_de_dados() / "pgsql" / "bin" / "pg_dump.exe"
    if local.exists():
        return str(local)
    return shutil.which("pg_dump")


def listar(pasta: Path | None = None) -> list[Path]:
    """Backups completos, do mais novo para o mais antigo."""
    pasta = pasta or pasta_padrao()
    if not pasta.exists():
        return []
    return sorted(pasta.glob(f"{PREFIXO}*{SUFIXO}"), key=lambda p: p.stat().st_mtime, reverse=True)


def _comando(pg_dump: str, database_url: str, destino: Path) -> tuple[list[str], dict[str, str]]:
    u = make_url(database_url)
    cmd = [pg_dump, "-h", u.host or "127.0.0.1", "-p", str(u.port or 5432), "-U", u.username or "postgres",
           "-Fc", "--no-owner", "-f", str(destino), u.database or "sales_engine"]
    env = {**os.environ, "PGCONNECT_TIMEOUT": "15"}
    if u.password:
        env["PGPASSWORD"] = u.password
    return cmd, env


def fazer_backup(database_url: str, pasta: Path | None = None, *, agora: datetime | None = None,
                 executar: Callable[..., subprocess.CompletedProcess] = subprocess.run, pg_dump: str | None = None) -> dict[str, Any]:
    """Faz um backup agora. Nunca levanta exceção: devolve {ok, arquivo|erro}. Grava o último erro para a tela mostrar."""
    pasta = pasta or pasta_padrao()
    if not _TRAVA.acquire(blocking=False):
        return {"ok": False, "erro": "Já há um backup em andamento."}
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        pg_dump = pg_dump or localizar_pg_dump()
        if not pg_dump:
            return _falhou(pasta, "pg_dump não encontrado (defina PG_DUMP no .env ou veja docs/operacao.md).")
        agora = agora or datetime.now()
        final = pasta / f"{PREFIXO}{agora:%Y-%m-%d_%H%M%S}{SUFIXO}"
        parcial = final.with_suffix(".parcial")
        cmd, env = _comando(pg_dump, database_url, parcial)
        inicio = time.monotonic()
        try:
            r = executar(cmd, env=env, capture_output=True, text=True, timeout=TIMEOUT_SEG,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as exc:
            parcial.unlink(missing_ok=True)
            return _falhou(pasta, f"pg_dump não rodou: {exc}")
        if r.returncode != 0 or not parcial.exists() or parcial.stat().st_size == 0:
            parcial.unlink(missing_ok=True)
            return _falhou(pasta, (r.stderr or r.stdout or f"pg_dump terminou com código {r.returncode}").strip().splitlines()[0][:300])
        parcial.replace(final)
        (pasta / _ERRO).unlink(missing_ok=True)
        apagados = [p.name for p in listar(pasta)[MANTER:]]
        for nome in apagados:
            (pasta / nome).unlink(missing_ok=True)
        return {"ok": True, "arquivo": str(final), "tamanho_bytes": final.stat().st_size,
                "duracao_seg": round(time.monotonic() - inicio, 1), "apagados": apagados}
    finally:
        _TRAVA.release()


def _falhou(pasta: Path, erro: str) -> dict[str, Any]:
    try:
        (pasta / _ERRO).write_text(f"{datetime.now():%d/%m/%Y %H:%M} {erro}", encoding="utf-8")
    except OSError:
        pass
    return {"ok": False, "erro": erro}


def precisa_de_backup(pasta: Path | None = None, intervalo_h: float = INTERVALO_H, agora: float | None = None) -> bool:
    b = listar(pasta)
    return not b or ((agora or time.time()) - b[0].stat().st_mtime) >= intervalo_h * 3600


def estado(pasta: Path | None = None, agora: float | None = None) -> dict[str, Any]:
    pasta = pasta or pasta_padrao()
    b = listar(pasta)
    agora = agora or time.time()
    ultimo = None
    if b:
        st = b[0].stat()
        ultimo = {"arquivo": b[0].name, "em": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
                  "tamanho_bytes": st.st_size, "horas_atras": round((agora - st.st_mtime) / 3600, 1)}
    erro = (pasta / _ERRO).read_text(encoding="utf-8").strip() if (pasta / _ERRO).exists() else None
    return {"pasta": str(pasta), "quantidade": len(b), "manter": MANTER, "ultimo": ultimo, "ultimo_erro": erro,
            "atrasado": ultimo is None or ultimo["horas_atras"] >= ATRASADO_H, "pg_dump_encontrado": localizar_pg_dump() is not None}


class BackupAutomatico:
    """Para o laço do worker: verifica de tempos em tempos e, se precisar, faz o backup numa thread (o ciclo não espera)."""

    def __init__(self, database_url: str, verificar_a_cada_seg: float = 600, pasta: Path | None = None, escrever=print):
        self.database_url = database_url
        self.verificar_a_cada_seg = verificar_a_cada_seg
        self.pasta = pasta
        self.escrever = escrever
        self._proxima = 0.0
        self._thread: threading.Thread | None = None

    def talvez(self, agora: float | None = None) -> bool:
        agora = agora if agora is not None else time.monotonic()
        if agora < self._proxima or (self._thread and self._thread.is_alive()):
            return False
        self._proxima = agora + self.verificar_a_cada_seg
        if not precisa_de_backup(self.pasta):
            return False
        self._thread = threading.Thread(target=self._rodar, name="backup-banco", daemon=True)
        self._thread.start()
        return True

    def _rodar(self) -> None:
        r = fazer_backup(self.database_url, self.pasta)
        if r["ok"]:
            self.escrever(f"[backup] banco salvo em {r['arquivo']} ({r['tamanho_bytes'] // 1024} KB, {r['duracao_seg']} s).")
        else:
            self.escrever(f"[backup] FALHOU: {r['erro']}")
