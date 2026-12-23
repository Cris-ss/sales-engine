"""Popula um banco de DEMONSTRAÇÃO com dados 100% inventados, para ver a interface sem WhatsApp, IA nem leads reais.

Uso: DATABASE_URL=postgresql+psycopg2://.../sales_engine_demo python -m scripts.popular_demo
APAGA e recria as tabelas; por isso recusa qualquer banco cujo nome não termine em `_demo`.
"""

from __future__ import annotations

import copy
import random
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import sessionmaker

from api import settings
from api.persistence import prospeccao_models  # noqa: F401  (registra as tabelas)
from api.persistence.geo_models import EmpresaGeolocalizacao
from api.persistence.whatsapp_models import PropostaComercial, WhatsappMensagem
from db.models import Base, Empresa, EstagioFunil, FunilStatus, LeadScore, Nicho, Validacao, get_engine
from etapa7_whatsapp import servico
from etapa7_whatsapp.politica import DEFAULT_CONFIG, politica_ativa, publicar_politica

NICHOS = [("contabilidade", "Escritórios de Contabilidade", "Contábil"), ("imobiliarias", "Imobiliárias", "Imóveis"),
          ("odontologia", "Clínicas odontológicas", "Odonto"), ("estetica", "Clínicas de estética", "Estética")]
CIDADES = [("CURITIBA", "PR", -25.43, -49.27), ("CAMPINAS", "SP", -22.91, -47.06), ("GOIANIA", "GO", -16.69, -49.26),
           ("BELO HORIZONTE", "MG", -19.92, -43.94), ("RECIFE", "PE", -8.05, -34.88), ("FLORIANOPOLIS", "SC", -27.59, -48.55)]
NOMES = ["Aurora", "Horizonte", "Vértice", "Ipê", "Mosaico", "Prisma", "Farol", "Trilha", "Âncora", "Girassol", "Compasso", "Nascente"]
DORES = ["Não aparece com site próprio na busca", "Agendamento só por telefone", "Atendimento manual fora do horário",
         "Site sem versão para celular"]
ESTAGIOS = ["encontrada"] * 5 + ["qualificada"] * 4 + ["contatada"] * 3 + ["respondeu"] * 2 + ["em_negociacao", "proposta", "venda", "perdida"]

CONVERSAS = [
    ([("ia", "Oi, boa tarde! Tudo certo? É da {nome}?"), ("cliente", "Boa tarde! É sim, em que posso ajudar?"),
      ("ia", "Sou da equipe WebExemplo, a gente cria sites institucionais."), ("ia", "Gostaria de ver uma prévia, sem compromisso?"),
      ("cliente", "Pode ser. Quanto custa?"), ("ia", "O site institucional sai por R$ 3.000."),
      ("ia", "Vou preparar a prévia e te mando por aqui. Ficou alguma dúvida?"), ("cliente", "Por enquanto não, aguardo a prévia"), ("ia", "Combinado, te aviso por aqui assim que ficar pronta.")], "proposta", None),
    ([("ia", "Oi, bom dia! Tudo bem? Falo com a {nome}?"), ("cliente", "Bom dia, sim"),
      ("ia", "Sou da equipe WebExemplo. Não encontrei um site de vocês na busca."), ("ia", "Faz sentido eu mostrar uma ideia de como ficaria?"),
      ("cliente", "Prefiro conversar com uma pessoa")], "qualificacao", "humano"),
    ([("ia", "Oi, bom dia! Tudo certo? É da {nome}?"), ("cliente", "Não quero receber mensagens, por favor")], "abordagem", "parar"),
    ([("ia", "Oi, boa tarde! Tudo bem? É da {nome}?")], "abordagem", None),
]


def _conversar(s, empresa: Empresa, falas, estagio: str, desfecho: str | None, inicio: datetime) -> None:
    aut, conversa, _ = servico.autorizar_lead(s, empresa.id, empresa.telefone1, "demo", inicio)
    servico._cancelar_pendentes(s, conversa.conta_id, conversa.id, "demo")
    quando = inicio
    for autor, texto in falas:
        quando += timedelta(minutes=2)
        entrada = autor == "cliente"
        s.add(WhatsappMensagem(conta_id=conversa.conta_id, conversa_id=conversa.id, contato_id=conversa.contato_id,
                               direcao="entrada" if entrada else "saida", autoria=autor, texto=texto.format(nome=empresa.nome_fantasia),
                               provider_from_me=not entrada, estado_transporte="entregue" if entrada else "lida",
                               ts_provedor=quando, recebida_em=quando))
        if entrada:
            conversa.ultima_recebida_em = quando
        else:
            conversa.ultima_enviada_em = quando
    conversa.estagio, conversa.controle = estagio, "automatizada"
    s.flush()
    if estagio == "proposta":
        s.add(PropostaComercial(conversa_id=conversa.id, politica_versao=politica_ativa(s).versao, pacote="site", itens=[],
                                setup_centavos=DEFAULT_CONFIG["pacotes"]["site"]["setup_centavos"]))
    if desfecho == "humano":
        conversa.controle, conversa.motivo_escalada = "humano", "o cliente pediu para falar com uma pessoa"
    elif desfecho == "parar":
        servico.suprimir(s, conversa.conta_id, conversa.contato_id, "descadastro", "pedido_do_cliente")


def main() -> None:
    url = settings.database_url()
    if not settings.nome_do_banco(url).endswith("_demo"):
        raise SystemExit("RECUSADO: o nome do banco deve terminar em _demo.")
    eng = get_engine(url)
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    sorteio = random.Random(7)
    agora = datetime.now(timezone.utc)
    tarde = (agora - timedelta(days=1)).replace(hour=16, minute=5, second=0, microsecond=0)  # ontem, 13h05 em Brasília
    with sessionmaker(bind=eng, future=True)() as s:
        nichos = [Nicho(slug=slug, nome=nome) for slug, nome, _ in NICHOS]
        s.add_all(nichos)
        s.flush()
        empresas = []
        for i in range(48):
            n = i % len(NICHOS)
            cidade, uf, lat, lng = CIDADES[sorteio.randrange(len(CIDADES))]
            nome = f"{NOMES[i // 4]} {NICHOS[n][2]} (exemplo)"
            e = Empresa(nicho_id=nichos[n].id, fonte="csv", fonte_externo_id=f"demo:{i}", razao_social=f"{nome} LTDA", nome_fantasia=nome,
                        municipio=cidade, uf=uf, telefone1=f"1190000{i:04d}", criado_em=agora - timedelta(days=48 - i))
            s.add(e)
            s.flush()
            tem_site = sorteio.random() < 0.3
            s.add(Validacao(empresa_id=e.id, site_url=f"https://demo-{i}.example" if tem_site else None, site_ativo=tem_site,
                            tem_pelo_menos_um_canal=True))
            s.add(LeadScore(empresa_id=e.id, score=sorteio.randint(35, 96), modelo_usado="demo", prompt_versao="demo",
                            dores_identificadas=sorteio.choice(DORES), justificativa="Dado inventado para demonstração."))
            s.add(EmpresaGeolocalizacao(empresa_id=e.id, latitude=lat + sorteio.uniform(-.05, .05), longitude=lng + sorteio.uniform(-.05, .05),
                                        fonte="demo", precisao="municipio", status="localizada"))
            estagio = ESTAGIOS[sorteio.randrange(len(ESTAGIOS))]
            if estagio != "encontrada":
                s.add(FunilStatus(empresa_id=e.id, estagio=EstagioFunil(estagio), criado_em=agora - timedelta(days=sorteio.randint(0, 20))))
            empresas.append(e)
        conta = servico.obter_conta(s)
        politica_ativa(s)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg.update(vendas_ativas=True)
        publicar_politica(s, cfg, "demo")
        conta.apelido = "Número de demonstração"
        for k, (falas, estagio, desfecho) in enumerate(CONVERSAS):
            _conversar(s, empresas[k * 5], falas, estagio, desfecho, tarde + timedelta(minutes=55 * k))
        s.commit()
    print("Banco de demonstração pronto.")


if __name__ == "__main__":
    main()
