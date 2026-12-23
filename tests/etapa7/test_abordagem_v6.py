"""Abordagem wa-v6: 1ª mensagem só confirma o contato, saudação pela hora local, balões curtos sem emoji."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from etapa7_whatsapp.horario import saudacao
from etapa7_whatsapp.llm import montar_mensagens
from etapa7_whatsapp.politica import DEFAULT_CONFIG


@pytest.mark.parametrize("hora_utc, esperado", [
    (11, "bom dia"),    # 08h em São Paulo
    (14, "bom dia"),    # 11h
    (15, "boa tarde"),  # 12h
    (20, "boa tarde"),  # 17h
    (21, "boa noite"),  # 18h
    (6, "boa noite"),   # 03h
])
def test_saudacao_pela_hora_local(hora_utc, esperado):
    assert saudacao(datetime(2026, 10, 30, hora_utc, 0, tzinfo=timezone.utc), "America/Sao_Paulo") == esperado


def test_primeira_mensagem_so_confirma_o_contato():
    msgs = montar_mensagens(DEFAULT_CONFIG, {"nome": "Clínica Exemplo"}, {"saudacao_do_momento": "boa tarde"}, None, None, [], [], True)
    sistema, tarefa = msgs[0]["content"], msgs[1]["content"]
    assert "Sem preço e sem oferta" in sistema
    assert "confirmação de que falou com a empresa certa" in tarefa and "boa tarde" in tarefa  # a saudação chega no contexto


def test_regras_de_balao_e_honestidade_sobre_ser_ia():
    sistema = montar_mensagens(DEFAULT_CONFIG, {}, {}, None, None, [], ["oi"], False)[0]["content"]
    assert "balões curtos" in sistema and "Sem emoji" in sistema
    assert "confirme com honestidade" in sistema  # pode ter nome, mas não nega ser IA
