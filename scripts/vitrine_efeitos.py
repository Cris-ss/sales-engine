"""Gera previas-exemplo/biblioteca-efeitos/index.html: todos os efeitos da biblioteca funcionando, para conferir.

Uso: python scripts/vitrine_efeitos.py
"""
from __future__ import annotations

import html
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from etapa7_whatsapp.efeitos_previa import EFEITOS  # noqa: E402

FOTO = "https://images.unsplash.com/photo-1589829545856-d10d557cf95f?w=900&q=70&auto=format"


def demo(eid: str, e: dict) -> str:
    tipo, tema = e["tipo"], ("escuro" if e["temas"] == ("escuro",) else "claro")
    if tipo == "fundo":
        corpo = (f'<div class="palco">{e["html"]}<div class="sobre"><p class="rot">Advocacia em Goiânia</p>'
                 '<h3>Seu direito, com atendimento próximo.</h3><a class="btn" href="#">Fale no WhatsApp</a></div></div>')
    elif tipo == "titulo":
        corpo = f'<div class="palco"><div class="sobre"><h3 class="grande">Direito de família {e["html"]}</h3></div></div>'
    elif tipo == "cartoes":
        cls = {"cartao_magico": "m-magico", "cartao_cantoneiras": "m-cantos", "cartao_inclinado": "m-tilt"}[eid]
        corpo = '<div class="cartoes">' + "".join(
            f'<article class="cartao {cls}"><h4>{t}</h4><p>Orientação clara e acompanhamento em cada etapa.</p></article>'
            for t in ("Divórcio", "Guarda", "Aposentadoria")) + "</div>"
    elif eid in ("borda_brilho", "feixe_borda"):
        corpo = f'<div class="cartao destaque">{e["html"]}<h4>Fale com um advogado hoje</h4><p>Primeira conversa sem compromisso.</p></div>'
    elif eid == "borda_viva":
        corpo = ('<div class="m-borda-viva"><div class="m-borda-viva-conteudo cartao"><h4>Fale com um advogado hoje</h4>'
                 '<p>Primeira conversa sem compromisso.</p></div></div>')
    elif eid == "revelar_imagem":
        corpo = f'<div class="m-revela" style="height:300px;max-width:520px"><img src="{FOTO}" alt="Biblioteca"></div>'
    elif eid == "linha_tempo":
        corpo = ('<ol class="m-linha"><i class="m-linha-progresso" aria-hidden="true"></i>' + "".join(
            f'<li class="m-linha-item"><h4>{t}</h4><p>Explicação curta do passo.</p></li>'
            for t in ("Conversa inicial", "Análise do caso", "Orientação", "Acompanhamento")) + "</ol>")
    else:
        corpo = f'<div class="palco baixo"><div class="sobre">{e["html"]}</div></div>'
    return (f'<section class="demo {tema}" id="{eid}"><header><b>{html.escape(e["nome"])}</b> <code>{eid}</code>'
            f' <span>{e["tipo"]} · {", ".join(e["temas"])} · {html.escape(e["origem"])}</span></header><div class="area">{corpo}</div></section>')


def main() -> None:
    css = "".join(e["css"] for e in EFEITOS.values())
    js = "".join(e["js"] for e in EFEITOS.values())
    pagina = f"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Biblioteca de efeitos das prévias</title>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;800&display=swap" rel="stylesheet">
<script>document.documentElement.classList.add('js')</script>
<style>
:root{{--m-primaria:#0f4664;--m-acento:#d3464e;--m-fundo:#ffffff;--m-texto:#14202b}}
*{{box-sizing:border-box}}body{{margin:0;font-family:Inter,sans-serif;background:#f4f5f7;color:#14202b}}
h1{{margin:0;padding:32px 24px 8px;font-size:28px}}.intro{{padding:0 24px 24px;color:#5b6470;max-width:900px}}
.demo{{margin:0 24px 28px;border-radius:18px;overflow:hidden;border:1px solid #dfe3e8}}
.demo header{{padding:12px 16px;background:#fff;color:#14202b;border-bottom:1px solid #e5e8ec;font-size:14px;display:flex;gap:10px;flex-wrap:wrap;align-items:center}}
.demo header span{{color:#6b7480;font-size:12px}}.demo code{{background:#eef1f4;padding:2px 6px;border-radius:6px}}
.demo.claro{{background:#fff;--m-fundo:#ffffff;--m-texto:#14202b}}
.demo.escuro{{background:#0b1220;color:#eef2f6;--m-fundo:#111a2c;--m-texto:#e8edf3;--m-primaria:#3b82f6;--m-acento:#c9a35b}}
.area{{padding:28px}}.area:has(>.palco){{padding:0}}
.palco{{position:relative;overflow:hidden;min-height:320px;display:grid;place-items:center;padding:0!important}}
.palco.baixo{{min-height:140px}}.sobre{{position:relative;z-index:1;text-align:center;padding:24px;width:100%}}
.sobre h3{{font-size:34px;margin:8px 0 18px}}.sobre h3.grande{{font-size:44px}}.rot{{text-transform:uppercase;letter-spacing:.12em;font-size:12px;margin:0}}
.btn{{display:inline-block;padding:14px 22px;border-radius:999px;background:#22C55E;color:#fff;font-weight:600;text-decoration:none}}
.cartoes{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:18px}}
.cartao{{padding:26px;border-radius:16px;background:var(--m-fundo);border:1px solid color-mix(in srgb,var(--m-texto) 12%,transparent)}}
.cartao h4{{margin:0 0 8px;font-size:20px}}.cartao p{{margin:0;opacity:.75}}
.destaque{{position:relative;max-width:520px}}.m-borda-viva{{max-width:520px}}
{css}
</style></head><body>
<h1>Biblioteca de efeitos das prévias</h1>
<p class="intro">Cada bloco é um efeito pronto que o gerador encaixa nas prévias (1 fundo, 1 de título, 1 de cartões e 2 extras por prévia).
Passe o mouse nos cartões e botões. Cores aqui são de exemplo: na prévia elas vêm da paleta do cliente.</p>
{''.join(demo(k, e) for k, e in EFEITOS.items())}
<script>{js}</script>
</body></html>"""
    destino = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "previas-exemplo", "biblioteca-efeitos")
    os.makedirs(destino, exist_ok=True)
    with open(os.path.join(destino, "index.html"), "w", encoding="utf-8") as f:
        f.write(pagina)
    print("ok", len(EFEITOS), "efeitos ->", destino)


if __name__ == "__main__":
    main()
