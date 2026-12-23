"""Operações da Etapa 7 compartilhadas por API e worker: autorização, revogação, supressão, kill switch,
envio manual e ingestão dos eventos brutos gravados pelo gateway.

Regras invariantes:
- Autorização é sempre por CONTATO/NÚMERO exato, nunca herdada da empresa.
- Uma mensagem recebida nunca autoriza nada.
- Supressão prevalece sobre autorização.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from api.persistence.whatsapp_models import (
    WhatsappAuditoria, WhatsappAutorizacao, WhatsappConta, WhatsappContato, WhatsappContatoIdentificador,
    WhatsappConversa, WhatsappEventoEntrada, WhatsappJob, WhatsappMensagem, WhatsappMensagemEvento, WhatsappOutbox,
    DemandaComercial, EmpresaTelefoneManual, WhatsappAiRun, WhatsappNotificacaoOperador, WhatsappSupressao,
)
from db.models import Empresa, Nicho
from api.persistence.whatsapp_models import PropostaComercial
from etapa7_whatsapp.baloes import dividir_em_baloes
from etapa7_whatsapp.decisao import resposta_automatica, so_reconhecimento
from etapa7_whatsapp.guards import agora_utc, autorizacao_ativa, suprimido
from etapa7_whatsapp.politica import condicoes_do_site, formatar_reais, modo_envio, politica_ativa


def escrita_pela_pessoa():
    """Condição SQL: mensagem que não é resposta automática do WhatsApp Business."""
    return func.coalesce(WhatsappMensagem.meta["automatica"].as_boolean(), False).is_(False)


class ServicoErro(Exception):
    def __init__(self, codigo: str, mensagem: str, status: int = 422):
        super().__init__(mensagem)
        self.codigo, self.mensagem, self.status = codigo, mensagem, status


def auditar(session: Session, conta_id: int | None, ator: str, acao: str, alvo_tipo: str | None = None,
            alvo_id: int | None = None, detalhes: dict | None = None) -> None:
    session.add(WhatsappAuditoria(conta_id=conta_id, ator=ator, acao=acao, alvo_tipo=alvo_tipo, alvo_id=alvo_id, detalhes=detalhes))


def obter_conta(session: Session) -> WhatsappConta:
    conta = session.execute(select(WhatsappConta).order_by(WhatsappConta.id).limit(1)).scalar_one_or_none()
    if conta is None:
        session.execute(text("SELECT pg_advisory_xact_lock(70002)"))  # evita duas contas criadas por requisições simultâneas
        conta = session.execute(select(WhatsappConta).order_by(WhatsappConta.id).limit(1)).scalar_one_or_none()
        if conta is None:
            conta = WhatsappConta(estado="desconectado", automacao_habilitada=False)
            session.add(conta)
            session.flush()
    return conta


# O que cada número pode sobrescrever da política (o resto vale igual para todos).
LIMITES_POR_NUMERO = ("novos_contatos_dia", "intervalo_primeiros_contatos_seg", "intervalo_primeiros_contatos_max_seg")


def contas(session: Session) -> list[WhatsappConta]:
    """Todos os números, o principal (o mais antigo) primeiro."""
    obter_conta(session)
    return session.execute(select(WhatsappConta).order_by(WhatsappConta.id)).scalars().all()


def limites_efetivos(limites_politica: dict, conta: WhatsappConta | None) -> dict:
    """Limites da política com o que este número sobrescreve (ex.: chip novo com 3 abordagens por dia)."""
    proprios = {k: v for k, v in ((conta.limites or {}) if conta is not None else {}).items() if k in LIMITES_POR_NUMERO and v}
    return {**limites_politica, **proprios}


def criar_numero(session: Session, apelido: str) -> WhatsappConta:
    """Cadastra mais um número. Ele só conecta quando você pedir (QR na aba Conexão) e já começa pausado ou ativo
    conforme a automação dos outros números."""
    apelido = (apelido or "").strip()
    if not 1 <= len(apelido) <= 60:
        raise ServicoErro("apelido_invalido", "Dê um apelido de 1 a 60 caracteres ao número (ex.: Chip 2).")
    principal = obter_conta(session)
    conta = WhatsappConta(apelido=apelido, estado="desconectado", automacao_habilitada=principal.automacao_habilitada,
                          motivo_pausa=principal.motivo_pausa, timezone=principal.timezone, usar_para_abordagem=True)
    session.add(conta)
    session.flush()
    auditar(session, conta.id, "operador", "numero_criado", "conta", conta.id, {"apelido": apelido})
    return conta


def atualizar_numero(session: Session, conta_id: int, apelido: str | None = None, usar_para_abordagem: bool | None = None,
                     novos_contatos_dia: int | None = None, limpar_limite: bool = False) -> WhatsappConta:
    conta = session.get(WhatsappConta, conta_id)
    if conta is None:
        raise ServicoErro("numero_nao_encontrado", "Número inexistente.", 404)
    if apelido is not None:
        apelido = apelido.strip()
        if not 1 <= len(apelido) <= 60:
            raise ServicoErro("apelido_invalido", "Dê um apelido de 1 a 60 caracteres ao número.")
        conta.apelido = apelido
    if usar_para_abordagem is not None:
        conta.usar_para_abordagem = usar_para_abordagem
    if limpar_limite or novos_contatos_dia is not None:
        limites = dict(conta.limites or {})
        if limpar_limite:
            limites.pop("novos_contatos_dia", None)
        else:
            if not 1 <= novos_contatos_dia <= 50:
                raise ServicoErro("limite_invalido", "Limite por dia entre 1 e 50.")
            limites["novos_contatos_dia"] = novos_contatos_dia
        conta.limites = limites
    auditar(session, conta.id, "operador", "numero_atualizado", "conta", conta.id,
            {"apelido": conta.apelido, "usar_para_abordagem": conta.usar_para_abordagem, "limites": conta.limites})
    session.flush()
    return conta


def conta_para_contato(session: Session, contato_id: int, preferida: WhatsappConta | None = None) -> WhatsappConta:
    """Um lead conversa sempre com o MESMO número: se já existe conversa com ele em algum número, é esse."""
    existente = session.execute(
        select(WhatsappConversa.conta_id).where(WhatsappConversa.contato_id == contato_id).order_by(WhatsappConversa.id).limit(1)
    ).scalar_one_or_none()
    if existente is not None:
        return session.get(WhatsappConta, existente)
    return preferida or obter_conta(session)


def normalizar_telefone_e164(texto: str | None) -> str | None:
    """Só normaliza formato (DDI 55). NÃO acrescenta nono dígito: identidade de destinatário
    automatizado vem do que o operador escolheu e do mapeamento que o WhatsApp devolve (onWhatsApp)."""
    digitos = "".join(c for c in (texto or "") if c.isdigit())
    if digitos.startswith("55") and len(digitos) in (12, 13):
        digitos = digitos[2:]
    if len(digitos) not in (10, 11):
        return None
    return "+55" + digitos


def _contato_por_telefone(session: Session, e164: str) -> WhatsappContato:
    contato = session.execute(select(WhatsappContato).where(WhatsappContato.telefone_e164 == e164)).scalars().first()
    if contato is None:
        contato = WhatsappContato(telefone_e164=e164, identidade_resolvida=False)
        session.add(contato)
        session.flush()
    return contato


def _cancelar_saidas(session: Session, filtros: list, motivo: str) -> None:
    """Cancela itens da outbox e marca as mensagens deles como 'cancelado' (senão a tela as mostra como se fossem sair)."""
    ids = session.execute(update(WhatsappOutbox).where(*filtros).values(status="cancelado", erro=motivo).returning(WhatsappOutbox.id)).scalars().all()
    if ids:
        session.execute(update(WhatsappMensagem).where(WhatsappMensagem.outbox_id.in_(ids)).values(estado_transporte="cancelado"))


def _cancelar_pendentes(session: Session, conta_id: int, conversa_id: int, motivo: str, so_ia: bool = False) -> None:
    filtros = [WhatsappOutbox.conversa_id == conversa_id, WhatsappOutbox.status == "aguardando_envio"]
    if so_ia:
        filtros.append(WhatsappOutbox.autoria == "ia")
    _cancelar_saidas(session, filtros, motivo)
    session.execute(
        update(WhatsappJob).where(
            WhatsappJob.conversa_id == conversa_id, WhatsappJob.status.in_(("pendente", "em_execucao"))
        ).values(status="cancelado", erro=motivo)
    )


def autorizar_lead(session: Session, empresa_id: int, telefone: str, usuario: str, agora: datetime | None = None,
                   conta: WhatsappConta | None = None):
    """Autoriza UM número e cria (de forma idempotente) a conversa e o job de primeiro contato. `conta`: por qual dos
    seus números abordar (padrão: o principal); se o lead já conversa com algum número, continua nele."""
    agora = agora or agora_utc()
    empresa = session.get(Empresa, empresa_id)
    if empresa is None:
        raise ServicoErro("empresa_nao_encontrada", "Empresa inexistente.", 404)
    escolhido = normalizar_telefone_e164(telefone)
    candidatos = {normalizar_telefone_e164(empresa.telefone1), normalizar_telefone_e164(empresa.telefone2)} - {None}
    if escolhido is None or escolhido not in candidatos:
        raise ServicoErro("telefone_invalido", "O número precisa ser um dos telefones cadastrados desta empresa.")

    contato = _contato_por_telefone(session, escolhido)
    conta = conta_para_contato(session, contato.id, conta)
    if suprimido(session, conta.id, contato.id):
        raise ServicoErro("contato_suprimido", "Este número pediu para não ser contatado (supressão ativa).", 409)

    aut = autorizacao_ativa(session, conta.id, contato.id, agora)
    criada = aut is None
    pol = politica_ativa(session)
    if aut is None:
        aut = WhatsappAutorizacao(
            conta_id=conta.id, contato_id=contato.id, empresa_id=empresa.id, autorizado_por=usuario,
            telefone_exato=escolhido, status="ativa", versao=1, politica_versao=pol.versao,
            expira_em=agora + timedelta(days=pol.config["autorizacao_validade_dias"]),
        )
        session.add(aut)
        session.flush()

    conversa = session.execute(
        select(WhatsappConversa).where(WhatsappConversa.conta_id == conta.id, WhatsappConversa.contato_id == contato.id).with_for_update()
    ).scalar_one_or_none()
    if conversa is None:
        conversa = WhatsappConversa(conta_id=conta.id, contato_id=contato.id, empresa_id=empresa.id)
        session.add(conversa)
    if criada:
        conversa.controle, conversa.estagio, conversa.motivo_escalada = "automatizada", "abordagem", None
        conversa.empresa_id, conversa.autorizacao_id = empresa.id, aut.id
        conversa.versao = (conversa.versao or 0) + 1
    session.flush()

    session.execute(
        pg_insert(WhatsappJob).values(
            tipo="primeiro_contato", conta_id=conta.id, conversa_id=conversa.id, chave_idempotencia=f"primeiro:{aut.id}",
            status="pendente",
        ).on_conflict_do_nothing(index_elements=["chave_idempotencia"])
    )
    if criada:
        auditar(session, conta.id, "operador", "autorizar_contato", "autorizacao", aut.id,
                {"empresa_id": empresa.id, "telefone": escolhido, "usuario": usuario})
    else:
        garantir_trabalho_pendente(session, conversa, agora)
    session.flush()
    return aut, conversa, criada


FONTE_MANUAL = "manual_operador"
CONTEXTO_MAX = 4000


def _limpar_contexto(contexto: str | None) -> str | None:
    texto = (contexto or "").strip()
    if len(texto) > CONTEXTO_MAX:
        raise ServicoErro("contexto_longo", f"Contexto longo demais (máximo {CONTEXTO_MAX} caracteres).")
    return texto or None


def definir_contexto(session: Session, empresa_id: int, contexto: str | None, usuario: str):
    """Grava (ou limpa, se vazio) o contexto livre do operador no lead. É só apoio para a IA."""
    empresa = session.get(Empresa, empresa_id, with_for_update=True)
    if empresa is None:
        raise ServicoErro("empresa_nao_encontrada", "Empresa inexistente.", 404)
    empresa.contexto_manual = _limpar_contexto(contexto)
    auditar(session, obter_conta(session).id, "operador", "contexto_manual_atualizado", "empresa", empresa.id,
            {"caracteres": len(empresa.contexto_manual or ""), "usuario": usuario})
    session.flush()
    return empresa


def criar_e_autorizar(session: Session, telefone: str, nome: str, nicho_id: int, usuario: str, agora: datetime | None = None,
                      contexto: str | None = None):
    """Atalho do operador: cria uma Empresa simplificada (fonte='manual_operador') e autoriza o número no mesmo passo.

    Reaproveita `normalizar_telefone_e164` e `autorizar_lead`. Se o telefone já pertence a uma empresa existente, NÃO duplica:
    autoriza a existente. Tudo numa transação: se a autorização for recusada (ex.: supressão), a empresa nem é criada."""
    contexto = _limpar_contexto(contexto)  # valida antes de criar qualquer coisa
    nome = " ".join((nome or "").split())
    if not (2 <= len(nome) <= 255):
        raise ServicoErro("nome_invalido", "Informe o nome da empresa (2 a 255 caracteres).")
    e164 = normalizar_telefone_e164(telefone)
    if e164 is None:
        raise ServicoErro("telefone_invalido", "Telefone inválido: use DDI 55 + DDD + número (10 ou 11 dígitos).")
    if session.get(Nicho, nicho_id) is None:
        raise ServicoErro("nicho_nao_encontrado", "Nicho inexistente.", 404)

    nacional = e164[3:]  # mesmo formato de dígitos usado nos telefones da Receita
    existente = session.execute(
        select(Empresa).where((Empresa.telefone1 == nacional) | (Empresa.telefone2 == nacional)).order_by(Empresa.id).limit(1)
    ).scalar_one_or_none()
    criada = existente is None
    empresa = existente
    if empresa is None:
        empresa = Empresa(nicho_id=nicho_id, nome_fantasia=nome, telefone1=nacional, fonte=FONTE_MANUAL, contexto_manual=contexto)
        session.add(empresa)
        session.flush()
    if not criada and contexto:  # empresa já existia: só substitui o contexto se você informou um
        empresa.contexto_manual = contexto
    aut, conversa, autorizacao_criada = autorizar_lead(session, empresa.id, e164, usuario, agora)
    if criada:
        auditar(session, aut.conta_id, "operador", "criar_empresa_manual", "empresa", empresa.id, {"usuario": usuario})
    return empresa, aut, conversa, criada, autorizacao_criada


def atender_entrada(session: Session, conversa_id: int, nome: str, nicho_id: int, usuario: str, agora: datetime | None = None):
    """Quem te chamou por conta própria (conversa fora do escopo): você aprova o contato e a IA assume, RESPONDENDO ao que a
    pessoa já escreveu — sem abordagem fria. Nada vai para a IA antes deste clique (mensagens pessoais nunca saem daqui)."""
    agora = agora or agora_utc()
    conversa = session.get(WhatsappConversa, conversa_id, with_for_update=True)
    if conversa is None:
        raise ServicoErro("conversa_nao_encontrada", "Conversa inexistente.", 404)
    if conversa.controle != "fora_escopo":
        raise ServicoErro("conversa_ja_atendida", "Só conversas fora do escopo podem ser atendidas por aqui.", 409)
    contato = session.get(WhatsappContato, conversa.contato_id)
    if contato is None or not contato.telefone_e164:
        raise ServicoErro("telefone_desconhecido", "O WhatsApp ainda não informou o telefone deste contato; não dá para autorizar.", 409)
    empresa, aut, conversa, _, criada = criar_e_autorizar(session, contato.telefone_e164, nome, nicho_id, usuario, agora)
    if not criada:
        raise ServicoErro("ja_autorizado", "Este número já estava autorizado.", 409)
    # Não é abordagem: o job de "primeiro contato" criado pela autorização vira resposta ao que o cliente já mandou.
    session.execute(
        update(WhatsappJob).where(WhatsappJob.chave_idempotencia == f"primeiro:{aut.id}", WhatsappJob.status == "pendente")
        .values(tipo="processar_entrada", proxima_execucao_em=agora)
    )
    conversa.estado_comercial = {**(conversa.estado_comercial or {}), "origem": "entrada"}
    auditar(session, aut.conta_id, "operador", "atender_entrada", "conversa", conversa.id, {"empresa_id": empresa.id, "usuario": usuario})
    session.flush()
    return conversa


def definir_telefone_manual(session: Session, empresa_id: int, telefone: str, usuario: str):
    """Preenche um telefone VAZIO de uma empresa existente, registrando que veio de edição manual do operador.

    Nunca sobrescreve telefone já cadastrado (Receita/OSM). Mesmo número de novo = idempotente."""
    empresa = session.get(Empresa, empresa_id, with_for_update=True)
    if empresa is None:
        raise ServicoErro("empresa_nao_encontrada", "Empresa inexistente.", 404)
    e164 = normalizar_telefone_e164(telefone)
    if e164 is None:
        raise ServicoErro("telefone_invalido", "Telefone inválido: use DDD + número (10 ou 11 dígitos), com ou sem DDI 55.")
    nacional = e164[3:]
    atuais = {normalizar_telefone_e164(empresa.telefone1), normalizar_telefone_e164(empresa.telefone2)} - {None}
    if e164 in atuais:
        return empresa, False
    if not (empresa.telefone1 or "").strip():
        campo = "telefone1"
    elif not (empresa.telefone2 or "").strip():
        campo = "telefone2"
    else:
        raise ServicoErro("sem_campo_livre", "A empresa já tem dois telefones cadastrados; não sobrescrevo dados existentes.", 409)
    setattr(empresa, campo, nacional)
    session.add(EmpresaTelefoneManual(empresa_id=empresa.id, telefone=nacional, campo=campo, usuario=usuario))
    conta = obter_conta(session)
    auditar(session, conta.id, "operador", "telefone_manual", "empresa", empresa.id, {"campo": campo, "usuario": usuario})
    session.flush()
    return empresa, True


def remover_telefone_manual(session: Session, empresa_id: int, telefone: str, usuario: str):
    """Desfaz `definir_telefone_manual`: tira do lead SÓ um telefone digitado à mão (nunca Receita/OSM) e revoga a autorização
    daquele número. O histórico da conversa é mantido. Devolve (empresa, autorizacao_revogada)."""
    empresa = session.get(Empresa, empresa_id, with_for_update=True)
    if empresa is None:
        raise ServicoErro("empresa_nao_encontrada", "Empresa inexistente.", 404)
    e164 = normalizar_telefone_e164(telefone)
    if e164 is None:
        raise ServicoErro("telefone_invalido", "Telefone inválido.")
    nacional = e164[3:]
    registro = session.execute(
        select(EmpresaTelefoneManual).where(EmpresaTelefoneManual.empresa_id == empresa.id, EmpresaTelefoneManual.telefone == nacional)
    ).scalar_one_or_none()
    if registro is None:
        raise ServicoErro("telefone_nao_e_manual", "Só é possível remover telefones digitados manualmente; este veio da Receita/OSM ou não pertence ao lead.", 409)

    # 1) revoga a autorização deste número (mantém a conversa como histórico) e invalida sugestões pendentes
    contato = session.execute(select(WhatsappContato).where(WhatsappContato.telefone_e164 == e164)).scalars().first()
    revogada = None
    if contato is not None:
        aut = session.execute(
            select(WhatsappAutorizacao).where(WhatsappAutorizacao.contato_id == contato.id, WhatsappAutorizacao.status == "ativa")
            .order_by(WhatsappAutorizacao.id.desc()).limit(1)
        ).scalar_one_or_none()
        if aut is not None:
            revogada = revogar_autorizacao(session, aut.id, usuario, "telefone_manual_removido")
        for conversa in session.execute(select(WhatsappConversa).where(WhatsappConversa.contato_id == contato.id)).scalars():
            obsoletar_sugestoes(session, conversa.id)  # em qualquer dos seus números

    # 2) tira o número do lead e apaga o registro de origem (o histórico das mensagens não é tocado)
    for campo in ("telefone1", "telefone2"):
        if normalizar_telefone_e164(getattr(empresa, campo)) == e164:
            setattr(empresa, campo, None)
    session.delete(registro)
    auditar(session, obter_conta(session).id, "operador", "telefone_manual_removido", "empresa", empresa.id,
            {"campo": registro.campo, "usuario": usuario, "autorizacao_revogada": revogada is not None})
    session.flush()
    return empresa, revogada


def revogar_autorizacao(session: Session, autorizacao_id: int, usuario: str, motivo: str = "revogada_pelo_operador"):
    aut = session.get(WhatsappAutorizacao, autorizacao_id, with_for_update=True)
    if aut is None:
        raise ServicoErro("autorizacao_nao_encontrada", "Autorização inexistente.", 404)
    if aut.status != "ativa":
        return aut
    aut.status, aut.revogado_em, aut.motivo_revogacao, aut.versao = "revogada", agora_utc(), motivo, aut.versao + 1
    conversa = session.execute(
        select(WhatsappConversa).where(WhatsappConversa.conta_id == aut.conta_id, WhatsappConversa.contato_id == aut.contato_id).with_for_update()
    ).scalar_one_or_none()
    if conversa is not None:
        conversa.controle, conversa.versao = "fora_escopo", conversa.versao + 1
        _cancelar_pendentes(session, aut.conta_id, conversa.id, "autorizacao_revogada")
    auditar(session, aut.conta_id, "operador", "revogar_autorizacao", "autorizacao", aut.id, {"motivo": motivo, "usuario": usuario})
    session.flush()
    return aut


def suprimir(session: Session, conta_id: int, contato_id: int, motivo: str, origem: str) -> None:
    """Descadastro / número errado / bloqueio: persiste supressão, revoga autorização e encerra a conversa."""
    session.execute(
        pg_insert(WhatsappSupressao).values(conta_id=conta_id, contato_id=contato_id, motivo=motivo, origem=origem)
        .on_conflict_do_nothing(index_elements=["conta_id", "contato_id"])
    )
    aut = session.execute(
        select(WhatsappAutorizacao).where(
            WhatsappAutorizacao.conta_id == conta_id, WhatsappAutorizacao.contato_id == contato_id, WhatsappAutorizacao.status == "ativa"
        )
    ).scalar_one_or_none()
    if aut is not None:
        aut.status, aut.revogado_em, aut.motivo_revogacao, aut.versao = "revogada", agora_utc(), f"supressao:{motivo}", aut.versao + 1
    conversa = session.execute(
        select(WhatsappConversa).where(WhatsappConversa.conta_id == conta_id, WhatsappConversa.contato_id == contato_id)
    ).scalar_one_or_none()
    if conversa is not None:
        conversa.controle, conversa.versao = "encerrada", conversa.versao + 1
        conversa.motivo_escalada = f"supressao:{motivo}"
        _cancelar_pendentes(session, conta_id, conversa.id, f"supressao:{motivo}")
    auditar(session, conta_id, "worker" if origem.startswith("cliente") else "operador", "suprimir_contato", "contato", contato_id,
            {"motivo": motivo, "origem": origem})
    session.flush()


def alternar_kill_switch(session: Session, pausar: bool, ator: str, motivo: str | None = None) -> WhatsappConta:
    """Pausa/retoma a automação de TODOS os números de uma vez. Devolve o número principal."""
    obter_conta(session)
    todas = session.execute(select(WhatsappConta).order_by(WhatsappConta.id).with_for_update()).scalars().all()
    for conta in todas:
        if pausar:
            conta.automacao_habilitada = False
            conta.motivo_pausa = motivo or "pausa_manual"
            conta.kill_geracao += 1  # invalida tudo que foi gerado até agora
            _cancelar_saidas(session, [WhatsappOutbox.conta_id == conta.id, WhatsappOutbox.status == "aguardando_envio",
                                       WhatsappOutbox.autoria == "ia"], "kill_switch")
            auditar(session, conta.id, ator, "kill_switch_pausar", "conta", conta.id, {"motivo": conta.motivo_pausa})
        else:
            conta.automacao_habilitada, conta.motivo_pausa = True, None
            auditar(session, conta.id, ator, "kill_switch_retomar", "conta", conta.id)
    session.flush()
    return todas[0]


def _nova_saida(session: Session, conta: WhatsappConta, conversa: WhatsappConversa, aut: WhatsappAutorizacao, texto: str,
                autoria: str, primeiro_contato: bool, agendado_para: datetime | None = None,
                transicao: bool = False) -> WhatsappOutbox:
    pol = politica_ativa(session)
    msg = WhatsappMensagem(
        conta_id=conta.id, conversa_id=conversa.id, contato_id=conversa.contato_id, direcao="saida", autoria=autoria,
        tipo="texto", texto=texto, estado_transporte="aguardando_envio", origem="sistema", provider_from_me=True,
    )
    session.add(msg)
    session.flush()
    out = WhatsappOutbox(
        conta_id=conta.id, conversa_id=conversa.id, contato_id=conversa.contato_id, autoria=autoria, texto=texto,
        primeiro_contato=primeiro_contato, mensagem_de_transicao=transicao, versao_autorizacao=aut.versao, versao_politica=pol.versao,
        versao_conversa=conversa.versao, kill_geracao=conta.kill_geracao, agendado_para=agendado_para or agora_utc(),
        mensagem_id=msg.id,
    )
    session.add(out)
    session.flush()
    msg.outbox_id = out.id
    return out


def novas_saidas_em_baloes(session: Session, conta: WhatsappConta, conversa: WhatsappConversa, aut: WhatsappAutorizacao, texto: str,
                           autoria: str, primeiro_contato: bool, transicao: bool = False) -> list[WhatsappOutbox]:
    """Uma saída por balão (mensagem + outbox), mesmo `grupo`, `parte` 1..N. Só o 1º balão conta como primeiro contato."""
    baloes = dividir_em_baloes(texto)
    outs = [_nova_saida(session, conta, conversa, aut, b, autoria, primeiro_contato=primeiro_contato and k == 0, transicao=transicao)
            for k, b in enumerate(baloes)]
    if len(outs) > 1:
        for k, out in enumerate(outs, start=1):
            out.grupo, out.parte = outs[0].id, k
        session.flush()
    return outs


# ---------------------------------------------------------------- modo copiloto (a IA sugere, o operador envia fora do sistema)

def modo_de_envio(session: Session) -> str:
    return modo_envio(politica_ativa(session).config)


def obsoletar_sugestoes(session: Session, conversa_id: int) -> int:
    """Sugestões pendentes ficam desatualizadas quando o cliente escreve de novo (ou o operador envia algo por conta própria)."""
    pend = session.execute(
        select(WhatsappMensagem).where(WhatsappMensagem.conversa_id == conversa_id, WhatsappMensagem.estado_transporte == "sugerida")
    ).scalars().all()
    for m in pend:
        m.estado_transporte = "obsoleta"
        pid = ((m.meta or {}).get("sugestao") or {}).get("proposta_id")
        if pid:
            prop = session.get(PropostaComercial, pid)
            if prop is not None and prop.status == "sugerida":
                prop.status = "descartada"
    return len(pend)


def nova_sugestao(session: Session, conversa: WhatsappConversa, texto: str, *, acao: str, primeiro_contato: bool = False,
                  transicao: bool = False, pergunta: bool = False, proposta_id: int | None = None) -> WhatsappMensagem:
    """Grava a resposta da IA como SUGESTÃO (nada é enfileirado nem enviado): uma sugestão por balão, cada uma confirmada
    à parte. Os efeitos (pergunta de descoberta, proposta enviada) ficam no ÚLTIMO balão; devolve o último."""
    obsoletar_sugestoes(session, conversa.id)
    baloes = dividir_em_baloes(texto)
    msgs: list[WhatsappMensagem] = []
    for k, balao in enumerate(baloes, start=1):
        ultimo = k == len(baloes)
        msg = WhatsappMensagem(
            conta_id=conversa.conta_id, conversa_id=conversa.id, contato_id=conversa.contato_id, direcao="saida", autoria="ia", tipo="texto",
            texto=balao, estado_transporte="sugerida", origem="sugestao",
            meta={"sugestao": {"primeiro_contato": primeiro_contato and k == 1, "transicao": transicao, "pergunta": pergunta and ultimo, "acao": acao,
                               "proposta_id": proposta_id if ultimo else None}},
        )
        session.add(msg)
        session.flush()
        msgs.append(msg)
    if len(msgs) > 1:
        for k, msg in enumerate(msgs, start=1):
            msg.meta = {**msg.meta, "balao": {"grupo": msgs[0].id, "parte": k, "total": len(msgs)}}
        session.flush()
    return msgs[-1]


def confirmar_sugestao(session: Session, mensagem_id: int, usuario: str, texto: str | None = None,
                       provider_msg_id: str | None = None, agora: datetime | None = None) -> WhatsappMensagem:
    """O operador confirma que enviou (o texto exato ou outra versão) FORA do sistema. Só a partir daqui a mensagem
    entra no histórico como enviada e produz os efeitos (proposta enviada, contagem de descoberta)."""
    agora = agora or agora_utc()
    msg = session.get(WhatsappMensagem, mensagem_id, with_for_update=True)
    if msg is None:
        raise ServicoErro("mensagem_nao_encontrada", "Mensagem inexistente.", 404)
    if msg.estado_transporte != "sugerida" or msg.autoria != "ia":
        raise ServicoErro("sugestao_indisponivel", "Esta sugestão não está mais aguardando envio (já confirmada, descartada ou desatualizada).", 409)
    conversa = session.get(WhatsappConversa, msg.conversa_id, with_for_update=True)
    novo = (texto if texto is not None else msg.texto or "").strip()
    if not novo:
        raise ServicoErro("texto_vazio", "Informe o texto que você enviou.")
    editada = " ".join(novo.split()) != " ".join((msg.texto or "").split())
    meta = dict(msg.meta or {})
    sug = dict(meta.get("sugestao") or {})
    meta["manual"] = {"editada": editada, "texto_sugerido": msg.texto if editada else None}
    msg.texto, msg.meta, msg.estado_transporte, msg.ts_provedor = novo, meta, "enviada_manual", agora
    if provider_msg_id:
        msg.provider_msg_id, msg.provider_from_me = provider_msg_id, True
    conversa.ultima_enviada_em = agora
    if sug.get("proposta_id"):
        session.execute(update(PropostaComercial).where(PropostaComercial.conversa_id == conversa.id, PropostaComercial.status == "enviada").values(status="substituida"))
        prop = session.get(PropostaComercial, sug["proposta_id"])
        if prop is not None and prop.status == "sugerida":
            prop.status = "enviada"
            conversa.estagio = "proposta"
    if sug.get("pergunta"):
        estado = dict(conversa.estado_comercial or {})
        estado["perguntas_descoberta"] = estado.get("perguntas_descoberta", 0) + 1
        estado.setdefault("primeira_pergunta_msg_id", msg.id)
        conversa.estado_comercial = estado
    auditar(session, msg.conta_id, "operador", "sugestao_enviada_manual", "mensagem", msg.id, {"editada": editada, "usuario": usuario})
    session.flush()
    return msg


def descartar_sugestao(session: Session, mensagem_id: int, usuario: str) -> WhatsappMensagem:
    msg = session.get(WhatsappMensagem, mensagem_id, with_for_update=True)
    if msg is None:
        raise ServicoErro("mensagem_nao_encontrada", "Mensagem inexistente.", 404)
    if msg.estado_transporte != "sugerida":
        raise ServicoErro("sugestao_indisponivel", "Esta sugestão não está mais aguardando envio.", 409)
    msg.estado_transporte = "descartada"
    pid = ((msg.meta or {}).get("sugestao") or {}).get("proposta_id")
    if pid:
        prop = session.get(PropostaComercial, pid)
        if prop is not None and prop.status == "sugerida":
            prop.status = "descartada"
    auditar(session, msg.conta_id, "operador", "sugestao_descartada", "mensagem", msg.id, {"usuario": usuario})
    session.flush()
    return msg


def registrar_envio_manual(session: Session, conversa_id: int, texto: str, usuario: str, agora: datetime | None = None) -> WhatsappMensagem:
    """Modo copiloto: registra no histórico uma mensagem que o operador escreveu e enviou por conta própria, fora do sistema."""
    texto = (texto or "").strip()
    if not texto:
        raise ServicoErro("texto_vazio", "Mensagem vazia.")
    conversa = session.get(WhatsappConversa, conversa_id, with_for_update=True)
    if conversa is None:
        raise ServicoErro("conversa_nao_encontrada", "Conversa inexistente.", 404)
    agora = agora or agora_utc()
    obsoletar_sugestoes(session, conversa.id)
    msg = WhatsappMensagem(
        conta_id=conversa.conta_id, conversa_id=conversa.id, contato_id=conversa.contato_id, direcao="saida", autoria="operador", tipo="texto",
        texto=texto, estado_transporte="enviada_manual", origem="manual_registrado", ts_provedor=agora, meta={"manual": {"editada": False}},
    )
    session.add(msg)
    conversa.ultima_enviada_em = agora
    auditar(session, conversa.conta_id, "operador", "envio_manual_registrado", "conversa", conversa.id, {"usuario": usuario})
    session.flush()
    return msg


def enviar_manual(session: Session, conversa_id: int, texto: str, usuario: str) -> WhatsappOutbox:
    """Envio pelo operador. Assume a conversa (a IA fica pausada até `retomar_ia`)."""
    if modo_de_envio(session) != "automatico":
        raise ServicoErro("modo_envio_manual", "Modo copiloto: o sistema não envia nada. Envie pelo WhatsApp e use “Registrar mensagem enviada”.", 409)
    texto = (texto or "").strip()
    if not texto:
        raise ServicoErro("texto_vazio", "Mensagem vazia.")
    conversa = session.get(WhatsappConversa, conversa_id, with_for_update=True)
    if conversa is None:
        raise ServicoErro("conversa_nao_encontrada", "Conversa inexistente.", 404)
    conta = session.get(WhatsappConta, conversa.conta_id)
    if suprimido(session, conta.id, conversa.contato_id):
        raise ServicoErro("contato_suprimido", "Contato suprimido: não é possível enviar.", 409)
    aut = autorizacao_ativa(session, conta.id, conversa.contato_id, agora_utc())
    if aut is None:
        raise ServicoErro("sem_autorizacao", "Número não autorizado: autorize o contato antes de enviar.", 409)
    if conversa.controle != "humano":
        conversa.controle = "humano"
        conversa.motivo_escalada = conversa.motivo_escalada or "assumida_pelo_operador"
        conversa.versao += 1
        _cancelar_pendentes(session, conta.id, conversa.id, "operador_assumiu", so_ia=True)
    out = _nova_saida(session, conta, conversa, aut, texto, "operador", primeiro_contato=False)
    auditar(session, conta.id, "operador", "envio_manual", "conversa", conversa.id, {"usuario": usuario, "outbox_id": out.id})
    session.flush()
    return out


_ENVIADAS = ("envio_em_andamento", "aceita", "entregue", "lida", "incerto", "enviada_manual")


def estado_do_trabalho(session: Session, conversa: WhatsappConversa) -> dict:
    """Foto do que a conversa tem pendente e do que já aconteceu (base do aviso na tela e da recriação de tarefas)."""
    pendente_job = session.execute(
        select(WhatsappJob.id).where(WhatsappJob.conversa_id == conversa.id, WhatsappJob.status.in_(("pendente", "em_execucao"))).limit(1)
    ).first() is not None
    pendente_saida = session.execute(
        select(WhatsappOutbox.id).where(WhatsappOutbox.conversa_id == conversa.id, WhatsappOutbox.status == "aguardando_envio").limit(1)
    ).first() is not None
    sugestao = session.execute(
        select(WhatsappMensagem.id).where(WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.estado_transporte == "sugerida").limit(1)
    ).first() is not None
    pendente_saida = pendente_saida or sugestao
    ultima_saida = session.execute(
        select(func.max(WhatsappMensagem.id)).where(
            WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.direcao == "saida", WhatsappMensagem.estado_transporte.in_(_ENVIADAS)
        )
    ).scalar_one()
    # Resposta automática do WhatsApp Business ("agradecemos sua mensagem...") não é o cliente esperando resposta: a IA
    # de propósito não responde a ela. Sem este filtro a conversa aparecia como "parada" sem estar. O mesmo vale para o
    # "ok"/"tá bom" que a IA decidiu não responder (marcado pelo worker em meta.sem_resposta).
    sem_resposta = session.execute(
        select(WhatsappMensagem.id).where(
            WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.direcao == "entrada", WhatsappMensagem.origem != "historico",
            escrita_pela_pessoa(), WhatsappMensagem.meta["sem_resposta"].astext.is_(None), WhatsappMensagem.id > (ultima_saida or 0),
        ).limit(1)
    ).first() is not None
    # O gateway não achou WhatsApp neste telefone: a abordagem falhou e tentar de novo falharia igual.
    sem_whatsapp = ultima_saida is None and session.execute(
        select(WhatsappOutbox.id).where(WhatsappOutbox.conversa_id == conversa.id, WhatsappOutbox.erro == "numero_sem_whatsapp").limit(1)
    ).first() is not None
    return {"pendente": pendente_job or pendente_saida, "sugestao": sugestao, "enviou_algo": ultima_saida is not None, "cliente_sem_resposta": sem_resposta,
            "sem_whatsapp": sem_whatsapp}


def garantir_trabalho_pendente(session: Session, conversa: WhatsappConversa, agora: datetime | None = None) -> str | None:
    """Uma conversa automatizada nunca deve ficar 'viva' sem nada a fazer. Se não há tarefa nem mensagem pendente:
    - cliente escreveu e ficou sem resposta -> recria o job de RESPOSTA;
    - nada foi enviado ainda -> recria o job de PRIMEIRO CONTATO;
    - já enviamos e só falta o cliente responder -> nada a fazer (estado normal).
    Devolve 'resposta', 'primeiro_contato' ou None. Só cria com autorização ativa e sem supressão."""
    agora = agora or agora_utc()
    if conversa.controle != "automatizada":
        return None
    if suprimido(session, conversa.conta_id, conversa.contato_id) or autorizacao_ativa(session, conversa.conta_id, conversa.contato_id, agora) is None:
        return None
    estado = estado_do_trabalho(session, conversa)
    if estado["pendente"]:
        return None
    if estado["cliente_sem_resposta"]:
        tipo, rotulo = "processar_entrada", "resposta"
    elif not estado["enviou_algo"]:
        if estado["sem_whatsapp"]:
            return None  # o telefone não tem WhatsApp: recriar a abordagem só falharia de novo
        tipo, rotulo = "primeiro_contato", "primeiro_contato"
    else:
        return None
    session.execute(
        pg_insert(WhatsappJob).values(
            tipo=tipo, conta_id=conversa.conta_id, conversa_id=conversa.id, chave_idempotencia=f"retomada:{conversa.id}:v{conversa.versao}:{tipo}",
            status="pendente", primeira_entrada_em=agora, proxima_execucao_em=agora,
        ).on_conflict_do_nothing(index_elements=["chave_idempotencia"])
    )
    auditar(session, conversa.conta_id, "sistema", f"tarefa_recriada_{rotulo}", "conversa", conversa.id)
    return rotulo


def repor_cancelados_por_politica(session: Session, agora: datetime | None = None) -> int:
    """Publicar uma política nova cancela as saídas da IA que estavam na fila (o texto foi gerado com a política antiga).
    Antes nada as recolocava: uma abordagem agendada sumia em silêncio e a conversa ficava "parada". Aqui, a conversa
    automatizada cuja ÚLTIMA saída foi cancelada por isso, e que ficou sem tarefa, ganha a tarefa de volta (como no
    "Retomar IA"); a nova mensagem é gerada já com a política nova. Devolve quantas foram repostas."""
    from sqlalchemy.orm import aliased
    o2 = aliased(WhatsappOutbox)
    ultima = select(func.max(o2.id)).where(o2.conversa_id == WhatsappConversa.id).correlate(WhatsappConversa).scalar_subquery()
    candidatas = session.execute(
        select(WhatsappConversa).where(
            WhatsappConversa.controle == "automatizada",
            select(WhatsappOutbox.id).where(WhatsappOutbox.id == ultima, WhatsappOutbox.status == "cancelado",
                                            WhatsappOutbox.erro == "politica_mudou").exists(),
            ~select(WhatsappJob.id).where(WhatsappJob.conversa_id == WhatsappConversa.id,
                                          WhatsappJob.status.in_(("pendente", "em_execucao"))).exists(),
        ).limit(50)
    ).scalars().all()
    repostas = 0
    for conversa in candidatas:
        if garantir_trabalho_pendente(session, conversa, agora):
            auditar(session, conversa.conta_id, "sistema", "reposta_apos_mudanca_de_politica", "conversa", conversa.id)
            repostas += 1
    session.flush()
    return repostas


def repor_falhas_de_envio(session: Session, agora: datetime | None = None) -> int:
    """Primeiro contato que o WhatsApp recusou na hora (recibo "error", sem `erro` gravado) e nada nunca chegou ao cliente:
    ganha UMA nova tentativa quando o número dele está conectado e com automação. Ex.:
    a abordagem saiu no instante em que a sessão caiu, falhou e a conversa ficou "parada" sem tarefa.
    "numero_sem_whatsapp" não entra (falharia de novo). Devolve quantas foram repostas."""
    from sqlalchemy.orm import aliased
    o2 = aliased(WhatsappOutbox)
    ultima = select(func.max(o2.id)).where(o2.conversa_id == WhatsappConversa.id).correlate(WhatsappConversa).scalar_subquery()
    candidatas = session.execute(
        select(WhatsappConversa).join(WhatsappConta, WhatsappConta.id == WhatsappConversa.conta_id).where(
            WhatsappConversa.controle == "automatizada", WhatsappConta.estado == "conectado", WhatsappConta.automacao_habilitada.is_(True),
            select(WhatsappOutbox.id).where(WhatsappOutbox.id == ultima, WhatsappOutbox.status == "falhou",
                                            WhatsappOutbox.erro.is_(None)).exists(),
            ~select(WhatsappJob.id).where(WhatsappJob.conversa_id == WhatsappConversa.id,
                                          WhatsappJob.status.in_(("pendente", "em_execucao"))).exists(),
        ).limit(50)
    ).scalars().all()
    repostas = 0
    for conversa in candidatas:
        estado = dict(conversa.estado_comercial or {})
        if int(estado.get("repostas_apos_falha", 0)) >= 1:
            continue  # uma tentativa só: falhou de novo, fica para você ver
        if garantir_trabalho_pendente(session, conversa, agora):
            estado["repostas_apos_falha"] = int(estado.get("repostas_apos_falha", 0)) + 1
            conversa.estado_comercial = estado
            auditar(session, conversa.conta_id, "sistema", "reposta_apos_falha_de_envio", "conversa", conversa.id)
            repostas += 1
    session.flush()
    return repostas


def mudar_controle(session: Session, conversa_id: int, novo: str, usuario: str) -> WhatsappConversa:
    conversa = session.get(WhatsappConversa, conversa_id, with_for_update=True)
    if conversa is None:
        raise ServicoErro("conversa_nao_encontrada", "Conversa inexistente.", 404)
    conta = session.get(WhatsappConta, conversa.conta_id)
    if novo == "automatizada":
        if suprimido(session, conta.id, conversa.contato_id):
            raise ServicoErro("contato_suprimido", "Contato suprimido.", 409)
        if autorizacao_ativa(session, conta.id, conversa.contato_id, agora_utc()) is None:
            raise ServicoErro("sem_autorizacao", "Sem autorização ativa: autorize o contato para retomar a IA.", 409)
        conversa.motivo_escalada = None
    elif novo not in ("humano", "pausada"):
        raise ServicoErro("controle_invalido", "Controle inválido.")
    conversa.controle, conversa.versao = novo, conversa.versao + 1
    if novo != "automatizada":
        _cancelar_pendentes(session, conta.id, conversa.id, f"controle_{novo}", so_ia=True)
    auditar(session, conta.id, "operador", f"controle_{novo}", "conversa", conversa.id, {"usuario": usuario})
    session.flush()
    conversa.tarefa_recriada = garantir_trabalho_pendente(session, conversa) if novo == "automatizada" else None  # atributo transitório p/ a API
    return conversa


# ---------------------------------------------------------------- notificação interna ao operador

def texto_notificacao_aceite(session: Session, conversa: WhatsappConversa, proposta) -> str:
    """Template fixo (sem IA) com os dados do aceite."""
    cfg = politica_ativa(session).config
    pacote = cfg["pacotes"].get(proposta.pacote, {})
    empresa = session.get(Empresa, conversa.empresa_id) if conversa.empresa_id else None
    contato = session.get(WhatsappContato, conversa.contato_id)
    extras = sum(i["centavos"] for i in proposta.itens)
    base_final = proposta.setup_centavos - extras
    linhas = [
        f"Aceite registrado: {(empresa.nome_fantasia or empresa.razao_social) if empresa else (contato.nome_exibido or 'contato sem cadastro')}",
        f"Pacote: {pacote.get('nome', proposta.pacote)}",
    ]
    base_tabela = pacote.get("setup_centavos")
    if proposta.desconto_pct and base_tabela:
        linhas.append(f"Base: {formatar_reais(base_final)} (tabela {formatar_reais(base_tabela)}, desconto de {proposta.desconto_pct / 100:g}%)")
    else:
        linhas.append(f"Base: {formatar_reais(base_final)}")
    if proposta.itens:
        linhas.append("Extras: " + "; ".join(f"{i['nome']} {formatar_reais(i['centavos'])}" for i in proposta.itens))
    linhas.append(f"Setup total: {formatar_reais(proposta.setup_centavos)}")
    if proposta.mensalidade_centavos:
        linhas.append(f"Mensalidade: {formatar_reais(proposta.mensalidade_centavos)}")
    if contato and contato.telefone_e164:
        linhas.append(f"Contato do cliente: {contato.telefone_e164}")
    linhas.append("ATENÇÃO: pagamento e contrato NÃO foram confirmados automaticamente. Entre em contato manualmente para os próximos passos.")
    linhas.append(f"(conversa {conversa.id}, aba WhatsApp)")
    return chr(10).join(linhas)


_MOTIVOS_ESCALADA = {
    "pedido_de_atendimento_humano": "o cliente pediu para falar com uma pessoa",
    "midia_nao_suportada": "o cliente mandou imagem, documento ou áudio que a IA não lê (pode ser comprovante)",
    "escalada_pelo_modelo": "a IA achou melhor passar para você",
    "possivel_comprovante": "o cliente mandou um arquivo depois do aceite: POSSÍVEL COMPROVANTE de pagamento. Confira no seu banco (nada foi marcado como pago)",
}


def motivo_legivel(motivo: str | None) -> str:
    m = motivo or ""
    if m in _MOTIVOS_ESCALADA:
        return _MOTIVOS_ESCALADA[m]
    if m.startswith("falha_repetida_de_geracao"):
        return "a IA não conseguiu gerar uma resposta válida"
    if m.startswith("desconto_acima_do_limite"):
        return "o cliente pediu desconto acima do limite da política"
    if m.startswith("fora_catalogo") or m.startswith("demanda"):
        return "o cliente pediu algo fora do catálogo"
    return m.replace("_", " ") or "motivo não informado"


def texto_notificacao_escalada(session: Session, conversa: WhatsappConversa, motivo: str | None) -> str:
    """Template fixo (sem IA): quem, por quê, as últimas mensagens e como devolver à IA."""
    empresa = session.get(Empresa, conversa.empresa_id) if conversa.empresa_id else None
    contato = session.get(WhatsappContato, conversa.contato_id)
    nome = (empresa.nome_fantasia or empresa.razao_social) if empresa else (contato.nome_exibido if contato else None)
    ultimas = session.execute(
        select(WhatsappMensagem).where(
            WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.texto.is_not(None),
            WhatsappMensagem.estado_transporte.not_in(("sugerida", "descartada", "obsoleta", "cancelado", "falhou", "aguardando_envio")),
        ).order_by(WhatsappMensagem.id.desc()).limit(4)
    ).scalars().all()[::-1]
    linhas = [f"Precisa de você: {nome or 'contato sem cadastro'}", f"Motivo: {motivo_legivel(motivo)}"]
    if contato and contato.telefone_e164:
        linhas.append(f"Telefone: {contato.telefone_e164}")
    if ultimas:
        linhas.append("Últimas mensagens:")
        for m in ultimas:
            quem = "Cliente" if m.direcao == "entrada" else "Nós"
            texto = " ".join((m.texto or "").split())
            linhas.append(f"- {quem}: {texto[:160]}{'…' if len(texto) > 160 else ''}")
    linhas.append("A IA pausou nesta conversa. Responda pelo celular; para devolver à IA, mande #bot no chat.")
    linhas.append(f"(conversa {conversa.id}, aba WhatsApp)")
    return chr(10).join(linhas)


def notificar_escalada(session: Session, conta: WhatsappConta, conversa: WhatsappConversa, motivo: str | None) -> None:
    """Enfileira o aviso de escalada ao operador. Mesmas garantias do aviso de aceite: nunca propaga erro."""
    if modo_de_envio(session) != "automatico":
        return  # copiloto: a escalada aparece na tela
    try:
        with session.begin_nested():
            session.add(WhatsappNotificacaoOperador(  # sai do número principal (é o seu), qualquer que seja o da conversa
                conta_id=obter_conta(session).id, tipo="escalada", conversa_id=conversa.id,
                texto=texto_notificacao_escalada(session, conversa, motivo),
            ))
    except Exception as exc:  # noqa: BLE001
        auditar(session, conta.id, "worker", "falha_ao_enfileirar_notificacao_de_escalada", "conversa", conversa.id,
                {"erro": f"{type(exc).__name__}: {str(exc)[:200]}"})


MSG_PAGAMENTO_NA_ENTREGA = ("Não precisa pagar nada agora: o pagamento é só no final, quando o site estiver pronto. "
                            "Aí te passo a chave Pix por aqui.")


def baloes_pix(config: dict, proposta) -> list[str]:
    """Mensagem de pagamento depois do aceite: template FIXO com a chave da política (a IA nunca escreve chave Pix).
    Política sem `pix.chave` = nada é enviado. A chave vai sozinha num balão, para copiar fácil."""
    if proposta.pacote == "site" and condicoes_do_site(config)["so_na_entrega"]:
        return [MSG_PAGAMENTO_NA_ENTREGA]  # nada de Pix agora: o cliente só paga quando o site estiver pronto
    pix = config.get("pix") or {}
    chave = (pix.get("chave") or "").strip()
    if not chave:
        return []
    titular = (pix.get("titular") or "").strip()
    tipo = (pix.get("tipo") or "").strip()
    total = proposta.setup_centavos
    if proposta.pacote == "site":
        cond = condicoes_do_site(config)
        if cond["preco_pix_centavos"]:  # o preço no Pix vale para a base do site; adicionais seguem pelo valor cheio
            adicionais = sum(i["centavos"] for i in (proposta.itens or []))
            total = adicionais + min(proposta.setup_centavos - adicionais, cond["preco_pix_centavos"])
        if cond["entrada_pct"]:
            entrada = (total * cond["entrada_pct"] + 50) // 100
            valor = (f"No Pix fica {formatar_reais(total)}: pode ser à vista, ou {cond['entrada_pct']}% de entrada "
                     f"({formatar_reais(entrada)}) e o restante na entrega")
        else:
            valor = f"No Pix fica {formatar_reais(total)}"
    else:
        valor = f"O valor é {formatar_reais(total)}"
    valor += (f", no nome de {titular}" if titular else "") + "."
    return [
        f"Pra seguir, o pagamento é por Pix. {valor} Vou te mandar a chave{f' ({tipo})' if tipo else ''} na próxima mensagem.",
        chave,
        "Assim que fizer, me manda o comprovante por aqui que eu passo pra equipe conferir.",
    ]


def notificar_aceite(session: Session, conta: WhatsappConta, conversa: WhatsappConversa, proposta, aceite_id: int) -> None:
    """Enfileira o aviso ao operador. NUNCA propaga erro: o aceite já está salvo e não pode ser revertido por isto.
    Usa SAVEPOINT; em falha registra a auditoria e segue."""
    if modo_de_envio(session) != "automatico":
        return  # modo copiloto: o aviso não sai pelo WhatsApp (o aceite aparece na tela)
    try:
        with session.begin_nested():
            session.execute(
                pg_insert(WhatsappNotificacaoOperador).values(
                    conta_id=obter_conta(session).id, tipo="aceite", aceite_id=aceite_id, conversa_id=conversa.id,
                    texto=texto_notificacao_aceite(session, conversa, proposta),
                ).on_conflict_do_nothing(index_elements=["aceite_id"])
            )
    except Exception as exc:  # noqa: BLE001
        auditar(session, conta.id, "worker", "falha_ao_enfileirar_notificacao_de_aceite", "proposta", proposta.id,
                {"erro": f"{type(exc).__name__}: {str(exc)[:200]}"})


# ---------------------------------------------------------------- ingestão

def _variantes_nono_digito(digitos_pn: str) -> list[str]:
    """Só para RECONHECER a mesma linha telefônica em duas grafias (celular brasileiro com ou sem o 9 após o DDD).

    Vale APENAS para telefones informados pelo próprio WhatsApp (remoteJid/remoteJidAlt), nunca para o que o operador digita, e serve
    só para achar um contato que JÁ existe. Nunca cria nem estende autorização. Fixo (8 dígitos começando com 2-5) não tem equivalente."""
    if not digitos_pn.startswith("55"):
        return []
    nacional = digitos_pn[2:]
    if len(nacional) == 10 and nacional[2] in "6789":
        return ["55" + nacional[:2] + "9" + nacional[2:]]
    if len(nacional) == 11 and nacional[2] == "9" and nacional[3] in "6789":
        return ["55" + nacional[:2] + nacional[3:]]
    return []


def _digitos_do_jid(jid: str) -> str:
    return jid.split("@")[0].split(":")[0]


def _escolher_principal(session: Session, ids: list[int]) -> int:
    """Prefere quem tem autorização ativa, depois quem tem telefone resolvido, depois o mais antigo."""
    def chave(cid: int):
        contato = session.get(WhatsappContato, cid)
        autorizado = session.execute(
            select(WhatsappAutorizacao.id).where(WhatsappAutorizacao.contato_id == cid, WhatsappAutorizacao.status == "ativa").limit(1)
        ).first() is not None
        return (0 if autorizado else 1, 0 if contato.telefone_e164 else 1, cid)
    return min(ids, key=chave)


def unir_contatos(session: Session, principal_id: int, outro_id: int, motivo: str = "identidade_confirmada") -> dict:
    """Une `outro` em `principal` (mesma pessoa vista por LID e por telefone). Preserva TODO o histórico: mensagens, tarefas, propostas,
    demandas e avisos passam para a conversa do principal; nada é apagado além da linha duplicada do contato/conversa.

    Autorização: nunca é criada aqui. As existentes migram; se ambos tinham uma ativa, mantém a do principal e revoga a outra.
    Supressão prevalece (migra para o principal)."""
    if principal_id == outro_id:
        return {}
    principal = session.get(WhatsappContato, principal_id, with_for_update=True)
    outro = session.get(WhatsappContato, outro_id, with_for_update=True)
    if principal is None or outro is None:
        raise ServicoErro("contato_nao_encontrado", "Contato inexistente.", 404)
    st = {"identificadores": 0, "conversas_unidas": 0, "mensagens": 0, "autorizacoes": 0, "supressoes": 0}

    st["identificadores"] = session.execute(
        update(WhatsappContatoIdentificador).where(WhatsappContatoIdentificador.contato_id == outro_id).values(contato_id=principal_id)
    ).rowcount or 0

    for sup in session.execute(select(WhatsappSupressao).where(WhatsappSupressao.contato_id == outro_id)).scalars().all():
        ja = session.execute(select(WhatsappSupressao.id).where(WhatsappSupressao.conta_id == sup.conta_id, WhatsappSupressao.contato_id == principal_id)).first()
        if ja:
            session.delete(sup)
        else:
            sup.contato_id = principal_id
            st["supressoes"] += 1
    session.flush()

    for aut in session.execute(select(WhatsappAutorizacao).where(WhatsappAutorizacao.contato_id == outro_id)).scalars().all():
        if aut.status == "ativa" and session.execute(
            select(WhatsappAutorizacao.id).where(WhatsappAutorizacao.conta_id == aut.conta_id, WhatsappAutorizacao.contato_id == principal_id,
                                                 WhatsappAutorizacao.status == "ativa")
        ).first():
            aut.status, aut.revogado_em, aut.motivo_revogacao, aut.versao = "revogada", agora_utc(), "contatos_unidos", aut.versao + 1
        aut.contato_id = principal_id
        st["autorizacoes"] += 1
    session.flush()

    for cv in session.execute(select(WhatsappConversa).where(WhatsappConversa.contato_id == outro_id).with_for_update()).scalars().all():
        cp = session.execute(
            select(WhatsappConversa).where(WhatsappConversa.conta_id == cv.conta_id, WhatsappConversa.contato_id == principal_id).with_for_update()
        ).scalar_one_or_none()
        if cp is None:  # só o outro tinha conversa: ela passa para o principal
            cv.contato_id = principal_id
            cv.versao += 1
            session.execute(update(WhatsappMensagem).where(WhatsappMensagem.conversa_id == cv.id).values(contato_id=principal_id))
            session.execute(update(WhatsappOutbox).where(WhatsappOutbox.conversa_id == cv.id).values(contato_id=principal_id))
            continue
        st["mensagens"] += session.execute(
            update(WhatsappMensagem).where(WhatsappMensagem.conversa_id == cv.id).values(conversa_id=cp.id, contato_id=principal_id)
        ).rowcount or 0
        session.execute(update(WhatsappOutbox).where(WhatsappOutbox.conversa_id == cv.id).values(conversa_id=cp.id, contato_id=principal_id))
        for modelo in (WhatsappJob, WhatsappAiRun, PropostaComercial, DemandaComercial, WhatsappNotificacaoOperador):
            session.execute(update(modelo).where(modelo.conversa_id == cv.id).values(conversa_id=cp.id))
        for campo in ("ultima_recebida_em", "ultima_enviada_em"):
            a, b = getattr(cp, campo), getattr(cv, campo)
            if b is not None and (a is None or b > a):
                setattr(cp, campo, b)
        cp.empresa_id = cp.empresa_id or cv.empresa_id
        cp.versao += 1  # tarefas em andamento reavaliam com o histórico completo
        session.flush()
        session.delete(cv)
        st["conversas_unidas"] += 1
    session.execute(update(WhatsappMensagem).where(WhatsappMensagem.contato_id == outro_id).values(contato_id=principal_id))
    session.execute(update(WhatsappOutbox).where(WhatsappOutbox.contato_id == outro_id).values(contato_id=principal_id))

    principal.telefone_e164 = principal.telefone_e164 or outro.telefone_e164
    principal.nome_exibido = principal.nome_exibido or outro.nome_exibido
    principal.identidade_resolvida = bool(principal.identidade_resolvida or outro.identidade_resolvida)
    session.flush()
    session.delete(outro)
    auditar(session, None, "sistema", "contatos_unidos", "contato", principal_id, {"unido": outro_id, "motivo": motivo, **st})
    session.flush()
    return st


def _resolver_contato(session: Session, conta_id: int, jid: str | None, jid_alt: str | None, push_name: str | None) -> WhatsappContato:
    """Identifica o contato de uma mensagem recebida. Considera TODOS os identificadores que o WhatsApp informou (LID e telefone):
    se eles apontarem para contatos diferentes, são a mesma pessoa e os contatos são UNIDOS.

    Nunca deduz telefone a partir de um LID. Telefone só vem de `@s.whatsapp.net` (informado pelo WhatsApp). Achar o contato nunca
    autoriza nada: a autorização continua sendo do clique explícito do operador, verificada depois por contato."""
    def tipo_de(identificador: str) -> str:
        return "lid" if identificador.endswith("@lid") else "jid"

    ids = [(tipo_de(i), i) for i in (jid, jid_alt) if i]
    achados: list[int] = []

    def somar(contato_id: int | None) -> None:
        if contato_id and contato_id not in achados:
            achados.append(contato_id)

    for tipo, ident in ids:
        somar(session.execute(
            select(WhatsappContatoIdentificador.contato_id).where(
                WhatsappContatoIdentificador.conta_id == conta_id, WhatsappContatoIdentificador.tipo == tipo,
                WhatsappContatoIdentificador.identificador == ident,
            )
        ).scalar_one_or_none())

    telefones = [i for _, i in ids if i.endswith("@s.whatsapp.net")]
    for pn in telefones:
        digitos = _digitos_do_jid(pn)
        for d in [digitos, *_variantes_nono_digito(digitos)]:  # equivalência do 9: só para RECONHECER quem já existe
            for cid in session.execute(select(WhatsappContato.id).where(WhatsappContato.telefone_e164 == "+" + d)).scalars().all():
                somar(cid)
            somar(session.execute(
                select(WhatsappContatoIdentificador.contato_id).where(
                    WhatsappContatoIdentificador.conta_id == conta_id, WhatsappContatoIdentificador.tipo == "jid",
                    WhatsappContatoIdentificador.identificador == d + "@s.whatsapp.net",
                ).limit(1)
            ).scalar_one_or_none())

    if achados:
        contato_id = _escolher_principal(session, achados) if len(achados) > 1 else achados[0]
        for outro in achados:
            if outro != contato_id:
                unir_contatos(session, contato_id, outro, "lid_e_telefone_da_mesma_pessoa")
    else:
        if telefones:
            contato = WhatsappContato(telefone_e164="+" + _digitos_do_jid(telefones[0]), nome_exibido=push_name, identidade_resolvida=True)
        else:  # só LID, sem par de telefone: identidade NÃO resolvida
            contato = WhatsappContato(nome_exibido=push_name, identidade_resolvida=False)
        session.add(contato)
        session.flush()
        contato_id = contato.id
    for tipo, ident in ids:
        session.execute(
            pg_insert(WhatsappContatoIdentificador).values(
                conta_id=conta_id, contato_id=contato_id, tipo=tipo, identificador=ident, origem="evento_recebido"
            ).on_conflict_do_nothing(constraint="uq_wa_identificador")
        )
    contato = session.get(WhatsappContato, contato_id)
    if push_name and not contato.nome_exibido:
        contato.nome_exibido = push_name
    return contato


def eh_comando_bot(texto: str | None) -> bool:
    return (texto or "").strip().casefold() == "#bot"


# Com o PC desligado, leads responderam "Sim" à abordagem; ao reconectar, o WhatsApp entregou
# essas respostas como sincronização de histórico e o bot ignorou todas. Resposta de até 24 h, mais nova que a nossa última
# mensagem, é tratada como mensagem normal; o resto do histórico continua sem disparar nada.
HISTORICO_RESPONDE_ATE = timedelta(hours=24)


def _historico_recente(conversa: WhatsappConversa, ev: WhatsappEventoEntrada, agora: datetime) -> bool:
    ts = ev.ts_provedor
    if ts is None or agora - ts > HISTORICO_RESPONDE_ATE:
        return False
    return conversa.ultima_enviada_em is None or ts > conversa.ultima_enviada_em


def agendar_job_entrada(session: Session, conversa: WhatsappConversa, mensagem_id: int, agora: datetime, limites: dict) -> None:
    """Agrupa mensagens seguidas: espera ~8 s após a última, no máximo 20 s desde a primeira."""
    espera = timedelta(seconds=limites["espera_agrupamento_seg"])
    maximo = timedelta(seconds=limites["espera_agrupamento_max_seg"])
    job = session.execute(
        select(WhatsappJob).where(
            WhatsappJob.conversa_id == conversa.id, WhatsappJob.tipo == "processar_entrada", WhatsappJob.status == "pendente"
        ).with_for_update()
    ).scalars().first()
    if job is not None:
        primeira = job.primeira_entrada_em or job.criado_em
        job.proxima_execucao_em = min(agora + espera, primeira + maximo)
        return
    session.add(WhatsappJob(
        tipo="processar_entrada", conta_id=conversa.conta_id, conversa_id=conversa.id,
        chave_idempotencia=f"entrada:{conversa.id}:{mensagem_id}", primeira_entrada_em=agora, proxima_execucao_em=agora + espera,
    ))


_ORDEM_TRANSPORTE = {"aguardando_envio": 0, "envio_em_andamento": 1, "aceita": 2, "entregue": 3, "lida": 4}
_STATUS_RECIBO = {"sent": "aceita", "server_ack": "aceita", "delivered": "entregue", "delivery_ack": "entregue", "read": "lida", "played": "lida"}


def _aplicar_recibo(session: Session, ev: WhatsappEventoEntrada) -> None:
    msg = session.execute(
        select(WhatsappMensagem).where(
            WhatsappMensagem.conta_id == ev.conta_id, WhatsappMensagem.provider_msg_id == ev.provider_msg_id, WhatsappMensagem.provider_from_me.is_(True)
        )
    ).scalar_one_or_none()
    if msg is None:
        return
    status = (ev.dados or {}).get("status")
    novo = _STATUS_RECIBO.get(status)
    if status in ("error", "failed"):
        novo = "falhou"
    if novo is None:
        return
    atual = msg.estado_transporte
    if novo == "falhou" or _ORDEM_TRANSPORTE.get(novo, 0) > _ORDEM_TRANSPORTE.get(atual, 0):
        msg.estado_transporte = novo
        if msg.outbox_id:
            session.execute(update(WhatsappOutbox).where(WhatsappOutbox.id == msg.outbox_id).values(status=novo))
    session.add(WhatsappMensagemEvento(mensagem_id=msg.id, evento=novo, ocorrido_em=ev.ts_provedor or agora_utc(), metadados=ev.dados))


def _aplicar_conversa_apagada(session: Session, ev: WhatsappEventoEntrada, agora: datetime) -> None:
    """Você apagou a conversa no WhatsApp do celular = "Remover da automação": revoga a autorização e cancela o que
    estava pendente (abordagem, resposta, lembrete). O número não é bloqueado; dá para autorizar de novo depois."""
    conta = session.get(WhatsappConta, ev.conta_id)
    contato = _resolver_contato(session, conta.id, ev.jid, ev.jid_alt, None)
    aut = autorizacao_ativa(session, conta.id, contato.id, agora)
    if aut is not None:
        revogar_autorizacao(session, aut.id, "dispositivo", motivo="conversa_apagada_no_celular")
    auditar(session, conta.id, "operador", "conversa_apagada_no_celular", "contato", contato.id,
            {"autorizacao_revogada": aut.id if aut else None})


def ingerir_eventos(session: Session, agora: datetime | None = None, limite: int = 200) -> int:
    """Interpreta os eventos brutos do gateway. NENHUMA chamada ao DeepSeek acontece aqui; só decide
    escopo e agenda o job. Mensagem de número sem autorização ativa vira `fora_escopo`, sem job e sem resposta."""
    agora = agora or agora_utc()
    eventos = session.execute(
        select(WhatsappEventoEntrada).where(WhatsappEventoEntrada.processado.is_(False)).order_by(WhatsappEventoEntrada.id)
        .limit(limite).with_for_update(skip_locked=True)
    ).scalars().all()
    config_pol = politica_ativa(session).config
    limites = config_pol["limites"]
    manual = modo_envio(config_pol) != "automatico"
    for ev in eventos:
        if ev.tipo == "recibo":
            _aplicar_recibo(session, ev)
            ev.processado = True
            continue
        if ev.tipo == "chat_apagado":  # tipo tem até 12 caracteres
            _aplicar_conversa_apagada(session, ev, agora)
            ev.processado = True
            continue
        if ev.from_me and ev.provider_msg_id and session.execute(
            select(WhatsappNotificacaoOperador.id).where(WhatsappNotificacaoOperador.provider_msg_id == ev.provider_msg_id)
        ).first():  # eco do aviso interno ao operador: não é conversa com lead
            ev.processado = True
            continue
        if (ev.tipo_msg or "texto") == "texto" and not (ev.texto or "").strip():
            # "Texto" sem texto não é mensagem de ninguém: é aviso do WhatsApp (ex.: "a duração das mensagens temporárias
            # foi atualizada"). Antes virava "[texto]" na conversa, a IA respondia a nada e, vindo do seu aparelho,
            # tirava a conversa da IA como se você tivesse escrito.
            ev.processado = True
            continue
        conta = session.get(WhatsappConta, ev.conta_id)
        contato = _resolver_contato(session, conta.id, ev.jid, ev.jid_alt, ev.push_name)
        conversa = session.execute(
            select(WhatsappConversa).where(WhatsappConversa.conta_id == conta.id, WhatsappConversa.contato_id == contato.id).with_for_update()
        ).scalar_one_or_none()
        if conversa is None:
            conversa = WhatsappConversa(conta_id=conta.id, contato_id=contato.id, controle="fora_escopo")
            session.add(conversa)
            session.flush()

        if ev.from_me and ev.origem != "historico" and eh_comando_bot(ev.texto):
            # "#bot" mandado pelo operador no chat: devolve a conversa à IA (o gateway apaga o comando para todos).
            # Não entra no histórico. Mesmas regras do botão "Retomar IA" (autorização ativa, sem supressão).
            ev.processado = True
            if not manual and conversa.controle == "humano":
                try:
                    mudar_controle(session, conversa.id, "automatizada", "comando_#bot")
                except ServicoErro as exc:
                    auditar(session, conta.id, "operador", "comando_bot_recusado", "conversa", conversa.id, {"motivo": exc.codigo})
            elif not manual:
                auditar(session, conta.id, "operador", "comando_bot_recusado", "conversa", conversa.id, {"motivo": f"controle_{conversa.controle}"})
            continue
        if manual and ev.from_me and ev.origem != "historico" and ev.texto:
            # Modo copiloto: o operador enviou pelo app. Se o texto bate com uma sugestão pendente, reconcilia sozinho.
            alvo = " ".join(ev.texto.split()).casefold()
            pendentes = session.execute(
                select(WhatsappMensagem).where(WhatsappMensagem.conversa_id == conversa.id, WhatsappMensagem.estado_transporte == "sugerida")
                .order_by(WhatsappMensagem.id.desc())
            ).scalars().all()
            achada = next((m for m in pendentes if " ".join((m.texto or "").split()).casefold() == alvo), None)
            if achada is not None:
                confirmar_sugestao(session, achada.id, "dispositivo", provider_msg_id=ev.provider_msg_id, agora=ev.ts_provedor or agora)
                ev.processado = True
                continue
        automatica = not ev.from_me and resposta_automatica(ev.texto)
        fila = session.execute(
            pg_insert(WhatsappMensagem).values(
                conta_id=conta.id, conversa_id=conversa.id, contato_id=contato.id,
                direcao="saida" if ev.from_me else "entrada", autoria="operador" if ev.from_me else "cliente",
                tipo=ev.tipo_msg or "texto", texto=ev.texto, provider_msg_id=ev.provider_msg_id, provider_from_me=ev.from_me,
                provider_jid=ev.jid, ts_provedor=ev.ts_provedor, estado_transporte="entregue",
                origem="dispositivo_proprio" if ev.from_me and ev.origem != "historico" else ev.origem,
                meta={"automatica": True} if automatica else None,
            ).on_conflict_do_nothing(index_elements=["conta_id", "provider_msg_id", "provider_from_me"],
                                     index_where=WhatsappMensagem.provider_msg_id.is_not(None)).returning(WhatsappMensagem.id)
        ).scalar_one_or_none()
        ev.processado = True
        if fila is None:  # duplicata (evento repetido) ou eco de mensagem enviada pelo próprio sistema
            continue
        msg_id = fila
        if ev.from_me:
            if manual:  # copiloto: tudo que sai é do operador; não pausa a IA, só invalida sugestões desatualizadas
                if ev.origem != "historico":
                    obsoletar_sugestoes(session, conversa.id)
                continue
            if ev.origem != "historico" and conversa.controle == "automatizada":
                conversa.controle, conversa.motivo_escalada = "humano", "intervencao_no_aparelho"
                conversa.versao += 1
                _cancelar_pendentes(session, conta.id, conversa.id, "intervencao_no_aparelho", so_ia=True)
            continue
        if automatica:  # saudação/ausência automática do WhatsApp Business: fica no histórico, mas não é a pessoa respondendo
            continue
        conversa.ultima_recebida_em = ev.ts_provedor or agora
        conversa.versao += 1
        if ev.origem == "historico" and not _historico_recente(conversa, ev, agora):
            continue  # histórico antigo (ou já respondido) nunca dispara contato retroativo
        obsoletar_sugestoes(session, conversa.id)  # o cliente escreveu: qualquer sugestão pendente ficou desatualizada
        if suprimido(session, conta.id, contato.id):
            continue
        aut = autorizacao_ativa(session, conta.id, contato.id, agora)
        if aut is None:
            if conversa.controle not in ("encerrada",):
                conversa.controle = "fora_escopo"
            continue
        if conversa.controle == "encerrada" and cliente_voltou_atras(conversa, ev.texto):
            reabrir_conversa(session, conversa, msg_id)
        if conversa.controle == "automatizada":
            agendar_job_entrada(session, conversa, msg_id, agora, limites)
    session.flush()
    return len(eventos)


# O cliente recusa, o bot encerra e, segundos depois, o cliente volta atrás. Conversa encerrada PELO BOT (não por você, não por descadastro) reabre
# quando o cliente escreve algo que não é só "ok" nem outra recusa.
_OUTRA_RECUSA = re.compile(r"^\W*n[aã]o\W*$|n[aã]o (tenho|temos) interesse|n[aã]o quero|n[aã]o precis|pa?r[ae] de (me )?(mandar|chamar)|"
                           r"n[aã]o me (mande|chame|procure)", re.I)


def cliente_voltou_atras(conversa: WhatsappConversa, texto: str | None) -> bool:
    if (conversa.estado_comercial or {}).get("encerrada_por") not in ("ia", "follow_up"):
        return False
    return bool(texto and texto.strip()) and not so_reconhecimento(texto) and not _OUTRA_RECUSA.search(texto)


def reabrir_conversa(session: Session, conversa: WhatsappConversa, mensagem_id: int) -> None:
    estado = {k: v for k, v in (conversa.estado_comercial or {}).items() if k != "encerrada_por"}
    estado["reaberturas"] = int(estado.get("reaberturas", 0)) + 1
    conversa.controle, conversa.estagio, conversa.motivo_escalada = "automatizada", "qualificacao", None
    conversa.estado_comercial, conversa.versao = estado, conversa.versao + 1
    auditar(session, conversa.conta_id, "worker", "conversa_reaberta_cliente_voltou", "conversa", conversa.id, {"mensagem_id": mensagem_id})
