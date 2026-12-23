"""Extração do design de um site real (cores, fontes, cantos, seções) para a referência das prévias."""
from __future__ import annotations

from types import SimpleNamespace

from etapa7_whatsapp import referencias_web as rw

HTML = """<!doctype html><html><head><title>Exemplo Advocacia</title>
<meta name="theme-color" content="#0c3751">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Playfair+Display:wght@700&family=Inter">
<link rel="stylesheet" href="/css/site.css"><link rel="stylesheet" href="/vendor/bootstrap.min.css">
<style>:root{--marca:#c9a35b} body{color:#1b1e21;font-family:'Inter',sans-serif} .btn{border-radius:30px;background:#c9a35b}</style>
</head><body><h1>Advocacia de família</h1><h2>Áreas</h2><h3>Contato</h3></body></html>"""
CSS = "h1{font-family:'Playfair Display',serif;color:#0c3751}.a{color:#337ab7}.b{background:#0c3751;border-radius:30px}"


def _get(url):
    if url.endswith("bootstrap.min.css"):
        raise AssertionError("CSS de biblioteca não deve ser baixado")
    corpo = CSS if url.endswith(".css") else HTML
    return SimpleNamespace(status_code=200, text=corpo, content=corpo.encode(), url=url)


def test_extrai_paleta_fontes_cantos_e_secoes(monkeypatch):
    monkeypatch.setattr(rw, "_publico", lambda url: True)
    e = rw.extrair_estilo("https://exemplo.com/", get=_get)
    cores = [h for h, _ in e["cores"]]
    assert cores[0] == "#0c3751" and "#c9a35b" in cores and "#337ab7" not in cores  # bootstrap fora
    assert set(e["fontes"][:2]) == {"Playfair Display", "Inter"} and e["raios"][0] == "30px"
    assert e["secoes"] == ["h1: Advocacia de família", "h2: Áreas", "h3: Contato"]
    assert e["tema"] == "escuro" and e["topo"].startswith("título sem imagem")  # fundos #c9a35b/#0c3751; h1 sozinho
    bloco = rw.bloco_referencia({**e, "nome": "X"})
    assert "TEMA ESCURO" in bloco and "TOPO:" in bloco
    assert "#0c3751" in rw.bloco_referencia({**e, "nome": "X"})


def test_site_bloqueado_ou_rede_interna_e_pulado(monkeypatch):
    assert rw.extrair_estilo("http://127.0.0.1/") is None and rw.extrair_estilo("file:///c:/x") is None
    monkeypatch.setattr(rw, "_publico", lambda url: True)
    bloqueado = lambda url: SimpleNamespace(status_code=403, text="", content=b"", url=url)
    assert rw.extrair_estilo("https://exemplo.com/", get=bloqueado) is None


def test_achar_referencia_pula_candidato_que_nao_abre():
    estilos = {"https://b.com/": {"url": "https://b.com/", "titulo": "B", "cores": [], "fontes": [], "raios": [], "secoes": []}}
    ref = rw.achar_referencia("perfil", "Advocacia", [], buscar=lambda *a: [{"url": "https://a.com/", "nome": "A"}, {"url": "https://b.com/", "nome": "B"}],
                              extrair=estilos.get)
    assert ref["url"] == "https://b.com/" and ref["nome"] == "B"


def test_vermelho_fica_de_fora():
    assert rw.e_vermelho("#c20000") and rw.e_vermelho("#d3464e") and not rw.e_vermelho("#0f4664")
    assert not rw.e_vermelho("#b87333") and not rw.e_vermelho("#c9a35b")  # cobre e dourado não são vermelho
    vermelho = {"url": "https://a.com/", "titulo": "A", "cores": [("#ffffff", 80), ("#c20000", 40)], "fontes": ["X"], "raios": [], "secoes": []}
    azul = {"url": "https://b.com/", "titulo": "B", "cores": [("#ffffff", 80), ("#0f4664", 40), ("#d3464e", 10)], "fontes": ["X"],
            "raios": [], "secoes": []}
    ref = rw.achar_referencia("p", "Advocacia", [], buscar=lambda *a: [{"url": "https://a.com/"}, {"url": "https://b.com/"}],
                              extrair={"https://a.com/": vermelho, "https://b.com/": azul}.get)
    assert ref["url"] == "https://b.com/"  # marca vermelha pulada
    bloco = rw.bloco_referencia(ref)
    assert "#d3464e" not in bloco and "#0f4664" in bloco and "NADA de vermelho" in bloco  # detalhe vermelho sai da paleta


def test_navegador_entrega_html_renderizado_e_capturas_para_a_geracao(monkeypatch):
    monkeypatch.setattr(rw, "_publico", lambda url: True)
    css_get = lambda url: SimpleNamespace(status_code=200, text=CSS, content=CSS.encode(), url=url)
    monkeypatch.setattr(rw, "_baixar", lambda url, limite, get: CSS if url.endswith(".css") else None)  # só o CSS vem por download
    e = rw.extrair_estilo("https://exemplo.com/", render=lambda url: {"html": HTML, "capturas": [b"jpg1", b"jpg2"]})
    assert e["capturas"] == [b"jpg1", b"jpg2"] and e["cores"][0][0] == "#0c3751"
    bloco = rw.bloco_referencia({**e, "nome": "X"})
    assert "CAPTURAS DE TELA ANEXADAS" in bloco and "2 imagens" in bloco and "jpg1" not in bloco
    # navegador falhou: cai no download simples, sem capturas
    monkeypatch.setattr(rw, "_baixar", lambda url, limite, get: CSS if url.endswith(".css") else HTML)
    e = rw.extrair_estilo("https://exemplo.com/", render=lambda url: None)
    assert e["capturas"] == [] and "CAPTURAS" not in rw.bloco_referencia({**e, "nome": "X"})


def test_renderizar_recusa_rede_interna():
    assert rw.renderizar("http://127.0.0.1:8010/") is None and rw.renderizar("file:///c:/x") is None
