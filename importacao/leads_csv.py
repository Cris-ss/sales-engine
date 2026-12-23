"""Importa o CSV de leads para o banco.

Uso: python -m importacao.leads_csv caminho/leads.csv            (só mostra o que faria)
     python -m importacao.leads_csv caminho/leads.csv --aplicar  (grava)

Regras:
- Identidade do lead = place id do Google Maps (vem no link da coluna "Google Maps").
  Reimportar o mesmo CSV não duplica: atualiza os campos que vêm do CSV.
- Nicho do CSV precisa estar mapeado em `config/nichos.yaml` (campo `csv`).
  Se algum nome não estiver, nada é gravado.
- Importar NUNCA autoriza WhatsApp: autorização continua manual, por número (etapa7).
- O texto do CSV vai num bloco próprio de `contexto_manual`; o que você escreveu
  fora desse bloco é preservado.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from dataclasses import dataclass

from sqlalchemy import select

from db.models import Empresa, LeadScore, Nicho, Validacao

FONTE = "csv"
MODELO_SCORE = "csv"
VERSAO_SCORE = "csv-v1"
FONTE_GEO = "csv_google_maps"
INICIO_BLOCO, FIM_BLOCO = "[CSV]", "[/CSV]"

COLUNAS_OBRIGATORIAS = ("Nome", "Nicho", "Telefone", "Google Maps")

UF_POR_DDD = {
    **dict.fromkeys((11, 12, 13, 14, 15, 16, 17, 18, 19), "SP"),
    **dict.fromkeys((21, 22, 24), "RJ"), **dict.fromkeys((27, 28), "ES"),
    **dict.fromkeys((31, 32, 33, 34, 35, 37, 38), "MG"),
    **dict.fromkeys((41, 42, 43, 44, 45, 46), "PR"), **dict.fromkeys((47, 48, 49), "SC"),
    **dict.fromkeys((51, 53, 54, 55), "RS"),
    61: "DF", **dict.fromkeys((62, 64), "GO"), 63: "TO", **dict.fromkeys((65, 66), "MT"),
    67: "MS", 68: "AC", 69: "RO",
    **dict.fromkeys((71, 73, 74, 75, 77), "BA"), 79: "SE",
    **dict.fromkeys((81, 87), "PE"), 82: "AL", 83: "PB", 84: "RN", **dict.fromkeys((85, 88), "CE"),
    **dict.fromkeys((86, 89), "PI"),
    **dict.fromkeys((91, 93, 94), "PA"), **dict.fromkeys((92, 97), "AM"), 95: "RR", 96: "AP",
    **dict.fromkeys((98, 99), "MA"),
}

_PLACE_ID = re.compile(r"!19s(ChIJ[A-Za-z0-9_-]+)")
_COORDS = re.compile(r"!3d(-?\d+(?:\.\d+)?)!4d(-?\d+(?:\.\d+)?)")


class ImportacaoRecusada(Exception):
    pass


@dataclass
class LeadCsv:
    place_id: str
    nome: str
    nicho_csv: str
    telefone: str  # só dígitos, com DDD, sem 55
    municipio: str | None
    uf: str | None
    site: str | None
    score: float | None
    latitude: float | None
    longitude: float | None
    contexto: str

    @property
    def externo_id(self) -> str:
        return f"{FONTE}:{self.place_id}"


def _texto(linha: dict, coluna: str) -> str | None:
    valor = (linha.get(coluna) or "").strip()
    return valor or None


def _numero(valor: str | None) -> float | None:
    try:
        return float(valor.replace(",", ".")) if valor else None
    except ValueError:
        return None


def _telefone(valor: str | None) -> str | None:
    digitos = "".join(c for c in (valor or "") if c.isdigit())
    if digitos.startswith("55") and len(digitos) in (12, 13):
        digitos = digitos[2:]
    return digitos if len(digitos) in (10, 11) else None


def _montar_contexto(linha: dict, tem_site: bool) -> str:
    # "Tem site: Não" às vezes contradiz o próprio resumo do CSV: registrar como "não encontrado", não como fato.
    partes = [f"Site: {_texto(linha, 'Site')}" if tem_site else "Site: nenhum encontrado na busca (confirmar na conversa)."]
    for coluna, rotulo in (("Instagram", "Instagram"), ("Seguidores", "Seguidores no Instagram"), ("Facebook", "Facebook"),
                           ("E-mail", "E-mail"), ("Responsável", "Responsável")):
        if _texto(linha, coluna):
            partes.append(f"{rotulo}: {_texto(linha, coluna)}")
    nota, qtd = _numero(_texto(linha, "Avaliação")), _numero(_texto(linha, "Nº avaliações"))
    if qtd and nota is not None:
        partes.append(f"Google Maps: nota {nota:g} em {int(qtd)} avaliações")
    if _texto(linha, "WhatsApp recusou em"):
        partes.append(f"CSV registrou recusa no WhatsApp em {_texto(linha, 'WhatsApp recusou em')}")
    if _texto(linha, "Resumo"):
        partes.append(f"Resumo: {_texto(linha, 'Resumo')}")
    return "\n".join(partes)


def ler_csv(caminho: str) -> tuple[list[LeadCsv], list[str]]:
    """Lê e valida o CSV sem tocar no banco. Devolve (leads, avisos por linha descartada)."""
    with open(caminho, encoding="utf-8-sig", newline="") as f:
        linhas = list(csv.DictReader(f, delimiter=";"))
    if not linhas:
        raise ImportacaoRecusada("CSV vazio.")
    faltando = [c for c in COLUNAS_OBRIGATORIAS if c not in linhas[0]]
    if faltando:
        raise ImportacaoRecusada(f"Colunas ausentes no CSV: {', '.join(faltando)} (o arquivo é mesmo um CSV de leads?)")

    leads: list[LeadCsv] = []
    avisos: list[str] = []
    vistos: set[str] = set()
    for n, linha in enumerate(linhas, start=2):  # linha 1 = cabeçalho
        nome = _texto(linha, "Nome") or f"(linha {n})"
        m = _PLACE_ID.search(linha.get("Google Maps") or "")
        if not m:
            avisos.append(f"linha {n} ({nome}): sem place id no link do Google Maps, ignorada")
            continue
        if m.group(1) in vistos:
            avisos.append(f"linha {n} ({nome}): repetida no CSV, ignorada")
            continue
        telefone = _telefone(_texto(linha, "Telefone"))
        if not telefone:
            avisos.append(f"linha {n} ({nome}): telefone ausente ou inválido, ignorada")
            continue
        vistos.add(m.group(1))
        coords = _COORDS.search(linha.get("Google Maps") or "")
        tem_site = bool(_texto(linha, "Site"))
        leads.append(LeadCsv(
            place_id=m.group(1), nome=nome, nicho_csv=_texto(linha, "Nicho") or "",
            telefone=telefone, municipio=_texto(linha, "Cidade"),
            uf=(_texto(linha, "Estado") or UF_POR_DDD.get(int(telefone[:2])) or None),
            site=_texto(linha, "Site"), score=_numero(_texto(linha, "Score")),
            latitude=float(coords.group(1)) if coords else None, longitude=float(coords.group(2)) if coords else None,
            contexto=_montar_contexto(linha, tem_site),
        ))
    return leads, avisos


def mapa_de_nichos(config: dict) -> dict[str, str]:
    """Nome do nicho no CSV (casefold) -> slug do nicho no nichos.yaml."""
    mapa: dict[str, str] = {}
    for slug, dados in config["nichos"].items():
        for nome in dados.get("csv") or []:
            mapa[nome.strip().casefold()] = slug
    return mapa


def mesclar_contexto(atual: str | None, bloco: str) -> str:
    """Troca só o bloco [CSV]...[/CSV]; o texto do operador fora dele fica intacto."""
    novo = f"{INICIO_BLOCO}\n{bloco}\n{FIM_BLOCO}"
    atual = atual or ""
    ini, fim = atual.find(INICIO_BLOCO), atual.find(FIM_BLOCO)
    if ini != -1 and fim > ini:
        return (atual[:ini] + novo + atual[fim + len(FIM_BLOCO):]).strip()
    return f"{novo}\n\n{atual}".strip()


def garantir_nichos(session, config: dict, slugs: set[str]) -> dict[str, int]:
    """Cria (sem commit) os nichos usados que ainda não estão no banco. slug -> id."""
    ids: dict[str, int] = {}
    for slug in slugs:
        nicho = session.execute(select(Nicho).where(Nicho.slug == slug)).scalar_one_or_none()
        if nicho is None:
            dados = config["nichos"][slug]
            nicho = Nicho(slug=slug, nome=dados["nome"], cnae=dados.get("cnae"), contexto_dores=dados.get("contexto_dores"),
                          argumentos_venda=dados.get("argumentos_venda"), tom_abordagem=dados.get("tom_abordagem"))
            session.add(nicho)
            session.flush()
        ids[slug] = nicho.id
    return ids


@dataclass
class Resultado:
    novos: int = 0
    atualizados: int = 0
    scores_gravados: int = 0


def importar(session, leads: list[LeadCsv], nicho_id_por_csv: dict[str, int]) -> Resultado:
    """Grava os leads na sessão (sem commit). `nicho_id_por_csv` deve cobrir todos os nichos dos leads."""
    from api.persistence.geo_models import EmpresaGeolocalizacao

    r = Resultado()
    for lead in leads:
        empresa = session.execute(select(Empresa).where(Empresa.fonte_externo_id == lead.externo_id)).scalar_one_or_none()
        if empresa is None:
            empresa = Empresa(fonte=FONTE, fonte_externo_id=lead.externo_id)
            session.add(empresa)
            r.novos += 1
        else:
            r.atualizados += 1
        empresa.nicho_id = nicho_id_por_csv[lead.nicho_csv.casefold()]
        empresa.nome_fantasia = lead.nome
        empresa.telefone1 = lead.telefone
        empresa.municipio = lead.municipio or empresa.municipio
        empresa.uf = lead.uf or empresa.uf
        empresa.contexto_manual = mesclar_contexto(empresa.contexto_manual, lead.contexto)
        session.flush()

        validacao = session.execute(select(Validacao).where(Validacao.empresa_id == empresa.id)).scalar_one_or_none()
        if validacao is None:
            validacao = Validacao(empresa_id=empresa.id)
            session.add(validacao)
        validacao.place_id = lead.place_id
        validacao.site_url = lead.site

        if lead.score is not None:
            ultimo = session.execute(
                select(LeadScore.score).where(LeadScore.empresa_id == empresa.id, LeadScore.modelo_usado == MODELO_SCORE)
                .order_by(LeadScore.criado_em.desc(), LeadScore.id.desc()).limit(1)
            ).scalar_one_or_none()
            if ultimo != lead.score:
                session.add(LeadScore(empresa_id=empresa.id, score=lead.score, modelo_usado=MODELO_SCORE,
                                      prompt_versao=VERSAO_SCORE, justificativa="Score vindo do CSV."))
                r.scores_gravados += 1

        if lead.latitude is not None:
            geo = session.execute(
                select(EmpresaGeolocalizacao).where(EmpresaGeolocalizacao.empresa_id == empresa.id)
            ).scalar_one_or_none()
            if geo is None:
                session.add(EmpresaGeolocalizacao(
                    empresa_id=empresa.id, latitude=lead.latitude, longitude=lead.longitude,
                    fonte=FONTE_GEO, precisao="estabelecimento", status="localizada",
                ))
            elif geo.fonte == FONTE_GEO:
                geo.latitude, geo.longitude = lead.latitude, lead.longitude
        session.flush()
    return r


def _relatar_ja_contatados(session, leads: list[LeadCsv]) -> None:
    """Avisa quais leads do CSV NÃO vão para a fila de abordagem: número que já teve contato ou repetido no próprio CSV."""
    try:
        from etapa7_whatsapp.fila import MOTIVOS_OCULTO, historico_dos_numeros
        from etapa7_whatsapp.servico import normalizar_telefone_e164
    except ModuleNotFoundError:  # instalação sem a etapa 7
        return
    hist = historico_dos_numeros(session)
    vistos: dict[str, str] = {}
    fora: list[str] = []
    for lead in leads:
        e164 = normalizar_telefone_e164(lead.telefone) if lead.telefone else None
        if not e164:
            continue
        if e164 in hist:
            fora.append(f"{lead.nome} ({lead.telefone}): {MOTIVOS_OCULTO[hist[e164]['motivo']]}")
        elif e164 in vistos:
            fora.append(f"{lead.nome} ({lead.telefone}): mesmo número de {vistos[e164]}")
        else:
            vistos[e164] = lead.nome
    if fora:
        print(f"{len(fora)} lead(s) NÃO vão para a fila de abordagem (o número já teve contato ou se repete):")
        for linha in fora:
            print(f"  - {linha}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m importacao.leads_csv", description=__doc__.splitlines()[0])
    parser.add_argument("csv")
    parser.add_argument("--aplicar", action="store_true", help="grava no banco (sem isso, só mostra o que faria)")
    args = parser.parse_args(argv)

    from dotenv import load_dotenv

    from db.models import get_session_factory, init_db
    from main import carregar_nichos_config

    try:
        leads, avisos = ler_csv(args.csv)
        config = carregar_nichos_config()
        mapa = mapa_de_nichos(config)
        sem_dono = sorted({l.nicho_csv for l in leads if l.nicho_csv.casefold() not in mapa})
        if sem_dono:
            raise ImportacaoRecusada(
                "Nichos do CSV sem correspondente em config/nichos.yaml (campo `csv`): " + ", ".join(sem_dono)
            )
    except ImportacaoRecusada as exc:
        print(f"RECUSADO: {exc}")
        return 2

    for aviso in avisos:
        print(f"  aviso: {aviso}")
    print(f"{len(leads)} leads válidos no CSV ({len(avisos)} ignorados).")

    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))
    session = get_session_factory(init_db(os.environ["DATABASE_URL"]))()
    try:
        usados = {mapa[l.nicho_csv.casefold()] for l in leads}
        id_por_slug = garantir_nichos(session, config, usados)
        ids = {nome: id_por_slug[slug] for nome, slug in mapa.items() if slug in usados}
        r = importar(session, leads, ids)
        print(f"Novos: {r.novos} · já existentes (atualizados): {r.atualizados} · scores gravados: {r.scores_gravados}")
        _relatar_ja_contatados(session, leads)
        if args.aplicar:
            session.commit()
            print("Gravado.")
        else:
            session.rollback()
            print("Nada gravado (simulação). Rode de novo com --aplicar para gravar.")
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
