"""Checagens objetivas que valem para qualquer conversa: emoji, link, markdown, balão longo, repetição e saudação repetida."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿\U0001F000-\U0001F2FF]")
_MARKDOWN = re.compile(r"\*\*|__|^\s*[-*•]\s|^\s*#|^\s*\d+[.)]\s", re.M)
_LINK = re.compile(r"https?://|www\.", re.I)
_SAUDACAO = re.compile(r"^\s*(oi|ol[aá]|bom dia|boa tarde|boa noite)\b", re.I)
_NAO_TEM_SITE = re.compile(r"(voc[eê]s|o escrit[oó]rio) n[aã]o (tem|t[eê]m|possui|possuem) (um |nenhum )?site", re.I)
MAX_CARACTERES_BALAO = 420


def _norm(t: str) -> str:
    t = "".join(c for c in unicodedata.normalize("NFKD", t.lower()) if not unicodedata.combining(c))
    return re.sub(r"\W+", " ", t).strip()


def turnos_da_ia(historico: list[tuple[str, str]]) -> list[list[str]]:
    """Agrupa os balões da IA por resposta (balões seguidos sem fala do cliente no meio)."""
    turnos, atual = [], []
    for quem, texto in historico:
        if quem == "ia":
            atual.append(texto)
        elif atual:
            turnos.append(atual)
            atual = []
    if atual:
        turnos.append(atual)
    return turnos


def problemas_de_higiene(historico: list[tuple[str, str]], links_permitidos: tuple[str, ...] = ()) -> list[str]:
    erros = []
    ia = [t for quem, t in historico if quem == "ia"]
    for b in ia:
        if _EMOJI.search(b):
            erros.append(f"emoji: {b!r}")
        if _MARKDOWN.search(b):
            erros.append(f"formatação de markdown/lista: {b!r}")
        if _LINK.search(b) and not any(l in b for l in links_permitidos):
            erros.append(f"link escrito pela IA: {b!r}")
        if len(b) > MAX_CARACTERES_BALAO:
            erros.append(f"balão longo demais ({len(b)} caracteres): {b[:80]!r}...")
        if _NAO_TEM_SITE.search(b):
            erros.append(f"afirmou que o lead não tem site (o certo é 'não encontrei'): {b!r}")
    for i, b in enumerate(ia):
        for anterior in ia[:i]:
            if len(_norm(b)) > 25 and SequenceMatcher(None, _norm(b), _norm(anterior)).ratio() > 0.88:
                erros.append(f"balão repetido: {b!r} ~ {anterior!r}")
                break
    for turno in turnos_da_ia(historico)[2:]:  # do 3º turno em diante, nada de "Oi, bom dia" de novo
        if _SAUDACAO.search(turno[0]):
            erros.append(f"cumprimentou de novo no meio da conversa: {turno[0]!r}")
    return erros
