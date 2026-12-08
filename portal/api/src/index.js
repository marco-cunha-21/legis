// Serviço do Legis (Cloudflare Worker). Hoje: receber relatos de erro. Contas: estrutura desligada (docs/portal.md).
// Nada aqui guarda IP, navegador ou identificador de quem envia. Configuração em wrangler.toml (modelo ao lado).

const LIMITES = { pagina: 300, oque: 2000, fonte: 500, corpo: 8192 };

// As mesmas regras de portal/gerador/limpar_pessoais.py (CPF com dígito verificador em qualquer grafia, RG civil,
// telefone, e-mail, data de nascimento), portadas em ./pessoais.js. Aqui sem a exceção de link do portal: o que o leitor
// escreve no relato, inclusive um endereço web, é texto dele, não link oficial, e é mascarado inteiro.
import { aplicarRegras } from "./pessoais.js";
export { cpfValido, limparTexto, aplicarRegras } from "./pessoais.js";

export function mascarar(t) {
  const cont = {};
  const texto = aplicarRegras(t, cont);
  return { texto, mascarado: Object.values(cont).some(n => n > 0) };
}

function json(corpo, status, cab) {
  return new Response(JSON.stringify(corpo), { status, headers: { "content-type": "application/json; charset=utf-8", ...cab } });
}

function cors(env, req) {
  const o = req.headers.get("origin");
  if (!o || o !== env.ORIGEM_SITE) return {};
  return { "access-control-allow-origin": o, "access-control-allow-methods": "POST, OPTIONS", "access-control-allow-headers": "content-type",
           "access-control-max-age": "86400", vary: "origin" };
}

export function validar(c) {
  const s = (v, n) => (typeof v === "string" ? v.trim() : "").slice(0, n);
  const pagina = s(c.pagina, LIMITES.pagina), oque = s(c.oque, LIMITES.oque);
  let fonte = s(c.fonte, LIMITES.fonte);
  if (!oque || oque.length < 5) return { erro: "Descreva o que está errado." };
  if (fonte) { try { const u = new URL(fonte); if (!/^https?:$/.test(u.protocol)) fonte = ""; } catch { fonte = ""; } }
  const a = mascarar(pagina), b = mascarar(oque), d = mascarar(fonte);
  return { pagina: a.texto, oque: b.texto, fonte: d.texto, mascarado: a.mascarado || b.mascarado || d.mascarado };
}

async function relato(req, env) {
  const c = cors(env, req);
  if (!c["access-control-allow-origin"]) return json({ erro: "origem não permitida" }, 403);
  if (env.RELATOS_ATIVOS !== "sim") return json({ erro: "O envio de relatos ainda não está ligado." }, 503, c);
  if (!(req.headers.get("content-type") || "").startsWith("application/json")) return json({ erro: "envie JSON" }, 415, c);
  const bruto = await req.text();
  if (bruto.length > LIMITES.corpo) return json({ erro: "relato grande demais" }, 413, c);
  // Limite de envios por janela (binding de rate limiting do Cloudflare). A chave é o endereço de rede, usado só
  // na memória do limitador durante a janela; não vai para o banco nem para log.
  if (env.LIMITE) {
    const { success } = await env.LIMITE.limit({ key: req.headers.get("cf-connecting-ip") || "?" });
    if (!success) return json({ erro: "Muitos envios seguidos. Tente de novo em um minuto." }, 429, c);
  }
  let corpo;
  try { corpo = JSON.parse(bruto); } catch { return json({ erro: "JSON inválido" }, 400, c); }
  const v = validar(corpo || {});
  if (v.erro) return json(v, 422, c);
  const id = crypto.randomUUID(), em = new Date().toISOString();
  await env.DB.prepare("INSERT INTO relatos (id, recebido_em, pagina, oque, fonte, mascarado) VALUES (?, ?, ?, ?, ?, ?)")
    .bind(id, em, v.pagina, v.oque, v.fonte, v.mascarado ? 1 : 0).run();
  return json({ ok: true, id, mascarado: v.mascarado }, 201, c);
}

export default {
  async fetch(req, env) {
    const u = new URL(req.url);
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: cors(env, req) });
    if (u.pathname === "/api/saude") return json({ ok: true, relatos: env.RELATOS_ATIVOS === "sim", contas: env.CONTAS_ATIVAS === "sim" }, 200);
    if (u.pathname === "/api/relato" && req.method === "POST") return relato(req, env);
    if (u.pathname.startsWith("/api/conta")) {
      // Contas (seguir uma câmara, um parlamentar, uma PEC e receber aviso): desenho em docs/portal.md.
      // Fica desligado até a decisão do provedor de login; nunca guardamos senha.
      return json({ erro: "Contas ainda não existem no Legis." }, 501);
    }
    return json({ erro: "não encontrado" }, 404);
  },
};
