import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { get, patch, post, put } from "./client";

export interface WaNumero {
  id: number; apelido: string; numero: string | null; estado: string; gateway_ativo: boolean; qr_disponivel: boolean;
  usar_para_abordagem: boolean; novos_contatos_dia: number; limite_proprio: number | null; primeiros_contatos_hoje: number;
  modo_seguro: { avisos: number; parado: boolean; ate: string | null };
}
export interface WaStatus {
  numeros: WaNumero[];
  id: number; numero: string | null; estado: string; gateway_ativo: boolean; qr_disponivel: boolean;
  automacao_habilitada: boolean; motivo_pausa: string | null; vendas_ativas: boolean; politica_versao: number;
  limites: Record<string, unknown>;
  modo_envio: "manual" | "automatico"; primeiros_contatos_hoje: number; sugestoes_pendentes: number; aceites_pendentes: number;
  notificacoes_operador: { pendentes: number; falhas: number };
  fila: { jobs_pendentes: number; outbox_pendente: number; eventos_nao_processados: number };
}
export interface WaAutorizacao { id: number; telefone: string; status: string; expira_em: string | null; criado_em: string; autorizado_por: string }
export interface WaBloqueio { codigo: string; texto: string; nivel: "alerta" | "info" }
export interface WaLeadTelefone {
  bloqueios: WaBloqueio[];
  origem: string | null;
  telefone: string; original: string | null; autorizacao: WaAutorizacao | null; suprimido: boolean; conversa_id: number | null; controle: string | null;
}
export interface WaLead { empresa_id: number; nome: string; contexto_manual: string | null; pode_adicionar_telefone: boolean; telefones: WaLeadTelefone[]; conta: { estado: string; automacao_habilitada: boolean; modo_envio: "manual" | "automatico" } }
export interface WaConversaResumo {
  sugestao_pendente: boolean;
  aceite_pendente: boolean;
  bloqueios: WaBloqueio[];
  id: number; controle: string; estagio: string; motivo_escalada: string | null; ultima_mensagem: string | null; ultima_autoria: string | null;
  ultima_estado: string | null; ultima_recebida_em: string | null; contato_nome: string | null; telefone: string | null; empresa_id: number | null; empresa_nome: string | null;
  conta_id: number; numero_apelido: string | null;
  /** pedida | enviada | descartada: o cliente aceitou a prévia (pedida/enviada) ou o operador descartou. */
  previa?: string | null;
}
export interface WaConversas { itens: WaConversaResumo[]; resumo: Record<string, number> }
export interface WaMensagem { id: number; direcao: string; autoria: string; tipo: string; texto: string | null; estado: string; origem: string; em: string | null }
export interface WaConversa extends WaConversaResumo {
  resumo: string | null; estado_comercial: Record<string, unknown>; autorizacao: WaAutorizacao | null; suprimido: boolean; mensagens: WaMensagem[];
  proposta: { id: number; pacote: string; itens: { nome: string; centavos: number }[]; setup_centavos: number; mensalidade_centavos: number; status: string } | null;
  demandas: { id: number; descricao: string; revisada: boolean }[];
  aceites: { id: number; criado_em: string; tratado_em: string | null }[];
  sugestoes: { id: number; texto: string; primeiro_contato: boolean; acao: string | null; criada_em: string; parte: number | null; total: number | null }[];
}
export interface WaPolitica { ativa: { versao: number; config: any; criado_por: string; criado_em: string }; historico: { versao: number; ativa: boolean; criado_por: string; criado_em: string }[] }
export interface WaDemanda { id: number; conversa_id: number; descricao: string; revisada: boolean; criado_em: string }

const REFRESH = 3000;

export const useWaStatus = () => useQuery({ queryKey: ["wa", "status"], queryFn: () => get<WaStatus>("/whatsapp/status"), refetchInterval: REFRESH });
export const useWaQr = (contaId: number, ligado: boolean) =>
  useQuery({ queryKey: ["wa", "qr", contaId], queryFn: () => get<{ qr: string }>("/whatsapp/qr", { conta_id: contaId }), enabled: ligado, refetchInterval: 2000, retry: false });
export const useWaLead = (id: number) => useQuery({ queryKey: ["wa", "lead", id], queryFn: () => get<WaLead>(`/whatsapp/leads/${id}`), refetchInterval: 5000 });
export const useWaConversas = (controle: string | null, problemas: boolean, sugestoes = false, aceites = false) =>
  useQuery({
    queryKey: ["wa", "conversas", controle, problemas, sugestoes, aceites],
    queryFn: () => get<WaConversas>("/whatsapp/conversas", { controle, problemas: problemas || undefined, sugestoes: sugestoes || undefined, aceites: aceites || undefined }),
    refetchInterval: REFRESH,
  });
export const useWaConversa = (id: number | null) =>
  useQuery({ queryKey: ["wa", "conversa", id], queryFn: () => get<WaConversa>(`/whatsapp/conversas/${id}`), enabled: id !== null, refetchInterval: REFRESH });
export const useWaPolitica = () => useQuery({ queryKey: ["wa", "politica"], queryFn: () => get<WaPolitica>("/whatsapp/politica") });
export const useWaDemandas = () => useQuery({ queryKey: ["wa", "demandas"], queryFn: () => get<WaDemanda[]>("/whatsapp/demandas") });

function useAcao<V, R = unknown>(fn: (v: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: fn, onSettled: () => qc.invalidateQueries({ queryKey: ["wa"] }) });
}

export const useWaConectar = () => useAcao((contaId: number) => post("/whatsapp/conectar", { confirmar: true, conta_id: contaId }));
export const useWaDesconectar = () => useAcao((contaId: number) => post("/whatsapp/desconectar", { conta_id: contaId }));
export const useWaNumeroNovo = () => useAcao((apelido: string) => post<WaNumero>("/whatsapp/numeros", { apelido }));
export const useWaNumeroEditar = () => useAcao((v: { id: number; apelido?: string; usar_para_abordagem?: boolean; novos_contatos_dia?: number; limpar_limite?: boolean }) => {
  const { id, ...corpo } = v;
  return patch<WaNumero>(`/whatsapp/numeros/${id}`, corpo);
});
export const useWaVoltarAAbordar = () => useAcao((id: number) => post<WaNumero>(`/whatsapp/numeros/${id}/voltar-a-abordar`, {}));
export const useWaKillSwitch = () => useAcao((v: { pausar: boolean; motivo?: string }) => post("/whatsapp/kill-switch", v));
export const useWaAutorizar = () => useAcao((v: { empresaId: number; telefone: string }) => post(`/whatsapp/leads/${v.empresaId}/autorizar`, { telefone: v.telefone, confirmar: true }));
export const useWaAutorizarNovo = () => useAcao((v: { telefone: string; nome: string; nicho_id: number; contexto?: string }) => post<{ empresa_id: number; empresa_criada: boolean; conversa_id: number }>("/whatsapp/autorizar-novo", { ...v, confirmar: true }));
export function useWaTelefoneManual() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { empresaId: number; telefone: string }) => put<{ empresa_id: number; alterado: boolean }>(`/whatsapp/leads/${v.empresaId}/telefone`, { telefone: v.telefone }),
    onSettled: () => { for (const raiz of ["wa", "lead", "leads", "kanban"]) qc.invalidateQueries({ queryKey: [raiz] }); },
  });
}
export function useWaRemoverTelefone() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { empresaId: number; telefone: string }) =>
      post<{ empresa_id: number; removido: boolean; autorizacao_revogada: boolean }>(`/whatsapp/leads/${v.empresaId}/telefone/remover`, { telefone: v.telefone }),
    onSettled: () => { for (const raiz of ["wa", "lead", "leads", "kanban"]) qc.invalidateQueries({ queryKey: [raiz] }); },
  });
}
export function useWaContexto() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { empresaId: number; contexto: string }) => put<{ empresa_id: number; contexto_manual: string | null }>(`/whatsapp/leads/${v.empresaId}/contexto`, { contexto: v.contexto }),
    onSettled: () => { for (const raiz of ["wa", "lead", "leads"]) qc.invalidateQueries({ queryKey: [raiz] }); },
  });
}
export const useWaRevogar = () => useAcao((id: number) => post(`/whatsapp/autorizacoes/${id}/revogar`, {}));
export const useWaControle = () => useAcao((v: { id: number; acao: "assumir" | "pausar" | "retomar-ia" }) => post<{ id: number; controle: string; tarefa_recriada?: string | null }>(`/whatsapp/conversas/${v.id}/${v.acao}`, {}));
export const useWaEnviar = () => useAcao((v: { id: number; texto: string }) => post(`/whatsapp/conversas/${v.id}/mensagens`, { texto: v.texto }));
export const useWaPublicarPolitica = () => useAcao((v: { config: unknown; confirmar: boolean; confirmarEnvioAutomatico?: boolean }) => put("/whatsapp/politica", { config: v.config, confirmar_ativacao_vendas: v.confirmar, confirmar_envio_automatico: Boolean(v.confirmarEnvioAutomatico) }));
export const useWaConfirmarEnvio = () => useAcao((v: { id: number; texto?: string }) => post(`/whatsapp/mensagens/${v.id}/enviada`, { texto: v.texto ?? null }));
export const useWaAceiteTratado = () => useAcao((id: number) => post(`/whatsapp/aceites/${id}/tratado`, {}));
export const useWaDescartarSugestao = () => useAcao((id: number) => post(`/whatsapp/mensagens/${id}/descartar`, {}));
export const useWaRegistrarEnvio = () => useAcao((v: { id: number; texto: string }) => post(`/whatsapp/conversas/${v.id}/registrar-envio`, { texto: v.texto }));
export const useWaDemandaRevisada = () => useAcao((id: number) => post(`/whatsapp/demandas/${id}/revisada`, {}));

// ---------------------------------------------------------------- fila de abordagem
export interface WaCandidato { empresa_id: number; nome: string; nicho: string; municipio: string | null; uf: string | null; telefone: string; score: number | null; fonte: string | null }
export interface WaAgendado { quando: string; conversa_id: number; autorizacao_id: number; empresa_id: number; nome: string; conta_id: number; numero: string }
export interface WaOculto extends WaCandidato { motivo: string; quando: string | null; mesmo_numero_de?: string }
export interface WaFila {
  candidatos: WaCandidato[]; ocultos: WaOculto[]; agendados: WaAgendado[];
  ritmo: { novos_contatos_dia: number; intervalo_primeiros_contatos_seg: number; hora_inicio: string; hora_fim: string; dias_semana: number[] };
  max_por_vez: number;
}
export interface WaResultadoFila { empresa_id: number; quando?: string; erro?: string }
export const useWaFila = (fonte: string) =>
  useQuery({ queryKey: ["wa", "fila", fonte], queryFn: () => get<WaFila>("/whatsapp/fila", { fonte }), refetchInterval: REFRESH });
export const useWaAgendarFila = () =>
  useAcao((ids: number[]) => post<{ resultados: WaResultadoFila[] }>("/whatsapp/fila", { empresa_ids: ids, confirmar: true }));
export const useWaAtender = () =>
  useAcao((v: { id: number; nome: string; nicho_id: number }) => post(`/whatsapp/conversas/${v.id}/atender`, { nome: v.nome, nicho_id: v.nicho_id, confirmar: true }));

// ---------------------------------------------------------------- prévias de site
export interface WaPrevia {
  id: number; conversa_id: number; status: "pendente" | "gerando" | "pronta" | "aprovada" | "enviada" | "descartada" | "erro";
  empresa_nome: string | null; briefing: string; instrucoes_operador: string | null; url: string | null; erro: string | null; tem_html: boolean;
  criado_em: string; gerada_em: string | null; aprovada_em: string | null; enviada_em: string | null; enviar_apos: string | null;
  fora_do_ar_em: string | null; no_ar: boolean;
  /** Nome do estilo visual do rodízio (null = estilo único da política). */
  estilo?: string | null;
  /** Por que esse estilo: "combina com: direito de família", "pediu azul"... */
  estilo_motivo?: string | null;
  referencia_url?: string | null;
  referencia_nome?: string | null;
  estilo_forcado?: string | null;
}
export const useWaPrevias = () => useQuery({ queryKey: ["wa", "previas"], queryFn: () => get<WaPrevia[]>("/whatsapp/previas"), refetchInterval: 10_000 });
export const useWaPreviaAprovar = () => useAcao((v: { id: number; agora?: boolean }) => post<WaPrevia>(`/whatsapp/previas/${v.id}/aprovar${v.agora ? "?agora=true" : ""}`, {}));
export const useWaPreviaEnviarAgora = () => useAcao((id: number) => post<WaPrevia>(`/whatsapp/previas/${id}/enviar-agora`, {}));
export interface WaEstiloPrevia { id: string; nome: string; fiel: boolean; tema?: string | null }
export const useWaEstilosPrevia = () => useQuery({ queryKey: ["wa", "previas", "estilos"], queryFn: () => get<WaEstiloPrevia[]>("/whatsapp/previas/estilos"), staleTime: 3_600_000 });
export const useWaPreviaRefazer = () => useAcao((v: { id: number; instrucoes: string; estilo?: string }) => post<WaPrevia>(`/whatsapp/previas/${v.id}/refazer`, { instrucoes: v.instrucoes, estilo: v.estilo }));
export const useWaPreviaDesativar = () => useAcao((id: number) => post<WaPrevia>(`/whatsapp/previas/${id}/desativar`, {}));
export const useWaPreviaReativar = () => useAcao((id: number) => post<WaPrevia>(`/whatsapp/previas/${id}/reativar`, {}));
export const useWaPreviaExcluir = () => useAcao((id: number) => post<{ id: number; excluida: boolean }>(`/whatsapp/previas/${id}/excluir`, {}));
export interface WaResultadoLote { feitas: number[]; ignoradas: { id: number; motivo: string }[] }
export const useWaPreviasLote = () => useAcao((v: { ids: number[]; acao: "desativar" | "excluir" }) => post<WaResultadoLote>("/whatsapp/previas/lote", v));
export const useWaPreviasDesativarTodas = () => useAcao(() => post<WaResultadoLote>("/whatsapp/previas/desativar-todas", {}));
export const useWaPreviaDescartar = () => useAcao((id: number) => post<WaPrevia>(`/whatsapp/previas/${id}/descartar`, {}));
export const useWaBloquear = () => useAcao((id: number) => post(`/whatsapp/conversas/${id}/bloquear`, { confirmar: true }));
