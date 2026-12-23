"""Queda do banco não pode encher o log: uma linha ao cair, lembrete espaçado, uma linha ao voltar."""

import io

from sqlalchemy.exc import OperationalError

from etapa7_whatsapp.quedas import AvisoDeQueda


def _erro():
    return OperationalError("SELECT 1", {}, Exception("server closed the connection unexpectedly\n\tThis probably means..."))


def test_queda_longa_vira_poucas_linhas_e_avisa_quando_volta():
    t = [0.0]
    saida = io.StringIO()
    q = AvisoDeQueda("worker", lembrete_seg=300, relogio=lambda: t[0], saida=saida)

    q.funcionou()  # sem queda: não escreve nada
    for _ in range(600):  # 1 hora caído, uma tentativa a cada 6 s
        q.falhou(_erro())
        t[0] += 6
    q.funcionou()

    linhas = saida.getvalue().strip().splitlines()
    assert linhas[0].startswith("[worker] conexão com o banco caiu") and "server closed the connection" in linhas[0]
    assert "This probably means" not in saida.getvalue()          # só a primeira linha do erro, sem traceback
    assert sum("ainda fora" in l for l in linhas) == 11           # um lembrete a cada 5 min (antes: 600 linhas)
    assert "voltou depois de 3600 s (600 tentativas)" in linhas[-1]
    assert len(linhas) == 13

    q.falhou(_erro())  # queda nova depois de voltar: avisa de novo
    assert saida.getvalue().strip().splitlines()[-1].startswith("[worker] conexão com o banco caiu")
