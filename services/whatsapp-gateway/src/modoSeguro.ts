import type pg from "pg";
import type { Db } from "./db.js";

/**
 * Modo seguro (a referência é etapa7_whatsapp/modo_seguro.py): o WhatsApp pediu para desacelerar? O número segura as
 * abordagens por 15 min; no 3º aviso seguido, ou numa restrição explícita da conta, para de abordar até o operador liberar.
 * Respostas a quem já conversa continuam.
 */
const AVISOS_PARA_PARAR = 3;
const ESPERA_MIN = 15;

/** 463 = conta impedida de iniciar conversas; 429 = "rate-overlimit". Os demais erros não são pedido de calma. */
export const CODIGOS_DE_CALMA = ["463", "429"];

export function ehPedidoDeCalma(e: unknown): boolean {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const x = e as any;
  return x?.data === 429 || x?.output?.statusCode === 429 || /rate-?overlimit/i.test(String(x?.message ?? ""));
}

export async function estadoSeguro(db: Db, contaId: number): Promise<{ avisos: number; parado: boolean; faltamSeg: number }> {
  const r = (await db.query(
    `SELECT count(*)::int avisos, coalesce(bool_or((detalhes->>'restrito')::boolean), false) restrito,
            coalesce(ceil(extract(epoch FROM max(criado_em) + make_interval(mins => $2) - now())), 0)::int faltam
       FROM whatsapp_audit_events WHERE conta_id=$1 AND acao='whatsapp_pediu_calma' AND criado_em > greatest(
         (SELECT max(enviado_em) FROM whatsapp_outbox WHERE conta_id=$1 AND primeiro_contato AND status IN ('entregue','lida')),
         (SELECT max(criado_em) FROM whatsapp_audit_events WHERE conta_id=$1 AND acao='modo_seguro_liberado'),
         '-infinity'::timestamptz)`, [contaId, ESPERA_MIN])).rows[0];
  return { avisos: r.avisos, parado: r.restrito || r.avisos >= AVISOS_PARA_PARAR, faltamSeg: Math.max(0, r.faltam) };
}

/** Registra um aviso. Vários erros dentro da mesma espera (ex.: os balões de uma resposta) contam como um só. */
export async function registrarPedidoDeCalma(pool: pg.Pool, contaId: number, sinal: string, restrito = false): Promise<void> {
  const antes = await estadoSeguro(pool, contaId);
  if (antes.parado || (antes.faltamSeg > 0 && !restrito)) return;
  await pool.query(
    `INSERT INTO whatsapp_audit_events (conta_id, ator, acao, alvo_tipo, alvo_id, detalhes)
       VALUES ($1,'gateway','whatsapp_pediu_calma','conta',$1,$2)`, [contaId, JSON.stringify({ sinal: sinal.slice(0, 200), restrito })]);
  const depois = await estadoSeguro(pool, contaId);
  console.warn(`[gateway] número ${contaId}: o WhatsApp pediu para desacelerar (${sinal.slice(0, 100)}); aviso ${depois.avisos}${depois.parado ? ", abordagens paradas" : ""}.`);
  if (!depois.parado) return;
  await pool.query(
    `INSERT INTO whatsapp_operator_notifications (conta_id, tipo, texto)
       SELECT (SELECT min(id) FROM whatsapp_accounts), 'modo_seguro',
              'Modo seguro: o WhatsApp pediu para o número ' || coalesce(apelido, 'nº ' || id) || ' desacelerar. As abordagens dele pararam; as respostas a clientes continuam.'
              || chr(10) || 'Espere pelo menos um dia e libere na aba WhatsApp → Conexão.'
         FROM whatsapp_accounts WHERE id=$1`, [contaId]);
}
