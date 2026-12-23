"""LID x telefone: a mesma pessoa vista por dois identificadores vira UM contato; a equivalência do 9º dígito só reconhece, nunca autoriza."""

from __future__ import annotations

from sqlalchemy import func, select

from api.persistence.whatsapp_models import (
    WhatsappAutorizacao, WhatsappContato, WhatsappContatoIdentificador, WhatsappConversa, WhatsappJob, WhatsappMensagem, WhatsappSupressao,
)
from etapa7_whatsapp import servico
from etapa7_whatsapp.servico import _variantes_nono_digito
from tests.etapa7.test_whatsapp import (  # noqa: F401  (fixtures e helpers compartilhados)
    SEG, autorizar, cenario, evento, ingerir, sf,
)

LID = "278756396687489@lid"
PN_SEM_9 = "551187654321@s.whatsapp.net"  # como o WhatsApp informou no incidente real


def _contatos(db):
    db.expire_all()
    return db.execute(select(WhatsappContato).order_by(WhatsappContato.id)).scalars().all()


def _fixo_lead_com_9(db, fab, sf):
    """Lead autorizado com o telefone digitado COM o 9 (caso de contato duplicado): +5511987654321."""
    e = fab.empresa("Delta Contabil", tel1="11987654321")
    db.commit()
    servico.obter_conta(db)
    return e


def test_variantes_do_nono_digito_so_para_celular_brasileiro():
    assert _variantes_nono_digito("551187654321") == ["5511987654321"]      # sem o 9 -> com o 9
    assert _variantes_nono_digito("5511987654321") == ["551187654321"]      # com o 9 -> sem o 9
    assert _variantes_nono_digito("554133334444") == []                     # fixo (começa com 3): sem equivalente
    assert _variantes_nono_digito("5541933334444") == []                    # 9 seguido de 3: não é celular antigo
    assert _variantes_nono_digito("14155551234") == []                      # fora do Brasil


def test_incidente_real_lid_criado_pelo_historico_e_depois_mensagem_ao_vivo_com_telefone_une_e_reconhece_o_autorizado(db, fab, cenario, sf):
    empresa, conta = cenario
    empresa.telefone1 = "11987654321"
    db.commit()
    aut, conversa, _ = autorizar(db, empresa, telefone="11987654321")
    # o gateway gravou o JID exato quando enviou (origem onWhatsApp)
    db.add(WhatsappContatoIdentificador(conta_id=conta.id, contato_id=conversa.contato_id, tipo="jid", identificador=PN_SEM_9, origem="onWhatsApp"))
    db.commit()
    # 1) histórico: só o LID, sem telefone -> contato separado (não dá para saber quem é)
    evento(db, conta, "a", jid=LID, msg_id="H1", origem="historico")
    ingerir(sf)
    assert len(_contatos(db)) == 2
    # 2) mensagem ao vivo: LID + telefone (jid_alt) do MESMO número já autorizado
    evento(db, conta, "alou", jid=LID, jid_alt=PN_SEM_9, msg_id="L1")
    ingerir(sf)
    contatos = _contatos(db)
    assert [c.id for c in contatos] == [conversa.contato_id]  # UM só contato
    convs = db.execute(select(WhatsappConversa)).scalars().all()
    assert len(convs) == 1 and convs[0].controle == "automatizada"  # e a conversa autorizada, não "fora_escopo"
    textos = [m.texto for m in db.execute(select(WhatsappMensagem).order_by(WhatsappMensagem.id)).scalars()]
    assert textos == ["a", "alou"]  # histórico completo das duas conversas preservado
    assert db.execute(select(func.count()).select_from(WhatsappJob).where(WhatsappJob.tipo == "processar_entrada")).scalar_one() == 1  # a IA vai responder
    assert db.execute(select(WhatsappAutorizacao.status)).scalar_one() == "ativa"
    # 3) idempotente: novas mensagens não criam contatos
    evento(db, conta, "ola", jid=LID, jid_alt=PN_SEM_9, msg_id="L2")
    ingerir(sf)
    assert len(_contatos(db)) == 1


def test_nono_digito_reconhece_o_contato_autorizado_mesmo_sem_jid_gravado(db, fab, cenario, sf):
    """Modo copiloto: o gateway nunca enviou, então não há JID gravado. Só o telefone digitado (com 9) existe."""
    empresa, conta = cenario
    empresa.telefone1 = "11987654321"
    db.commit()
    aut, conversa, _ = autorizar(db, empresa, telefone="11987654321")
    evento(db, conta, "oi, sou eu", jid=LID, jid_alt=PN_SEM_9, msg_id="L1")  # o WhatsApp informa o telefone SEM o 9
    ingerir(sf)
    assert [c.id for c in _contatos(db)] == [conversa.contato_id]
    assert db.execute(select(WhatsappConversa.controle)).scalar_one() == "automatizada"
    ident = db.execute(select(WhatsappContatoIdentificador.identificador).where(WhatsappContatoIdentificador.tipo == "jid")).scalars().all()
    assert PN_SEM_9 in ident  # o vínculo passa a ficar registrado


def test_nono_digito_no_sentido_inverso_numero_digitado_sem_o_9(db, fab, cenario, sf):
    empresa, conta = cenario
    empresa.telefone1 = "1187654321"  # digitado sem o 9
    db.commit()
    aut, conversa, _ = autorizar(db, empresa, telefone="1187654321")
    evento(db, conta, "oi", jid="5511987654321@s.whatsapp.net", msg_id="L1")  # o WhatsApp informa COM o 9
    ingerir(sf)
    assert [c.id for c in _contatos(db)] == [conversa.contato_id]


def test_a_equivalencia_nunca_autoriza_numero_novo_nem_reconhece_outra_pessoa(db, fab, cenario, sf):
    empresa, conta = cenario
    empresa.telefone1 = "11987654321"
    db.commit()
    autorizar(db, empresa, telefone="11987654321")
    # outro assinante (último dígito diferente): não é equivalente
    evento(db, conta, "oi", jid="551187654322@s.whatsapp.net", msg_id="X1")
    # fixo com 8 dígitos: não tem equivalente com 9
    evento(db, conta, "oi", jid="554133334444@s.whatsapp.net", msg_id="X2")
    ingerir(sf)
    novos = [c for c in _contatos(db) if c.telefone_e164 in ("+551187654322", "+554133334444")]
    assert len(novos) == 2
    for c in novos:
        conv = db.execute(select(WhatsappConversa).where(WhatsappConversa.contato_id == c.id)).scalar_one()
        assert conv.controle == "fora_escopo"
    assert db.execute(select(func.count()).select_from(WhatsappAutorizacao)).scalar_one() == 1  # continua só a que o operador criou
    assert db.execute(select(func.count()).select_from(WhatsappJob).where(WhatsappJob.tipo == "processar_entrada")).scalar_one() == 0


def test_numero_nunca_autorizado_continua_fora_do_escopo_mesmo_reconhecido_pela_equivalencia(db, fab, cenario, sf):
    empresa, conta = cenario
    # existe um contato (sem autorização) com o telefone SEM o 9, criado por mensagem anterior
    evento(db, conta, "primeira", jid=PN_SEM_9, msg_id="P1")
    ingerir(sf)
    evento(db, conta, "segunda", jid="5511987654321@s.whatsapp.net", msg_id="P2")  # mesma linha, grafia com o 9
    ingerir(sf)
    assert len(_contatos(db)) == 1  # reconhecido como o mesmo
    assert db.execute(select(WhatsappConversa.controle)).scalar_one() == "fora_escopo"  # sem clique do operador, nada muda
    assert db.execute(select(func.count()).select_from(WhatsappAutorizacao)).scalar_one() == 0


def test_uniao_preserva_tudo_migra_autorizacao_e_supressao_prevalece(db, fab, cenario, sf):
    empresa, conta = cenario
    aut, conv_a, _ = autorizar(db, empresa)
    db.commit()
    b = WhatsappContato(nome_exibido="Contato B", identidade_resolvida=False)
    db.add(b)
    db.flush()
    conv_b = WhatsappConversa(conta_id=conta.id, contato_id=b.id, controle="fora_escopo")
    db.add(conv_b)
    db.flush()
    db.add_all([
        WhatsappMensagem(conta_id=conta.id, conversa_id=conv_b.id, contato_id=b.id, direcao="entrada", autoria="cliente", texto="do LID"),
        WhatsappSupressao(conta_id=conta.id, contato_id=b.id, motivo="descadastro", origem="teste"),
    ])
    db.commit()
    st = servico.unir_contatos(db, conv_a.contato_id, b.id)
    db.commit()
    assert st["conversas_unidas"] == 1 and st["supressoes"] == 1
    assert db.execute(select(func.count()).select_from(WhatsappContato).where(WhatsappContato.id == b.id)).scalar_one() == 0
    assert db.execute(select(func.count()).select_from(WhatsappConversa)).scalar_one() == 1
    assert [m.texto for m in db.execute(select(WhatsappMensagem)).scalars()] == ["do LID"]
    assert db.execute(select(WhatsappSupressao.contato_id)).scalar_one() == conv_a.contato_id  # supressão prevalece: migrou


def test_uniao_com_duas_autorizacoes_ativas_mantem_a_do_principal(db, fab, cenario, sf):
    empresa, conta = cenario
    aut, conv_a, _ = autorizar(db, empresa)
    b = WhatsappContato(telefone_e164="+5541000000001", identidade_resolvida=True)
    db.add(b)
    db.flush()
    db.add(WhatsappAutorizacao(conta_id=conta.id, contato_id=b.id, empresa_id=empresa.id, autorizado_por="t", telefone_exato="+5541000000001",
                               status="ativa", versao=1, politica_versao=1))
    db.commit()
    servico.unir_contatos(db, conv_a.contato_id, b.id)
    db.commit()
    status = [a.status for a in db.execute(select(WhatsappAutorizacao).order_by(WhatsappAutorizacao.id)).scalars()]
    assert sorted(status) == ["ativa", "revogada"]  # uma só ativa por contato (índice único)


def test_uniao_quando_so_o_outro_tem_conversa_move_a_conversa(db, fab, cenario, sf):
    empresa, conta = cenario
    principal = WhatsappContato(telefone_e164="+5541000000002", identidade_resolvida=True)
    outro = WhatsappContato(nome_exibido="LID", identidade_resolvida=False)
    db.add_all([principal, outro])
    db.flush()
    conv = WhatsappConversa(conta_id=conta.id, contato_id=outro.id, controle="fora_escopo")
    db.add(conv)
    db.commit()
    servico.unir_contatos(db, principal.id, outro.id)
    db.commit()
    db.expire_all()
    assert db.get(WhatsappConversa, conv.id).contato_id == principal.id
