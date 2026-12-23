"""Validações que evitam erros de conversa: reapresentação, pressão, hesitação e desconto."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from etapa7_whatsapp import worker
from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao
from etapa7_whatsapp.politica import DEFAULT_CONFIG


def _valida(d: dict, **sinais):
    return validar_decisao(Decisao(**d), DEFAULT_CONFIG, True, False, preco_liberado=True, sem_saudacao=True, **sinais)


def test_nao_se_reapresenta_em_loop():
    with pytest.raises(DecisaoInvalida, match="ja_se_apresentou"):
        _valida({"acao": "perguntar", "texto": "Sou da equipe WebExemplo.\n\nProcurei vocês no Google e não encontrei um site próprio."},
                ja_apresentou=True)
    _valida({"acao": "perguntar", "texto": "É sobre o site do escritório.\n\nGostaria de ver uma prévia?"}, ja_apresentou=True)


def test_sim_a_previa_vira_pedido_de_previa():
    with pytest.raises(DecisaoInvalida, match="cliente_aceitou_a_previa"):
        _valida({"acao": "perguntar", "texto": "Que bom!\n\nGostaria de uma prévia do site?"}, cliente_aceitou_previa=True)
    _valida({"acao": "responder", "texto": "Combinado, vou preparar e te mando por aqui.", "pedido_previa": "advocacia em Goiânia"},
            cliente_aceitou_previa=True)


def test_agora_nao_depois_da_previa_nao_encerra():
    with pytest.raises(DecisaoInvalida, match="hesitacao_nao_e_recusa"):
        _valida({"acao": "encerrar", "motivo_encerramento": "sem_interesse", "texto": "Tudo bem, fico à disposição."},
                cliente_hesitou=True)


def test_sem_pressao_depois_do_preco():
    for pressao in ("Quer que eu já deixe encaminhado pra colocar no ar?", "Quer seguir com esse?"):
        with pytest.raises(DecisaoInvalida, match="pressao_depois_do_preco"):
            _valida({"acao": "responder", "texto": f"É esse o valor do site.\n\n{pressao}"}, depois_do_preco=True)
    _valida({"acao": "responder", "texto": "É esse o valor do site.\n\nO que achou?"}, depois_do_preco=True)


def test_desconto_nao_e_recusado_de_cara():
    with pytest.raises(DecisaoInvalida, match="nao_recuse_desconto"):
        _valida({"acao": "responder", "texto": "No Pix o valor é o mesmo, sem desconto extra."}, cliente_pediu_desconto=True)


@pytest.mark.parametrize("cliente,ultima_nossa,aceitou", [
    ("Sim", "Gostaria de uma prévia do site de vocês, sem compromisso?", True),
    ("Podemos ver", "Faz sentido eu preparar uma prévia do site de vocês?", True),
    ("Sim.. em que posso ajudar ?", "Posso preparar uma prévia do site?", False),  # é resposta de identidade, não aceite
    ("Sim", "Sou da equipe WebExemplo, a gente cria sites.", False),  # não houve oferta de prévia
])
def test_sinal_de_aceite_da_previa(monkeypatch, cliente, ultima_nossa, aceitou):
    class Sessao:
        def execute(self, *_a, **_k):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: ["Oi, boa tarde! É do escritório?", ultima_nossa]))
    conversa = SimpleNamespace(id=1)
    sinais = worker._sinais_da_conversa(Sessao(), conversa, [SimpleNamespace(texto=cliente)], {}, False)
    assert sinais["cliente_aceitou_previa"] is aceitou


def test_sinais_de_hesitacao_e_desconto():
    class Sessao:
        def execute(self, *_a, **_k):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: ["O site fica R$ 1.178.", "O que achou?"]))
    s = worker._sinais_da_conversa(Sessao(), SimpleNamespace(id=1), [SimpleNamespace(texto="Agora não, mas ficou muito bom!")],
                                   {"previa": "enviada"}, True)
    assert s["cliente_hesitou"] and s["depois_do_preco"]
    s = worker._sinais_da_conversa(Sessao(), SimpleNamespace(id=1), [SimpleNamespace(texto="Não tenho interesse, obrigado")],
                                   {"previa": "enviada"}, True)
    assert not s["cliente_hesitou"]  # recusa firme continua podendo encerrar
    s = worker._sinais_da_conversa(Sessao(), SimpleNamespace(id=1),
                                   [SimpleNamespace(texto="Vocês conseguem fazer alguma condição especial à vista?")], {}, True)
    assert s["cliente_pediu_desconto"]
