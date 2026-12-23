"""Worker comercial: ingere eventos do gateway, decide escopo, conduz a conversa via DeepSeek e grava a outbox.

Uso: python -m etapa7_whatsapp.worker            (loop contínuo)
     python -m etapa7_whatsapp.worker --uma-vez  (um ciclo)

Nada aqui envia mensagem: só o gateway envia, e só depois de repetir as checagens de segurança.
Nenhuma transação fica aberta durante a chamada ao DeepSeek.
"""

from __future__ import annotations

import re
import sys
import time
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from api.persistence.whatsapp_models import (
    AceiteComercial, DemandaComercial, PropostaComercial, WhatsappAiRun, WhatsappConta, WhatsappConversa, WhatsappJob,
    WhatsappMensagem, WhatsappOutbox,
)
from db.models import Empresa, LeadScore, Nicho
from etapa7_whatsapp import fila, modo_seguro, previas, servico
from etapa7_whatsapp.baloes import dividir_em_baloes
from etapa7_whatsapp.decisao import (
    _CITA_REAIS, Decisao, DecisaoInvalida, parse_decisao, pedido_de_humano, pedido_de_parar, pediu_prazo, pediu_preco, sem_acento,
    so_reconhecimento, validar_decisao,
)
from etapa7_whatsapp.follow_up import agendar_follow_ups
from etapa7_whatsapp.guards import agora_utc, autorizacao_ativa, avaliar_outbox, intervalo_sorteado, suprimido, ultimo_primeiro_contato
from etapa7_whatsapp.horario import dentro_da_janela, proximo_inicio, saudacao
from etapa7_whatsapp.llm import PROMPT_VERSAO, LlmFn, montar_mensagens
from etapa7_whatsapp.politica import politica_ativa

LEASE = timedelta(minutes=5)
MAX_TENTATIVAS_JOB = 5
# Conexão com o banco caiu (não é erro da IA nem do job): tenta de novo logo, sem gastar tentativa nem escalar a conversa.
ERROS_DE_BANCO = (OperationalError, InterfaceError)
# Mensagens NOSSAS que não chegaram ao cliente: não contam como resposta nem entram no histórico do prompt.
NAO_ENVIADAS = ("cancelado", "falhou", "aguardando_envio", "sugerida", "descartada", "obsoleta")
PERGUNTAS_DE_PREVIA = (
    "Gostaria de uma prévia do site de vocês, sem compromisso?",
    "Faz sentido eu preparar uma prévia do site de vocês, sem compromisso?",
)
TEXTO_HANDOFF = "Vou pedir para um especialista da nossa equipe entrar em contato para tratar disso com você."


def recuperar_leases(session: Session, agora: datetime) -> None:
    """Job cujo worker morreu volta para a fila (sem rajada: só o que está com lease vencido)."""
    session.execute(
        update(WhatsappJob).where(WhatsappJob.status == "em_execucao", WhatsappJob.lease_ate < agora)
        .values(status="pendente", proxima_execucao_em=agora)
    )


def reivindicar_job(session: Session, agora: datetime) -> WhatsappJob | None:
    ocupadas = select(WhatsappJob.conversa_id).where(WhatsappJob.status == "em_execucao")
    job = session.execute(
        select(WhatsappJob).where(
            WhatsappJob.status == "pendente", WhatsappJob.proxima_execucao_em <= agora, WhatsappJob.conversa_id.not_in(ocupadas),
        ).order_by(WhatsappJob.proxima_execucao_em, WhatsappJob.id).with_for_update(skip_locked=True).limit(1)
    ).scalar_one_or_none()
    if job is None:
        return None
    job.status, job.lease_ate, job.tentativas = "em_execucao", agora + LEASE, job.tentativas + 1
    session.commit()
    return job


def _audio_transcrito(m: WhatsappMensagem) -> bool:
    """Áudio que o gateway já transcreveu (só acontece para lead autorizado): a IA lê como texto."""
    return m.tipo == "audio" and bool((m.texto or "").strip())


_NOME_MIDIA = {"imagem": "uma imagem", "audio": "um áudio", "documento": "um documento", "video": "um vídeo",
               "figurinha": "uma figurinha"}


def _midia_sem_leitura(m: WhatsappMensagem) -> bool:
    return m.tipo not in (None, "texto") and not _audio_transcrito(m)


def _texto_para_ia(m: WhatsappMensagem) -> str | None:
    if _audio_transcrito(m):
        return f"[áudio transcrito] {m.texto}"
    if _midia_sem_leitura(m):
        nota = f"[o cliente mandou {_NOME_MIDIA.get(m.tipo, 'um arquivo')} que você não consegue abrir]"
        return f"{nota} legenda: {m.texto}" if (m.texto or "").strip() else nota
    return m.texto


# O lead manda um print e, segundos depois, a explicação em texto; o bot
# respondeu ao print com "Recebi seu arquivo/áudio, só consigo ler texto" e largou a conversa. Agora: mídia sozinha espera
# um pouco pelo texto; com texto, a IA responde ao texto (sabendo da mídia); só mídia, pede por escrito sem sair da IA.
ESPERA_TEXTO_DA_MIDIA = timedelta(seconds=45)
_FALA_DE_PAGAMENTO = re.compile(r"comprovante|pix|pagamento|paguei|pago|transfer", re.I)


def _pedir_por_escrito(midias: list[WhatsappMensagem]) -> str:
    if all(m.tipo == "audio" for m in midias):
        return "Não consegui ouvir o áudio por aqui. Consegue me mandar por escrito?"
    if all(m.tipo == "imagem" for m in midias):
        return "Não consegui abrir a imagem por aqui. Consegue me dizer por escrito?"
    return "Não consegui abrir o arquivo por aqui. Consegue me dizer por escrito?"


def _concluir(job: WhatsappJob, status: str = "concluido", erro: str | None = None) -> None:
    job.status, job.erro = status, erro


def _lead_para_prompt(session: Session, conversa: WhatsappConversa) -> dict:
    lead: dict = {"telefone_conversa": None}
    if conversa.empresa_id:
        e = session.get(Empresa, conversa.empresa_id)
        if e is not None:
            nicho = session.get(Nicho, e.nicho_id)
            score = session.execute(
                select(LeadScore).where(LeadScore.empresa_id == e.id).order_by(LeadScore.criado_em.desc(), LeadScore.id.desc()).limit(1)
            ).scalar_one_or_none()
            lead.update({
                "nome": e.nome_fantasia or e.razao_social, "nicho": nicho.nome if nicho else None,
                "municipio": e.municipio, "uf": e.uf,
                "dores_identificadas": getattr(score, "dores_identificadas", None) if score else None,
                "contexto_manual": (e.contexto_manual or "")[:3000] or None,
            })
    return {k: v for k, v in lead.items() if v}


def _descoberta_ok(session: Session, conversa: WhatsappConversa) -> bool:
    primeira = (conversa.estado_comercial or {}).get("primeira_pergunta_msg_id")
    if not primeira:
        return False
    return session.execute(
        select(WhatsappMensagem.id).where(
            WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.direcao == "entrada", servico.escrita_pela_pessoa(), WhatsappMensagem.id > primeira
        ).limit(1)
    ).first() is not None


_ANTES_DA_RESPOSTA = "_antes_da_resposta"
# O que a IA marca ao decidir e que só vale se a resposta chegar ao cliente. A prévia NÃO entra: pedida é trabalho real em
# andamento (e `previas.solicitar` não pede duas vezes); os contadores de follow-up/falha também seguem como estão.
_MANTER_AO_DESFAZER = ("previa", "valor_da_previa", "falta_dizer_o_valor", "follow_ups", "falhas_geracao", "origem")


def _desfazer_resposta_que_nao_saiu(s: Session, conversa: WhatsappConversa) -> None:
    """A resposta anterior foi cancelada inteira sem sair (ex.: o cliente mandou outra mensagem antes; "conversa_mudou")?
    Então o que ela tinha mudado na conversa — estágio, contagem de perguntas, proposta — volta a como estava: a próxima
    resposta é gerada a partir do que o cliente REALMENTE viu. Antes, uma resposta cancelada levava o estágio para
    "qualificacao" e a seguinte pulava a apresentação (o cliente nunca tinha lido o "procurei vocês no Google...")."""
    estado = dict(conversa.estado_comercial or {})
    antes = estado.get(_ANTES_DA_RESPOSTA)
    if not antes:
        return
    g = antes["grupo"]  # id do 1º balão (resposta de um balão só não tem `grupo`)
    status = s.execute(select(WhatsappOutbox.status).where(or_(WhatsappOutbox.grupo == g, WhatsappOutbox.id == g))).scalars().all()
    if any(st in ("aguardando_envio", "envio_em_andamento") for st in status):
        return  # ainda pode sair: decide depois
    if not status or any(st != "cancelado" for st in status):
        estado.pop(_ANTES_DA_RESPOSTA)  # saiu (ao menos um balão): o que ela mudou é real
        conversa.estado_comercial = estado
        return
    restaurado = {**antes["estado"], **{k: estado[k] for k in _MANTER_AO_DESFAZER if k in estado}}
    conversa.estado_comercial, conversa.estagio = restaurado, antes["estagio"]
    if antes.get("proposta_id"):
        prop = s.get(PropostaComercial, antes["proposta_id"])
        if prop is not None and prop.status == "enviada":
            prop.status = "substituida"  # o cliente nunca viu esta proposta
            if antes.get("propostas_substituidas"):
                s.execute(update(PropostaComercial).where(PropostaComercial.id.in_(antes["propostas_substituidas"]),
                                                          PropostaComercial.status == "substituida").values(status="enviada"))
    servico.auditar(s, conversa.conta_id, "worker", "resposta_cancelada_desfeita", "conversa", conversa.id,
                    {"grupo": antes["grupo"], "estagio_voltou_para": antes["estagio"]})


def _conferir_valor_da_previa(s: Session, conversa: WhatsappConversa) -> None:
    """O valor sai logo depois do link da prévia. Se o cliente escreveu antes de ele sair, o gateway cancelou esse balão: a
    proposta não foi vista (deixa de valer) e a próxima resposta tem de trazer o valor (`falta_dizer_o_valor`)."""
    estado = dict(conversa.estado_comercial or {})
    ref = estado.get("valor_da_previa")
    if not ref:
        return
    status = s.execute(select(WhatsappOutbox.status).where(WhatsappOutbox.id == ref["outbox_id"])).scalar_one_or_none()
    if status in ("aguardando_envio", "envio_em_andamento"):
        return  # ainda pode sair: decide depois
    estado.pop("valor_da_previa")
    if status in ("cancelado", "falhou"):
        prop = s.get(PropostaComercial, ref["proposta_id"])
        if prop is not None and prop.status == "enviada":
            prop.status = "substituida"
        estado["falta_dizer_o_valor"] = True
    conversa.estado_comercial = estado


def _sem_repeticao(session: Session, conversa: WhatsappConversa, texto: str) -> str:
    """Tira os balões quase iguais a algo que já mandamos nesta conversa (ex.: "assim que a prévia ficar pronta te mando")."""
    from difflib import SequenceMatcher

    def norm(t: str) -> str:
        t = re.sub(r"\W+", " ", sem_acento(t)).strip()
        return _ABERTURA.sub("", t)  # "Fechado! Assim que..." repete "Assim que..."

    def ja_dito(b: str) -> bool:
        # Fração do balão novo que já aparece, na mesma ordem, num balão anterior.
        return any(sum(m.size for m in SequenceMatcher(None, b, a, autojunk=False).get_matching_blocks()) / len(b) > 0.85
                   for a in anteriores)

    saidas = session.execute(
        select(WhatsappMensagem.id, WhatsappMensagem.texto).where(
            WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.direcao == "saida",
            WhatsappMensagem.estado_transporte.not_in(NAO_ENVIADAS), WhatsappMensagem.texto.is_not(None),
        )
    ).all()
    ultima_saida = max((i for i, _ in saidas), default=0)
    do_cliente = session.execute(
        select(WhatsappMensagem.texto).where(WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.direcao == "entrada", servico.escrita_pela_pessoa(),
                                             WhatsappMensagem.id > ultima_saida)
    ).scalars().all()
    # O cliente perguntou (de novo) preço/prazo: repetir a RESPOSTA é o certo, mas só ela; o resto (ex.: a oferta da prévia
    # outra vez) continua sem repetição.
    pode_repetir = any(t and (pediu_preco(t) or pediu_prazo(t)) for t in do_cliente)
    anteriores = [norm(b) for _, t in saidas for b in dividir_em_baloes(t)]
    novos = [b for b in dividir_em_baloes(texto)
             if len(norm(b)) < 25 or (pode_repetir and _RESPONDE_PRECO_OU_PRAZO.search(norm(b))) or not ja_dito(norm(b))]
    return "\n\n".join(novos)


# Balão que responde preço/prazo (texto já normalizado: minúsculo, sem acento, pontuação virou espaço).
_RESPONDE_PRECO_OU_PRAZO = re.compile(r"\b(r \d|\d+ reais|valor|valores|preco|precos|prazo|horas|dias|parcel\w*|entrada|pix)\b")


_ABERTURA = re.compile(r"^((fechado|perfeito|combinado|show|valeu|beleza|certo|ok|otimo|boa|entao|entendi|claro|pode deixar)\s+)+")


def _assunto_encerrado(session: Session, conversa: WhatsappConversa) -> bool:
    """Nossa última fala enviada não termina em pergunta e não acabou de trazer a proposta (aí "ok" pode ser um aceite)."""
    ultima = session.execute(
        select(WhatsappMensagem.texto).where(
            WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.direcao == "saida",
            WhatsappMensagem.estado_transporte.not_in(NAO_ENVIADAS),
        ).order_by(WhatsappMensagem.id.desc()).limit(1)
    ).scalar_one_or_none()
    if not ultima or ultima.rstrip().endswith("?"):
        return False
    aguardando = session.execute(
        select(PropostaComercial.id).where(PropostaComercial.conversa_id == conversa.id, PropostaComercial.status == "enviada")
    ).first() is not None
    return not (aguardando and "R$" in ultima) or conversa.estagio == "aceita"


_SIM = re.compile(r"^\W*(sim|pode|pode sim|pode ser|quero|quero sim|claro|manda|ok|okay|t[aá] bom|tabom|beleza|bora|podemos( ver)?|"
                  r"gostaria|aceito|com certeza|por favor|perfeito|vamos)\b", re.I)
_PERGUNTA_ABERTA = re.compile(r"em que (posso|podemos)|como (posso|podemos) (te |lhe )?ajudar|quem (é|e|fala)|qual (o )?seu nome", re.I)
_HESITOU = re.compile(r"\bagora n[aã]o\b|\bno momento n[aã]o\b|\bvou (ver|avaliar|pensar|verificar|retornar|analisar)\b|"
                      r"\bdepois (eu )?(vejo|falo|retorno)\b|\bmais (pra|para) frente\b|\bvou conversar\b", re.I)
_RECUSA_FIRME = re.compile(r"n[aã]o (tenho|temos) interesse|n[aã]o quero|n[aã]o precisamos|j[aá] (temos|tenho|contratamos)", re.I)
_PEDIU_DESCONTO = re.compile(r"desconto|condi[cç][aã]o (especial|melhor)|abatimento|faz por|fazer por|mais barat|valor menor|"
                             r"melhorar (o |esse )?(valor|pre[cç]o)|negociar", re.I)


def _sinais_da_conversa(session: Session, conversa: WhatsappConversa, novas: list, estado: dict, preco_ja_dito: bool) -> dict:
    """Sinais objetivos para o validador : já se apresentou? o cliente aceitou a prévia oferecida?
    hesitou depois de ver prévia/preço? pediu desconto? o preço já foi dito?"""
    # Só o que CHEGOU ao cliente. "envio_em_andamento" não conta: o gateway cancela os balões ainda não digitados quando o
    # cliente escreve no meio (a apresentação "em trânsito" foi cancelada e a nova foi barrada
    # como reapresentação, mandando a conversa para humano).
    nossas = session.execute(
        select(WhatsappMensagem.texto).where(WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.direcao == "saida",
                                             WhatsappMensagem.texto.is_not(None),
                                             WhatsappMensagem.estado_transporte.in_(("aceita", "entregue", "lida")))
        .order_by(WhatsappMensagem.id)
    ).scalars().all()
    textos_novos = [m.texto for m in novas if m.texto]
    ja_apresentou = any(re.search(r"\bsou d[ao]\b|procurei .{0,40}no google", t or "", re.I) for t in nossas)
    # a oferta pode estar 2-3 mensagens atrás (ex.: oferta -> recusa -> despedida -> "pensando bem, pode mandar")
    ofereceu_previa = any(re.search(r"pr[eé]via", t or "", re.I) and (t or "").rstrip().endswith("?") for t in nossas[-3:])
    aceitou = (ofereceu_previa and not estado.get("previa") and any(_SIM.search(t) for t in textos_novos)
               and not any(_PERGUNTA_ABERTA.search(t) for t in textos_novos))
    viu_algo = estado.get("previa") == "enviada" or preco_ja_dito
    hesitou = viu_algo and any(_HESITOU.search(t) for t in textos_novos) and not any(_RECUSA_FIRME.search(t) for t in textos_novos)
    return {"ja_apresentou": ja_apresentou, "cliente_aceitou_previa": aceitou, "cliente_hesitou": hesitou,
            "cliente_pediu_desconto": any(_PEDIU_DESCONTO.search(t) for t in textos_novos), "depois_do_preco": preco_ja_dito}


def _turno_da_qualificacao(session: Session, conversa: WhatsappConversa) -> int:
    """0 = o cliente ainda não respondeu à 1ª pergunta; N = número de "rodadas" de resposta do cliente desde então
    (mensagens seguidas do cliente contam como uma rodada só)."""
    primeira = (conversa.estado_comercial or {}).get("primeira_pergunta_msg_id")
    if not primeira:
        return 0
    msgs = session.execute(
        select(WhatsappMensagem).where(WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.id > primeira).order_by(WhatsappMensagem.id)
    ).scalars().all()
    rodadas, anterior_era_cliente = 0, False
    for m in msgs:
        if m.direcao == "saida":
            if m.estado_transporte not in NAO_ENVIADAS:
                anterior_era_cliente = False
        elif (m.meta or {}).get("automatica"):
            continue  # resposta automática do WhatsApp Business não é a pessoa respondendo
        elif not anterior_era_cliente:
            rodadas += 1
            anterior_era_cliente = True
    return rodadas


def _dia_local_inicio(agora: datetime, tz: str) -> datetime:
    from zoneinfo import ZoneInfo
    from datetime import timezone
    return agora.astimezone(ZoneInfo(tz)).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def _orcamento_deepseek_esgotado(session: Session, conta: WhatsappConta, limites: dict, agora: datetime) -> bool:
    inicio = _dia_local_inicio(agora, conta.timezone)
    chamadas, tokens = session.execute(
        select(func.count(), func.coalesce(func.sum(WhatsappAiRun.tokens_entrada + WhatsappAiRun.tokens_saida), 0))
        .where(WhatsappAiRun.criado_em >= inicio, WhatsappAiRun.modelo.is_not(None))
    ).one()
    return chamadas >= limites["deepseek_max_chamadas_dia"] or tokens >= limites["deepseek_max_tokens_dia"]


def _saida(session: Session, conta, conversa, aut, texto: str, *, acao: str, primeiro: bool = False, transicao: bool = False,
           pergunta: bool = False, proposta_id: int | None = None):
    """Modo automático: enfileira na outbox (o gateway envia). Modo copiloto: só grava a SUGESTÃO (nada é enviado)."""
    if servico.modo_de_envio(session) == "automatico":
        return servico.novas_saidas_em_baloes(session, conta, conversa, aut, texto, "ia", primeiro_contato=primeiro, transicao=transicao)[-1]
    return servico.nova_sugestao(session, conversa, texto, acao=acao, primeiro_contato=primeiro, transicao=transicao,
                                 pergunta=pergunta, proposta_id=proposta_id)


def _escalar(session: Session, conta, conversa, aut, job, motivo: str, texto: str | None, necessidade: str | None = None) -> None:
    conversa.controle, conversa.motivo_escalada = "humano", motivo
    conversa.versao += 1
    if necessidade:
        session.add(DemandaComercial(conversa_id=conversa.id, descricao=necessidade))
    if texto:
        _saida(session, conta, conversa, aut, texto, acao="escalar", transicao=True)
    servico.auditar(session, conta.id, "worker", "escalar_para_humano", "conversa", conversa.id, {"motivo": motivo})
    session.flush()
    servico.notificar_escalada(session, conta, conversa, motivo)


def processar_job(session_factory: sessionmaker, job_id: int, llm: LlmFn, agora: datetime | None = None) -> str:
    """Processa um job já reivindicado. Devolve um rótulo do resultado (útil nos testes)."""
    agora = agora or agora_utc()
    with session_factory() as s:
        job = s.get(WhatsappJob, job_id)
        conversa = s.get(WhatsappConversa, job.conversa_id, with_for_update=True)
        conta = s.get(WhatsappConta, job.conta_id)
        pol = politica_ativa(s)
        cfg, lim = pol.config, servico.limites_efetivos(pol.config["limites"], conta)
        aut = autorizacao_ativa(s, conta.id, conversa.contato_id, agora)

        if aut is None or suprimido(s, conta.id, conversa.contato_id):
            _concluir(job, "cancelado", "sem_autorizacao_ativa_ou_suprimido")
            s.commit()
            return "cancelado_sem_autorizacao"
        if conversa.controle != "automatizada":
            _concluir(job, "cancelado", f"controle_{conversa.controle}")
            s.commit()
            return "cancelado_controle"
        if not conta.automacao_habilitada:  # pausado: mantém a fila; ao retomar, tudo é reavaliado
            job.status, job.proxima_execucao_em = "pendente", agora + timedelta(seconds=30)
            s.commit()
            return "adiado_pausa"
        if not cfg.get("vendas_ativas"):
            # Conversa de venda ainda NÃO liberada pelo operador: nenhuma chamada ao modelo, atendimento humano.
            conversa.controle, conversa.motivo_escalada = "humano", "automacao_de_venda_desativada"
            conversa.versao += 1
            servico.auditar(s, conta.id, "worker", "automacao_de_venda_desativada", "conversa", conversa.id)
            _concluir(job)
            s.commit()
            return "humano_venda_desativada"
        # Horário e limites só valem para ENVIO automático; no copiloto a sugestão é gerada a qualquer hora.
        if servico.modo_de_envio(s) == "automatico" and not dentro_da_janela(agora, conta.timezone, lim):
            job.status, job.proxima_execucao_em = "pendente", proximo_inicio(agora, conta.timezone, lim)
            s.commit()
            return "adiado_horario"
        if _orcamento_deepseek_esgotado(s, conta, lim, agora):
            servico.alternar_kill_switch(s, True, "sistema", "orcamento_deepseek_esgotado")
            job.status, job.proxima_execucao_em = "pendente", agora + timedelta(minutes=30)
            s.commit()
            return "pausado_orcamento"

        primeiro = job.tipo == "primeiro_contato"
        if primeiro and servico.modo_de_envio(s) == "automatico":
            seguro = modo_seguro.estado(s, conta.id)
            if seguro.segurando(agora):  # o WhatsApp pediu calma: nem escreve a abordagem (respostas a clientes seguem)
                job.status, job.proxima_execucao_em = "pendente", agora + modo_seguro.ESPERA if seguro.parado else seguro.ate
                s.commit()
                return "adiado_modo_seguro"
            # Espaça já na GERAÇÃO: depois de uma pausa, vários jobs atrasados acordam juntos; sem isto a IA escreveria todos
            # de uma vez e eles sairiam colados no intervalo mínimo.
            ultimo = ultimo_primeiro_contato(s, conta.id)
            if ultimo is not None and agora < ultimo + intervalo_sorteado(lim, job.id):
                job.status, job.proxima_execucao_em = "pendente", ultimo + intervalo_sorteado(lim, job.id)
                s.commit()
                return "adiado_intervalo"
        _desfazer_resposta_que_nao_saiu(s, conversa)
        _conferir_valor_da_previa(s, conversa)
        versao_lida = conversa.versao
        ultima_saida = s.execute(
            select(func.max(WhatsappMensagem.id)).where(
                WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.direcao == "saida",
                WhatsappMensagem.estado_transporte.not_in(NAO_ENVIADAS),
            )
        ).scalar_one() or 0
        novas = s.execute(
            select(WhatsappMensagem).where(
                WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.direcao == "entrada", servico.escrita_pela_pessoa(), WhatsappMensagem.id > ultima_saida
            ).order_by(WhatsappMensagem.id)
        ).scalars().all()
        texto_novo = "\n".join(m.texto or "" for m in novas if (m.texto or "").strip())
        # Follow-up só se o cliente continua calado; se ele escreveu nesse meio-tempo, vira resposta normal.
        follow_up = job.tipo == "follow_up" and not novas

        # Gatilhos determinísticos: não dependem do modelo.
        if not primeiro:
            textos = [m.texto or "" for m in novas]
            if any(pedido_de_parar(t) for t in textos):  # qualquer mensagem do lote basta
                servico.suprimir(s, conta.id, conversa.contato_id, "descadastro", "cliente_pediu_para_parar")
                _concluir(job)
                s.commit()
                return "suprimido"
            if conversa.estagio == "aceita" and any(m.tipo in ("imagem", "documento") for m in novas):
                # Depois do aceite, arquivo = provável comprovante. NUNCA marca como pago: só avisa o operador para conferir.
                _escalar(s, conta, conversa, aut, job, "possivel_comprovante",
                         "Recebi, obrigado! Vou passar pra equipe conferir e já te retorno por aqui.")
                _concluir(job)
                s.commit()
                return "escalado_comprovante"
            midias = [m for m in novas if _midia_sem_leitura(m)]
            if midias and any(_FALA_DE_PAGAMENTO.search(m.texto or "") for m in novas):
                # Arquivo falando de pagamento: pode ser comprovante. Nunca marca como pago: só avisa o operador.
                _escalar(s, conta, conversa, aut, job, "possivel_comprovante",
                         "Recebi, obrigado! Vou passar pra equipe conferir e já te retorno por aqui.")
                _concluir(job)
                s.commit()
                return "escalado_comprovante"
            if midias and not texto_novo:
                inicio = job.primeira_entrada_em or job.criado_em
                if inicio and agora < inicio + ESPERA_TEXTO_DA_MIDIA:  # quase sempre o texto vem logo depois do print
                    job.status, job.proxima_execucao_em = "pendente", inicio + ESPERA_TEXTO_DA_MIDIA
                    s.commit()
                    return "aguardando_texto_da_midia"
                _saida(s, conta, conversa, aut, _pedir_por_escrito(midias), acao="responder", pergunta=True)
                servico.auditar(s, conta.id, "worker", "midia_pediu_texto", "conversa", conversa.id, {"tipos": [m.tipo for m in midias]})
                _concluir(job)
                s.commit()
                return "pediu_texto_da_midia"
            if any(pedido_de_humano(t) for t in textos):
                _escalar(s, conta, conversa, aut, job, "pedido_de_atendimento_humano", TEXTO_HANDOFF)
                _concluir(job)
                s.commit()
                return "escalado_pedido_humano"
            if novas and all(so_reconhecimento(t) for t in textos) and _assunto_encerrado(s, conversa):
                # "ok", "obrigado", "👍" depois de uma fala nossa que não perguntou nada: uma pessoa não responderia.
                # A marca diz à tela que o silêncio foi decisão (senão a conversa aparecia como "parada").
                for m in novas:
                    m.meta = {**(m.meta or {}), "sem_resposta": "reconhecimento"}
                _concluir(job)
                s.commit()
                return "sem_resposta_reconhecimento"

        proposta = s.execute(
            select(PropostaComercial).where(PropostaComercial.conversa_id == conversa.id, PropostaComercial.status == "enviada")
            .order_by(PropostaComercial.id.desc()).limit(1)
        ).scalar_one_or_none()
        recentes = s.execute(
            select(WhatsappMensagem).where(WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.id <= (novas[0].id - 1 if novas else 10**9))
            .order_by(WhatsappMensagem.id.desc()).limit(20)
        ).scalars().all()[::-1]
        historico = [{"de": {"cliente": "cliente", "ia": "nos", "operador": "nos"}[m.autoria], "texto": _texto_para_ia(m)} for m in recentes
                     if _texto_para_ia(m) and not (m.direcao == "saida" and m.estado_transporte in NAO_ENVIADAS)
                     and not (m.meta or {}).get("automatica")]
        lead = _lead_para_prompt(s, conversa)
        estado = dict(conversa.estado_comercial or {})
        turno = _turno_da_qualificacao(s, conversa)
        textos_do_cliente = s.execute(
            select(WhatsappMensagem.texto).where(WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.direcao == "entrada", servico.escrita_pela_pessoa())
        ).scalars().all()
        pedidos_de_preco = sum(1 for t in textos_do_cliente if t and pediu_preco(t))
        if previas.config_previa(cfg)["ativa"] and estado.get("previa") != "descartada":
            # Com prévia: o bot não puxa o assunto preço antes dela, mas quem PERGUNTA recebe o valor na hora (
            # antes só na segunda vez). O valor também sai sozinho junto com a prévia (previas.texto_valor).
            preco_liberado = proposta is not None or estado.get("previa") == "enviada" or pedidos_de_preco >= 1
        else:
            # Sem prévia: preço depois de interesse (respondeu à apresentação), quando perguntar o valor, ou com proposta vigente.
            preco_liberado = proposta is not None or turno >= 2 or pedidos_de_preco >= 1
        mensagens = montar_mensagens(
            cfg, lead, {**{k: v for k, v in estado.items() if k not in ("primeira_pergunta_msg_id", "valor_da_previa", _ANTES_DA_RESPOSTA)}, "turno_da_qualificacao": turno,
                        "saudacao_do_momento": saudacao(agora, conta.timezone), "preco_liberado": preco_liberado,
                        # Alterna a pergunta da prévia entre as conversas (o modelo sozinho sempre escolhe a mesma).
                        "pergunta_de_previa": PERGUNTAS_DE_PREVIA[conversa.id % len(PERGUNTAS_DE_PREVIA)]},
            {"pacote": proposta.pacote, "itens": proposta.itens, "setup_centavos": proposta.setup_centavos,
             "mensalidade_centavos": proposta.mensalidade_centavos} if proposta else None,
            conversa.resumo, historico, [_texto_para_ia(m) for m in novas if _texto_para_ia(m)], primeiro, follow_up=follow_up,
        )
        # Quem perguntou o valor ou já viu a prévia não precisa responder pergunta nenhuma antes de receber a proposta.
        descoberta = _descoberta_ok(s, conversa) or pedidos_de_preco >= 1 or estado.get("previa") == "enviada"
        ja_propos = s.execute(select(PropostaComercial.id).where(PropostaComercial.conversa_id == conversa.id,
                                                                  PropostaComercial.status.in_(("enviada", "substituida", "aceita")))).first()
        # Perguntou o valor e ainda não tem proposta: a resposta TEM de trazer o preço.
        cliente_pediu_preco = (not follow_up and preco_liberado and ja_propos is None
                               and any(pediu_preco(m.texto) for m in novas if m.texto))
        cliente_pediu_prazo = not follow_up and any(pediu_prazo(m.texto) for m in novas if m.texto)
        primeira_proposta = s.execute(
            select(PropostaComercial.id).where(PropostaComercial.conversa_id == conversa.id,
                                               PropostaComercial.status.in_(("enviada", "substituida", "aceita"))).limit(1)
        ).first() is None  # sugerida/descartada não conta: o cliente nunca viu
        sinais = {} if follow_up else _sinais_da_conversa(s, conversa, novas, estado, proposta is not None or ja_propos is not None)
        conversa_id, conta_id, contato_id = conversa.id, conta.id, conversa.contato_id
        s.commit()  # libera o lock ANTES de chamar o modelo

    decisao, orcamento, runs = None, None, []
    ultimo_erro = None
    rejeitada_pelo_validador = False  # texto do modelo violou regra (≠ falha de rede/API)
    for tentativa in range(2):
        t0 = time.monotonic()
        try:
            bruto, tin, tout = llm(mensagens if ultimo_erro is None else mensagens + [
                {"role": "user", "content": f"Sua resposta anterior foi rejeitada ({ultimo_erro}). Corrija e responda só com o JSON."}
            ])
            d = parse_decisao(bruto)
            with session_factory() as s2:
                cfg2 = politica_ativa(s2).config
            decisao, orcamento = validar_decisao(d, cfg2, descoberta, proposta is not None, primeira_proposta, preco_liberado,
                                                 cliente_pediu_preco, cliente_pediu_prazo, sem_saudacao=turno >= 2, **sinais)
            if primeiro and decisao.acao not in ("responder", "perguntar"):
                raise DecisaoInvalida("primeiro_contato_deve_ser_mensagem_de_abordagem")
            if follow_up and decisao.acao not in ("responder", "perguntar", "encerrar"):
                raise DecisaoInvalida("follow_up_deve_ser_lembrete_curto")
            runs.append((tin, tout, int((time.monotonic() - t0) * 1000), decisao.model_dump(), "ok", None))
            break
        except ERROS_DE_BANCO:
            raise  # queda de conexão com o banco não é falha de geração: o ciclo reagenda o job sem escalar
        except DecisaoInvalida as exc:
            ultimo_erro, rejeitada_pelo_validador = str(exc), True
            runs.append((0, 0, int((time.monotonic() - t0) * 1000), None, "rejeitada", ultimo_erro))
        except Exception as exc:  # falha de rede/API: registra, nunca inventa resposta
            ultimo_erro, rejeitada_pelo_validador = f"{type(exc).__name__}: {str(exc)[:200]}", False
            runs.append((0, 0, int((time.monotonic() - t0) * 1000), None, "erro", ultimo_erro))
            break

    with session_factory() as s:
        job = s.get(WhatsappJob, job_id)
        conversa = s.get(WhatsappConversa, conversa_id, with_for_update=True)
        conta = s.get(WhatsappConta, conta_id)
        pol = politica_ativa(s)
        for tin, tout, ms, dec, val, erro in runs:
            s.add(WhatsappAiRun(conversa_id=conversa_id, job_id=job_id, modelo="deepseek-chat", prompt_versao=PROMPT_VERSAO,
                                politica_versao=pol.versao, tokens_entrada=tin, tokens_saida=tout, latencia_ms=ms, decisao=dec,
                                validacao=val, erro=erro))
        aut = autorizacao_ativa(s, conta_id, contato_id, agora)

        # A conversa mudou enquanto o modelo pensava (nova mensagem, pausa, revogação...): descarta e recalcula.
        if conversa.versao != versao_lida or aut is None or conversa.controle != "automatizada" or not conta.automacao_habilitada:
            s.add(WhatsappAiRun(conversa_id=conversa_id, job_id=job_id, validacao="descartada", erro="conversa_mudou_durante_a_geracao"))
            if aut is not None and conversa.controle == "automatizada" and conta.automacao_habilitada:
                pendente = s.execute(
                    select(WhatsappJob.id).where(WhatsappJob.conversa_id == conversa_id, WhatsappJob.status == "pendente", WhatsappJob.id != job_id)
                ).first()
                if pendente is None:  # ninguém vai reprocessar: reagenda este
                    job.status, job.proxima_execucao_em = "pendente", agora
                else:
                    _concluir(job, "cancelado", "superado_por_nova_mensagem")
            else:
                _concluir(job, "cancelado", "conversa_mudou_durante_a_geracao")
            s.commit()
            return "descartado_conversa_mudou"

        if decisao is None:
            falhas = (conversa.estado_comercial or {}).get("falhas_geracao", 0) + 1
            conversa.estado_comercial = {**(conversa.estado_comercial or {}), "falhas_geracao": falhas}
            if job.tentativas >= 2 or rejeitada_pelo_validador:
                _escalar(s, conta, conversa, aut, job, f"falha_repetida_de_geracao:{ultimo_erro}", None)
                _concluir(job, "concluido", ultimo_erro)
                s.commit()
                return "escalado_falha_geracao"
            job.status, job.proxima_execucao_em, job.erro = "pendente", agora + timedelta(seconds=30 * job.tentativas), ultimo_erro
            s.commit()
            return "reagendado_erro"

        return _aplicar(s, conta, conversa, aut, job, decisao, orcamento, pol, primeiro, agora, follow_up=follow_up)


def _aplicar(s: Session, conta, conversa, aut, job, d: Decisao, orcamento, pol, primeiro: bool, agora: datetime,
             follow_up: bool = False) -> str:
    estado = dict(conversa.estado_comercial or {})
    # Como a conversa estava ANTES desta resposta: se ela for cancelada sem sair (o cliente escreveu de novo), volta a isto.
    antes = {"estagio": conversa.estagio, "estado": {k: v for k, v in estado.items() if k != _ANTES_DA_RESPOSTA}}
    estado.pop(_ANTES_DA_RESPOSTA, None)
    estado["falhas_geracao"] = 0
    if follow_up:  # conta ao gerar (não ao enviar): um lembrete descartado no copiloto não vira outro
        estado["follow_ups"] = int(estado.get("follow_ups", 0)) + 1
    if d.caminho != "indefinido":
        estado["caminho"] = d.caminho
    if d.estagio_sugerido and d.acao in ("responder", "perguntar"):
        conversa.estagio = d.estagio_sugerido if d.estagio_sugerido not in ("aceita", "proposta") else conversa.estagio
    resultado = d.acao

    if d.acao == "escalar":
        conversa.estado_comercial = estado
        _escalar(s, conta, conversa, aut, job, d.motivo_escalada or "escalada_pelo_modelo", d.texto, d.necessidade_texto)
        _concluir(job)
        s.commit()
        return "escalado"

    if d.acao == "encerrar":
        motivo = d.motivo_encerramento or "outro"
        if motivo in ("descadastro", "numero_errado"):
            servico.suprimir(s, conta.id, conversa.contato_id, motivo, "cliente_via_modelo")
        else:
            conversa.controle, conversa.versao = "encerrada", conversa.versao + 1
            conversa.estagio = "perdida"
            estado["encerrada_por"] = "ia"  # se o cliente voltar atrás, a conversa reabre (servico.cliente_voltou_atras)
            if d.texto:
                _saida(s, conta, conversa, aut, d.texto, acao="encerrar", transicao=True)
        conversa.estado_comercial = estado
        _concluir(job)
        s.commit()
        return "encerrado"

    automatico = servico.modo_de_envio(s) == "automatico"
    conversa.versao += 1  # a saída carrega a versão pós-decisão; qualquer entrada nova a invalida
    if d.acao == "perguntar" and automatico:
        estado["perguntas_descoberta"] = estado.get("perguntas_descoberta", 0) + 1  # no copiloto conta ao confirmar o envio
    nova_prop = None
    substituidas: list[int] = []
    if d.acao == "propor" and orcamento is not None:
        if automatico:
            substituidas = list(s.execute(select(PropostaComercial.id).where(
                PropostaComercial.conversa_id == conversa.id, PropostaComercial.status == "enviada")).scalars())
            s.execute(update(PropostaComercial).where(PropostaComercial.conversa_id == conversa.id, PropostaComercial.status == "enviada").values(status="substituida"))
        nova_prop = PropostaComercial(
            conversa_id=conversa.id, politica_versao=pol.versao, pacote=orcamento.pacote, itens=orcamento.itens,
            setup_centavos=orcamento.setup_centavos, mensalidade_centavos=orcamento.mensalidade_centavos, desconto_pct=orcamento.desconto_bp,
            status="enviada" if automatico else "sugerida",  # no copiloto só vira "enviada" quando o operador confirma o envio
        )
        s.add(nova_prop)
        s.flush()
        if automatico:
            conversa.estagio = "proposta"
    texto_saida = d.texto or ""
    if _CITA_REAIS.search(texto_saida):
        estado.pop("falta_dizer_o_valor", None)
    if d.acao in ("responder", "perguntar") and not primeiro:
        texto_saida = _sem_repeticao(s, conversa, texto_saida)
        if not texto_saida:  # tudo o que ia dizer já foi dito: melhor ficar quieto do que repetir
            conversa.estado_comercial = estado
            _concluir(job)
            s.commit()
            return "sem_resposta_repetida"
    if d.acao == "registrar_aceite":
        prop = s.execute(
            select(PropostaComercial).where(PropostaComercial.conversa_id == conversa.id, PropostaComercial.status == "enviada")
            .order_by(PropostaComercial.id.desc()).limit(1)
        ).scalar_one()
        pix = servico.baloes_pix(pol.config, prop)
        if pix:  # depois da confirmação da IA, o Pix sai em balões próprios (template fixo, chave da política)
            texto_saida = "\n\n".join([texto_saida, *pix]) if texto_saida.strip() else "\n\n".join(pix)
            acao_aud = "pagamento_na_entrega_avisado" if pix == [servico.MSG_PAGAMENTO_NA_ENTREGA] else "pix_enviado_apos_aceite"
            servico.auditar(s, conta.id, "worker", acao_aud, "proposta", prop.id)
        prop.status = "aceita"
        aceite = AceiteComercial(proposta_id=prop.id)
        s.add(aceite)
        s.flush()
        servico.notificar_aceite(s, conta, conversa, prop, aceite.id)  # falha aqui nunca desfaz o aceite
        conversa.estagio = "aceita"
        conversa.motivo_escalada = "aceite_registrado_aguardando_operador"  # pagamento/contrato seguem com o operador
        servico.auditar(s, conta.id, "worker", "aceite_registrado", "proposta", prop.id)
    portfolio = (pol.config.get("portfolio") or {}).get("url")
    if d.mostrar_portfolio and portfolio and not estado.get("portfolio_mostrado"):
        # A IA só apresenta o exemplo; o link vem da política, num balão próprio (ela nunca escreve links).
        texto_saida = "\n\n".join(x for x in (texto_saida, portfolio) if x.strip())
        estado["portfolio_mostrado"] = True
    if d.pedido_previa and previas.config_previa(pol.config)["ativa"] and previas.solicitar(s, conversa, d.pedido_previa, agora):
        estado["previa"] = "pedida"
    if not automatico:
        _saida(s, conta, conversa, aut, texto_saida, acao=d.acao, primeiro=primeiro, pergunta=(d.acao == "perguntar" or primeiro),
               proposta_id=nova_prop.id if nova_prop else None)
        conversa.estado_comercial = estado
        _concluir(job)
        s.commit()
        return f"sugestao_{resultado}"
    outs = servico.novas_saidas_em_baloes(s, conta, conversa, aut, texto_saida, "ia", primeiro_contato=primeiro)
    # A pergunta fica no último balão: a descoberta conta o que o cliente responder depois dele.
    if d.acao == "perguntar" and "primeira_pergunta_msg_id" not in estado:
        estado["primeira_pergunta_msg_id"] = outs[-1].mensagem_id
    if primeiro and "primeira_pergunta_msg_id" not in estado:
        estado["primeira_pergunta_msg_id"] = outs[-1].mensagem_id  # a abordagem termina com pergunta de descoberta
    if not primeiro and d.acao != "registrar_aceite":  # aceite é do cliente, não da nossa mensagem: nunca se desfaz
        estado[_ANTES_DA_RESPOSTA] = {**antes, "grupo": outs[0].id, "proposta_id": nova_prop.id if nova_prop else None,
                                      "propostas_substituidas": substituidas}
    conversa.estado_comercial = estado

    # O 1º balão decide pela resposta inteira (os seguintes são reavaliados um a um pelo gateway, na hora de sair).
    veredito = avaliar_outbox(s, outs[0], agora)
    if veredito.acao == "cancelar":
        for out in outs:
            out.status, out.erro = "cancelado", veredito.motivo
        if veredito.pausar_conversa:
            conversa.controle, conversa.motivo_escalada = "humano", veredito.motivo
    elif veredito.acao == "adiar" and veredito.ate:
        for out in outs:
            out.agendado_para = veredito.ate
    _concluir(job)
    s.commit()
    return f"outbox_{resultado}"


def executar_ciclo(session_factory: sessionmaker, llm: LlmFn, agora: datetime | None = None, max_jobs: int = 20) -> int:
    agora = agora or agora_utc()
    with session_factory() as s:
        servico.obter_conta(s)
        politica_ativa(s)
        s.commit()
        recuperar_leases(s, agora)
        s.commit()
        servico.ingerir_eventos(s, agora)
        s.commit()
        agendar_follow_ups(s, agora)
        s.commit()
        servico.repor_cancelados_por_politica(s, agora)  # política nova não pode sumir com abordagens/respostas da fila
        s.commit()
        servico.repor_falhas_de_envio(s, agora)  # abordagem recusada na queda do chip ganha uma nova tentativa
        s.commit()
    try:
        with session_factory() as s:
            # Mudou o conjunto de números que abordam (chip pareado/caiu)? Remonta a fila pendente entre eles.
            movidos = fila.redistribuir(s, agora)
            s.commit()
            # Chip travado (fora do ar com abordagem parada) ou com automação desligada: os leads dele vão para outro número.
            liberados = fila.liberar_presos(s, agora)
            s.commit()
        if movidos:
            print(f"[worker] fila redistribuída: {len(movidos)} lead(s) mudaram de número", file=sys.stderr)
        if liberados:
            print(f"[worker] {len(liberados)} abordagem(ns) presa(s) em número parado voltaram para a fila", file=sys.stderr)
    except ERROS_DE_BANCO:
        raise  # banco fora: o resto do ciclo também falharia; o laço principal espera e avisa uma vez só
    except Exception as exc:  # nunca derruba o ciclo: na pior hipótese a fila fica como estava
        print(f"[worker] redistribuir fila falhou: {type(exc).__name__}: {str(exc).splitlines()[0][:200]}", file=sys.stderr)
    with session_factory() as s:
        previas.enviar_aprovadas(s, agora)
        s.commit()
    feitos = 0
    for _ in range(max_jobs):
        with session_factory() as s:
            job = reivindicar_job(s, agora)
            job_id = job.id if job else None
        if job_id is None:
            break
        try:
            processar_job(session_factory, job_id, llm, agora)
        except Exception as exc:
            with session_factory() as s:
                j = s.get(WhatsappJob, job_id)
                if isinstance(exc, ERROS_DE_BANCO):  # a conexão caiu: o job não teve culpa, volta para a fila já
                    j.tentativas = max(0, j.tentativas - 1)
                    j.status, j.proxima_execucao_em = "pendente", agora + timedelta(seconds=15)
                else:
                    j.status = "falhou" if j.tentativas >= MAX_TENTATIVAS_JOB else "pendente"
                    j.proxima_execucao_em = agora + timedelta(seconds=30 * j.tentativas)
                j.erro = f"{type(exc).__name__}: {str(exc)[:300]}"
                s.commit()
            print(f"[worker] job {job_id} falhou: {type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
        feitos += 1
    return feitos


def main(argv: list[str]) -> int:
    from dotenv import load_dotenv
    import os
    from db.models import get_engine
    from etapa7_whatsapp.llm import criar_llm_deepseek

    load_dotenv()
    session_factory = sessionmaker(bind=get_engine(os.environ["DATABASE_URL"]), future=True)
    llm = criar_llm_deepseek()
    from api.services.backup_service import BackupAutomatico
    from etapa7_whatsapp.quedas import AvisoDeQueda

    print("[worker] etapa7 iniciado (a conversa de venda só roda se `vendas_ativas` estiver true na política).")
    queda = AvisoDeQueda("worker")
    backup = BackupAutomatico(os.environ["DATABASE_URL"], escrever=lambda t: print(t, file=sys.stderr, flush=True))
    while True:
        try:
            executar_ciclo(session_factory, llm)
            queda.funcionou()
            if "--uma-vez" not in argv:
                backup.talvez()  # um pg_dump por dia, numa thread: o ciclo não espera
        except ERROS_DE_BANCO as exc:  # queda de conexão: espera e segue (antes o processo caía e o PM2 reiniciava em loop)
            queda.falhou(exc)
            time.sleep(3.0)
        if "--uma-vez" in argv:
            return 0
        time.sleep(1.0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
