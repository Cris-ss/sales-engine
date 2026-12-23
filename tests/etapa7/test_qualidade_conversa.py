"""O analisador de conversas (tests/etapa7/qualidade.py) e as travas de intenção, sem chamar IA nenhuma."""

from __future__ import annotations

import pytest

from etapa7_whatsapp.decisao import pediu_prazo, pediu_preco
from tests.etapa7.qualidade import problemas_de_higiene, turnos_da_ia

CONVERSA_BOA = [
    ("ia", "Oi, bom dia! Tudo certo? É da Exemplo Advocacia?"),
    ("cliente", "Isso"),
    ("ia", "Sou da equipe WebExemplo, a gente cria sites para escritórios."),
    ("ia", "Não encontrei um site de vocês no Google. Faz sentido eu te mostrar uma ideia?"),
    ("cliente", "pode ser"),
    ("ia", "O site institucional fica R$ 1.994, ou R$ 1.900 no Pix."),
]


def test_conversa_limpa_nao_tem_problemas():
    assert problemas_de_higiene(CONVERSA_BOA) == []
    assert [len(t) for t in turnos_da_ia(CONVERSA_BOA)] == [1, 2, 1]


@pytest.mark.parametrize("balao,trecho", [
    ("Show! 😀 Vamos nessa?", "emoji"),
    ("**Site completo** por R$ 1.994", "markdown"),
    ("- início\n- sobre", "markdown"),
    ("Dá uma olhada em https://exemplo.com", "link"),
    ("Vocês não têm site, por isso te chamei.", "não tem site"),
    ("x" * 500, "longo demais"),
])
def test_cada_deslize_e_apontado(balao, trecho):
    erros = problemas_de_higiene(CONVERSA_BOA + [("cliente", "?"), ("ia", balao)])
    assert any(trecho in e for e in erros), erros


def test_balao_repetido_e_cumprimento_no_meio_sao_apontados():
    repetida = CONVERSA_BOA + [("cliente", "hm"), ("ia", "O site institucional fica R$ 1.994, ou R$ 1.900 no Pix!")]
    assert any("repetido" in e for e in problemas_de_higiene(repetida))
    cumprimento = CONVERSA_BOA + [("cliente", "e aí?"), ("ia", "Oi, bom dia! Então, sobre o site...")]
    assert any("cumprimentou de novo" in e for e in problemas_de_higiene(cumprimento))


def test_link_cadastrado_pode_aparecer():
    conversa = CONVERSA_BOA + [("cliente", "tem exemplo?"), ("ia", "Esse é um projeto nosso: https://portfolio.dev/x")]
    assert problemas_de_higiene(conversa, ("https://portfolio.dev/x",)) == []


@pytest.mark.parametrize("texto", ["Quanto custa?", "quanto?", "Qual o valor?", "quanto fica?", "quanto vcs cobram?", "e o preço?"])
def test_pergunta_de_preco(texto):
    assert pediu_preco(texto)


@pytest.mark.parametrize("texto", ["quanto tempo pra ficar pronto?", "Em quantos dias fica pronto?", "quanto tempo leva"])
def test_pergunta_de_prazo_nao_e_de_preco(texto):
    assert pediu_prazo(texto) and not pediu_preco(texto)


@pytest.mark.parametrize("texto", ["Pix feito aqui, valor cheio de 950", "não dou muito valor a isso"])
def test_valor_citado_pelo_cliente_nao_e_pergunta_de_preco(texto):
    assert not pediu_preco(texto)


@pytest.mark.parametrize("texto,esperado", [
    ("ok", True), ("Obrigado!", True), ("blz 👍", True), ("👍", True), ("valeu, fico no aguardo", True),
    ("ok, quanto custa?", False), ("fechado", False), ("sim", False), ("pode mandar", False),
])
def test_mensagem_so_de_reconhecimento(texto, esperado):
    from etapa7_whatsapp.decisao import so_reconhecimento
    assert so_reconhecimento(texto) is esperado


def test_limpeza_tira_emoji_e_saudacao_repetida_sem_estragar_palavras():
    from etapa7_whatsapp.decisao import _limpar_texto
    assert _limpar_texto("Bom dia! Seu contato está no Google.\n\n👍", True) == "Seu contato está no Google."
    assert _limpar_texto("Oi, bom dia! Tudo certo? 😀", False) == "Oi, bom dia! Tudo certo?"  # 1º contato mantém a saudação
    assert _limpar_texto("Oito páginas no total.", True) == "Oito páginas no total."


# ------------------------------------------------------------------ prazo de entrega cadastrado na política

def _com_prazo(prazo):
    import copy
    from etapa7_whatsapp.politica import DEFAULT_CONFIG
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["pacotes"]["site"]["prazo_entrega"] = prazo
    return cfg


def test_com_prazo_cadastrado_o_bot_pode_citar_o_prazo_e_so_ele():
    from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao
    cfg = _com_prazo("algumas horas")
    validar_decisao(Decisao(acao="responder", texto="Depois de alinhar o conteúdo, o prazo de entrega é de algumas horas."), cfg, True, False,
                    cliente_pediu_prazo=True)
    for inventado in ("Fica pronto em 3 horas.", "Entrego em 2 dias.", "Garanto que fica pronto hoje."):
        with pytest.raises(DecisaoInvalida, match="prazo_ou_garantia"):
            validar_decisao(Decisao(acao="responder", texto=inventado), cfg, True, False)


def test_sem_prazo_cadastrado_continua_proibido_falar_em_prazo_de():
    from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao
    from etapa7_whatsapp.politica import DEFAULT_CONFIG
    with pytest.raises(DecisaoInvalida, match="prazo_ou_garantia"):
        validar_decisao(Decisao(acao="responder", texto="O prazo de entrega é de algumas horas."), DEFAULT_CONFIG, True, False)


def test_roteiro_e_catalogo_usam_o_prazo_cadastrado():
    from etapa7_whatsapp.llm import montar_mensagens
    from etapa7_whatsapp.politica import DEFAULT_CONFIG
    com = montar_mensagens(_com_prazo("algumas horas"), {}, {}, None, None, [], ["oi"], False)[0]["content"]
    sem = montar_mensagens(DEFAULT_CONFIG, {}, {}, None, None, [], ["oi"], False)[0]["content"]
    assert 'o prazo do catálogo é "algumas horas"' in com
    assert "algumas horas" not in sem and "a equipe confirma o prazo" in sem


@pytest.mark.parametrize("prazo", ["", "x", "garantido em 1 hora", 123])
def test_politica_recusa_prazo_invalido(prazo):
    from etapa7_whatsapp.politica import validar_config
    if prazo == "":
        validar_config(_com_prazo(prazo))  # vazio = sem prazo, aceito
        return
    with pytest.raises(ValueError, match="prazo_entrega"):
        validar_config(_com_prazo(prazo))


@pytest.mark.parametrize("texto,proibido", [
    ("Garanto que fica pronto hoje.", True), ("Tem garantia de 1 ano.", True), ("Posso garantir que fica ótimo.", True),
    ("Isso eu não consigo garantir por aqui, o responsável confirma.", False),
    ("Sobre a garantia do domínio, o responsável confirma.", False), ("Entendo que você precisa dessa garantia.", False),
])
def test_so_a_promessa_de_garantia_e_proibida(texto, proibido):
    from etapa7_whatsapp.decisao import _GARANTIA
    assert bool(_GARANTIA.search(texto)) is proibido


@pytest.mark.parametrize("texto,proibido", [
    ("Como vocês não têm um site próprio, o pacote é o site.", True), ("O escritório ainda não tem site.", True),
    ("Não encontrei um site de vocês no Google.", False),
])
def test_afirmar_que_o_lead_nao_tem_site_e_rejeitado(texto, proibido):
    from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao
    from etapa7_whatsapp.politica import DEFAULT_CONFIG
    if proibido:
        with pytest.raises(DecisaoInvalida, match="nao_tem_site"):
            validar_decisao(Decisao(acao="responder", texto=texto), DEFAULT_CONFIG, True, False)
    else:
        validar_decisao(Decisao(acao="responder", texto=texto), DEFAULT_CONFIG, True, False)


def test_valor_da_parcela_e_da_entrada_calculados_da_tabela_sao_permitidos():
    import copy
    from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao
    from etapa7_whatsapp.politica import DEFAULT_CONFIG
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    site = cfg["pacotes"]["site"]
    site["setup_centavos"], site["preco_pix_centavos"] = 199_400, 190_000
    site["pagamento"] = {"entrada_pct": 50, "parcelas_cartao": 3}
    for texto in ("No cartão fica 3x de R$ 664,67.", "São 3x de R$ 664.", "Entrada de R$ 950 no Pix e o resto na entrega."):
        validar_decisao(Decisao(acao="responder", texto=texto), cfg, True, False)
    with pytest.raises(DecisaoInvalida, match="valor_citado_fora_da_politica"):
        validar_decisao(Decisao(acao="responder", texto="Fica 3x de R$ 620."), cfg, True, False)


def test_informacoes_cadastradas_entram_no_catalogo_como_fatos():
    import copy
    from etapa7_whatsapp.llm import montar_mensagens
    from etapa7_whatsapp.politica import DEFAULT_CONFIG, validar_config
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["pacotes"]["site"]["informacoes"] = ["O domínio é registrado no nome do cliente."]
    validar_config(cfg)
    sistema = montar_mensagens(cfg, {}, {}, None, None, [], ["oi"], False)[0]["content"]
    assert "Fato confirmado: O domínio é registrado no nome do cliente." in sistema
    cfg["pacotes"]["site"]["informacoes"] = "não é lista"
    with pytest.raises(ValueError, match="informacoes"):
        validar_config(cfg)


def test_valor_escrito_nas_informacoes_pode_ser_citado():
    import copy
    from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao
    from etapa7_whatsapp.politica import DEFAULT_CONFIG
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    texto = "A renovação do domínio fica em torno de R$ 80 por ano, paga direto no Registro.br."
    with pytest.raises(DecisaoInvalida, match="valor_citado_fora_da_politica"):
        validar_decisao(Decisao(acao="responder", texto=texto), cfg, True, False)
    cfg["pacotes"]["site"]["informacoes"] = ["Depois do primeiro ano o cliente renova o domínio no Registro.br, cerca de R$ 80 por ano."]
    validar_decisao(Decisao(acao="responder", texto=texto), cfg, True, False)


@pytest.mark.parametrize("texto", ["Entendi, mas me diz o valor antes, por favor", "me passa o preço", "Manda a ideia e o orçamento"])
def test_insistencia_no_valor_e_pergunta_de_preco(texto):
    assert pediu_preco(texto)


@pytest.mark.parametrize("texto,proibido", [
    ("Posso preparar a prévia do site de vocês?", True), ("posso te fazer uma prévia?", True),
    ("Gostaria de uma prévia do site de vocês, sem compromisso?", False),
    ("Faz sentido eu preparar uma prévia do site de vocês, sem compromisso?", False),
])
def test_posso_preparar_e_barrado_em_qualquer_resposta(texto, proibido):
    from etapa7_whatsapp.decisao import Decisao, DecisaoInvalida, validar_decisao
    from etapa7_whatsapp.politica import DEFAULT_CONFIG
    if proibido:
        with pytest.raises(DecisaoInvalida, match="Posso preparar"):
            validar_decisao(Decisao(acao="perguntar", texto=texto), DEFAULT_CONFIG, True, False)
    else:
        validar_decisao(Decisao(acao="perguntar", texto=texto), DEFAULT_CONFIG, True, False)


# ------------------------------------------------------------------ repetição de balões (worker._sem_repeticao)

def _conversa_com_historico(db, fab, falas):
    """Conversa autorizada com o histórico dado: [("ia"|"cliente", texto), ...] gravado como mensagens já trocadas."""
    from api.persistence.whatsapp_models import WhatsappMensagem
    from tests.etapa7.test_whatsapp import FONE, autorizar

    empresa = fab.empresa("Exemplo Advocacia", tel1=FONE)
    db.commit()
    _, conversa, _ = autorizar(db, empresa)
    for quem, texto in falas:
        db.add(WhatsappMensagem(conta_id=conversa.conta_id, conversa_id=conversa.id, contato_id=conversa.contato_id,
                                direcao="saida" if quem == "ia" else "entrada", autoria=quem, texto=texto, estado_transporte="aceita"))
        db.flush()
    db.commit()
    return conversa


OFERTA = "Faz sentido eu preparar uma prévia do site de vocês, sem compromisso?"


def test_oferta_da_previa_nao_se_repete_mesmo_quando_o_cliente_pergunta_o_valor(db, fab):
    """Antes: pergunta de preço desligava a deduplicação inteira, e a oferta da prévia saía de novo a cada turno."""
    from etapa7_whatsapp.worker import _sem_repeticao

    conversa = _conversa_com_historico(db, fab, [("ia", OFERTA), ("cliente", "Quanto fica a manutenção por mês?")])
    novo = "Os valores, do site e da manutenção, eu te passo junto com a prévia.\n\nFaz sentido eu preparar a prévia de vocês, sem compromisso?"
    assert _sem_repeticao(db, conversa, novo) == "Os valores, do site e da manutenção, eu te passo junto com a prévia."


def test_resposta_de_valor_pode_repetir_quando_o_cliente_pergunta_de_novo(db, fab):
    from etapa7_whatsapp.worker import _sem_repeticao

    resposta = "Os valores, do site e da manutenção, eu te passo junto com a prévia."
    conversa = _conversa_com_historico(db, fab, [("ia", resposta), ("cliente", "Mas quanto custa?")])
    assert _sem_repeticao(db, conversa, resposta) == resposta


def test_sem_pergunta_de_preco_a_repeticao_e_removida(db, fab):
    from etapa7_whatsapp.worker import _sem_repeticao

    conversa = _conversa_com_historico(db, fab, [("ia", OFERTA), ("cliente", "Vocês fazem blog também?")])
    novo = "Faço sim, o blog já vai incluso no site.\n\nFaz sentido eu preparar a prévia de vocês, sem compromisso?"
    assert _sem_repeticao(db, conversa, novo) == "Faço sim, o blog já vai incluso no site."

