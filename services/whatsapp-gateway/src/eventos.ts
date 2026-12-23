import type pg from "pg";

/** Evento bruto de mensagem. O gateway só transporta: escopo, contato e resposta são decididos no worker Python. */
export interface EventoMensagem {
  providerMsgId: string;
  fromMe: boolean;
  jid: string;
  jidAlt?: string | null;
  pushName?: string | null;
  tipoMsg: string;
  texto: string | null;
  origem: "tempo_real" | "historico" | "dispositivo_proprio";
  ts: Date | null;
  /** Metadados opcionais (ex.: {"transcricao": "groq"} quando o texto veio de um áudio transcrito). */
  dados?: Record<string, unknown> | null;
}

const IGNORAR_SUFIXOS = ["@g.us", "@broadcast", "@newsletter"];

/** "#bot" mandado pelo operador no chat: devolve a conversa à IA (o worker decide) e é apagado para todos. */
export function ehComandoBot(texto: string | null | undefined): boolean {
  return (texto ?? "").trim().toLowerCase() === "#bot";
}

/** Grupos, status, canais e listas de transmissão ficam fora da automação comercial. */
export function jidIndividual(jid: string | null | undefined): jid is string {
  return Boolean(jid) && !IGNORAR_SUFIXOS.some((s) => jid!.endsWith(s)) && jid !== "status@broadcast";
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
/** Tira os envelopes (temporária, visualização única) até o conteúdo de verdade. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
function desembrulhar(message: any): any {
  let m = message;
  for (let i = 0; i < 4 && m; i++) {
    const dentro = m.ephemeralMessage?.message ?? m.viewOnceMessage?.message ?? m.viewOnceMessageV2?.message
      ?? m.documentWithCaptionMessage?.message;
    if (!dentro) break;
    m = dentro;
  }
  return m;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const textoDe = (v: any): string | null => (typeof v === "string" && v.trim() ? v : null);

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function extrairConteudo(message: any): { tipoMsg: string; texto: string | null } {
  if (!message) return { tipoMsg: "outro", texto: null };
  const m = desembrulhar(message);
  // Aviso do próprio WhatsApp (ex.: "a duração das mensagens temporárias foi atualizada"): não é mensagem de ninguém.
  if (m.protocolMessage) return { tipoMsg: "outro", texto: null };
  const texto = textoDe(m.conversation) ?? textoDe(m.extendedTextMessage?.text) ?? textoDe(m.imageMessage?.caption)
    ?? textoDe(m.videoMessage?.caption) ?? textoDe(m.documentMessage?.caption);
  if (m.audioMessage) return { tipoMsg: "audio", texto: null };
  if (m.imageMessage) return { tipoMsg: "imagem", texto };
  if (m.videoMessage) return { tipoMsg: "video", texto };
  if (m.documentMessage) return { tipoMsg: "documento", texto };
  if (m.stickerMessage) return { tipoMsg: "sticker", texto: null };
  // Texto só conta com texto de verdade: o proto decodificado traz `conversation` vazio/nulo em quase tudo, e antes
  // isso virava "[texto]" (a IA respondia a nada).
  if (texto !== null) return { tipoMsg: "texto", texto };
  return { tipoMsg: "outro", texto: null }; // reações, protocolo, enquetes, texto vazio etc.
}

/**
 * Duração das mensagens temporárias que esta mensagem indica para o chat (segundos; 0 = desligadas), ou null se ela
 * não diz nada. Vem do aviso de mudança (protocolMessage EPHEMERAL_SETTING) ou do `contextInfo.expiration` que toda
 * mensagem de um chat temporário carrega.
 */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function expiracaoDoChat(message: any): number | null {
  if (!message) return null;
  const m = desembrulhar(message);
  const p = m.protocolMessage;
  if (p && (p.type === 3 || p.type === "EPHEMERAL_SETTING")) return Number(p.ephemeralExpiration ?? 0) || 0;
  for (const v of Object.values(m)) {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const ci = (v as any)?.contextInfo;
    // Só vale o campo que veio na mensagem (o proto decodificado tem 0 "de fábrica" no protótipo).
    if (ci && Object.prototype.hasOwnProperty.call(ci, "expiration") && ci.expiration != null) return Number(ci.expiration) || 0;
  }
  return null;
}

/** Guarda a duração na conversa deste número com esse contato (pelo JID ou LID que chegou). */
export async function gravarEfemero(pool: pg.Pool, contaId: number, jid: string, jidAlt: string | null, segundos: number): Promise<void> {
  await pool.query(
    `UPDATE whatsapp_conversations c SET efemero_seg=$4 FROM whatsapp_contact_identifiers i
      WHERE i.conta_id=$1 AND i.identificador IN ($2, $3) AND c.conta_id=i.conta_id AND c.contato_id=i.contato_id
        AND c.efemero_seg IS DISTINCT FROM $4`,
    [contaId, jid, jidAlt ?? jid, segundos || null]);
}

export async function gravarEventoMensagem(pool: pg.Pool, contaId: number, ev: EventoMensagem): Promise<boolean> {
  const r = await pool.query(
    `INSERT INTO whatsapp_inbound_events
       (conta_id, tipo, provider_msg_id, from_me, jid, jid_alt, push_name, tipo_msg, texto, origem, ts_provedor, dados)
     VALUES ($1,'mensagem',$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
     ON CONFLICT (conta_id, provider_msg_id, from_me, tipo) WHERE tipo = 'mensagem' AND provider_msg_id IS NOT NULL DO NOTHING`,
    [contaId, ev.providerMsgId, ev.fromMe, ev.jid, ev.jidAlt ?? null, ev.pushName ?? null, ev.tipoMsg, ev.texto, ev.origem, ev.ts,
     ev.dados ? JSON.stringify(ev.dados) : null],
  );
  return (r.rowCount ?? 0) > 0;
}

export async function gravarRecibo(pool: pg.Pool, contaId: number, providerMsgId: string, status: string, jid: string | null): Promise<void> {
  await pool.query(
    `INSERT INTO whatsapp_inbound_events (conta_id, tipo, provider_msg_id, from_me, jid, dados, origem)
     VALUES ($1,'recibo',$2,true,$3,$4,'tempo_real')`,
    [contaId, providerMsgId, jid, JSON.stringify({ status })],
  );
}

/** Você apagou a conversa no celular: o sistema trata como "remover da automação" (nada mais sai para esse número). */
export async function gravarConversaApagada(pool: pg.Pool, contaId: number, jid: string): Promise<void> {
  await pool.query(
    `INSERT INTO whatsapp_inbound_events (conta_id, tipo, from_me, jid, origem) VALUES ($1,'chat_apagado',true,$2,'dispositivo_proprio')`,
    [contaId, jid],
  );
}

/** Mapeamento PN<->LID informado pela própria biblioteca (nunca deduzido). */
export async function gravarMapeamentoLid(pool: pg.Pool, contaId: number, pn: string, lid: string): Promise<void> {
  await pool.query(
    `INSERT INTO whatsapp_contact_identifiers (conta_id, contato_id, tipo, identificador, origem)
       SELECT conta_id, contato_id, 'lid', $3, 'lid-mapping.update' FROM whatsapp_contact_identifiers
        WHERE conta_id=$1 AND identificador=$2 LIMIT 1
     ON CONFLICT ON CONSTRAINT uq_wa_identificador DO NOTHING`,
    [contaId, pn, lid],
  );
}
