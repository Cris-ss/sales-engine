import type pg from "pg";

/**
 * Um WhatsApp só pode estar em UM cartão. Se o mesmo aparelho for pareado em dois (ex.: o QR do Chip 1 lido de novo no
 * cartão do Chip 2), as duas sessões são o mesmo número: o sistema dobraria as abordagens por dia desse número e os
 * eventos chegariam em duplicidade. Devolve o apelido do outro cartão que já usa este número (ou null).
 * Cartão que pede novo pareamento não conta (o número pode ter sido movido de propósito para um cartão novo).
 */
export async function cartaoComOMesmoWhatsapp(pool: pg.Pool, contaId: number, numero: string | null): Promise<string | null> {
  if (!numero) return null;
  const r = await pool.query(
    `SELECT coalesce(apelido, 'número ' || id) AS apelido FROM whatsapp_accounts
      WHERE numero=$1 AND id<>$2 AND estado<>'requer_pareamento' ORDER BY id LIMIT 1`, [numero, contaId]);
  return r.rows[0]?.apelido ?? null;
}

/** Desfaz a sessão duplicada DESTE cartão (o outro, que já usava o número, segue intacto) e explica o motivo na tela. */
export async function recusarWhatsappDuplicado(pool: pg.Pool, contaId: number, outro: string): Promise<void> {
  const c = await pool.connect();
  try {
    await c.query("BEGIN");
    await c.query("DELETE FROM whatsapp_auth_state WHERE conta_id=$1", [contaId]);
    await c.query(
      `UPDATE whatsapp_accounts SET estado='requer_pareamento', qr_atual=NULL, numero=NULL, automacao_habilitada=false,
         kill_geracao=kill_geracao+1, motivo_pausa=$2 WHERE id=$1`,
      [contaId, `este WhatsApp já está conectado em "${outro}": leia o QR com o aparelho de OUTRO chip`]);
    await c.query("UPDATE whatsapp_outbox SET status='cancelado', erro='whatsapp_duplicado' WHERE conta_id=$1 AND status='aguardando_envio'", [contaId]);
    await c.query("COMMIT");
  } catch (e) {
    await c.query("ROLLBACK").catch(() => undefined);
    throw e;
  } finally {
    c.release();
  }
}
