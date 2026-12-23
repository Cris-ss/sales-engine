import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { it } from "node:test";
import { pedirTodosOsAtrasados } from "../src/atrasados.js";

const dormir = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Servidor falso: entrega 100 por pedido e só avisa "offline" quando o acúmulo acaba. */
function servidor(total: number, avisaFim = true) {
  const ws = new EventEmitter();
  const s = { pedidos: 0, avisos: [] as string[], ws };
  let restam = total;
  const lote = () => {
    for (let i = 0; i < 100 && restam > 0; i++, restam--) ws.emit(i % 2 ? "CB:receipt" : "CB:message", { attrs: { offline: "1" } });
    if (!restam && avisaFim) ws.emit("CB:ib,,offline", {});
  };
  pedirTodosOsAtrasados({ ws, sendNode: async () => { s.pedidos++; lote(); } }, (t) => s.avisos.push(t), 5);
  ws.emit("CB:ib,,offline_preview", {});
  lote(); // o primeiro lote é pedido pelo Baileys
  return s;
}

it("atrasados: pede os lotes seguintes até o WhatsApp dizer que acabou", async () => {
  const s = servidor(350);
  await dormir(150);
  assert.equal(s.pedidos, 3);
  assert.match(s.avisos[0], /^350 itens/);
});

it("atrasados: acúmulo pequeno não gera pedido extra", async () => {
  const s = servidor(40);
  await dormir(60);
  assert.equal(s.pedidos, 0);
  assert.deepEqual(s.avisos, []);
});

it("atrasados: servidor mudo não gera pedidos sem fim", async () => {
  const s = servidor(100, false);
  await dormir(250);
  assert.ok(s.pedidos <= 6);
  assert.match(s.avisos[0], /parou de entregar/);
});
