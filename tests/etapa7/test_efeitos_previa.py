"""Biblioteca de efeitos prontos das prévias: sorteio estável, coerência com o tema e contrato do código."""
from __future__ import annotations

import re

import pytest

from etapa7_whatsapp.efeitos_previa import EFEITOS, TIPOS, bloco_efeitos, escolher_efeitos


def test_sorteio_estavel_um_de_cada_tipo_e_varia_entre_previas():
    a = escolher_efeitos(10, "claro")
    assert a == escolher_efeitos(10, "claro")  # Refazer repete os mesmos efeitos
    assert [EFEITOS[i]["tipo"] for i in a] == ["fundo", "titulo", "cartoes", "extra", "extra"]
    assert len({tuple(escolher_efeitos(i, "claro")) for i in range(30)}) > 10


@pytest.mark.parametrize("tema", ["claro", "escuro"])
def test_fundo_combina_com_o_tema(tema):
    for i in range(40):
        fundo = escolher_efeitos(i, tema)[0]
        assert tema in EFEITOS[fundo]["temas"]


@pytest.mark.parametrize("eid", list(EFEITOS))
def test_contrato_de_cada_efeito(eid):
    e = EFEITOS[eid]
    assert e["tipo"] in TIPOS and e["temas"] and e["uso"] and e["html"] and e["css"]
    assert all(c.startswith("m-") for c in re.findall(r"\.(m-[\w-]+)", e["css"]))  # prefixo próprio
    assert not re.search(r"<script|import\(|fetch\(|XMLHttpRequest|\.src\s*=", e["js"])  # sem bibliotecas nem rede
    if any(k in e["css"] for k in ("animation:", "animation-")):
        assert "prefers-reduced-motion" in e["css"] or "pausa" in e["css"]
    if e["origem"] != "próprio":
        assert "MIT" in e["css"] and "Adaptado de" in e["css"]  # aviso de licença viaja com o código


def test_bloco_do_prompt_leva_codigo_e_variaveis():
    b = bloco_efeitos(["aurora", "palavras_rotativas"])
    assert "--m-acento" in b and ".m-aurora" in b and "m-rotativa" in b and "Adaptado de Aurora" in b
