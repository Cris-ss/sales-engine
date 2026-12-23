"""Helpers compartilhados de nichos e de inserção de leads locais (OSM).

Leads novos chegam por dois caminhos:
    - importação do CSV de leads (`python -m importacao.leads_csv`);
    - lotes de prospecção OSM (`python -m maintenance.prospeccao.worker`).

A busca na Receita (Apify), a validação via Google Places, o score DeepSeek e o
envio de e-mail foram removidos: o contato é feito pelo WhatsApp (etapa7).
"""

from __future__ import annotations

import os
import unicodedata
from typing import Iterable

import yaml

from db.models import Empresa, Nicho
from etapa1_busca.osm_client import EmpresaOsm

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config", "nichos.yaml")


def carregar_nichos_config() -> dict:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def sincronizar_nichos(session, config: dict) -> dict[str, Nicho]:
    nichos_por_slug: dict[str, Nicho] = {}
    for slug, dados in config["nichos"].items():
        nicho = session.query(Nicho).filter_by(slug=slug).one_or_none()
        if nicho is None:
            nicho = Nicho(slug=slug)
            session.add(nicho)
        nicho.nome = dados["nome"]
        nicho.cnae = dados.get("cnae")
        nicho.contexto_dores = dados.get("contexto_dores")
        nicho.argumentos_venda = dados.get("argumentos_venda")
        nicho.tom_abordagem = dados.get("tom_abordagem")
        nichos_por_slug[slug] = nicho
    session.commit()
    return nichos_por_slug


def etapa1_buscar_empresas_osm(
    session, nicho: Nicho, itens: Iterable[EmpresaOsm], fonte: str = "openstreetmap",
    deduplicar_nome_local: bool = False,
) -> list[tuple[int, EmpresaOsm]]:
    """Insere somente estabelecimentos locais ainda não vistos; não altera empresas existentes."""
    inseridas: list[tuple[int, EmpresaOsm]] = []
    chaves_existentes: set[tuple[str, str, str]] = set()
    if deduplicar_nome_local:
        existentes = session.query(Empresa.nome_fantasia, Empresa.municipio, Empresa.uf).filter(Empresa.nicho_id == nicho.id).all()
        chaves_existentes = {_chave_empresa_local(*linha) for linha in existentes}
    for item in itens:
        if session.query(Empresa.id).filter_by(fonte_externo_id=item.externo_id).first():
            continue
        chave = _chave_empresa_local(item.nome, item.municipio, item.uf)
        if deduplicar_nome_local and chave in chaves_existentes:
            continue
        empresa = Empresa(
            nicho_id=nicho.id, fonte=fonte, fonte_externo_id=item.externo_id,
            nome_fantasia=item.nome, municipio=item.municipio, uf=item.uf,
            logradouro=item.logradouro, numero=item.numero, bairro=item.bairro, cep=item.cep,
            telefone1=item.telefone,
        )
        session.add(empresa)
        session.flush()
        inseridas.append((empresa.id, item))
        chaves_existentes.add(chave)
    return inseridas


def _chave_empresa_local(nome: str | None, municipio: str | None, uf: str | None) -> tuple[str, str, str]:
    def normalizar(valor: str | None) -> str:
        base = unicodedata.normalize("NFKD", valor or "")
        return "".join(c for c in base if not unicodedata.combining(c)).casefold().strip()

    return normalizar(nome), normalizar(municipio), normalizar(uf)
