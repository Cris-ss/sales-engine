"""Importação do CSV de leads: leitura sem banco + gravação no banco de teste."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from api.persistence.geo_models import EmpresaGeolocalizacao
from db.models import Empresa, LeadScore, Nicho, Validacao
from importacao.leads_csv import ImportacaoRecusada, garantir_nichos, importar, ler_csv, mapa_de_nichos, mesclar_contexto

CABECALHO = ('"Nome";"Nicho";"Telefone";"WhatsApp provável";"WhatsApp recusou em";"Site";"Tem site";"Instagram";"Seguidores";'
             '"E-mail";"Facebook";"Responsável";"Resumo";"Cidade";"Estado";"Score";"Avaliação";"Nº avaliações";"Fonte";"Google Maps";"Encontrado em"')
MAPS = "https://www.google.com/maps/place/X/data=!4m7!3m6!1s0x1:0x2!8m2!3d-15.84!4d-48.02!16s%2Fg%2Fx!19s{pid}?authuser=0"


def _linha(nome="Clínica Exemplo", nicho="Dentista", tel="(61) 99999-0000", site="", score="80", cidade="", uf="",
           pid="ChIJexemplo1", resumo="", nota="4.5", qtd="10"):
    return (f'"{nome}";"{nicho}";"{tel}";"Sim";"";"{site}";"{"Sim" if site else "Não"}";"";"";"";"";"";"{resumo}";'
            f'"{cidade}";"{uf}";"{score}";"{nota}";"{qtd}";"Google Maps (local)";"{MAPS.format(pid=pid)}";"2026-09-29T19:12:46.556Z"')


def _csv(tmp_path, *linhas) -> str:
    p = tmp_path / "leads.csv"
    p.write_text("﻿" + "\r\n".join((CABECALHO, *linhas)) + "\r\n", encoding="utf-8")
    return str(p)


CONFIG = {"nichos": {"odontologia": {"nome": "Dentistas", "csv": ["Clínica odontológica", "Dentista"]}}}


def test_le_campos_e_deduz_uf_pelo_ddd(tmp_path):
    leads, avisos = ler_csv(_csv(tmp_path, _linha(tel="(62) 98888-7777", cidade="Goiânia")))
    assert avisos == []
    (l,) = leads
    assert (l.externo_id, l.telefone, l.uf, l.municipio, l.score) == ("csv:ChIJexemplo1", "62988887777", "GO", "Goiânia", 80.0)
    assert (l.latitude, l.longitude) == (-15.84, -48.02)
    assert "nenhum encontrado na busca" in l.contexto and "nota 4.5 em 10 avaliações" in l.contexto


def test_ignora_sem_telefone_sem_place_id_e_repetidas(tmp_path):
    sem_pid = _linha(nome="Sem PID").replace("!19sChIJexemplo1", "")
    leads, avisos = ler_csv(_csv(tmp_path, _linha(), _linha(nome="Repetida"), _linha(nome="Sem tel", tel="", pid="ChIJoutro"), sem_pid))
    assert [l.nome for l in leads] == ["Clínica Exemplo"]
    assert len(avisos) == 3


def test_recusa_csv_de_outro_formato(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text('"a";"b"\r\n"1";"2"\r\n', encoding="utf-8")
    with pytest.raises(ImportacaoRecusada):
        ler_csv(str(p))


def test_mapa_de_nichos_ignora_caixa():
    assert mapa_de_nichos(CONFIG) == {"clínica odontológica": "odontologia", "dentista": "odontologia"}


def test_mesclar_contexto_preserva_texto_do_operador():
    primeiro = mesclar_contexto("minha anotação", "A")
    assert mesclar_contexto(primeiro, "B") == "[CSV]\nB\n[/CSV]\n\nminha anotação"


def test_importar_grava_e_reimportar_nao_duplica(db, tmp_path):
    leads, _ = ler_csv(_csv(tmp_path, _linha(site="https://exemplo.com.br", cidade="Brasília", uf="DF")))
    ids = garantir_nichos(db, CONFIG, {"odontologia"})
    por_nome = {"dentista": ids["odontologia"]}

    r1 = importar(db, leads, por_nome)
    db.commit()
    e = db.execute(select(Empresa)).scalar_one()
    e.contexto_manual += "\n\nanotação do operador"
    db.commit()

    leads[0].score = 90.0
    r2 = importar(db, leads, por_nome)
    importar(db, leads, por_nome)  # mesmo score de novo: não versiona
    db.commit()

    assert (r1.novos, r1.atualizados, r2.novos, r2.atualizados) == (1, 0, 0, 1)
    assert db.execute(select(func.count()).select_from(Empresa)).scalar_one() == 1
    assert (e.fonte, e.telefone1, e.uf, db.get(Nicho, e.nicho_id).slug) == ("csv", "61999990000", "DF", "odontologia")
    assert e.contexto_manual.endswith("anotação do operador") and e.contexto_manual.count("[CSV]") == 1
    assert db.execute(select(Validacao.site_url)).scalar_one() == "https://exemplo.com.br"
    assert [s.score for s in db.execute(select(LeadScore).order_by(LeadScore.id)).scalars()] == [80.0, 90.0]
    geo = db.execute(select(EmpresaGeolocalizacao)).scalar_one()
    assert (geo.precisao, geo.status, geo.latitude) == ("estabelecimento", "localizada", -15.84)


def test_relatorio_avisa_quem_nao_vai_para_a_fila(db, tmp_path, capsys):
    from importacao.leads_csv import _relatar_ja_contatados
    from etapa7_whatsapp import servico

    leads, _ = ler_csv(_csv(tmp_path,
                            _linha(nome="Já Abordada", tel="(61) 99999-1111", pid="ChIJa"),
                            _linha(nome="Nova", tel="(61) 99999-2222", pid="ChIJb"),
                            _linha(nome="Nova Filial", tel="(61) 99999-2222", pid="ChIJc")))
    ids = garantir_nichos(db, CONFIG, {"odontologia"})
    importar(db, leads, {"dentista": ids["odontologia"]})
    db.commit()
    abordada = db.execute(select(Empresa).where(Empresa.nome_fantasia == "Já Abordada")).scalar_one()
    servico.autorizar_lead(db, abordada.id, abordada.telefone1, "operador")  # agendada: já não pode receber outra abordagem
    db.commit()

    _relatar_ja_contatados(db, leads)
    saida = capsys.readouterr().out
    assert "2 lead(s) NÃO vão para a fila" in saida
    assert "Já Abordada" in saida and "já está agendado" in saida
    assert "Nova Filial" in saida and "mesmo número de Nova" in saida
