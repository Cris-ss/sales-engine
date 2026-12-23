import { motion } from "framer-motion";
import { MessageSquare, Search } from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { SPRING_SNAPPY } from "../../components/motion";
import {
  useWaAceiteTratado, useWaAutorizarNovo, useWaConfirmarEnvio, useWaDescartarSugestao, useWaRegistrarEnvio, useWaConectar, useWaControle, useWaConversa, useWaConversas, useWaDemandaRevisada, useWaDemandas, useWaDesconectar, useWaEnviar,
  useWaKillSwitch, useWaPolitica, useWaPublicarPolitica, useWaQr, useWaStatus, useWaAgendarFila, useWaFila, useWaRevogar, useWaAtender, useWaPrevias, useWaPreviasLote, useWaPreviasDesativarTodas, useWaEstilosPrevia, useWaPreviaAprovar, useWaPreviaEnviarAgora, useWaPreviaRefazer, useWaPreviaDescartar, useWaPreviaDesativar, useWaPreviaReativar, useWaPreviaExcluir, useWaBloquear, useWaNumeroNovo, useWaNumeroEditar, useWaVoltarAAbordar,
} from "../../api/whatsapp";
import type { WaNumero } from "../../api/whatsapp";
import { useNichos } from "../../api/hooks";
import { Carregando, ErroBox, useToast } from "../../components/states";
import { formatarDataHora } from "../../lib/format";

const CONTROLES: [string | null, string][] = [
  [null, "Todas"], ["automatizada", "Automatizadas"], ["humano", "Aguardando humano"], ["fora_escopo", "Fora do escopo automatizado"],
  ["pausada", "Pausadas"], ["encerrada", "Encerradas"],
];
const reais = (c: number) => (c / 100).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });

interface Rascunho { texto: string; base: number }
const CHAVE_RASCUNHO = "wa-politica-rascunho";

function lerRascunho(): Rascunho | null {
  try {
    const bruto = sessionStorage.getItem(CHAVE_RASCUNHO);
    return bruto ? (JSON.parse(bruto) as Rascunho) : null;
  } catch { return null; }
}

export function WhatsappPage() {
  const [aba, setAba] = useState<"caixa" | "fila" | "previas" | "conexao" | "politica">("caixa");
  const navigate = useNavigate();
  // O rascunho da política e o erro de salvar ficam AQUI (e não na aba) para não se perderem ao trocar de aba.
  const [rascunho, setRascunhoEstado] = useState<Rascunho | null>(lerRascunho);
  const [erroPolitica, setErroPolitica] = useState<string | null>(null);
  const setRascunho = (r: Rascunho | null) => {
    setRascunhoEstado(r);
    try { if (r) sessionStorage.setItem(CHAVE_RASCUNHO, JSON.stringify(r)); else sessionStorage.removeItem(CHAVE_RASCUNHO); } catch { /* sem armazenamento: só perde no reload */ }
  };
  const status = useWaStatus();
  const kill = useWaKillSwitch();
  const toast = useToast();
  const s = status.data;
  return (
    <section>
      <h2>WhatsApp automatizado</h2>
      {status.error && <ErroBox erro={status.error} onTentar={() => status.refetch()} />}
      {s && (
        <div className={s.automacao_habilitada ? "wa-barra" : "wa-barra wa-pausada"}>
          <span>Conexão: <strong>{s.estado}</strong>{s.numero ? ` (${s.numero})` : ""}{!s.gateway_ativo && " · gateway offline"}</span>
          {s.aceites_pendentes > 0 && (
            <a className="wa-aceites" href="/whatsapp?aceites=1" onClick={(e) => { e.preventDefault(); setAba("caixa"); navigate("/whatsapp?aceites=1"); }}>
              🔔 {s.aceites_pendentes} aceite{s.aceites_pendentes > 1 ? "s" : ""} aguardando você
            </a>
          )}
          <span className={s.modo_envio === "manual" ? "wa-modo" : "wa-modo wa-modo-auto"}>
            Modo: <strong>{s.modo_envio === "manual" ? "COPILOTO (a IA sugere; você envia; nada é enviado pelo sistema)" : "AUTOMÁTICO (o sistema envia)"}</strong>
          </span>
          {s.modo_envio === "manual" && (
            <span title="Lembrete: não bloqueia nada. É só para você controlar o ritmo dos primeiros contatos.">
              Primeiros contatos que você enviou hoje: <strong>{s.primeiros_contatos_hoje}</strong> (lembrete: até {String((s.limites as { novos_contatos_dia?: number }).novos_contatos_dia ?? 10)}/dia)
            </span>
          )}
          <span>Automação: <strong>{s.automacao_habilitada ? "ligada" : "PAUSADA"}</strong>{s.motivo_pausa ? ` (${s.motivo_pausa})` : ""}</span>
          {(s.notificacoes_operador.pendentes > 0 || s.notificacoes_operador.falhas > 0) && (
            <span className="aviso">Avisos de aceite ao operador: {s.notificacoes_operador.pendentes} pendente(s), {s.notificacoes_operador.falhas} com falha</span>
          )}
          <span>Conversa de venda: <strong>{s.vendas_ativas ? "ativa" : "desativada"}</strong></span>
          <span className="wa-kill">
            <button className={s.automacao_habilitada ? "btn btn-perigo" : "btn btn-primario"} disabled={kill.isPending}
              onClick={() => kill.mutate({ pausar: s.automacao_habilitada, motivo: "pausa manual pela interface" }, {
                onSuccess: () => toast("aviso", s.automacao_habilitada ? "Toda a automação foi pausada." : "Automação retomada (mensagens antigas não são liberadas)."),
                onError: (e) => toast("erro", (e as Error).message),
              })}>
              {s.automacao_habilitada ? "Pausar toda a automação WhatsApp" : "Retomar automação"}
            </button>
          </span>
        </div>
      )}
      <div className="abas-locais" role="tablist">
        {([["caixa", "Caixa de entrada"], ["fila", "Fila de abordagem"], ["previas", "Prévias"], ["conexao", "Conexão"], ["politica", "Política comercial e demandas"]] as const).map(([k, r]) => (
          <button key={k} role="tab" aria-selected={aba === k} className={aba === k ? "aba ativa" : "aba"} onClick={() => setAba(k)}>
            {aba === k && <motion.span layoutId="wa-subtab-pill" className="seg-bg" transition={SPRING_SNAPPY} aria-hidden="true" />}
            <span className="seg-txt">{r}{k === "politica" && rascunho ? " ●" : ""}</span>
          </button>
        ))}
      </div>
      {aba === "caixa" && <Caixa />}
      {aba === "fila" && <FilaAbordagem />}
      {aba === "previas" && <Previas />}
      {aba === "conexao" && <Conexao />}
      {aba === "politica" && <Politica rascunho={rascunho} setRascunho={setRascunho} erro={erroPolitica} setErro={setErroPolitica} />}
    </section>
  );
}

function Caixa() {
  const [params, setParams] = useSearchParams();
  const [controle, setControle] = useState<string | null>(null);
  const [problemas, setProblemas] = useState(false);
  const [sugestoes, setSugestoes] = useState(false);
  const [aceites, setAceites] = useState(params.get("aceites") === "1");
  const [busca, setBusca] = useState("");
  useEffect(() => { if (params.get("aceites") === "1") { setAceites(true); setControle(null); setProblemas(false); setSugestoes(false); } }, [params]);
  const lista = useWaConversas(controle, problemas, sugestoes, aceites);
  const variosNumeros = (useWaStatus().data?.numeros.length ?? 1) > 1;
  const selecionada = params.get("conversa") ? Number(params.get("conversa")) : null;

  const termo = busca.trim().toLowerCase();
  const itensFiltrados = (lista.data?.itens ?? []).filter((c) => {
    if (!termo) return true;
    const alvo = `${c.empresa_nome ?? ""} ${c.contato_nome ?? ""} ${c.telefone ?? ""} ${c.ultima_mensagem ?? ""}`.toLowerCase();
    return alvo.includes(termo);
  });

  const resumo = lista.data?.resumo;

  return (
    <div className="wa-caixa">
      <div className="wa-sidebar">
        <div className="wa-top-controls">
          <AutorizarNovo aoCriar={(id) => setParams({ conversa: String(id) })} />
          <label className="wa-busca-wrap">
            <Search size={13} className="input-ico" aria-hidden="true" />
            <input
              type="search"
              className="wa-busca"
              placeholder="Filtrar conversas…"
              aria-label="Filtrar conversas por nome ou telefone"
              value={busca}
              onChange={(e) => setBusca(e.target.value)}
            />
          </label>
        </div>
        <div className="wa-filtros">
          {CONTROLES.map(([k, r]) => {
            const ativo = controle === k && !problemas && !sugestoes && !aceites;
            const qtd = k && resumo ? (resumo[k] ?? 0) : null;
            const alertaHumano = k === "humano" && (qtd ?? 0) > 0;
            return (
              <button key={r} className={`wa-chip-btn ${ativo ? "ativo" : ""} ${alertaHumano ? "alerta-aviso" : ""}`}
                onClick={() => { setControle(k); setProblemas(false); setSugestoes(false); setAceites(false); }}>
                {r}{qtd !== null ? ` (${qtd})` : ""}
              </button>
            );
          })}
          <button className={`wa-chip-btn ${aceites ? "ativo" : ""} ${(resumo?.com_aceite ?? 0) > 0 ? "alerta-erro" : ""}`}
            onClick={() => { setAceites(true); setSugestoes(false); setProblemas(false); setControle(null); }}>
            Aceites aguardando você{resumo ? ` (${resumo.com_aceite ?? 0})` : ""}
          </button>
          <button className={`wa-chip-btn ${sugestoes ? "ativo" : ""} ${(resumo?.com_sugestao ?? 0) > 0 ? "alerta-ok" : ""}`}
            onClick={() => { setSugestoes(true); setAceites(false); setProblemas(false); setControle(null); }}>
            Aguardando meu envio{resumo ? ` (${resumo.com_sugestao ?? 0})` : ""}
          </button>
          <button className={`wa-chip-btn ${problemas ? "ativo" : ""} ${(resumo?.com_problema ?? 0) > 0 ? "alerta-erro" : ""}`}
            onClick={() => { setProblemas(true); setSugestoes(false); setAceites(false); setControle(null); }}>
            Com falha/incerteza{resumo ? ` (${resumo.com_problema ?? 0})` : ""}
          </button>
        </div>
        <div className="wa-lista-scroll">
          {lista.isLoading && <Carregando />}
          {lista.error && <ErroBox erro={lista.error} onTentar={() => lista.refetch()} />}
          {lista.data && itensFiltrados.length === 0 && (
            <p className="muted wa-lista-vazia">{termo ? "Nenhuma conversa corresponde à busca." : "Nenhuma conversa nesta visão."}</p>
          )}
          <ul className="wa-lista">
            {itensFiltrados.map((c) => {
              const dim = c.controle === "fora_escopo" || c.controle === "encerrada";
              const aceitouPrevia = c.previa === "pedida" || c.previa === "enviada";
              return (
                <li key={c.id} className={`${selecionada === c.id ? "ativa" : ""} ${dim ? "wa-dim" : ""} ${aceitouPrevia ? "wa-previa-aceita" : ""}`}>
                  <button onClick={() => setParams({ conversa: String(c.id) })}>
                    <div className="wa-item-topo">
                      <strong className="wa-item-nome">{c.empresa_nome ?? c.contato_nome ?? c.telefone ?? `Contato ${c.id}`}</strong>
                      {variosNumeros && c.numero_apelido && <span className="wa-chip-num">via {c.numero_apelido}</span>}
                    </div>
                    <div className="wa-item-meta">
                      <span className={`wa-status-txt wa-st-${c.controle}`}>
                        {c.controle}{c.controle === "fora_escopo" ? " (sem resposta automática)" : ""}
                      </span>
                      {aceitouPrevia && <span className="tag-previa">{c.previa === "enviada" ? "✓ prévia enviada" : "✓ aceitou prévia"}</span>}
                      {c.aceite_pendente && <span className="tag-aceite">🔔 aceite</span>}
                      {c.sugestao_pendente && <span className="tag-sugestao">✎ resposta sugerida</span>}
                      {c.bloqueios.some((b) => b.nivel === "alerta") && (
                        <span className="tag-parada" title={c.bloqueios.map((b) => b.texto).join(" ")}>⏸ parada</span>
                      )}
                    </div>
                    <div className="wa-item-previa">
                      <span className="wa-item-autor">
                        {c.ultima_autoria === "cliente" ? "Cliente: " : c.ultima_autoria ? (PREFIXO_NAO_SAIU[c.ultima_estado ?? ""] ?? "Nós: ") : ""}
                      </span>
                      {(c.ultima_mensagem ?? "—").slice(0, 95)}
                    </div>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      </div>
      <Conversa id={selecionada} />
    </div>
  );
}

/** Atalho: número descoberto fora do sistema. Cria a empresa (origem "manual") e autoriza o número no mesmo clique. */
function AutorizarNovo({ aoCriar }: { aoCriar: (conversaId: number) => void }) {
  const [aberto, setAberto] = useState(false);
  const { data: nichos } = useNichos();
  const autorizar = useWaAutorizarNovo();
  const modoNovo = useWaStatus().data?.modo_envio ?? "manual";
  const toast = useToast();
  const [telefone, setTelefone] = useState("");
  const [nome, setNome] = useState("");
  const [nichoId, setNichoId] = useState("");
  const [contexto, setContexto] = useState("");
  const [ciente, setCiente] = useState(false);
  if (!aberto) return <button className="btn btn-primario" onClick={() => setAberto(true)}>+ Autorizar novo número</button>;
  return (
    <form className="aviso wa-novo" onSubmit={(e) => {
      e.preventDefault();
      autorizar.mutate({ telefone, nome, nicho_id: Number(nichoId), contexto: contexto.trim() || undefined }, {
        onSuccess: (r) => {
          toast("ok", r.empresa_criada ? "Empresa criada (origem: manual) e número autorizado." : "Número já cadastrado em uma empresa existente: autorizado.");
          setAberto(false); setTelefone(""); setNome(""); setNichoId(""); setContexto(""); setCiente(false); aoCriar(r.conversa_id);
        },
        onError: (er) => toast("erro", (er as Error).message),
      });
    }}>
      <strong>Autorizar novo número</strong>
      <div className="filtros">
        <label className="campo"><span>Telefone (DDI+DDD+número)</span><input required value={telefone} onChange={(e) => setTelefone(e.target.value)} placeholder="5511999998888" inputMode="tel" /></label>
        <label className="campo"><span>Nome da empresa</span><input required minLength={2} value={nome} onChange={(e) => setNome(e.target.value)} /></label>
        <label className="campo"><span>Nicho</span>
          <select required value={nichoId} onChange={(e) => setNichoId(e.target.value)}><option value="">Selecione</option>{(nichos ?? []).map((n) => <option key={n.id} value={n.id}>{n.nome}</option>)}</select>
        </label>
      </div>
      <label className="campo wa-contexto"><span>Contexto adicional (opcional)</span>
        <textarea rows={4} maxLength={4000} value={contexto} onChange={(e) => setContexto(e.target.value)}
          placeholder="Cole aqui o que você já sabe sobre esta empresa (ex.: achados de outra ferramenta). A IA usa como apoio, sem citar literalmente; não vira preço nem catálogo." />
      </label>
      <label><input type="checkbox" checked={ciente} onChange={(e) => setCiente(e.target.checked)} /> {modoNovo === "manual"
          ? "Autorizo este número: a IA vai SUGERIR o primeiro contato e as respostas; você as envia manualmente pelo WhatsApp (o sistema não envia nada)."
          : "Autorizo este número: a IA enviará o primeiro contato e continuará respondendo automaticamente (dentro da política, com horário e limites)."}</label>
      <div>
        <button className="btn btn-primario" disabled={!ciente || autorizar.isPending}>{autorizar.isPending ? "Autorizando…" : "Criar empresa e autorizar"}</button>
        <button type="button" className="btn" onClick={() => setAberto(false)}>Cancelar</button>
      </div>
    </form>
  );
}

function Conversa({ id }: { id: number | null }) {
  const { data: c, error, isLoading } = useWaConversa(id);
  const controle = useWaControle();
  const enviar = useWaEnviar();
  const registrar = useWaRegistrarEnvio();
  const tratado = useWaAceiteTratado();
  const modo = useWaStatus().data?.modo_envio ?? "manual";
  const revogar = useWaRevogar();
  const bloquear = useWaBloquear();
  const toast = useToast();
  const [texto, setTexto] = useState("");
  if (id === null) {
    return (
      <div className="wa-conversa wa-vazio">
        <div className="wa-vazio-ico" aria-hidden="true"><MessageSquare size={22} strokeWidth={1.6} /></div>
        <p className="wa-vazio-titulo">Selecione uma conversa.</p>
        <p className="muted wa-vazio-dica">Escolha um contato à esquerda para ver o histórico, assumir o atendimento ou revisar sugestões da IA.</p>
      </div>
    );
  }
  if (isLoading) return <div className="wa-conversa"><Carregando /></div>;
  if (error || !c) return <div className="wa-conversa"><ErroBox erro={error} /></div>;
  const acao = (a: "assumir" | "pausar" | "retomar-ia") => controle.mutate({ id: c.id, acao: a }, {
    onSuccess: (r) => {
      if (a !== "retomar-ia") return;
      toast(r.tarefa_recriada ? "ok" : "aviso", r.tarefa_recriada === "primeiro_contato" ? "IA retomada: o primeiro contato voltou para a fila."
        : r.tarefa_recriada === "resposta" ? "IA retomada: a resposta ao cliente voltou para a fila."
        : "IA retomada. Não havia tarefa a recriar (já existe uma pendente, ou só falta o cliente responder).");
    },
    onError: (e) => toast("erro", (e as Error).message),
  });
  const semTarefa = c.bloqueios.some((b) => b.codigo.startsWith("sem_tarefa"));
  return (
    <div className="wa-conversa">
      <h3>{c.empresa_nome ?? c.contato_nome ?? c.telefone}</h3>
      <p className="muted">{c.telefone} · controle <strong>{c.controle}</strong> · estágio {c.estagio}{c.suprimido ? " · SUPRIMIDO" : ""}
        {c.numero_apelido ? ` · pelo número ${c.numero_apelido}` : ""}</p>
      {c.aceites.filter((a) => !a.tratado_em).map((a) => (
        <div key={a.id} className="wa-aceite" role="alert">
          <strong>🔔 O cliente aceitou a proposta.</strong> Pagamento e contrato NÃO foram confirmados: entre em contato manualmente para os próximos passos.{" "}
          <button className="btn btn-primario" disabled={tratado.isPending}
            onClick={() => tratado.mutate(a.id, { onSuccess: () => toast("ok", "Aceite marcado como tratado."), onError: (e) => toast("erro", (e as Error).message) })}>Marcar como tratado</button>
        </div>
      ))}
      {c.bloqueios.length > 0 && (
        <div className={c.bloqueios.some((b) => b.nivel === "alerta") ? "wa-bloqueio" : "wa-info"} role={c.bloqueios.some((b) => b.nivel === "alerta") ? "alert" : "status"}>
          <strong>{c.bloqueios.some((b) => b.nivel === "alerta") ? "Parada, aguardando:" : "Situação:"}</strong>
          <ul>{c.bloqueios.map((b) => <li key={b.codigo}>{b.texto}</li>)}</ul>
        </div>
      )}
      {c.motivo_escalada && <p className="aviso">Motivo: {c.motivo_escalada}</p>}
      {c.controle === "fora_escopo" && <p className="aviso">Fora do escopo automatizado: o número não está autorizado. Nenhuma resposta automática é enviada.</p>}
      {c.controle === "fora_escopo" && !c.suprimido && <AtenderComIa conversaId={c.id} nomeSugerido={c.empresa_nome ?? c.contato_nome ?? ""} />}
      {c.proposta && (
        <div className="aviso">
          Proposta ({c.proposta.status}): pacote <strong>{c.proposta.pacote}</strong> — setup {reais(c.proposta.setup_centavos)}
          {c.proposta.mensalidade_centavos ? ` + ${reais(c.proposta.mensalidade_centavos)}/mês` : ""}
          {c.proposta.itens.length ? ` · extras: ${c.proposta.itens.map((i) => i.nome).join(", ")}` : ""}
          {c.proposta.status === "aceita" && <><br /><strong>Aceite registrado.</strong> Pagamento e contrato NÃO são confirmados automaticamente.</>}
        </div>
      )}
      {c.demandas.map((d) => <p key={d.id} className="aviso">Necessidade fora do catálogo: “{d.descricao}”</p>)}
      <div className="wa-botoes">
        <button className="btn" onClick={() => acao("assumir")} disabled={c.controle === "humano"}>Assumir atendimento</button>
        <button className="btn" onClick={() => acao("pausar")} disabled={c.controle === "pausada"}>Pausar IA</button>
        <button className="btn" onClick={() => acao("retomar-ia")} disabled={(c.controle === "automatizada" && !semTarefa) || !c.autorizacao}
          title={c.autorizacao ? "Retoma a IA e recria a tarefa que estiver faltando" : "Sem autorização ativa"}>{semTarefa ? "Retomar IA (recriar tarefa)" : "Retomar IA"}</button>
        <span className="wa-botoes-dir">
          {c.autorizacao && (
            <button className="btn" disabled={revogar.isPending} title="Cancela o que estava pendente e tira este número da automação. O histórico fica."
              onClick={() => window.confirm(`Remover ${c.empresa_nome ?? c.telefone} da automação? Nada mais será enviado para este número (dá para autorizar de novo depois).`)
                && revogar.mutateAsync(c.autorizacao!.id).then(() => toast("aviso", "Número removido da automação."), (e) => toast("erro", (e as Error).message))}>
              Remover da automação
            </button>
          )}
          {!c.suprimido && (
            <button className="btn btn-perigo" disabled={bloquear.isPending} title="Bloqueio permanente: o sistema nunca mais contata este número."
              onClick={() => window.confirm(`Bloquear ${c.empresa_nome ?? c.telefone} para sempre? O sistema nunca mais vai contatar este número.`)
                && bloquear.mutateAsync(c.id).then(() => toast("aviso", "Número bloqueado: nunca mais será contatado."), (e) => toast("erro", (e as Error).message))}>
              Bloquear número
            </button>
          )}
        </span>
      </div>
      {c.sugestoes.map((sg) => <CartaoSugestao key={sg.id} sugestao={sg} telefone={c.telefone} />)}
      <div className="wa-msgs">
        {c.mensagens.filter((m) => m.estado !== "sugerida").map((m) => (
          <div key={m.id} className={`wa-msg wa-${m.autoria}`}>
            <span className="muted">{m.autoria === "cliente" ? "Cliente" : m.autoria === "ia" ? "IA" : "Operador"} · {formatarDataHora(m.em)}
              {m.direcao === "saida" ? ` · ${ROTULO_ESTADO[m.estado] ?? m.estado}` : ""}{m.origem !== "tempo_real" && m.origem !== "sistema" ? ` · ${m.origem}` : ""}</span>
            <div>{m.tipo === "audio" && m.texto ? <><span className="tag-sugestao">🎤 áudio transcrito</span> {m.texto}</> : m.texto ?? `[${m.tipo}]`}</div>
          </div>
        ))}
      </div>
      {modo === "manual" ? (
        <form onSubmit={(e) => { e.preventDefault(); if (!texto.trim()) return;
          registrar.mutate({ id: c.id, texto }, { onSuccess: () => { setTexto(""); toast("ok", "Registrado no histórico (nada foi enviado pelo sistema)."); }, onError: (er) => toast("erro", (er as Error).message) }); }}>
          <textarea value={texto} onChange={(e) => setTexto(e.target.value)} rows={2}
            placeholder="Escreveu e enviou algo por conta própria pelo WhatsApp? Cole aqui para registrar no histórico. O sistema NÃO envia nada." />
          <button className="btn" disabled={!texto.trim() || registrar.isPending}>Registrar mensagem enviada</button>
        </form>
      ) : (
      <form onSubmit={(e) => { e.preventDefault(); if (!texto.trim()) return;
        enviar.mutate({ id: c.id, texto }, { onSuccess: () => setTexto(""), onError: (er) => toast("erro", (er as Error).message) }); }}>
        <textarea value={texto} onChange={(e) => setTexto(e.target.value)} placeholder="Enviar mensagem manual (assume o atendimento)" rows={2} disabled={!c.autorizacao || c.suprimido} />
        <button className="btn btn-primario" disabled={!texto.trim() || enviar.isPending || !c.autorizacao || c.suprimido}>Enviar</button>
        {!c.autorizacao && <span className="muted"> Autorize o número no lead para enviar.</span>}
      </form>
      )}
    </div>
  );
}

const ROTULO_ESTADO: Record<string, string> = {
  enviada_manual: "enviada por você", obsoleta: "sugestão desatualizada", descartada: "sugestão descartada",
  aguardando_envio: "aguardando envio", cancelado: "cancelada (não saiu)", falhou: "falhou (não saiu)",
};
// Na lista, mensagem nossa que ainda não saiu (ou nunca vai sair) não pode parecer enviada.
const PREFIXO_NAO_SAIU: Record<string, string> = {
  aguardando_envio: "Na fila: ", cancelado: "Cancelada (não saiu): ", falhou: "Falhou (não saiu): ", sugerida: "Sugestão: ",
};

/** Modo copiloto: a IA SUGERE; o operador envia pelo WhatsApp e confirma aqui. Nada é enviado pelo sistema. */
function CartaoSugestao({ sugestao, telefone }: { sugestao: { id: number; texto: string; primeiro_contato: boolean; parte?: number | null; total?: number | null }; telefone: string | null }) {
  const confirmar = useWaConfirmarEnvio();
  const descartar = useWaDescartarSugestao();
  const toast = useToast();
  const [editando, setEditando] = useState(false);
  const [versao, setVersao] = useState(sugestao.texto);
  const digitos = (telefone ?? "").replace(/\D/g, "");
  const falha = (e: unknown) => toast("erro", (e as Error).message);
  const copiar = async () => {
    try { await navigator.clipboard.writeText(editando ? versao : sugestao.texto); toast("ok", "Texto copiado."); }
    catch { toast("aviso", "Não consegui copiar automaticamente: selecione o texto e copie."); }
  };
  return (
    <div className="wa-sugestao" role="group" aria-label="Resposta sugerida">
      <strong>Resposta sugerida — aguardando envio manual</strong>{sugestao.primeiro_contato && <span className="tag-origem"> primeiro contato</span>}
      {sugestao.total && sugestao.total > 1 && <span className="tag-sugestao"> balão {sugestao.parte} de {sugestao.total} — envie em mensagens separadas, nesta ordem</span>}
      {editando
        ? <textarea className="wa-sugestao-edit" rows={5} value={versao} onChange={(e) => setVersao(e.target.value)} aria-label="Texto que você enviou" />
        : <pre className="wa-sugestao-texto">{sugestao.texto}</pre>}
      <div className="wa-botoes">
        <button className="btn" onClick={copiar}>Copiar</button>
        {digitos && (
          <a className="btn" href={`https://wa.me/${digitos}?text=${encodeURIComponent(editando ? versao : sugestao.texto)}`} target="_blank" rel="noopener noreferrer">Abrir no WhatsApp</a>
        )}
        {!editando ? (
          <>
            <button className="btn btn-primario" disabled={confirmar.isPending}
              onClick={() => confirmar.mutate({ id: sugestao.id }, { onSuccess: () => toast("ok", "Registrado como enviado (texto exato)."), onError: falha })}>Enviei (texto exato)</button>
            <button className="btn" onClick={() => { setVersao(sugestao.texto); setEditando(true); }}>Enviei outra versão</button>
          </>
        ) : (
          <>
            <button className="btn btn-primario" disabled={confirmar.isPending || !versao.trim()}
              onClick={() => confirmar.mutate({ id: sugestao.id, texto: versao }, { onSuccess: () => toast("ok", "Registrado o que você realmente enviou."), onError: falha })}>Confirmar a versão que enviei</button>
            <button className="btn" onClick={() => setEditando(false)}>Voltar</button>
          </>
        )}
        <button className="btn btn-perigo" disabled={descartar.isPending}
          onClick={() => descartar.mutate(sugestao.id, { onSuccess: () => toast("aviso", "Sugestão descartada."), onError: falha })}>Descartar</button>
      </div>
      <p className="muted">A IA só considera que isto foi dito depois que você confirmar “Enviei”. Se o cliente escrever antes, a sugestão fica desatualizada e uma nova é gerada.</p>
    </div>
  );
}

function Conexao() {
  const s = useWaStatus().data;
  const novo = useWaNumeroNovo();
  const toast = useToast();
  const [apelido, setApelido] = useState("");
  if (!s) return <Carregando />;
  return (
    <div className="wa-conexao">
      <p className="muted">Fila: {s.fila.jobs_pendentes} tarefas · {s.fila.outbox_pendente} mensagens aguardando envio · {s.fila.eventos_nao_processados} eventos por processar.</p>
      <p className="wa-info">
        Cada número conecta pelo próprio QR e conversa sozinho, sem o celular ou emulador aberto. A fila reparte os leads entre os números
        marcados para abordagem, cada um no seu limite por dia; o lead fica sempre no número que o abordou. Pausar a automação pausa todos.
        Quem pede para parar é bloqueado em todos os números.
      </p>
      {s.numeros.map((n, k) => <NumeroCard key={n.id} n={n} principal={k === 0} />)}
      <form className="wa-numero-novo" onSubmit={(e) => {
        e.preventDefault();
        if (!apelido.trim()) return;
        novo.mutateAsync(apelido.trim()).then(
          () => { toast("ok", "Número cadastrado. Agora clique em Conectar nele e leia o QR com o WhatsApp desse número."); setApelido(""); },
          (er) => toast("erro", (er as Error).message),
        );
      }}>
        <label className="campo"><span>Adicionar número (apelido)</span>
          <input value={apelido} maxLength={60} placeholder="ex.: Chip 2" onChange={(e) => setApelido(e.target.value)} /></label>
        <button className="btn" type="submit" disabled={!apelido.trim() || novo.isPending}>Adicionar número</button>
      </form>
      <h3>Limites da política (v{s.politica_versao}) — valem para cada número, salvo o limite por dia próprio</h3>
      <pre className="wa-json">{JSON.stringify(s.limites, null, 2)}</pre>
    </div>
  );
}

const ESTADO_NUMERO: Record<string, string> = {
  conectado: "conectado", desconectado: "desconectado", aguardando_qr: "aguardando leitura do QR", conectando: "conectando",
  requer_pareamento: "precisa parear de novo",
};

/** Um dos seus números: conexão (QR), uso nas abordagens e limite por dia. */
function NumeroCard({ n, principal }: { n: WaNumero; principal: boolean }) {
  const conectar = useWaConectar();
  const desconectar = useWaDesconectar();
  const editar = useWaNumeroEditar();
  const voltar = useWaVoltarAAbordar();
  const qr = useWaQr(n.id, n.qr_disponivel);
  const toast = useToast();
  const [ciente, setCiente] = useState(false);
  const [limite, setLimite] = useState(n.limite_proprio ? String(n.limite_proprio) : "");
  const erro = (e: unknown) => toast("erro", (e as Error).message);
  return (
    <div className="wa-numero" role="group" aria-label={`Número ${n.apelido}`}>
      <div className="wa-numero-topo">
        <strong>{n.apelido}</strong>{principal && <span className="tag-sugestao">principal · avisos para você saem daqui</span>}
        <span className="muted"> {n.numero ? `+${n.numero.replace(/^\+/, "")}` : "sem número ainda"} · {ESTADO_NUMERO[n.estado] ?? n.estado}
          {!n.gateway_ativo && " · gateway parado"}</span>
      </div>
      <p className="muted">Hoje: {n.primeiros_contatos_hoje} de {n.novos_contatos_dia} abordagens{n.limite_proprio ? " (limite próprio)" : " (limite da política)"}.</p>
      {n.modo_seguro.parado ? (
        <div className="wa-bloqueio" role="alert">
          <strong>Modo seguro: abordagens paradas.</strong> O WhatsApp pediu para este número desacelerar. As respostas a clientes continuam.
          Espere pelo menos um dia antes de liberar.{" "}
          <button className="btn btn-pequeno" disabled={voltar.isPending}
            onClick={() => voltar.mutateAsync(n.id).then(() => toast("ok", "Abordagens liberadas. A fila foi remontada."), erro)}>Voltar a abordar</button>
        </div>
      ) : n.modo_seguro.avisos > 0 ? (
        <p className="aviso">Modo seguro: o WhatsApp pediu calma ({n.modo_seguro.avisos} de 3 avisos). No 3º seguido, as abordagens param.</p>
      ) : <p className="muted">Modo seguro ligado: para de abordar se o WhatsApp pedir calma 3 vezes seguidas.</p>}
      {n.qr_disponivel && qr.data && (
        <div className="wa-qr"><QRCodeSVG value={qr.data.qr} size={220} />
          <p className="muted">No WhatsApp DESTE número: Aparelhos conectados → Conectar um aparelho. O QR expira sozinho e não é guardado em log.</p></div>
      )}
      <div className="filtros">
        <label className="auto"><input type="checkbox" checked={n.usar_para_abordagem}
          onChange={(e) => editar.mutateAsync({ id: n.id, usar_para_abordagem: e.target.checked }).catch(erro)} /> Usar para abordagens</label>
        <label className="campo"><span>Limite por dia próprio</span>
          <input type="number" min={1} max={50} value={limite} placeholder={`política: ${n.novos_contatos_dia}`} style={{ width: 110 }}
            onChange={(e) => setLimite(e.target.value)} /></label>
        <button className="btn btn-pequeno" disabled={editar.isPending} onClick={() => (limite
          ? editar.mutateAsync({ id: n.id, novos_contatos_dia: Number(limite) })
          : editar.mutateAsync({ id: n.id, limpar_limite: true })).then(() => toast("ok", "Limite salvo."), erro)}>Salvar limite</button>
      </div>
      {n.estado !== "conectado" && (
        <div className="wa-botoes">
          <label className="auto"><input type="checkbox" checked={ciente} onChange={(e) => setCiente(e.target.checked)} />
            Conectar pareia este número de WhatsApp real ao sistema.</label>
          <button className="btn btn-primario" disabled={!ciente || conectar.isPending || !n.gateway_ativo}
            onClick={() => conectar.mutateAsync(n.id).then(() => toast("ok", "Pedido enviado: o QR aparece aqui em alguns segundos."), erro)}>
            {n.estado === "requer_pareamento" ? "Parear novamente" : "Conectar / gerar QR"}
          </button>
        </div>
      )}
      {n.estado === "conectado" && (
        <button className="btn" disabled={desconectar.isPending} onClick={() => desconectar.mutateAsync(n.id).catch(erro)}>Desconectar (mantém o pareamento)</button>
      )}
    </div>
  );
}

function Politica({ rascunho, setRascunho, erro, setErro }: {
  rascunho: Rascunho | null; setRascunho: (r: Rascunho | null) => void; erro: string | null; setErro: (e: string | null) => void;
}) {
  const pol = useWaPolitica();
  const publicar = useWaPublicarPolitica();
  const demandas = useWaDemandas();
  const revisada = useWaDemandaRevisada();
  const toast = useToast();
  const [confirmar, setConfirmar] = useState(false);
  const [publicada, setPublicada] = useState<number | null>(null);
  const [confirmarAuto, setConfirmarAuto] = useState(false);  // hooks sempre ANTES dos returns condicionais
  if (pol.isLoading) return <Carregando />;
  if (pol.error || !pol.data) return <ErroBox erro={pol.error} />;
  const ativa = pol.data.ativa;
  const texto = rascunho?.texto ?? null;
  const setTexto = (t: string) => { setPublicada(null); setRascunho({ texto: t, base: rascunho?.base ?? ativa.versao }); };
  const editado = texto ?? JSON.stringify(ativa.config, null, 2);
  let invalido: string | null = null;
  let novo: any = null;
  try { novo = JSON.parse(editado); } catch (e) { invalido = (e as Error).message; }
  const ligando = novo && novo.vendas_ativas && !ativa.config.vendas_ativas;
  const voltandoAutomatico = Boolean(novo) && novo.modo_envio === "automatico" && ativa.config.modo_envio !== "automatico";
  return (
    <div className="wa-politica">
      <p>Política ativa: <strong>versão {ativa.versao}</strong> (criada por {ativa.criado_por} em {formatarDataHora(ativa.criado_em)}). Salvar cria uma <strong>nova versão</strong>; as anteriores ficam guardadas.</p>
      <p className="aviso">
        <strong>vendas_ativas</strong> está {ativa.config.vendas_ativas ? "true" : "false"}. Com <code>false</code> a IA <strong>não conduz conversa de venda</strong>: toda conversa autorizada
        vai direto para atendimento humano. Só ative depois de revisar os valores e fazer um teste supervisionado.
      </p>
      {publicada !== null && <p className="wa-ok" role="status">Nova versão publicada: <strong>versão {publicada}</strong> (agora ativa).</p>}
      {rascunho && (
        <p className="aviso">
          Você tem <strong>alterações não salvas</strong> (o rascunho fica guardado ao trocar de aba). Nada muda até clicar em “Salvar como nova versão”.
          {rascunho.base !== ativa.versao && <> Atenção: este rascunho foi começado sobre a versão {rascunho.base}, e a ativa agora é a {ativa.versao}.</>}{" "}
          <button className="btn btn-pequeno" onClick={() => { setRascunho(null); setConfirmar(false); }}>Descartar rascunho</button>
        </p>
      )}
      {erro && (
        <div className="wa-bloqueio" role="alert">
          <strong>Não foi possível salvar:</strong> {erro}
          <button className="btn btn-pequeno" onClick={() => setErro(null)} aria-label="Fechar aviso de erro">Fechar</button>
        </div>
      )}
      <textarea className="wa-json-edit" rows={28} value={editado} onChange={(e) => setTexto(e.target.value)} spellCheck={false} />
      {invalido && <p className="aviso">JSON inválido: {invalido}</p>}
      {voltandoAutomatico && (
        <label className="wa-bloqueio"><input type="checkbox" checked={confirmarAuto} onChange={(e) => setConfirmarAuto(e.target.checked)} /> Confirmo: <strong>ativar o envio AUTOMÁTICO</strong> faz o gateway
          enviar mensagens pelo Baileys.</label>
      )}
      {ligando && <label className="aviso"><input type="checkbox" checked={confirmar} onChange={(e) => setConfirmar(e.target.checked)} /> Confirmo que revisei os valores e fiz o teste supervisionado: <strong>ativar a conversa de venda automática</strong>.</label>}
      <button className="btn btn-primario" disabled={Boolean(invalido) || publicar.isPending || texto === null || (ligando && !confirmar) || (voltandoAutomatico && !confirmarAuto)}
        onClick={() => publicar.mutate({ config: novo, confirmar, confirmarEnvioAutomatico: confirmarAuto }, {
          onSuccess: (r) => {
            setRascunho(null); setConfirmar(false); setConfirmarAuto(false); setErro(null);
            setPublicada((r as { versao: number }).versao);
            toast("ok", "Nova versão da política publicada.");
          },
          onError: (e) => setErro((e as Error).message), // fica visível até fechar ou salvar com sucesso
        })}>Salvar como nova versão</button>
      <h3>Necessidades fora do catálogo (para você decidir novos serviços)</h3>
      {demandas.data?.length === 0 && <p className="muted">Nenhuma até agora.</p>}
      <ul>
        {demandas.data?.map((d) => (
          <li key={d.id}>{d.descricao} <span className="muted">· conversa {d.conversa_id} · {formatarDataHora(d.criado_em)}</span>
            {!d.revisada && <button className="btn btn-pequeno" onClick={() => revisada.mutate(d.id)}>Marcar como revisada</button>}</li>
        ))}
      </ul>
    </div>
  );
}

const DIAS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"];
const ERROS_FILA: Record<string, string> = {
  sem_celular_apto: "sem celular válido para WhatsApp", ja_autorizado: "já estava autorizado", contato_suprimido: "pediu para não ser contatado",
  numero_ja_contatado: "número já teve contato antes", numero_repetido: "mesmo número de outro lead",
};
const MOTIVOS_OCULTO: Record<string, string> = {
  suprimido: "pediu para não ser contatado", ja_conversou: "já conversou com você no WhatsApp", ja_contatado: "já recebeu abordagem",
  agendado: "já está agendado em outro lead", numero_repetido: "mesmo número de outro lead da lista",
};

/** Escolher leads (por padrão, os do CSV) e agendar o primeiro contato no ritmo da política. */
function FilaAbordagem() {
  const [fonte, setFonte] = useState("csv");
  const fila = useWaFila(fonte);
  const agendar = useWaAgendarFila();
  const revogar = useWaRevogar();
  const toast = useToast();
  const [nicho, setNicho] = useState("");
  const [marcados, setMarcados] = useState<Set<number>>(new Set());
  const [ciente, setCiente] = useState(false);
  if (fila.isLoading || !fila.data) return fila.error ? <ErroBox erro={fila.error} /> : <Carregando />;
  const { candidatos: todos, agendados, ritmo } = fila.data;
  const ocultos = fila.data.ocultos ?? [];
  // Nichos presentes nesta origem, com quantos leads cada um tem (o mais numeroso primeiro).
  const nichos = Object.entries(todos.reduce<Record<string, number>>((acc, c) => ({ ...acc, [c.nicho]: (acc[c.nicho] ?? 0) + 1 }), {}))
    .sort((a, b) => b[1] - a[1]);
  const candidatos = nicho ? todos.filter((c) => c.nicho === nicho) : todos;
  const alternar = (id: number) => setMarcados((m) => { const n = new Set(m); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const primeiros = (n: number) => setMarcados(new Set(candidatos.slice(0, n).map((c) => c.empresa_id)));
  const ordem = candidatos.filter((c) => marcados.has(c.empresa_id)).map((c) => c.empresa_id); // na ordem da lista (maior score primeiro)
  const maxMarcaveis = Math.min(candidatos.length, fila.data.max_por_vez);
  const todosMarcados = maxMarcaveis > 0 && ordem.length >= maxMarcaveis;
  const executar = () => agendar.mutate(ordem, {
    onSuccess: (r) => {
      const ok = r.resultados.filter((x) => x.quando).length;
      const falhas = r.resultados.filter((x) => x.erro);
      toast(falhas.length ? "aviso" : "ok", `${ok} abordagem(ns) agendada(s).` + (falhas.length ? ` ${falhas.length} não: ${falhas.map((f) => ERROS_FILA[f.erro!] ?? f.erro).join(", ")}.` : ""));
      setMarcados(new Set()); setCiente(false);
    },
    onError: (e) => toast("erro", (e as Error).message),
  });
  return (
    <div className="wa-fila">
      <p className="wa-info">
        Ritmo da política: até <strong>{ritmo.novos_contatos_dia} primeiros contatos por dia</strong>, das {ritmo.hora_inicio} às {ritmo.hora_fim}
        ({ritmo.dias_semana.map((d) => DIAS[d]).join(", ")}), com pelo menos {Math.round(ritmo.intervalo_primeiros_contatos_seg / 60)} min entre um e
        outro (mais um acréscimo aleatório). O que passar do limite do dia vai para o próximo dia útil.
      </p>

      <h3>Agendados ({agendados.length})</h3>
      {agendados.length === 0 ? <p className="muted">Nenhuma abordagem agendada.</p> : (
        <div className="tabela-wrap"><table className="tabela"><thead><tr><th>Quando</th><th>Lead</th><th>Número</th><th /></tr></thead><tbody>
          {agendados.map((a) => (
            <tr key={a.conversa_id}><td>{formatarDataHora(a.quando)}</td><td>{a.nome}</td><td>{a.numero}</td>
              <td><button className="btn btn-pequeno" disabled={revogar.isPending}
                onClick={() => revogar.mutate(a.autorizacao_id, { onSuccess: () => toast("aviso", `Abordagem de ${a.nome} cancelada.`), onError: (e) => toast("erro", (e as Error).message) })}>Cancelar</button></td></tr>
          ))}
        </tbody></table></div>
      )}

      <h3>Leads ainda não abordados ({candidatos.length})</h3>
      <div className="filtros">
        <label className="campo"><span>Origem</span>
          <select value={fonte} onChange={(e) => { setFonte(e.target.value); setNicho(""); setMarcados(new Set()); }}>
            <option value="csv">CSV</option><option value="openstreetmap">OpenStreetMap</option><option value="">Todas</option>
          </select></label>
        <label className="campo"><span>Nicho</span>
          <select value={nicho} onChange={(e) => { setNicho(e.target.value); setMarcados(new Set()); }}>
            <option value="">Todos ({todos.length})</option>
            {nichos.map(([nome, qtd]) => <option key={nome} value={nome}>{nome} ({qtd})</option>)}
          </select></label>
        <button className="btn" onClick={() => primeiros(ritmo.novos_contatos_dia)}>Marcar os {ritmo.novos_contatos_dia} melhores</button>
        <button className="btn" disabled={maxMarcaveis === 0} onClick={() => primeiros(maxMarcaveis)}>Marcar todos ({maxMarcaveis})</button>
        <button className="btn" onClick={() => setMarcados(new Set())}>Limpar seleção</button>
      </div>
      {candidatos.length === 0 ? <p className="muted">Nenhum lead com celular esperando abordagem {nicho ? "neste nicho" : "nesta origem"}.</p> : (
        <div className="tabela-wrap"><table className="tabela"><thead><tr>
          <th><input type="checkbox" aria-label="Selecionar todos os leads visíveis" checked={todosMarcados}
            onChange={() => (todosMarcados ? setMarcados(new Set()) : primeiros(maxMarcaveis))} /></th>
          <th>Score</th><th>Lead</th><th>Nicho</th><th>Cidade</th><th>Telefone</th>
        </tr></thead><tbody>
          {candidatos.map((c) => (
            <tr key={c.empresa_id}>
              <td><input type="checkbox" aria-label={`Selecionar ${c.nome}`} checked={marcados.has(c.empresa_id)} onChange={() => alternar(c.empresa_id)} /></td>
              <td>{c.score ?? "—"}</td><td>{c.nome}</td><td>{c.nicho}</td><td>{[c.municipio, c.uf].filter(Boolean).join(" / ") || "—"}</td><td>{c.telefone}</td>
            </tr>
          ))}
        </tbody></table></div>
      )}
      {ocultos.length > 0 && (
        <details className="wa-ocultos">
          <summary>{ocultos.length} lead(s) fora da fila porque o número já teve contato (não serão abordados de novo)</summary>
          <div className="tabela-wrap"><table className="tabela"><thead><tr><th>Lead</th><th>Telefone</th><th>Motivo</th><th>Quando</th></tr></thead><tbody>
            {ocultos.map((o) => (
              <tr key={o.empresa_id}><td>{o.nome}</td><td>{o.telefone}</td>
                <td>{MOTIVOS_OCULTO[o.motivo] ?? o.motivo}{o.mesmo_numero_de ? ` (${o.mesmo_numero_de})` : ""}</td>
                <td>{o.quando ? formatarDataHora(o.quando) : "—"}</td></tr>
            ))}
          </tbody></table></div>
        </details>
      )}
      {ordem.length > 0 && (
        <p className={ordem.length > fila.data.max_por_vez ? "wa-erro" : "muted"}>
          {ordem.length > fila.data.max_por_vez
            ? `No máximo ${fila.data.max_por_vez} leads por vez: desmarque ${ordem.length - fila.data.max_por_vez}.`
            : `No ritmo atual, ${ordem.length} lead(s) levam cerca de ${Math.ceil(ordem.length / ritmo.novos_contatos_dia)} dia(s) útil(eis) para sair.`}
        </p>
      )}
      <div className="wa-confirma wa-botoes">
        <label className="auto"><input type="checkbox" checked={ciente} onChange={(e) => setCiente(e.target.checked)} />
          Autorizo estes {ordem.length} números a receber a abordagem nos horários agendados.</label>
        <button className="btn btn-primario" disabled={!ordem.length || ordem.length > fila.data.max_por_vez || !ciente || agendar.isPending} onClick={executar}>
          Agendar abordagem de {ordem.length} lead(s)
        </button>
      </div>
    </div>
  );
}

/** Quem te chamou por conta própria: você aprova o contato e a IA responde ao que a pessoa já escreveu (modo consultivo). */
function AtenderComIa({ conversaId, nomeSugerido }: { conversaId: number; nomeSugerido: string }) {
  const { data: nichos } = useNichos();
  const atender = useWaAtender();
  const toast = useToast();
  const [nome, setNome] = useState(nomeSugerido);
  const [nichoId, setNichoId] = useState("");
  const [ciente, setCiente] = useState(false);
  return (
    <div className="wa-info" role="group" aria-label="Atender com IA">
      <strong>Esta pessoa te procurou?</strong> Aprove o contato e a IA responde ao que ela já escreveu, em modo consultivo
      (entende a necessidade antes de falar de preço). Nada vai para a IA antes deste clique.
      <div className="filtros">
        <label className="campo"><span>Nome do cliente/empresa</span><input value={nome} onChange={(e) => setNome(e.target.value)} /></label>
        <label className="campo"><span>Nicho</span>
          <select value={nichoId} onChange={(e) => setNichoId(e.target.value)}>
            <option value="">Selecione</option>{(nichos ?? []).map((n) => <option key={n.id} value={n.id}>{n.nome}</option>)}
          </select></label>
        <label className="auto"><input type="checkbox" checked={ciente} onChange={(e) => setCiente(e.target.checked)} /> A IA passa a atender este número.</label>
        <button className="btn btn-primario" disabled={!ciente || !nichoId || nome.trim().length < 2 || atender.isPending}
          onClick={() => atender.mutateAsync({ id: conversaId, nome: nome.trim(), nicho_id: Number(nichoId) }).then(
            // mutateAsync: o painel some assim que a conversa recarrega, e o callback do mutate() não dispararia mais.
            () => toast("ok", "Contato aprovado: a IA vai responder ao que a pessoa escreveu."),
            (e) => toast("erro", (e as Error).message),
          )}>Atender com IA</button>
      </div>
    </div>
  );
}

const ROTULO_PREVIA: Record<string, string> = {
  pendente: "na fila para gerar", gerando: "gerando (alguns minutos)…", pronta: "PRONTA: aguardando sua aprovação",
  aprovada: "aprovada e publicada", enviada: "enviada ao cliente", descartada: "descartada", erro: "falhou",
};

/** Prévias de site: o Claude Code gera; você vê, aprova (publica) ou pede ajuste. Nada vai ao cliente sem aprovação. */
// Tamanhos de tela reais: a prévia é mostrada como o cliente vai ver (computador 1440×900 ou celular 390×844),
// reduzida para caber no painel. Antes o quadro tinha 560px de altura e "prendia" a rodinha do mouse: ao descer o
// painel, quem rolava era a prévia, que aparecia cortada no meio do título.
const TELAS = { computador: { w: 1440, h: 900 }, celular: { w: 390, h: 844 } } as const;

function QuadroPrevia({ id, nome }: { id: number; nome: string }) {
  const [tela, setTela] = useState<keyof typeof TELAS>("computador");
  const [interagir, setInteragir] = useState(false);
  const [largura, setLargura] = useState(0);
  const caixa = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = caixa.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setLargura(e.contentRect.width));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const { w, h } = TELAS[tela];
  const escala = largura ? Math.min(1, largura / w, tela === "celular" ? 640 / h : 1) : 0;
  const url = `/api/v1/whatsapp/previas/${id}/html`;
  return (
    <div>
      <div className="wa-botoes" style={{ marginBottom: 8 }}>
        <button className={`btn btn-pequeno${tela === "computador" ? " btn-primario" : ""}`} onClick={() => setTela("computador")}>Computador</button>
        <button className={`btn btn-pequeno${tela === "celular" ? " btn-primario" : ""}`} onClick={() => setTela("celular")}>Celular</button>
        <button className="btn btn-pequeno" onClick={() => setInteragir((v) => !v)}
          title="Desligado: a rodinha do mouse rola o painel. Ligado: rola e clica dentro da prévia.">
          {interagir ? "Parar de navegar na prévia" : "Navegar na prévia"}
        </button>
        <a className="btn btn-pequeno" href={url} target="_blank" rel="noopener noreferrer">Abrir em tela cheia ↗</a>
      </div>
      <div ref={caixa} style={{ width: "100%" }}>
        {escala > 0 && (
          <div style={{ width: w * escala, height: h * escala, margin: tela === "celular" ? "0 auto" : undefined, overflow: "hidden",
                        border: "1px solid var(--borda)", borderRadius: 12, background: "#0b0b0b" }}>
            {/* allow-scripts sem allow-same-origin: roda como o site publicado (fotos, feixes, animações), isolada do painel */}
            <iframe key={tela} title={`Prévia de ${nome}`} src={url} sandbox="allow-scripts allow-popups"
              style={{ width: w, height: h, border: 0, transform: `scale(${escala})`, transformOrigin: "0 0",
                       pointerEvents: interagir ? "auto" : "none", display: "block" }} />
          </div>
        )}
      </div>
    </div>
  );
}

function Previas() {
  const lista = useWaPrevias();
  const aprovar = useWaPreviaAprovar();
  const enviarAgora = useWaPreviaEnviarAgora();
  const refazer = useWaPreviaRefazer();
  const descartar = useWaPreviaDescartar();
  const desativar = useWaPreviaDesativar();
  const reativar = useWaPreviaReativar();
  const excluir = useWaPreviaExcluir();
  const lote = useWaPreviasLote();
  const todas = useWaPreviasDesativarTodas();
  const ocupado = desativar.isPending || reativar.isPending || excluir.isPending || lote.isPending || todas.isPending;
  const toast = useToast();
  const [selecionadas, setSelecionadas] = useState<Set<number>>(new Set());
  const [ajuste, setAjuste] = useState<Record<number, string>>({});
  const [estiloEscolhido, setEstiloEscolhido] = useState<Record<number, string>>({});
  const estilos = useWaEstilosPrevia();
  const falha = (e: unknown) => toast("erro", (e as Error).message);
  if (lista.isLoading || !lista.data) return lista.error ? <ErroBox erro={lista.error} /> : <Carregando />;
  if (!lista.data.length) return <p className="muted">Nenhuma prévia ainda. Quando um cliente aceitar a prévia na conversa, ela aparece aqui.</p>;
  const dados = lista.data;
  const noAr = dados.filter((p) => p.no_ar);
  const marcadas = dados.filter((p) => selecionadas.has(p.id));
  const marcar = (id: number, sim: boolean) => setSelecionadas((s) => { const n = new Set(s); if (sim) n.add(id); else n.delete(id); return n; });
  const resumo = (r: { feitas: number[]; ignoradas: { id: number; motivo: string }[] }, feito: string) => {
    toast(r.feitas.length ? "ok" : "aviso", `${r.feitas.length} ${feito}` + (r.ignoradas.length ? ` · ${r.ignoradas.length} ignorada(s): ${r.ignoradas.map((i) => `#${i.id} ${i.motivo}`).join(", ")}` : ""));
    setSelecionadas(new Set());
  };
  const emLote = (acao: "desativar" | "excluir") => {
    const ids = marcadas.map((p) => p.id);
    const texto = acao === "desativar"
      ? `Tirar ${ids.length} prévia(s) do ar? Os links passam a abrir como página não encontrada (dá para reativar cada uma depois).`
      : `Excluir ${ids.length} prévia(s)? As que estiverem no ar saem do ar, uma cópia de cada fica em portfolio/ e elas somem desta lista. As conversas não mudam.`;
    if (window.confirm(texto)) lote.mutate({ ids, acao }, { onSuccess: (r) => resumo(r, acao === "desativar" ? "fora do ar" : "excluída(s)"), onError: falha });
  };
  return (
    <div className="wa-previas">
      <div className="wa-previas-lote" role="toolbar" aria-label="Ações em várias prévias">
        <label className="wa-previas-todas">
          <input type="checkbox" aria-label="Selecionar todas" checked={marcadas.length === dados.length}
            ref={(el) => { if (el) el.indeterminate = marcadas.length > 0 && marcadas.length < dados.length; }}
            onChange={(e) => setSelecionadas(e.target.checked ? new Set(dados.map((p) => p.id)) : new Set())} />
          {marcadas.length ? `${marcadas.length} selecionada(s)` : "Selecionar"}
        </label>
        {marcadas.length > 0 && (
          <>
            <button className="btn" disabled={ocupado || !marcadas.some((p) => p.no_ar)} onClick={() => emLote("desativar")}>
              Desativar selecionadas
            </button>
            <button className="btn btn-perigo" disabled={ocupado} onClick={() => emLote("excluir")}>Excluir selecionadas</button>
            <button className="btn" onClick={() => setSelecionadas(new Set())}>Limpar seleção</button>
          </>
        )}
        <span className="wa-previas-lote-espaco" />
        <button className="btn" disabled={ocupado || noAr.length === 0}
          onClick={() => { if (window.confirm(`Tirar TODAS as ${noAr.length} prévias do ar? Os links passam a abrir como página não encontrada (dá para reativar cada uma depois).`))
            todas.mutate(undefined, { onSuccess: (r) => resumo(r, "fora do ar"), onError: falha }); }}>
          {todas.isPending ? "Tirando do ar…" : `Desativar todas no ar (${noAr.length})`}
        </button>
      </div>
      {dados.map((p) => (
        <div key={p.id} className={`wa-sugestao${selecionadas.has(p.id) ? " wa-previa-marcada" : ""}`} role="group" aria-label={`Prévia ${p.empresa_nome ?? p.id}`}>
          <input type="checkbox" className="wa-previa-check" aria-label={`Selecionar prévia ${p.empresa_nome ?? p.id}`}
            checked={selecionadas.has(p.id)} onChange={(e) => marcar(p.id, e.target.checked)} />{" "}
          <strong>{p.empresa_nome ?? `Conversa ${p.conversa_id}`}</strong> <span className="tag-sugestao">{ROTULO_PREVIA[p.status] ?? p.status}</span>
          {p.url && !p.no_ar && <> <span className="tag-sugestao tag-fora-do-ar">fora do ar</span></>}
          <p className="muted">{p.estilo ? `Estilo: ${p.estilo}${p.estilo_motivo ? ` (${p.estilo_motivo})` : ""} · ` : ""}Pedida em {formatarDataHora(p.criado_em)}{p.enviar_apos && p.status === "aprovada" ? ` · vai para o cliente a partir de ${formatarDataHora(p.enviar_apos)}` : ""}</p>
          {p.referencia_url && <p className="muted">Inspirada em: <a href={p.referencia_url} target="_blank" rel="noopener noreferrer">{p.referencia_nome || p.referencia_url}</a></p>}
          <details><summary>O que a IA sabia do cliente</summary><pre className="wa-sugestao-texto">{p.briefing}</pre></details>
          {p.erro && <p className="wa-bloqueio">{p.erro}</p>}
          {p.url && (p.no_ar
            ? <p>Link: <a href={p.url} target="_blank" rel="noopener noreferrer">{p.url}</a></p>
            : <p className="muted">Link (fora do ar, abre como página não encontrada): <s>{p.url}</s></p>)}
          {p.tem_html && p.status !== "enviada" && <QuadroPrevia id={p.id} nome={p.empresa_nome ?? `${p.id}`} />}
          {(p.status === "pronta" || p.status === "erro") && (
            <div className="wa-botoes">
              {p.status === "pronta" && (
                <>
                  <button className="btn btn-primario" disabled={aprovar.isPending}
                    onClick={() => aprovar.mutate({ id: p.id }, { onSuccess: () => toast("ok", "Prévia aprovada e publicada. O link vai para o cliente no horário marcado."), onError: falha })}>
                    {aprovar.isPending ? "Publicando…" : "Aprovar e publicar"}
                  </button>
                  <button className="btn" disabled={aprovar.isPending}
                    onClick={() => aprovar.mutate({ id: p.id, agora: true }, { onSuccess: () => toast("ok", "Prévia aprovada e publicada. O link vai para o cliente em alguns segundos."), onError: falha })}>
                    Aprovar e enviar já
                  </button>
                </>
              )}
              <input aria-label="O que mudar" placeholder="O que mudar? (ex.: cores mais sóbrias, destacar implantes)" value={ajuste[p.id] ?? ""}
                onChange={(e) => setAjuste({ ...ajuste, [p.id]: e.target.value })} style={{ flex: "1 1 280px" }} />
              <select aria-label="Estilo da prévia" value={estiloEscolhido[p.id] ?? (p.estilo_forcado ?? "auto")}
                onChange={(e) => setEstiloEscolhido({ ...estiloEscolhido, [p.id]: e.target.value })}>
                <option value="auto">Estilo: automático</option>
                <option value="web">Estilo: referência da web (site real)</option>
                {(estilos.data ?? []).map((e) => <option key={e.id} value={e.id}>Estilo: {e.nome}{e.fiel ? " ★ fiel" : ""}</option>)}
              </select>
              {(() => {
                const estiloNovo = estiloEscolhido[p.id];
                const trocaEstilo = estiloNovo !== undefined && estiloNovo !== (p.estilo_forcado ?? "auto");
                const curto = (ajuste[p.id] ?? "").trim().length < 3;
                return (
                  <button className="btn" disabled={(p.status !== "erro" && curto && !trocaEstilo) || refazer.isPending}
                    onClick={() => refazer.mutate({ id: p.id, instrucoes: ajuste[p.id] ?? "", estilo: trocaEstilo ? estiloNovo : undefined },
                      { onSuccess: () => toast("ok", "Pedido enviado: a prévia será refeita."), onError: falha })}>
                    {p.status === "erro" && !(ajuste[p.id] ?? "").trim() && !trocaEstilo ? "Tentar de novo" : "Refazer"}
                  </button>
                );
              })()}
              <button className="btn btn-perigo" disabled={descartar.isPending}
                onClick={() => descartar.mutate(p.id, { onSuccess: () => toast("aviso", "Prévia descartada."), onError: falha })}>Descartar</button>
            </div>
          )}
          {p.status !== "gerando" && p.status !== "pendente" && (
            <div className="wa-botoes wa-previa-gestao">
              {p.status === "aprovada" && p.no_ar && p.enviar_apos && new Date(p.enviar_apos).getTime() > Date.now() && (
                <button className="btn btn-primario" disabled={enviarAgora.isPending}
                  onClick={() => enviarAgora.mutate(p.id, { onSuccess: () => toast("ok", "Pronto: o link vai para o cliente em alguns segundos."), onError: falha })}>
                  {enviarAgora.isPending ? "Liberando…" : "Enviar agora"}
                </button>
              )}
              {p.no_ar && (
                <button className="btn" disabled={ocupado}
                  onClick={() => { if (window.confirm(`Tirar a prévia de ${p.empresa_nome ?? "este cliente"} do ar? O link passa a abrir como página não encontrada (dá para reativar depois).${p.status === "aprovada" ? " Ela também não será enviada ao cliente enquanto estiver fora do ar." : ""}`))
                    desativar.mutate(p.id, { onSuccess: () => toast("aviso", "Prévia fora do ar. Use “Reativar” para voltar com o mesmo link."), onError: falha }); }}>
                  {desativar.isPending ? "Tirando do ar…" : "Desativar (tirar do ar)"}
                </button>
              )}
              {p.fora_do_ar_em && (
                <button className="btn btn-primario" disabled={ocupado}
                  onClick={() => reativar.mutate(p.id, { onSuccess: () => toast("ok", "Prévia no ar de novo, no mesmo link."), onError: falha })}>
                  {reativar.isPending ? "Publicando…" : "Reativar"}
                </button>
              )}
              <button className="btn btn-perigo" disabled={ocupado}
                onClick={() => { if (window.confirm(`Excluir a prévia de ${p.empresa_nome ?? "este cliente"}?${p.no_ar ? " Ela sai do ar (o link para de abrir)." : ""} Uma cópia fica guardada na pasta portfolio/ e ela some desta lista. A conversa com o cliente não muda.`))
                  excluir.mutate(p.id, { onSuccess: () => toast("aviso", "Prévia excluída (cópia guardada em portfolio/)."), onError: falha }); }}>
                {excluir.isPending ? "Excluindo…" : "Excluir"}
              </button>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
