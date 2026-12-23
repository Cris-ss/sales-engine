import type pg from "pg";

/**
 * Transcrição de áudio recebido (Groq, Whisper). Só para contato com autorização ATIVA: áudio de quem não é lead
 * (família, amigos) nunca sai do computador. Sem chave, com erro ou fora dos limites: devolve null e a mensagem segue
 * como áudio sem texto (o worker escala para o operador, como antes).
 */
export const GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions";
export const MODELO_TRANSCRICAO = "whisper-large-v3-turbo";
export const MAX_SEGUNDOS = 300; // áudio mais longo que 5 min vai para o operador
export const MAX_BYTES = 10 * 1024 * 1024;

export type FetchFn = (url: string, init: RequestInit) => Promise<Response>;

/** O contato do jid tem autorização ativa? (mesmos identificadores que o worker usa para achar o contato) */
export async function contatoAutorizado(pool: pg.Pool, contaId: number, jid: string, jidAlt: string | null): Promise<boolean> {
  const ids = [jid, jidAlt].filter((x): x is string => Boolean(x));
  const telefones = ids.filter((i) => i.endsWith("@s.whatsapp.net")).map((i) => "+" + i.split("@")[0].split(":")[0]);
  const r = await pool.query(
    `SELECT 1 FROM whatsapp_authorizations a
      WHERE a.conta_id=$1 AND a.status='ativa' AND (a.expira_em IS NULL OR a.expira_em > now())
        AND (a.contato_id IN (SELECT contato_id FROM whatsapp_contact_identifiers WHERE conta_id=$1 AND identificador = ANY($2))
             OR a.telefone_exato = ANY($3))
      LIMIT 1`, [contaId, ids, telefones]);
  return (r.rowCount ?? 0) > 0;
}

export async function transcrever(audio: Buffer, mime: string, chave: string, fetchFn: FetchFn = fetch): Promise<string | null> {
  if (audio.length === 0 || audio.length > MAX_BYTES) return null;
  const extensao = mime.includes("mpeg") ? "mp3" : mime.includes("mp4") ? "m4a" : mime.includes("wav") ? "wav" : "ogg";
  const form = new FormData();
  form.append("file", new Blob([new Uint8Array(audio)], { type: mime.split(";")[0] || "audio/ogg" }), `audio.${extensao}`);
  form.append("model", MODELO_TRANSCRICAO);
  form.append("language", "pt");
  form.append("response_format", "json");
  const resp = await fetchFn(GROQ_URL, {
    method: "POST", headers: { Authorization: `Bearer ${chave}` }, body: form, signal: AbortSignal.timeout(30_000),
  });
  if (!resp.ok) throw new Error(`groq_http_${resp.status}`);
  const dados = (await resp.json()) as { text?: string };
  const texto = (dados.text ?? "").trim();
  return texto || null;
}

export interface AudioRecebido {
  segundos: number | null;
  mime: string;
  baixar: () => Promise<Buffer>;
}

/** Decide e transcreve. Nunca lança: qualquer falha vira null (e um aviso no log). */
export async function transcreverSePermitido(
  pool: pg.Pool, contaId: number, jid: string, jidAlt: string | null, audio: AudioRecebido,
  opcoes: { chave?: string; fetchFn?: FetchFn; aviso?: (msg: string) => void } = {},
): Promise<string | null> {
  const chave = opcoes.chave ?? process.env.GROQ_API_KEY;
  const aviso = opcoes.aviso ?? (() => undefined);
  if (!chave) return null;
  if (audio.segundos !== null && audio.segundos > MAX_SEGUNDOS) return null;
  try {
    if (!(await contatoAutorizado(pool, contaId, jid, jidAlt))) return null;
    return await transcrever(await audio.baixar(), audio.mime, chave, opcoes.fetchFn);
  } catch (e) {
    aviso(`transcrição falhou: ${e instanceof Error ? e.message : String(e)}`);
    return null;
  }
}
