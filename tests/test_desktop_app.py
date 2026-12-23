"""App de desktop: ao abrir SEMPRE garante tudo no ar; com a janela aberta, o vigia religa o que caiu sem você mandar e
respeita o que você parou na tela Sistema. O pywebview só existe no ambiente do app: aqui ele é substituído por um falso."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import types
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture()
def app(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(Window=object))
    spec = importlib.util.spec_from_file_location("desktop_app", RAIZ / "desktop" / "app.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "LOG_LAUNCHER", tmp_path / "launcher.log")
    monkeypatch.setattr(mod, "PASTA_DADOS", tmp_path)
    return mod


def _resposta(dados):
    class R(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False
    return R(json.dumps(dados).encode())


@pytest.mark.parametrize("estados, esperado", [
    ({"sales-api": "rodando", "sales-worker": "rodando"}, []),
    ({"sales-api": "rodando", "sales-worker": "parado"}, []),                  # você parou: fica parado
    ({"sales-api": "rodando", "sales-worker": "erro"}, ["sales-worker"]),      # o PM2 desistiu
    ({"sales-api": "rodando", "sales-gateway": "nao_iniciado"}, ["sales-gateway"]),
])
def test_vigia_so_religa_o_que_caiu_sem_voce_mandar(app, monkeypatch, estados, esperado):
    dados = {"pm2_disponivel": True, "processos": [{"nome": n, "estado": e} for n, e in estados.items()]}
    monkeypatch.setattr(app.urllib.request, "urlopen", lambda url, timeout: _resposta(dados))
    assert app.processos_com_problema() == esperado


def test_ao_abrir_com_a_api_no_ar_mostra_a_tela_e_ainda_assim_roda_o_script(app, monkeypatch):
    rodou = []
    janela = types.SimpleNamespace(load_url=lambda url: rodou.append(("tela", url)))
    ini = app.Inicializador(RAIZ)
    ini._janela = janela
    monkeypatch.setattr(app, "api_no_ar", lambda: True)
    monkeypatch.setattr(ini, "_garantir_por_tras", lambda motivo: rodou.append(("script", motivo)))

    class ThreadImediata:
        def __init__(self, target, args=(), daemon=None): self.t, self.a = target, args
        def start(self): self.t(*self.a)

    monkeypatch.setattr(app.threading, "Thread", ThreadImediata)
    ini.iniciar()
    assert rodou == [("tela", app.URL), ("script", "abertura")]  # antes: só abria a tela e nada mais subia


def test_garantir_nao_roda_duas_vezes_ao_mesmo_tempo(app, monkeypatch):
    ini = app.Inicializador(RAIZ)
    disparos = []
    monkeypatch.setattr(ini, "_disparar_script", lambda: disparos.append(1) or types.SimpleNamespace(wait=lambda timeout: 0, returncode=0))
    ini._script.acquire()           # outra execução em andamento
    ini._garantir_por_tras("vigia")
    assert disparos == []
    ini._script.release()
    ini._garantir_por_tras("vigia")
    assert disparos == [1]


def test_processo_filho_nao_herda_a_pasta_de_dlls_do_app(app):
    """Senão o PostgreSQL ligado pelo app prende a VCRUNTIME140.dll do app e o .exe não pode mais ser atualizado."""
    fonte = (RAIZ / "desktop" / "app.py").read_text(encoding="utf-8")
    assert "sem_pasta_de_dlls_do_app():\n            proc = subprocess.Popen(" in fonte
    with app.sem_pasta_de_dlls_do_app():  # fora do .exe não faz nada (e não quebra)
        pass
