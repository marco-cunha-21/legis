// Roda o Worker localmente em Node (sem Cloudflare), com banco em memória, para teste de ponta a ponta.
// Uso: node servidor-local.mjs <porta> <origem do site>
import http from "node:http";
import api from "../src/index.js";
const [porta, origem] = process.argv.slice(2);
const linhas = [];
const DB = { prepare: (sql) => ({ bind: (...v) => ({ run: async () => { linhas.push(v); return {}; } }) }) };
const env = { ORIGEM_SITE: origem, RELATOS_ATIVOS: "sim", DB };
http.createServer(async (q, s) => {
  if (q.url === "/__gravados") { s.writeHead(200, { "content-type": "application/json" }); return s.end(JSON.stringify(linhas)); }
  const corpo = await new Promise((ok) => { let b = ""; q.on("data", (c) => (b += c)); q.on("end", () => ok(b)); });
  const req = new Request(`http://127.0.0.1:${porta}${q.url}`, { method: q.method, headers: q.headers, body: ["GET", "HEAD", "OPTIONS"].includes(q.method) ? undefined : corpo });
  const r = await api.fetch(req, env);
  s.writeHead(r.status, Object.fromEntries(r.headers)); s.end(await r.text());
}).listen(+porta, "127.0.0.1", () => console.log("api local em", porta));
