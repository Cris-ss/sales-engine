"""Modo copiloto na tela: cartão de resposta sugerida com Copiar / Abrir no WhatsApp / Enviei / Enviei outra versão / Descartar."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect
from sqlalchemy import select

from api.persistence.whatsapp_models import WhatsappConversa
from etapa7_whatsapp import servico

pytestmark = pytest.mark.e2e
FONE = "41991234567"


def _semear(fab, db, texto="Olá! Aqui é a equipe WebExemplo. Vocês já têm site?"):
    e = fab.empresa("Alfa Contabil", tel1=FONE)
    db.commit()
    _, conversa, _ = servico.autorizar_lead(db, e.id, FONE, "teste")
    servico.nova_sugestao(db, conversa, texto, acao="perguntar", primeiro_contato=True, pergunta=True)
    db.commit()
    return conversa.id


def test_barra_mostra_modo_copiloto_e_contador_de_primeiros_contatos(servidor, pagina, fab, db):
    _semear(fab, db)
    pagina.goto(f"{servidor}/whatsapp")
    expect(pagina.get_by_text("COPILOTO (a IA sugere; você envia; nada é enviado pelo sistema)")).to_be_visible()
    expect(pagina.get_by_text("Primeiros contatos que você enviou hoje:")).to_be_visible()
    expect(pagina.get_by_role("button", name="Aguardando meu envio (1)")).to_be_visible()


def test_cartao_de_sugestao_com_link_wa_me_e_confirmar_enviei(servidor, pagina, fab, db):
    cid = _semear(fab, db)
    pagina.goto(f"{servidor}/whatsapp?conversa={cid}")
    cartao = pagina.get_by_role("group", name="Resposta sugerida")
    expect(cartao).to_contain_text("Resposta sugerida — aguardando envio manual")
    expect(cartao).to_contain_text("Olá! Aqui é a equipe WebExemplo. Vocês já têm site?")
    href = cartao.get_by_role("link", name="Abrir no WhatsApp").get_attribute("href")
    assert href.startswith("https://wa.me/5541991234567?text=") and "WebExemplo" in href
    expect(cartao.get_by_role("button", name="Copiar")).to_be_visible()
    # sem envio manual pelo sistema: só o registro de algo que você enviou por conta própria
    expect(pagina.get_by_role("button", name="Registrar mensagem enviada")).to_be_visible()
    expect(pagina.get_by_role("button", name="Enviar", exact=True)).to_have_count(0)
    cartao.get_by_role("button", name="Enviei (texto exato)").click()
    expect(pagina.get_by_role("group", name="Resposta sugerida")).to_have_count(0)
    expect(pagina.get_by_text("enviada por você")).to_be_visible()
    db.expire_all()
    assert db.get(WhatsappConversa, cid).estado_comercial["perguntas_descoberta"] == 1


def test_enviei_outra_versao_e_descartar(servidor, pagina, fab, db):
    cid = _semear(fab, db)
    pagina.goto(f"{servidor}/whatsapp?conversa={cid}")
    cartao = pagina.get_by_role("group", name="Resposta sugerida")
    cartao.get_by_role("button", name="Enviei outra versão").click()
    cartao.get_by_label("Texto que você enviou").fill("Oi! Sou da WebExemplo, vocês têm site?")
    cartao.get_by_role("button", name="Confirmar a versão que enviei").click()
    expect(pagina.get_by_role("group", name="Resposta sugerida")).to_have_count(0)
    expect(pagina.get_by_text("Oi! Sou da WebExemplo, vocês têm site?", exact=True)).to_be_visible()
    # nova sugestão -> descartar
    from api.persistence.whatsapp_models import WhatsappConversa as C
    conversa = db.get(C, cid)
    servico.nova_sugestao(db, conversa, "Outra sugestão", acao="responder")
    db.commit()
    pagina.reload()
    pagina.get_by_role("group", name="Resposta sugerida").get_by_role("button", name="Descartar").click()
    expect(pagina.get_by_role("group", name="Resposta sugerida")).to_have_count(0)


def test_aceite_aguardando_voce_aparece_no_selo_da_aba_no_titulo_e_some_ao_marcar_tratado(servidor, pagina, fab, db):
    from api.persistence.whatsapp_models import AceiteComercial, PropostaComercial

    cid = _semear(fab, db)
    prop = PropostaComercial(conversa_id=cid, politica_versao=1, pacote="site", itens=[], setup_centavos=300_000, status="aceita")
    db.add(prop)
    db.flush()
    db.add(AceiteComercial(proposta_id=prop.id))
    db.commit()
    pagina.goto(f"{servidor}/")  # em QUALQUER tela, sem abrir a aba WhatsApp
    expect(pagina.get_by_role("link", name=re.compile(r"^WhatsApp\s*1$"))).to_be_visible()  # selo vermelho na aba de navegação
    expect(pagina).to_have_title("(1) Sales Engine")
    pagina.get_by_role("link", name=re.compile(r"^WhatsApp\s*1$")).click()
    expect(pagina.get_by_text("1 aceite aguardando você")).to_be_visible()
    pagina.get_by_text("1 aceite aguardando você").click()
    pagina.get_by_role("button", name="Alfa Contabil").first.click()
    expect(pagina.get_by_text("O cliente aceitou a proposta.")).to_be_visible()
    pagina.get_by_role("button", name="Marcar como tratado").click()
    expect(pagina.get_by_text("O cliente aceitou a proposta.")).to_have_count(0)
    expect(pagina).to_have_title("Sales Engine")


def test_formulario_do_atalho_tem_contexto_opcional_e_o_lead_permite_editar_depois(servidor, pagina, fab, db):
    from db.models import Empresa

    db.commit()  # nichos do fab visíveis
    pagina.goto(f"{servidor}/whatsapp")
    pagina.get_by_role("button", name="+ Autorizar novo número").click()
    pagina.get_by_label("Telefone (DDI+DDD+número)").fill("5541977776666")
    pagina.get_by_label("Nome da empresa").fill("Padaria Nova")
    pagina.get_by_label("Nicho").select_option(label="Escritórios de Contabilidade")
    campo = pagina.get_by_label("Contexto adicional (opcional)")
    expect(campo).to_be_visible()
    campo.fill("Site estoura no celular; rodapé ainda diz 2021.")
    pagina.get_by_label("Autorizo este número").check()
    pagina.get_by_role("button", name="Criar empresa e autorizar").click()
    expect(pagina.get_by_text("Empresa criada (origem: manual) e número autorizado.")).to_be_visible()
    db.expire_all()
    e = db.execute(select(Empresa).where(Empresa.nome_fantasia == "Padaria Nova")).scalar_one()
    assert e.contexto_manual == "Site estoura no celular; rodapé ainda diz 2021."
    # edição depois, na tela de detalhe do lead
    pagina.goto(f"{servidor}/?lead={e.id}")
    area = pagina.get_by_label("Contexto para a IA (opcional)")
    expect(area).to_have_value("Site estoura no celular; rodapé ainda diz 2021.")
    area.fill("Atualizado: telefone não é clicável.")
    pagina.get_by_role("button", name="Salvar contexto").click()
    expect(pagina.get_by_text("Contexto salvo.")).to_be_visible()
    db.expire_all()
    assert db.get(Empresa, e.id).contexto_manual == "Atualizado: telefone não é clicável."


def test_resposta_em_baloes_vira_um_cartao_por_balao_em_ordem(servidor, pagina, fab, db):
    cid = _semear(fab, db, "Oi, boa tarde! Tudo certo?\n\nSou da equipe WebExemplo.\n\nVocês atendem quais especialidades?")
    pagina.goto(f"{servidor}/whatsapp?conversa={cid}")
    cartoes = pagina.get_by_role("group", name="Resposta sugerida")
    expect(cartoes).to_have_count(3)
    for k, texto in enumerate(("Oi, boa tarde! Tudo certo?", "Sou da equipe WebExemplo.", "Vocês atendem quais especialidades?")):
        expect(cartoes.nth(k)).to_contain_text(f"balão {k + 1} de 3")
        expect(cartoes.nth(k)).to_contain_text(texto)
    href = cartoes.nth(1).get_by_role("link", name="Abrir no WhatsApp").get_attribute("href")
    assert "WebExemplo" in href and "boa%20tarde" not in href  # cada link leva só o próprio balão
    pagina.screenshot(path="test-results/copiloto-baloes.png", full_page=True)
