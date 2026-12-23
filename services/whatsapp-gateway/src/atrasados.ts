/**
 * Mensagens que chegaram com o sistema desligado: o WhatsApp as entrega em lotes de 100 e só manda o próximo se pedirem.
 * O Baileys pede apenas o primeiro. Com mais de 100 itens acumulados (um fim de semana parado) o resto nunca vinha, e as
 * mensagens AO VIVO ficavam presas atrás dele: o número enviava, mas não recebia nada.
 */
const LOTE = 100;
const SILENCIO_MS = 2_000;
const PEDIDOS_SEM_RESPOSTA = 5;

interface Soquete {
  ws: { on(evento: string, f: (no: { attrs?: Record<string, string> }) => void): unknown };
  sendNode(no: { tag: string; attrs: Record<string, string>; content?: unknown }): Promise<void>;
}

/** Acompanha a entrega dos atrasados e pede o próximo lote sempre que o atual termina. Devolve como parar. */
export function pedirTodosOsAtrasados(sock: Soquete, avisar: (texto: string) => void, silencioMs = SILENCIO_MS): () => void {
  let timer: NodeJS.Timeout | null = null;
  let recebidos = 0, noLote = 0, vazios = 0, ativo = false;
  const parar = () => { ativo = false; if (timer) clearTimeout(timer); timer = null; };
  const esperar = () => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      if (!ativo) return;
      vazios = noLote ? 0 : vazios + 1;
      noLote = 0;
      if (vazios >= PEDIDOS_SEM_RESPOSTA) {
        parar();
        avisar(`o WhatsApp parou de entregar as mensagens atrasadas depois de ${recebidos} itens, sem dizer que acabou.`);
        return;
      }
      sock.sendNode({ tag: "ib", attrs: {}, content: [{ tag: "offline_batch", attrs: { count: String(LOTE) } }] }).then(esperar, parar);
    }, silencioMs);
  };
  sock.ws.on("CB:ib,,offline_preview", () => { ativo = true; recebidos = noLote = vazios = 0; esperar(); }); // o 1º lote o Baileys já pede
  for (const tipo of ["message", "receipt", "notification", "call"]) {
    sock.ws.on(`CB:${tipo}`, (no) => {
      if (!ativo || !no.attrs?.offline) return;
      recebidos++; noLote++;
      esperar();
    });
  }
  sock.ws.on("CB:ib,,offline", () => {
    if (ativo && recebidos > LOTE) avisar(`${recebidos} itens atrasados recebidos (chegaram com o sistema desligado).`);
    parar();
  });
  return parar;
}
