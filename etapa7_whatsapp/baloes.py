"""Divide a resposta da IA em balões de WhatsApp (o roteiro separa cada balão com uma linha em branco). Puro, sem banco."""

from __future__ import annotations

import re

MAX_BALOES = 7  # o roteiro pede 1 a 4; folga para os 3 balões fixos do Pix depois do aceite
_LINHA_EM_BRANCO = re.compile(r"\n\s*\n")


def dividir_em_baloes(texto: str | None) -> list[str]:
    """Um balão por bloco separado por linha em branco; no máximo MAX_BALOES (o excedente vai junto no último)."""
    partes = [p.strip() for p in _LINHA_EM_BRANCO.split(texto or "") if p.strip()]
    if len(partes) > MAX_BALOES:
        partes = partes[: MAX_BALOES - 1] + ["\n\n".join(partes[MAX_BALOES - 1:])]
    return partes or [(texto or "").strip()]
