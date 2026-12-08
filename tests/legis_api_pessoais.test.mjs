// portal/api: as regras de dado pessoal são as de portal/gerador/limpar_pessoais.py, com os mesmos casos.
// Rodado por tests/test_pessoais_js.py (node --test). Casos: tests/fixtures/pessoais/casos.json, tirados de
// tests/test_limpar_pessoais.py.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import api, { mascarar, limparTexto, cpfValido, validar } from "../portal/api/src/index.js";

const casos = JSON.parse(readFileSync(fileURLToPath(new URL("./fixtures/pessoais/casos.json", import.meta.url)), "utf8"));

test("dígito verificador do CPF", () => {
  assert.ok(cpfValido("529.982.247-25") && cpfValido("52998224725"));
  assert.ok(!cpfValido("52998224724") && !cpfValido("11111111111"));
});

test("mascara as mesmas grafias que o Python (CPF, RG, telefone, e-mail, nascimento)", () => {
  for (const [t, esperado] of [...casos.mascara, ...casos.compostos]) assert.equal(limparTexto(t), esperado, t);
});

test("não mascara número que não é dado pessoal", () => {
  for (const t of casos.fica) assert.equal(limparTexto(t), t, t);
});

test("idempotente", () => {
  for (const [, esperado] of casos.mascara) assert.equal(limparTexto(esperado), esperado);
});

test("relato: o texto do leitor é mascarado inteiro, inclusive link", () => {
  const r = mascarar("veja https://x.leg.br/?cpf=52998224725 ou me chame no zap 99999-1234");
  assert.equal(r.texto, "veja https://x.leg.br/?cpf=[CPF omitido] ou me chame no zap [telefone omitido]");
  assert.equal(r.mascarado, true);
  assert.equal(mascarar("Lei 14.133 de 2021, artigo 75").mascarado, false);
  const v = validar({ oque: "fone (62) 9 9999-1234, RG 31.415.926-5, nascida em 3 de março de 2008" });
  assert.equal(v.oque, "fone [telefone omitido], [RG omitido], nascida em [data omitida]");
  assert.equal(v.mascarado, true);
});

test("relato gravado sem as grafias que escapavam", async () => {
  const linhas = [];
  const DB = { prepare: (sql) => ({ bind: (...v) => ({ run: async () => { linhas.push(v); return {}; } }) }) };
  const req = new Request("https://api.exemplo.org/api/relato", { method: "POST",
    headers: { origin: "https://legis.exemplo.org", "content-type": "application/json" },
    body: JSON.stringify({ oque: "erro no placar; meu zap 99999-1234 e CPF 529 982 247 25" }) });
  const r = await api.fetch(req, { ORIGEM_SITE: "https://legis.exemplo.org", DB, RELATOS_ATIVOS: "sim" });
  assert.equal(r.status, 201);
  const g = JSON.stringify(linhas[0]);
  assert.ok(!g.includes("99999-1234") && !g.includes("529 982 247 25"), g);
});
