import assert from "node:assert/strict";
import { describe, it } from "node:test";
import pg from "pg";
import { AvisoDeQueda, ehQuedaDoBanco, esperarBanco } from "../src/db.js";

describe("queda do banco não enche o log nem derruba o gateway", () => {
  it("uma hora caído vira poucas linhas, e avisa quando volta", () => {
    let t = 0;
    const linhas: string[] = [];
    const a = new AvisoDeQueda((l) => linhas.push(l), () => t, 300_000);
    a.funcionou(); // sem queda: nada
    for (let i = 0; i < 600; i++) { a.falhou(new Error("Connection terminated unexpectedly")); t += 6000; }
    a.funcionou();
    assert.match(linhas[0], /conexão com o banco caiu/);
    assert.equal(linhas.filter((l) => l.includes("ainda fora")).length, 11); // antes: 600 linhas
    assert.match(linhas.at(-1)!, /voltou depois de 3600 s \(600 tentativas\)/);
    assert.equal(linhas.length, 13);
  });

  it("reconhece erro de conexão e não confunde com erro de SQL", () => {
    const recusado = Object.assign(new Error("connect ECONNREFUSED 127.0.0.1:5434"), { code: "ECONNREFUSED" });
    assert.equal(ehQuedaDoBanco(recusado), true);
    assert.equal(ehQuedaDoBanco(new AggregateError([recusado], "")), true);
    assert.equal(ehQuedaDoBanco(new Error("Connection terminated unexpectedly")), true);
    assert.equal(ehQuedaDoBanco(Object.assign(new Error('relation "x" does not exist'), { code: "42P01" })), false);
  });

  it("sobe com o banco fora e espera, em vez de sair (antes: falha fatal e o PM2 reiniciando em loop)", async () => {
    let falhas = 0;
    const pool = { query: async () => { if (falhas++ < 3) throw new Error("Connection terminated unexpectedly"); return { rows: [] }; } } as unknown as pg.Pool;
    const linhas: string[] = [];
    await esperarBanco(pool, new AvisoDeQueda((l) => linhas.push(l)), 1);
    assert.equal(falhas, 4);
    assert.equal(linhas.length, 2); // caiu + voltou
    assert.match(linhas[1], /voltou/);
  });
});
