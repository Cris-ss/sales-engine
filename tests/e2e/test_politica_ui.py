"""Aba Política (WhatsApp): erro de salvar não some sozinho e o rascunho sobrevive à troca de aba. Banco de teste."""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

ABA_POLITICA = "Política comercial e demandas"


def _abrir(pagina, base):
    pagina.goto(f"{base}/whatsapp")
    pagina.get_by_role("tab", name=ABA_POLITICA).click()
    return pagina.locator("textarea.wa-json-edit")


def _editar(caixa, **limites):
    cfg = json.loads(caixa.input_value())
    cfg["limites"].update(limites)
    caixa.fill(json.dumps(cfg, indent=2))


def test_erro_de_validacao_fica_visivel_ate_fechar(servidor, pagina, db):
    caixa = _abrir(pagina, servidor)
    _editar(caixa, hora_inicio="20:00", hora_fim="08:00")  # início depois do fim: o servidor recusa
    pagina.get_by_role("button", name="Salvar como nova versão").click()
    erro = pagina.get_by_role("alert").filter(has_text="Não foi possível salvar")
    expect(erro).to_be_visible()
    pagina.wait_for_timeout(7500)  # bem mais que os 6 s antigos do aviso temporário
    expect(erro).to_be_visible()
    pagina.get_by_role("button", name="Fechar aviso de erro").click()
    expect(erro).to_have_count(0)


def test_rascunho_sobrevive_a_troca_de_aba_e_ao_reload_e_pode_ser_descartado(servidor, pagina, db):
    caixa = _abrir(pagina, servidor)
    _editar(caixa, hora_inicio="00:00", hora_fim="23:59", dias_semana=[0, 1, 2, 3, 4, 5, 6])
    pagina.get_by_role("tab", name="Conexão").click()
    expect(pagina.get_by_role("tab", name=f"{ABA_POLITICA} ●")).to_be_visible()  # marca de rascunho pendente
    pagina.get_by_role("tab", name=f"{ABA_POLITICA} ●").click()
    voltou = json.loads(pagina.locator("textarea.wa-json-edit").input_value())
    assert voltou["limites"]["hora_inicio"] == "00:00" and voltou["limites"]["dias_semana"] == [0, 1, 2, 3, 4, 5, 6]
    expect(pagina.get_by_text("alterações não salvas")).to_be_visible()
    pagina.reload()
    pagina.get_by_role("tab", name=f"{ABA_POLITICA} ●").click()
    assert json.loads(pagina.locator("textarea.wa-json-edit").input_value())["limites"]["hora_fim"] == "23:59"
    pagina.get_by_role("button", name="Descartar rascunho").click()
    assert json.loads(pagina.locator("textarea.wa-json-edit").input_value())["limites"]["hora_inicio"] == "09:00"


def test_salvar_com_sucesso_mostra_a_nova_versao_e_limpa_rascunho_e_erro(servidor, pagina, db):
    caixa = _abrir(pagina, servidor)
    _editar(caixa, hora_inicio="20:00", hora_fim="08:00")
    pagina.get_by_role("button", name="Salvar como nova versão").click()
    expect(pagina.get_by_role("alert").filter(has_text="Não foi possível salvar")).to_be_visible()
    _editar(caixa, hora_inicio="00:00", hora_fim="23:59")  # corrige (o erro anterior continua até salvar com sucesso)
    expect(pagina.get_by_role("alert").filter(has_text="Não foi possível salvar")).to_be_visible()
    pagina.get_by_role("button", name="Salvar como nova versão").click()
    expect(pagina.get_by_text("Nova versão publicada:")).to_be_visible()
    expect(pagina.get_by_role("alert").filter(has_text="Não foi possível salvar")).to_have_count(0)
    expect(pagina.get_by_text("alterações não salvas")).to_have_count(0)
    expect(pagina.get_by_role("tab", name=ABA_POLITICA, exact=True)).to_be_visible()  # sem a marca ●
