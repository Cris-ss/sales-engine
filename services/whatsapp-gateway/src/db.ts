import pg from "pg";

export type Db = pg.Pool | pg.PoolClient;

export function criarPool(url: string, aviso: AvisoDeQueda = avisoDoBanco): pg.Pool {
  const pool = new pg.Pool({ connectionString: url, max: 5 });
  // Sem este ouvinte, uma conexão OCIOSA que cai (Postgres reiniciou, Windows derrubou o loopback) vira exceção não
  // tratada e mata o processo inteiro. O pool descarta a conexão sozinho; a próxima consulta abre outra.
  pool.on("error", (e) => aviso.falhou(e));
  return pool;
}

/** Erro de conexão com o banco (não de SQL): o banco está fora ou a conexão caiu. */
export function ehQuedaDoBanco(e: unknown): boolean {
  if (!(e instanceof Error)) return false;
  if (e.name === "AggregateError") return true; // ECONNREFUSED em 127.0.0.1 e ::1 ao mesmo tempo
  const codigo = (e as { code?: string }).code ?? "";
  if (["ECONNREFUSED", "ECONNRESET", "ETIMEDOUT", "EPIPE", "57P01", "57P03"].includes(codigo)) return true;
  return /Connection terminated|connection timeout|terminating connection|the database system is (starting|shutting) up/i.test(e.message);
}

/**
 * Queda do banco sem encher o log: uma linha ao cair, lembrete a cada 5 min enquanto continua fora, uma linha ao voltar.
 * (Antes, cada tentativa imprimia uma linha: uma noite com o banco fora virava milhares de linhas.)
 */
export class AvisoDeQueda {
  private caiuEm: number | null = null;
  private ultimoAviso = 0;
  private tentativas = 0;
  constructor(
    private escrever: (t: string) => void = (t) => console.error(t),
    private agora: () => number = Date.now,
    private lembreteMs = 300_000,
  ) {}

  get fora(): boolean { return this.caiuEm !== null; }

  falhou(e: unknown) {
    const t = this.agora();
    this.tentativas++;
    if (this.caiuEm === null) {
      this.caiuEm = this.ultimoAviso = t;
      this.escrever(`[gateway] conexão com o banco caiu; tentando de novo em silêncio: ${erroSeguro(e).slice(0, 150)}`);
    } else if (t - this.ultimoAviso >= this.lembreteMs) {
      this.ultimoAviso = t;
      this.escrever(`[gateway] banco ainda fora há ${Math.round((t - this.caiuEm) / 1000)} s (${this.tentativas} tentativas): ${erroSeguro(e).slice(0, 150)}`);
    }
  }

  funcionou() {
    if (this.caiuEm === null) return;
    this.escrever(`[gateway] conexão com o banco voltou depois de ${Math.round((this.agora() - this.caiuEm) / 1000)} s (${this.tentativas} tentativas).`);
    this.caiuEm = null;
    this.tentativas = 0;
  }
}

/** Um aviso por processo: o pool, a sincronização e os ciclos de todos os números relatam a mesma queda uma vez só. */
export const avisoDoBanco = new AvisoDeQueda();

/** Espera o banco responder (o gateway pode subir antes do Postgres, por exemplo logo depois de ligar o PC). */
export async function esperarBanco(pool: pg.Pool, aviso: AvisoDeQueda = avisoDoBanco, pausaMs = 3000): Promise<void> {
  for (;;) {
    try {
      await pool.query("SELECT 1");
      aviso.funcionou();
      return;
    } catch (e) {
      aviso.falhou(e);
      await new Promise((r) => setTimeout(r, pausaMs));
    }
  }
}

export async function transacao<T>(pool: pg.Pool, fn: (c: pg.PoolClient) => Promise<T>): Promise<T> {
  const c = await pool.connect();
  try {
    await c.query("BEGIN");
    const r = await fn(c);
    await c.query("COMMIT");
    return r;
  } catch (e) {
    await c.query("ROLLBACK").catch(() => undefined);
    throw e;
  } finally {
    c.release();
  }
}

/** Mensagem de erro sem dados sensíveis (sem stack, sem conteúdo de mensagens). */
export function erroSeguro(e: unknown): string {
  const m = e instanceof Error ? `${e.name}: ${e.message}` : String(e);
  return m.replace(/\s+/g, " ").slice(0, 300);
}
