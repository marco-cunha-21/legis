#!/usr/bin/env python3
"""Página do benchmark do Senado, gerada de dados/senado/benchmark.json.

Uso: pesquisa/scripts/pagina_benchmark_senado.py <benchmark.json> <dir de transcrições> <saida.html>

A página compara o Whisper puro com a versão com lista de nomes nos mesmos
trechos (pareado) e lista as janelas que a versão com lista não transcreveu e
a sem lista transcreveu. Não publica nada: escreve um HTML local.
"""
import argparse
import json
from pathlib import Path

_ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
_ap.add_argument("benchmark", type=Path, help="benchmark.json")
_ap.add_argument("transcricoes", type=Path, nargs="?", help="pasta das transcrições, para listar as janelas perdidas")
_ap.add_argument("saida", type=Path, nargs="?", default=Path("pagina-benchmark-senado.html"))
def _soma(v):
    ms = [q[v] for q in par]
    ref = sum(m["palavras_referencia"] for m in ms) or 1
    ids = enc = mais = 0
    for m in ms:
        rp = (m.get("resolucao") or {}).get("padrao") or {}
        ids += len(rp.get("ids_referencia") or []); enc += len(rp.get("encontrados") or []); mais += len(rp.get("a_mais") or [])
    nr = sum(m["nomes_na_referencia"] for m in ms)
    return {"palavras_referencia": ref, "substituicoes": sum(m["substituicoes"] for m in ms),
            "remocoes": sum(m["remocoes"] for m in ms), "insercoes": sum(m["insercoes"] for m in ms),
            "nomes_na_referencia": nr, "nomes_acertados": sum(m["nomes_acertados"] for m in ms),
            "parlamentares": ids, "encontrados": enc, "a_mais": mais}

HTML = r"""<title>Benchmark do Senado</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Schibsted+Grotesk:wght@400..800&family=Literata:opsz,wght@7..72,400..600&display=swap">
<style>
/* Layout: a pergunta e os dois sistemas lado a lado; o gráfico por trecho como peça central; o que o teste revelou; método e limites. */
:root{
  --papel:#fcfcfb;--concreto:#ebebe7;--concreto-2:#e1e1dc;--tinta:#141619;--grafite:#555a62;--fio:#d8d8d3;
  --senado:#1d4f9f;--puro:#9a9ea5;--bom:#16875a;--ruim:#d0442d;
  --sans:"Schibsted Grotesk",ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;
  --serif:"Literata",Georgia,serif;
}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){
  --papel:#16181b;--concreto:#1f2226;--concreto-2:#272a2f;--tinta:#eceeef;--grafite:#a3a8af;--fio:#33373d;
  --senado:#86a9ee;--puro:#6c7178;--bom:#3fbf85;--ruim:#f0705c;color-scheme:dark}}
:root[data-theme=dark]{--papel:#16181b;--concreto:#1f2226;--concreto-2:#272a2f;--tinta:#eceeef;--grafite:#a3a8af;--fio:#33373d;
  --senado:#86a9ee;--puro:#6c7178;--bom:#3fbf85;--ruim:#f0705c;color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:var(--papel);color:var(--tinta);font:15.5px/1.55 var(--sans)}
a{color:var(--senado)}
.wrap{max-width:1000px;margin:0 auto;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px));padding-block:30px 70px}
h1{font:600 clamp(1.7rem,4.2vw,2.5rem)/1.12 var(--serif);margin:0 0 12px;text-wrap:balance;max-width:24ch}
h2{font:600 1.3rem/1.25 var(--serif);margin:42px 0 10px;text-wrap:balance}
.lead{font:400 1.08rem/1.6 var(--serif);max-width:66ch;margin:0 0 26px}
.tabela{overflow-x:auto;margin:0 0 8px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:9px 10px;border-bottom:1px solid var(--fio);text-align:right;vertical-align:baseline}
th:first-child,td:first-child{text-align:left}
thead th{font-size:.82rem;color:var(--grafite);font-weight:600}
thead th.nosso{color:var(--senado)}
td.nosso{font-weight:700}
td .d{font-size:.8rem;font-weight:600;margin-left:6px}
.melhor{color:var(--bom)}.pior{color:var(--ruim)}
.nota{color:var(--grafite);font-size:.88rem;max-width:72ch}
.legenda{display:flex;gap:18px;flex-wrap:wrap;font-size:.85rem;color:var(--grafite);margin:6px 0 10px}
.legenda i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px;vertical-align:-1px}
.grafico{overflow-x:auto}
svg text{fill:var(--tinta)}
.achados{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr))}
.achado{border:1px solid var(--fio);border-radius:10px;padding:14px 16px;background:var(--papel)}
.achado.alerta{border-color:var(--ruim)}
.achado h3{font:600 1rem/1.3 var(--sans);margin:0 0 6px}
.achado p{margin:0;font-size:.93rem}
ul.limites{padding-left:20px;max-width:72ch}
ul.limites li{margin:6px 0}
.lista-q td{font-size:.9rem}
.lista-q td.s{min-width:9em}
@media (max-width:600px){.lista-q .col-sessao{display:none}}
.lista-q td.s{color:var(--grafite);text-align:left}
code{overflow-wrap:anywhere;font-size:.85em;background:var(--concreto);padding:1px 5px;border-radius:4px}
</style>

<div class="wrap">
  <h1>Quanto erra a transcrição automática, medida contra os taquígrafos do Senado?</h1>
  <p class="lead" id="lead"></p>

  <div class="tabela"><table id="placar"><thead><tr id="cab"></tr></thead><tbody></tbody></table></div>
  <p class="nota" id="nota-placar"></p>

  <h2>Trecho por trecho</h2>
  <p class="nota">Erro por palavra em cada trecho de 4 minutos. Cada linha é um trecho de sessão sorteado; a linha liga o Whisper puro à versão com a lista de senadores.</p>
  <div class="legenda"><span><i style="background:var(--puro)"></i>Whisper puro</span><span><i style="background:var(--senado)"></i>Com a lista de senadores</span></div>
  <div class="grafico" id="grafico"></div>

  <h2>O que o teste revelou</h2>
  <div class="achados" id="achados"></div>

  <h2>Como foi medido</h2>
  <ul class="limites">
    <li><strong>Referência humana.</strong> As notas taquigráficas que o Senado publica nos dados abertos (<code>/dadosabertos/taquigrafia/notas/sessao/{id}</code>), divididas em trechos de cerca de 4 minutos, cada um com o áudio oficial do mesmo trecho. Nenhum texto foi escrito ou corrigido por nós.</li>
    <li><strong>Amostra.</strong> 4 trechos por sessão, das 6 sessões mais recentes com discurso registrado, sorteados com semente fixa entre os trechos com pelo menos 120 palavras faladas. Qualquer pessoa refaz o sorteio.</li>
    <li><strong>Quatro versões, mesmo modelo.</strong> Whisper large-v3 em todas. (1) Whisper puro. (2) Com os nomes dos 81 senadores em exercício como vocabulário prioritário (o parâmetro <code>hotwords</code>). (3) A mesma lista, com recuperação: onde há fala sem transcrição por 10 segundos ou mais, o trecho é decodificado de novo sem a lista. (4) Em vez dos 81 nomes, o vocabulário da própria sessão, publicado pelo Senado antes de ela começar (inscritos para falar e siglas da pauta), também com recuperação. Em todas, cada nome ouvido passa pelo mesmo resolvedor do cadastro.</li>
    <li><strong>Leitor da taquigrafia corrigido em 06/11.</strong> O cabeçalho de quem faz um aparte vinha em caixa mista e entrava no texto como se fosse fala. As quatro versões foram medidas de novo, juntas, depois da correção.</li>
    <li><strong>Fronteira dos trechos.</strong> Os taquígrafos dividem o texto pelo sentido, não pelo relógio. Cada trecho é comparado contra o texto dele e dos dois vizinhos, entre a primeira e a última sequência de 5 palavras idênticas. O que fica fora é contado à parte, não descartado.</li>
    <li><strong>Áudio sem taquigrafia.</strong> Trecho em que a própria taquigrafia registra vídeo ou hino exibido sai do número principal e aparece em "todos os trechos".</li>
  </ul>
  <h2>Limites</h2>
  <ul class="limites">
    <li>A taquigrafia é texto editado: tira hesitação e repetição. Parte do que aparece como "palavra perdida" ou "palavra a mais" é o taquígrafo limpando a fala, não o sistema errando. O número superestima o erro.</li>
    <li>O Senado é mais fácil que uma câmara municipal: microfone melhor, fala mais formal, nomes conhecidos. Este resultado é teto para as câmaras, não estimativa delas.</li>
    <li>"Senador reconhecido" mede menções no discurso, não quem está falando. Quem está falando foi medido à parte, em dois blocos de 12 trechos seguidos: o que o sistema publicaria acertou 32 de 32 palavras, mas cobre 0,3% da fala; o restante fica como desconhecido.</li>
    <li><strong>Correção pelo som: ainda não é resultado.</strong> A regra de sigla foi escrita depois de vermos os erros destes mesmos trechos, e quase todo o ganho vem de uma única sessão (a de homenagem à ESCS e à FEPECS); sem ela, a diferença no erro por palavra é nula. As trocas conferidas pela posição estão certas (21 de 21). No teste às cegas, em 31 trechos de 9 sessões que não estão aqui, ela errou 6 de 21 trocas, todas do mesmo jeito: o nome de uma convidada virou o de um senador de nome parecido. Por isso ela não entra no que o site publica.</li>
    <li><strong>Nome inventado.</strong> Com o vocabulário da sessão, num trecho o modelo escreveu a lista de inscritos como se fosse fala, sem ninguém ter dito. O número de erro quase não registra isso (são cinco palavras). O sistema agora marca esse caso e não publica o nome.</li>
  </ul>

  <h2>Os trechos</h2>
  <div class="tabela"><table class="lista-q" id="lista"><thead><tr><th>Trecho</th><th class="col-sessao">Sessão</th><th>Palavras</th><th>Whisper puro</th><th class="nosso">Com a lista</th><th>Nomes perdidos</th></tr></thead><tbody></tbody></table></div>
  <p class="nota" id="medido"></p>
</div>

<script>
const D = __DADOS__;
const pct = (x, c=1) => x == null ? "–" : (100*x).toLocaleString("pt-BR",{minimumFractionDigits:c,maximumFractionDigits:c}) + "%";
const A = D.agregado, P = A.semprompt && A.semprompt.principal, H = A.hotwords && A.hotwords.principal;
const temH = !!H;
const resol = (x, pol) => { if (!x) return null; if (x["resolucao_" + pol]) return x["resolucao_" + pol];
  if (pol === "padrao" && x.recall_parlamentar != null) return {recall: x.recall_parlamentar, a_mais: x.parlamentares_a_mais, a_revisar: x.parlamentares_a_revisar};
  return null; };
const curto = s => s.replace("Sessão ","").replace("Deliberativa Ordinária","Deliberativa").replace(/ de 20\d\d$/,"").replace(" de setembro","/set").replace(" de outubro","/out").replace(" de novembro","/nov");

document.getElementById("lead").textContent =
  `O Senado publica, junto com o áudio oficial de cada trecho de sessão, o texto dos seus taquígrafos. Usamos esse trabalho como referência humana para medir a transcrição automática em várias configurações, do Whisper puro ao vocabulário tirado da própria sessão. ${P ? P.quartos : 0} trechos de 4 minutos, ${P ? P.palavras_referencia.toLocaleString("pt-BR") : 0} palavras.`;

const PR = D.pareado, PS = PR && PR.semprompt, PH = PR && PR.hotwords;
const tx = (m, k) => m ? m[k]/m.palavras_referencia : null;
const wer = m => m ? (m.substituicoes+m.remocoes+m.insercoes)/m.palavras_referencia : null;
const fr = (a,b) => b ? a/b : null;
const VS = PR ? PR.vieses : [];
// a coluna "todos os trechos" só aparece quando o pareado é um recorte menor
const TODOS = !(PR && P && PR.n === P.quartos);
document.getElementById("cab").innerHTML = `<th></th>` + (TODOS ? `<th>Whisper puro<br><small>${P ? P.quartos : 0} trechos</small></th>` : "") +
  VS.map((v, k) => `<th class="${k ? "nosso" : ""}">${v.nome}<br><small>${PR.n} trechos</small></th>`).join("");
const fracao = (a,b) => b ? `${a} de ${b}` : "–";
const rp = resol(P,"padrao");
function linha(rotulo, t, f, menorMelhor=true, fmt=pct, contagem=false){
  const base = VS.length ? f(VS[0]) : null;
  const cel = VS.map((v, k) => {
    const x = f(v);
    let d = "";
    // só marca diferença que aparece na casa decimal mostrada (0,1 ponto): uma palavra a mais por re-ancoragem não é "melhor"
    if (k && !contagem && x != null && base != null && Math.abs(x-base) >= 0.0005) {
      const melhor = menorMelhor ? x < base : x > base;
      d = `<span class="d ${melhor ? "melhor" : "pior"}">${melhor ? "melhor" : "pior"}</span>`;
    }
    return `<td class="${k ? "nosso" : ""}">${contagem ? x : fmt(x)}${d}</td>`;
  }).join("");
  return `<tr><td>${rotulo}</td>${TODOS ? `<td>${fmt(t)}</td>` : ""}${cel}</tr>`;
}
const num = x => x == null ? "–" : String(x);
document.querySelector("#placar tbody").innerHTML = [
  linha("Erro por palavra (WER)", P && P.wer, wer),
  linha("Palavra trocada", P && P.taxa_substituicao, m => tx(m,"substituicoes")),
  linha("Palavra perdida", P && P.taxa_remocao, m => tx(m,"remocoes")),
  linha("Palavra a mais", P && P.taxa_insercao, m => tx(m,"insercoes")),
  linha("Nome de senador com a grafia certa", P && P.recall_nomes, m => fracao(m.nomes_acertados, m.nomes_na_referencia), false, pct, true),
  linha("Senador citado e reconhecido", rp && rp.recall, m => fracao(m.encontrados, m.parlamentares), false, pct, true),
  linha("Senador reconhecido só por erro da transcrição", rp && rp.a_mais, m => m.a_mais, true, num),
].join("");
document.getElementById("nota-placar").textContent = P ?
  `${TODOS ? "A primeira coluna é o Whisper puro em todos os trechos medidos. As outras comparam" : "As colunas comparam"} as configurações nos mesmos ${PR ? PR.n : 0} trechos (os que têm todas transcritas, fora o do vídeo); "melhor" e "pior" são em relação ao Whisper puro nesses mesmos trechos. Nomes aparecem como contagem, não porcentagem, porque são poucos. Com o trecho em que o Senado exibiu um vídeo, o erro do Whisper puro sobe para ${pct(A.semprompt.todos.wer)}. Mediana por trecho: ${pct(P.wer_mediana_por_quarto)}.` : "";

// gráfico
(function(){
  const qs = D.quartos.filter(q => q.semprompt).sort((a,b) => a.semprompt.wer - b.semprompt.wer);
  const W = 760, esq = 210, dir = 40, alt = 22, topo = 26, H_ = topo + qs.length*alt + 28;
  const max = Math.min(0.7, Math.max(0.2, ...qs.flatMap(q => [q.semprompt.wer, q.hotwords ? q.hotwords.wer : 0])));
  const X = v => esq + Math.min(v, max)/max*(W-esq-dir);
  const passos = []; for (let v = 0; v <= max + 1e-9; v += 0.05) passos.push(v);
  let s = `<svg viewBox="0 0 ${W} ${H_}" width="100%" role="img" aria-label="Erro por palavra por trecho, Whisper puro e com a lista de senadores" style="min-width:560px;font-family:var(--sans)">`;
  passos.forEach(v => { s += `<line x1="${X(v)}" x2="${X(v)}" y1="${topo-8}" y2="${H_-22}" stroke="var(--fio)"/><text x="${X(v)}" y="${H_-6}" font-size="11" text-anchor="middle" fill="var(--grafite)">${Math.round(v*100)}%</text>`; });
  qs.forEach((q,i) => {
    const y = topo + i*alt + alt/2;
    const a = q.semprompt.wer, b = q.hotwords ? q.hotwords.wer : null;
    const rot = (q.semprompt.audio_sem_taquigrafia ? "◦ " : "") + curto(q.sessao) + " · " + q.quarto.slice(1);
    s += `<text x="${esq-10}" y="${y+4}" font-size="11.5" text-anchor="end" fill="var(--grafite)">${rot}</text>`;
    if (b != null) s += `<line x1="${X(a)}" x2="${X(b)}" y1="${y}" y2="${y}" stroke="var(--grafite)" stroke-width="1.5" opacity=".5"/>`;
    s += `<circle cx="${X(a)}" cy="${y}" r="5" fill="var(--puro)"><title>Whisper puro: ${pct(a)}</title></circle>`;
    if (b != null) s += `<circle cx="${X(b)}" cy="${y}" r="5" fill="var(--senado)"><title>Com a lista: ${pct(b)}</title></circle>`;
  });
  s += `</svg>`;
  document.getElementById("grafico").innerHTML = s;
})();

// achados
(function(){
  const cont = {}, contE = {};
  const ep0 = resol(P,"estrito"), pp0 = resol(P,"padrao");
  const comparado = ep0 && pp0 ? ` No texto correto dos taquígrafos, a regra atual reconhece ${pp0.a_revisar} senadores sem o nome completo citado; a regra estrita (nome de uma palavra só depois de "senador", "presidente" etc.) reconhece ${ep0.a_revisar}, e acerta ${pct(ep0.recall,0)} dos senadores citados, contra ${pct(pp0.recall,0)} da atual.` : "";
  const L = D.lacunas || [], perdidasL = L.reduce((a,x)=>a+x.palavras_sem_lista,0), qL = new Set(L.map(x=>x.quarto)).size;
  const fmtS = x => { const m = Math.floor(x/60), s = Math.round(x%60); return `${m}:${String(s).padStart(2,"0")}`; };
  const exemplos = L.slice(0,3).map(x => `${x.quarto.slice(1)}, de ${fmtS(x.de)} a ${fmtS(x.ate)}`).join("; ");
  const itens = [
    ...(PR && L.length ? [{alerta:true, t:"A lista de nomes apaga trechos inteiros de fala", p:`Com os 81 nomes como vocabulário prioritário, a transcrição pulou ${L.length} janelas de fala clara em ${qL} dos ${PR.n} trechos comparados, ${perdidasL} palavras que a versão sem lista transcreveu (${exemplos}). Palavras perdidas foram de ${PS.remocoes} para ${PH.remocoes}. Nenhum segmento sai marcado como suspeito, porque o que falta não gera segmento: o detector do sistema não tem como ver isso. É o mesmo sintoma que já apareceu no projeto (um viés que sobe as palavras perdidas sem aviso), agora com o lugar exato para ouvir. A causa ainda não foi isolada. ${(()=>{const ses=[...new Set(L.map(x=>(D.quartos.find(q=>q.quarto===x.quarto)||{}).sessao))];const esp=ses.every(t=>/Especial/.test(t||""));return esp?`Todos os trechos com janela pulada são de sessões especiais (${ses.map(curto).join(", ")}); nos outros ${PR.n-qL} trechos comparados, nenhuma.`:`Trechos afetados: ${ses.map(curto).join(", ")}.`})()}`}] : []),
    {alerta:true, t:"Um defeito grave, achado antes de publicar", p:`Na regra atual, um nome de uma palavra só casa com o senador que tem esse primeiro nome: "São Paulo" vira um senador de prenome Paulo, e o nome de uma pessoa citada vira outro senador.${comparado} Nas câmaras, esse erro aconteceria com nomes de rua. A correção será medida antes de entrar no sistema.`},
    {t:"A fronteira dos trechos enganava a medida", p:"Com a comparação ingênua, o erro médio do Whisper puro dava 24%. Lendo os casos, a transcrição estava certa: o taquígrafo tinha escrito a frase no trecho vizinho. Com a comparação ancorada nos vizinhos, o erro cai para menos da metade, com a mesma regra para todos os trechos."},
    {t:"O erro de escuta de verdade é pequeno", p:`Palavra trocada, que é o erro de escuta em si, fica em ${pct(P && P.taxa_substituicao)} no Whisper puro. O resto é, em boa parte, a diferença entre fala e texto editado.`},
  ];
  document.getElementById("achados").innerHTML = itens.map(i => `<div class="achado ${i.alerta ? "alerta" : ""}"><h3>${i.t}</h3><p>${i.p}</p></div>`).join("");
})();

// lista
document.querySelector("#lista tbody").innerHTML = D.quartos.filter(q => q.semprompt).map(q => {
  const a = q.semprompt, b = q.hotwords;
  const perd = [...new Set([...(a.nomes_perdidos||[]), ...((b && b.nomes_perdidos)||[])])].join(", ");
  return `<tr><td>${q.quarto}${a.audio_sem_taquigrafia ? " ◦" : ""}</td><td class="s col-sessao">${curto(q.sessao)}</td><td>${a.palavras_referencia}</td><td>${pct(a.wer)}</td><td>${b ? pct(b.wer) : "–"}</td><td class="s">${perd || "–"}</td></tr>`;
}).join("");
document.getElementById("medido").textContent = `◦ trecho com vídeo ou hino exibido, fora do número principal. Medido em ${new Date(D.medido_em).toLocaleString("pt-BR")}.`;
</script>
"""


def main():
    global par, b, a
    _args = _ap.parse_args()
    entrada = _args.benchmark
    saida = _args.saida
    d = json.loads(entrada.read_text(encoding="utf-8"))

    # configurações na ordem em que entram no placar (só as que existem nos dados)
    NOMES = {"semprompt": "Whisper puro", "hotwords": "Lista dos 81 senadores",
             "hotwords-recuperado": "Lista + recuperação de lacunas",
             "hotwords-pauta-recuperado": "Vocabulário da sessão + recuperação",
             "semprompt-corrigido": "Whisper puro + correção pelo som"}
    VIESES = [v for v in NOMES if any(q.get(v) for q in d["quartos"])]

    # só o que a página usa
    quartos = []
    for q in d["quartos"]:
        linha = {"quarto": q["quarto"], "sessao": q.get("sessao") or ""}
        for v in VIESES:
            m = q.get(v)
            if not m:
                continue
            res = m.get("resolucao") or {}
            linha[v] = {k: m.get(k) for k in ("wer", "substituicoes", "remocoes", "insercoes", "palavras_referencia",
                                              "nomes_na_referencia", "nomes_acertados", "nomes_perdidos",
                                              "audio_sem_taquigrafia", "palavras_hipotese_fora")}
            linha[v]["resolucao"] = res
        quartos.append(linha)
    # comparação pareada: só trechos com as duas versões, fora o de vídeo
    par = [q for q in d["quartos"] if all(q.get(v) for v in VIESES)
           and not q["semprompt"].get("audio_sem_taquigrafia")]
    pareado = ({"n": len(par), "vieses": [{"id": v, "nome": NOMES[v], **_soma(v)} for v in VIESES],
                "semprompt": _soma("semprompt"), "hotwords": _soma("hotwords") if "hotwords" in VIESES else None}
               if par else None)

    # janelas inteiras que a versão com lista não transcreveu e a sem lista transcreveu
    lacunas = []
    if _args.transcricoes:
        tdir = _args.transcricoes
        for q in par:
            sid = q["quarto"]
            try:
                hs = json.loads((tdir / f"{sid}_large-v3_hotwords.json").read_text())["segmentos"]
                ss = json.loads((tdir / f"{sid}_large-v3_semprompt.json").read_text())["segmentos"]
            except FileNotFoundError:
                continue
            fins = [0.0] + [x["fim"] for x in hs]
            inis = [x["inicio"] for x in hs] + [hs[-1]["fim"] + 999 if hs else 999]
            for a, b in zip(fins, inis):
                if b - a < 15:
                    continue
                perdidas = sum(len(x["texto"].split()) for x in ss if x["inicio"] < b and x["fim"] > a)
                if perdidas >= 20:
                    lacunas.append({"quarto": sid, "de": round(a, 1), "ate": round(min(b, ss[-1]["fim"]), 1), "palavras_sem_lista": perdidas})
    dados = {"medido_em": d.get("medido_em"), "agregado": d["agregado"], "quartos": quartos,
             "pareado": pareado, "lacunas": lacunas}
    saida.write_text(HTML.replace("__DADOS__", json.dumps(dados, ensure_ascii=False)), encoding="utf-8")
    print(saida)


if __name__ == "__main__":
    main()
