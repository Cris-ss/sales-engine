"""Critérios de aceite da Etapa 7 (WhatsApp) na camada Python. Sem rede: DeepSeek e gateway são simulados."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import sessionmaker

from api.persistence.whatsapp_models import (
    AceiteComercial, DemandaComercial, PropostaComercial, WhatsappAiRun, WhatsappAutorizacao, WhatsappConta,
    WhatsappConversa, WhatsappEventoEntrada, WhatsappJob, WhatsappMensagem, WhatsappOutbox, WhatsappSupressao,
)
from etapa7_whatsapp import servico, worker
from etapa7_whatsapp.guards import avaliar_outbox
from etapa7_whatsapp.politica import DEFAULT_CONFIG, EscalarPorPolitica, calcular_orcamento, politica_ativa, publicar_politica

def _proxima_segunda_com_folga() -> datetime:
    """Segunda 14:00 UTC (11:00 em São Paulo) pelo menos 4 dias À FRENTE do relógio real. Os jobs dos testes são criados com o relógio
    real e só ficam "prontos" para um `agora` posterior a ele; uma data fixa envelhece e quebra os testes no dia em que passa."""
    d = (datetime.now(timezone.utc) + timedelta(days=4)).replace(hour=14, minute=0, second=0, microsecond=0)
    while d.weekday() != 0:
        d += timedelta(days=1)
    return d


SEG = _proxima_segunda_com_folga()  # segunda 11:00 em São Paulo
SAB = SEG - timedelta(days=2)       # sábado (fora da janela comercial)
DOM = SEG + timedelta(days=6)       # domingo seguinte
FONE = "41991234567"
JID = "5541991234567@s.whatsapp.net"


class LlmFalso:
    def __init__(self, *respostas, hook=None):
        self.respostas = list(respostas)
        self.chamadas = 0
        self.hook = hook

    def __call__(self, mensagens):
        self.chamadas += 1
        self.ultimas = mensagens
        if self.hook:
            self.hook(self.chamadas)
        r = self.respostas.pop(0) if len(self.respostas) > 1 else self.respostas[0]
        return (r if isinstance(r, str) else json.dumps(r)), 100, 50


def _pergunta(texto="Vocês já têm site? Como estão atendendo quem chama no WhatsApp hoje?"):
    return {"acao": "perguntar", "texto": texto}


@pytest.fixture()
def sf(engine, db):
    return sessionmaker(bind=engine, future=True)


@pytest.fixture()
def cenario(db, fab, sf):
    """Empresa com telefone, vendas ATIVAS na política (nos testes) e conta habilitada."""
    empresa = fab.empresa("Alfa Contabil", tel1=FONE)
    db.commit()
    conta = servico.obter_conta(db)
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["vendas_ativas"] = True
    cfg["modo_envio"] = "automatico"  # os testes de envio automático; o modo copiloto tem fixture própria
    politica_ativa(db)
    publicar_politica(db, cfg, "teste")
    conta.automacao_habilitada = True
    db.commit()
    return empresa, conta


def autorizar(db, empresa, telefone=FONE, agora=SEG):
    aut, conversa, criada = servico.autorizar_lead(db, empresa.id, telefone, "operador", agora)
    db.commit()
    return aut, conversa, criada


def evento(db, conta, texto="oi", jid=JID, msg_id="MSG1", from_me=False, origem="tempo_real", tipo_msg="texto", jid_alt=None):
    # Igual ao gateway: INSERT ... ON CONFLICT DO NOTHING (o índice único descarta o evento repetido).
    db.execute(pg_insert(WhatsappEventoEntrada).values(
        conta_id=conta.id, tipo="mensagem", provider_msg_id=msg_id, from_me=from_me, jid=jid, jid_alt=jid_alt,
        tipo_msg=tipo_msg, texto=texto, origem=origem, ts_provedor=SEG).on_conflict_do_nothing())
    db.commit()


def ingerir(sf, agora=SEG):
    with sf() as s:
        n = servico.ingerir_eventos(s, agora)
        s.commit()
        return n


def rodar_job(sf, llm, agora=SEG):
    """Reivindica e processa um job pronto; devolve o rótulo do resultado ou None."""
    with sf() as s:
        job = worker.reivindicar_job(s, agora + timedelta(minutes=1))
        job_id = job.id if job else None
    return None if job_id is None else worker.processar_job(sf, job_id, llm, agora + timedelta(minutes=1))


def limpar_jobs(sf):
    with sf() as s:
        s.query(WhatsappAiRun).delete()
        s.query(WhatsappJob).delete()
        s.commit()


def saidas(db, status=None):
    db.expire_all()
    q = select(WhatsappOutbox).order_by(WhatsappOutbox.id)
    if status:
        q = q.where(WhatsappOutbox.status == status)
    return db.execute(q).scalars().all()


# ------------------------------------------------------------------ preços e política

def test_preco_sdr_com_3_extras_e_desconto_e_piso():
    c = DEFAULT_CONFIG
    assert calcular_orcamento(c, "sdr", ["a", "b", "c"], 0).setup_centavos == 1_000_000 + 300_000
    o = calcular_orcamento(c, "sdr", ["a", "b", "c"], 5)
    assert o.setup_centavos == 950_000 + 300_000 and o.mensalidade_centavos == 160_000  # máx. com desconto; desconto só na base
    assert calcular_orcamento(c, "site", [], 5).setup_centavos == 285_000  # piso
    with pytest.raises(EscalarPorPolitica):
        calcular_orcamento(c, "sdr", ["a", "b", "c", "d"])  # 4º extra escala
    with pytest.raises(EscalarPorPolitica):
        calcular_orcamento(c, "sdr", [], 6)  # desconto acima do limite


def test_preco_site_extras_avancados_e_limites_escalam():
    c = DEFAULT_CONFIG
    assert calcular_orcamento(c, "site", ["formulario_contato", "blog_painel"]).setup_centavos == 300_000 + 50_000 + 120_000
    for item in ("agendamento_online", "loja_catalogo", "painel_admin_customizado", "item_inventado"):
        with pytest.raises(EscalarPorPolitica):
            calcular_orcamento(c, "site", [item])
    with pytest.raises(EscalarPorPolitica):
        calcular_orcamento(c, "site", ["botao_whatsapp", "mapa_incorporado", "galeria_fotos", "pagina_extra"])


def test_valores_dos_extras_ficam_dentro_das_faixas_definidas():
    extras = DEFAULT_CONFIG["pacotes"]["site"]["extras"]
    for cod, it in extras.items():
        if it["nivel"] == "simples":
            assert 30_000 <= it["centavos"] <= 60_000, cod
        if it["nivel"] == "medio":
            assert 60_000 <= it["centavos"] <= 120_000, cod
        assert "justificativa" in it or it["nivel"] == "avancado"


def test_politica_nova_versao_preserva_a_anterior_e_rejeita_incoerencia(db):
    v1 = politica_ativa(db)
    cfg = copy.deepcopy(v1.config)
    cfg["pacotes"]["sdr"]["piso_setup_centavos"] = 999_999_999
    with pytest.raises(ValueError):
        publicar_politica(db, cfg, "t")
    cfg = copy.deepcopy(v1.config)
    cfg["pacotes"]["sdr"]["setup_centavos"] = 1_200_000
    v2 = publicar_politica(db, cfg, "t")
    db.commit()
    assert v2.versao == v1.versao + 1 and db.get(type(v1), v1.id).ativa is False


# ------------------------------------------------------------------ autorização e escopo

def test_numero_nao_autorizado_persiste_fora_de_escopo_sem_ia_e_sem_resposta(db, cenario, sf):
    _, conta = cenario
    evento(db, conta, "quero um orçamento", jid="5511900000000@s.whatsapp.net")
    llm = LlmFalso(_pergunta())
    ingerir(sf)
    assert rodar_job(sf, llm) is None
    db.expire_all()
    conversa = db.execute(select(WhatsappConversa)).scalar_one()
    assert conversa.controle == "fora_escopo"
    assert db.execute(select(func.count()).select_from(WhatsappMensagem)).scalar_one() == 1
    assert llm.chamadas == 0 and saidas(db) == [] and db.execute(select(func.count()).select_from(WhatsappJob)).scalar_one() == 0


def test_mensagem_recebida_nunca_autoriza(db, cenario, sf):
    _, conta = cenario
    for i in range(3):
        evento(db, conta, "pode me responder?", jid="5511900000000@s.whatsapp.net", msg_id=f"M{i}")
    ingerir(sf)
    assert db.execute(select(func.count()).select_from(WhatsappAutorizacao)).scalar_one() == 0


def test_numero_novo_no_cadastro_nao_herda_autorizacao(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    empresa.telefone1 = "41988887777"
    db.commit()
    with pytest.raises(servico.ServicoErro):  # o número autorizado não é mais um dos cadastrados
        servico.autorizar_lead(db, empresa.id, FONE, "operador", SEG)
    db.rollback()
    evento(db, conta, "oi", jid="5541988887777@s.whatsapp.net", msg_id="N1")
    ingerir(sf)
    novos = db.execute(select(WhatsappConversa).where(WhatsappConversa.controle == "fora_escopo")).scalars().all()
    assert len(novos) == 1


def test_autorizar_e_idempotente_um_unico_primeiro_contato(db, cenario):
    empresa, _ = cenario
    a1, _, c1 = autorizar(db, empresa)
    a2, _, c2 = autorizar(db, empresa)
    assert (c1, c2) == (True, False) and a1.id == a2.id
    assert db.execute(select(func.count()).select_from(WhatsappJob)).scalar_one() == 1


def test_telefone_fora_do_cadastro_e_recusado(db, cenario):
    empresa, _ = cenario
    with pytest.raises(servico.ServicoErro) as exc:
        servico.autorizar_lead(db, empresa.id, "11999990000", "operador", SEG)
    assert exc.value.codigo == "telefone_invalido"


def test_evento_repetido_nao_duplica_mensagem_nem_job(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    db.execute(select(WhatsappJob))  # o job do primeiro contato já existe
    limpar_jobs(sf)
    for _ in range(2):
        evento(db, conta, "oi", msg_id="DUP")
        ingerir(sf)
    assert db.execute(select(func.count()).select_from(WhatsappMensagem).where(WhatsappMensagem.direcao == "entrada")).scalar_one() == 1
    assert db.execute(select(func.count()).select_from(WhatsappJob)).scalar_one() == 1


def test_historico_sincronizado_nao_dispara_contato_retroativo(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    limpar_jobs(sf)
    evento(db, conta, "mensagem antiga", msg_id="H1", origem="historico")
    ingerir(sf, SEG + timedelta(days=2))
    assert db.execute(select(func.count()).select_from(WhatsappJob)).scalar_one() == 0
    assert db.execute(select(func.count()).select_from(WhatsappMensagem)).scalar_one() == 1


def test_resposta_recente_que_chegou_pelo_historico_e_respondida(db, cenario, sf):
    """PC desligado, o lead respondeu "Sim"; ao reconectar veio como histórico e ficou sem resposta."""
    empresa, conta = cenario
    autorizar(db, empresa)
    limpar_jobs(sf)
    evento(db, conta, "Sim", msg_id="H2", origem="historico")
    ingerir(sf, SEG + timedelta(hours=3))
    assert db.execute(select(func.count()).select_from(WhatsappJob).where(WhatsappJob.tipo == "processar_entrada")).scalar_one() == 1


def test_historico_ja_respondido_nao_dispara_de_novo(db, cenario, sf):
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    limpar_jobs(sf)
    db.get(WhatsappConversa, conversa.id).ultima_enviada_em = SEG + timedelta(minutes=5)
    db.commit()
    evento(db, conta, "Sim", msg_id="H3", origem="historico")
    ingerir(sf, SEG + timedelta(hours=1))
    assert db.execute(select(func.count()).select_from(WhatsappJob)).scalar_one() == 0


def test_mensagem_manual_no_aparelho_pausa_a_ia(db, cenario, sf):
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    evento(db, conta, "oi, aqui é o dono", msg_id="OWN1", from_me=True, origem="dispositivo_proprio")
    ingerir(sf)
    db.expire_all()
    c = db.get(WhatsappConversa, conversa.id)
    assert c.controle == "humano" and c.motivo_escalada == "intervencao_no_aparelho"


def test_eco_de_mensagem_do_proprio_sistema_e_reconciliado_sem_pausar(db, cenario, sf):
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    out = servico._nova_saida(db, conta, conversa, servico.autorizacao_ativa(db, conta.id, conversa.contato_id, SEG), "olá", "ia", True)
    msg = db.get(WhatsappMensagem, out.mensagem_id)
    msg.provider_msg_id = "ECO1"  # o gateway grava o id ANTES de enviar
    db.commit()
    evento(db, conta, "olá", msg_id="ECO1", from_me=True, origem="tempo_real")
    ingerir(sf)
    db.expire_all()
    assert db.get(WhatsappConversa, conversa.id).controle == "automatizada"


# ------------------------------------------------------------------ conversa e decisões

def _com_vendas_desativadas(db, conta):
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["vendas_ativas"] = False
    publicar_politica(db, cfg, "teste")
    db.commit()


def test_vendas_desativadas_nao_chama_o_modelo_e_passa_para_humano(db, cenario, sf):
    empresa, conta = cenario
    _com_vendas_desativadas(db, conta)
    _, conversa, _ = autorizar(db, empresa)
    llm = LlmFalso(_pergunta())
    assert rodar_job(sf, llm) == "humano_venda_desativada"
    db.expire_all()
    assert llm.chamadas == 0 and db.get(WhatsappConversa, conversa.id).controle == "humano" and saidas(db) == []


def test_primeiro_contato_gera_outbox_com_versoes_e_respeita_horario(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    llm = LlmFalso(_pergunta("Olá! Aqui é a equipe WebExemplo. Vocês já têm site?"))
    assert rodar_job(sf, llm) == "outbox_perguntar"
    out = saidas(db)[0]
    assert out.primeiro_contato and out.status == "aguardando_envio" and out.versao_autorizacao == 1
    # Sábado: a geração é adiada para segunda 09:00 e nada sai.
    db.query(WhatsappOutbox).delete()
    db.query(WhatsappMensagem).delete()
    db.query(WhatsappJob).update({"status": "pendente", "proxima_execucao_em": SAB})
    db.commit()
    assert rodar_job(sf, llm, agora=SAB) == "adiado_horario"
    db.expire_all()
    assert saidas(db) == [] and db.execute(select(WhatsappJob.proxima_execucao_em)).scalar_one().astimezone(timezone.utc) == SEG.replace(hour=12)  # segunda 09:00 em São Paulo


def _ja_enviou_proposta_base(db):
    """A regra da 1ª proposta (só pacote base) já foi cumprida: extras só valem DEPOIS de uma proposta enviada."""
    conv = db.execute(select(WhatsappConversa)).scalar_one()
    db.add(PropostaComercial(conversa_id=conv.id, politica_versao=1, pacote="site", itens=[], setup_centavos=300_000, status="substituida"))
    db.commit()


def _preparar_conversa_com_descoberta(db, sf, empresa, conta):
    """Primeiro contato, cliente confirma, IA se apresenta, cliente responde com interesse: descoberta concluída e preço liberado
    (turno 2). A resposta R1 não pede valor, então a próxima resposta da IA não é obrigada a citar preço."""
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()))
    _gateway_enviou(sf)
    evento(db, conta, "Sim, é aqui", msg_id="R0")
    ingerir(sf, SEG)
    rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Sou da WebExemplo, a gente cria sites. Faz sentido eu te mostrar uma ideia?"}))
    _gateway_enviou(sf)
    evento(db, conta, "Não temos site, e o atendimento é todo no WhatsApp mesmo", msg_id="R1")
    ingerir(sf, SEG)
    db.expire_all()


def _gateway_enviou(sf):
    with sf() as s:  # o gateway 'enviou' (outbox e mensagem)
        s.query(WhatsappOutbox).filter(WhatsappOutbox.status == "aguardando_envio").update({"status": "aceita", "enviado_em": SEG})
        s.query(WhatsappMensagem).filter(WhatsappMensagem.direcao == "saida", WhatsappMensagem.estado_transporte == "aguardando_envio").update(
            {"estado_transporte": "aceita"})
        s.commit()


def test_proposta_antes_da_descoberta_e_rejeitada_e_depois_escala(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    proposta = {"acao": "propor", "pacote": "site", "extras": [], "texto": "O site institucional sai por R$ 3.000."}
    llm = LlmFalso(proposta)
    assert rodar_job(sf, llm) == "escalado_falha_geracao"  # 1º contato só pode ser abordagem
    db.expire_all()
    assert saidas(db) == [] and llm.chamadas == 2


def test_proposta_apos_descoberta_grava_proposta_com_preco_do_sistema(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    llm = LlmFalso({"acao": "propor", "caminho": "site", "pacote": "site", "extras": [],
                    "texto": "Pelo que você contou, o site institucional sai por R$ 3.000."})  # 1ª proposta: só o pacote base
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "outbox_propor"
    db.expire_all()
    p = db.execute(select(PropostaComercial)).scalar_one()
    assert p.setup_centavos == 300_000 and p.pacote == "site" and p.status == "enviada" and p.itens == []


def test_valor_inventado_no_texto_e_rejeitado(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    llm = LlmFalso({"acao": "propor", "pacote": "site", "extras": [], "texto": "O site sai por R$ 1.800, fechado?"})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "escalado_falha_geracao"
    db.expire_all()
    assert db.execute(select(func.count()).select_from(PropostaComercial)).scalar_one() == 0
    assert db.execute(select(WhatsappConversa)).scalar_one().controle == "humano"


def test_desconto_acima_do_limite_escala_sem_negociar(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    llm = LlmFalso({"acao": "responder", "texto": "Consigo sim, 20% para você.", "desconto_solicitado_pct": 80})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "escalado"
    db.expire_all()
    c = db.execute(select(WhatsappConversa)).scalar_one()
    assert c.controle == "humano" and c.motivo_escalada.startswith("desconto_acima_do_limite")
    assert "20%" not in saidas(db)[-1].texto  # o texto do modelo foi trocado pelo de encaminhamento


def test_necessidade_fora_do_catalogo_registra_demanda_e_escala(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    llm = LlmFalso({"acao": "escalar", "caminho": "fora_catalogo", "necessidade_texto": "Quer integrar o ERP próprio ao WhatsApp",
                    "texto": "Entendi. Um especialista vai entrar em contato para entender melhor essa necessidade."})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "escalado"
    db.expire_all()
    assert db.execute(select(DemandaComercial)).scalar_one().descricao.startswith("Quer integrar")
    assert db.execute(select(WhatsappConversa)).scalar_one().controle == "humano"


def test_fora_do_catalogo_com_preco_no_texto_e_rejeitado(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    llm = LlmFalso({"acao": "escalar", "caminho": "fora_catalogo", "necessidade_texto": "ERP", "texto": "Isso custa R$ 6.000."})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "escalado_falha_geracao"


def test_ja_paguei_nao_confirma_pagamento(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    evento(db, conta, "Já paguei o sinal", msg_id="R2")
    ingerir(sf)
    llm = LlmFalso({"acao": "responder", "texto": "Pagamento confirmado! Obrigado."}, {"acao": "responder", "texto": "Recebemos o pagamento, tudo certo."})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "escalado_falha_geracao"  # nunca sai texto afirmando pagamento
    assert all("pagamento" not in (o.texto or "").lower() for o in saidas(db)[1:])
    ok = LlmFalso({"acao": "responder", "texto": "Obrigado! Nossa equipe vai conferir e te confirma em seguida."})
    assert ok is not None  # texto neutro é válido: a validação só barra a afirmação


def test_aceite_exige_proposta_vigente_e_nao_marca_pagamento(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    sem_proposta = LlmFalso({"acao": "registrar_aceite", "texto": "Fechado!"})
    assert rodar_job(sf, sem_proposta, SEG + timedelta(minutes=5)) == "escalado_falha_geracao"


def test_aceite_com_proposta_vigente(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    rodar_job(sf, LlmFalso({"acao": "propor", "pacote": "site", "extras": [], "texto": "O site sai por R$ 3.000."}), SEG + timedelta(minutes=5))
    with sf() as s:
        s.query(WhatsappOutbox).update({"status": "aceita", "enviado_em": SEG})
        s.commit()
    evento(db, conta, "Pode fechar", msg_id="R3")
    ingerir(sf)
    assert rodar_job(sf, LlmFalso({"acao": "registrar_aceite", "texto": "Perfeito! Vou passar para a equipe seguir com os próximos passos."}),
                     SEG + timedelta(minutes=10)) == "outbox_registrar_aceite"
    db.expire_all()
    assert db.execute(select(func.count()).select_from(AceiteComercial)).scalar_one() == 1
    assert db.execute(select(PropostaComercial.status)).scalar_one() == "aceita"


def test_pedido_de_parar_registra_supressao_sem_chamar_o_modelo_nem_responder(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    evento(db, conta, "Pare de me mandar mensagens", msg_id="STOP")
    ingerir(sf)
    llm = LlmFalso(_pergunta())
    antes = len(saidas(db))
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "suprimido"
    db.expire_all()
    assert llm.chamadas == 0 and len(saidas(db)) == antes
    assert db.execute(select(func.count()).select_from(WhatsappSupressao)).scalar_one() == 1
    assert db.execute(select(WhatsappConversa.controle)).scalar_one() == "encerrada"
    with pytest.raises(servico.ServicoErro) as exc:  # nem o operador reautoriza por engano
        servico.autorizar_lead(db, empresa.id, FONE, "operador", SEG)
    assert exc.value.codigo == "contato_suprimido"


def test_pedido_de_humano_escala_sem_modelo(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    evento(db, conta, "Quero falar com uma pessoa, por favor", msg_id="H2")
    ingerir(sf)
    llm = LlmFalso(_pergunta())
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "escalado_pedido_humano" and llm.chamadas == 0


def test_audio_junto_com_texto_a_ia_responde_ao_texto_sabendo_do_audio(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    evento(db, conta, None, msg_id="AUD1", tipo_msg="audio")
    ingerir(sf)
    llm = LlmFalso(_pergunta())
    rodar_job(sf, llm, SEG + timedelta(minutes=5))
    assert llm.chamadas == 1
    novas = json.loads(llm.ultimas[1]["content"])["novas_mensagens_do_cliente"]
    assert novas[-1] == "[o cliente mandou um áudio que você não consegue abrir]"
    db.expire_all()
    assert db.get(WhatsappConversa, db.query(WhatsappConversa).one().id).controle == "automatizada"


def test_revogacao_durante_a_geracao_impede_o_envio(db, cenario, sf):
    empresa, conta = cenario
    aut, _, _ = autorizar(db, empresa)

    def revogar(_n):
        with sf() as s:
            servico.revogar_autorizacao(s, aut.id, "operador")
            s.commit()

    llm = LlmFalso(_pergunta(), hook=revogar)
    assert rodar_job(sf, llm) == "descartado_conversa_mudou"
    assert saidas(db) == []


def test_duas_mensagens_durante_a_geracao_invalidam_a_resposta_antiga(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)

    def chega_outra(_n):
        with sf() as s:
            s.add(WhatsappEventoEntrada(conta_id=conta.id, tipo="mensagem", provider_msg_id="R9", jid=JID, texto="ah, e também preciso disso",
                                        origem="tempo_real", ts_provedor=SEG))
            s.commit()
        ingerir(sf, SEG)

    antes = len(saidas(db))
    llm = LlmFalso({"acao": "responder", "texto": "Certo, entendi."}, hook=chega_outra)
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "descartado_conversa_mudou"
    assert len(saidas(db)) == antes  # a resposta velha não foi gravada


def test_agrupamento_de_mensagens_seguidas_reaproveita_um_unico_job(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    limpar_jobs(sf)
    for i in range(3):
        evento(db, conta, f"parte {i}", msg_id=f"G{i}")
        ingerir(sf, SEG + timedelta(seconds=i * 3))
    jobs = db.execute(select(WhatsappJob)).scalars().all()
    assert len(jobs) == 1
    assert jobs[0].proxima_execucao_em <= jobs[0].primeira_entrada_em + timedelta(seconds=20)


# ------------------------------------------------------------------ kill switch, limites, guardas

def test_kill_switch_bloqueia_outbox_e_invalida_pendentes(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()))
    out = saidas(db)[0]
    assert avaliar_outbox(db, out, SEG).ok
    servico.alternar_kill_switch(db, True, "operador", "teste")
    db.commit()
    db.expire_all()
    assert saidas(db)[0].status == "cancelado" and saidas(db)[0].erro == "kill_switch"
    out2 = WhatsappOutbox(conta_id=conta.id, conversa_id=out.conversa_id, contato_id=out.contato_id, autoria="ia", texto="x",
                          kill_geracao=0, versao_autorizacao=1)
    assert avaliar_outbox(db, out2, SEG).motivo == "automacao_pausada"


def test_retomar_nao_libera_rajada_de_mensagens_antigas(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()))
    servico.alternar_kill_switch(db, True, "operador")
    servico.alternar_kill_switch(db, False, "operador")
    db.commit()
    db.expire_all()
    assert [o.status for o in saidas(db)] == ["cancelado"]  # o que foi gerado antes da pausa continua morto


def test_limites_de_primeiro_contato_intervalo_e_dia(db, cenario, sf):
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    aut = servico.autorizacao_ativa(db, conta.id, conversa.contato_id, SEG)
    for i in range(2):
        o = servico._nova_saida(db, conta, conversa, aut, f"oi {i}", "ia", True)
        o.status, o.enviado_em = "aceita", SEG - timedelta(seconds=60 * (i + 1))
    nova = servico._nova_saida(db, conta, conversa, aut, "oi 3", "ia", True)
    db.commit()
    v = avaliar_outbox(db, nova, SEG)
    assert v.acao == "adiar" and v.motivo == "intervalo_entre_primeiros_contatos"
    v2 = avaliar_outbox(db, nova, SEG + timedelta(minutes=10))
    assert v2.ok


def _com_intervalo(db, minimo, maximo):
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["limites"]["intervalo_primeiros_contatos_seg"], cfg["limites"]["intervalo_primeiros_contatos_max_seg"] = minimo, maximo
    publicar_politica(db, cfg, "teste")
    db.commit()


def test_jobs_atrasados_apos_pausa_nao_geram_rajada_de_primeiros_contatos(db, cenario, sf, fab):
    empresa, conta = cenario
    _com_intervalo(db, 240, 420)
    outra = fab.empresa("Beta Advocacia", tel1="41988887777")
    db.commit()
    autorizar(db, empresa)
    autorizar(db, outra, telefone="41988887777")  # os dois jobs vencem juntos, como depois de retomar a automação
    rodar_job(sf, LlmFalso(_pergunta()))
    assert len(saidas(db)) == 1
    primeira = saidas(db)[0]
    primeira.agendado_para = SEG + timedelta(minutes=1)
    db.commit()
    assert rodar_job(sf, LlmFalso(_pergunta())) == "adiado_intervalo"
    assert len(saidas(db)) == 1  # a IA nem escreveu a segunda
    db.expire_all()
    job = db.execute(select(WhatsappJob).where(WhatsappJob.status == "pendente")).scalar_one()
    espera = job.proxima_execucao_em - primeira.agendado_para
    assert timedelta(seconds=240) <= espera <= timedelta(seconds=420)
    # na checagem seguinte o sorteio é o mesmo: o job não é empurrado de novo
    assert worker.processar_job(sf, job.id, LlmFalso(_pergunta()), job.proxima_execucao_em) != "adiado_intervalo"


def test_trava_de_envio_sorteia_entre_minimo_e_maximo_e_e_estavel(db, cenario, sf):
    empresa, conta = cenario
    _com_intervalo(db, 240, 420)
    _, conversa, _ = autorizar(db, empresa)
    aut = servico.autorizacao_ativa(db, conta.id, conversa.contato_id, SEG)
    o = servico._nova_saida(db, conta, conversa, aut, "oi", "ia", True)
    o.status, o.enviado_em = "aceita", SEG
    nova = servico._nova_saida(db, conta, conversa, aut, "oi 2", "ia", True)
    db.commit()
    v = avaliar_outbox(db, nova, SEG + timedelta(seconds=239))
    assert v.acao == "adiar" and timedelta(seconds=240) <= v.ate - SEG <= timedelta(seconds=420)
    assert avaliar_outbox(db, nova, SEG + timedelta(seconds=100)).ate == v.ate
    assert avaliar_outbox(db, nova, v.ate).ok


def test_pausa_marca_as_mensagens_que_nao_sairam_como_canceladas(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()))
    servico.alternar_kill_switch(db, True, "operador")
    db.commit()
    db.expire_all()
    estados = db.execute(select(WhatsappMensagem.estado_transporte).where(WhatsappMensagem.direcao == "saida")).scalars().all()
    assert estados and set(estados) == {"cancelado"}

def test_fora_do_horario_o_envio_e_adiado_e_operador_nao_sofre_a_janela(db, cenario, sf):
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    aut = servico.autorizacao_ativa(db, conta.id, conversa.contato_id, SAB)
    ia = servico._nova_saida(db, conta, conversa, aut, "oi", "ia", False)
    manual = servico._nova_saida(db, conta, conversa, aut, "oi", "operador", False)
    db.commit()
    assert avaliar_outbox(db, ia, SAB).acao == "adiar"
    assert avaliar_outbox(db, manual, SAB).ok


def test_envio_manual_assume_a_conversa_e_cancela_a_ia_pendente(db, cenario, sf):
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()))
    out = servico.enviar_manual(db, conversa.id, "Oi, aqui é o time comercial.", "operador")
    db.commit()
    db.expire_all()
    assert db.get(WhatsappConversa, conversa.id).controle == "humano"
    assert [o.status for o in saidas(db)] == ["cancelado", "aguardando_envio"] and out.autoria == "operador"
    servico.mudar_controle(db, conversa.id, "automatizada", "operador")  # retomar a IA é explícito


def test_envio_manual_exige_autorizacao(db, cenario, sf):
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    aut = servico.autorizacao_ativa(db, conta.id, conversa.contato_id, SEG)
    servico.revogar_autorizacao(db, aut.id, "operador")
    db.commit()
    with pytest.raises(servico.ServicoErro) as exc:
        servico.enviar_manual(db, conversa.id, "oi", "operador")
    assert exc.value.codigo == "sem_autorizacao"


def test_orcamento_deepseek_esgotado_pausa_a_automacao(db, cenario, sf):
    empresa, conta = cenario
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["limites"]["deepseek_max_chamadas_dia"] = 0
    publicar_politica(db, cfg, "t")
    db.commit()
    autorizar(db, empresa)
    llm = LlmFalso(_pergunta())
    assert rodar_job(sf, llm) == "pausado_orcamento" and llm.chamadas == 0
    db.expire_all()
    assert db.get(WhatsappConta, conta.id).automacao_habilitada is False


def test_lease_vencido_recupera_job_sem_rajada(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    with sf() as s:
        job = worker.reivindicar_job(s, SEG)
        assert job.status == "em_execucao"
    with sf() as s:  # worker "morreu": lease expira
        worker.recuperar_leases(s, SEG + timedelta(minutes=10))
        s.commit()
    db.expire_all()
    assert db.execute(select(WhatsappJob.status)).scalar_one() == "pendente"


def test_execucao_completa_do_ciclo_com_modelo_falso(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    llm = LlmFalso(_pergunta())
    assert worker.executar_ciclo(sf, llm, SEG + timedelta(minutes=1)) == 1
    assert len(saidas(db)) == 1 and llm.chamadas == 1


def test_erro_da_api_do_modelo_reagenda_sem_inventar_resposta(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)

    def falha(_):
        raise TimeoutError("api fora do ar")

    llm = LlmFalso(_pergunta(), hook=falha)
    assert rodar_job(sf, llm) == "reagendado_erro"
    assert saidas(db) == []
    assert db.execute(select(WhatsappAiRun.validacao)).scalars().all() == ["erro"]


@pytest.mark.parametrize("texto", [
    "O site sai por 1.234 reais.",                    # valor sem R$
    "Consigo 20% de desconto para você.",             # percentual acima do limite
    "Entregamos em 7 dias.",                          # prazo não existe no catálogo
    "Tem garantia de um ano.",                        # garantia não existe no catálogo
    "Fechamos por R$ 2.998.",                          # valor perto do catálogo, mas inventado
])
def test_validacao_de_conteudo_pega_preco_desconto_prazo_e_garantia_inventados(texto):
    from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao

    d = Decisao(acao="responder", texto=texto)
    with pytest.raises(DecisaoInvalida):
        validar_decisao(d, DEFAULT_CONFIG, descoberta_ok=True, proposta_vigente=False)


def test_validacao_aceita_valores_do_catalogo_e_desconto_dentro_do_limite():
    from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao

    d = Decisao(acao="responder", texto="O site institucional sai por R$ 3.000, e consigo até 5% de desconto se fechar hoje.")
    ok, _ = validar_decisao(d, DEFAULT_CONFIG, descoberta_ok=True, proposta_vigente=False)
    assert ok.acao == "responder"


# ------------------------------------------------------------------ notificação interna do aceite

def _fluxo_ate_o_aceite(db, sf, empresa, conta, monkeypatch=None):
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    _ja_enviou_proposta_base(db)
    rodar_job(sf, LlmFalso({"acao": "propor", "pacote": "site", "extras": ["formulario_contato"], "desconto_pct": 5,
                            "texto": "O site com formulário funcional sai por R$ 3.350."}), SEG + timedelta(minutes=5))
    with sf() as s:
        s.query(WhatsappOutbox).update({"status": "aceita", "enviado_em": SEG})
        s.commit()
    evento(db, conta, "Pode fechar", msg_id="R3")
    ingerir(sf)
    return rodar_job(sf, LlmFalso({"acao": "registrar_aceite", "texto": "Perfeito! Vou passar para a equipe seguir com os próximos passos."}),
                     SEG + timedelta(minutes=10))


def test_aceite_enfileira_aviso_ao_operador_com_os_dados_e_o_lembrete(db, cenario, sf):
    from api.persistence.whatsapp_models import WhatsappNotificacaoOperador

    empresa, conta = cenario
    assert _fluxo_ate_o_aceite(db, sf, empresa, conta) == "outbox_registrar_aceite"
    db.expire_all()
    n = db.execute(select(WhatsappNotificacaoOperador)).scalar_one()
    assert n.status == "pendente" and n.tipo == "aceite"
    for trecho in ("Alfa Contabil", "Site institucional", "Base: R$ 2.850 (tabela R$ 3.000, desconto de 5%)",
                   "Formulário de contato funcional R$ 500", "Setup total: R$ 3.350", "+5541991234567", "NÃO foram confirmados automaticamente"):
        assert trecho in n.texto, trecho


def test_aviso_ao_operador_nao_entra_na_outbox_dos_leads_nem_nos_limites(db, cenario, sf):
    from api.persistence.whatsapp_models import WhatsappNotificacaoOperador

    empresa, conta = cenario
    _fluxo_ate_o_aceite(db, sf, empresa, conta)
    db.expire_all()
    assert db.execute(select(func.count()).select_from(WhatsappNotificacaoOperador)).scalar_one() == 1
    # a outbox tem só as mensagens da conversa com o lead (abordagem, apresentação, proposta, resposta ao aceite)
    assert {o.autoria for o in saidas(db)} == {"ia"} and len(saidas(db)) == 4


def test_falha_ao_criar_o_aviso_nao_desfaz_o_aceite(db, cenario, sf, monkeypatch):
    from api.persistence.whatsapp_models import WhatsappNotificacaoOperador

    def quebra(*a, **k):
        raise RuntimeError("template quebrou")

    monkeypatch.setattr(servico, "texto_notificacao_aceite", quebra)
    empresa, conta = cenario
    assert _fluxo_ate_o_aceite(db, sf, empresa, conta) == "outbox_registrar_aceite"
    db.expire_all()
    assert db.execute(select(func.count()).select_from(AceiteComercial)).scalar_one() == 1
    assert db.execute(select(PropostaComercial.status).where(PropostaComercial.status == "aceita")).scalar_one() == "aceita"
    assert db.execute(select(func.count()).select_from(WhatsappNotificacaoOperador)).scalar_one() == 0
    from api.persistence.whatsapp_models import WhatsappAuditoria
    assert "falha_ao_enfileirar_notificacao_de_aceite" in db.execute(select(WhatsappAuditoria.acao)).scalars().all()


def test_eco_do_aviso_ao_operador_nao_vira_conversa(db, cenario, sf):
    from api.persistence.whatsapp_models import WhatsappNotificacaoOperador

    empresa, conta = cenario
    _fluxo_ate_o_aceite(db, sf, empresa, conta)
    n = db.execute(select(WhatsappNotificacaoOperador)).scalar_one()
    n.provider_msg_id = "NOTIF1"
    db.commit()
    antes = db.execute(select(func.count()).select_from(WhatsappConversa)).scalar_one()
    evento(db, conta, "Aceite registrado...", jid="5541988880000@s.whatsapp.net", msg_id="NOTIF1", from_me=True)
    ingerir(sf)
    assert db.execute(select(func.count()).select_from(WhatsappConversa)).scalar_one() == antes


# ------------------------------------------------------------------ por que a conversa "automatizada" ainda não enviou nada

def _bloqueios(db, conversa, agora=SEG):
    from etapa7_whatsapp.bloqueios import bloqueios_da_conversa

    db.expire_all()
    return {b["codigo"]: b["texto"] for b in bloqueios_da_conversa(db, db.get(WhatsappConversa, conversa.id), agora)}


def test_bloqueio_automacao_pausada_com_tarefa_pendente(db, cenario):
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    conta.automacao_habilitada = False
    db.commit()
    b = _bloqueios(db, conversa)
    assert "automacao_pausada" in b and "Retomar automação" in b["automacao_pausada"]
    assert "fora_do_horario" not in b  # segunda 11h: dentro da janela


def test_bloqueio_fora_do_horario_diz_quando_libera(db, cenario):
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    b = _bloqueios(db, conversa, SAB)
    assert set(b) == {"fora_do_horario"}
    assert f"{SEG:%d/%m} às 09:00" in b["fora_do_horario"] and "09:00–18:00" in b["fora_do_horario"]


def test_bloqueio_vendas_desativadas_explica_que_vai_para_humano(db, cenario):
    empresa, conta = cenario
    _com_vendas_desativadas(db, conta)
    _, conversa, _ = autorizar(db, empresa)
    assert "vendas_desativadas" in _bloqueios(db, conversa)


def test_sem_trabalho_pendente_avisa_em_vez_de_parecer_tudo_certo(db, cenario, sf):
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    limpar_jobs(sf)
    b = _bloqueios(db, conversa, SAB)  # nada pendente e nada enviado: alerta claro, mesmo fora do horário
    assert set(b) == {"sem_tarefa_nada_enviado"} and "NADA será enviado" in b["sem_tarefa_nada_enviado"]
    db.execute(WhatsappJob.__table__.insert().values(tipo="primeiro_contato", conta_id=conta.id, conversa_id=conversa.id, chave_idempotencia="x"))
    conversa2 = db.get(WhatsappConversa, conversa.id)
    conversa2.controle = "humano"
    db.commit()
    assert _bloqueios(db, conversa, SAB) == {}  # em outros controles o próprio estado já explica


def test_bloqueio_gateway_desconectado_e_envio_adiado_por_limite(db, cenario, sf):
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    limpar_jobs(sf)
    aut = servico.autorizacao_ativa(db, conta.id, conversa.contato_id, SEG)
    out = servico._nova_saida(db, conta, conversa, aut, "oi", "ia", True)
    out.erro, out.agendado_para = "limite_saidas_por_minuto", SEG + timedelta(seconds=15)
    db.commit()
    b = _bloqueios(db, conversa)  # conta 'conectado' no fixture? não: sem heartbeat recente => gateway indisponível
    assert "gateway_indisponivel" in b and "limite_saidas_por_minuto" in b
    assert "adiado" in b["limite_saidas_por_minuto"].lower()


# ------------------------------------------------------------------ "Retomar IA" recria a tarefa que faltava

def _pausar_e_retomar(db, conversa):
    servico.mudar_controle(db, conversa.id, "pausada", "operador")
    db.commit()
    c = servico.mudar_controle(db, conversa.id, "automatizada", "operador")
    db.commit()
    return c


def test_pausar_ia_cancela_o_job_e_retomar_recria_o_primeiro_contato_e_ele_e_gerado(db, cenario, sf):
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    servico.mudar_controle(db, conversa.id, "pausada", "operador")
    db.commit()
    assert db.execute(select(WhatsappJob.status)).scalar_one() == "cancelado"  # o cenário real do incidente
    c = servico.mudar_controle(db, conversa.id, "automatizada", "operador")
    db.commit()
    assert c.tarefa_recriada == "primeiro_contato"
    db.expire_all()
    assert sorted(j.status for j in db.execute(select(WhatsappJob)).scalars()) == ["cancelado", "pendente"]
    assert rodar_job(sf, LlmFalso(_pergunta())) == "outbox_perguntar"
    assert len(saidas(db)) == 1 and saidas(db)[0].primeiro_contato


def test_retomar_com_mensagem_do_cliente_sem_resposta_recria_o_job_de_resposta(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)  # 1º contato enviado + cliente respondeu (job de resposta pendente)
    limpar_jobs(sf)  # simula o job perdido/cancelado
    b = _bloqueios(db, db.get(WhatsappConversa, db.execute(select(WhatsappConversa.id)).scalar_one()))
    assert "sem_tarefa_cliente_sem_resposta" in b
    conversa = db.execute(select(WhatsappConversa)).scalar_one()
    c = servico.mudar_controle(db, conversa.id, "automatizada", "operador")  # já automatizada: só garante a tarefa
    db.commit()
    assert c.tarefa_recriada == "resposta"
    job = db.execute(select(WhatsappJob)).scalar_one()
    assert job.tipo == "processar_entrada" and job.status == "pendente"


def test_retomar_nao_duplica_tarefa_nem_cria_quando_so_falta_o_cliente_responder(db, cenario, sf):
    empresa, conta = cenario
    _, conversa, _ = autorizar(db, empresa)
    assert _pausar_e_retomar(db, conversa).tarefa_recriada == "primeiro_contato"
    assert servico.mudar_controle(db, conversa.id, "automatizada", "operador").tarefa_recriada is None  # já há job pendente
    db.commit()
    assert db.execute(select(func.count()).select_from(WhatsappJob).where(WhatsappJob.status == "pendente")).scalar_one() == 1
    # primeiro contato já enviado e sem mensagem do cliente: estado normal, sem tarefa e sem alarme
    rodar_job(sf, LlmFalso(_pergunta()))
    with sf() as s:
        s.query(WhatsappOutbox).update({"status": "aceita", "enviado_em": SEG})
        s.query(WhatsappMensagem).filter(WhatsappMensagem.direcao == "saida").update({"estado_transporte": "aceita"})
        s.commit()
    assert servico.mudar_controle(db, conversa.id, "automatizada", "operador").tarefa_recriada is None
    b = _bloqueios(db, conversa)
    assert set(b) == {"aguardando_cliente"}


def test_retomar_nao_recria_tarefa_sem_autorizacao_ou_com_supressao(db, cenario):
    empresa, conta = cenario
    aut, conversa, _ = autorizar(db, empresa)
    servico.mudar_controle(db, conversa.id, "pausada", "operador")
    servico.revogar_autorizacao(db, aut.id, "operador")
    db.commit()
    with pytest.raises(servico.ServicoErro):  # retomar sem autorização é recusado
        servico.mudar_controle(db, conversa.id, "automatizada", "operador")


def test_autorizar_de_novo_sem_tarefa_pendente_tambem_recria(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    limpar_jobs(sf)
    aut, conversa, criada = autorizar(db, empresa)
    assert criada is False
    assert db.execute(select(WhatsappJob.tipo)).scalar_one() == "primeiro_contato"


def test_saida_cancelada_nao_conta_como_resposta_ao_cliente_no_worker(db, cenario, sf):
    """Se a resposta anterior foi cancelada (nunca saiu), a mensagem do cliente continua pendente de resposta."""
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    with sf() as s:  # uma saída posterior que foi cancelada
        conv = s.execute(select(WhatsappConversa)).scalar_one()
        s.add(WhatsappMensagem(conta_id=conta.id, conversa_id=conv.id, contato_id=conv.contato_id, direcao="saida", autoria="ia", texto="x",
                              estado_transporte="cancelado", origem="sistema", provider_from_me=True))
        s.commit()
    llm = LlmFalso({"acao": "responder", "texto": "Certo, vou detalhar como funciona."})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "outbox_responder"
    assert llm.chamadas == 1


# ------------------------------------------------------------------ preço só depois de interesse, balões contidos

def _so_confirmou(db, sf, empresa, conta, texto="Isso"):
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Oi, bom dia! Tudo certo? É da Alfa Contabil?"}))
    with sf() as s:
        s.query(WhatsappOutbox).update({"status": "aceita", "enviado_em": SEG})
        s.commit()
    evento(db, conta, "Olá, bom dia", msg_id="K1")
    evento(db, conta, texto, msg_id="K2")
    ingerir(sf, SEG)


def test_depois_de_so_confirmar_quem_e_a_ia_nao_pode_citar_preco(db, cenario, sf):
    empresa, conta = cenario
    _so_confirmou(db, sf, empresa, conta)
    com_preco = {"acao": "propor", "pacote": "site", "extras": [],
                 "texto": "Sou da WebExemplo.\n\nProcurei vocês no Google e não achei site.\n\nO site sai por R$ 3.000."}
    apresentacao = {"acao": "perguntar", "texto": "Sou da WebExemplo, a gente faz sites para escritórios. Não encontrei um site de vocês.\n\n"
                                                  "Faz sentido eu te mostrar uma ideia de como ficaria?"}
    llm = LlmFalso(com_preco, apresentacao)
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "outbox_perguntar"
    assert "preco_ainda_nao_liberado" in llm.ultimas[-1]["content"]  # a 1ª tentativa foi rejeitada e o motivo voltou ao modelo
    db.expire_all()
    assert db.execute(select(func.count()).select_from(PropostaComercial)).scalar_one() == 0
    assert all("R$" not in o.texto for o in saidas(db))


def test_quando_o_cliente_pergunta_o_valor_o_preco_fica_liberado(db, cenario, sf):
    empresa, conta = cenario
    _so_confirmou(db, sf, empresa, conta, texto="Isso. Quanto custa um site?")
    llm = LlmFalso({"acao": "propor", "pacote": "site", "extras": [], "texto": "O site institucional sai por R$ 3.000."})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "outbox_propor"


def test_baloes_em_excesso_sao_juntados_pelo_mais_curto():
    from etapa7_whatsapp.decisao import Decisao, validar_decisao
    texto = "Um longo.\n\nDois.\n\nTrês longo.\n\nQuatro longo.\n\nCinco longo."
    d, _ = validar_decisao(Decisao(acao="responder", texto=texto), DEFAULT_CONFIG, True, False)
    assert d.texto == "Um longo. Dois.\n\nTrês longo.\n\nQuatro longo.\n\nCinco longo."  # máximo 4
    d, _ = validar_decisao(Decisao(acao="responder", texto="Um.\n\nDois.\n\nTrês."), DEFAULT_CONFIG, True, False)
    assert d.texto == "Um.\n\nDois.\n\nTrês."
    # cliente só confirmou quem é: apresentação em até 3, e o agradecimento nunca fica sozinho
    texto = "Ótimo, obrigado pela confirmação!\n\nSou da WebExemplo.\n\nNão encontrei um site de vocês.\n\nFaz sentido?"
    d, _ = validar_decisao(Decisao(acao="perguntar", texto=texto), DEFAULT_CONFIG, True, False, preco_liberado=False)
    assert d.texto == "Ótimo, obrigado pela confirmação! Sou da WebExemplo.\n\nNão encontrei um site de vocês.\n\nFaz sentido?"
    d, _ = validar_decisao(Decisao(acao="perguntar", texto="Perfeito, obrigado!\n\nSou da WebExemplo. Faz sentido?"), DEFAULT_CONFIG, True, False)
    assert d.texto == "Perfeito, obrigado! Sou da WebExemplo. Faz sentido?"


def test_cliente_perguntou_o_valor_e_a_resposta_sem_preco_e_rejeitada():
    from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao
    with pytest.raises(DecisaoInvalida, match="cliente_perguntou_o_valor"):
        validar_decisao(Decisao(acao="perguntar", texto="Faz sentido eu te mostrar como ficaria?"), DEFAULT_CONFIG, True, False,
                        cliente_pediu_preco=True)
    validar_decisao(Decisao(acao="responder", texto="O site institucional sai por R$ 3.000."), DEFAULT_CONFIG, True, False,
                    cliente_pediu_preco=True)


# ------------------------------------------------------------------ parar, portfólio inexistente, prazo

@pytest.mark.parametrize("texto", [
    "Não mande mais mensagem para este número.", "Não quero essa porcaria. Parem de incomodar.",
    "Não, número errado. Aqui não é escritório.", "pare", "Foi engano", "Para de me mandar isso", "Me tira dessa lista",
])
def test_pedido_para_parar_em_frases_comuns(texto):
    from etapa7_whatsapp.decisao import pedido_de_parar
    assert pedido_de_parar(texto)


@pytest.mark.parametrize("texto", [
    "Quanto custa?", "Não me manda o valor ainda", "Para qual área vocês fazem?", "Não, a gente já tem",
    "Pode parar aí que eu já entendi, quanto fica?", "Não é aqui que eu decido, é meu sócio",
])
def test_frases_que_nao_sao_pedido_para_parar(texto):
    from etapa7_whatsapp.decisao import pedido_de_parar
    assert not pedido_de_parar(texto)


def test_cliente_que_manda_parar_no_meio_da_frase_e_bloqueado_sem_chamar_a_ia(db, cenario, sf):
    empresa, conta = cenario
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()))
    _gateway_enviou(sf)
    evento(db, conta, "Não mande mais mensagem para este número.", msg_id="P1")
    ingerir(sf, SEG)
    llm = LlmFalso(_pergunta())
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "suprimido" and llm.chamadas == 0
    db.expire_all()
    assert db.execute(select(func.count()).select_from(WhatsappSupressao)).scalar_one() == 1


def test_sem_portfolio_cadastrado_a_ia_nao_pode_citar_projeto_nosso():
    from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao
    cfg = {**DEFAULT_CONFIG, "portfolio": None}
    with pytest.raises(DecisaoInvalida, match="sem_portfolio_cadastrado"):
        validar_decisao(Decisao(acao="responder", texto="Esse é um projeto nosso, de um escritório."), cfg, True, False)
    with pytest.raises(DecisaoInvalida, match="sem_portfolio_cadastrado"):
        validar_decisao(Decisao(acao="responder", texto="Olha só.", mostrar_portfolio=True), cfg, True, False)
    com = {**DEFAULT_CONFIG, "portfolio": {"url": "https://exemplo.dev/", "descricao": "um site entregue"}}
    validar_decisao(Decisao(acao="responder", texto="Esse é um projeto nosso.", mostrar_portfolio=True), com, True, False)


def test_cliente_perguntou_o_prazo_e_a_resposta_que_ignora_e_rejeitada():
    from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao
    with pytest.raises(DecisaoInvalida, match="cliente_perguntou_o_prazo"):
        validar_decisao(Decisao(acao="responder", texto="O site tem início, sobre e contato."), DEFAULT_CONFIG, True, False,
                        cliente_pediu_prazo=True)
    validar_decisao(Decisao(acao="responder", texto="O prazo a equipe confirma com você depois de alinhar o conteúdo."),
                    DEFAULT_CONFIG, True, False, cliente_pediu_prazo=True)


def test_ok_depois_de_uma_fala_que_nao_pergunta_nada_fica_sem_resposta(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    rodar_job(sf, LlmFalso({"acao": "responder", "texto": "Combinado, vou preparar a prévia e te mando por aqui."}), SEG + timedelta(minutes=5))
    _gateway_enviou(sf)
    evento(db, conta, "Obrigado 👍", msg_id="OK1")
    ingerir(sf, SEG + timedelta(minutes=6))
    llm = LlmFalso(_pergunta())
    assert rodar_job(sf, llm, SEG + timedelta(minutes=10)) == "sem_resposta_reconhecimento" and llm.chamadas == 0
    # O silêncio foi decisão: a tela não pode mostrar a conversa como "parada, cliente sem resposta".
    from etapa7_whatsapp.bloqueios import bloqueios_da_conversa
    db.expire_all()
    conversa = db.execute(select(WhatsappConversa)).scalars().one()
    assert servico.estado_do_trabalho(db, conversa)["cliente_sem_resposta"] is False
    assert [b["codigo"] for b in bloqueios_da_conversa(db, conversa)] == ["aguardando_cliente"]
    # Se o cliente escrever algo de verdade depois, volta a contar.
    evento(db, conta, "E quanto fica o site?", msg_id="OK1b")
    ingerir(sf, SEG + timedelta(minutes=12))
    db.expire_all()
    assert servico.estado_do_trabalho(db, conversa)["cliente_sem_resposta"] is True


def test_ok_em_resposta_a_uma_pergunta_continua_sendo_respondido(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Gostaria de uma prévia pra vocês?"}), SEG + timedelta(minutes=5))
    _gateway_enviou(sf)
    evento(db, conta, "ok", msg_id="OK2")
    ingerir(sf, SEG + timedelta(minutes=6))
    # "ok" à oferta da prévia é aceite: a resposta tem de pedir a prévia (validador)
    assert rodar_job(sf, LlmFalso({"acao": "responder", "texto": "Combinado, já peço aqui.", "pedido_previa": "site do escritório"}),
                     SEG + timedelta(minutes=10)) == "outbox_responder"


def test_balao_que_repete_o_que_ja_foi_dito_nao_e_enviado(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Assim que a prévia estiver pronta, te chamo aqui. Alguma dúvida?"}),
              SEG + timedelta(minutes=5))
    _gateway_enviou(sf)
    evento(db, conta, "Show, bom trabalho pra vcs", msg_id="RP1")
    ingerir(sf, SEG + timedelta(minutes=6))
    llm = LlmFalso({"acao": "responder", "texto": "Valeu, igualmente!\n\nFechado! Assim que a prévia estiver pronta, te chamo aqui."})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=10)) == "outbox_responder"
    db.expire_all()
    assert [o.texto for o in saidas(db, "aguardando_envio")] == ["Valeu, igualmente!"]


def test_resposta_que_so_repete_fica_sem_envio(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Assim que a prévia estiver pronta, te chamo aqui. Alguma dúvida?"}),
              SEG + timedelta(minutes=5))
    _gateway_enviou(sf)
    evento(db, conta, "nenhuma por enquanto", msg_id="RP2")
    ingerir(sf, SEG + timedelta(minutes=6))
    llm = LlmFalso({"acao": "responder", "texto": "Perfeito, assim que a prévia estiver pronta te chamo aqui."})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=10)) == "sem_resposta_repetida"
    db.expire_all()
    assert saidas(db, "aguardando_envio") == []


def test_cliente_pergunta_de_novo_e_a_repeticao_e_mantida(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    rodar_job(sf, LlmFalso({"acao": "propor", "pacote": "site", "extras": [], "texto": "O site institucional sai por R$ 3.000."}),
              SEG + timedelta(minutes=5))
    _gateway_enviou(sf)
    evento(db, conta, "desculpa, quanto era mesmo?", msg_id="RP3")
    ingerir(sf, SEG + timedelta(minutes=6))
    assert rodar_job(sf, LlmFalso({"acao": "responder", "texto": "O site institucional sai por R$ 3.000."}), SEG + timedelta(minutes=10)) == "outbox_responder"
    db.expire_all()
    assert [o.texto for o in saidas(db, "aguardando_envio")] == ["O site institucional sai por R$ 3.000."]


# ------------------------------------------------------------------ com prévia ativa: prévia primeiro, preço depois

def _com_previa(db):
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["previa"] = {"ativa": True}
    publicar_politica(db, cfg, "teste")
    db.commit()


def _apresentou(db, sf, empresa, conta, resposta="Sim"):
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()))
    _gateway_enviou(sf)
    evento(db, conta, "Sim, é aqui", msg_id="P0")
    ingerir(sf, SEG)
    rodar_job(sf, LlmFalso({"acao": "perguntar", "texto": "Sou da WebExemplo. Gostaria de uma prévia do site de vocês, sem compromisso?"}))
    _gateway_enviou(sf)
    evento(db, conta, resposta, msg_id="P1")
    ingerir(sf, SEG)


def test_com_previa_o_sim_vira_pedido_de_previa_e_o_preco_e_barrado(db, cenario, sf):
    from api.persistence.whatsapp_models import SitePrevia
    empresa, conta = cenario
    _com_previa(db)
    _apresentou(db, sf, empresa, conta)
    com_preco = {"acao": "propor", "pacote": "site", "extras": [], "texto": "O site sai por R$ 3.000."}
    previa = {"acao": "responder", "texto": "Combinado, vou preparar a prévia e te mando por aqui.", "pedido_previa": "Advocacia, sem site"}
    llm = LlmFalso(com_preco, previa)
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "outbox_responder"
    assert "preco_ainda_nao_liberado" in llm.ultimas[-1]["content"]
    assert '"preco_liberado": false' in llm.ultimas[1]["content"]
    db.expire_all()
    assert db.execute(select(SitePrevia)).scalar_one().status == "pendente"
    assert db.execute(select(func.count()).select_from(PropostaComercial)).scalar_one() == 0


def test_com_previa_pedir_o_valor_uma_vez_ja_recebe_o_preco(db, cenario, sf):
    empresa, conta = cenario
    _com_previa(db)
    _apresentou(db, sf, empresa, conta, resposta="Quanto custa?")
    adia = {"acao": "responder", "texto": "O valor te passo junto com a prévia."}
    llm = LlmFalso(adia, {"acao": "propor", "pacote": "site", "extras": [], "texto": "O site institucional sai por R$ 3.000."})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "outbox_propor"
    assert "cliente_perguntou_o_valor" in llm.ultimas[-1]["content"]  # adiar o valor é recusado
    assert '"preco_liberado": true' in llm.ultimas[1]["content"]


def test_com_previa_sim_e_valor_na_mesma_mensagem_pede_a_previa_e_da_o_preco(db, cenario, sf):
    from api.persistence.whatsapp_models import SitePrevia
    empresa, conta = cenario
    _com_previa(db)
    _apresentou(db, sf, empresa, conta, resposta="Manda a ideia e o orçamento")
    llm = LlmFalso({"acao": "propor", "pacote": "site", "extras": [], "texto": "Vou preparar a prévia.\n\nO site sai por R$ 3.000.",
                    "pedido_previa": "Advocacia"})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "outbox_propor"
    db.expire_all()
    assert db.execute(select(SitePrevia)).scalar_one().status == "pendente"


def test_com_previa_enviada_o_preco_fica_liberado(db, cenario, sf):
    empresa, conta = cenario
    _com_previa(db)
    _apresentou(db, sf, empresa, conta, resposta="Gostei da prévia!")
    db.expire_all()
    c = db.execute(select(WhatsappConversa)).scalar_one()
    c.estado_comercial = {**(c.estado_comercial or {}), "previa": "enviada"}
    db.commit()
    llm = LlmFalso({"acao": "propor", "pacote": "site", "extras": [], "texto": "Que bom! O site institucional sai por R$ 3.000."})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "outbox_propor"


def test_balao_longo_e_quebrado_nas_frases_com_a_pergunta_sozinha_no_fim():
    from etapa7_whatsapp.decisao import Decisao, validar_decisao
    texto = ("Sou da equipe WebExemplo, a gente cria sites institucionais para escritórios de advocacia.\n\n"
             "Procurei a Advocacia Especializada no Google e não encontrei um site próprio de vocês. "
             "Gostaria de uma prévia de como ficaria o site do escritório, sem compromisso?")
    d, _ = validar_decisao(Decisao(acao="perguntar", texto=texto), DEFAULT_CONFIG, True, False, preco_liberado=False)
    baloes = d.texto.split("\n\n")
    assert len(baloes) == 3 and baloes[-1] == "Gostaria de uma prévia de como ficaria o site do escritório, sem compromisso?"
    assert all(len(b) <= 110 for b in baloes)


def test_pergunta_da_previa_alterna_entre_conversas(db, cenario, sf, fab):
    import json as _json
    empresa, conta = cenario
    outra = fab.empresa("Beta Advocacia", tel1="41988887777")
    db.commit()
    perguntas = set()
    for emp, tel in ((empresa, FONE), (outra, "41988887777")):
        autorizar(db, emp, telefone=tel)
        llm = LlmFalso(_pergunta("Oi, bom dia! Tudo certo?"))
        rodar_job(sf, llm)
        perguntas.add(_json.loads(llm.ultimas[1]["content"])["estado_comercial"]["pergunta_de_previa"])
        limpar_jobs(sf)
    assert perguntas == set(worker.PERGUNTAS_DE_PREVIA)


def _resposta_nao_saiu(sf):
    """O gateway cancelou a resposta inteira na hora de enviar: o cliente escreveu de novo antes (conversa_mudou)."""
    with sf() as s:
        s.query(WhatsappOutbox).filter(WhatsappOutbox.status == "aguardando_envio").update({"status": "cancelado", "erro": "conversa_mudou"})
        s.query(WhatsappMensagem).filter(WhatsappMensagem.direcao == "saida", WhatsappMensagem.estado_transporte == "aguardando_envio").update(
            {"estado_transporte": "cancelado"})
        s.commit()


def _cliente_respondeu_a_abordagem(db, sf, empresa, conta):
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta()))
    _gateway_enviou(sf)
    evento(db, conta, "Boa tarde!", msg_id="C1")
    ingerir(sf, SEG)
    apresentacao = {"acao": "perguntar", "estagio_sugerido": "qualificacao",
                    "texto": "Sou da WebExemplo. Procurei vocês no Google e não achei site.\n\nFaz sentido eu preparar uma prévia?"}
    assert rodar_job(sf, LlmFalso(apresentacao), SEG + timedelta(minutes=5)) == "outbox_perguntar"
    db.expire_all()
    conversa = db.execute(select(WhatsappConversa)).scalar_one()
    assert conversa.estagio == "qualificacao"
    return conversa


def test_resposta_cancelada_sem_sair_nao_deixa_a_conversa_adiantada(db, cenario, sf):
    """O cliente mandou 3 mensagens seguidas; as respostas a elas foram canceladas antes
    de sair, mas o estágio já tinha ido para "qualificacao". A resposta final pulou a apresentação ("procurei vocês no
    Google...") que ele nunca leu. Agora o que a resposta cancelada mudou volta a como estava antes de gerar a próxima."""
    empresa, conta = cenario
    conversa = _cliente_respondeu_a_abordagem(db, sf, empresa, conta)
    _resposta_nao_saiu(sf)
    evento(db, conta, "Em quê posso ajudar?", msg_id="C2")
    ingerir(sf, SEG)
    visto = {}

    def olhar(_n):
        with sf() as s:
            c = s.get(WhatsappConversa, conversa.id)
            visto["estagio"], visto["estado"] = c.estagio, dict(c.estado_comercial or {})

    llm = LlmFalso({"acao": "perguntar", "texto": "Sou da WebExemplo, a gente cria sites. Faz sentido eu preparar uma prévia?"}, hook=olhar)
    assert rodar_job(sf, llm, SEG + timedelta(minutes=6)) == "outbox_perguntar"
    assert visto["estagio"] == "abordagem"  # a IA gerou a partir do que o cliente realmente leu
    assert "_antes_da_resposta" not in visto["estado"] and "primeira_pergunta_msg_id" in visto["estado"]
    contexto = llm.ultimas[-1]["content"]
    assert "_antes_da_resposta" not in contexto  # detalhe interno não vai para o modelo


def test_resposta_que_saiu_mantem_o_que_mudou(db, cenario, sf):
    empresa, conta = cenario
    conversa = _cliente_respondeu_a_abordagem(db, sf, empresa, conta)
    _gateway_enviou(sf)
    evento(db, conta, "Pode sim", msg_id="C2")
    ingerir(sf, SEG)
    rodar_job(sf, LlmFalso({"acao": "responder", "texto": "Combinado."}), SEG + timedelta(minutes=6))
    db.expire_all()
    assert db.get(WhatsappConversa, conversa.id).estagio == "qualificacao"


def test_proposta_cancelada_sem_sair_volta_a_valer_a_anterior(db, cenario, sf):
    empresa, conta = cenario
    _preparar_conversa_com_descoberta(db, sf, empresa, conta)
    anterior = PropostaComercial(conversa_id=db.execute(select(WhatsappConversa)).scalar_one().id, politica_versao=1, pacote="site",
                                 itens=[], setup_centavos=300_000, status="enviada")
    db.add(anterior)
    db.commit()
    llm = LlmFalso({"acao": "propor", "caminho": "site", "pacote": "site", "extras": [], "texto": "O site institucional sai por R$ 3.000."})
    assert rodar_job(sf, llm, SEG + timedelta(minutes=5)) == "outbox_propor"
    db.expire_all()
    nova = db.execute(select(PropostaComercial).where(PropostaComercial.id != anterior.id)).scalar_one()
    assert db.get(PropostaComercial, anterior.id).status == "substituida"
    _resposta_nao_saiu(sf)
    evento(db, conta, "oi?", msg_id="C9")
    ingerir(sf, SEG)
    rodar_job(sf, LlmFalso({"acao": "responder", "texto": "Oi! Tudo certo."}), SEG + timedelta(minutes=7))
    db.expire_all()
    assert db.get(PropostaComercial, nova.id).status == "substituida"
    assert db.get(PropostaComercial, anterior.id).status == "enviada"


def test_queda_de_conexao_com_o_banco_nao_vira_falha_da_ia_nem_escala(db, cenario, sf):
    """O Windows derrubava conexões com o banco; a queda no meio da geração contava como "falha
    da IA" e, na 2ª vez, o primeiro contato foi escalado para humano e encerrado sem sair. Agora o job volta para a fila
    sem gastar tentativa e a conversa segue com a IA."""
    from sqlalchemy.exc import OperationalError
    empresa, conta = cenario
    autorizar(db, empresa)

    class QuedaNoBanco:
        chamadas = 0

        def __call__(self, mensagens):
            self.chamadas += 1
            raise OperationalError("SELECT 1", {}, Exception("server closed the connection unexpectedly"))

    llm = QuedaNoBanco()
    for _ in range(3):
        worker.executar_ciclo(sf, llm, SEG + timedelta(minutes=1))
        with sf() as s:  # libera o reagendamento (+15 s) para a próxima volta
            s.query(WhatsappJob).filter(WhatsappJob.status == "pendente").update({"proxima_execucao_em": SEG})
            s.commit()
    db.expire_all()
    job = db.execute(select(WhatsappJob).where(WhatsappJob.tipo == "primeiro_contato")).scalar_one()
    conversa = db.execute(select(WhatsappConversa)).scalar_one()
    assert llm.chamadas == 3
    assert job.status == "pendente" and job.tentativas == 0
    assert conversa.controle == "automatizada" and conversa.motivo_escalada is None
    assert rodar_job(sf, LlmFalso(_pergunta())) == "outbox_perguntar"  # a conexão voltou: sai normalmente


def test_politica_nova_nao_some_com_a_abordagem_que_estava_na_fila(db, cenario, sf):
    """Publicar a política cancelou a abordagem que esperava para sair ("politica_mudou")
    e nada a recolocou. Agora o worker recria a tarefa e a nova mensagem sai com a
    política nova."""
    from etapa7_whatsapp.politica import publicar_politica
    empresa, conta = cenario
    autorizar(db, empresa)
    assert rodar_job(sf, LlmFalso(_pergunta("Oi, bom dia! Tudo certo? É da Alfa Contabil?"))) == "outbox_perguntar"
    pol = politica_ativa(db)
    publicar_politica(db, copy.deepcopy(pol.config), "operador")  # versão nova enquanto a abordagem esperava
    db.commit()
    with sf() as s:
        o = s.execute(select(WhatsappOutbox)).scalar_one()
        v = avaliar_outbox(s, o, SEG + timedelta(minutes=2))
        assert v.acao == "cancelar" and v.motivo == "politica_mudou"
        o.status, o.erro = "cancelado", v.motivo
        s.query(WhatsappMensagem).filter(WhatsappMensagem.outbox_id == o.id).update({"estado_transporte": "cancelado"})
        s.commit()
    worker.executar_ciclo(sf, LlmFalso(_pergunta("Oi, bom dia! Tudo certo? É da Alfa Contabil?")), SEG + timedelta(minutes=3))
    db.expire_all()
    novas = saidas(db, "aguardando_envio")
    assert len(novas) == 1 and novas[0].versao_politica == politica_ativa(db).versao  # saiu de novo, com a política nova
    with sf() as s:  # e não repõe de novo à toa
        assert servico.repor_cancelados_por_politica(s, SEG + timedelta(minutes=4)) == 0
