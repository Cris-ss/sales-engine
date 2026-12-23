"""Fila de abordagem: escolher leads (ex.: importados do CSV) e agendar o primeiro contato de cada um no ritmo da
política — limite por dia, janela de horário e intervalo mínimo, com um acréscimo aleatório entre um e outro.

Agendar = autorizar o número (o mesmo clique explícito do operador, em lote) e marcar QUANDO o job de primeiro
contato pode rodar. No copiloto, a sugestão aparece na hora marcada; no automático, o gateway envia e ainda
repete todas as travas (limite/dia, intervalo, horário) no instante do envio.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Callable
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from api.persistence.whatsapp_models import (
    WhatsappAuditoria, WhatsappAutorizacao, WhatsappConta, WhatsappContato, WhatsappConversa, WhatsappJob, WhatsappMensagem,
    WhatsappOutbox, WhatsappSupressao,
)
from db.models import Empresa, LeadScore, Nicho
from etapa6_whatsapp.whatsapp_link import escolher_telefone
from etapa7_whatsapp import modo_seguro, servico
from etapa7_whatsapp.guards import agora_utc, autorizacao_ativa, suprimido
from etapa7_whatsapp.horario import proximo_inicio
from etapa7_whatsapp.politica import politica_ativa

MAX_POR_VEZ = 300  # a 10 por dia, ~6 semanas de agenda: cabe na validade da autorização (90 dias)
_ATIVOS = ("pendente", "em_execucao", "concluido")
_NAO_SAIRAM = ("cancelado", "falhou", "aguardando_envio", "sugerida", "descartada", "obsoleta")
# Por que um número não recebe nova abordagem (do mais forte para o mais fraco).
MOTIVOS_OCULTO = {
    "suprimido": "pediu para não ser contatado",
    "ja_conversou": "já conversou com você no WhatsApp",
    "ja_contatado": "já recebeu abordagem",
    "agendado": "já está agendado em outro lead",
    "numero_repetido": "mesmo número de outro lead da lista",
}


def historico_dos_numeros(session: Session) -> dict[str, dict]:
    """E.164 -> {"motivo", "quando"} de todo número que NÃO pode receber nova abordagem: bloqueado, que já trocou mensagem
    com você (inclusive conversas pessoais), que já recebeu mensagem nossa ou que já está agendado. Vale para qualquer
    empresa com esse número: reimportar o CSV, ou o mesmo telefone em outra ficha, não gera novo contato."""
    hist: dict[str, dict] = {}

    def marcar(e164, motivo, quando):
        if not e164:
            return
        atual = hist.get(e164)
        ordem = list(MOTIVOS_OCULTO)
        if atual is None or ordem.index(motivo) < ordem.index(atual["motivo"]):
            hist[e164] = {"motivo": motivo, "quando": quando}

    for e164, quando in session.execute(
        select(WhatsappContato.telefone_e164, func.max(WhatsappSupressao.criado_em))
        .join(WhatsappSupressao, WhatsappSupressao.contato_id == WhatsappContato.id).group_by(WhatsappContato.telefone_e164)
    ).all():
        marcar(e164, "suprimido", quando)
    instante = func.max(func.coalesce(WhatsappMensagem.ts_provedor, WhatsappMensagem.recebida_em))
    for e164, direcao, quando in session.execute(
        select(WhatsappContato.telefone_e164, WhatsappMensagem.direcao, instante)
        .join(WhatsappMensagem, WhatsappMensagem.contato_id == WhatsappContato.id)
        .where(or_(WhatsappMensagem.direcao == "entrada", WhatsappMensagem.estado_transporte.not_in(_NAO_SAIRAM)))
        .group_by(WhatsappContato.telefone_e164, WhatsappMensagem.direcao)
    ).all():
        marcar(e164, "ja_conversou" if direcao == "entrada" else "ja_contatado", quando)
    for e164, quando in session.execute(
        select(WhatsappContato.telefone_e164, func.max(WhatsappAutorizacao.criado_em))
        .join(WhatsappAutorizacao, WhatsappAutorizacao.contato_id == WhatsappContato.id)
        .where(WhatsappAutorizacao.status == "ativa").group_by(WhatsappContato.telefone_e164)
    ).all():
        marcar(e164, "agendado", quando)
    return hist


def _telefone_para_fila(empresa: Empresa) -> str | None:
    """Só celular apto e já no formato do cadastro (sem nono dígito deduzido): é o número que será autorizado."""
    t = escolher_telefone(empresa)
    return t.original if t.apto and not t.nono_digito_adicionado else None


def candidatos(session: Session, fonte: str | None = "csv", limite: int = 300) -> list[dict]:
    """Leads nunca autorizados, com celular, cujo número nunca teve contato; maior score primeiro."""
    return selecionar(session, fonte, limite)[0]


def selecionar(session: Session, fonte: str | None = "csv", limite: int = 300) -> tuple[list[dict], list[dict]]:
    """(candidatos, ocultos). Oculto = lead com celular que NÃO entra na fila porque o número já teve contato (ver
    `historico_dos_numeros`) ou repete o de um lead melhor da mesma lista."""
    ja_autorizadas = select(WhatsappAutorizacao.empresa_id).where(WhatsappAutorizacao.empresa_id.is_not(None))
    score = (select(LeadScore.score).where(LeadScore.empresa_id == Empresa.id)
             .order_by(LeadScore.criado_em.desc(), LeadScore.id.desc()).limit(1).correlate(Empresa).scalar_subquery())
    q = (select(Empresa, Nicho.nome, score.label("score")).join(Nicho, Nicho.id == Empresa.nicho_id)
         .where(Empresa.id.not_in(ja_autorizadas)).order_by(score.desc().nulls_last(), Empresa.id))
    if fonte:
        q = q.where(Empresa.fonte == fonte)
    hist = historico_dos_numeros(session)
    saida, ocultos, vistos = [], [], {}
    for empresa, nicho, sc in session.execute(q).all():
        telefone = _telefone_para_fila(empresa)
        if telefone is None:
            continue
        item = {"empresa_id": empresa.id, "nome": empresa.nome_fantasia or empresa.razao_social, "nicho": nicho,
                "municipio": empresa.municipio, "uf": empresa.uf, "telefone": telefone, "score": sc, "fonte": empresa.fonte}
        e164 = servico.normalizar_telefone_e164(telefone)
        if e164 in hist:
            ocultos.append({**item, **hist[e164]})
        elif e164 in vistos:
            ocultos.append({**item, "motivo": "numero_repetido", "quando": None, "mesmo_numero_de": vistos[e164]})
        elif len(saida) < limite:
            vistos[e164] = item["nome"]
            saida.append(item)
    return saida, ocultos


def agendados(session: Session) -> list[dict]:
    """Primeiros contatos ainda por gerar, na ordem em que vão rodar (com o número que vai abordar)."""
    linhas = session.execute(
        select(WhatsappJob.proxima_execucao_em, WhatsappConversa.id, WhatsappConversa.autorizacao_id, Empresa.id,
               Empresa.nome_fantasia, Empresa.razao_social, WhatsappConta.id, WhatsappConta.apelido)
        .join(WhatsappConversa, WhatsappConversa.id == WhatsappJob.conversa_id)
        .join(Empresa, Empresa.id == WhatsappConversa.empresa_id)
        .join(WhatsappConta, WhatsappConta.id == WhatsappConversa.conta_id)
        .where(WhatsappJob.tipo == "primeiro_contato", WhatsappJob.status == "pendente")
        .order_by(WhatsappJob.proxima_execucao_em, WhatsappJob.id)
    ).all()
    return [{"quando": q, "conversa_id": cid, "autorizacao_id": aid, "empresa_id": eid, "nome": nf or rs,
             "conta_id": conta_id, "numero": apelido or f"Número {conta_id}"}
            for q, cid, aid, eid, nf, rs, conta_id, apelido in linhas]


def _dia_local(instante: datetime, tz: str):
    return instante.astimezone(ZoneInfo(tz)).date()


# Chip fora do ar com primeiro contato parado na fila de saída há mais que isto está "travado" (não é queda de segundos).
PRESO_APOS = timedelta(minutes=15)
# Depois de liberar os leads presos de um chip, ele fica fora da fila por este tempo enquanto não reconectar (sem isso os
# leads voltariam para ele e travariam de novo a cada 15 min).
LEMBRA_PARADO = timedelta(hours=6)


def _pode_abordar(conta: WhatsappConta, principal: WhatsappConta, travadas: frozenset[int] | set[int] = frozenset()) -> bool:
    """Número extra só recebe leads novos depois de pareado (tem número), enquanto não pede novo pareamento, com a
    automação ligada e sem estar travado: senão o lead ficaria agendado num chip que não envia. Queda de segundos
    (reconectando) não tira o chip. O principal segue como sempre (com um número só, nada muda).
    Automação desligada só conta quando o principal está ligado: a pausa geral não esvazia os chips."""
    if not conta.usar_para_abordagem:
        return False
    if conta.id == principal.id:
        return True
    if not conta.automacao_habilitada and principal.automacao_habilitada:
        return False  # sessão revogada, reconectado, automação ainda pausada
    return bool(conta.numero) and conta.estado != "requer_pareamento" and conta.id not in travadas


def numeros_travados(session: Session, todas: list[WhatsappConta], agora: datetime) -> set[int]:
    """Chips fora do ar (não "conectado") que não estão enviando de fato: têm primeiro contato parado há mais de
    `PRESO_APOS`, ou tiveram leads liberados por isso nas últimas `LEMBRA_PARADO` horas. Sem isso, as
    abordagens ficariam presas em um número recusado pelo WhatsApp."""
    parados = {c.id for c in todas if modo_seguro.estado(session, c.id).parado}  # modo seguro: não recebe leads novos
    fora = [c.id for c in todas if c.estado != "conectado"]
    if not fora:
        return parados
    presos = select(WhatsappOutbox.conta_id).where(
        WhatsappOutbox.conta_id.in_(fora), WhatsappOutbox.primeiro_contato.is_(True), WhatsappOutbox.status == "aguardando_envio",
        WhatsappOutbox.agendado_para < agora - PRESO_APOS)
    liberados = select(WhatsappOutbox.conta_id).where(
        WhatsappOutbox.conta_id.in_(fora), WhatsappOutbox.status == "cancelado", WhatsappOutbox.erro == "numero_parado",
        WhatsappOutbox.agendado_para > agora - LEMBRA_PARADO)
    return parados | set(session.execute(presos.union(liberados)).scalars().all())


class _AgendaDoNumero:
    """Ocupação e ritmo de UM número: limite por dia, intervalo e o próximo horário livre dele."""

    def __init__(self, session: Session, conta: WhatsappConta, limites_politica: dict, agora: datetime,
                 replanejar: bool = False):
        # replanejar: a fila pendente vai ser remontada do zero, então só conta o que já rodou (não os pendentes).
        self.conta, self.agora = conta, agora
        self.lim = servico.limites_efetivos(limites_politica, conta)
        self.tz = conta.timezone
        self.por_dia = int(self.lim["novos_contatos_dia"])
        self.intervalo = int(self.lim["intervalo_primeiros_contatos_seg"])
        # Sorteio entre o mínimo e o máximo (ex.: 240–420 s). Sem máximo na política: até o dobro do mínimo.
        self.intervalo_max = int(self.lim.get("intervalo_primeiros_contatos_max_seg") or 2 * self.intervalo)
        do_numero = (WhatsappJob.tipo == "primeiro_contato", WhatsappConversa.conta_id == conta.id)
        existentes = session.execute(
            select(WhatsappJob.proxima_execucao_em).join(WhatsappConversa, WhatsappConversa.id == WhatsappJob.conversa_id)
            .where(*do_numero, WhatsappJob.status.in_([st for st in _ATIVOS if not (replanejar and st == "pendente")]))
        ).scalars().all()
        self.por_data: dict = {}
        for t in existentes:
            self.por_data[_dia_local(t, self.tz)] = self.por_data.get(_dia_local(t, self.tz), 0) + 1
        ultimo_pendente = session.execute(
            select(func.max(WhatsappJob.proxima_execucao_em)).join(WhatsappConversa, WhatsappConversa.id == WhatsappJob.conversa_id)
            .where(*do_numero, WhatsappJob.status == "pendente")
        ).scalar_one()
        if replanejar:
            ultimo_pendente = None
        self.cursor = max(agora, ultimo_pendente + timedelta(seconds=self.intervalo)) if ultimo_pendente else agora

    def proximo_horario(self) -> datetime:
        """Próximo horário livre: dentro da janela e num dia que ainda não atingiu o limite DESTE número."""
        slot = proximo_inicio(self.cursor, self.tz, self.lim)
        while self.por_data.get(_dia_local(slot, self.tz), 0) >= self.por_dia:
            dia_seguinte = datetime.combine(_dia_local(slot, self.tz) + timedelta(days=1), datetime.min.time(), tzinfo=ZoneInfo(self.tz))
            slot = proximo_inicio(dia_seguinte.astimezone(self.agora.tzinfo), self.tz, self.lim)
        return slot

    def ocupar(self, slot: datetime, aleatorio: Callable[[], float]) -> None:
        self.por_data[_dia_local(slot, self.tz)] = self.por_data.get(_dia_local(slot, self.tz), 0) + 1
        # Intervalo sorteado entre o mínimo e o máximo (não sai tudo "de relógio").
        self.cursor = slot + timedelta(seconds=self.intervalo + aleatorio() * (self.intervalo_max - self.intervalo))


def agendar(session: Session, empresa_ids: list[int], usuario: str, agora: datetime | None = None,
            aleatorio: Callable[[], float] = random.random) -> list[dict]:
    """Autoriza e agenda, NA ORDEM recebida. Com vários números, cada lead vai para o número com o horário livre mais
    cedo (cada um no seu limite e intervalo); lead que já conversa com um número continua nele. Devolve, por empresa,
    o horário e o número marcados, ou o erro (as demais seguem)."""
    agora = agora or agora_utc()
    if len(empresa_ids) > MAX_POR_VEZ:
        raise servico.ServicoErro("lote_grande_demais", f"No máximo {MAX_POR_VEZ} leads por vez.")
    session.execute(text("SELECT pg_advisory_xact_lock(70011)"))  # não cruza com uma redistribuição da fila
    limites_politica = politica_ativa(session).config["limites"]
    todas = servico.contas(session)
    agendas = {c.id: _AgendaDoNumero(session, c, limites_politica, agora) for c in todas}
    para_abordar = [agendas[c.id] for c in _numeros_que_abordam(todas, numeros_travados(session, todas, agora))]

    hist = historico_dos_numeros(session)
    neste_lote: set[str] = set()
    resultados = []
    for empresa_id in empresa_ids:
        empresa = session.get(Empresa, empresa_id)
        telefone = _telefone_para_fila(empresa) if empresa else None
        if telefone is None:
            resultados.append({"empresa_id": empresa_id, "erro": "sem_celular_apto"})
            continue
        e164 = servico.normalizar_telefone_e164(telefone)
        ja_autorizada = session.execute(select(WhatsappAutorizacao.id).where(WhatsappAutorizacao.empresa_id == empresa_id)).first()
        if e164 in neste_lote:
            resultados.append({"empresa_id": empresa_id, "erro": "numero_repetido"})
            continue
        if e164 in hist and not ja_autorizada:  # a própria empresa já autorizada cai em "ja_autorizado" abaixo
            resultados.append({"empresa_id": empresa_id, "erro": "numero_ja_contatado", "motivo": hist[e164]["motivo"]})
            continue
        neste_lote.add(e164)
        contato = session.execute(select(WhatsappContato).where(WhatsappContato.telefone_e164 == e164)).scalars().first()
        tem_conversa = contato is not None and session.execute(
            select(WhatsappConversa.id).where(WhatsappConversa.contato_id == contato.id)).first() is not None
        if tem_conversa:
            agenda = agendas[servico.conta_para_contato(session, contato.id).id]  # já conversa com um número: continua nele
        else:
            agenda = min(para_abordar, key=lambda a: (a.proximo_horario(), a.conta.id))
        slot = agenda.proximo_horario()
        try:
            with session.begin_nested():
                aut, conversa, criada = servico.autorizar_lead(session, empresa_id, telefone, usuario, agora, conta=agenda.conta)
                if not criada:
                    raise servico.ServicoErro("ja_autorizado", "Este número já estava autorizado.", 409)
                job = session.execute(
                    select(WhatsappJob).where(WhatsappJob.chave_idempotencia == f"primeiro:{aut.id}")
                ).scalar_one()
                job.proxima_execucao_em = slot
                servico.auditar(session, agenda.conta.id, "operador", "abordagem_agendada", "conversa", conversa.id,
                                {"empresa_id": empresa_id, "quando": slot.isoformat(), "usuario": usuario})
        except servico.ServicoErro as exc:
            resultados.append({"empresa_id": empresa_id, "erro": exc.codigo})
            continue
        agenda.ocupar(slot, aleatorio)
        resultados.append({"empresa_id": empresa_id, "quando": slot, "conversa_id": conversa.id, "autorizacao_id": aut.id,
                           "conta_id": agenda.conta.id, "numero": agenda.conta.apelido or f"Número {agenda.conta.id}"})
    session.flush()
    return resultados


def _numeros_que_abordam(todas: list[WhatsappConta], travadas: frozenset[int] | set[int] = frozenset()) -> list[WhatsappConta]:
    return [c for c in todas if _pode_abordar(c, todas[0], travadas)] or [todas[0]]


def _pode_mudar_de_numero(session: Session, job: WhatsappJob, conversa: WhatsappConversa) -> bool:
    """Só troca de número o lead que ainda não ouviu nada de ninguém: sem mensagem, sem envio na fila e sem conversa em
    outro número. Lead que já falou com um número continua nele (regra de sempre)."""
    if job.conta_id != conversa.conta_id or conversa.controle != "automatizada":
        return False
    # Saída cancelada (ex.: abordagem liberada de um chip travado) não conta: ela nunca saiu.
    tem_msg = session.execute(select(WhatsappMensagem.id).where(
        WhatsappMensagem.conversa_id == conversa.id,
        or_(WhatsappMensagem.direcao == "entrada", WhatsappMensagem.estado_transporte != "cancelado")).limit(1)).first()
    tem_envio = session.execute(select(WhatsappOutbox.id).where(
        WhatsappOutbox.conversa_id == conversa.id, WhatsappOutbox.status != "cancelado").limit(1)).first()
    outra = session.execute(select(WhatsappConversa.id).where(
        WhatsappConversa.contato_id == conversa.contato_id, WhatsappConversa.id != conversa.id).limit(1)).first()
    return not (tem_msg or tem_envio or outra)


def redistribuir(session: Session, agora: datetime | None = None, aleatorio: Callable[[], float] = random.random,
                 forcar: bool = False) -> list[dict]:
    """Remonta a fila de primeiros contatos pendentes quando muda o conjunto de números que abordam (um chip foi
    pareado, caiu ou foi tirado das abordagens) ou o limite/dia de algum deles. Sem isso, a fila montada quando só havia o principal ficava toda nele e
    o chip novo não abordava ninguém até o operador agendar leads NOVOS.

    Mantém a ordem da fila; cada lead vai para o número com o horário livre mais cedo (cada um no seu limite/dia e
    intervalo), como em `agendar`. Lead que já tem mensagem ou envio continua no número dele, só ganha novo horário.
    Roda de novo só quando o conjunto de números muda (fica gravado na auditoria), então a fila não fica "dançando".
    Devolve os leads que trocaram de número."""
    agora = agora or agora_utc()
    session.execute(text("SELECT pg_advisory_xact_lock(70011)"))  # dois processos não remontam a fila ao mesmo tempo
    todas = servico.contas(session)
    aptas = _numeros_que_abordam(todas, numeros_travados(session, todas, agora))
    limites_politica = politica_ativa(session).config["limites"]
    # Números que abordam e o limite/dia de cada um: mudou qualquer um dos dois (ex.: subiu o Principal para 15), remonta.
    conjunto = sorted([c.id, int(servico.limites_efetivos(limites_politica, c)["novos_contatos_dia"])] for c in aptas)
    ultimo = session.execute(
        select(WhatsappAuditoria.detalhes).where(WhatsappAuditoria.acao == "fila_redistribuida")
        .order_by(WhatsappAuditoria.id.desc()).limit(1)
    ).scalar_one_or_none()
    if not forcar and (ultimo.get("numeros") == conjunto if ultimo is not None else len(conjunto) == 1):
        if ultimo is None:  # só o principal desde sempre: nada a remontar, só registra o ponto de partida
            servico.auditar(session, None, "sistema", "fila_redistribuida", None, None, {"numeros": conjunto, "pendentes": 0, "movidos": 0})
            session.flush()
        return []
    jobs = session.execute(
        select(WhatsappJob).where(WhatsappJob.tipo == "primeiro_contato", WhatsappJob.status == "pendente")
        .order_by(WhatsappJob.proxima_execucao_em, WhatsappJob.id).with_for_update(skip_locked=True)
    ).scalars().all()
    agendas = {c.id: _AgendaDoNumero(session, c, limites_politica, agora, replanejar=True) for c in todas}
    para_abordar = [agendas[c.id] for c in aptas]
    movidos = []
    for job in jobs:
        conversa = session.get(WhatsappConversa, job.conversa_id, with_for_update=True)
        agenda = agendas[job.conta_id]
        if _pode_mudar_de_numero(session, job, conversa):
            livres = [a for a in para_abordar if a.conta.id == job.conta_id or not (
                suprimido(session, a.conta.id, conversa.contato_id)
                or autorizacao_ativa(session, a.conta.id, conversa.contato_id, agora))]
            if livres:
                agenda = min(livres, key=lambda a: (a.proximo_horario(), a.conta.id))
        slot = agenda.proximo_horario()
        if agenda.conta.id != job.conta_id:
            de = job.conta_id
            aut_id = int(job.chave_idempotencia.split(":", 1)[1]) if job.chave_idempotencia.startswith("primeiro:") else None
            aut = session.get(WhatsappAutorizacao, aut_id) if aut_id else None
            if aut is None or aut.conta_id != de:
                agenda = agendas[de]
                slot = agenda.proximo_horario()
            else:
                aut.conta_id = conversa.conta_id = job.conta_id = agenda.conta.id
                session.flush()
                servico.auditar(session, agenda.conta.id, "sistema", "lead_mudou_de_numero", "conversa", conversa.id,
                                {"de": de, "para": agenda.conta.id, "quando": slot.isoformat()})
                movidos.append({"conversa_id": conversa.id, "de": de, "para": agenda.conta.id, "quando": slot})
        job.proxima_execucao_em = slot
        agenda.ocupar(slot, aleatorio)
    servico.auditar(session, None, "sistema", "fila_redistribuida", None, None,
                    {"numeros": conjunto, "pendentes": len(jobs), "movidos": len(movidos)})
    session.flush()
    return movidos


def liberar_modo_seguro(session: Session, conta_id: int, ator: str) -> WhatsappConta:
    """O operador manda o número voltar a abordar: zera os avisos e remonta a fila a partir de agora (sem rajada)."""
    conta = session.get(WhatsappConta, conta_id)
    if conta is None:
        raise servico.ServicoErro("numero_nao_encontrado", "Número inexistente.", 404)
    servico.auditar(session, conta.id, ator, modo_seguro.LIBERADO, "conta", conta.id)
    session.flush()
    for out in session.execute(select(WhatsappOutbox).where(
            WhatsappOutbox.conta_id == conta.id, WhatsappOutbox.status == "aguardando_envio",
            WhatsappOutbox.erro.in_(("modo_seguro", "whatsapp_pediu_calma")))).scalars():
        out.agendado_para, out.erro = agora_utc(), None
    redistribuir(session, forcar=True)
    return conta


def liberar_presos(session: Session, agora: datetime | None = None, aleatorio: Callable[[], float] = random.random) -> list[int]:
    """Primeiro contato parado na fila de saída de um chip que não está abordando (travado, automação desligada, sem
    pareamento) há mais de `PRESO_APOS`: nada saiu, então cancela a saída, devolve o job de primeiro contato e remonta a
    fila; o lead vai para um número que envia (a mensagem é escrita de novo por ele). Lead que já recebeu ou mandou
    qualquer coisa nunca muda de número. Devolve as conversas liberadas."""
    agora = agora or agora_utc()
    todas = servico.contas(session)
    aptas = {c.id for c in _numeros_que_abordam(todas, numeros_travados(session, todas, agora))}
    paradas = [c.id for c in todas if c.id not in aptas]
    if not paradas:
        return []
    conversas = session.execute(
        select(WhatsappOutbox.conversa_id).where(
            WhatsappOutbox.conta_id.in_(paradas), WhatsappOutbox.primeiro_contato.is_(True),
            WhatsappOutbox.status == "aguardando_envio", WhatsappOutbox.agendado_para < agora - PRESO_APOS)
        .group_by(WhatsappOutbox.conversa_id).order_by(func.min(WhatsappOutbox.agendado_para))
    ).scalars().all()
    liberadas = []
    for conversa_id in conversas:
        conversa = session.get(WhatsappConversa, conversa_id, with_for_update=True)
        if conversa is None or conversa.controle != "automatizada":
            continue
        ja_saiu = session.execute(select(WhatsappMensagem.id).where(
            WhatsappMensagem.conversa_id == conversa.id,
            or_(WhatsappMensagem.direcao == "entrada", WhatsappMensagem.estado_transporte.not_in(_NAO_SAIRAM))).limit(1)).first()
        job = session.execute(select(WhatsappJob).where(
            WhatsappJob.conversa_id == conversa.id, WhatsappJob.tipo == "primeiro_contato",
            WhatsappJob.chave_idempotencia.startswith("primeiro:")).order_by(WhatsappJob.id.desc()).limit(1)).scalar_one_or_none()
        if ja_saiu or job is None or job.status in ("pendente", "em_execucao"):
            continue
        servico._cancelar_saidas(session, [WhatsappOutbox.conversa_id == conversa.id, WhatsappOutbox.status == "aguardando_envio"],
                                 "numero_parado")
        job.status, job.erro, job.lease_ate, job.proxima_execucao_em = "pendente", None, None, agora
        servico.auditar(session, conversa.conta_id, "sistema", "primeiro_contato_liberado_numero_parado", "conversa", conversa.id)
        liberadas.append(conversa.id)
    session.flush()
    if liberadas:
        redistribuir(session, agora, aleatorio, forcar=True)
    return liberadas
