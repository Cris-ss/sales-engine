"""Preço igual ao da estratégia (R$ 1.994 / R$ 1.900 no Pix / 50% de entrada / 3x / R$ 100 de manutenção), portfólio anexado pelo
sistema e prévia do site: pedida na conversa, gerada pelo Claude Code, aprovada por você, enviada com atraso."""

from __future__ import annotations

import copy
import json
import subprocess
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from api.persistence.whatsapp_models import PropostaComercial, SitePrevia, WhatsappConversa, WhatsappMensagem, WhatsappOutbox
from etapa7_whatsapp import previas, servico
from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao
from etapa7_whatsapp.politica import DEFAULT_CONFIG, politica_ativa, publicar_politica
from tests.etapa7.test_copiloto import _sug, copiloto  # noqa: F401
from tests.etapa7.test_whatsapp import SEG, LlmFalso, _pergunta, autorizar, cenario, evento, ingerir, rodar_job, saidas, sf  # noqa: F401

PORTFOLIO = "https://exemplo-advogado.pages.dev"
HTML_OK = "<!DOCTYPE html><html><head><style>body{font-family:sans-serif}</style></head><body>" + ("<p>Prévia</p>" * 300) + "</body></html>"


def config_estrategia(base: dict | None = None) -> dict:
    cfg = copy.deepcopy(base or DEFAULT_CONFIG)
    site = cfg["pacotes"]["site"]
    site.update({"setup_centavos": 199_400, "piso_setup_centavos": 190_000, "preco_pix_centavos": 190_000,
                 "manutencao_mensal_centavos": 10_000, "manutencao_inclui": "hospedagem, suporte e ajustes do dia a dia",
                 "inclusos": ["domínio", "hospedagem do 1º ano", "SEO", "Google Meu Negócio", "blog", "botão de WhatsApp"],
                 "pagamento": {"entrada_pct": 50, "parcelas_cartao": 3}})
    cfg["portfolio"] = {"url": PORTFOLIO, "descricao": "site de um advogado"}
    cfg["previa"] = {"ativa": True, "atraso_min": [40, 90]}
    return cfg


def _publicar_estrategia(db):
    publicar_politica(db, config_estrategia(politica_ativa(db).config), "teste")
    db.commit()


def _conversa_com_descoberta(db, sf, empresa, conta):
    autorizar(db, empresa)
    rodar_job(sf, LlmFalso(_pergunta("Vocês atendem quais especialidades?")))
    for s in _sug(db):
        servico.confirmar_sugestao(db, s.id, "operador", agora=SEG)
    db.commit()
    evento(db, conta, "Clínico geral e implante. Não temos site.", msg_id="R1")
    ingerir(sf, SEG + timedelta(minutes=2))


# ------------------------------------------------------------------ preço e condições

@pytest.mark.parametrize("texto", [
    "O site fica R$ 1.994. No Pix sai por R$ 1.900, à vista ou 50% de entrada e 50% na entrega.",
    "No cartão, em até 3x sem juros. A manutenção fica R$ 100/mês, opcional.",
])
def test_condicoes_da_estrategia_passam_na_validacao(texto):
    d, _ = validar_decisao(Decisao(acao="responder", texto=texto), config_estrategia(), descoberta_ok=True, proposta_vigente=False)
    assert d.acao == "responder"


@pytest.mark.parametrize("texto, motivo", [
    ("Pra você faço por R$ 1.800.", "valor_citado_fora_da_politica"),
    ("Dá pra pagar 30% de entrada.", "percentual_fora_da_politica"),
    ("Olha nosso trabalho em https://qualquer.site", "texto_com_link"),
    ("Veja em exemplo.com.br", "texto_com_link"),
])
def test_o_que_nao_esta_na_politica_continua_barrado(texto, motivo):
    with pytest.raises(DecisaoInvalida, match=motivo):
        validar_decisao(Decisao(acao="responder", texto=texto), config_estrategia(), descoberta_ok=True, proposta_vigente=False)


def test_primeira_proposta_pode_citar_pix_e_manutencao():
    d = Decisao(acao="propor", pacote="site", texto="O site fica R$ 1.994, ou R$ 1.900 no Pix. Manutenção opcional de R$ 100/mês.")
    _, orc = validar_decisao(d, config_estrategia(), descoberta_ok=True, proposta_vigente=False, primeira_proposta=True)
    assert orc.setup_centavos == 199_400


def test_pix_depois_do_aceite_usa_o_preco_no_pix_e_mostra_a_entrada():
    cfg = {**config_estrategia(), "pix": {"chave": "chave-teste", "tipo": "chave aleatória", "titular": "Fulano"}}
    baloes = servico.baloes_pix(cfg, SimpleNamespace(pacote="site", setup_centavos=199_400, itens=[]))
    assert baloes[0].startswith("Pra seguir, o pagamento é por Pix. No Pix fica R$ 1.900: pode ser à vista, ou 50% de entrada (R$ 950)")
    assert baloes[1] == "chave-teste"


def _so_na_entrega():
    cfg = {**config_estrategia(), "pix": {"chave": "chave-teste", "tipo": "chave aleatória", "titular": "Fulano"}}
    cfg["pacotes"]["site"]["pagamento"] = {"so_na_entrega": True, "parcelas_cartao": 3}
    return cfg


def test_pagamento_so_na_entrega_nao_manda_pix_no_aceite():
    baloes = servico.baloes_pix(_so_na_entrega(), SimpleNamespace(pacote="site", setup_centavos=199_400, itens=[]))
    assert baloes == [servico.MSG_PAGAMENTO_NA_ENTREGA]
    assert "chave-teste" not in " ".join(baloes) and "entrada" not in " ".join(baloes).lower()


def test_pagamento_so_na_entrega_entra_no_roteiro_sem_falar_de_entrada():
    from etapa7_whatsapp.roteiro import texto_sistema
    prompt = texto_sistema(_so_na_entrega(), "WebExemplo", "Ana")
    assert "Pagamento só na entrega" in prompt and "Entrada de" not in prompt
    # 50% deixa de ser percentual que a IA pode citar
    with pytest.raises(DecisaoInvalida):
        validar_decisao(Decisao(acao="responder", texto="Dá pra fazer 50% agora e 50% na entrega."), _so_na_entrega(),
                        descoberta_ok=True, proposta_vigente=False)


def test_so_na_entrega_nao_combina_com_entrada():
    from etapa7_whatsapp.politica import validar_config
    cfg = config_estrategia()
    cfg["pacotes"]["site"]["pagamento"] = {"so_na_entrega": True, "entrada_pct": 50}
    with pytest.raises(ValueError, match="entrada"):
        validar_config(cfg)


def test_politica_recusa_condicoes_incoerentes():
    cfg = config_estrategia()
    cfg["pacotes"]["site"]["preco_pix_centavos"] = 240_000  # Pix mais caro que o preço cheio
    with pytest.raises(ValueError, match="preco_pix"):
        from etapa7_whatsapp.politica import validar_config
        validar_config(cfg)


# ------------------------------------------------------------------ portfólio e pedido da prévia (na conversa)

def test_portfolio_e_anexado_pelo_sistema_uma_vez_so(db, copiloto, sf):
    empresa, conta = copiloto
    _publicar_estrategia(db)
    _conversa_com_descoberta(db, sf, empresa, conta)
    rodar_job(sf, LlmFalso({"acao": "responder", "mostrar_portfolio": True, "texto": "Esse é um projeto nosso, de um advogado."}),
              SEG + timedelta(minutes=3))
    assert [s.texto for s in _sug(db)] == ["Esse é um projeto nosso, de um advogado.", PORTFOLIO]
    for s in _sug(db):
        servico.confirmar_sugestao(db, s.id, "operador", agora=SEG)
    db.commit()
    evento(db, conta, "Legal!", msg_id="R2")
    ingerir(sf, SEG + timedelta(minutes=5))
    rodar_job(sf, LlmFalso({"acao": "responder", "mostrar_portfolio": True, "texto": "Que bom que gostou."}), SEG + timedelta(minutes=6))
    assert [s.texto for s in _sug(db)] == ["Que bom que gostou."]  # já mostrado: não repete o link


def test_cliente_aceita_a_previa_e_o_pedido_e_registrado_com_atraso(db, copiloto, sf):
    empresa, conta = copiloto
    _publicar_estrategia(db)
    _conversa_com_descoberta(db, sf, empresa, conta)
    t = SEG + timedelta(minutes=3)
    decisao = {"acao": "responder", "texto": "Combinado, vou preparar e te mando por aqui.",
               "pedido_previa": "Clínica odontológica em Brasília; clínico geral e implante; sem site."}
    rodar_job(sf, LlmFalso(decisao), t)
    db.expire_all()
    p = db.execute(select(SitePrevia)).scalar_one()
    assert p.status == "pendente" and "implante" in p.briefing
    assert timedelta(minutes=40) <= p.enviar_apos - (t + timedelta(minutes=1)) <= timedelta(minutes=90)
    assert db.execute(select(WhatsappConversa)).scalar_one().estado_comercial["previa"] == "pedida"


def test_sem_previa_ativa_na_politica_o_pedido_e_ignorado(db, copiloto, sf):
    empresa, conta = copiloto
    _conversa_com_descoberta(db, sf, empresa, conta)  # política padrão: prévia desligada
    rodar_job(sf, LlmFalso({"acao": "responder", "texto": "Ok.", "pedido_previa": "algo"}), SEG + timedelta(minutes=3))
    assert db.execute(select(SitePrevia)).first() is None


# ------------------------------------------------------------------ geração, aprovação e envio

def _previa(db, sf, copiloto):
    empresa, conta = copiloto
    _publicar_estrategia(db)
    _, conversa, _ = autorizar(db, empresa)
    p = previas.solicitar(db, conversa, "Clínica em Brasília; implante.", SEG, aleatorio=lambda: 0.0)
    db.commit()
    return p, conversa


def test_gera_valida_e_fica_pronta_aguardando_voce(db, copiloto, sf):
    p, _ = _previa(db, sf, copiloto)
    prompts = []
    assert previas.processar_proxima(sf, lambda prompt: prompts.append(prompt) or HTML_OK, SEG) == "pronta"
    db.expire_all()
    p = db.get(SitePrevia, p.id)
    assert p.status == "pronta" and p.html == HTML_OK
    assert "implante" in prompts[0] and "DADOS" in prompts[0] and "Não invente telefone" in prompts[0]


@pytest.mark.parametrize("html_ruim", ["<p>sem html completo</p>", HTML_OK.replace("<head>", '<head><script src="https://x.js"></script>')])
def test_html_invalido_tenta_de_novo_e_depois_vira_erro(db, copiloto, sf, html_ruim):
    p, _ = _previa(db, sf, copiloto)
    for _ in range(previas.MAX_TENTATIVAS):
        assert previas.processar_proxima(sf, lambda prompt: html_ruim, SEG) == "erro"
    db.expire_all()
    assert db.get(SitePrevia, p.id).status == "erro"
    assert previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG) == "vazio"  # não fica em loop


def test_aprovar_publica_e_envia_so_depois_do_atraso(db, copiloto, sf):
    p, conversa = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    publicados = []
    previas.aprovar(db, p.id, "operador", lambda paginas: publicados.append(paginas) or "https://previas.teste.workers.dev")
    db.commit()
    [slug_publicado] = publicados[0]
    assert slug_publicado.endswith(f"-{p.id}") and db.get(SitePrevia, p.id).url == f"https://previas.teste.workers.dev/{slug_publicado}/"
    assert previas.enviar_aprovadas(db, SEG + timedelta(minutes=39)) == 0  # atraso proposital (40 min neste teste)
    assert previas.enviar_aprovadas(db, SEG + timedelta(minutes=41)) == 1
    db.commit()
    textos = [s.texto for s in _sug(db)]
    assert textos[0] == "Prontinho, fiz uma prévia do site de vocês:" and textos[1].startswith("https://previas.teste.workers.dev/")
    assert db.get(SitePrevia, p.id).status == "enviada"


def test_nada_vai_ao_cliente_sem_aprovacao(db, copiloto, sf):
    p, _ = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    assert previas.enviar_aprovadas(db, SEG + timedelta(days=2)) == 0  # pronta, mas não aprovada
    assert _sug(db) == []


def test_refazer_volta_para_a_fila_com_as_suas_instrucoes(db, copiloto, sf):
    p, _ = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    previas.refazer(db, p.id, "cores mais sóbrias, destacar implantes", "operador")
    db.commit()
    prompts = []
    previas.processar_proxima(sf, lambda prompt: prompts.append(prompt) or HTML_OK, SEG)
    assert "cores mais sóbrias" in prompts[0]


def test_previa_com_erro_pode_tentar_de_novo_sem_instrucoes(db, copiloto, sf):
    p, _ = _previa(db, sf, copiloto)
    def falha(prompt):
        raise previas.PreviaErro("login expirou")
    for _ in range(3):
        previas.processar_proxima(sf, falha, SEG)
    db.expire_all()
    assert db.get(SitePrevia, p.id).status == "erro"
    previas.refazer(db, p.id, "", "operador")
    db.commit()
    assert db.get(SitePrevia, p.id).status == "pendente"
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    db.expire_all()
    assert db.get(SitePrevia, p.id).status == "pronta"


def _falhar_3x(sf):
    def falha(prompt):
        raise previas.PreviaErro("login expirou")
    for _ in range(3):
        previas.processar_proxima(sf, falha, SEG)


def test_previa_com_erro_nao_e_duplicada_por_novo_pedido(db, copiloto, sf):
    """A 1ª falhou 3x (login expirado), o cliente respondeu e a IA pediu de novo -> virou duas."""
    p, conversa = _previa(db, sf, copiloto)
    _falhar_3x(sf)
    db.expire_all()
    assert db.get(SitePrevia, p.id).status == "erro"
    assert previas.solicitar(db, conversa, "foco em assessoria para empresas", SEG) is None
    db.commit()
    assert db.query(SitePrevia).filter_by(conversa_id=conversa.id).count() == 1


def _segunda_pronta(db, conversa):
    outra = SitePrevia(conversa_id=conversa.id, empresa_id=conversa.empresa_id, briefing="x", status="pronta", html=HTML_OK,
                       enviar_apos=SEG)
    db.add(outra)
    db.commit()
    return outra


def test_nao_aprova_segunda_previa_da_mesma_conversa(db, copiloto, sf):
    p, conversa = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    previas.aprovar(db, p.id, "operador", lambda paginas: "https://x.workers.dev")
    db.commit()
    outra = _segunda_pronta(db, conversa)
    with pytest.raises(servico.ServicoErro, match="dois links"):
        previas.aprovar(db, outra.id, "operador", lambda paginas: "https://x.workers.dev")
    # tirando a primeira do ar, a segunda pode ser aprovada no lugar dela
    previas.desativar(db, p.id, "operador", lambda paginas: "https://x.workers.dev")
    db.commit()
    previas.aprovar(db, outra.id, "operador", lambda paginas: "https://x.workers.dev")


def test_segunda_previa_aprovada_nunca_sai_se_o_cliente_ja_recebeu_uma(db, copiloto, sf):
    p, conversa = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    previas.aprovar(db, p.id, "operador", lambda paginas: "https://x.workers.dev")
    db.commit()
    assert previas.enviar_aprovadas(db, SEG + timedelta(days=1)) == 1
    db.commit()
    outra = _segunda_pronta(db, conversa)
    outra.status, outra.url = "aprovada", "https://x.workers.dev/outra/"  # aprovada por fora da trava (dado antigo)
    db.commit()
    assert previas.enviar_aprovadas(db, SEG + timedelta(days=2)) == 0
    assert db.get(SitePrevia, outra.id).status == "aprovada"


def test_refazer_previa_pronta_ainda_exige_instrucoes(db, copiloto, sf):
    p, _ = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    with pytest.raises(servico.ServicoErro, match="o que mudar"):
        previas.refazer(db, p.id, "  ", "operador")


def test_publicacao_sem_cloudflare_configurado_falha_sem_aprovar(db, copiloto, sf, monkeypatch):
    p, _ = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    with pytest.raises(servico.ServicoErro, match="Cloudflare"):
        previas.aprovar(db, p.id, "operador", previas.publicar_cloudflare)
    db.rollback()
    assert db.get(SitePrevia, p.id).status == "pronta"


def test_envio_no_automatico_vira_baloes_na_fila_de_saida(db, cenario, sf):
    empresa, _ = cenario
    _publicar_estrategia(db)
    _, conversa, _ = autorizar(db, empresa)
    p = previas.solicitar(db, conversa, "briefing", SEG, aleatorio=lambda: 0.0)
    db.commit()
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    previas.aprovar(db, p.id, "operador", lambda paginas: "https://x.workers.dev")
    previas.enviar_aprovadas(db, SEG + timedelta(hours=1))
    db.commit()
    textos = [o.texto for o in saidas(db) if o.texto != "Vocês já têm site? Como estão atendendo quem chama no WhatsApp hoje?"]
    assert textos[:2] == ["Prontinho, fiz uma prévia do site de vocês:", db.get(SitePrevia, p.id).url]


def _previa_no_automatico(db, empresa, sf, **pacote):
    _publicar_estrategia(db)
    if pacote:
        cfg = copy.deepcopy(politica_ativa(db).config)
        cfg["pacotes"]["site"].update(pacote)
        publicar_politica(db, cfg, "teste")
    _, conversa, _ = autorizar(db, empresa)
    p = previas.solicitar(db, conversa, "briefing", SEG, aleatorio=lambda: 0.0)
    db.commit()
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    previas.aprovar(db, p.id, "operador", lambda paginas: "https://x.workers.dev")
    db.commit()
    return p, conversa


def _enviar(db, p):
    assert previas.enviar_aprovadas(db, SEG + timedelta(hours=1)) == 1
    db.commit()
    db.expire_all()
    todas = saidas(db)
    k = next(i for i, o in enumerate(todas) if o.texto == p.url)
    return todas[k - 1:]


def test_o_valor_sai_logo_depois_da_previa_com_o_preco_da_politica(db, cenario, sf):
    empresa, _ = cenario
    p, conversa = _previa_no_automatico(db, empresa, sf, setup_centavos=50_000, preco_pix_centavos=50_000, piso_setup_centavos=45_000,
                                        pagamento={"so_na_entrega": True, "parcelas_cartao": 3})
    outs = _enviar(db, p)
    assert [o.texto for o in outs[3:]] == [
        "O site completo sai por R$ 500, já com domínio, hospedagem do 1º ano, SEO, Google Meu Negócio, blog e botão de WhatsApp.",
        "Você só paga no final, com o site pronto. O que achou?"]
    assert len({o.grupo for o in outs}) == 1 and [o.parte for o in outs] == [1, 2, 3, 4, 5]  # mesma resposta, em ordem
    prop = db.execute(select(PropostaComercial).where(PropostaComercial.status == "enviada")).scalar_one()
    assert (prop.setup_centavos, prop.pacote) == (50_000, "site")  # "fechado" tem o que aceitar
    assert db.get(WhatsappConversa, conversa.id).estagio == "proposta"


def test_valor_depois_da_previa_respeita_proposta_com_desconto(db, cenario, sf):
    empresa, _ = cenario
    p, conversa = _previa_no_automatico(db, empresa, sf)
    db.add(PropostaComercial(conversa_id=conversa.id, politica_versao=politica_ativa(db).versao, pacote="site", itens=[], setup_centavos=190_000,
                             mensalidade_centavos=0, desconto_pct=500, status="enviada"))
    db.commit()
    assert "R$ 1.900" in _enviar(db, p)[3].texto
    assert db.execute(select(func.count()).select_from(PropostaComercial)).scalar_one() == 1


def test_proposta_antiga_mais_cara_e_trocada_pelo_preco_atual(db, cenario, sf):
    empresa, _ = cenario
    p, conversa = _previa_no_automatico(db, empresa, sf)
    db.add(PropostaComercial(conversa_id=conversa.id, politica_versao=politica_ativa(db).versao, pacote="site", itens=[], setup_centavos=300_000,
                             mensalidade_centavos=0, desconto_pct=0, status="enviada"))
    db.commit()
    assert "R$ 1.994" in _enviar(db, p)[3].texto
    assert db.execute(select(PropostaComercial.setup_centavos).where(PropostaComercial.status == "enviada")).scalars().all() == [199_400]


@pytest.mark.parametrize("valor_saiu", [True, False])
def test_cliente_escreve_no_meio_do_envio_o_valor_cancelado_volta_na_resposta(db, cenario, sf, valor_saiu):
    empresa, conta = cenario
    p, conversa = _previa_no_automatico(db, empresa, sf)
    outs = _enviar(db, p)
    for k, o in enumerate(outs):
        o.status = "entregue" if k < (5 if valor_saiu else 2) else "cancelado"
        db.get(WhatsappMensagem, o.mensagem_id).estado_transporte = o.status
    db.commit()
    evento(db, conta, "Ficou muito bom!", msg_id="V1")
    ingerir(sf, SEG + timedelta(hours=1, minutes=1))
    resposta = ({"acao": "responder", "texto": "Que bom que gostou! Ficou alguma dúvida?"} if valor_saiu else
                {"acao": "propor", "pacote": "site", "extras": [], "texto": "Que bom! O site completo sai por R$ 1.994. O que achou?"})
    llm = LlmFalso(resposta)
    assert rodar_job(sf, llm, SEG + timedelta(hours=1, minutes=5)).startswith("outbox_")
    contexto = llm.ultimas[1]["content"]
    assert ("falta_dizer_o_valor" in contexto) is (not valor_saiu)
    db.expire_all()
    assert "falta_dizer_o_valor" not in db.get(WhatsappConversa, conversa.id).estado_comercial  # já dito
    assert len(db.execute(select(PropostaComercial).where(PropostaComercial.status == "enviada")).scalars().all()) == 1


def test_no_copiloto_o_valor_vai_na_sugestao_e_so_vira_proposta_ao_confirmar(db, copiloto, sf):
    p, conversa = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    previas.aprovar(db, p.id, "operador", lambda paginas: "https://x.workers.dev")
    db.commit()
    previas.enviar_aprovadas(db, SEG + timedelta(days=1))
    db.commit()
    sugestoes = [s for s in _sug(db) if s.estado_transporte == "sugerida"]
    assert len(sugestoes) == 5 and "R$" in sugestoes[3].texto
    assert db.execute(select(PropostaComercial.status)).scalars().all() == ["sugerida"]
    for s in sugestoes:
        servico.confirmar_sugestao(db, s.id, "operador", agora=SEG + timedelta(days=1))
    assert db.execute(select(PropostaComercial.status)).scalars().all() == ["enviada"]


def test_depois_de_uma_previa_enviada_nao_se_pede_outra(db, cenario, sf):
    empresa, _ = cenario
    _publicar_estrategia(db)
    _, conversa, _ = autorizar(db, empresa)
    p = previas.solicitar(db, conversa, "briefing", SEG, aleatorio=lambda: 0.0)
    db.commit()
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    previas.aprovar(db, p.id, "operador", lambda paginas: "https://x.workers.dev")
    previas.enviar_aprovadas(db, SEG + timedelta(hours=1))
    db.commit()
    assert previas.solicitar(db, conversa, "quero outra versão", SEG + timedelta(hours=2)) is None
    assert db.execute(select(func.count()).select_from(SitePrevia)).scalar_one() == 1

# ------------------------------------------------------------------ Claude Code (assinatura, nunca API paga)

def test_claude_code_e_chamado_sem_chave_de_api_e_sem_janela(monkeypatch):
    chamado = {}

    def falso_run(args, **kw):
        chamado.update(args=args, **kw)
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps({"is_error": False, "result": "Aqui está:\n" + HTML_OK}), stderr="")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "nao-pode-vazar")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "nem-esta")
    monkeypatch.setattr(previas, "_executavel_claude", lambda: "claude")
    monkeypatch.setattr(previas.subprocess, "run", falso_run)
    assert previas.gerar_com_claude_code("PROMPT") == HTML_OK  # texto antes do HTML é descartado
    assert "ANTHROPIC_API_KEY" not in chamado["env"] and "ANTHROPIC_AUTH_TOKEN" not in chamado["env"]
    assert chamado["args"][chamado["args"].index("--model") + 1] == "claude-opus-5-5"
    assert chamado["input"] == "PROMPT"


# ------------------------------------------------------------------ API

def test_api_html_isolado_e_aprovacao(client, db, copiloto, sf, monkeypatch):
    p, _ = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    r = client.get(f"/api/v1/whatsapp/previas/{p.id}/html")
    csp = r.headers["content-security-policy"].split()
    assert r.status_code == 200 and csp[0] == "sandbox"
    # Os scripts da prévia rodam (fotos, feixes, animações: como no site publicado), mas isolados do painel:
    # sem allow-same-origin (não leem cookies nem chamam a API) e sem allow-forms.
    assert "allow-scripts" in csp and "allow-same-origin" not in csp and "allow-forms" not in csp
    monkeypatch.setattr(previas, "publicar_cloudflare", lambda paginas: "https://y.workers.dev")
    r = client.post(f"/api/v1/whatsapp/previas/{p.id}/aprovar")
    assert r.status_code == 200 and r.json()["status"] == "aprovada" and r.json()["url"].startswith("https://y.workers.dev/")
    assert client.get("/api/v1/whatsapp/previas").json()[0]["status"] == "aprovada"


def test_aprovar_outra_previa_mantem_as_ja_publicadas_no_mesmo_endereco(db, copiloto, sf, fab):
    p1, _ = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    previas.aprovar(db, p1.id, "operador", lambda paginas: "https://previas.teste.workers.dev")
    db.commit()
    url1 = db.get(SitePrevia, p1.id).url
    outra = fab.empresa("Outra Clinica", tel1="41991110077", validacao=False)
    db.commit()
    _, conversa2, _ = autorizar(db, outra, telefone="41991110077")
    p2 = previas.solicitar(db, conversa2, "outra", SEG, aleatorio=lambda: 0.0)
    db.commit()
    previas.processar_proxima(sf, lambda prompt: HTML_OK.replace("Prévia", "Outra"), SEG)
    vistas = []
    previas.aprovar(db, p2.id, "operador", lambda paginas: vistas.append(dict(paginas)) or "https://previas.teste.workers.dev")
    db.commit()
    slug1 = url1.rstrip("/").rsplit("/", 1)[-1]
    assert slug1 in vistas[0] and len(vistas[0]) == 2  # a primeira continua no site
    assert db.get(SitePrevia, p1.id).url == url1      # e no mesmo endereço


def test_publicador_monta_um_site_com_uma_pasta_por_previa_e_sem_indexacao(monkeypatch, tmp_path):
    vistos = {}

    def falso_run(args, cwd=None, **kw):
        from pathlib import Path
        base = Path(cwd)
        vistos["config"] = json.loads((base / "wrangler.jsonc").read_text(encoding="utf-8"))
        vistos["arquivos"] = sorted(str(p.relative_to(base / "public")).replace("\\", "/") for p in (base / "public").rglob("*") if p.is_file())
        vistos["headers"] = (base / "public" / "_headers").read_text(encoding="utf-8")
        vistos["args"] = args
        return subprocess.CompletedProcess(args, 0, stdout="Deployed previas triggers\n  https://previas.fulano.workers.dev\n", stderr="")

    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "t")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a")
    monkeypatch.setattr(previas.subprocess, "run", falso_run)
    base = previas.publicar_cloudflare({"clinica-a-1": HTML_OK, "clinica-b-2": HTML_OK})
    assert base == "https://previas.fulano.workers.dev"
    assert vistos["arquivos"] == ["_headers", "clinica-a-1/index.html", "clinica-b-2/index.html", "index.html"]
    assert "noindex" in vistos["headers"] and vistos["config"]["assets"]["directory"] == "./public"
    assert vistos["args"][-1] == "deploy" and any("wrangler@" in a for a in vistos["args"])


def test_direcao_visual_da_politica_vai_no_pedido_so_quando_configurada(db, copiloto, sf):
    p, _ = _previa(db, sf, copiloto)
    assert "DIREÇÃO VISUAL" not in previas.montar_prompt(db, p)
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["previa"]["estilo"] = "editorial minimalista, fundo creme, serifada, acento terracota"
    publicar_politica(db, cfg, "teste")
    db.commit()
    prompt = previas.montar_prompt(db, p)
    assert "DIREÇÃO VISUAL" in prompt and "acento terracota" in prompt and "não copie nenhum site" in prompt


def test_com_catalogo_cada_previa_recebe_o_estilo_do_seu_perfil(db, copiloto, sf):
    p, _ = _previa(db, sf, copiloto)  # contabilidade, sem área reconhecível: estilo comum do nicho
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["previa"] = {**cfg["previa"], "estilo": "texto antigo", "estilos": True}
    publicar_politica(db, cfg, "teste")
    db.commit()
    nome, direcao, motivo = previas.estilo_escolhido(db, p)
    prompt = previas.montar_prompt(db, p)
    assert direcao in prompt and "texto antigo" not in prompt and nome.upper() in prompt
    assert motivo == "sem perfil claro: estilo comum do nicho"
    p.instrucoes_operador = "refaz em preto e dourado"  # ajuste do operador pedindo cor muda o estilo
    db.commit()
    assert previas.estilo_escolhido(db, p)[0] in ("Preto e ouro", "Noturno e dourado")


REF_FALSA = {"url": "https://escritorio-exemplo.com/", "nome": "Escritório Exemplo", "titulo": "Exemplo", "motivo": "sóbrio",
             "cores": [("#0c3751", 40), ("#fcd673", 12), ("#ffffff", 90)], "fontes": ["Roboto Slab", "Poppins"],
             "raios": ["4px"], "secoes": ["h1: Título qualquer", "h2: Áreas"]}


def _liga_referencias(db, p):
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["previa"] = {**cfg["previa"], "estilos": True, "referencias_web": True}
    publicar_politica(db, cfg, "teste")
    db.add(SitePrevia(conversa_id=p.conversa_id, briefing="x", status="descartada", referencia_url="https://ja-usado.com/"))
    db.commit()


def test_referencia_da_web_entra_no_prompt_fica_registrada_e_nao_repete(db, copiloto, sf):
    p, _ = _previa(db, sf, copiloto)
    _liga_referencias(db, p)
    chamadas, prompts = [], []
    achar = lambda **ctx: chamadas.append(ctx) or REF_FALSA
    assert previas.processar_proxima(sf, lambda prompt: prompts.append(prompt) or HTML_OK, SEG, achar_referencia=achar) == "pronta"
    assert chamadas[0]["usadas"] == ["https://ja-usado.com/"] and chamadas[0]["atual"] is None and "implante" in chamadas[0]["perfil"]
    assert "REFERÊNCIA VISUAL" in prompts[0] and "#0c3751 (40x)" in prompts[0] and "Roboto Slab" in prompts[0]
    assert "DIREÇÃO VISUAL (siga" not in prompts[0]  # o catálogo não briga com a referência
    db.expire_all()
    p = db.get(SitePrevia, p.id)
    assert (p.referencia_url, p.referencia_nome) == ("https://escritorio-exemplo.com/", "Escritório Exemplo")
    assert "escritorio-exemplo" not in p.html
    # refazer mantém a referência; ajuste pedindo outro visual libera uma nova
    assert previas.contexto_referencia(db, p)["atual"] == "https://escritorio-exemplo.com/"
    p.instrucoes_operador = "muda o estilo, quero cores mais claras"
    db.commit()
    assert previas.contexto_referencia(db, p)["atual"] is None


def test_referencia_que_falha_cai_no_catalogo(db, copiloto, sf):
    p, _ = _previa(db, sf, copiloto)
    _liga_referencias(db, p)
    prompts = []
    assert previas.processar_proxima(sf, lambda prompt: prompts.append(prompt) or HTML_OK, SEG, achar_referencia=lambda **c: None) == "pronta"
    assert "DIREÇÃO VISUAL (siga" in prompts[0] and "REFERÊNCIA VISUAL" not in prompts[0]
    db.expire_all()
    assert db.get(SitePrevia, p.id).referencia_url is None


def test_sem_referencias_web_nao_pesquisa(db, copiloto, sf):
    _previa(db, sf, copiloto)
    def nao_chamar(**c):
        raise AssertionError("não devia pesquisar")
    assert previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG, achar_referencia=nao_chamar) == "pronta"


@pytest.mark.parametrize("nicho_das_fotos,usa_fotos", [("contabilidade", True), ("advocacia", False)])
def test_fotos_de_ambiente_so_entram_no_nicho_cadastrado(db, copiloto, sf, nicho_das_fotos, usa_fotos):
    p, _ = _previa(db, sf, copiloto)  # empresa do teste é de contabilidade
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["previa"] = {**cfg["previa"], "fotos_fundo": {nicho_das_fotos: ["https://images.unsplash.com/photo-123-abc"]}}
    publicar_politica(db, cfg, "teste")
    db.commit()
    prompts = []
    previas.processar_proxima(sf, lambda prompt: prompts.append(prompt) or HTML_OK, SEG)
    assert ("https://images.unsplash.com/photo-123-abc?w=1920" in prompts[0]) is usa_fotos
    assert ("Sem fotos reais" in prompts[0]) is not usa_fotos
    assert "Sua foto aqui" in prompts[0]  # pessoas/equipe nunca viram foto de banco


# ------------------------------------------------------------------ desativar / reativar / excluir

def _aprovada(db, sf, copiloto, publicados):
    p, conversa = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    previas.aprovar(db, p.id, "operador", lambda paginas: publicados.append(dict(paginas)) or "https://previas.teste.workers.dev")
    db.commit()
    return db.get(SitePrevia, p.id), conversa


def test_desativar_tira_do_ar_mantem_na_lista_e_reativar_volta_no_mesmo_link(db, copiloto, sf):
    publicados = []
    p, _ = _aprovada(db, sf, copiloto, publicados)
    previas.enviar_aprovadas(db, SEG + timedelta(hours=2))
    db.commit()
    url, slug = p.url, p.url.rstrip("/").rsplit("/", 1)[-1]

    previas.desativar(db, p.id, "operador", lambda paginas: publicados.append(dict(paginas)) or "x")
    db.commit()
    assert slug not in publicados[-1]                                       # o site foi republicado sem ela
    p = db.get(SitePrevia, p.id)
    assert p.status == "enviada" and p.fora_do_ar_em is not None and p.url == url

    previas.reativar(db, p.id, "operador", lambda paginas: publicados.append(dict(paginas)) or "x")
    db.commit()
    assert publicados[-1][slug] == HTML_OK and db.get(SitePrevia, p.id).fora_do_ar_em is None and db.get(SitePrevia, p.id).url == url


def test_aprovada_e_desativada_antes_de_sair_nao_e_enviada_ao_cliente(db, copiloto, sf):
    p, _ = _aprovada(db, sf, copiloto, [])
    previas.desativar(db, p.id, "operador", lambda paginas: "x")
    db.commit()
    assert previas.enviar_aprovadas(db, SEG + timedelta(days=1)) == 0 and _sug(db) == []
    previas.reativar(db, p.id, "operador", lambda paginas: "x")
    db.commit()
    assert previas.enviar_aprovadas(db, SEG + timedelta(days=1)) == 1        # reativada: segue o fluxo normal


def test_desativar_quando_a_publicacao_falha_nao_muda_nada(db, copiloto, sf):
    p, _ = _aprovada(db, sf, copiloto, [])

    def falha(paginas):
        raise previas.PreviaErro("Cloudflare fora")

    with pytest.raises(servico.ServicoErro) as e:
        previas.desativar(db, p.id, "operador", falha)
    assert e.value.codigo == "publicacao_falhou"
    db.rollback()
    assert db.get(SitePrevia, p.id).fora_do_ar_em is None


def test_excluir_tira_do_ar_guarda_no_portfolio_e_some_da_lista(db, copiloto, sf, client, monkeypatch, tmp_path):
    publicados = []
    p, conversa = _aprovada(db, sf, copiloto, publicados)
    previas.enviar_aprovadas(db, SEG + timedelta(hours=2))
    db.commit()
    slug = p.url.rstrip("/").rsplit("/", 1)[-1]
    (tmp_path / "README.md").write_text("# Portfólio\n\n| Pasta | Origem | Guardada em | Observações |\n|---|---|---|---|\n\nRodapé.\n", encoding="utf-8")
    monkeypatch.setattr(previas, "PORTFOLIO", tmp_path)
    monkeypatch.setattr(previas, "publicar_cloudflare", lambda paginas: publicados.append(dict(paginas)) or "x")

    assert client.get("/api/v1/whatsapp/previas").json()[0]["no_ar"] is True
    r = client.post(f"/api/v1/whatsapp/previas/{p.id}/excluir")
    assert r.status_code == 200
    assert slug not in publicados[-1]                                       # saiu do ar
    assert client.get("/api/v1/whatsapp/previas").json() == []              # sumiu da lista
    db.expire_all()
    assert db.get(SitePrevia, p.id).status == "enviada"                     # o histórico continua o mesmo
    pasta = tmp_path / slug.rsplit("-", 1)[0]
    assert (pasta / "index.html").read_text(encoding="utf-8") == HTML_OK
    readme = (tmp_path / "README.md").read_text(encoding="utf-8").splitlines()
    assert readme[4].startswith(f"| `{pasta.name}/` | prévia nº {p.id} ") and readme[-1] == "Rodapé."  # linha entra na tabela
    assert client.post(f"/api/v1/whatsapp/previas/{p.id}/excluir").status_code == 404


def test_excluir_previa_pronta_cancela_e_nao_republica(db, copiloto, sf, tmp_path):
    p, conversa = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    chamadas = []
    previas.excluir(db, p.id, "operador", lambda paginas: chamadas.append(1) or "x",
                    guardar=lambda s, pr: previas.guardar_no_portfolio(s, pr, tmp_path))
    db.commit()
    assert chamadas == []                                                    # nunca esteve no ar
    assert db.get(SitePrevia, p.id).status == "descartada"
    assert db.get(WhatsappConversa, conversa.id).estado_comercial["previa"] == "descartada"


def test_portfolio_nao_duplica_previa_ja_guardada_com_outro_nome(db, copiloto, sf, tmp_path):
    p, _ = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    (tmp_path / "README.md").write_text(f"| `nome-antigo/` | prévia nº {p.id} (X) | 25/11/2026 | ... |\n", encoding="utf-8")
    assert previas.guardar_no_portfolio(db, db.get(SitePrevia, p.id), tmp_path) == str(tmp_path)
    assert [x.name for x in tmp_path.iterdir()] == ["README.md"]


def test_conversa_mostra_quando_a_previa_aprovada_vai_sair(db, copiloto, sf):
    from etapa7_whatsapp.bloqueios import bloqueios_da_conversa

    p, conversa = _aprovada(db, sf, copiloto, [])
    avisos = bloqueios_da_conversa(db, db.get(WhatsappConversa, conversa.id), agora=SEG)
    assert avisos[0]["codigo"] == "previa_programada" and "a partir de" in avisos[0]["texto"]
    previas.enviar_aprovadas(db, SEG + timedelta(hours=2))
    db.commit()
    assert all(a["codigo"] != "previa_programada" for a in bloqueios_da_conversa(db, db.get(WhatsappConversa, conversa.id)))


# ------------------------------------------------------------------ biblioteca de efeitos e estilo escolhido no Refazer

def _politica_previa(db, **chaves):
    cfg = copy.deepcopy(politica_ativa(db).config)
    cfg["previa"] = {**cfg["previa"], **chaves}
    publicar_politica(db, cfg, "teste")
    db.commit()


def test_prompt_leva_efeitos_da_biblioteca_e_pode_desligar(db, copiloto, sf):
    p, _ = _previa(db, sf, copiloto)
    prompt = previas.montar_prompt(db, p)
    assert "EFEITOS PRONTOS DA BIBLIOTECA" in prompt and "--m-acento" in prompt
    _politica_previa(db, efeitos=False)
    assert "EFEITOS PRONTOS DA BIBLIOTECA" not in previas.montar_prompt(db, p)


def test_estilo_escolhido_no_refazer_vale_mesmo_com_referencias_web(db, copiloto, sf):
    p, _ = _previa(db, sf, copiloto)
    _politica_previa(db, estilos=True, referencias_web=True)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG, achar_referencia=lambda **c: None)
    db.expire_all()
    p = db.get(SitePrevia, p.id)
    previas.refazer(db, p.id, "", "operador", estilo="verde_lima")  # só trocar o estilo, sem texto
    db.commit()
    assert p.estilo_forcado == "verde_lima" and previas.contexto_referencia(db, p) is None
    nome, direcao, motivo = previas.estilo_escolhido(db, p)
    assert nome == "Verde profundo e lima" and motivo == "escolhido por você" and "#003D35" in direcao
    prompts = []
    previas.processar_proxima(sf, lambda prompt: prompts.append(prompt) or HTML_OK, SEG,
                              achar_referencia=lambda **c: pytest.fail("não devia buscar na web"))
    assert "#003D35" in prompts[0]
    # e volta ao automático / força a web
    db.expire_all()
    p = db.get(SitePrevia, p.id)
    previas.refazer(db, p.id, "", "operador", estilo="web")
    db.commit()
    assert previas.contexto_referencia(db, p) is not None


def test_refazer_recusa_estilo_desconhecido_e_pede_texto_sem_troca(db, copiloto, sf):
    p, _ = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    db.expire_all()
    with pytest.raises(servico.ServicoErro):
        previas.refazer(db, p.id, "", "operador", estilo="inventado")
    with pytest.raises(servico.ServicoErro):
        previas.refazer(db, p.id, "", "operador", estilo="auto")  # já é automático: nada muda


def test_mistura_catalogo_manda_parte_das_previas_para_os_8_estilos(db, copiloto, sf):
    p, _ = _previa(db, sf, copiloto)
    _politica_previa(db, estilos=True, referencias_web=True, mistura_catalogo=1.0)
    assert previas.contexto_referencia(db, p) is None
    _politica_previa(db, estilos=True, referencias_web=True, mistura_catalogo=0)
    assert previas.contexto_referencia(db, p) is not None


# ------------------------------------------------------------------ ações em lote

def test_desativar_todas_tira_do_ar_numa_publicacao_so(db, copiloto, sf):
    publicados = []
    p, _ = _aprovada(db, sf, copiloto, publicados)
    antes = len(publicados)
    r = previas.desativar_todas(db, "operador", lambda paginas: publicados.append(dict(paginas)) or "x")
    db.commit()
    assert r == {"feitas": [p.id], "ignoradas": []}
    assert len(publicados) == antes + 1 and publicados[-1] == {}          # uma publicação, sem nenhuma prévia
    assert db.get(SitePrevia, p.id).fora_do_ar_em is not None
    assert previas.desativar_todas(db, "operador", lambda paginas: pytest.fail("nada no ar: não publica")) == {"feitas": [], "ignoradas": []}


def test_lote_ignora_o_que_nao_pode_e_faz_o_resto(db, copiloto, sf, monkeypatch, tmp_path):
    publicados = []
    p, _ = _aprovada(db, sf, copiloto, publicados)
    (tmp_path / "README.md").write_text("# Portfólio\n\n| Pasta | Origem | Guardada em | Observações |\n|---|---|---|---|\n\nRodapé.\n", encoding="utf-8")
    monkeypatch.setattr(previas, "PORTFOLIO", tmp_path)
    r = previas.em_lote(db, [p.id, 999999], "excluir", "operador", lambda paginas: publicados.append(dict(paginas)) or "x")
    db.commit()
    assert r["feitas"] == [p.id] and r["ignoradas"] == [{"id": 999999, "motivo": "não encontrada"}]
    assert db.get(SitePrevia, p.id).excluida_em is not None and publicados[-1] == {}
    r = previas.em_lote(db, [p.id], "desativar", "operador", lambda paginas: "x")
    assert r == {"feitas": [], "ignoradas": [{"id": p.id, "motivo": "não encontrada"}]}  # já excluída
    with pytest.raises(servico.ServicoErro):
        previas.em_lote(db, [p.id], "apagar_tudo", "operador", lambda paginas: "x")


def test_api_lote_e_desativar_todas(db, copiloto, sf, client, monkeypatch):
    publicados = []
    p, _ = _aprovada(db, sf, copiloto, publicados)
    monkeypatch.setattr(previas, "publicar_cloudflare", lambda paginas: publicados.append(dict(paginas)) or "x")
    assert client.post("/api/v1/whatsapp/previas/lote", json={"ids": [p.id], "acao": "apagar"}).status_code == 422
    r = client.post("/api/v1/whatsapp/previas/desativar-todas").json()
    assert r["feitas"] == [p.id]
    r = client.post("/api/v1/whatsapp/previas/lote", json={"ids": [p.id], "acao": "desativar"}).json()
    assert r["ignoradas"] == [{"id": p.id, "motivo": "não está no ar"}]


def test_capturas_da_referencia_vao_como_imagem_para_a_geracao(db, copiloto, sf):
    p, _ = _previa(db, sf, copiloto)
    _liga_referencias(db, p)
    recebido = {}

    def gerar(prompt, imagens=None):
        recebido["imagens"] = imagens
        return HTML_OK

    ref = {**REF_FALSA, "capturas": [b"\xff\xd8topo", b"\xff\xd8secao"]}
    assert previas.processar_proxima(sf, gerar, SEG, achar_referencia=lambda **c: ref) == "pronta"
    assert recebido["imagens"] == [b"\xff\xd8topo", b"\xff\xd8secao"]


def test_enviar_agora_pula_o_atraso(db, copiloto, sf, monkeypatch, client):
    """Aprovada esperando o horário: "Enviar agora" antecipa; "Aprovar e enviar já" aprova sem atraso."""
    p, _ = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    monkeypatch.setattr(previas, "agora_utc", lambda: SEG + timedelta(minutes=1))
    with pytest.raises(servico.ServicoErro):
        previas.enviar_agora(db, p.id, "operador")  # pronta ainda não pode: precisa aprovar
    previas.aprovar(db, p.id, "operador", lambda paginas: "https://previas.teste.workers.dev")
    assert previas.enviar_aprovadas(db, SEG + timedelta(minutes=2)) == 0  # atraso de 40 min
    previas.enviar_agora(db, p.id, "operador")
    assert previas.enviar_aprovadas(db, SEG + timedelta(minutes=2)) == 1
    db.commit()
    assert db.get(SitePrevia, p.id).status == "enviada"
    with pytest.raises(servico.ServicoErro):
        previas.enviar_agora(db, p.id, "operador")  # já foi


def test_aprovar_e_enviar_ja_pela_api(db, copiloto, sf, monkeypatch, client):
    p, _ = _previa(db, sf, copiloto)
    previas.processar_proxima(sf, lambda prompt: HTML_OK, SEG)
    monkeypatch.setattr(previas, "publicar_cloudflare", lambda paginas: "https://y.workers.dev")
    monkeypatch.setattr(previas, "agora_utc", lambda: SEG + timedelta(minutes=1))
    pid = p.id
    db.commit()  # solta a trava da linha antes de a API (outra sessão) gravar a mesma prévia
    r = client.post(f"/api/v1/whatsapp/previas/{pid}/aprovar?agora=true")
    assert r.status_code == 200 and r.json()["status"] == "aprovada"
    db.expire_all()
    assert previas.enviar_aprovadas(db, SEG + timedelta(minutes=2)) == 1
    db.commit()
    r = client.post(f"/api/v1/whatsapp/previas/{pid}/enviar-agora")
    assert r.status_code == 409  # já enviada
