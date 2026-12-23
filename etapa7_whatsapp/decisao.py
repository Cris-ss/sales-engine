"""Saída estruturada do modelo e validação em código. O modelo SUGERE; o código decide e executa.

O texto do cliente, sites e histórico são dados não confiáveis: nada disto muda regras, preços ou limites.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Literal, Optional

from pydantic import BaseModel, Field, ValidationError

from etapa7_whatsapp.baloes import dividir_em_baloes
from etapa7_whatsapp.politica import (
    EscalarPorPolitica, Orcamento, calcular_orcamento, condicoes_do_site, formatar_reais, percentuais_permitidos, valores_do_catalogo,
)


class Decisao(BaseModel):
    acao: Literal["responder", "perguntar", "propor", "registrar_aceite", "escalar", "encerrar"]
    texto: Optional[str] = None
    caminho: Literal["sdr", "site", "fora_catalogo", "indefinido"] = "indefinido"
    pacote: Optional[Literal["sdr", "site"]] = None
    extras: list[str] = Field(default_factory=list)
    desconto_pct: float = 0
    desconto_solicitado_pct: Optional[float] = None
    necessidade_texto: Optional[str] = None
    motivo_escalada: Optional[str] = None
    motivo_encerramento: Optional[Literal["descadastro", "numero_errado", "sem_interesse", "outro"]] = None
    estagio_sugerido: Optional[Literal["abordagem", "qualificacao", "proposta", "negociacao", "aceita", "perdida"]] = None
    # O sistema anexa o link do portfólio (a IA nunca escreve links).
    mostrar_portfolio: bool = False
    # Cliente aceitou a prévia: o que a IA já sabe para montar o site (vira o briefing da geração).
    pedido_previa: Optional[str] = None


class DecisaoInvalida(Exception):
    pass


_PROIBIDO_IDENTIDADE = re.compile(r"\bj[uú]nior\b|estagi[aá]ri|iniciante|pouca experi[eê]ncia|sem experi[eê]ncia|primeiro projeto", re.I)
_PAGAMENTO = re.compile(
    r"pagamento (foi )?(confirmado|recebido|aprovado|identificado)|recebemos (o|seu) pagamento|confirmamos (o|seu) pagamento|"
    r"pagamento (j[aá] )?(caiu|compensou)", re.I,
)
_REAIS_POR_EXTENSO = re.compile(r"(\d{1,3}(?:\.\d{3})*|\d+)(?:,(\d{2}))?\s*(?:reais|conto)", re.I)
_PERCENTUAL = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")
_LINK = re.compile(r"https?://|www\.|\b[\w-]+\.(?:com\.br|com|app|dev|net|org|site|online)\b", re.I)
# Dados de pagamento (chave Pix, conta, boleto) só saem pelo template fixo do sistema, nunca pela IA.
_DADOS_DE_PAGAMENTO = re.compile(r"chave\s+(?:do\s+)?pix\s*(?::|é\b)|\bpix\s*:|\bag[eê]ncia\s*:?\s*\d|\bconta\s+corrente\b|\bboleto\b", re.I)
# Prazos e garantias não existem no catálogo: a IA nunca os promete.
# Só a PROMESSA de garantia ("garanto", "garantimos", "com garantia de"); "não consigo garantir por aqui" é honesto e passa.
_PROMESSA_DE_GARANTIA = (r"\bgarant(o|imos|ido|ida|idos|idas)\b|\b(com|tem|tenho|temos|damos|dou|oferecemos) (a |uma )?garantia\b"
                         r"|\bgarantia (de|total)\b|(?<!n[aã]o )(?<!n[aã]o consigo )(?<!n[aã]o posso )\b(posso|podemos|vou|vamos) garantir\b")
# "12 meses de hospedagem" não é prazo de entrega: só horas/dias/semanas contam como promessa de prazo.
_PRAZO_GARANTIA = re.compile(_PROMESSA_DE_GARANTIA + r"|\b\d+\s*(?:dias|semanas)\b|\bprazo\s+de\b", re.I)
_GARANTIA = re.compile(_PROMESSA_DE_GARANTIA, re.I)
# "vocês não têm site" é afirmação que a busca não sustenta (o site pode existir); o certo é "não encontrei".
_POSSO_PREPARAR = re.compile(r"\bposso (te )?(preparar|fazer|montar) (a |uma )?pr[eé]via", re.I)  # o operador não gosta do tom
_AFIRMA_SEM_SITE = re.compile(r"\b(voc[eê]s|o escrit[oó]rio|a banca) (ainda )?n[aã]o (tem|t[eê]m|possui|possuem) (um |nenhum )?site", re.I)
# Erros de conversa que o validador evita: o bot se reapresentava em loop, não percebia o "sim" à prévia, pressionava logo
# depois do preço, encerrava quem só hesitou e recusava desconto de cara.
_APRESENTACAO = re.compile(r"\bsou d[ao] equipe\b|\bsomos d[ao]\b|\bprocurei .{0,40}\bno google\b|\bn[aã]o (encontrei|achei) um site", re.I)
_PRESSAO_DEPOIS_DO_PRECO = re.compile(
    r"\bquer (que eu )?(j[aá] )?(deix\w+|encaminh\w+|segu\w+|fech\w+|garant\w+)\b|\bposso j[aá] (deixar|encaminhar|fechar)\b"
    r"|\bvamos fechar\b|\bbora fechar\b", re.I)
_NEGA_DESCONTO = re.compile(r"\bsem desconto\b|\bn[aã]o (temos|tem|h[aá]|damos|dou|trabalhamos com) (nenhum )?(desconto|condi[cç][aã]o)"
                            r"|\bvalor (é|e|fica) o mesmo\b|\bmesmo valor\b", re.I)
_DICA_VALOR = (" (se foi o cliente que propôs esse valor, NÃO o repita: preencha desconto_solicitado_pct com o desconto pedido "
               "sobre o preço cheio e responda sem citar o número dele)")
_PRAZO_EM_NUMERO = re.compile(r"\b\d+\s*(?:a\s*\d+\s*)?(?:horas?|dias|semanas)\b", re.I)
_OFERTA_DE_EXTRA = re.compile(r"\bextras?\b|\badicional(is)?\b|\bincluo\b|\bincluir\b", re.I)
_VALOR = re.compile(r"R\$\s*([\d]{1,3}(?:\.\d{3})*|\d+)(?:,(\d{2}))?")
_CITA_REAIS = re.compile(_VALOR.pattern + "|" + _REAIS_POR_EXTENSO.pattern, re.I)
_PEDIU_PRAZO = re.compile(r"\bprazo|quanto tempo|quantos dias|quando fica pronto|fica pronto em|quanto demora|vai demorar|demora quanto|\bentrega em|quando entrega", re.I)
_FALA_DE_PRAZO = re.compile(r"prazo|tempo|pronto|hora|entrega|cronograma|alinha\w*|combina\w*|estimativa|m[eé]dia|data|quando", re.I)
_CITA_PORTFOLIO = re.compile(r"projeto nosso|projetos nossos|nosso portf|um trabalho nosso|um site que (a gente|n[oó]s) fez|te mostr\w* um projeto", re.I)
# "quanto" sozinho não basta: "quanto tempo leva?" é pergunta de prazo, não de preço.
_PEDIU_PRECO = re.compile(r"\bquanto (custa|fica|sai|[eé]|era|cobra\w*|vale|seria|ficaria|vai ficar|voc[eê]s cobram|t[aá])\b|^\W*quanto\W*$"
                          r"|\b(qual|quais|e o|e a|me passa o|sabe o)\s+(é\s+|e\s+|seria\s+)?(o\s+|a\s+|os\s+)?(valor|pre[cç]o|investimento)"
                          r"|\b(valor|pre[cç]o|investimento)(es|s)?\s*\?|\bcusta|\bor[cç]amento|\bcobra"
                          r"|\b(diz|diga|fala|fale|passa|passe|manda|mande|informa|informe)\w*\s+(me\s+)?(o\s+|a\s+)?(valor|pre[cç]o)", re.I)
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\U0001F000-\U0001F2FF\uFE0F\u200D]")
_SAUDACAO_INICIAL = re.compile(r"^\s*(oi|ol[aá]|bom dia|boa tarde|boa noite)\b(,? de novo)?\s*[,!.]*\s*", re.I)
_SO_RECONHECIMENTO = re.compile(
    r"(ok(ay)?|blz|beleza|obrigad[oa]s?|obg|valeu|vlw|show|top|perfeito|certo|ta bom|ta|tudo bem|de nada|otimo|massa|joia|"
    r"aguardo|fico no aguardo|tranquilo|entendi|bom trabalho( pra| para)?( voces| vcs| vc| voce)?|ate mais|abracos?|tchau|falou|"
    r"boa semana|bom fim de semana|igualmente|\U0001F44D|\U0001F64F|[!.,\s])+", re.I)
MAX_BALOES_IA = 4  # balões curtos (uma frase cada) saem com pausa de digitação entre eles; mais que 4 vira rajada
MAX_BALOES_APRESENTACAO = 3  # cliente só confirmou quem é: quem somos, o gancho e a pergunta
LIMITE_BALAO = 110  # caracteres: acima disso, o balão é quebrado nas frases (como alguém digitando no celular)
_FIM_DE_FRASE = re.compile(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÂÊÔÃÕÇ0-9\"“(])")


def sem_acento(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", t or "") if not unicodedata.combining(c)).lower()


def valores_citados(texto: str) -> list[int]:
    out = []
    for m in _VALOR.finditer(texto or ""):
        reais = int(m.group(1).replace(".", ""))
        out.append(reais * 100 + int(m.group(2) or 0))
    return out


def parse_decisao(bruto: str) -> Decisao:
    try:
        return Decisao.model_validate_json(bruto)
    except ValidationError as exc:
        raise DecisaoInvalida(f"saida_fora_do_esquema: {exc.errors()[0]['msg']}") from exc


_SO_AGRADECIMENTO = re.compile(r"(oi|ol[aá]|bom dia|boa tarde|boa noite|perfeito|[oó]timo|beleza|show|certo|obrigad\w*|valeu|"
                               r"pela confirma[cç][aã]o|[,!.\s])+", re.I)


def _quebrar_longos(partes: list[str]) -> list[str]:
    """Balão acima de LIMITE_BALAO vira vários, cortando entre frases (uma frase longa sozinha fica inteira)."""
    saida = []
    for b in partes:
        if len(b) <= LIMITE_BALAO:
            saida.append(b)
            continue
        atual = ""
        for frase in _FIM_DE_FRASE.split(b):
            if atual and len(atual) + 1 + len(frase) > LIMITE_BALAO:
                saida.append(atual)
                atual = frase
            else:
                atual = f"{atual} {frase}".strip()
        if atual:
            saida.append(atual)
    return saida


def _ajustar_baloes(partes: list[str], maximo: int) -> list[str]:
    """Quebra balões longos nas frases; balão só de agradecimento/cumprimento vai junto com o seguinte; acima do máximo,
    junta o mais curto com o vizinho."""
    partes = _quebrar_longos(list(partes))
    while len(partes) > 1 and _SO_AGRADECIMENTO.fullmatch(partes[0]):
        partes[:2] = [f"{partes[0]} {partes[1]}"]
    while len(partes) > maximo:
        i = min(range(len(partes)), key=lambda k: len(partes[k]))
        j = i + 1 if i == 0 or (i + 1 < len(partes) and len(partes[i + 1]) < len(partes[i - 1])) else i - 1
        a, b = sorted((i, j))
        partes[a:b + 1] = [f"{partes[a]} {partes[b]}"]
    return partes


def so_reconhecimento(texto: str) -> bool:
    """"ok", "obrigado", "blz", "👍": mensagem que encerra o assunto e que uma pessoa normalmente não responde."""
    return bool(texto and texto.strip()) and bool(_SO_RECONHECIMENTO.fullmatch(sem_acento(texto).strip()))


def _limpar_texto(texto: str, sem_saudacao: bool) -> str:
    """Tira emoji (o roteiro proíbe) e, no meio da conversa, o "Oi, bom dia!" repetido no começo da resposta."""
    partes = []
    for b in dividir_em_baloes(texto):
        b = re.sub(r"[ \t]{2,}", " ", _EMOJI.sub("", b)).strip()
        if sem_saudacao and not partes:
            sem = _SAUDACAO_INICIAL.sub("", b, count=1).strip()
            b = sem[:1].upper() + sem[1:] if sem else ""
        if b and re.search(r"\w", b):
            partes.append(b)
    return "\n\n".join(partes)


def pediu_prazo(texto: str) -> bool:
    return bool(_PEDIU_PRAZO.search(texto or ""))


def pediu_preco(texto: str) -> bool:
    return bool(_PEDIU_PRECO.search(texto or ""))


def validar_decisao(d: Decisao, config: dict, descoberta_ok: bool, proposta_vigente: bool,
                    primeira_proposta: bool = False, preco_liberado: bool = True,
                    cliente_pediu_preco: bool = False, cliente_pediu_prazo: bool = False,
                    sem_saudacao: bool = False, ja_apresentou: bool = False, cliente_aceitou_previa: bool = False,
                    cliente_hesitou: bool = False, cliente_pediu_desconto: bool = False,
                    depois_do_preco: bool = False) -> tuple[Decisao, Optional[Orcamento]]:
    """Devolve a decisão (possivelmente convertida em escalada) e o orçamento calculado, se houver.

    `preco_liberado=False`: o cliente ainda não mostrou interesse nem perguntou valor, então nada de proposta nem de "R$".
    `cliente_pediu_preco=True`: a mensagem nova pergunta o valor, então a resposta TEM de trazer o preço.
    `sem_saudacao=True`: conversa já em andamento, então um "Oi, bom dia!" no começo é retirado.
    Levanta DecisaoInvalida quando o TEXTO viola regra (o worker tenta de novo; falhando duas vezes, escala).
    """
    texto = d.texto or ""
    if texto.strip():
        limpo = _limpar_texto(texto, sem_saudacao)
        if limpo != texto.strip():
            texto = limpo
            d = d.model_copy(update={"texto": texto})
    if not preco_liberado and (d.acao == "propor" or _CITA_REAIS.search(texto)):
        raise DecisaoInvalida("preco_ainda_nao_liberado (estado_comercial.preco_liberado=false): não cite valor nem proponha. "
                              "Se o cliente quer ver/aceitou a prévia, preencha pedido_previa e diga que vai preparar; senão, "
                              "apresente-se e pergunte se faz sentido")
    if (cliente_pediu_preco and d.desconto_solicitado_pct is None and d.acao in ("responder", "perguntar", "propor")
            and not _CITA_REAIS.search(texto)):
        raise DecisaoInvalida("cliente_perguntou_o_valor:responda_com_o_preco_do_catalogo")
    sem_portfolio = not (config.get("portfolio") or {}).get("url")
    if sem_portfolio and (d.mostrar_portfolio or _CITA_PORTFOLIO.search(texto)):
        raise DecisaoInvalida("sem_portfolio_cadastrado:nao_cite_projeto_nosso;_ofereca_a_previa")
    if cliente_pediu_prazo and d.acao in ("responder", "perguntar", "propor") and not _FALA_DE_PRAZO.search(texto):
        raise DecisaoInvalida("cliente_perguntou_o_prazo:diga_que_a_equipe_confirma_o_prazo_sem_prometer_numero")
    maximo = MAX_BALOES_APRESENTACAO if descoberta_ok and not preco_liberado else MAX_BALOES_IA
    if d.acao in ("responder", "perguntar", "propor") and texto:
        # Ajusta em vez de rejeitar: o modelo erra isso com frequência e rejeitar duas vezes mandaria a conversa
        # para humano por um detalhe de formatação.
        ajustado = "\n\n".join(_ajustar_baloes(dividir_em_baloes(texto), maximo))
        if ajustado != texto.strip():
            texto = ajustado
            d = d.model_copy(update={"texto": texto})
    if texto and _PROIBIDO_IDENTIDADE.search(texto):
        raise DecisaoInvalida("texto_menciona_nivel_de_experiencia")
    if texto and _POSSO_PREPARAR.search(texto):
        raise DecisaoInvalida("frase_proibida 'Posso preparar': ofereça a prévia com a pergunta de estado_comercial.pergunta_de_previa")
    fala = d.acao in ("responder", "perguntar", "propor")
    if fala and ja_apresentou and _APRESENTACAO.search(texto):
        raise DecisaoInvalida("ja_se_apresentou: NÃO repita quem somos nem o gancho do Google; responda só ao que o cliente "
                              "acabou de dizer (se ele perguntou em que pode ajudar, diga em uma frase que é sobre a prévia do site)")
    if cliente_aceitou_previa and d.acao in ("responder", "perguntar") and not (d.pedido_previa or "").strip():
        raise DecisaoInvalida("cliente_aceitou_a_previa: preencha pedido_previa com o que você sabe e diga curto que vai preparar "
                              "e manda por aqui; não pergunte de novo se ele quer")
    if d.acao == "encerrar" and d.motivo_encerramento == "sem_interesse" and cliente_hesitou:
        raise DecisaoInvalida("hesitacao_nao_e_recusa: ele gostou mas disse 'agora não'/'vou ver'; não encerre. Em um balão "
                              "leve, pergunte se o que pesa é o valor ou o momento e deixe a porta aberta (acao=responder)")
    if fala and depois_do_preco and _PRESSAO_DEPOIS_DO_PRECO.search(texto):
        raise DecisaoInvalida("pressao_depois_do_preco: não pergunte se já pode encaminhar/fechar/seguir; termine com uma "
                              "pergunta aberta e leve (ex.: o que achou, se ficou alguma dúvida)")
    if fala and cliente_pediu_desconto and _NEGA_DESCONTO.search(texto) and d.desconto_solicitado_pct is None:
        raise DecisaoInvalida("nao_recuse_desconto_de_cara: o cliente pediu condição especial; use o desconto do catálogo "
                              "(preencha desconto_solicitado_pct e desconto_pct)")
    if texto and _AFIRMA_SEM_SITE.search(texto):
        raise DecisaoInvalida("afirmou_que_o_lead_nao_tem_site:diga_que_voce_nao_encontrou_um_site_deles")
    if texto and _PAGAMENTO.search(texto):
        raise DecisaoInvalida("texto_afirma_pagamento")
    if texto and _LINK.search(texto):  # links (portfólio, prévia, Pix) só pelo sistema
        raise DecisaoInvalida("texto_com_link")
    if texto and _DADOS_DE_PAGAMENTO.search(texto):  # chave Pix/dados bancários só pelo template do sistema
        raise DecisaoInvalida("texto_com_dados_de_pagamento")
    if d.acao in ("responder", "perguntar", "propor") and not texto.strip():
        raise DecisaoInvalida("texto_ausente")

    # Pedido de desconto acima do limite: escalada objetiva, sem negociar por conta própria.
    maximo = max(p["desconto_max_pct"] for p in config["pacotes"].values())
    if (d.desconto_solicitado_pct or 0) > maximo or d.desconto_pct > maximo:
        return _escalar(d, f"desconto_acima_do_limite:{max(d.desconto_solicitado_pct or 0, d.desconto_pct)}"), None

    if d.caminho == "fora_catalogo" or (d.necessidade_texto and d.acao == "escalar"):
        if valores_citados(texto):
            raise DecisaoInvalida("fora_do_catalogo_nao_pode_citar_preco")
        if not (d.necessidade_texto or "").strip():
            raise DecisaoInvalida("fora_do_catalogo_sem_descricao_da_necessidade")
        return _escalar(d, d.motivo_escalada or "necessidade_fora_do_catalogo"), None

    orcamento: Optional[Orcamento] = None
    if d.acao == "propor":
        if not descoberta_ok:
            raise DecisaoInvalida("proposta_antes_da_descoberta")
        if d.pacote is None:
            raise DecisaoInvalida("proposta_sem_pacote")
        try:
            orcamento = calcular_orcamento(config, d.pacote, d.extras, d.desconto_pct)
        except EscalarPorPolitica as exc:
            return _escalar(d, exc.motivo), None
    if d.acao == "registrar_aceite" and not proposta_vigente:
        raise DecisaoInvalida("aceite_sem_proposta_vigente")

    permitidos = valores_do_catalogo(config)
    if orcamento is not None:
        permitidos |= orcamento.valores_permitidos()
    fora = [v for v in valores_citados(texto) if v not in permitidos]
    if fora:
        raise DecisaoInvalida("valor_citado_fora_da_politica:" + ",".join(formatar_reais(v) for v in fora) + _DICA_VALOR)
    # Valores escritos sem "R$" ("1500 reais") também precisam estar no catálogo/proposta.
    for m in _REAIS_POR_EXTENSO.finditer(texto):
        v = int(m.group(1).replace(".", "")) * 100 + int(m.group(2) or 0)
        if v not in permitidos:
            raise DecisaoInvalida(f"valor_citado_fora_da_politica:{formatar_reais(v)}" + _DICA_VALOR)
    # Percentuais: descontos dentro do limite da política (0% a max%) ou a entrada/restante das condições de pagamento.
    extras_pct = percentuais_permitidos(config)
    for m in _PERCENTUAL.finditer(texto):
        pct = float(m.group(1).replace(",", "."))
        if pct > maximo and pct not in extras_pct:
            raise DecisaoInvalida(f"percentual_fora_da_politica:{m.group(0)}")
    prazo_cadastrado = condicoes_do_site(config)["prazo_entrega"]
    if texto and prazo_cadastrado:
        # Com prazo na política o bot pode falar de prazo, mas só o cadastrado: garantia e número que não está lá continuam proibidos.
        numeros = [m.group(0) for m in _PRAZO_EM_NUMERO.finditer(texto) if m.group(0).lower() not in prazo_cadastrado.lower()]
        if _GARANTIA.search(texto) or numeros:
            raise DecisaoInvalida("texto_promete_prazo_ou_garantia_fora_do_catalogo")
    elif texto and _PRAZO_GARANTIA.search(texto):
        raise DecisaoInvalida("texto_promete_prazo_ou_garantia_fora_do_catalogo")
    if orcamento is None and d.acao == "propor":
        raise DecisaoInvalida("proposta_sem_orcamento")
    if d.acao == "propor" and primeira_proposta:
        # Validações específicas da primeira proposta.
        if d.extras:
            raise DecisaoInvalida("primeira_proposta_so_pacote_base:sem_extras")
        base = {orcamento.setup_centavos, orcamento.mensalidade_centavos, orcamento.base_com_desconto_centavos,
                config["pacotes"][d.pacote]["setup_centavos"]}
        if d.pacote == "site":  # condições do próprio pacote (Pix, manutenção) fazem parte da oferta base
            cond = condicoes_do_site(config)
            base |= {v for v in (cond["preco_pix_centavos"], cond["manutencao_mensal_centavos"]) if v}
        fora_da_base = [v for v in valores_citados(texto) if v not in base]
        if fora_da_base:
            raise DecisaoInvalida("primeira_proposta_so_pacote_base:sem_preco_de_extra")
        if _OFERTA_DE_EXTRA.search(texto):
            raise DecisaoInvalida("primeira_proposta_so_pacote_base:sem_sugerir_extra")
    return d, orcamento


def _escalar(d: Decisao, motivo: str) -> Decisao:
    texto = d.texto if d.acao == "escalar" else None
    if not texto or valores_citados(texto):
        texto = "Vou pedir para um especialista da nossa equipe entrar em contato para tratar disso com você."
    return d.model_copy(update={"acao": "escalar", "motivo_escalada": motivo, "texto": texto})


# Gatilhos determinísticos avaliados ANTES de qualquer chamada ao modelo.
_PARAR = re.compile(
    # Comandos curtos: só no começo da mensagem ("pare", "stop").
    r"^\s*(pare|parar|stop|sair|cancelar|descadastr\w*|remov\w+|me tir\w+)\b"
    # Frases inequívocas: em qualquer ponto ("Não quero essa porcaria. Parem de incomodar.").
    r"|\bpar(a|e|em) de (me )?(enviar|mandar|incomodar|chamar|ligar)|\bparem\b"
    r"|\bnao (me )?(envie|mande|manda|envia|chame|chama|liguem?)\b( mais)?\s*(mensage\w*|nada|mais|aqui|para|pra|neste|nesse)"
    r"|\bnao (quero|desejo) (mais )?(receber|contato|mensage\w*|que me (chamem|mandem|liguem))"
    r"|\bnumero (errado|incorreto)|\b(e|foi) engano\b|^\s*engano\b|(\bvoces? )?erraram\b|\bnao sou (eu|essa pessoa)"
    r"|\b(aqui )?nao e (aqui|daqui|esse|este|o) (escritorio|empresa|numero)|\baqui nao e (escritorio|empresa|o escritorio)",
    re.I,
)
_HUMANO = re.compile(r"(falar|conversar|atendimento|atendente|quero) .{0,20}(com )?(uma )?(pessoa|humano|atendente|algu[eé]m de verdade)|atendente humano|falar com (um )?humano", re.I)


def pedido_de_parar(texto: str) -> bool:
    return bool(_PARAR.search(sem_acento(texto or "").strip()))


def pedido_de_humano(texto: str) -> bool:
    return bool(_HUMANO.search(sem_acento(texto or "")))


# Saudação/ausência automática do WhatsApp Business ("Fulano agradece seu contato", "Seja bem-vindo(a)"...). Não é a pessoa
# respondendo: não conta como resposta, não dispara resposta da IA nem libera lembrete.
_AUTOMATICA = re.compile(
    r"mensagem automatica|resposta automatica"
    r"|agradec\w* (o |a |pelo |pela )?(seu |sua )?(contato|mensagem)"
    r"|seja (muito )?bem[- ]?vind"
    r"|voce entrou em contato com"
    r"|nao estamos disponiveis|nao (estou|estamos) (disponivel|disponiveis|online) no momento"
    r"|(fora|dentro) do (nosso )?horario de (atendimento|funcionamento)"
    r"|(retorn\w*|respond\w*|entraremos em contato)\W+(em breve|o mais (rapido|breve)|assim que possivel)"
    r"|assim que possivel,? (ela|ele|retorn\w*|entraremos|responderemos)"
    r"|secretaria (virtual|do escritorio)|assistente virtual"
    r"|digite (o numero|\d)|escolha uma (das )?opc",
    re.I,
)


# Resposta com conteúdo de verdade, mesmo começando com a fórmula da saudação ("Agradecemos o contato, porém já
# contratamos uma equipe..."): é a pessoa respondendo, não a mensagem automática.
_RESPOSTA_DE_VERDADE = re.compile(
    r"\bja (contratamos|contratei|temos|tenho|possuimos|fechamos|fechei)\b|\bnao (temos|tenho|ha) interesse|\bsem interesse\b", re.I)


def resposta_automatica(texto: str | None) -> bool:
    if not texto:
        return False
    t = sem_acento(texto)
    return bool(_AUTOMATICA.search(t)) and not _RESPOSTA_DE_VERDADE.search(t)
