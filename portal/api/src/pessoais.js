// Máscara de dado pessoal: as mesmas regras de portal/gerador/limpar_pessoais.py, portadas para JS (até 12/11/2026 o
// serviço usava padrões antigos, que deixavam passar "(62) 9 9999-1234", "zap 99999-1234",
// "CPF 529 982 247 25", RG e data de nascimento). Ordem e regras idênticas; os casos de teste são os do Python
// (tests/fixtures/pessoais/casos.json, conferidos nos dois lados por tests/test_pessoais_js.py).
//
//   CPF        3-3-3-2 dígitos com ponto, espaço, hífen ou barra (ou nada), só com dígito verificador válido -> [CPF omitido]
//   RG         "RG"/"R.G." + 7 a 10 dígitos, sem contar o dígito verificador depois do hífen (RG funcional de PM,
//              5 ou 6 dígitos, fica: "RG 812345-6")                                                         -> [RG omitido]
//   telefone   com DDD em qualquer grafia comum; sem DDD só depois de palavra de contato                    -> [telefone omitido]
//   e-mail                                                                                                 -> [e-mail omitido]
//   nascimento "nascido(a)/nasceu em/no dia/aos <data com dia>": só a data vira [data omitida]; fica a data com ano
//              anterior a 1900 (o da data ou o "de AAAA" logo depois) e a de sujeito que é instituição logo antes
//              ("a escola municipal nasceu em"); na dúvida, mascara
//
// Diferenças de motor de regex, tratadas para dar o mesmo resultado: o \b do Python (texto Unicode) considera letra
// acentuada como letra; aqui o limite de palavra é escrito com \p{L}\p{N}_ e a bandeira u. \d e \s ficam como no JS
// (dígitos 0-9; o Python também aceitaria dígitos de outros alfabetos, que não aparecem em CPF ou telefone brasileiro).

const B = "(?<![\\p{L}\\p{N}_])";   // \b antes de uma palavra, como no Python
const EMAIL = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/gu;
const CPF = /(?<![\d./-])\d{3}[.\s]?\d{3}[.\s]?\d{3}[\s./-]?\d{2}(?!\d)(?![./-]\d)/gu;
const RG = new RegExp(B + String.raw`R\.?\s?G\.?(?!\s?PM)(?:\s*(?:n[º°o]\.?|n\.\s?º|nº|número|num\.)?\s*[:\-.]?\s*)(?:[A-Z]{2}\s?-?\s?)?` +
  String.raw`(\d{1,3}(?:[.\s]?\d{3}){1,3}(?:\s?-\s?[\dXx])?|\d{5,10}(?:\s?-\s?[\dXx])?)(?![\d])`, "giu");
const DDD = "[1-9][1-9]";
const FONE = new RegExp(String.raw`\(\s?${DDD}\s?\)\s?(?:9[\s.]?)?\d{4}[\s.-]?\d{4}(?![\d])` +
  String.raw`|(?<![\d./-])${DDD}\s(?:9[\s.]?)?\d{4}-\d{4}(?![\d])`, "gu");
const CONTATO = String.raw`(?:fone|telefone|telefones|tel\.?|cel\.?|celular|whats\s?app|whats|zap|wpp|contato|contatos|ligar|ligue|liga[çc][ãa]o)`;
const FONE_CTX = new RegExp(
  String.raw`(${B}${CONTATO}\s*(?:para\s+contato\s*)?[:\-–]?\s*(?:n[º°o]\.?\s*)?)` +
  String.raw`(9[\s.]?\d{4}[\s.-]\d{4}|(?<![\d./-])${DDD}9\d{8}(?![\d./-])|(?<![\d./-])${DDD}[2-5]\d{7}(?![\d./-])` +
  String.raw`|(?!20\d\d-20\d\d)[2-5]\d{3}-\d{4})(?![\d])`, "giu");
const MES = "(?:janeiro|fevereiro|mar[çc]o|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)";
const NASC = new RegExp(
  String.raw`(${B}(?:nascid[oa]s?|nasceu)\s+(?:em|no\s+dia|aos|a)\s+)` +
  String.raw`(\d{1,2}\s?[./-]\s?\d{1,2}\s?[./-]\s?\d{2,4}|\d{1,2}[º°o]?\s+(?:dias\s+do\s+m[êe]s\s+)?de\s+${MES}\s+de\s+\d{4}` +
  String.raw`|\d{1,2}[º°o]?\s+de\s+${MES}(?!\s+de\s+\d))`, "giu");

// Igual a NAO_PESSOA do Python (\w do Python, com acento, vira [\p{L}\p{N}_])
const NAO_PESSOA = new RegExp(B + String.raw`(?:[Oo]|[Aa]|[Oo]s|[Aa]s|[Ee]ss[ea]|[Ee]st[ea]|[Nn]oss[oa])\s+(?:[Pp]rograma|[Pp]rojeto|[Mm]ovimento|[Pp]artido|[Hh]ospital|[Ee]scola|[Cc]ol[eé]gio|[Aa]ssocia[çc][ãa]o|[Ff]unda[çc][ãa]o|[Ii]nstitui[çc][ãa]o|[Uu]niversidade|[Ff]aculdade|[Ee]mpresa|[Cc]ooperativa|[Ss]indicato|[Ii]greja|[Pp]ar[óo]quia|[Cc]lube|[Jj]ornal|[Cc]idade|[Mm]unic[íi]pio|[Bb]airro|[Ff]esta|[Ff]eira|[Ee]vento|[Ss]ervi[çc]o)(?:\s+[\p{L}\p{N}_-]+){0,3}(?:\s*,\s*que)?\s*$`, "u");
const ANO_DEPOIS = new RegExp(String.raw`^[^.;]{0,60}?` + B + String.raw`de\s+(\d{4})(?!\d)`, "u");

function anoNasc(data, depois) {
  const m = data.match(/\d{4}/);
  if (m) return Number(m[0]);
  if (/\d{1,2}\s?[./-]\s?\d{1,2}\s?[./-]\s?\d{2}$/.test(data)) return null;
  const d = depois.match(ANO_DEPOIS);
  return d ? Number(d[1]) : null;
}

// A data casada em t[ini, fim) é de pessoa e de 1900 em diante (ou na dúvida)? Igual a nascimento_mascaravel().
export function nascimentoMascaravel(t, ini, fim, data) {
  const ano = anoNasc(data, t.slice(fim, fim + 80));
  if (ano !== null && ano < 1900) return false;
  return !NAO_PESSOA.test(t.slice(Math.max(0, ini - 120), ini));
}

export function cpfValido(s) {
  const d = String(s).replace(/\D/g, "");
  if (d.length !== 11 || d === d[0].repeat(11)) return false;
  for (const n of [9, 10]) {
    let soma = 0;
    for (let i = 0; i < n; i++) soma += Number(d[i]) * (n + 1 - i);
    if ((soma * 10 % 11) % 10 !== Number(d[n])) return false;
  }
  return true;
}

// Regras sobre um texto; cont recebe as contagens por tipo. Sem exceção para link (ver limparTexto).
export function aplicarRegras(t, cont = {}) {
  const mais = (k, n = 1) => { cont[k] = (cont[k] || 0) + n; };
  t = t.replace(CPF, (m) => (cpfValido(m) ? (mais("cpf"), "[CPF omitido]") : m));
  t = t.replace(RG, (m, g1) => { const n = g1.replace(/\s?-\s?[\dXx]$/, "").replace(/\D/g, "").length; return n >= 7 && n <= 10 ? (mais("rg"), "[RG omitido]") : m; });
  t = t.replace(FONE, () => (mais("telefone"), "[telefone omitido]"));
  t = t.replace(FONE_CTX, (m, g1) => (mais("telefone"), g1 + "[telefone omitido]"));
  t = t.replace(EMAIL, () => (mais("email"), "[e-mail omitido]"));
  const t0 = t;
  t = t.replace(NASC, (m, g1, g2, off) => (nascimentoMascaravel(t0, off, off + m.length, g2) ? (mais("nascimento"), g1 + "[data omitida]") : m));
  return t;
}

// Igual a limpar_texto() do Python: valor que é endereço web do próprio dado oficial (http, https, dados/) não é tocado.
export function limparTexto(t, cont = {}) {
  if (t.startsWith("http://") || t.startsWith("https://") || t.startsWith("dados/")) return t;
  return aplicarRegras(t, cont);
}
