import "node:process";
import { randomUUID } from "node:crypto";
import fs from "node:fs";
import type pg from "pg";
import { chaveDoAmbiente } from "./crypto.js";
import { avisoDoBanco, criarPool, ehQuedaDoBanco, erroSeguro, esperarBanco } from "./db.js";

/** Banco fora: um aviso só (com lembrete espaçado). Outros erros continuam saindo como antes. */
function relatar(origem: string, e: unknown) {
  if (ehQuedaDoBanco(e)) avisoDoBanco.falhou(e);
  else console.error(`[gateway] ${origem}:`, erroSeguro(e));
}
import { SessaoBaileys } from "./baileys.js";
import { destinoDoAmbiente, processarUmaNotificacao, recuperarNotificacoes } from "./notificacoes.js";
import { marcarIncertos, processarUmaSaida } from "./outbox.js";

/** Carrega o .env da raiz do projeto (mesmo arquivo do restante do sales-engine). */
function carregarEnv() {
  for (const caminho of ["../../.env", ".env"]) {
    if (!fs.existsSync(caminho)) continue;
    for (const linha of fs.readFileSync(caminho, "utf8").split(/\r?\n/)) {
      const m = /^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$/.exec(linha);
      if (m && process.env[m[1]] === undefined) process.env[m[1]] = m[2].replace(/^["']|["']$/g, "");
    }
  }
}

/**
 * Um número de WhatsApp: sessão própria (QR próprio), lease próprio no banco e ciclo próprio de comandos e envios.
 * Só o número principal (o mais antigo) manda os avisos internos ao operador.
 */
class Numero {
  private sessao: SessaoBaileys;
  private ciclo?: NodeJS.Timeout;
  private renovacao?: NodeJS.Timeout;
  private ocupado = false;
  parado = false;

  constructor(
    private pool: pg.Pool, readonly contaId: number, chave: Buffer, private leaseId: string,
    private principal: boolean, private destinoOperador: string | null,
  ) {
    this.sessao = new SessaoBaileys(pool, contaId, chave);
  }

  private async renovar(): Promise<boolean> {
    return Boolean((await this.pool.query(
      `UPDATE whatsapp_accounts SET gateway_lease_id=$2, gateway_lease_ate=now()+interval '30 seconds', heartbeat_em=now()
         WHERE id=$1 AND (gateway_lease_id IS NULL OR gateway_lease_id=$2 OR gateway_lease_ate < now()) RETURNING id`,
      [this.contaId, this.leaseId])).rowCount);
  }

  /** false = o lease ainda é de outra instância (ou de uma que acabou de cair): tenta de novo na próxima sincronização. */
  async iniciar(): Promise<boolean> {
    if (!(await this.renovar())) return false;
    this.renovacao = setInterval(() => {
      this.renovar().then((ok) => {
        if (!ok) { console.error(`[gateway] número ${this.contaId}: lease perdido; parando este número`); this.parar().catch(() => undefined); }
      }).catch(() => undefined);
    }, 10_000);

    const incertos = await marcarIncertos(this.pool, this.contaId);
    if (incertos) console.warn(`[gateway] número ${this.contaId}: ${incertos} envio(s) interrompido(s) marcados como INCERTOS (não serão reenviados).`);
    if (this.principal) await recuperarNotificacoes(this.pool, this.contaId);

    if (await this.sessao.temSessaoPareada()) {
      console.log(`[gateway] número ${this.contaId}: sessão pareada encontrada, reconectando sem novo QR.`);
      await this.sessao.iniciar();
    } else {
      console.log(`[gateway] número ${this.contaId}: sem sessão pareada, aguardando 'Conectar' na interface.`);
    }
    this.ciclo = setInterval(() => this.rodarCiclo(), 500);
    return true;
  }

  private rodarCiclo() {
    if (this.ocupado || this.parado) return;
    this.ocupado = true;
    (async () => {
      const c = (await this.pool.query("SELECT comando_pendente, estado FROM whatsapp_accounts WHERE id=$1", [this.contaId])).rows[0];
      if (c?.comando_pendente) {
        await this.pool.query("UPDATE whatsapp_accounts SET comando_pendente=NULL WHERE id=$1", [this.contaId]);
        if (c.comando_pendente === "conectar") {
          if (c.estado === "requer_pareamento") await this.sessao.limparSessao(); // logout anterior: sessão inútil; novo QR
          await this.sessao.iniciar();
        } else if (c.comando_pendente === "desconectar") await this.sessao.parar();
      }
      if (this.principal) {
        // Avisos internos ao operador: fluxo separado, sem os limites/autorizações dos leads.
        for (let i = 0; i < 3; i++) {
          const n = await processarUmaNotificacao(this.pool, this.contaId, this.sessao, this.destinoOperador);
          if (n !== "enviada" && n !== "tentara_de_novo" && n !== "destino_sem_whatsapp" && n !== "falhou") break;
        }
      }
      for (let i = 0; i < 5; i++) { // no máximo 5 por ciclo; os limites por minuto (por número) ficam no guard
        const r = await processarUmaSaida(this.pool, this.contaId, this.sessao);
        if (r === "vazio" || r === "sem_conexao") break;
      }
    })().then(() => avisoDoBanco.funcionou(), (e) => relatar(`número ${this.contaId}: ciclo`, e)).finally(() => { this.ocupado = false; });
  }

  async parar() {
    this.parado = true;
    if (this.ciclo) clearInterval(this.ciclo);
    if (this.renovacao) clearInterval(this.renovacao);
    await this.sessao.parar().catch(() => undefined);
    await this.pool.query("UPDATE whatsapp_accounts SET gateway_lease_id=NULL, gateway_lease_ate=NULL WHERE id=$1 AND gateway_lease_id=$2",
      [this.contaId, this.leaseId]).catch(() => undefined);
  }
}

async function main() {
  carregarEnv();
  const url = process.env.DATABASE_URL;
  if (!url) throw new Error("DATABASE_URL ausente");
  const chave = chaveDoAmbiente(process.env.WHATSAPP_AUTH_KEY);
  const pool = criarPool(url);
  const leaseId = randomUUID();
  const destinoOperador = destinoDoAmbiente(process.env.WHATSAPP_NOTIFICACAO_OPERADOR);
  console.log(destinoOperador
    ? "[gateway] avisos de aceite serão enviados ao número definido em WHATSAPP_NOTIFICACAO_OPERADOR (pelo número principal)."
    : "[gateway] WHATSAPP_NOTIFICACAO_OPERADOR não definida (ou inválida): avisos de aceite ficam PENDENTES até você defini-la e reiniciar.");

  const numeros = new Map<number, Numero>();
  let avisouEspera = false;
  /** Liga os números cadastrados que ainda não estão rodando (inclusive os criados na interface depois da partida). */
  const sincronizar = async () => {
    const ids: number[] = (await pool.query("SELECT id FROM whatsapp_accounts ORDER BY id")).rows.map((r) => r.id);
    if (!ids.length) {
      if (!avisouEspera) console.log("[gateway] nenhum número cadastrado ainda: abra a aba WhatsApp na interface.");
      avisouEspera = true;
      return;
    }
    for (const id of ids) {
      const atual = numeros.get(id);
      if (atual && !atual.parado) continue;
      const n = new Numero(pool, id, chave, leaseId, id === ids[0], destinoOperador);
      if (await n.iniciar()) {
        numeros.set(id, n);
        console.log(`[gateway] número ${id} ativo${id === ids[0] ? " (principal)" : ""}.`);
      } else {
        // Depois de um kill/restart o lease anterior leva até ~30 s para vencer: tenta de novo na próxima volta.
        console.warn(`[gateway] número ${id}: lease em uso por outra instância (ou por uma que acabou de cair); tentando de novo.`);
      }
    }
  };
  // Banco ainda fora (PC acabou de ligar, Postgres reiniciando): espera aqui em vez de sair. Antes o processo saía com
  // "falha fatal" e o PM2 o subia de novo ~235 vezes por hora, enchendo o log.
  await esperarBanco(pool);
  await sincronizar().catch((e) => relatar("sincronizar números", e)); // a volta de 10 s abaixo tenta de novo
  setInterval(() => { sincronizar().catch((e) => relatar("sincronizar números", e)); }, 10_000);

  const sair = async () => {
    await Promise.all([...numeros.values()].map((n) => n.parar()));
    process.exit(0);
  };
  process.on("SIGINT", sair);
  process.on("SIGTERM", sair);
}

main().catch((e) => { console.error("[gateway] falha fatal:", erroSeguro(e)); process.exit(1); });
