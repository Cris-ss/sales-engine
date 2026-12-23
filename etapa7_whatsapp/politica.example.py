"""Política comercial de DEMONSTRAÇÃO: empresa, catálogo e valores fictícios. Copie para `politica.py` (ignorado pelo git)
e ajuste ao seu negócio.

Política versionada (tabela commercial_policies) e cálculo determinístico de preços.

Nada disto é constante de código: DEFAULT_CONFIG só semeia a versão 1. A partir daí o operador edita
pela interface (cria nova versão) e o código lê SEMPRE a versão ativa. O modelo de linguagem nunca
calcula preço: ele escolhe pacote e itens; o valor sai de `calcular_orcamento`.

Valores em centavos (inteiros).
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from api.persistence.whatsapp_models import PoliticaComercial

DEFAULT_CONFIG: dict = {
    # Identificação: nunca "júnior", nunca finge ser uma pessoa específica.
    "empresa_nome": "WebExemplo",
    "identificacao": "equipe {empresa_nome}",
    # Só liga a conversa de venda depois de o operador aprovar os valores e fazer o teste supervisionado.
    "vendas_ativas": False,
    # "manual" = modo COPILOTO: a IA só SUGERE; nada é enviado pelo sistema (nem manual pela interface, nem aviso ao operador).
    # "automatico" = o gateway envia. Padrão e valor ausente = "manual" (falha do lado seguro).
    "modo_envio": "manual",
    "autorizacao_validade_dias": 90,
    "pacotes": {
        "sdr": {
            "nome": "Agente SDR + CRM",
            "descricao": "1 agente respondendo no WhatsApp, qualificação de lead e CRM/Kanban básico.",
            "setup_centavos": 1_000_000,
            "mensalidade_centavos": 160_000,
            "extra_centavos": 100_000,
            "extras_exemplos": ["canal adicional (Instagram/Telegram)", "fluxo de automação extra (ex.: agendamento automático)"],
            "max_extras_auto": 3,
            "desconto_max_pct": 5,
            "piso_setup_centavos": 950_000,
        },
        "site": {
            "nome": "Site institucional",
            "descricao": "Site institucional estático: início, sobre, serviços e contato (sem formulário funcional, sem blog).",
            "setup_centavos": 300_000,
            "max_itens_auto": 3,
            "desconto_max_pct": 5,
            "piso_setup_centavos": 285_000,
            "extras": {
                # simples: faixa R$ 300–300
                "botao_whatsapp": {"nome": "Botão/widget de WhatsApp", "nivel": "simples", "centavos": 30_000,
                                   "justificativa": "Link/widget com mensagem pré-preenchida; poucas horas, piso da faixa."},
                "mapa_incorporado": {"nome": "Mapa incorporado", "nivel": "simples", "centavos": 30_000,
                                     "justificativa": "Embed de mapa em uma seção; esforço mínimo, piso da faixa."},
                "galeria_fotos": {"nome": "Galeria de fotos", "nivel": "simples", "centavos": 40_000,
                                  "justificativa": "Layout responsivo + otimização de imagens; cresce com a quantidade de fotos."},
                "formulario_contato": {"nome": "Formulário de contato funcional", "nivel": "simples", "centavos": 50_000,
                                       "justificativa": "Exige envio de e-mail, antispam e teste de entrega; o mais trabalhoso dos simples."},
                # médio: faixa R$ 600–600
                "pagina_extra": {"nome": "Página extra além das 4 básicas", "nivel": "medio", "centavos": 60_000,
                                 "justificativa": "Uma página de conteúdo a mais no mesmo padrão; piso da faixa."},
                "multi_idioma": {"nome": "Site em mais de um idioma", "nivel": "medio", "centavos": 90_000,
                                 "justificativa": "Duplica conteúdo e rotas e adiciona seletor de idioma; meio da faixa."},
                "blog_painel": {"nome": "Blog com painel de administração", "nivel": "medio", "centavos": 120_000,
                                "justificativa": "CMS/painel com login, publicação e manutenção; teto da faixa."},
                # avançado: fora da fórmula, sempre escala
                "agendamento_online": {"nome": "Agendamento online", "nivel": "avancado"},
                "loja_catalogo": {"nome": "Loja/catálogo", "nivel": "avancado"},
                "painel_admin_customizado": {"nome": "Painel administrativo customizado", "nivel": "avancado"},
            },
        },
    },
    "limites": {
        "dias_semana": [0, 1, 2, 3, 4],  # segunda=0
        "hora_inicio": "09:00",
        "hora_fim": "18:00",
        "novos_contatos_dia": 10,
        "intervalo_primeiros_contatos_seg": 180,
        "saidas_por_minuto": 6,
        "respostas_por_conversa_hora": 12,
        "espera_agrupamento_seg": 8,
        "espera_agrupamento_max_seg": 20,
        "deepseek_max_chamadas_dia": 500,
        "deepseek_max_tokens_dia": 2_000_000,
    },
}


class EscalarPorPolitica(Exception):
    """A solicitação foge do que a política permite decidir sozinho: vai para o operador."""

    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


@dataclass
class Orcamento:
    pacote: str
    itens: list[dict] = field(default_factory=list)
    setup_centavos: int = 0
    mensalidade_centavos: int = 0
    desconto_bp: int = 0  # pontos-base (5% = 500)
    base_com_desconto_centavos: int = 0

    def valores_permitidos(self) -> set[int]:
        vals = {self.setup_centavos, self.mensalidade_centavos, self.base_com_desconto_centavos}
        vals |= {i["centavos"] for i in self.itens}
        return {v for v in vals if v}


def formatar_reais(centavos: int) -> str:
    reais, cent = divmod(centavos, 100)
    milhar = f"{reais:,}".replace(",", ".")
    return f"R$ {milhar}" + (f",{cent:02d}" if cent else "")


def calcular_orcamento(config: dict, pacote: str, itens: list[str] | None = None, desconto_pct: float = 0.0) -> Orcamento:
    """Preço determinístico. Levanta EscalarPorPolitica em qualquer caso fora da autonomia.

    O desconto incide só sobre o preço-base do setup (não sobre adicionais) e respeita o piso.
    """
    itens = list(itens or [])
    pacotes = config["pacotes"]
    if pacote not in pacotes:
        raise EscalarPorPolitica(f"pacote_inexistente:{pacote}")
    cfg = pacotes[pacote]
    if desconto_pct < 0 or desconto_pct > cfg["desconto_max_pct"]:
        raise EscalarPorPolitica(f"desconto_acima_do_limite:{desconto_pct}")
    base = cfg["setup_centavos"]
    base_desc = max(cfg["piso_setup_centavos"], int(base * (100 - desconto_pct) / 100 + 0.5))
    bp = int(round(desconto_pct * 100))

    if pacote == "sdr":
        if len(itens) > cfg["max_extras_auto"]:
            raise EscalarPorPolitica(f"extras_acima_da_autonomia:{len(itens)}")
        det = [{"codigo": f"extra_{i + 1}", "nome": nome or f"item extra {i + 1}", "centavos": cfg["extra_centavos"]} for i, nome in enumerate(itens)]
        return Orcamento(pacote, det, base_desc + sum(i["centavos"] for i in det), cfg["mensalidade_centavos"], bp, base_desc)

    catalogo = cfg["extras"]
    det = []
    for codigo in itens:
        item = catalogo.get(codigo)
        if item is None:
            raise EscalarPorPolitica(f"item_fora_do_catalogo:{codigo}")
        if item["nivel"] == "avancado":
            raise EscalarPorPolitica(f"item_avancado:{codigo}")
        det.append({"codigo": codigo, "nome": item["nome"], "centavos": item["centavos"]})
    if len(det) > cfg["max_itens_auto"]:
        raise EscalarPorPolitica(f"itens_acima_da_autonomia:{len(det)}")
    return Orcamento(pacote, det, base_desc + sum(i["centavos"] for i in det), 0, bp, base_desc)


def condicoes_do_site(config: dict) -> dict:
    """Condições comerciais opcionais do site (preço no Pix, entrada, parcelas, manutenção, inclusos). Ausentes = não oferecidas."""
    site = config["pacotes"]["site"]
    pagamento = site.get("pagamento") or {}
    return {
        "preco_pix_centavos": site.get("preco_pix_centavos"),
        "manutencao_mensal_centavos": site.get("manutencao_mensal_centavos"),
        "manutencao_inclui": site.get("manutencao_inclui"),
        "inclusos": list(site.get("inclusos") or []),
        "entrada_pct": pagamento.get("entrada_pct"),
        # Sem entrada nem pagamento antecipado: o cliente só paga quando o site está pronto (Pix não sai no aceite).
        "so_na_entrega": bool(pagamento.get("so_na_entrega")),
        "parcelas_cartao": pagamento.get("parcelas_cartao"),
        "prazo_entrega": (site.get("prazo_entrega") or "").strip() or None,
        # Fatos que o operador garante e o bot pode afirmar (ex.: "O domínio é registrado no nome do cliente.").
        "informacoes": [str(i).strip() for i in (site.get("informacoes") or []) if str(i).strip()],
    }


def valores_do_catalogo(config: dict) -> set[int]:
    """Preços de tabela que o texto pode citar (nunca o piso de desconto)."""
    sdr, site = config["pacotes"]["sdr"], config["pacotes"]["site"]
    vals = {sdr["setup_centavos"], sdr["mensalidade_centavos"], sdr["extra_centavos"], site["setup_centavos"]}
    vals |= {i["centavos"] for i in site["extras"].values() if "centavos" in i}
    cond = condicoes_do_site(config)
    vals |= {v for v in (cond["preco_pix_centavos"], cond["manutencao_mensal_centavos"]) if v}
    # Contas que o cliente pede e que saem da própria tabela: valor da parcela ("3x de R$ 664,66") e da entrada/restante.
    derivados = []
    for n in range(2, (cond["parcelas_cartao"] or 1) + 1):
        derivados.append(site["setup_centavos"] / n)
    if cond["entrada_pct"]:
        for base in (site["setup_centavos"], cond["preco_pix_centavos"] or site["setup_centavos"]):
            derivados += [base * cond["entrada_pct"] / 100, base * (100 - cond["entrada_pct"]) / 100]
    for v in derivados:  # aceita centavos exatos, arredondado e só os reais ("R$ 664")
        vals |= {round(v), int(v) // 100 * 100, round(v / 100) * 100}
    # Valores que o próprio operador escreveu nas informações confirmadas (ex.: renovação do domínio "R$ 80 por ano").
    for info in cond["informacoes"]:
        for reais, cent in re.findall(r"R\$\s*(\d{1,3}(?:\.\d{3})*|\d+)(?:,(\d{2}))?", info):
            vals.add(int(reais.replace(".", "")) * 100 + int(cent or 0))
    return vals


def percentuais_permitidos(config: dict) -> set[float]:
    """Percentuais que o texto pode citar além dos descontos: a entrada e o restante (ex.: 50% e 50%)."""
    entrada = condicoes_do_site(config)["entrada_pct"]
    return {float(entrada), float(100 - entrada)} if entrada else set()


def modo_envio(config: dict) -> str:
    """Qualquer valor diferente de "automatico" (inclusive ausente) é tratado como "manual"."""
    return "automatico" if config.get("modo_envio") == "automatico" else "manual"


def politica_ativa(session: Session) -> PoliticaComercial:
    pol = session.execute(select(PoliticaComercial).where(PoliticaComercial.ativa.is_(True))).scalar_one_or_none()
    if pol is None:
        # Duas requisições simultâneas na primeira vez não podem criar a versão 1 duas vezes.
        session.execute(text("SELECT pg_advisory_xact_lock(70001)"))
        pol = session.execute(select(PoliticaComercial).where(PoliticaComercial.ativa.is_(True))).scalar_one_or_none()
        if pol is None:
            pol = PoliticaComercial(versao=1, ativa=True, config=copy.deepcopy(DEFAULT_CONFIG), criado_por="sistema")
            session.add(pol)
            session.flush()
    return pol


def publicar_politica(session: Session, config: dict, criado_por: str) -> PoliticaComercial:
    """Nova versão ativa. Valida a estrutura mínima; a versão anterior é preservada (inativa)."""
    validar_config(config)
    atual = politica_ativa(session)
    atual.ativa = False
    session.flush()
    nova = PoliticaComercial(versao=atual.versao + 1, ativa=True, config=config, criado_por=criado_por)
    session.add(nova)
    session.flush()
    return nova


def validar_config(config: dict) -> None:
    """Falha explícita para configuração incoerente (ex.: piso acima do preço)."""
    try:
        for chave in ("pacotes", "limites"):
            if chave not in config:
                raise ValueError(f"falta '{chave}'")
        for nome, p in config["pacotes"].items():
            if not (0 <= p["desconto_max_pct"] <= 100):
                raise ValueError(f"{nome}: desconto_max_pct inválido")
            if p["piso_setup_centavos"] > p["setup_centavos"] or p["piso_setup_centavos"] <= 0:
                raise ValueError(f"{nome}: piso_setup_centavos incoerente")
        site = config["pacotes"]["site"]
        if site.get("preco_pix_centavos") is not None and not (0 < site["preco_pix_centavos"] <= site["setup_centavos"]):
            raise ValueError("site: preco_pix_centavos deve ser positivo e no máximo o preço cheio")
        if site.get("manutencao_mensal_centavos") is not None and site["manutencao_mensal_centavos"] <= 0:
            raise ValueError("site: manutencao_mensal_centavos deve ser positivo")
        prazo = site.get("prazo_entrega")
        if prazo not in (None, "") and (not isinstance(prazo, str) or not (3 <= len(prazo.strip()) <= 120) or "garant" in prazo.lower()):
            raise ValueError("site: prazo_entrega deve ser um texto curto (3 a 120 caracteres), sem garantia")
        infos = site.get("informacoes")
        if infos is not None and (not isinstance(infos, list) or len(infos) > 20
                                  or any(not isinstance(i, str) or len(i) > 300 for i in infos)):
            raise ValueError("site: informacoes deve ser uma lista de até 20 frases (até 300 caracteres cada)")
        pagamento = site.get("pagamento") or {}
        if pagamento.get("entrada_pct") is not None and not (0 < pagamento["entrada_pct"] < 100):
            raise ValueError("site: pagamento.entrada_pct deve ficar entre 1 e 99")
        if not isinstance(pagamento.get("so_na_entrega", False), bool):
            raise ValueError("site: pagamento.so_na_entrega deve ser true ou false")
        if pagamento.get("so_na_entrega") and pagamento.get("entrada_pct") is not None:
            raise ValueError("site: pagamento.so_na_entrega não combina com entrada_pct (tire a entrada)")
        if pagamento.get("parcelas_cartao") is not None and not (1 <= pagamento["parcelas_cartao"] <= 12):
            raise ValueError("site: pagamento.parcelas_cartao deve ficar entre 1 e 12")
        for cod, item in config["pacotes"]["site"]["extras"].items():
            if item["nivel"] not in ("simples", "medio", "avancado"):
                raise ValueError(f"item {cod}: nível inválido")
            if item["nivel"] != "avancado" and item.get("centavos", 0) <= 0:
                raise ValueError(f"item {cod}: valor ausente")
        if config.get("modo_envio", "manual") not in ("manual", "automatico"):
            raise ValueError("modo_envio deve ser 'manual' ou 'automatico'")
        h = config["limites"]
        if h["hora_inicio"] >= h["hora_fim"]:
            raise ValueError("horário inválido")
        maximo = h.get("intervalo_primeiros_contatos_max_seg")
        if maximo is not None and maximo < h["intervalo_primeiros_contatos_seg"]:
            raise ValueError("intervalo_primeiros_contatos_max_seg deve ser maior ou igual ao mínimo")
    except KeyError as exc:
        raise ValueError(f"configuração incompleta: {exc}") from exc
