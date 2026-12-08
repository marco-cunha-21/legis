import { test } from "node:test";
import assert from "node:assert/strict";
import api, { mascarar, validar } from "../src/index.js";

const ORIGEM = "https://legis.exemplo.org";
function bancoFalso() {
  const linhas = [];
  return { linhas, prepare: (sql) => ({ bind: (...v) => ({ run: async () => { linhas.push({ sql, v }); return {}; } }) }) };
}
const pedir = (corpo, { origem = ORIGEM, tipo = "application/json" } = {}) => new Request("https://api.exemplo.org/api/relato",
  { method: "POST", headers: { origin: origem, "content-type": tipo, "cf-connecting-ip": "203.0.113.9" }, body: typeof corpo === "string" ? corpo : JSON.stringify(corpo) });

test("mascara e-mail, CPF e telefone", () => {
  const r = mascarar("fale com joao@ex.com, CPF 123.456.789-09, tel (62) 99999-1234");
  assert.equal(r.texto, "fale com [e-mail omitido], CPF [CPF omitido], tel [telefone omitido]");
  assert.equal(r.mascarado, true);
  assert.equal(mascarar("Lei 14.133 de 2021, artigo 75").mascarado, false);
});

test("valida tamanho e link", () => {
  assert.ok(validar({ oque: "" }).erro);
  const v = validar({ oque: "placar errado", fonte: "javascript:alert(1)", pagina: "x".repeat(999) });
  assert.equal(v.fonte, ""); assert.equal(v.pagina.length, 300);
});

test("desligado responde 503 e não grava", async () => {
  const DB = bancoFalso();
  const r = await api.fetch(pedir({ oque: "placar errado" }), { ORIGEM_SITE: ORIGEM, DB });
  assert.equal(r.status, 503); assert.equal(DB.linhas.length, 0);
});

test("ligado grava sem IP e com dado pessoal mascarado", async () => {
  const DB = bancoFalso();
  const r = await api.fetch(pedir({ pagina: "#/lugar/GO", oque: "o placar está errado, me liga 62 99999-1234", fonte: "https://sapl.x.leg.br/a" }),
    { ORIGEM_SITE: ORIGEM, DB, RELATOS_ATIVOS: "sim" });
  assert.equal(r.status, 201);
  assert.equal(DB.linhas.length, 1);
  const gravado = JSON.stringify(DB.linhas[0].v);
  assert.ok(!gravado.includes("203.0.113.9"), "o IP não pode ir para o banco");
  assert.ok(gravado.includes("[telefone omitido]") && !gravado.includes("99999-1234"));
});

test("origem de fora é recusada", async () => {
  const r = await api.fetch(pedir({ oque: "x x x x x" }, { origem: "https://outro.site" }), { ORIGEM_SITE: ORIGEM, DB: bancoFalso(), RELATOS_ATIVOS: "sim" });
  assert.equal(r.status, 403);
});

test("limite de envios", async () => {
  const LIMITE = { limit: async () => ({ success: false }) };
  const r = await api.fetch(pedir({ oque: "placar errado" }), { ORIGEM_SITE: ORIGEM, DB: bancoFalso(), RELATOS_ATIVOS: "sim", LIMITE });
  assert.equal(r.status, 429);
});

test("contas não existem ainda", async () => {
  const r = await api.fetch(new Request("https://api.exemplo.org/api/conta/entrar", { method: "POST" }), {});
  assert.equal(r.status, 501);
});
