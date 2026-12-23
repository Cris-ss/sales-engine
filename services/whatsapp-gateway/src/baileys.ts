import makeWASocket, { Browsers, DisconnectReason, downloadMediaMessage, fetchLatestWaWebVersion, proto } from "@whiskeysockets/baileys";
import type { WAVersion, WASocket } from "@whiskeysockets/baileys";
import type pg from "pg";
import pino from "pino";
import { pedirTodosOsAtrasados } from "./atrasados.js";
import { usarAuthStateNoBanco } from "./authState.js";
import { cartaoComOMesmoWhatsapp, recusarWhatsappDuplicado } from "./numeros.js";
import { erroSeguro } from "./db.js";
import { ehComandoBot, expiracaoDoChat, extrairConteudo, gravarConversaApagada, gravarEfemero, gravarEventoMensagem, gravarMapeamentoLid, gravarRecibo, jidIndividual } from "./eventos.js";
import { transcreverSePermitido } from "./transcricao.js";
import { CODIGOS_DE_CALMA, registrarPedidoDeCalma } from "./modoSeguro.js";
import { NaoEnviado, type Transport } from "./transport.js";

const STATUS: Record<number, string> = { 0: "error", 1: "pending", 2: "server_ack", 3: "delivered", 4: "read", 5: "read" };

type Sessao = Awaited<ReturnType<typeof usarAuthStateNoBanco>>;

/**
 * Versão do WhatsApp Web anunciada na conexão. A fixa da biblioteca envelhece: quando o WhatsApp para de aceitá-la,
 * TODA conexão nova cai com 405 "Connection Failure" (as já abertas seguem vivas, então só aparece no próximo
 * reinício; todos os números ficam em "reconectando"). Busca a atual em web.whatsapp.com a cada
 * 6 h (ou logo após um 405), compartilhada entre os números; se a busca falhar, usa a da biblioteca.
 */
const VERSAO_VALIDA_MS = 6 * 60 * 60 * 1000;
let versaoCache: { versao: WAVersion; em: number } | null = null;
let buscaVersao: Promise<WAVersion> | null = null;

export function esquecerVersaoWhatsappWeb() {
  versaoCache = null;
}

export async function versaoWhatsappWeb(buscar = fetchLatestWaWebVersion, agora = Date.now()): Promise<WAVersion | undefined> {
  if (versaoCache && agora - versaoCache.em < VERSAO_VALIDA_MS) return versaoCache.versao;
  buscaVersao ??= (async () => {
    const r = await buscar({});
    if (!r.isLatest) throw new Error(String((r as { error?: { message?: string } }).error?.message ?? "sem versão"));
    const versao = r.version as WAVersion;
    if (versaoCache?.versao.join(".") !== versao.join(".")) console.log(`[gateway] versão do WhatsApp Web: ${versao.join(".")}`);
    versaoCache = { versao, em: agora };
    return versao;
  })().finally(() => { buscaVersao = null; });
  try {
    return await buscaVersao;
  } catch (e) {
    console.warn(`[gateway] não consegui buscar a versão do WhatsApp Web (${erroSeguro(e)}); usando a da biblioteca.`);
    return versaoCache?.versao; // undefined = padrão do Baileys
  }
}

/**
 * Sessão Baileys. Nada aqui decide regra comercial. QR nunca vai para log: só para a linha da conta (transitório).
 * NÃO conecta sozinho sem sessão pareada: o pareamento real é sempre um comando explícito do operador.
 */
export class SessaoBaileys implements Transport {
  private sock: WASocket | null = null;
  private aberta = false;
  private tentativas = 0;
  private encerrando = false;
  private timer: NodeJS.Timeout | null = null;
  private pararAtrasados: (() => void) | null = null;

  constructor(private pool: pg.Pool, private contaId: number, private chave: Buffer, private log = pino({ level: "warn" })) {}

  conectado() {
    return this.aberta;
  }

  async resolverJid(telefoneE164: string): Promise<string | null> {
    if (!this.sock || !this.aberta) throw new NaoEnviado("sem conexão com o WhatsApp");
    const r = await this.sock.onWhatsApp(telefoneE164.replace(/\D/g, ""));
    const achado = r?.find((x) => x.exists);
    return achado ? achado.jid : null;
  }

  async enviarTexto(jid: string, texto: string, messageId: string, opcoes: { efemeroSeg?: number | null } = {}): Promise<void> {
    if (!this.sock || !this.aberta) throw new NaoEnviado("sem conexão com o WhatsApp");
    // Chat com mensagens temporárias: sai com a mesma duração. Sem isso a mensagem fica "fixa" num chat temporário.
    await this.sock.sendMessage(jid, { text: texto }, { messageId, ...(opcoes.efemeroSeg ? { ephemeralExpiration: opcoes.efemeroSeg } : {}) });
  }

  async digitando(jid: string, ativo: boolean): Promise<void> {
    try {
      if (this.sock && this.aberta) await this.sock.sendPresenceUpdate(ativo ? "composing" : "paused", jid);
    } catch { /* indicador é opcional: falhar aqui não pode impedir nem alterar o envio */ }
  }

  async temSessaoPareada(): Promise<boolean> {
    return (await usarAuthStateNoBanco(this.pool, this.contaId, this.chave)).temSessaoPareada();
  }

  /** Apaga a sessão salva (só a pedido explícito do operador, depois de logout/requer_pareamento). */
  async limparSessao() {
    await (await usarAuthStateNoBanco(this.pool, this.contaId, this.chave)).apagarTudo();
  }

  async iniciar(): Promise<void> {
    this.encerrando = false;
    await this.estado("conectando");
    const sessao: Sessao = await usarAuthStateNoBanco(this.pool, this.contaId, this.chave);
    const version = await versaoWhatsappWeb();
    const sock = makeWASocket({
      ...(version ? { version } : {}),
      auth: sessao.state, logger: this.log, browser: Browsers.appropriate("Sales Engine"),
      syncFullHistory: false, markOnlineOnConnect: false,
    });
    this.sock = sock;
    this.pararAtrasados?.();
    this.pararAtrasados = pedirTodosOsAtrasados(sock, (t) => console.warn(`[gateway] número ${this.contaId}: ${t}`));
    sock.ev.on("creds.update", () => { sessao.saveCreds().catch((e) => this.log.error({ e: erroSeguro(e) }, "falha ao salvar credenciais")); });
    sock.ev.on("connection.update", (u) => {
      // Evento de um socket já substituído (ex.: o de antes do reinício 515 que segue o pareamento) não muda mais nada:
      // um QR atrasado dele sobrescrevia o "conectado" do socket novo.
      if (sock !== this.sock) return;
      if (u.reachoutTimeLock?.isActive) {
        registrarPedidoDeCalma(this.pool, this.contaId, `conta restrita para novas conversas (${u.reachoutTimeLock.enforcementType ?? "?"})`, true)
          .catch((e) => this.log.error({ e: erroSeguro(e) }, "modo seguro"));
      }
      this.aoMudarConexao(u).catch((e) => this.log.error({ e: erroSeguro(e) }, "connection.update"));
    });
    sock.ev.on("messages.upsert", ({ messages, type }) => {
      for (const m of messages) {
        const jid = m.key.remoteJid;
        if (!jidIndividual(jid) || !m.key.id) continue;
        const exp = expiracaoDoChat(m.message);
        if (exp !== null) {
          gravarEfemero(this.pool, this.contaId, jid, m.key.remoteJidAlt ?? null, exp).catch((e) => this.log.warn({ e: erroSeguro(e) }, "mensagens temporárias"));
        }
        const { tipoMsg, texto } = extrairConteudo(m.message);
        if (tipoMsg === "outro") continue;
        const ts = m.messageTimestamp ? new Date(Number(m.messageTimestamp) * 1000) : null;
        const origem = type === "notify" ? (m.key.fromMe ? "dispositivo_proprio" : "tempo_real") : "historico";
        const providerMsgId = m.key.id;
        const jidAlt = m.key.remoteJidAlt ?? null;
        const gravar = async () => {
          let textoFinal = texto;
          let dados: Record<string, unknown> | null = null;
          // Áudio de lead autorizado, em tempo real: transcreve ANTES de gravar (o worker já recebe o texto).
          if (tipoMsg === "audio" && origem === "tempo_real") {
            const a = m.message?.audioMessage ?? m.message?.ephemeralMessage?.message?.audioMessage;
            const transcrito = await transcreverSePermitido(this.pool, this.contaId, jid, jidAlt, {
              segundos: a?.seconds ?? null, mime: a?.mimetype ?? "audio/ogg",
              baixar: async () => (await downloadMediaMessage(m, "buffer", {})) as Buffer,
            }, { aviso: (msg) => this.log.warn(msg) });
            if (transcrito) { textoFinal = transcrito; dados = { transcricao: "groq", segundos: a?.seconds ?? null }; }
          }
          await gravarEventoMensagem(this.pool, this.contaId, {
            providerMsgId, fromMe: Boolean(m.key.fromMe), jid, jidAlt, pushName: m.pushName ?? null, tipoMsg, texto: textoFinal, origem, ts, dados,
          });
        };
        gravar().catch((e) => this.log.error({ e: erroSeguro(e) }, "gravar mensagem"));
        if (origem === "dispositivo_proprio" && ehComandoBot(texto)) {
          // O comando é para o sistema, não para o cliente: apaga para todos (melhor esforço).
          this.sock?.sendMessage(jid, { delete: m.key }).catch((e) => this.log.warn({ e: erroSeguro(e) }, "apagar #bot"));
        }
      }
    });
    sock.ev.on("messaging-history.set", ({ messages }) => {
      for (const m of messages) {
        const jid = m.key.remoteJid;
        if (!jidIndividual(jid) || !m.key.id) continue;
        const { tipoMsg, texto } = extrairConteudo(m.message);
        if (tipoMsg === "outro") continue;
        gravarEventoMensagem(this.pool, this.contaId, {
          providerMsgId: m.key.id, fromMe: Boolean(m.key.fromMe), jid, jidAlt: m.key.remoteJidAlt ?? null, pushName: m.pushName ?? null,
          tipoMsg, texto, origem: "historico", ts: m.messageTimestamp ? new Date(Number(m.messageTimestamp) * 1000) : null,
        }).catch((e) => this.log.error({ e: erroSeguro(e) }, "gravar histórico"));
      }
    });
    sock.ev.on("messages.update", (updates) => {
      for (const u of updates) {
        if (!u.key.fromMe || !u.key.id || u.update.status == null) continue;
        const status = STATUS[u.update.status as proto.WebMessageInfo.Status];
        const codigo = status === "error" ? String(u.update.messageStubParameters?.[0] ?? "") : "";
        if (CODIGOS_DE_CALMA.includes(codigo)) {
          registrarPedidoDeCalma(this.pool, this.contaId, `mensagem recusada (${codigo})`)
            .catch((e) => this.log.error({ e: erroSeguro(e) }, "modo seguro"));
        }
        if (status) gravarRecibo(this.pool, this.contaId, u.key.id, status, u.key.remoteJid ?? null).catch(() => undefined);
      }
    });
    sock.ev.on("chats.delete", (jids) => {
      for (const jid of jids) {
        if (!jidIndividual(jid)) continue;
        gravarConversaApagada(this.pool, this.contaId, jid).catch((e) => this.log.error({ e: erroSeguro(e) }, "conversa apagada"));
      }
    });
    sock.ev.on("lid-mapping.update", (m) => {
      gravarMapeamentoLid(this.pool, this.contaId, m.pn, m.lid).catch(() => undefined);
    });
  }

  private async estado(estado: string, extra: string = "") {
    await this.pool.query(`UPDATE whatsapp_accounts SET estado=$2 ${extra} WHERE id=$1`, [this.contaId, estado]);
  }

  private async aoMudarConexao(u: { connection?: string; lastDisconnect?: { error?: unknown }; qr?: string }) {
    if (u.qr && !this.aberta) {
      // Só fica "aguardando QR" se a conexão não abriu enquanto isto era gravado (a consulta do "open" pode terminar antes).
      await this.pool.query("UPDATE whatsapp_accounts SET estado='aguardando_qr', qr_atual=$2 WHERE id=$1 AND estado<>'conectado'", [this.contaId, u.qr]);
    }
    if (u.connection === "open") {
      this.aberta = true;
      this.tentativas = 0;
      const numero = this.sock?.user?.id?.split(":")[0]?.split("@")[0] ?? null;
      const outro = await cartaoComOMesmoWhatsapp(this.pool, this.contaId, numero);
      if (outro) {
        // Mesmo WhatsApp em dois cartões: desfaz o pareamento NOVO (some da lista de aparelhos do celular) e mantém o antigo.
        this.log.warn({ outro }, "este WhatsApp já está em outro cartão; desfazendo o pareamento novo");
        this.encerrando = true;
        this.aberta = false;
        try { await this.sock?.logout(); } catch { /* já fechado */ }
        this.sock = null;
        await recusarWhatsappDuplicado(this.pool, this.contaId, outro);
        return;
      }
      await this.pool.query("UPDATE whatsapp_accounts SET estado='conectado', qr_atual=NULL, numero=COALESCE($2, numero), erros_consecutivos=0 WHERE id=$1", [this.contaId, numero]);
    }
    if (u.connection === "close") {
      this.aberta = false;
      if (this.encerrando) return;
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const codigo: number | undefined = (u.lastDisconnect?.error as any)?.output?.statusCode;
      if (codigo === DisconnectReason.loggedOut) {
        // Sessão revogada: suspende envios e pede novo pareamento. Credenciais NÃO são apagadas sozinhas.
        await this.pool.query(
          `UPDATE whatsapp_accounts SET estado='requer_pareamento', qr_atual=NULL, automacao_habilitada=false, kill_geracao=kill_geracao+1,
             motivo_pausa='sessao_revogada' WHERE id=$1`, [this.contaId]);
        await this.pool.query("UPDATE whatsapp_outbox SET status='cancelado', erro='sessao_revogada' WHERE conta_id=$1 AND status='aguardando_envio' AND autoria='ia'", [this.contaId]);
        return;
      }
      if (codigo === DisconnectReason.connectionReplaced) {
        await this.pool.query(
          `UPDATE whatsapp_accounts SET estado='pausado_por_erro', automacao_habilitada=false, kill_geracao=kill_geracao+1,
             motivo_pausa='sessao_substituida_por_outra_conexao' WHERE id=$1`, [this.contaId]);
        return;
      }
      // Motivo de cada queda no log (antes ficava mudo: o número podia passar horas em "reconectando" sem pista).
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const motivo = String((u.lastDisconnect?.error as any)?.message ?? "sem detalhe").slice(0, 200);
      if (this.tentativas < 3 || this.tentativas % 10 === 0) {
        console.warn(`[gateway] número ${this.contaId}: conexão caiu (código ${codigo ?? "?"}: ${motivo}); tentativa ${this.tentativas + 1}.`);
      }
      if (codigo === 405) esquecerVersaoWhatsappWeb(); // versão recusada: a próxima tentativa busca a atual
      await this.estado("reconectando");
      const espera = codigo === DisconnectReason.restartRequired ? 500 : Math.min(60_000, 1000 * 2 ** this.tentativas++);
      this.timer = setTimeout(() => { this.iniciar().catch((e) => this.log.error({ e: erroSeguro(e) }, "reconexão")); }, espera);
    }
  }

  /** Desconecta sem deslogar (o pareamento continua válido). */
  async parar() {
    this.encerrando = true;
    if (this.timer) clearTimeout(this.timer);
    this.pararAtrasados?.();
    this.aberta = false;
    try { this.sock?.end(undefined); } catch { /* já fechado */ }
    this.sock = null;
    await this.pool.query("UPDATE whatsapp_accounts SET estado='desconectado', qr_atual=NULL WHERE id=$1", [this.contaId]);
  }
}
