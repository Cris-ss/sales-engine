import assert from "node:assert/strict";
import { beforeEach, describe, it } from "node:test";
import { esquecerVersaoWhatsappWeb, versaoWhatsappWeb } from "../src/baileys.js";

describe("versão do WhatsApp Web anunciada na conexão", () => {
  beforeEach(() => esquecerVersaoWhatsappWeb());

  it("busca a atual e reaproveita por 6 h", async () => {
    let buscas = 0;
    const buscar = async () => { buscas++; return { version: [2, 3000, 1056715197], isLatest: true }; };
    assert.deepEqual(await versaoWhatsappWeb(buscar as never, 0), [2, 3000, 1056715197]);
    assert.deepEqual(await versaoWhatsappWeb(buscar as never, 5 * 3600_000), [2, 3000, 1056715197]);
    assert.equal(buscas, 1);
    await versaoWhatsappWeb(buscar as never, 7 * 3600_000);
    assert.equal(buscas, 2);
  });

  it("depois de um 405 (esquecer) busca de novo na próxima conexão", async () => {
    let buscas = 0;
    const buscar = async () => { buscas++; return { version: [2, 3000, 1], isLatest: true }; };
    await versaoWhatsappWeb(buscar as never, 0);
    esquecerVersaoWhatsappWeb();
    await versaoWhatsappWeb(buscar as never, 1000);
    assert.equal(buscas, 2);
  });

  it("se a busca falhar, deixa o Baileys usar a versão padrão (undefined) sem derrubar a conexão", async () => {
    const falha = async () => ({ version: [2, 3000, 0], isLatest: false, error: { message: "offline" } });
    assert.equal(await versaoWhatsappWeb(falha as never, 0), undefined);
    const explode = async () => { throw new Error("rede"); };
    assert.equal(await versaoWhatsappWeb(explode as never, 0), undefined);
  });
});
