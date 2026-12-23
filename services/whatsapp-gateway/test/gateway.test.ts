import assert from "node:assert/strict";
import fs from "node:fs";
import { after, before, beforeEach, describe, it } from "node:test";
import { BufferJSON } from "@whiskeysockets/baileys";
import type pg from "pg";
import { usarAuthStateNoBanco } from "../src/authState.js";
import { chaveDoAmbiente, cifrar, decifrar } from "../src/crypto.js";
import { ehComandoBot, expiracaoDoChat, extrairConteudo, gravarEfemero, gravarEventoMensagem, gravarRecibo, jidIndividual } from "../src/eventos.js";
import { ARQUIVO_PAUSA, dentroDaJanela, avaliarEnvio } from "../src/guard.js";
import { cartaoComOMesmoWhatsapp, recusarWhatsappDuplicado } from "../src/numeros.js";
import { atrasoDeDigitacaoMs, marcarIncertos, processarUmaSaida as processar } from "../src/outbox.js";
import { ehPedidoDeCalma, estadoSeguro, registrarPedidoDeCalma } from "../src/modoSeguro.js";
import { destinoDoAmbiente, processarUmaNotificacao, recuperarNotificacoes } from "../src/notificacoes.js";
import { GROQ_URL, transcreverSePermitido, type FetchFn } from "../src/transcricao.js";
import { NaoEnviado, type Transport } from "../src/transport.js";
import { LIMITES, novaSaida, poolDeTeste, semear, type Semente } from "./util.js";

// Nos testes a espera de digitação é instantânea, salvo nos testes de ritmo.
const processarUmaSaida = (pool: pg.Pool, contaId: number, t: Transport, agora?: Date) => processar(pool, contaId, t, agora, { dormir: async () => undefined });
const SEG = new Date("2026-09-21T14:00:00Z"); // segunda 11:00 em São Paulo
const SAB = new Date("2026-09-19T14:00:00Z");
const CHAVE = chaveDoAmbiente("ab".repeat(32));

class Falso implements Transport {
  enviados: { jid: string; texto: string; id: string; efemeroSeg?: number | null }[] = [];
  resolvidos = 0;
  ligado = true;
  falha: Error | null = null;
  antesDeEnviar: (() => Promise<void>) | null = null;
  digitando?: (jid: string, ativo: boolean) => Promise<void>;
  jid: string | null = "5511991234567@s.whatsapp.net";
  conectado() { return this.ligado; }
  falhaAoResolver: Error | null = null;
  async resolverJid() { this.resolvidos++; if (this.falhaAoResolver) throw this.falhaAoResolver; return this.jid; }
  async enviarTexto(jid: string, texto: string, id: string, opcoes: { efemeroSeg?: number | null } = {}) {
    if (this.antesDeEnviar) await this.antesDeEnviar();
    if (this.falha) throw this.falha;
    this.enviados.push({ jid, texto, id, efemeroSeg: opcoes.efemeroSeg ?? null });
  }
}

let pool: pg.Pool;
let s: Semente;
before(() => { pool = poolDeTeste(); });
after(async () => { await pool.end(); });
beforeEach(async () => { s = await semear(pool); if (fs.existsSync(ARQUIVO_PAUSA)) fs.rmSync(ARQUIVO_PAUSA); });
const status = async (id: number) => (await pool.query("SELECT status, erro, provider_msg_id FROM whatsapp_outbox WHERE id=$1", [id])).rows[0];

describe("criptografia e sessão", () => {
  it("cifra e decifra; chave errada ou adulteração falham", () => {
    const blob = cifrar(CHAVE, Buffer.from("segredo"));
    assert.equal(decifrar(CHAVE, blob).toString(), "segredo");
    assert.throws(() => decifrar(chaveDoAmbiente("cd".repeat(32)), blob));
    blob[blob.length - 1] ^= 1;
    assert.throws(() => decifrar(CHAVE, blob));
    assert.throws(() => chaveDoAmbiente("curta"));
  });

  it("auth state: persiste chaves binárias, apaga, sobrevive a 'reinício' e não guarda texto claro", async () => {
    const a = await usarAuthStateNoBanco(pool, s.contaId, CHAVE);
    assert.equal(a.temSessaoPareada(), false);
    await a.state.keys.set({ "pre-key": { "1": { public: Buffer.from([1, 2, 3]), private: Buffer.from([4, 5, 6]) } }, session: { "x@s.whatsapp.net": Buffer.from("sess") } });
    a.state.creds.me = { id: "5511999999999:1@s.whatsapp.net" };
    await a.saveCreds();
    const b = await usarAuthStateNoBanco(pool, s.contaId, CHAVE); // novo "processo"
    assert.equal(b.temSessaoPareada(), true);
    const k = await b.state.keys.get("pre-key", ["1"]);
    assert.deepEqual(Buffer.from(k["1"].private), Buffer.from([4, 5, 6]));
    const bruto = (await pool.query("SELECT conteudo FROM whatsapp_auth_state WHERE tipo='session'")).rows[0].conteudo as Buffer;
    assert.ok(!bruto.toString("latin1").includes("sess"));
    await b.state.keys.set({ "pre-key": { "1": null } });
    assert.equal((await b.state.keys.get("pre-key", ["1"]))["1"], null);
    assert.ok(JSON.stringify({ a: Buffer.from("x") }, BufferJSON.replacer).length > 0);
  });
});

describe("janela de envio", () => {
  it("segunda 11h abre; sábado e 18h fecham", () => {
    assert.equal(dentroDaJanela(SEG, "America/Sao_Paulo", LIMITES), true);
    assert.equal(dentroDaJanela(SAB, "America/Sao_Paulo", LIMITES), false);
    assert.equal(dentroDaJanela(new Date("2026-09-21T21:00:00Z"), "America/Sao_Paulo", LIMITES), false);
  });
});

describe("outbox e guard", () => {
  it("envia e persiste o id do provedor ANTES de chamar o transporte", async () => {
    const t = new Falso();
    const id = await novaSaida(pool, s);
    let visto: string | null = null;
    t.antesDeEnviar = async () => { visto = (await status(id)).provider_msg_id; };
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "enviado");
    assert.equal(t.enviados.length, 1);
    assert.equal(visto, t.enviados[0].id);
    assert.equal((await status(id)).status, "aceita");
    assert.equal((await pool.query("SELECT estado_transporte, provider_msg_id FROM whatsapp_messages WHERE outbox_id=$1", [id])).rows[0].provider_msg_id, t.enviados[0].id);
    const jid = (await pool.query("SELECT identificador, origem FROM whatsapp_contact_identifiers")).rows[0];
    assert.deepEqual(jid, { identificador: "5511991234567@s.whatsapp.net", origem: "onWhatsApp" });
  });

  it("kill switch: nada é enviado e a saída é cancelada", async () => {
    const t = new Falso();
    const id = await novaSaida(pool, s);
    await pool.query("UPDATE whatsapp_accounts SET automacao_habilitada=false, kill_geracao=kill_geracao+1");
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "cancelado");
    assert.equal(t.enviados.length, 0);
    assert.equal((await status(id)).erro, "automacao_pausada");
  });

  it("revogação bloqueia; supressão bloqueia; operador também respeita ambas", async () => {
    const t = new Falso();
    const a = await novaSaida(pool, s);
    await pool.query("UPDATE whatsapp_authorizations SET status='revogada'");
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "cancelado");
    assert.equal((await status(a)).erro, "sem_autorizacao_ativa");
    await pool.query("UPDATE whatsapp_authorizations SET status='ativa'");
    await pool.query("INSERT INTO whatsapp_suppressions (conta_id, contato_id, motivo, origem) VALUES ($1,$2,'descadastro','teste')", [s.contaId, s.contatoId]);
    const b = await novaSaida(pool, s, { autoria: "operador" });
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "cancelado");
    assert.equal((await status(b)).erro, "contato_suprimido");
    assert.equal(t.enviados.length, 0);
  });

  it("versões: conversa que mudou ou autorização nova invalidam a resposta antiga", async () => {
    const t = new Falso();
    const id = await novaSaida(pool, s);
    await pool.query("UPDATE whatsapp_conversations SET versao=versao+1");
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "cancelado");
    assert.equal((await status(id)).erro, "conversa_mudou");
  });

  it("IA fora do horário é adiada; mensagem do operador não sofre a janela", async () => {
    const t = new Falso();
    const ia = await novaSaida(pool, s);
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SAB), "adiado");
    assert.equal((await status(ia)).status, "aguardando_envio");
    await pool.query("UPDATE whatsapp_outbox SET status='cancelado' WHERE id=$1", [ia]);
    await novaSaida(pool, s, { autoria: "operador" });
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SAB), "enviado");
  });

  it("limite de saídas por minuto adia", async () => {
    const t = new Falso();
    for (let i = 0; i < 6; i++) {
      const o = await novaSaida(pool, s, { autoria: "operador" });
      await pool.query("UPDATE whatsapp_outbox SET status='aceita', enviado_em=$2 WHERE id=$1", [o, new Date(SEG.getTime() - 10_000)]);
    }
    const nova = await novaSaida(pool, s, { autoria: "operador" });
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "adiado");
    assert.equal((await status(nova)).erro, "limite_saidas_por_minuto");
  });

  it("primeiros contatos respeitam o intervalo mínimo", async () => {
    const t = new Falso();
    const anterior = await novaSaida(pool, s, { primeiro: true });
    await pool.query("UPDATE whatsapp_outbox SET status='aceita', enviado_em=$2 WHERE id=$1", [anterior, new Date(SEG.getTime() - 60_000)]);
    const novo = await novaSaida(pool, s, { primeiro: true });
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "adiado");
    assert.equal((await status(novo)).erro, "intervalo_entre_primeiros_contatos");
  });

  const envelhecerAvisos = () => pool.query("UPDATE whatsapp_audit_events SET criado_em = criado_em - interval '16 minutes' WHERE acao='whatsapp_pediu_calma'");

  it("modo seguro: 3 avisos seguidos param as abordagens e avisam o operador uma vez; respostas continuam", async () => {
    const t = new Falso();
    for (let i = 1; i <= 3; i++) {
      await registrarPedidoDeCalma(pool, s.contaId, "mensagem recusada (463)");
      await registrarPedidoDeCalma(pool, s.contaId, "mensagem recusada (463)"); // balões da mesma resposta: um aviso só
      const e = await estadoSeguro(pool, s.contaId);
      assert.equal(e.avisos, i);
      assert.equal(e.parado, i === 3);
      if (i < 3) await envelhecerAvisos();
    }
    await envelhecerAvisos(); // parado não expira sozinho
    await registrarPedidoDeCalma(pool, s.contaId, "de novo");
    assert.equal((await pool.query("SELECT count(*)::int n FROM whatsapp_operator_notifications WHERE tipo='modo_seguro'")).rows[0].n, 1);
    const abordagem = await novaSaida(pool, s, { primeiro: true });
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "adiado");
    assert.equal((await status(abordagem)).erro, "modo_seguro");
    await novaSaida(pool, s);
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "enviado");
  });

  it("modo seguro: um aviso segura 15 min; abordagem entregue ou liberação zeram a contagem", async () => {
    const t = new Falso();
    await registrarPedidoDeCalma(pool, s.contaId, "rate-overlimit");
    const abordagem = await novaSaida(pool, s, { primeiro: true });
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "adiado");
    assert.equal((await status(abordagem)).erro, "whatsapp_pediu_calma");
    await pool.query("UPDATE whatsapp_outbox SET status='entregue', enviado_em=now() + interval '1 second' WHERE id=$1", [abordagem]);
    assert.equal((await estadoSeguro(pool, s.contaId)).avisos, 0);
    await pool.query("UPDATE whatsapp_outbox SET enviado_em=now() - interval '1 day' WHERE id=$1", [abordagem]);
    await registrarPedidoDeCalma(pool, s.contaId, "restrita", true); // restrição explícita para na hora
    assert.equal((await estadoSeguro(pool, s.contaId)).parado, true);
    await pool.query("INSERT INTO whatsapp_audit_events (conta_id, ator, acao, criado_em) VALUES ($1,'operador','modo_seguro_liberado', now() + interval '1 second')", [s.contaId]);
    assert.deepEqual(await estadoSeguro(pool, s.contaId), { avisos: 0, parado: false, faltamSeg: 0 });
  });

  it("modo seguro: rate-overlimit na consulta do número conta como aviso e a abordagem volta para a fila", async () => {
    const t = new Falso();
    t.falhaAoResolver = Object.assign(new Error("rate-overlimit"), { data: 429 });
    const id = await novaSaida(pool, s, { primeiro: true });
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "nao_enviado");
    assert.equal((await status(id)).status, "aguardando_envio");
    assert.equal((await estadoSeguro(pool, s.contaId)).avisos, 1);
    assert.equal(ehPedidoDeCalma(new Error("socket fechou no meio")), false);
  });

  it("envio INCERTO: erro depois de iniciar o envio nunca é repetido automaticamente", async () => {
    const t = new Falso();
    t.falha = new Error("socket fechou no meio");
    const id = await novaSaida(pool, s);
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "incerto");
    assert.equal((await status(id)).status, "incerto");
    t.falha = null;
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "vazio");
    assert.equal(t.enviados.length, 0);
  });

  it("falha com CERTEZA de não envio (sem conexão) volta para a fila", async () => {
    const t = new Falso();
    t.falha = new NaoEnviado("sem conexão");
    const id = await novaSaida(pool, s);
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "nao_enviado");
    assert.equal((await status(id)).status, "aguardando_envio");
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "vazio"); // espera do backoff ainda não venceu
    await pool.query("UPDATE whatsapp_outbox SET agendado_para = now()");
    t.ligado = false;
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "sem_conexao");
    assert.equal((await status(id)).status, "aguardando_envio");
  });

  it("processo morto durante o envio: ao subir, vira incerto e não é reenviado", async () => {
    const t = new Falso();
    const id = await novaSaida(pool, s);
    await pool.query("UPDATE whatsapp_outbox SET status='envio_em_andamento', lease_ate = now() - interval '1 minute' WHERE id=$1", [id]);
    assert.equal(await marcarIncertos(pool, s.contaId), 1);
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "vazio");
    assert.equal((await status(id)).status, "incerto");
  });

  it("cinco falhas seguidas de transporte pausam a automação", async () => {
    const t = new Falso();
    t.falha = new Error("boom");
    for (let i = 0; i < 5; i++) { await novaSaida(pool, s, { autoria: "operador" }); await processarUmaSaida(pool, s.contaId, t, SEG); }
    const c = (await pool.query("SELECT automacao_habilitada, estado FROM whatsapp_accounts")).rows[0];
    assert.deepEqual(c, { automacao_habilitada: false, estado: "pausado_por_erro" });
  });

  it("número sem WhatsApp falha explicitamente, sem enviar", async () => {
    const t = new Falso();
    t.jid = null;
    const id = await novaSaida(pool, s);
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "numero_sem_whatsapp");
    assert.equal((await status(id)).status, "falhou");
  });

  it("parada local (arquivo PAUSA) bloqueia mesmo com a API fora do ar", async () => {
    const t = new Falso();
    fs.writeFileSync(ARQUIVO_PAUSA, "");
    await novaSaida(pool, s, { autoria: "operador" });
    const id = (await pool.query("SELECT id FROM whatsapp_outbox")).rows[0].id;
    assert.equal((await avaliarEnvio(pool, id, SEG)).motivo, "pausa_local_do_gateway");
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "cancelado");
    fs.rmSync(ARQUIVO_PAUSA);
  });
});

describe("ritmo de resposta", () => {
  it("fórmula: proporcional ao tamanho, com piso de 6 s e teto de 40 s", () => {
    const fixo = () => 0.5; // sem variação (fator 1,0)
    assert.equal(atrasoDeDigitacaoMs("oi", false, fixo), 6000); // piso
    assert.equal(atrasoDeDigitacaoMs("x".repeat(100), false, fixo), 15000); // 2,5 s leitura + 12,5 s digitação
    assert.equal(atrasoDeDigitacaoMs("x".repeat(200), false, fixo), 27500);
    assert.equal(atrasoDeDigitacaoMs("x".repeat(40), true, fixo), 6000); // 1 s + 5 s -> piso
    assert.equal(atrasoDeDigitacaoMs("x".repeat(80), false, fixo, 2), 10000); // balão seguinte: sem leitura
    assert.equal(atrasoDeDigitacaoMs("oi", false, fixo, 2), 5000); // piso do balão seguinte
    assert.equal(atrasoDeDigitacaoMs("x".repeat(5000), false, fixo), 40000); // teto
    for (let i = 0; i < 50; i++) { const v = atrasoDeDigitacaoMs("x".repeat(100), false); assert.ok(v >= 12750 && v <= 17250); }
  });

  it("IA espera (com 'digitando...') antes de enviar; operador não espera", async () => {
    const esperas: number[] = [];
    const presenca: boolean[] = [];
    const t = new Falso();
    t.digitando = async (_jid: string, ativo: boolean) => { presenca.push(ativo); };
    await novaSaida(pool, s, { texto: "x".repeat(200) });
    assert.equal(await processar(pool, s.contaId, t, SEG, { dormir: async (ms) => { esperas.push(ms); }, atraso: () => 7000 }), "enviado");
    assert.deepEqual(esperas, [7000]);
    assert.deepEqual(presenca, [true]);
    await novaSaida(pool, s, { autoria: "operador" });
    assert.equal(await processar(pool, s.contaId, t, SEG, { dormir: async (ms) => { esperas.push(ms); }, atraso: () => 7000 }), "enviado");
    assert.deepEqual(esperas, [7000]); // operador: nenhuma espera adicional
  });

  it("kill switch DURANTE a espera: nada é enviado e o 'digitando' é desligado", async () => {
    const presenca: boolean[] = [];
    const t = new Falso();
    t.digitando = async (_j: string, ativo: boolean) => { presenca.push(ativo); };
    const id = await novaSaida(pool, s);
    const r = await processar(pool, s.contaId, t, SEG, {
      atraso: () => 5000,
      dormir: async () => { await pool.query("UPDATE whatsapp_accounts SET automacao_habilitada=false, kill_geracao=kill_geracao+1"); },
    });
    assert.equal(r, "cancelado_na_revalidacao");
    assert.equal(t.enviados.length, 0);
    assert.deepEqual(presenca, [true, false]);
    assert.equal((await status(id)).erro, "automacao_pausada");
  });
});

describe("transcrição de áudio", () => {
  const JID = "5511991234567@s.whatsapp.net";
  const audio = (segundos: number | null = 12) => {
    const estado = { baixado: false };
    return { estado, a: { segundos, mime: "audio/ogg; codecs=opus", baixar: async () => { estado.baixado = true; return Buffer.from("OggS-falso"); } } };
  };
  const groqOk = (texto: string) => {
    const chamadas: { url: string; init: RequestInit }[] = [];
    const fn: FetchFn = async (url, init) => { chamadas.push({ url, init }); return new Response(JSON.stringify({ text: texto }), { status: 200 }); };
    return { chamadas, fn };
  };

  it("lead autorizado: baixa, manda para a Groq com o modelo e o idioma certos e devolve o texto", async () => {
    const { a } = audio();
    const g = groqOk("  Sim, a gente faz implante  ");
    const texto = await transcreverSePermitido(pool, s.contaId, JID, null, a, { chave: "teste", fetchFn: g.fn });
    assert.equal(texto, "Sim, a gente faz implante");
    assert.equal(g.chamadas.length, 1);
    assert.equal(g.chamadas[0].url, GROQ_URL);
    assert.equal((g.chamadas[0].init.headers as Record<string, string>).Authorization, "Bearer teste");
    const form = g.chamadas[0].init.body as FormData;
    assert.equal(form.get("model"), "whisper-large-v3-turbo");
    assert.equal(form.get("language"), "pt");
  });

  it("número sem autorização (família, amigos): o áudio nem é baixado e nada vai para a Groq", async () => {
    const { a, estado } = audio();
    const g = groqOk("não deveria");
    assert.equal(await transcreverSePermitido(pool, s.contaId, "5511900000000@s.whatsapp.net", null, a, { chave: "teste", fetchFn: g.fn }), null);
    assert.equal(estado.baixado, false);
    assert.equal(g.chamadas.length, 0);
  });

  it("sem chave, áudio longo demais ou erro da Groq: devolve null (vai para o operador) sem lançar", async () => {
    const g = groqOk("x");
    assert.equal(await transcreverSePermitido(pool, s.contaId, JID, null, audio().a, { chave: "", fetchFn: g.fn }), null);
    assert.equal(await transcreverSePermitido(pool, s.contaId, JID, null, audio(301).a, { chave: "teste", fetchFn: g.fn }), null);
    assert.equal(g.chamadas.length, 0);
    const avisos: string[] = [];
    const falha: FetchFn = async () => new Response("limite", { status: 429 });
    assert.equal(await transcreverSePermitido(pool, s.contaId, JID, null, audio().a, { chave: "teste", fetchFn: falha, aviso: (m) => avisos.push(m) }), null);
    assert.deepEqual(avisos, ["transcrição falhou: groq_http_429"]);
  });
});

describe("resposta em balões", () => {
  // Três balões da mesma resposta: grupo = id do 1º, parte 1..3.
  async function tresBaloes(): Promise<number[]> {
    const ids = [await novaSaida(pool, s, { texto: "Oi!" }), await novaSaida(pool, s, { texto: "Sou da WebExemplo." }), await novaSaida(pool, s, { texto: "Tudo bem?" })];
    for (const [k, id] of ids.entries()) await pool.query("UPDATE whatsapp_outbox SET grupo=$2, parte=$3 WHERE id=$1", [id, ids[0], k + 1]);
    return ids;
  }

  it("saem em ordem, mesmo que um balão posterior esteja agendado antes", async () => {
    const ids = await tresBaloes();
    await pool.query("UPDATE whatsapp_outbox SET agendado_para = now() - interval '1 hour' WHERE id=$1", [ids[2]]);
    const t = new Falso();
    for (let i = 0; i < 3; i++) assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "enviado");
    assert.deepEqual(t.enviados.map((e) => e.texto), ["Oi!", "Sou da WebExemplo.", "Tudo bem?"]);
    assert.equal(new Set(t.enviados.map((e) => e.id)).size, 3); // cada balão com o próprio id (eco e recibo reconciliam)
  });

  it("balão anterior que não saiu cancela os seguintes", async () => {
    const ids = await tresBaloes();
    await pool.query("UPDATE whatsapp_outbox SET status='cancelado', erro='conversa_mudou' WHERE id=$1", [ids[0]]);
    const t = new Falso();
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "cancelado");
    assert.equal((await status(ids[1])).erro, "balao_anterior_nao_saiu");
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "cancelado");
    assert.equal(t.enviados.length, 0);
  });

  it("limite de respostas por hora conta a resposta uma vez, não cada balão", async () => {
    s = await semear(pool, { config: { modo_envio: "automatico", limites: { ...LIMITES, respostas_por_conversa_hora: 2 } } });
    await tresBaloes();
    const t = new Falso();
    for (let i = 0; i < 3; i++) assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "enviado");
    await novaSaida(pool, s, { texto: "Nova resposta" }); // 1 resposta já enviada (em 3 balões) < limite 2
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "enviado");
  });

  it("balões seguintes não têm tempo de leitura e o piso é 5 s", () => {
    const fixo = () => 0.5;
    assert.equal(atrasoDeDigitacaoMs("oi", false, fixo, 2), 5000);
    assert.equal(atrasoDeDigitacaoMs("x".repeat(100), false, fixo, 2), 12500); // só a digitação
    assert.equal(atrasoDeDigitacaoMs("x".repeat(100), false, fixo, 1), 15000); // 1º balão: leitura + digitação
  });
});

describe("modo copiloto: o gateway não envia nada", () => {
  it("padrão (sem modo_envio) e 'manual' cancelam TUDO: IA, operador e aviso ao operador", async () => {
    for (const config of [{}, { modo_envio: "manual" }, { modo_envio: "qualquer coisa" }]) {
      s = await semear(pool, { config });
      const t = new Falso();
      const ia = await novaSaida(pool, s);
      const op = await novaSaida(pool, s, { autoria: "operador" });
      await pool.query("INSERT INTO whatsapp_operator_notifications (conta_id, texto) VALUES ($1, 'aviso')", [s.contaId]);
      assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "cancelado");
      assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "cancelado");
      assert.equal((await status(ia)).erro, "modo_envio_manual");
      assert.equal((await status(op)).erro, "modo_envio_manual");
      assert.equal(await processarUmaNotificacao(pool, s.contaId, t, "5511999990000"), "modo_envio_manual");
      assert.equal(t.enviados.length, 0);
    }
  });

  it("só 'automatico' libera o envio", async () => {
    s = await semear(pool, { config: { modo_envio: "automatico" } });
    const t = new Falso();
    await novaSaida(pool, s, { autoria: "operador" });
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "enviado");
  });
});

describe("avisos ao operador", () => {
  const DESTINO = "5511999990000";
  const criarAviso = async () => (await pool.query(
    "INSERT INTO whatsapp_operator_notifications (conta_id, texto) VALUES ($1, 'Aceite registrado: Alfa') RETURNING id", [s.contaId])).rows[0].id as number;
  const linha = async (id: number) => (await pool.query("SELECT status, tentativas, provider_msg_id, erro FROM whatsapp_operator_notifications WHERE id=$1", [id])).rows[0];

  it("destino vem só do ambiente e precisa ser um número com DDI", () => {
    assert.equal(destinoDoAmbiente("+55 (11) 99999-0000"), "5511999990000");
    assert.equal(destinoDoAmbiente(""), null);
    assert.equal(destinoDoAmbiente(undefined), null);
    assert.equal(destinoDoAmbiente("123"), null);
  });

  it("envia o aviso ao operador, com o id gravado antes do envio, sem tocar a outbox dos leads", async () => {
    const t = new Falso();
    t.jid = `${DESTINO}@s.whatsapp.net`;
    const id = await criarAviso();
    let visto: string | null = null;
    t.antesDeEnviar = async () => { visto = (await linha(id)).provider_msg_id; };
    assert.equal(await processarUmaNotificacao(pool, s.contaId, t, DESTINO), "enviada");
    assert.equal(t.enviados[0].jid, `${DESTINO}@s.whatsapp.net`);
    assert.equal(t.enviados[0].texto, "Aceite registrado: Alfa");
    assert.equal(visto, t.enviados[0].id);
    assert.equal((await linha(id)).status, "enviada");
    assert.equal((await pool.query("SELECT count(*)::int n FROM whatsapp_outbox")).rows[0].n, 0);
  });

  it("não depende de autorização, política, kill switch, janela de horário nem limites de saída", async () => {
    const t = new Falso();
    await pool.query("UPDATE whatsapp_accounts SET automacao_habilitada=false, kill_geracao=kill_geracao+1");
    await pool.query("DELETE FROM whatsapp_authorizations");
    for (let i = 0; i < 6; i++) { // 6 saídas no último minuto: limite dos leads esgotado
      const o = await novaSaida(pool, s, { autoria: "operador" });
      await pool.query("UPDATE whatsapp_outbox SET status='aceita', enviado_em=now() WHERE id=$1", [o]);
    }
    const id = await criarAviso();
    assert.equal(await processarUmaNotificacao(pool, s.contaId, t, DESTINO), "enviada");
    assert.equal((await linha(id)).status, "enviada");
  });

  it("gateway desconectado: o aviso fica pendente (nada é perdido nem marcado como enviado)", async () => {
    const t = new Falso();
    t.ligado = false;
    const id = await criarAviso();
    assert.equal(await processarUmaNotificacao(pool, s.contaId, t, DESTINO), "sem_conexao");
    assert.equal((await linha(id)).status, "pendente");
    t.ligado = true;
    assert.equal(await processarUmaNotificacao(pool, s.contaId, t, DESTINO), "enviada");
  });

  it("sem WHATSAPP_NOTIFICACAO_OPERADOR: nada é enviado e o aviso continua pendente", async () => {
    const t = new Falso();
    const id = await criarAviso();
    assert.equal(await processarUmaNotificacao(pool, s.contaId, t, null), "sem_destino");
    assert.equal((await linha(id)).status, "pendente");
    assert.equal(t.enviados.length, 0);
  });

  it("falha de envio: tenta de novo com espera; depois de 5 tentativas marca como falhou", async () => {
    const t = new Falso();
    t.falha = new Error("socket caiu");
    const id = await criarAviso();
    assert.equal(await processarUmaNotificacao(pool, s.contaId, t, DESTINO), "tentara_de_novo");
    assert.equal((await linha(id)).status, "pendente");
    assert.equal(await processarUmaNotificacao(pool, s.contaId, t, DESTINO), "vazio"); // espera do backoff ainda não venceu
    for (let i = 0; i < 4; i++) {
      await pool.query("UPDATE whatsapp_operator_notifications SET proximo_envio_em = now()");
      await processarUmaNotificacao(pool, s.contaId, t, DESTINO);
    }
    assert.equal((await linha(id)).status, "falhou");
    assert.equal((await linha(id)).tentativas, 5);
  });

  it("destino sem WhatsApp falha explicitamente; parada local (PAUSA) bloqueia; recuperação volta 'enviando' para a fila", async () => {
    const t = new Falso();
    t.jid = null;
    const id = await criarAviso();
    assert.equal(await processarUmaNotificacao(pool, s.contaId, t, DESTINO), "destino_sem_whatsapp");
    assert.equal((await linha(id)).status, "falhou");
    const id2 = await criarAviso();
    fs.writeFileSync(ARQUIVO_PAUSA, "");
    assert.equal(await processarUmaNotificacao(pool, s.contaId, new Falso(), DESTINO), "pausa_local");
    fs.rmSync(ARQUIVO_PAUSA);
    await pool.query("UPDATE whatsapp_operator_notifications SET status='enviando' WHERE id=$1", [id2]);
    assert.equal(await recuperarNotificacoes(pool, s.contaId), 1);
    assert.equal((await linha(id2)).status, "pendente");
  });
});

describe("eventos de entrada", () => {
  it("#bot: só o comando exato (ignora maiúsculas e espaços), nunca uma frase que o contenha", () => {
    for (const t of ["#bot", " #BOT ", "#Bot"]) assert.equal(ehComandoBot(t), true, t);
    for (const t of ["bot", "#bot por favor", "o #bot", "", null]) assert.equal(ehComandoBot(t), false, String(t));
  });

  it("extrai texto e tipos; ignora grupos, status e canais", () => {
    assert.deepEqual(extrairConteudo({ conversation: "oi" }), { tipoMsg: "texto", texto: "oi" });
    assert.deepEqual(extrairConteudo({ extendedTextMessage: { text: "link" } }), { tipoMsg: "texto", texto: "link" });
    assert.equal(extrairConteudo({ audioMessage: {} }).tipoMsg, "audio");
    assert.equal(extrairConteudo({ reactionMessage: {} }).tipoMsg, "outro");
    // Chat com mensagens temporárias: o texto vem dentro do envelope; o aviso de mudança da duração não é mensagem.
    assert.deepEqual(extrairConteudo({ ephemeralMessage: { message: { extendedTextMessage: { text: "Boa tarde!" } } } }),
      { tipoMsg: "texto", texto: "Boa tarde!" });
    assert.equal(extrairConteudo({ protocolMessage: { type: 3, ephemeralExpiration: 604800 } }).tipoMsg, "outro");
    assert.equal(extrairConteudo({ conversation: null, messageContextInfo: {} }).tipoMsg, "outro"); // antes virava "[texto]"
    assert.equal(extrairConteudo({ conversation: "   " }).tipoMsg, "outro");
    assert.equal(jidIndividual("5511999999999@s.whatsapp.net"), true);
    assert.equal(jidIndividual("1203@g.us"), false);
    assert.equal(jidIndividual("status@broadcast"), false);
    assert.equal(jidIndividual("x@newsletter"), false);
  });

  it("mensagens temporárias: lê a duração do aviso e das mensagens, e só o que veio de fato", () => {
    assert.equal(expiracaoDoChat({ protocolMessage: { type: 3, ephemeralExpiration: 604800 } }), 604800);
    assert.equal(expiracaoDoChat({ protocolMessage: { type: 3, ephemeralExpiration: 0 } }), 0); // desligou
    assert.equal(expiracaoDoChat({ ephemeralMessage: { message: { extendedTextMessage: { text: "oi", contextInfo: { expiration: 86400 } } } } }), 86400);
    assert.equal(expiracaoDoChat({ conversation: "oi" }), null); // não diz nada: não mexe
    const semCampo = Object.create({ expiration: 0 }); // 0 "de fábrica" do proto (no protótipo) não desliga nada
    assert.equal(expiracaoDoChat({ extendedTextMessage: { text: "oi", contextInfo: semCampo } }), null);
  });

  it("chat temporário: a resposta sai com a mesma duração; desligado, sai normal", async () => {
    await pool.query("INSERT INTO whatsapp_contact_identifiers (conta_id, contato_id, tipo, identificador, origem) VALUES ($1,$2,'jid',$3,'teste')",
      [s.contaId, s.contatoId, "5511991234567@s.whatsapp.net"]);
    await gravarEfemero(pool, s.contaId, "5511991234567@s.whatsapp.net", null, 604800);
    const t = new Falso();
    await novaSaida(pool, s);
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "enviado");
    assert.equal(t.enviados[0].efemeroSeg, 604800);
    await gravarEfemero(pool, s.contaId, "5511991234567@s.whatsapp.net", null, 0);
    await novaSaida(pool, s);
    assert.equal(await processarUmaSaida(pool, s.contaId, t, SEG), "enviado");
    assert.equal(t.enviados[1].efemeroSeg, null);
  });

  it("evento repetido é descartado pelo índice único; recibo é gravado", async () => {
    const ev = { providerMsgId: "ABC", fromMe: false, jid: "5511991234567@s.whatsapp.net", tipoMsg: "texto", texto: "oi", origem: "tempo_real" as const, ts: SEG };
    assert.equal(await gravarEventoMensagem(pool, s.contaId, ev), true);
    assert.equal(await gravarEventoMensagem(pool, s.contaId, ev), false);
    await gravarRecibo(pool, s.contaId, "ABC", "delivered", ev.jid);
    const n = (await pool.query("SELECT tipo, count(*)::int n FROM whatsapp_inbound_events GROUP BY tipo ORDER BY tipo")).rows;
    assert.deepEqual(n, [{ tipo: "mensagem", n: 1 }, { tipo: "recibo", n: 1 }]);
  });
});

describe("vários números", () => {
  let pool: pg.Pool;
  let s: Semente;
  before(() => { pool = poolDeTeste(); });
  after(async () => { await pool.end(); });
  beforeEach(async () => { s = await semear(pool); });

  async function segundoNumero(): Promise<Semente> {
    const conta = (await pool.query("INSERT INTO whatsapp_accounts (estado, automacao_habilitada, apelido) VALUES ('conectado', true, 'Chip 2') RETURNING id")).rows[0].id;
    const contato = (await pool.query("INSERT INTO whatsapp_contacts (telefone_e164) VALUES ('+5511998887777') RETURNING id")).rows[0].id;
    const conversa = (await pool.query("INSERT INTO whatsapp_conversations (conta_id, contato_id, controle, versao) VALUES ($1,$2,'automatizada',1) RETURNING id", [conta, contato])).rows[0].id;
    const aut = (await pool.query(
      `INSERT INTO whatsapp_authorizations (conta_id, contato_id, autorizado_por, telefone_exato, status, versao, politica_versao, expira_em)
         VALUES ($1,$2,'teste','+5511998887777','ativa',1,1, now() + interval '90 days') RETURNING id`, [conta, contato])).rows[0].id;
    return { contaId: conta, contatoId: contato, conversaId: conversa, autId: aut };
  }

  it("cada número só envia a própria fila", async () => {
    const chip = await segundoNumero();
    const t1 = new Falso();
    const t2 = new Falso();
    await novaSaida(pool, s, { texto: "do principal" });
    await novaSaida(pool, chip, { texto: "do chip" });
    assert.equal(await processarUmaSaida(pool, chip.contaId, t2, SEG), "enviado");
    assert.equal(await processarUmaSaida(pool, chip.contaId, t2, SEG), "vazio"); // a do principal não é dele
    assert.deepEqual(t2.enviados.map((e) => e.texto), ["do chip"]);
    assert.equal(await processarUmaSaida(pool, s.contaId, t1, SEG), "enviado");
    assert.deepEqual(t1.enviados.map((e) => e.texto), ["do principal"]);
  });

  it("bloqueio feito num número vale para o outro", async () => {
    const chip = await segundoNumero();
    // o mesmo contato tem uma conversa no chip; foi bloqueado pelo principal
    await pool.query("UPDATE whatsapp_conversations SET contato_id=$1 WHERE id=$2", [s.contatoId, chip.conversaId]);
    await pool.query("UPDATE whatsapp_authorizations SET contato_id=$1 WHERE id=$2", [s.contatoId, chip.autId]);
    await pool.query("INSERT INTO whatsapp_suppressions (conta_id, contato_id, motivo, origem) VALUES ($1,$2,'descadastro','teste')", [s.contaId, s.contatoId]);
    const t = new Falso();
    const id = await novaSaida(pool, { ...chip, contatoId: s.contatoId });
    assert.equal(await processarUmaSaida(pool, chip.contaId, t, SEG), "cancelado");
    assert.equal((await pool.query("SELECT erro FROM whatsapp_outbox WHERE id=$1", [id])).rows[0].erro, "contato_suprimido");
    assert.equal(t.enviados.length, 0);
  });

  it("limite por dia próprio do número vale só para ele", async () => {
    const chip = await segundoNumero();
    await pool.query("UPDATE whatsapp_accounts SET limites='{\"novos_contatos_dia\": 1}' WHERE id=$1", [chip.contaId]);
    const t = new Falso();
    await novaSaida(pool, chip, { primeiro: true, texto: "1º do chip" });
    assert.equal(await processarUmaSaida(pool, chip.contaId, t, SEG), "enviado");
    await pool.query("UPDATE whatsapp_outbox SET enviado_em = $1::timestamptz - interval '1 hour' WHERE status='aceita'", [SEG]);
    await novaSaida(pool, chip, { primeiro: true, texto: "2º do chip" });
    assert.equal(await processarUmaSaida(pool, chip.contaId, t, SEG), "adiado"); // limite do chip: 1 por dia
    await novaSaida(pool, s, { primeiro: true, texto: "1º do principal" });
    assert.equal(await processarUmaSaida(pool, s.contaId, new Falso(), SEG), "enviado"); // o principal segue no limite da política
  });
});

describe("dois números não se misturam", () => {
  let pool: pg.Pool;
  let s: Semente;
  let chip: number;
  before(() => { pool = poolDeTeste(); });
  after(async () => { await pool.end(); });
  beforeEach(async () => {
    s = await semear(pool);
    await pool.query("UPDATE whatsapp_accounts SET numero='5541999990001', apelido='Principal' WHERE id=$1", [s.contaId]);
    chip = (await pool.query("INSERT INTO whatsapp_accounts (estado, automacao_habilitada, apelido) VALUES ('conectando', true, 'Chip 2') RETURNING id")).rows[0].id;
  });

  it("chaves e sessão de um número nunca aparecem no outro", async () => {
    const a = await usarAuthStateNoBanco(pool, s.contaId, CHAVE);
    const b = await usarAuthStateNoBanco(pool, chip, CHAVE);
    await a.state.keys.set({ session: { "x@s.whatsapp.net": Buffer.from("do principal") } });
    await b.state.keys.set({ session: { "x@s.whatsapp.net": Buffer.from("do chip") } });
    a.state.creds.me = { id: "5541999990001:1@s.whatsapp.net" };
    await a.saveCreds();
    const a2 = await usarAuthStateNoBanco(pool, s.contaId, CHAVE);
    const b2 = await usarAuthStateNoBanco(pool, chip, CHAVE);
    assert.equal(Buffer.from((await a2.state.keys.get("session", ["x@s.whatsapp.net"]))["x@s.whatsapp.net"]).toString(), "do principal");
    assert.equal(Buffer.from((await b2.state.keys.get("session", ["x@s.whatsapp.net"]))["x@s.whatsapp.net"]).toString(), "do chip");
    assert.equal(a2.temSessaoPareada(), true);
    assert.equal(b2.temSessaoPareada(), false); // parear um não pareia o outro
    await b2.apagarTudo(); // "Parear novamente" no chip não derruba o principal
    assert.equal((await usarAuthStateNoBanco(pool, s.contaId, CHAVE)).temSessaoPareada(), true);
  });

  it("a mesma mensagem vista pelos dois números é gravada uma vez em cada, sem colidir", async () => {
    const ev = { providerMsgId: "MESMO", fromMe: false, jid: "5541988887777@s.whatsapp.net", tipoMsg: "texto", texto: "oi", origem: "tempo_real" as const, ts: SEG };
    assert.equal(await gravarEventoMensagem(pool, s.contaId, ev), true);
    assert.equal(await gravarEventoMensagem(pool, chip, ev), true);
    assert.equal(await gravarEventoMensagem(pool, chip, ev), false);
    const n = (await pool.query("SELECT conta_id FROM whatsapp_inbound_events WHERE provider_msg_id='MESMO' ORDER BY conta_id")).rows.map((r: { conta_id: number }) => r.conta_id);
    assert.deepEqual(n, [s.contaId, chip]);
  });

  it("mesmo WhatsApp pareado no segundo cartão é detectado; reconectar o próprio número não é", async () => {
    assert.equal(await cartaoComOMesmoWhatsapp(pool, chip, "5541999990001"), "Principal");
    assert.equal(await cartaoComOMesmoWhatsapp(pool, s.contaId, "5541999990001"), null); // o principal reconectando
    assert.equal(await cartaoComOMesmoWhatsapp(pool, chip, "5541999990002"), null); // outro chip de verdade
    assert.equal(await cartaoComOMesmoWhatsapp(pool, chip, null), null);
    await pool.query("UPDATE whatsapp_accounts SET estado='requer_pareamento' WHERE id=$1", [s.contaId]);
    assert.equal(await cartaoComOMesmoWhatsapp(pool, chip, "5541999990001"), null); // número movido de propósito
  });

  it("recusar o duplicado desfaz só o cartão novo; o principal segue intacto", async () => {
    const b = await usarAuthStateNoBanco(pool, chip, CHAVE);
    b.state.creds.me = { id: "5541999990001:2@s.whatsapp.net" };
    await b.saveCreds();
    const a = await usarAuthStateNoBanco(pool, s.contaId, CHAVE);
    a.state.creds.me = { id: "5541999990001:1@s.whatsapp.net" };
    await a.saveCreds();
    await recusarWhatsappDuplicado(pool, chip, "Principal");
    const c = (await pool.query("SELECT estado, numero, automacao_habilitada, motivo_pausa FROM whatsapp_accounts WHERE id=$1", [chip])).rows[0];
    assert.equal(c.estado, "requer_pareamento");
    assert.equal(c.numero, null);
    assert.equal(c.automacao_habilitada, false);
    assert.match(c.motivo_pausa, /Principal/);
    assert.equal((await pool.query("SELECT count(*)::int n FROM whatsapp_auth_state WHERE conta_id=$1", [chip])).rows[0].n, 0);
    const p = (await pool.query("SELECT estado, numero, automacao_habilitada FROM whatsapp_accounts WHERE id=$1", [s.contaId])).rows[0];
    assert.deepEqual(p, { estado: "conectado", numero: "5541999990001", automacao_habilitada: true });
    assert.equal((await usarAuthStateNoBanco(pool, s.contaId, CHAVE)).temSessaoPareada(), true);
  });

  it("os dois enviando ao mesmo tempo: cada saída sai uma vez, pelo seu número", async () => {
    const contato = (await pool.query("INSERT INTO whatsapp_contacts (telefone_e164) VALUES ('+5511998887777') RETURNING id")).rows[0].id;
    const conversa = (await pool.query("INSERT INTO whatsapp_conversations (conta_id, contato_id, controle, versao) VALUES ($1,$2,'automatizada',1) RETURNING id", [chip, contato])).rows[0].id;
    const aut = (await pool.query(
      `INSERT INTO whatsapp_authorizations (conta_id, contato_id, autorizado_por, telefone_exato, status, versao, politica_versao, expira_em)
         VALUES ($1,$2,'teste','+5511998887777','ativa',1,1, now() + interval '90 days') RETURNING id`, [chip, contato])).rows[0].id;
    await pool.query("UPDATE whatsapp_accounts SET estado='conectado' WHERE id=$1", [chip]);
    const doChip: Semente = { contaId: chip, contatoId: contato, conversaId: conversa, autId: aut };
    for (let i = 0; i < 3; i++) {
      await novaSaida(pool, s, { texto: `principal ${i}`, autoria: "operador" });
      await novaSaida(pool, doChip, { texto: `chip ${i}`, autoria: "operador" });
    }
    const t1 = new Falso();
    const t2 = new Falso();
    for (let i = 0; i < 4; i++) {
      await Promise.all([processarUmaSaida(pool, s.contaId, t1, SEG), processarUmaSaida(pool, chip, t2, SEG),
                         processarUmaSaida(pool, s.contaId, t1, SEG), processarUmaSaida(pool, chip, t2, SEG)]);
    }
    assert.deepEqual(t1.enviados.map((e) => e.texto).sort(), ["principal 0", "principal 1", "principal 2"]);
    assert.deepEqual(t2.enviados.map((e) => e.texto).sort(), ["chip 0", "chip 1", "chip 2"]);
  });
});
