"""Sales Engine como app de desktop: uma janela própria (WebView2) em vez de aba do navegador.

Ao abrir: SEMPRE roda scripts/iniciar-sistema.ps1 escondido (PostgreSQL local, PM2 com API, worker, gateway e prévias;
só sobe o que estiver parado, nunca reinicia o que já roda). Se a API já responde, a interface aparece na hora e o script
roda por trás; senão mostra a tela de carregamento até a API responder.
Com a janela aberta, um vigia confere a cada minuto: banco/API fora, processo em erro (o PM2 desistiu) ou que sumiu do
PM2 -> roda o script de novo. Processo que você PAROU pela tela Sistema fica parado (o vigia respeita).
Fechar a janela NÃO derruba nada: o bot continua recebendo mensagens. Para parar tudo, use a tela Sistema.

Rodar sem empacotar:  desktop/.venv/Scripts/python desktop/app.py
Gerar o .exe:         desktop/build.ps1
"""

from __future__ import annotations

import contextlib
import json
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import webview


@contextlib.contextmanager
def sem_pasta_de_dlls_do_app():
    """O .exe (PyInstaller) aponta a busca de DLLs do Windows para a pasta _internal do app, e os processos filhos HERDAM
    isso: o PostgreSQL ligado pelo app carregava a VCRUNTIME140.dll de dentro de desktop/dist, ficava preso a ela e
    impedia atualizar o app com o banco no ar. Só durante a criação do processo filho a busca volta ao padrão do
    Windows; depois o app (que ainda carrega DLLs próprias) volta a enxergar a sua pasta."""
    congelado = getattr(sys, "frozen", False) and sys.platform == "win32"
    if congelado:
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        yield
    finally:
        if congelado:
            ctypes.windll.kernel32.SetDllDirectoryW(getattr(sys, "_MEIPASS", None))

URL = "http://127.0.0.1:8010"
TITULO = "Sales Engine"
CREATE_NO_WINDOW = 0x08000000
# %USERPROFILE%\SalesEngine (mesma pasta do banco, fora do AppData: veja backup_service.pasta_de_dados).
PASTA_DADOS = Path.home() / "SalesEngine"
# Sessão da janela (localStorage) continua onde sempre esteve, para não perder as preferências de tela.
PASTA_WEBVIEW = Path.home() / "AppData" / "Local" / "SalesEngine" / "webview"
LOG_LAUNCHER = PASTA_DADOS / "launcher.log"   # o que o launcher fez (diagnóstico)
LOG_SCRIPT = PASTA_DADOS / "iniciar-sistema.log"  # saída da última execução do script


def registrar(texto: str) -> None:
    try:
        PASTA_DADOS.mkdir(parents=True, exist_ok=True)
        with open(LOG_LAUNCHER, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {texto}\n")
    except OSError:
        pass


def raiz_do_projeto() -> Path:
    """Sobe a partir do .exe (ou deste arquivo) até achar a pasta do sales-engine."""
    inicio = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    for pasta in (inicio, *inicio.parents):
        if (pasta / "ecosystem.config.cjs").exists() and (pasta / "scripts" / "iniciar-sistema.ps1").exists():
            return pasta
    raise SystemExit(f"Não achei a pasta do sales-engine acima de {inicio}.")


VIGIA_SEG = 60


def processos_com_problema() -> list[str] | None:
    """Processos que caíram sem você mandar: em erro (o PM2 desistiu) ou fora do PM2 (ex.: PC reiniciou).
    'parado' é parada pedida por você na tela Sistema: não conta. None = não deu para perguntar à API."""
    try:
        with urllib.request.urlopen(f"{URL}/api/v1/sistema/processos", timeout=10) as r:
            dados = json.load(r)
    except (OSError, ValueError):
        return None
    if not dados.get("pm2_disponivel"):
        return None
    return [p["nome"] for p in dados.get("processos", []) if p.get("estado") in ("erro", "nao_iniciado")]


def api_no_ar() -> bool:
    """API respondendo E com banco: depois de reiniciar o PC o PM2 religa a API sozinho, mas o Postgres pode estar parado
    (por isso /ready, que consulta o banco, e não /health)."""
    try:
        with urllib.request.urlopen(f"{URL}/api/v1/ready", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


SPLASH = """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><style>
  html,body{margin:0;height:100%;background:#0b0b0c;color:#ededee;font:14px/1.5 "Segoe UI Variable","Segoe UI",system-ui,sans-serif}
  .c{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:18px;padding:24px;box-sizing:border-box}
  h1{margin:0;font-size:34px;font-weight:800;font-style:italic;text-transform:uppercase;letter-spacing:.04em}
  .status{display:flex;align-items:center;gap:10px;color:#8d8d95;border:1px solid #3a3a40;border-radius:999px;padding:6px 16px}
  .ponto{width:8px;height:8px;border-radius:50%;background:#4b8dff;animation:p 1s ease-in-out infinite alternate}
  .erro .ponto{background:#f0564a;animation:none}
  @keyframes p{from{opacity:.25}to{opacity:1}}
  pre{width:min(760px,100%);max-height:45vh;overflow:auto;background:#141416;border:1px solid #2b2b30;border-radius:14px;
      padding:12px 14px;margin:0;color:#a3a3ad;font:12px/1.45 "Cascadia Code",Consolas,monospace;white-space:pre-wrap}
  button{display:none;background:#ededee;color:#111;border:0;border-radius:10px;padding:8px 18px;font-weight:600;cursor:pointer}
  .erro button{display:inline-block}
</style></head><body><div class="c" id="c">
  <h1>Sales Engine</h1>
  <div class="status"><span class="ponto"></span><span id="st">iniciando…</span></div>
  <pre id="log"></pre>
  <button onclick="window.pywebview.api.tentar_de_novo()">tentar de novo</button>
</div><script>
  function log(t){const l=document.getElementById('log');l.textContent+=t+"\\n";l.scrollTop=l.scrollHeight}
  function st(t,erro){document.getElementById('st').textContent=t;document.getElementById('c').className=erro?'c erro':'c'}
</script></body></html>"""


class Inicializador:
    def __init__(self, raiz: Path) -> None:
        self._raiz = raiz
        self._janela: webview.Window | None = None
        self._rodando = False
        self._script = threading.Lock()  # nunca duas execuções do script ao mesmo tempo (abertura e vigia)

    # chamado pelo botão da tela de erro
    def tentar_de_novo(self) -> None:
        threading.Thread(target=self.iniciar, daemon=True).start()

    def _js(self, codigo: str) -> None:
        if self._janela is not None:
            self._janela.evaluate_js(codigo)

    def _log(self, texto: str) -> None:
        self._js(f"log({json.dumps(texto)})")

    def _status(self, texto: str, erro: bool = False) -> None:
        self._js(f"st({json.dumps(texto)}, {json.dumps(erro)})")

    def _disparar_script(self) -> subprocess.Popen:
        script = self._raiz / "scripts" / "iniciar-sistema.ps1"
        comando = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                   f"[Console]::OutputEncoding=[Text.Encoding]::UTF8; & '{script}' -NaoAbrirNavegador; exit $LASTEXITCODE"]
        # Saída vai para ARQUIVO, não pipe: o daemon do PM2 herda os handles e manteria um pipe aberto para sempre.
        with open(LOG_SCRIPT, "w", encoding="utf-8") as saida, sem_pasta_de_dlls_do_app():
            proc = subprocess.Popen(comando, cwd=self._raiz, stdout=saida, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
        registrar(f"script iniciado (pid {proc.pid})")
        return proc

    def _garantir_por_tras(self, motivo: str) -> None:
        """Roda o script sem mexer na tela (a interface já está aberta). Espera terminar para não empilhar execuções."""
        if not self._script.acquire(blocking=False):
            return
        try:
            registrar(f"garantindo que tudo está no ar ({motivo})")
            proc = self._disparar_script()
            proc.wait(timeout=300)
            registrar(f"script terminou com código {proc.returncode}")
        except Exception as exc:
            registrar(f"ERRO ao garantir: {exc!r}")
        finally:
            self._script.release()

    def vigiar(self) -> None:
        """Enquanto a janela está aberta: se algo caiu sem você mandar, sobe de novo."""
        while True:
            time.sleep(VIGIA_SEG)
            if self._rodando:
                continue  # a abertura ainda está cuidando disso
            if not api_no_ar():
                self._garantir_por_tras("API ou banco fora do ar")
                continue
            caidos = processos_com_problema()
            if caidos:
                self._garantir_por_tras("caíram: " + ", ".join(caidos))

    def iniciar(self) -> None:
        if self._rodando:
            return
        self._rodando = True
        try:
            if api_no_ar():
                registrar("API já estava no ar: abrindo a tela e conferindo os outros processos por trás")
                self._janela.load_url(URL)
                threading.Thread(target=self._garantir_por_tras, args=("abertura",), daemon=True).start()
                return
            self._status("subindo banco e serviços…")
            if not self._script.acquire(timeout=300):
                raise RuntimeError("outra execução do script não terminou")
            try:
                proc = self._disparar_script()
            finally:
                self._script.release()
            lidas = 0
            inicio = time.monotonic()
            while True:
                lidas = self._mostrar_linhas_novas(lidas)
                if api_no_ar():  # troca assim que a API responder (o script ainda espera alguns segundos no fim)
                    registrar(f"API no ar após {time.monotonic() - inicio:.0f}s")
                    self._janela.load_url(URL)
                    return
                if proc.poll() is not None:
                    break
                time.sleep(1)
            self._mostrar_linhas_novas(lidas)
            registrar(f"script terminou com código {proc.returncode} e a API não respondeu")
            self._status("não consegui subir o sistema — veja acima", erro=True)
        except Exception as exc:  # qualquer falha vira mensagem na tela, nunca janela travada
            registrar(f"ERRO: {exc!r}")
            self._log(f"ERRO: {exc}")
            self._status("erro ao iniciar", erro=True)
        finally:
            self._rodando = False

    def _mostrar_linhas_novas(self, ja_mostradas: int) -> int:
        try:
            # PowerShell 5.1 pode gravar o arquivo em UTF-16 quando redirecionado; o BOM diz qual é.
            bruto = LOG_SCRIPT.read_bytes()
            texto = bruto.decode("utf-16") if bruto[:2] in (b"\xff\xfe", b"\xfe\xff") else bruto.decode("utf-8", "replace")
        except OSError:
            return ja_mostradas
        linhas = [l.rstrip() for l in texto.splitlines() if l.strip()]
        for linha in linhas[ja_mostradas:]:
            self._log(linha)
        return len(linhas)


def main() -> None:
    raiz = raiz_do_projeto()
    registrar(f"abrindo (projeto em {raiz})")
    inicializador = Inicializador(raiz)
    janela = webview.create_window(TITULO, html=SPLASH, js_api=inicializador, width=1440, height=900,
                                   min_size=(900, 600), background_color="#0b0b0c")
    inicializador._janela = janela
    # Sessão persistente (localStorage: auto-atualizar, preferências de tela) fica na pasta do usuário.
    armazenamento = PASTA_WEBVIEW
    limpar_cache_de_paginas(armazenamento)
    threading.Thread(target=inicializador.vigiar, name="vigia", daemon=True).start()
    webview.start(inicializador.iniciar, private_mode=False, storage_path=str(armazenamento))


def limpar_cache_de_paginas(armazenamento: Path) -> None:
    """Apaga só o cache HTTP do WebView2 (páginas e scripts antigos), mantendo localStorage e cookies: depois de atualizar a
    interface, a janela nunca mostra a versão velha."""
    for pasta in ("Cache", "Code Cache"):
        shutil.rmtree(armazenamento / "EBWebView" / "Default" / pasta, ignore_errors=True)


if __name__ == "__main__":
    main()
