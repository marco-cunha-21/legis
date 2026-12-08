"""Gera o rascunho do site nacional a partir do registro oficial.

Monta um site estático com:
  - a capa: o que medimos, as câmaras ativas por estado;
  - uma página por câmara com acervo: sessões e decisões conferidas;
  - uma página por sessão (vinda de `pagina_sapl.montar`, que só mostra fato
    conferido, nome só por chave estrangeira, voto secreto só como total).

Não publica nada: escreve num diretório. Publicar é decisão humana.
Todo texto vindo das câmaras é escapado.
"""
from __future__ import annotations

import html
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from legis.conferencia_sapl import conferir
from legis.pagina_congresso import montar as montar_congresso
from legis.pagina_sapl import montar
from legis.pagina_senado import montar as montar_senado
from legis.sapl_ingestao import Acervo

UFS = {"AC": "Acre", "AL": "Alagoas", "AP": "Amapá", "AM": "Amazonas", "BA": "Bahia",
       "CE": "Ceará", "DF": "Distrito Federal", "ES": "Espírito Santo", "GO": "Goiás",
       "MA": "Maranhão", "MT": "Mato Grosso", "MS": "Mato Grosso do Sul",
       "MG": "Minas Gerais", "PA": "Pará", "PB": "Paraíba", "PR": "Paraná",
       "PE": "Pernambuco", "PI": "Piauí", "RJ": "Rio de Janeiro",
       "RN": "Rio Grande do Norte", "RS": "Rio Grande do Sul", "RO": "Rondônia",
       "RR": "Roraima", "SC": "Santa Catarina", "SP": "São Paulo", "SE": "Sergipe",
       "TO": "Tocantins"}

FONTES = ("<link rel='preconnect' href='https://fonts.googleapis.com'>"
          "<link rel='stylesheet' href='https://fonts.googleapis.com/css2?family=Newsreader:opsz,wght@6..72,500;6..72,650"
          "&family=Public+Sans:wght@400;600;700&display=swap'>")

# Layout: coluna de leitura de jornal (~70 caracteres), números em fichas, tabelas por estado.
CSS = """
:root{
  --papel:#f5f6f3;--cartao:#ffffff;--tinta:#18211e;--apagado:#5d6863;--fio:#dfe3df;
  --selo:#1d4e89;--confere:#2f7a4f;--aviso-fundo:#fff1cf;--aviso-tinta:#5b4300;
  --f-titulo:"Newsreader",Georgia,"Times New Roman",serif;
  --f-texto:"Public Sans",system-ui,-apple-system,"Segoe UI",sans-serif;
}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
  --papel:#121614;--cartao:#1a1f1d;--tinta:#e7ece9;--apagado:#9aa59f;--fio:#2b322f;
  --selo:#8fb6e6;--confere:#79c597;--aviso-fundo:#3a2f10;--aviso-tinta:#f1dfa4;color-scheme:dark}}
:root[data-theme="dark"]{
  --papel:#121614;--cartao:#1a1f1d;--tinta:#e7ece9;--apagado:#9aa59f;--fio:#2b322f;
  --selo:#8fb6e6;--confere:#79c597;--aviso-fundo:#3a2f10;--aviso-tinta:#f1dfa4;color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:var(--papel);color:var(--tinta);font:16px/1.6 var(--f-texto)}
.topo,main{padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px))}
.topo{border-bottom:1px solid var(--fio);padding-block:14px}
.topo a{color:var(--tinta);text-decoration:none;font:650 20px/1 var(--f-titulo);letter-spacing:.2px}
.topo span{color:var(--apagado);font-size:13px;margin-left:10px}
main{max-width:880px;margin:0 auto;padding-block:20px 64px}
.aviso{background:var(--aviso-fundo);color:var(--aviso-tinta);border-radius:6px;padding:10px 14px;font-size:14px;margin:4px 0 20px}
h1{font:650 clamp(26px,4.4vw,38px)/1.15 var(--f-titulo);margin:8px 0 12px;text-wrap:balance}
h2{font:600 22px/1.25 var(--f-titulo);margin:32px 0 8px;text-wrap:balance}
p{max-width:68ch}
a{color:var(--selo)}a:focus-visible{outline:2px solid var(--selo);outline-offset:2px}
.apagado{color:var(--apagado)}
.nums{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:18px 0 8px}
.num{background:var(--cartao);border:1px solid var(--fio);border-radius:8px;padding:12px 14px}
.num b{display:block;font:650 28px/1.1 var(--f-titulo);font-variant-numeric:tabular-nums}
.num span{color:var(--apagado);font-size:13px}
.tab{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:15px;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--fio);vertical-align:top}
th{color:var(--apagado);font-weight:600;font-size:12px;letter-spacing:.04em;text-transform:uppercase}
td.n,th.n{text-align:right}
section{background:var(--cartao);border:1px solid var(--fio);border-radius:8px;padding:12px 16px;margin:14px 0}
section h2{margin-top:4px;font-size:19px}
aside.barrados{color:var(--apagado);font-size:14px;border-left:3px solid var(--fio);padding-left:10px}
iframe{width:100%;max-width:100%;aspect-ratio:16/9;border:0;border-radius:6px;margin:8px 0}
.fonte{font-size:13px}
.ementa{font-size:15px;max-width:68ch}
.selo{display:inline-block;color:var(--confere);font-size:12px;font-weight:700;letter-spacing:.05em;text-transform:uppercase}
label{display:block;font-weight:600;margin:14px 0 6px}
input[type=search]{width:100%;max-width:520px;font:inherit;padding:9px 12px;border:1px solid var(--fio);border-radius:6px;background:var(--cartao);color:var(--tinta)}
#lista details{background:var(--cartao);border:1px solid var(--fio);border-radius:8px;margin:8px 0;padding:8px 14px}
#lista summary{cursor:pointer;padding:4px 0}
#lista .corpo{padding:6px 0 4px}
h3{font:600 17px/1.3 var(--f-titulo);margin:18px 0 6px}
.disc{border-top:1px solid var(--fio);padding:8px 0}
.disc p{margin:4px 0}
.transc{white-space:pre-wrap;font-size:15px}
footer{color:var(--apagado);font-size:13px;margin-top:44px;border-top:1px solid var(--fio);padding-top:12px}
@media (prefers-reduced-motion:reduce){*{scroll-behavior:auto}}
"""


def _e(x: Any) -> str:
    return html.escape(str(x if x is not None else ""), quote=True)


RODAPE_SAPL = ("Fonte: o SAPL (sistema legislativo aberto) de cada câmara. "
               "Nada aqui é opinião; votação cujos votos não fecham com o total da câmara "
               "não é exibida como fato.")
RODAPE_CONGRESSO = ("Fonte: dados abertos da Câmara dos Deputados. Nada aqui é opinião; "
                    "votação cujos votos não fecham com o placar oficial não é exibida como fato.")


def _corpo(corpo: str, raiz: str, rodape: str = RODAPE_SAPL) -> str:
    return (f"<header class='topo'><a href='{raiz}index.html'>Legis</a>"
            "<span>o que as câmaras decidiram, conferido</span></header>"
            "<main><div class='aviso'>Rascunho, não publicado. Só aparece como fato o que "
            "passou na conferência automática; cada decisão leva o link do registro oficial.</div>"
            f"{corpo}<footer>{rodape}</footer></main>")


def _pagina(titulo: str, corpo: str, raiz: str, completo: bool = True,
            rodape: str = RODAPE_SAPL) -> str:
    cabeca = (f"<title>{_e(titulo)}</title>"
              f"{FONTES}<link rel='stylesheet' href='{raiz}estilo.css'>")
    if not completo:          # página principal do artefato: o esqueleto vem do publicador
        return cabeca + _corpo(corpo, raiz, rodape)
    return ("<!doctype html><html lang='pt-BR'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1,viewport-fit=cover'>"
            f"{cabeca}</head><body>{_corpo(corpo, raiz, rodape)}</body></html>")


_IFRAME = re.compile(r"<iframe src=\"https://www\.youtube-nocookie\.com/embed/([A-Za-z0-9_-]{11})\"[^>]*></iframe>")


def _sem_iframe(frag: str) -> str:
    """Prévia em artefato não incorpora sites de fora: o vídeo vira link."""
    return _IFRAME.sub(lambda m: f"<p><a href=\"https://www.youtube.com/watch?v={m.group(1)}\">"
                                 "Assistir à sessão no YouTube</a></p>", frag)


def _num(n: Any) -> str:
    try:
        return f"{int(n):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "—"


RODAPE_SENADO = ("Fonte: dados abertos do Senado Federal. Nada aqui é opinião; votação cujos votos "
                 "não reproduzem o placar oficial não é exibida como fato; voto secreto só aparece em total.")
TITULOS = {"congresso": ("Câmara dos Deputados", "Deputados federais"),
           "senado": ("Senado Federal", "Senadores")}


def _gravar_casa(destino: Path, pasta: str, arqs: dict[str, Any], rodape: str) -> None:
    casa, pessoas = TITULOS[pasta]
    base = destino / pasta
    for rel, conteudo in arqs.items():
        alvo = base / rel
        alvo.parent.mkdir(parents=True, exist_ok=True)
        if rel.endswith(".json"):
            alvo.write_text(json.dumps(conteudo, ensure_ascii=False), encoding="utf-8")
            continue
        raiz = "../" * (rel.count("/") + 1)
        titulo = casa if rel == "index.html" else (
            pessoas if rel in ("deputados.html", "senadores.html") else f"{casa} — votação")
        alvo.write_text(_pagina(titulo, conteudo, raiz, rodape=rodape), encoding="utf-8")


def construir_congresso(destino: Path, congresso_dir: Path,
                        max_paginas_votacao: int | None = None) -> dict[str, Any] | None:
    if not (congresso_dir / "cd_votacoes.jsonl").exists():
        return None
    arqs = montar_congresso(Acervo(congresso_dir), max_paginas_votacao)
    resumo = arqs.pop("_resumo")
    _gravar_casa(destino, "congresso", arqs, RODAPE_CONGRESSO)
    return resumo


def construir_senado(destino: Path, senado_dir: Path,
                     max_paginas_votacao: int | None = None) -> dict[str, Any] | None:
    if not (senado_dir / "sf_votacoes.jsonl").exists():
        return None
    arqs = montar_senado(Acervo(senado_dir), max_paginas_votacao)
    resumo = arqs.pop("_resumo")
    _gravar_casa(destino, "senado", arqs, RODAPE_SENADO)
    return resumo


def construir(destino: Path, acervo_dir: Path, descoberta: dict[str, dict],
              vitalidade: dict[str, dict], artefato: bool = False,
              congresso_dir: Path | None = None,
              max_paginas_congresso: int | None = None,
              senado_dir: Path | None = None) -> dict[str, Any]:
    destino.mkdir(parents=True, exist_ok=True)
    (destino / "estilo.css").write_text(CSS, encoding="utf-8")
    congresso = (construir_congresso(destino, congresso_dir, max_paginas_congresso)
                 if congresso_dir is not None else None)
    senado = (construir_senado(destino, senado_dir, max_paginas_congresso)
              if senado_dir is not None else None)
    conferidas_por: dict[str, int] = {}
    paginas = 0
    if acervo_dir.exists():
        for d in sorted(acervo_dir.iterdir()):
            if not (d / "estado.json").exists():
                continue
            desc = descoberta.get(d.name, {})
            nome = f"Câmara Municipal de {desc.get('municipio', d.name)} ({desc.get('uf', '')})"
            ac = Acervo(d)
            r = conferir(ac)
            ok = sum(1 for f in r["fatos"] if f.tipo == "votacao" and f.estado == "conferido")
            if ok == 0:
                continue
            conferidas_por[d.name] = ok
            alvo = destino / "camara" / d.name
            alvo.mkdir(parents=True, exist_ok=True)
            for arq, frag in montar(ac, nome, so_com_conferida=True).items():
                titulo = nome if arq == "index.html" else f"{nome} — sessão"
                if arq == "index.html":
                    frag = (frag + f"<p class='apagado'>{_num(ok)} votação(ões) conferida(s) até agora. "
                            "Sessões sem nenhuma decisão conferida não aparecem.</p>")
                if artefato:
                    frag = _sem_iframe(frag)
                (alvo / arq).write_text(_pagina(titulo, frag, "../../"), encoding="utf-8")
                paginas += 1

    vivas = [v for v in vitalidade.values() if v.get("vivo_90d")]
    medidas = [v for v in vitalidade.values() if v.get("medido")]
    com_sapl = [d for d in descoberta.values() if d.get("presente") is True]
    por_uf: dict[str, list[dict]] = defaultdict(list)
    for v in vivas:
        por_uf[v.get("uf") or "?"].append(v)
    total_ok = sum(conferidas_por.values())

    c = [f"<h1>O que as câmaras municipais decidiram — conferido</h1>",
         "<p>As câmaras já publicam muito do que decidem; quase ninguém lê. Este site lê "
         "o registro oficial de cada câmara, confere se os números fecham e mostra cada "
         "decisão com o link para a fonte.</p>",
         "<div class='nums'>",
         f"<div class='num'><b>{_num(len(descoberta))}</b><span>municípios verificados</span></div>",
         f"<div class='num'><b>{_num(len(com_sapl))}</b><span>câmaras com sistema aberto (SAPL)</span></div>",
         f"<div class='num'><b>{_num(len(vivas))}</b><span>ativas: votaram nos últimos 90 dias "
         f"(de {_num(len(medidas))} medidas)</span></div>",
         f"<div class='num'><b>{_num(total_ok)}</b><span>votações conferidas em "
         f"{_num(len(conferidas_por))} câmaras</span></div>",
         "</div>"]
    if congresso:
        c.append("<section><h2><a href='congresso/index.html'>Câmara dos Deputados</a></h2>"
                 f"<p>{_num(congresso['conferidas'])} votações nominais conferidas, com o voto de cada "
                 f"deputado, e {_num(congresso['discursos'])} discursos com a transcrição oficial. "
                 "<a href='congresso/deputados.html'>Procurar um deputado</a>.</p></section>")
    if senado:
        c.append("<section><h2><a href='senado/index.html'>Senado Federal</a></h2>"
                 f"<p>{_num(senado['conferidas'])} votações nominais conferidas ({_num(senado['secretas'])} "
                 f"secretas, só com o total) e {_num(senado['discursos'])} pronunciamentos com o resumo "
                 "oficial. <a href='senado/senadores.html'>Os senadores</a>.</p></section>")
    c += ["<h2>Câmaras ativas, por estado</h2>",
         "<p class='apagado'>Câmara com página: já tem votação conferida. As demais estão em coleta "
         "— cada câmara aceita uma consulta por minuto, e respeitamos isso.</p>"]
    for uf in sorted(por_uf, key=lambda u: (-len(por_uf[u]), u)):
        linhas = []
        for v in sorted(por_uf[uf], key=lambda v: -(v.get("populacao") or 0)):
            nome = _e(v.get("municipio") or v["ibge"])
            if v["ibge"] in conferidas_por:
                nome = f"<a href='camara/{_e(v['ibge'])}/index.html'>{nome}</a>"
            conf = (_num(conferidas_por[v["ibge"]]) if v["ibge"] in conferidas_por
                    else "<span class='apagado'>em coleta</span>")
            linhas.append(f"<tr><td>{nome}</td><td class='n'>{_num(v.get('populacao'))}</td>"
                          f"<td class='n'>{_num(v.get('votacoes'))}</td><td class='n'>{conf}</td></tr>")
        c.append(f"<h2>{_e(UFS.get(uf, uf))} <span class='apagado'>· {len(por_uf[uf])}</span></h2>"
                 "<div class='tab'><table><tr><th>Município</th><th class='n'>Habitantes</th>"
                 "<th class='n'>Votações no SAPL</th><th class='n'>Conferidas</th></tr>"
                 + "".join(linhas) + "</table></div>")
    (destino / "index.html").write_text(_pagina("Legis", "".join(c), "", completo=not artefato),
                                        encoding="utf-8")
    return {"camaras_com_pagina": len(conferidas_por), "paginas": paginas + 1,
            "votacoes_conferidas": total_ok, "ativas": len(vivas), "congresso": congresso, "senado": senado,
            "publicado": False}
