"""Estilo das prévias: escolhido pelo perfil do cliente (área, posicionamento, cores/estilo pedidos)."""
from __future__ import annotations

from etapa7_whatsapp.estilos_previa import COMUM, ESTILOS, escolher_estilo, ids_do_rodizio

TODOS = {"estilos": True}


def _nome(*args, previa_id=3, cfg=TODOS):
    return escolher_estilo(previa_id, cfg, *args)[0]


def test_sem_catalogo_ligado_usa_o_estilo_unico_antigo():
    assert escolher_estilo(7, {"estilo": "tema escuro"}) == (None, "tema escuro", None)
    assert escolher_estilo(7, {"estilo": "tema escuro", "estilos": False}) == (None, "tema escuro", None)


def test_area_de_atuacao_define_o_estilo():
    assert _nome("Divórcio, guarda e pensão alimentícia") == "Verde profundo e lima"
    assert _nome("Escritório criminal, tribunal do júri") == "Preto e ouro"
    # "jurídica" não é "júri": consultoria jurídica comum não vira estilo de criminal
    assert escolher_estilo(3, TODOS, "Advocacia e consultoria jurídica, tom sóbrio")[2].startswith("sem perfil")
    assert _nome("Assessoria jurídica para empresas, contratos e societário") == "Marinho e cobre"
    assert _nome("Aposentadoria e BPC/LOAS no INSS") in ("Corporativo claro e azul", "Marinho e cobre")


def test_preferencia_dita_pelo_cliente_vence_o_perfil():
    nome, _, motivo = escolher_estilo(3, TODOS, "direito de família", "queria algo azul e moderno")
    assert nome == "Corporativo claro e azul" and "pediu azul" in motivo


def test_mesmas_entradas_mesmo_estilo_e_regras_comuns_juntas():
    a = escolher_estilo(12, TODOS, "família e sucessões", "")
    assert a == escolher_estilo(12, TODOS, "família e sucessões", "")
    assert COMUM in a[1] and a[0].upper() in a[1]


def test_sem_perfil_varia_e_respeita_o_nicho():
    nomes = {_nome("", "", None, previa_id=i) for i in range(len(ESTILOS))}
    assert len(nomes) == len(ESTILOS)  # sem pista nenhuma, prévias seguidas variam
    assert _nome("", "", "Contabilidade") in ("Corporativo claro e azul", "Minimalista em grade", "Marinho e cobre")


def test_lista_da_politica_restringe_e_ignora_id_desconhecido():
    cfg = {"estilos": ["verde_lima", "nao_existe", "editorial_creme"]}
    assert ids_do_rodizio(cfg) == ["verde_lima", "editorial_creme"]
    assert _nome("escritório criminal", cfg=cfg) in ("Verde profundo e lima", "Editorial creme")
