"""Estilo do site do portal: CSS e o esqueleto comum das páginas.

Ideia: Brasília. O plenário desenhado como o prédio de Niemeyer o desenhou:
a Câmara em tigela, o Senado em cúpula (`hemiciclo.py`): sobre o cinza do
concreto aparente. As Casas têm cor própria: verde do carpete da Câmara, azul
do carpete do Senado, amarelo do ipê para as câmaras municipais e roxo do ipê
para as assembleias. A cor diz de onde vem a decisão; não enfeita.

Tipografia: Schibsted Grotesk (uma grotesca feita para jornal) na voz do site,
Literata (feita para leitura longa) no texto oficial: ementa, o que foi
votado, transcrição. Quem lê sabe, sem aviso, o que é citação do registro.

Duas interfaces, não uma esticada: no celular o site é um aplicativo (barra de
abas embaixo, busca à mão, listas compactas); no computador é uma página de
jornal (manchete com o plenário grande, coluna lateral fixa com a pauta e a
busca da cidade).
"""
from __future__ import annotations

import html
from typing import Any

FONTES = ("<link rel='preconnect' href='https://fonts.googleapis.com'>"
          "<link rel='preconnect' href='https://fonts.gstatic.com' crossorigin>"
          "<link rel='stylesheet' href='https://fonts.googleapis.com/css2?"
          "family=Schibsted+Grotesk:ital,wght@0,400..900;1,400..700&"
          "family=Literata:ital,opsz,wght@0,7..72,400..700;1,7..72,400&display=swap'>")

CSS = r"""
:root{
  --papel:#fcfcfb;--concreto:#ebebe7;--concreto-2:#e1e1dc;--tinta:#141619;--grafite:#555a62;--fio:#d8d8d3;
  --link:#174a8b;
  --camara:#0f6a48;--senado:#1d4f9f;--municipal:#b37a06;--assembleia:#7a3b8c;
  --sim:#16875a;--nao:#d0442d;--abst:#d99b00;--outro:#b8bbc0;
  --sans:"Schibsted Grotesk",ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;
  --serif:"Literata",Georgia,"Times New Roman",serif;
  --casa:var(--tinta);--max:1200px;--gut:max(16px,env(safe-area-inset-left,0px));
  color-scheme:light;
}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
  --papel:#16181b;--concreto:#1f2226;--concreto-2:#272a2f;--tinta:#eceeef;--grafite:#a3a8af;--fio:#33373d;
  --link:#8db6ef;--camara:#4fbf8d;--senado:#86a9ee;--municipal:#e8b444;--assembleia:#c58fd6;
  --sim:#3fbf85;--nao:#f0705c;--abst:#efbd3c;--outro:#5c6168;color-scheme:dark}}
:root[data-theme="dark"]{
  --papel:#16181b;--concreto:#1f2226;--concreto-2:#272a2f;--tinta:#eceeef;--grafite:#a3a8af;--fio:#33373d;
  --link:#8db6ef;--camara:#4fbf8d;--senado:#86a9ee;--municipal:#e8b444;--assembleia:#c58fd6;
  --sim:#3fbf85;--nao:#f0705c;--abst:#efbd3c;--outro:#5c6168;color-scheme:dark}
.c-camara{--casa:var(--camara)}.c-senado{--casa:var(--senado)}
.c-municipal{--casa:var(--municipal)}.c-assembleia{--casa:var(--assembleia)}

*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;scroll-padding-top:80px}
body{margin:0;background:var(--papel);color:var(--tinta);font:400 16px/1.5 var(--sans)}
a{color:var(--link);text-underline-offset:.2em;text-decoration-thickness:1px}
a:hover{text-decoration-thickness:2px}
:focus-visible{outline:2px solid var(--link);outline-offset:2px;border-radius:3px}
.vh{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.miolo{max-width:var(--max);margin:0 auto;padding-inline:var(--gut)}

/* ---- topo ---- */
.previa{font-size:12.5px;color:var(--grafite);background:var(--concreto);padding:5px 0}
.topo{position:sticky;top:0;z-index:20;background:color-mix(in srgb,var(--papel) 92%,transparent);
  backdrop-filter:saturate(1.4) blur(10px);-webkit-backdrop-filter:saturate(1.4) blur(10px);border-bottom:1px solid var(--fio)}
.topo .miolo{display:flex;align-items:center;gap:28px;height:64px}
.marca{display:flex;align-items:center;gap:10px;color:var(--tinta);text-decoration:none;font-weight:800;font-size:19px;letter-spacing:-.02em;white-space:nowrap}
.marca svg{width:34px;height:20px;flex:none}
.marca .t{stroke:var(--camara)}.marca .c{stroke:var(--senado)}
.nav{display:flex;gap:22px;flex:1}
.nav a{color:var(--grafite);text-decoration:none;font-size:15px;font-weight:500;padding:21px 0 19px;border-bottom:3px solid transparent}
.nav a:hover{color:var(--tinta)}
.nav a[aria-current]{color:var(--tinta);border-bottom-color:var(--casa)}
.topo form{display:flex}
.campo{font:inherit;font-size:15px;color:var(--tinta);background:var(--concreto);border:1px solid transparent;border-radius:999px;padding:9px 16px 9px 38px;width:260px;
  background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' fill='none' stroke='%23777' stroke-width='2'%3E%3Ccircle cx='7' cy='7' r='5.5'/%3E%3Cpath d='M11 11l4 4'/%3E%3C/svg%3E");
  background-repeat:no-repeat;background-position:14px 50%}
.campo:focus{outline:none;border-color:var(--tinta);background-color:var(--papel)}
.lupa{display:none}

/* abas do celular */
.abas{display:none}

main{padding-bottom:80px}
h1,h2,h3{text-wrap:balance;margin:0}
h1{font-weight:850;letter-spacing:-.035em;line-height:.98}
h2{font-size:26px;font-weight:800;letter-spacing:-.02em;line-height:1.1}
h3{font-size:18px;font-weight:700;letter-spacing:-.01em;line-height:1.25}
p{margin:0}
.casa-nome{color:var(--casa);font-weight:700}
.quando{color:var(--grafite);font-size:15px}
.oficial{font-family:var(--serif);font-size:18px;line-height:1.6;font-weight:400}
.secao{margin-top:64px}
.secao>header{display:flex;align-items:baseline;justify-content:space-between;gap:16px;border-top:2px solid var(--tinta);padding-top:12px;margin-bottom:8px}
.secao>header a{font-size:15px;font-weight:600;white-space:nowrap}
.apagado{color:var(--grafite)}

/* ---- hemiciclo ---- */
.hemiciclo{display:block;width:100%;height:auto;overflow:visible}
.hemiciclo circle{fill:var(--outro)}
.hemiciclo .s{fill:var(--sim)}.hemiciclo .n{fill:var(--nao)}.hemiciclo .a{fill:var(--abst)}
.medidor{width:44px;height:26px;flex:none;overflow:visible}
.medidor path{fill:none;stroke-width:5;stroke-linecap:butt}
.medidor .trilho{stroke:var(--concreto-2)}
.medidor.vazio .trilho{stroke:var(--fio);stroke-width:2;stroke-dasharray:2 3}
.medidor .s{stroke:var(--sim)}.medidor .n{stroke:var(--nao)}.medidor .o{stroke:var(--outro)}
.placar{display:flex;gap:28px;align-items:flex-end;flex-wrap:wrap}
.placar div{display:flex;flex-direction:column}
.placar b{font-size:56px;font-weight:850;letter-spacing:-.04em;line-height:1}
.placar span{font-size:14px;color:var(--grafite);margin-top:4px}
.placar .s b{color:var(--sim)}.placar .n b{color:var(--nao)}
.placar .o b{color:var(--grafite);font-size:32px}

/* selo */
.selo{display:inline-flex;align-items:center;gap:7px;font-size:14px;font-weight:650;color:var(--sim)}
.selo svg{width:17px;height:17px}
details.conf{margin-top:14px;font-size:15px;color:var(--grafite);max-width:60ch}
details.conf summary{cursor:pointer;list-style:none;display:inline-flex}
details.conf summary::-webkit-details-marker{display:none}
details.conf p{margin-top:8px;line-height:1.55}

/* ---- capa ---- */
.abre{background:var(--concreto);padding:44px 0 52px}
.abre .miolo{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:56px;align-items:center}
.abre .quando{margin-bottom:14px}
.abre h1{font-size:clamp(44px,5.6vw,84px);margin-bottom:18px}
.abre .materia{font-size:19px;font-weight:650;margin-bottom:10px}
.abre .oficial{font-size:17px;color:var(--tinta);display:-webkit-box;-webkit-line-clamp:5;-webkit-box-orient:vertical;overflow:hidden}
.abre .acoes{display:flex;gap:20px;align-items:center;margin-top:22px;flex-wrap:wrap}
.botao{display:inline-flex;align-items:center;gap:8px;background:var(--tinta);color:var(--papel);text-decoration:none;font-weight:650;font-size:15px;padding:11px 18px;border-radius:999px}
.botao:hover{background:var(--casa)}
.abre figure{margin:0}
figcaption{display:flex;flex-wrap:wrap;justify-content:center;gap:6px 18px;margin-top:14px;font-size:14px;color:var(--grafite)}
figcaption i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px;vertical-align:-1px;background:var(--outro)}
figcaption .s{background:var(--sim)}figcaption .n{background:var(--nao)}figcaption .a{background:var(--abst)}
.hemiciclo .chao{stroke:var(--grafite);stroke-width:.6;opacity:.5}

.grade{display:grid;grid-template-columns:minmax(0,8fr) minmax(0,4fr);gap:56px;align-items:start}
.lateral{position:sticky;top:88px;display:grid;gap:40px}
.lateral h2{font-size:20px}

/* lista de decisões */
.lista{list-style:none;margin:0;padding:0}
.lista>li{display:grid;grid-template-columns:52px minmax(0,1fr) auto;gap:4px 16px;padding:18px 0;border-bottom:1px solid var(--fio);align-items:start}
.lista .medidor{margin-top:4px;grid-row:1/span 3}
.lista .meta{font-size:13.5px;color:var(--grafite)}
.lista .meta b{color:var(--casa);font-weight:650}
.lista .tit{font-size:18px;font-weight:700;letter-spacing:-.01em;line-height:1.3;color:var(--tinta);text-decoration:none}
a.tit:hover{text-decoration:underline}
.lista .sub{grid-column:2;font-family:var(--serif);font-size:15.5px;line-height:1.5;color:var(--grafite);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;max-width:62ch}
.lista .res{grid-column:3;grid-row:1/span 2;text-align:right;white-space:nowrap}
.lista.sem-medidor>li{grid-template-columns:minmax(0,1fr) auto}
.lista.sem-medidor .sub{grid-column:1}.lista.sem-medidor .res{grid-column:2}
.res b{display:block;font-size:20px;font-weight:800;letter-spacing:-.02em}
.res small{font-size:13px;color:var(--grafite)}
.aprovado{color:var(--sim)}.rejeitado{color:var(--nao)}

/* pauta */
.pauta{list-style:none;margin:0;padding:0;border-left:2px solid var(--casa);margin-left:5px}
.pauta li{position:relative;padding:0 0 18px 18px}
.pauta li::before{content:"";position:absolute;left:-7px;top:6px;width:12px;height:12px;border-radius:50%;background:var(--papel);border:2px solid var(--casa)}
.pauta li b{font-weight:700}
.pauta li p{font-family:var(--serif);font-size:15px;line-height:1.5;color:var(--grafite);margin-top:3px;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.ao-vivo{display:inline-flex;align-items:center;gap:6px;font-size:13px;font-weight:700;color:var(--nao)}
.ao-vivo::before{content:"";width:8px;height:8px;border-radius:50%;background:var(--nao)}
@media (prefers-reduced-motion:no-preference){.ao-vivo::before{animation:pulsa 1.6s ease-in-out infinite}}
@keyframes pulsa{50%{opacity:.25}}

/* cidade */
.cidade-busca .campo{width:100%;padding-block:13px;font-size:16px;background-color:var(--concreto)}
.sugestoes{list-style:none;margin:6px 0 0;padding:0}
.sugestoes li a{display:flex;justify-content:space-between;gap:12px;padding:9px 2px;border-bottom:1px solid var(--fio);color:var(--tinta);text-decoration:none}
.sugestoes li small{color:var(--grafite);text-align:right}

/* casas */
.casas4{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:28px}
.casas4 a{display:block;border-top:4px solid var(--casa);padding-top:14px;color:var(--tinta);text-decoration:none}
.casas4 a:hover h3{text-decoration:underline}
.casas4 .grande{font-size:40px;font-weight:850;letter-spacing:-.03em;line-height:1;margin:10px 0 4px}
.casas4 p{font-size:14px;color:var(--grafite)}
.fora{font-size:15px;color:var(--grafite)}
.fora b{color:var(--tinta)}

/* ---- página de decisão ---- */
.decisao{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:64px;padding-top:40px;align-items:start}
.decisao .resumo{min-width:0}
.decisao h1{font-size:clamp(40px,4.4vw,64px);margin:12px 0 18px}
.decisao .o-que{font-family:var(--serif);font-size:19px;line-height:1.5;margin-bottom:14px}
.decisao .materia{font-weight:700;font-size:16px;margin-top:20px}
.decisao .resumo .oficial{font-size:16px;color:var(--grafite);margin-top:6px}
.decisao figure{margin:22px 0 0}
.temas{display:flex;flex-wrap:wrap;gap:6px;margin-top:14px}
.temas a{font-size:13px;color:var(--tinta);text-decoration:none;background:var(--concreto);border-radius:999px;padding:4px 11px}
.temas a:hover{background:var(--concreto-2)}
.corpo>section{padding-bottom:40px}
.corpo>section+section{border-top:1px solid var(--fio);padding-top:28px}
.corpo h2{font-size:22px;margin-bottom:6px}
.corpo .apagado{font-size:14.5px;margin-bottom:16px}

/* por partido */
.partidos{display:grid;gap:9px}
.partido{display:grid;grid-template-columns:8.5em minmax(0,1fr) 5.5em;gap:14px;align-items:center;font-size:14px}
.partido .sig{font-weight:700}
.partido .pts{display:flex;flex-wrap:wrap;gap:3px}
.partido .pts i{width:9px;height:9px;border-radius:50%;background:var(--outro)}
.partido .pts .s{background:var(--sim)}.partido .pts .n{background:var(--nao)}.partido .pts .a{background:var(--abst)}
.partido .q{text-align:right;color:var(--grafite);font-variant-numeric:tabular-nums;white-space:nowrap}
.legenda{display:flex;flex-wrap:wrap;gap:6px 18px;font-size:13.5px;color:var(--grafite);margin:4px 0 16px}
.legenda i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px;background:var(--outro);vertical-align:-1px}
.legenda .s{background:var(--sim)}.legenda .n{background:var(--nao)}.legenda .a{background:var(--abst)}

/* lista nominal com filtro */
.filtro{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:14px}
.filtro button{font:inherit;font-size:14px;font-weight:600;border:1px solid var(--fio);background:var(--papel);color:var(--tinta);border-radius:999px;padding:6px 14px;cursor:pointer}
.filtro button[aria-pressed="true"]{background:var(--tinta);color:var(--papel);border-color:var(--tinta)}
.filtro input{font:inherit;font-size:14px;border:1px solid var(--fio);background:var(--papel);color:var(--tinta);border-radius:999px;padding:6px 14px;flex:1;min-width:140px}
.nominal{list-style:none;margin:0;padding:0;columns:3 13em;column-gap:28px}
.nominal li{break-inside:avoid;display:flex;justify-content:space-between;gap:10px;padding:6px 0;border-bottom:1px solid var(--fio);font-size:14.5px}
.nominal li a{color:var(--tinta);text-decoration:none;min-width:0}
.nominal li a:hover{text-decoration:underline}
.nominal li small{color:var(--grafite);font-size:12.5px;display:block}
.nominal li span{font-weight:700;font-size:13.5px;white-space:nowrap}
.nominal .v-sim span{color:var(--sim)}.nominal .v-nao span{color:var(--nao)}
.nominal .v-abstencao span,.nominal .v-obstrucao span{color:var(--abst)}
.nominal .v-outro span,.nominal .v-nao_votou span,.nominal .v-art17 span{color:var(--grafite)}
.nominal li.div a{box-shadow:inset 0 -2px 0 var(--abst)}
.mais-nomes{font:inherit;font-size:15px;font-weight:650;margin-top:16px;border:1px solid var(--tinta);background:none;color:var(--tinta);border-radius:999px;padding:9px 18px;cursor:pointer}
.fonte{font-size:14px;color:var(--grafite);line-height:1.6}

/* páginas de lista (Casa, cidade, tema) */
.cabeca{padding:48px 0 36px;border-bottom:1px solid var(--fio)}
.cabeca .faixa{width:56px;height:6px;background:var(--casa);border-radius:3px;margin-bottom:18px}
.cabeca h1{font-size:clamp(40px,5.4vw,76px);margin:6px 0 16px}
.cabeca .lede{font-size:19px;max-width:60ch;line-height:1.5}
.cabeca .numeros{display:flex;gap:44px;margin-top:28px;flex-wrap:wrap}
.cabeca .numeros div{display:flex;flex-direction:column}
.cabeca .numeros b{font-size:40px;font-weight:850;letter-spacing:-.03em;line-height:1}
.cabeca .numeros span{font-size:14px;color:var(--grafite);margin-top:6px}
.mes{margin-top:44px}
.mes h2{font-size:20px;border-bottom:2px solid var(--tinta);padding-bottom:8px}

.sessao{margin-top:44px}
.sessao>h2{font-size:22px;border-bottom:2px solid var(--tinta);padding-bottom:8px;display:flex;justify-content:space-between;gap:12px;align-items:baseline}
.sessao>h2 a{font-size:14px;font-weight:600}
.dm{padding:22px 0;border-bottom:1px solid var(--fio)}
.dm.com-lado{display:grid;grid-template-columns:minmax(0,1fr) 260px;gap:8px 40px}
.dm .rodape{display:flex;flex-wrap:wrap;gap:6px 20px;align-items:center;margin-top:12px;font-size:14px}
.dm .rodape details.conf{margin-top:0}
.dm h3{font-size:19px}
.dm .oficial{font-size:16px;color:var(--grafite);margin-top:6px}
.dm .lado{grid-column:2;grid-row:1/span 3;max-width:260px}
.dm .nomes{grid-column:1;font-size:14px;color:var(--grafite);margin-top:8px;line-height:1.6}
.dm .nomes b{color:var(--tinta);font-weight:650}
.dm .rodape{grid-column:1}
.compacta{list-style:none;margin:8px 0 0;padding:0}
.compacta li{display:flex;justify-content:space-between;gap:16px;padding:11px 0;border-bottom:1px solid var(--fio);font-size:15.5px}
.compacta li b{font-weight:650}
.compacta li span{white-space:nowrap;font-size:14px;font-weight:650}
details.outros{margin-top:12px}
details.outros summary{cursor:pointer;font-weight:600;font-size:15px;padding:10px 0;color:var(--link)}
details.outros ul{list-style:none;padding:0;margin:0}
details.outros li{padding:10px 0;border-bottom:1px solid var(--fio);font-size:15px}
details.outros li .oficial{font-size:14.5px;color:var(--grafite);display:block;margin-top:2px}

.cols{columns:3 15em;column-gap:36px;list-style:none;padding:0;margin:16px 0 0}
.cols li{break-inside:avoid;display:flex;justify-content:space-between;gap:12px;padding:7px 0;border-bottom:1px solid var(--fio);font-size:15px}
.cols li span{color:var(--grafite);font-size:13.5px;text-align:right}
.uf-h{font-size:20px;margin-top:40px}

/* pessoa */
.discurso{padding:20px 0;border-bottom:1px solid var(--fio)}
.discurso .oficial{font-size:16.5px;margin-top:6px;max-width:64ch}
.discurso details summary{cursor:pointer;color:var(--link);font-weight:600;font-size:14.5px;margin-top:10px}
.discurso .transc{white-space:pre-wrap;font-family:var(--serif);font-size:16px;line-height:1.7;max-width:64ch;margin-top:10px}

/* como medimos e correções */
.medida{overflow-x:auto;margin:8px 0 16px;-webkit-overflow-scrolling:touch}
.medida table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:15px}
.medida th,.medida td{padding:8px 10px;border-bottom:1px solid var(--fio);text-align:right;vertical-align:top;white-space:nowrap}
.medida th:first-child{text-align:left}
.trechos td:nth-child(2){text-align:left;white-space:normal;min-width:22ch}
.trechos thead th:nth-child(2){text-align:left}
.texto.largo{max-width:1100px}
.texto.largo>p,.texto.largo>h1,.texto.largo>h2{max-width:66ch}
.medida thead th{font-size:13px;color:var(--grafite);font-weight:600;white-space:normal}
.medida small{display:block;color:var(--grafite);font-size:12.5px}
.correcao{border-top:1px solid var(--fio);padding-top:8px}
/* busca */
.resultados{list-style:none;padding:0;margin:20px 0 0}
.resultados li a{display:flex;justify-content:space-between;gap:16px;padding:14px 0;border-bottom:1px solid var(--fio);text-decoration:none;color:var(--tinta)}
.resultados li b{font-weight:700}
.resultados li small{color:var(--grafite);text-align:right;max-width:55%}

/* texto longo */
.texto{max-width:66ch;padding-top:40px}
.texto h1{font-size:clamp(40px,5vw,64px);margin-bottom:20px}
.texto h2{font-size:22px;margin:36px 0 10px}
.texto p{font-size:17.5px;line-height:1.65;margin-bottom:14px}
.texto .lede{font-size:21px;line-height:1.5}

footer{border-top:1px solid var(--fio);padding:28px 0 120px;font-size:14px;color:var(--grafite)}
footer p{max-width:62ch}

/* ================= celular ================= */
@media (max-width:860px){
  :root{--gut:max(18px,env(safe-area-inset-left,0px))}
  .previa{font-size:11.5px}
  .topo .miolo{height:56px;gap:12px}
  .nav,.topo form{display:none}
  .lupa{display:flex;margin-left:auto;width:40px;height:40px;align-items:center;justify-content:center;border-radius:50%;color:var(--tinta)}
  .lupa svg{width:22px;height:22px}
  .abas{display:grid;grid-template-columns:repeat(4,1fr);position:fixed;left:0;right:0;bottom:0;z-index:30;
    background:color-mix(in srgb,var(--papel) 94%,transparent);backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);
    border-top:1px solid var(--fio);padding:6px 4px calc(6px + env(safe-area-inset-bottom,0px))}
  .abas a{display:flex;flex-direction:column;align-items:center;gap:3px;font-size:11.5px;font-weight:600;color:var(--grafite);text-decoration:none;padding:4px 0}
  .abas a svg{width:24px;height:24px}
  .abas a[aria-current]{color:var(--tinta)}

  .abre{padding:24px 0 28px}
  .abre .miolo{grid-template-columns:1fr;gap:18px}
  .abre h1{font-size:44px;margin-bottom:12px}
  .abre .oficial{-webkit-line-clamp:4;font-size:16px}
  .abre .acoes{margin-top:16px}
  .placar b{font-size:40px}
  .grade{display:flex;flex-direction:column;gap:0}
  .lateral{display:contents}
  .lateral .cidade-busca{order:-1}
  .grade>*,.lateral>section{width:100%}
  .lateral>section{margin-top:40px}
  .secao{margin-top:44px}
  h2{font-size:23px}
  .lista>li{grid-template-columns:44px minmax(0,1fr);gap:2px 12px;padding:16px 0}
  .lista .res{grid-column:2;grid-row:auto;text-align:left;display:flex;gap:8px;align-items:baseline}
  .res b{display:inline;font-size:16px}
  .lista .tit{font-size:16.5px}
  .lista.sem-medidor>li{grid-template-columns:minmax(0,1fr)}
  .lista.sem-medidor .res,.lista.sem-medidor .sub{grid-column:1}
  .resultados li a{flex-direction:column;gap:2px}
  .resultados li small{text-align:left;max-width:none}
  .lista .sub{font-size:15px}
  .casas4{grid-template-columns:1fr 1fr;gap:22px 18px}
  .casas4 .grande{font-size:32px}

  .decisao{grid-template-columns:1fr;gap:28px;padding-top:24px}
  .decisao .resumo{position:static}
  .decisao h1{font-size:42px}
  .partido{grid-template-columns:minmax(0,1fr) auto;gap:6px 10px}
  .partido .sig{grid-column:1;grid-row:1}
  .partido .q{grid-column:2;grid-row:1;font-size:13px}
  .partido .pts{grid-column:1/-1;grid-row:2}
  .nominal{columns:1}
  .cabeca{padding:28px 0 24px}
  .cabeca h1{font-size:40px}
  .cabeca .lede{font-size:17px}
  .cabeca .numeros{gap:28px}
  .cabeca .numeros b{font-size:32px}
  .dm.com-lado{grid-template-columns:1fr}
  .dm .lado{grid-column:1;grid-row:auto;max-width:240px;margin:8px 0}
  .compacta li{flex-direction:column;gap:2px}
  .cols{columns:1}
  .texto p{font-size:17px}
}
@media (prefers-reduced-motion:reduce){*{scroll-behavior:auto!important;animation:none!important}}
.anos{list-style:none;padding:0;margin:12px 0 0;display:grid;grid-template-columns:repeat(auto-fill,minmax(110px,1fr));gap:8px 16px}
.anos li{font-variant-numeric:tabular-nums}
"""

MARCA = ("<svg viewBox='0 0 34 20' aria-hidden='true'><path class='t' d='M2 4a7 7 0 0 0 14 0' fill='none' "
         "stroke-width='3' stroke-linecap='round'/><path class='c' d='M18 16a7 7 0 0 1 14 0' fill='none' "
         "stroke-width='3' stroke-linecap='round'/><path d='M1 16.5h32' stroke='currentColor' stroke-width='1.5'/></svg>")

SELO = ("<svg viewBox='0 0 20 20' aria-hidden='true'><circle cx='10' cy='10' r='8.5' fill='none' "
        "stroke='currentColor' stroke-width='1.8'/><path d='M6 10.4l2.6 2.6L14.2 7' fill='none' "
        "stroke='currentColor' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'/></svg>")

NAV = (("municipal", "municipios.html", "Câmaras municipais"),
       ("assembleia", "assembleias.html", "Assembleias"),
       ("camara", "camara/index.html", "Câmara dos Deputados"),
       ("senado", "senado/index.html", "Senado"),
       ("temas", "temas.html", "Temas"))

_ICONES = {
    "inicio": "<path d='M4 11l8-6 8 6v8a1 1 0 0 1-1 1h-4v-6h-6v6H5a1 1 0 0 1-1-1z'/>",
    "cidade": "<path d='M4 20V9l5-3v14M9 20V4l6 3v13M15 20v-9l5 2v7M3 20h18'/>",
    "congresso": "<path d='M3 8a5 5 0 0 0 10 0M11 16a5 5 0 0 1 10 0M2 19h20'/>",
    "buscar": "<circle cx='11' cy='11' r='6.5'/><path d='M16 16l4.5 4.5'/>",
}
ABAS = (("inicio", "index.html", "Início"), ("cidade", "municipios.html", "Cidades"),
        ("congresso", "camara/index.html", "Congresso"), ("buscar", "busca.html", "Buscar"))


def e(x: Any) -> str:
    return html.escape(str(x if x is not None else ""), quote=True)


def _icone(k: str) -> str:
    return (f"<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.8' stroke-linecap='round' "
            f"stroke-linejoin='round' aria-hidden='true'>{_ICONES[k]}</svg>")


def pagina(titulo: str, corpo: str, raiz: str = "", ativa: str = "", casa: str = "",
           completo: bool = True, script: str = "", descricao: str = "", aba: str = "") -> str:
    """Esqueleto comum. `completo=False` para a página principal de um artefato
    (o publicador põe o esqueleto); as demais páginas sempre vêm completas."""
    nav = "".join(f"<a class='c-{k}' href='{raiz}{href}'{' aria-current=page' if k == ativa else ''}>{e(rot)}</a>"
                  for k, href, rot in NAV)
    aba = aba or {"": "inicio", "municipal": "cidade", "assembleia": "cidade", "camara": "congresso",
                  "senado": "congresso", "temas": "congresso", "busca": "buscar"}.get(ativa, "")
    abas = "".join(f"<a href='{raiz}{href}'{' aria-current=page' if k == aba else ''}>{_icone(k)}<span>{rot}</span></a>"
                   for k, href, rot in ABAS)
    topo = (f"<div class='previa'><div class='miolo'>Prévia, não publicada.</div></div>"
            f"<header class='topo'><div class='miolo'>"
            f"<a class='marca' href='{raiz}index.html'>{MARCA}Legis</a>"
            f"<nav class='nav' aria-label='Casas legislativas'>{nav}</nav>"
            f"<form action='{raiz}busca.html' role='search'><label class='vh' for='q'>Buscar</label>"
            f"<input class='campo' id='q' name='q' type='search' placeholder='Cidade, pessoa ou assunto' autocomplete='off'></form>"
            f"<a class='lupa' href='{raiz}busca.html' aria-label='Buscar'>{_icone('buscar')}</a>"
            f"</div></header>")
    pe = ("<footer><div class='miolo'><p>Legis lê o registro oficial de cada Casa legislativa, confere "
          "se os números fecham e só então mostra a decisão, com o link da fonte. "
          f"<a href='{raiz}como-conferimos.html'>Como conferimos</a> · "
          f"<a href='{raiz}como-medimos.html'>Como medimos a transcrição</a> · "
          f"<a href='{raiz}correcoes.html'>Correções</a>.</p></div></footer>"
          f"<nav class='abas' aria-label='Seções'>{abas}</nav>")
    cls = f" class='c-{casa}'" if casa else ""
    corpo_html = f"{topo}<main{cls}>{corpo}</main>{pe}"
    if script:
        corpo_html += f"<script>{script}</script>"
    cabeca = (f"<title>{e(titulo)}</title>"
              + (f"<meta name='description' content='{e(descricao)}'>" if descricao else "")
              + "<meta name='theme-color' content='#ebebe7' media='(prefers-color-scheme: light)'>"
              + "<meta name='theme-color' content='#16181b' media='(prefers-color-scheme: dark)'>"
              + f"{FONTES}<link rel='stylesheet' href='{raiz}estilo.css'>")
    if not completo:
        return cabeca + corpo_html
    return ("<!doctype html><html lang='pt-BR'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1,viewport-fit=cover'>"
            f"{cabeca}</head><body>{corpo_html}</body></html>")
