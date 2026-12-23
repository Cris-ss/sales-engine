"""Telas novas: fila de abordagem, "Atender com IA" para quem te procurou e áudio transcrito no histórico."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from api.persistence.whatsapp_models import WhatsappConversa, WhatsappEventoEntrada, WhatsappMensagem
from db.models import LeadScore
from etapa7_whatsapp import servico

pytestmark = pytest.mark.e2e


def _lead(fab, db, nome, tel, score):
    e = fab.empresa(nome, tel1=tel, validacao=False)
    e.fonte = "csv"
    db.add(LeadScore(empresa_id=e.id, score=score, modelo_usado="csv", prompt_versao="csv-v1"))
    db.commit()
    return e


def _abrir_aba(pagina, servidor, aba, sufixo=""):
    pagina.goto(f"{servidor}/whatsapp{sufixo}")
    pagina.get_by_role("tab", name=aba).click()


def test_fila_marca_os_melhores_agenda_e_cancela(servidor, pagina, fab, db):
    _lead(fab, db, "Clínica Alta", "41991110001", 95)
    _lead(fab, db, "Clínica Média", "41991110002", 70)
    _lead(fab, db, "Clínica Baixa", "41991110003", 30)
    _lead(fab, db, "Clínica Fixo", "4133334444", 99)  # telefone fixo: fica fora da fila
    _abrir_aba(pagina, servidor, "Fila de abordagem")

    expect(pagina.get_by_text("Leads ainda não abordados (3)")).to_be_visible()
    linhas = pagina.locator("table").last.locator("tbody tr")
    expect(linhas.first).to_contain_text("Clínica Alta")  # maior score primeiro
    expect(pagina.get_by_text("Clínica Fixo")).to_have_count(0)

    agendar = pagina.get_by_role("button", name=re.compile(r"^Agendar abordagem"))
    expect(agendar).to_be_disabled()  # nada marcado
    pagina.get_by_role("button", name="Marcar os 10 melhores").click()
    expect(agendar).to_have_text("Agendar abordagem de 3 lead(s)")
    expect(agendar).to_be_disabled()  # falta a confirmação
    pagina.get_by_label(re.compile("Autorizo estes 3 números")).check()
    agendar.click()

    expect(pagina.get_by_text("3 abordagem(ns) agendada(s).")).to_be_visible()
    expect(pagina.get_by_text("Agendados (3)")).to_be_visible()
    expect(pagina.get_by_text("Leads ainda não abordados (0)")).to_be_visible()

    pagina.get_by_role("button", name="Cancelar").first.click()
    expect(pagina.get_by_text("Agendados (2)")).to_be_visible()


def _quem_chamou(db, texto="Oi, vi o anúncio. Quanto custa um site?"):
    conta = servico.obter_conta(db)
    db.execute(pg_insert(WhatsappEventoEntrada).values(
        conta_id=conta.id, tipo="mensagem", provider_msg_id="ENT1", from_me=False, jid="5541988887777@s.whatsapp.net",
        tipo_msg="texto", texto=texto, origem="tempo_real", push_name="Dra. Ana"))
    db.commit()
    servico.ingerir_eventos(db)
    db.commit()
    return db.execute(select(WhatsappConversa).where(WhatsappConversa.controle == "fora_escopo")).scalar_one()


def test_atender_com_ia_aprova_quem_te_procurou(servidor, pagina, fab, db):
    conversa = _quem_chamou(db)
    pagina.goto(f"{servidor}/whatsapp?conversa={conversa.id}")
    painel = pagina.get_by_role("group", name="Atender com IA")
    expect(painel).to_contain_text("Nada vai para a IA antes deste clique")
    botao = painel.get_by_role("button", name="Atender com IA")
    expect(botao).to_be_disabled()  # falta nicho e confirmação
    painel.get_by_label("Nicho").select_option(label=fab.nicho_c.nome)
    painel.get_by_label("A IA passa a atender este número.").check()
    botao.click()
    expect(pagina.get_by_text("Contato aprovado: a IA vai responder ao que a pessoa escreveu.")).to_be_visible()
    expect(pagina.get_by_role("group", name="Atender com IA")).to_have_count(0)
    db.expire_all()
    c = db.get(WhatsappConversa, conversa.id)
    assert c.controle == "automatizada" and c.estado_comercial["origem"] == "entrada"


def test_audio_transcrito_aparece_marcado_no_historico(servidor, pagina, fab, db):
    e = fab.empresa("Clínica Áudio", tel1="41991110009", validacao=False)
    db.commit()
    _, conversa, _ = servico.autorizar_lead(db, e.id, "41991110009", "teste")
    db.add(WhatsappMensagem(conta_id=conversa.conta_id, conversa_id=conversa.id, contato_id=conversa.contato_id, direcao="entrada",
                            autoria="cliente", tipo="audio", texto="A gente faz implante e clínico geral",
                            estado_transporte="entregue", origem="tempo_real"))
    db.add(WhatsappMensagem(conta_id=conversa.conta_id, conversa_id=conversa.id, contato_id=conversa.contato_id, direcao="entrada",
                            autoria="cliente", tipo="audio", texto=None, estado_transporte="entregue", origem="tempo_real"))
    db.commit()
    pagina.goto(f"{servidor}/whatsapp?conversa={conversa.id}")
    expect(pagina.get_by_text("🎤 áudio transcrito")).to_have_count(1)
    expect(pagina.get_by_text("A gente faz implante e clínico geral")).to_be_visible()
    expect(pagina.get_by_text("[audio]")).to_be_visible()  # áudio sem transcrição continua indicado


def test_fila_filtra_por_nicho_e_marca_so_os_melhores_dele(servidor, pagina, fab, db):
    _lead(fab, db, "Contábil Alta", "41991110011", 99)            # nicho_c (contabilidade) — o melhor score geral
    for i, score in enumerate((90, 80, 70)):
        e = _lead(fab, db, f"Imobiliária {i}", f"4199111002{i}", score)
        e.nicho_id = fab.nicho_i.id                              # imobiliárias
    db.commit()
    _abrir_aba(pagina, servidor, "Fila de abordagem")
    filtro = pagina.get_by_label("Nicho")
    expect(filtro).to_contain_text("Todos (4)")
    filtro.select_option(label=f"{fab.nicho_i.nome} (3)")
    expect(pagina.get_by_text("Leads ainda não abordados (3)")).to_be_visible()
    expect(pagina.get_by_text("Contábil Alta")).to_have_count(0)
    pagina.get_by_role("button", name="Marcar os 10 melhores").click()
    expect(pagina.get_by_role("button", name="Agendar abordagem de 3 lead(s)")).to_be_visible()  # só os do nicho escolhido


def test_remover_da_automacao_e_bloquear_numero_pedem_confirmacao(servidor, pagina, fab, db):
    e = fab.empresa("Advocacia Remover", tel1="41991110021", validacao=False)
    db.commit()
    _, conversa, _ = servico.autorizar_lead(db, e.id, "41991110021", "teste")
    db.commit()
    pagina.goto(f"{servidor}/whatsapp?conversa={conversa.id}")
    pagina.once("dialog", lambda d: d.dismiss())  # cancelar não muda nada
    pagina.get_by_role("button", name="Remover da automação").click()
    expect(pagina.get_by_role("button", name="Remover da automação")).to_be_visible()
    pagina.once("dialog", lambda d: d.accept())
    pagina.get_by_role("button", name="Remover da automação").click()
    expect(pagina.get_by_text("Número removido da automação.")).to_be_visible()
    expect(pagina.get_by_role("button", name="Remover da automação")).to_have_count(0)
    db.expire_all()
    assert db.get(WhatsappConversa, conversa.id).controle == "fora_escopo"
    pagina.once("dialog", lambda d: d.accept())
    pagina.get_by_role("button", name="Bloquear número").click()
    expect(pagina.get_by_text("Número bloqueado: nunca mais será contatado.")).to_be_visible()
    expect(pagina.get_by_role("button", name="Bloquear número")).to_have_count(0)
    db.expire_all()
    assert db.get(WhatsappConversa, conversa.id).controle == "encerrada"


def test_lista_nao_mostra_mensagem_cancelada_como_enviada(servidor, pagina, fab, db):
    e = fab.empresa("Advocacia Cancelada", tel1="41991110022", validacao=False)
    db.commit()
    _, conversa, _ = servico.autorizar_lead(db, e.id, "41991110022", "teste")
    db.add(WhatsappMensagem(conta_id=conversa.conta_id, conversa_id=conversa.id, contato_id=conversa.contato_id, direcao="saida",
                            autoria="ia", texto="Oi, bom dia! É do escritório?", estado_transporte="cancelado", origem="sistema"))
    db.commit()
    pagina.goto(f"{servidor}/whatsapp?conversa={conversa.id}")
    expect(pagina.get_by_text("Cancelada (não saiu): Oi, bom dia! É do escritório?")).to_be_visible()
    expect(pagina.get_by_text("cancelada (não saiu)", exact=False).first).to_be_visible()


def test_fila_mostra_quem_ficou_de_fora_porque_o_numero_ja_teve_contato(servidor, pagina, fab, db):
    antiga = _lead(fab, db, "Advocacia Antiga", "41991110031", 50)
    antiga.fonte = "receita"
    db.commit()
    aut, conversa, _ = servico.autorizar_lead(db, antiga.id, "41991110031", "teste")
    db.add(WhatsappMensagem(conta_id=conversa.conta_id, conversa_id=conversa.id, contato_id=conversa.contato_id, direcao="saida",
                            autoria="ia", texto="Oi", estado_transporte="entregue", origem="sistema"))
    servico.revogar_autorizacao(db, aut.id, "teste")
    db.commit()
    _lead(fab, db, "Advocacia Nova Ficha", "41991110031", 90)
    _abrir_aba(pagina, servidor, "Fila de abordagem")
    resumo = pagina.get_by_text("1 lead(s) fora da fila porque o número já teve contato")
    expect(resumo).to_be_visible()
    expect(pagina.get_by_role("checkbox", name="Selecionar Advocacia Nova Ficha")).to_have_count(0)
    resumo.click()
    expect(pagina.get_by_role("row", name=re.compile("Advocacia Nova Ficha.*já recebeu abordagem"))).to_be_visible()


def test_aba_conexao_adiciona_numero_com_limite_proprio(servidor, pagina, db):
    from api.persistence.whatsapp_models import WhatsappConta
    servico.obter_conta(db)
    db.commit()
    _abrir_aba(pagina, servidor, "Conexão")
    expect(pagina.get_by_role("group", name=re.compile("Número Principal|Número Número"))).to_have_count(1)
    pagina.get_by_label("Adicionar número (apelido)").fill("Chip 2")
    pagina.get_by_role("button", name="Adicionar número").click()
    cartao = pagina.get_by_role("group", name="Número Chip 2")
    expect(cartao).to_be_visible()
    expect(cartao).to_contain_text("desconectado")
    cartao.get_by_label("Limite por dia próprio").fill("3")
    cartao.get_by_role("button", name="Salvar limite").click()
    expect(cartao).to_contain_text("de 3 abordagens (limite próprio)")
    cartao.get_by_label("Usar para abordagens").click()  # caixa controlada: muda quando o servidor confirma
    db.expire_all()
    expect(cartao.get_by_label("Usar para abordagens")).not_to_be_checked()
    chip = db.execute(select(WhatsappConta).where(WhatsappConta.apelido == "Chip 2")).scalar_one()
    assert chip.limites == {"novos_contatos_dia": 3}
