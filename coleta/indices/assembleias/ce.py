#!/usr/bin/env python3
"""Votos nominais de plenário da ALECE (CE) pela planilha oficial de cada votação, no formato dos índices de pessoa.

Só biblioteca padrão (o XLSX é aberto com zipfile e XML). Roda pela rotina de coleta/indices/assembleias/rodar.sh.

    python3 coleta/indices/assembleias/ce.py --minutos 30 [--desde 2023-02-01]

Fontes (transparencia.al.ce.gov.br):
  votos   /consultas-gerais/votacao-nominal (lista) -> /uploads/votacao_nominal_materia_csv/<id>.xlsx e
          /uploads/votacao_nominal_materia/<id>.pdf, um par por matéria votada (fev/2023 em diante)
          PDF verificado em 12/11/2026 (lido da página, sem cópia do arquivo): cabeçalho com matéria, sessão e
          data, placar em quatro números (SIM NÃO ABSTENÇÃO BRANCO) e uma linha por deputado no formato
          "<n> <nome> <sigla> - <nome do partido> SIM(V)"; deputado sem voto aparece sem valor. XLSX:
          existe e é servido, mas o formato não foi amostrado (a leitura não abre binário). A lista foi lida em
          11/11; em 12/11 o robots.txt barrou a leitura. O coletor lê o robots.txt para o nosso agente e para se
          ele proibir.
  presença / autoria / relatoria: não publicados no portal da transparência (não achado); a API (/api, "acesso
          livre", 20 registros por pedido) não teve os endpoints lidos (catálogo).
O coletor só aceita a planilha cuja contagem por valor fecha com o placar da própria planilha; o resto vai para a
quarentena com o motivo, e a estrutura da primeira planilha vai para o relatório (sem nomes) para ajuste.
Casamento: nome e partido (a fonte publica os dois); o que não casar vai para sem_cadastro.
"""
from __future__ import annotations

import html as _html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from coleta.indices.assembleias.paginas import *  # noqa: E402,F403  (cliente, texto, cadastro e saída comuns)

import io
import xml.etree.ElementTree as ET
import zipfile

CASA, UF, NOME_CASA = "al-ce", "CE", "Assembleia Legislativa do Estado do Ceará"
HOST = "transparencia.al.ce.gov.br"
BASE = f"https://{HOST}"
URL_LISTA = f"{BASE}/consultas-gerais/votacao-nominal"
INDICES = ("votos",)
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
VALORES = {"SIM": "votou", "NAO": "votou", "ABSTENCAO": "votou", "BRANCO": "votou", "": "sem_voto_registrado"}
MAX_PAGINAS = 200


def xlsx_linhas(b):
    """Primeira planilha de um XLSX -> lista de linhas (lista de strings), só com biblioteca padrão."""
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        nomes = z.namelist()
        compart = []
        if "xl/sharedStrings.xml" in nomes:
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
                compart.append("".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")))
        folhas = sorted(n for n in nomes if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
        if not folhas:
            raise ErroFonte("XLSX sem planilha")
        raiz = ET.fromstring(z.read(folhas[0]))
    linhas = []
    for row in raiz.iter(f"{{{NS['m']}}}row"):
        cel = {}
        for c in row.findall("m:c", NS):
            ref = re.match(r"([A-Z]+)", c.get("r", "A"))
            col = 0
            for ch in ref.group(1):
                col = col * 26 + ord(ch) - 64
            v = c.find("m:v", NS)
            if c.get("t") == "s" and v is not None:
                val = compart[int(v.text)]
            elif c.get("t") == "inlineStr":
                val = "".join(t.text or "" for t in c.iter(f"{{{NS['m']}}}t"))
            else:
                val = v.text if v is not None else ""
            cel[col] = (val or "").strip()
        if cel:
            linhas.append([cel.get(i, "") for i in range(1, max(cel) + 1)])
    return linhas


def _voto(s):
    """'SIM(V)', 'NÃO (P)', '' -> ('SIM', 'V'|'P'|None)."""
    m = re.match(r"\s*([A-Za-zÀ-ú ]*?)\s*(?:\((V|P)\))?\s*$", s or "")
    return (normalizar_nome(m.group(1)), m.group(2)) if m else (normalizar_nome(s), None)


def parse_planilha(linhas):
    """-> {data, materia, placar{SIM,NAO,ABSTENCAO,BRANCO}, votos[{nome, partido, voto, modo}], placar_bate, motivo[]}"""
    motivo, placar, cab, votos = [], None, None, []
    tudo = " ".join(" ".join(l) for l in linhas)
    for i, l in enumerate(linhas):
        norm = [normalizar_nome(c) for c in l]
        if placar is None and {"SIM", "NAO", "ABSTENCAO", "BRANCO"} <= set(norm) and i + 1 < len(linhas):
            prox = linhas[i + 1]
            pos = {k: norm.index(k) for k in ("SIM", "NAO", "ABSTENCAO", "BRANCO")}
            try:
                placar = {k: int(float(prox[p])) for k, p in pos.items()}
            except (ValueError, IndexError):
                placar = None
        if cab is None and any(re.search(r"DEPUTAD|PARLAMENTAR|NOME", c) for c in norm) and any("VOTO" in c for c in norm):
            cab = {"nome": next(j for j, c in enumerate(norm) if re.search(r"DEPUTAD|PARLAMENTAR|NOME", c)),
                   "voto": next(j for j, c in enumerate(norm) if "VOTO" in c),
                   "partido": next((j for j, c in enumerate(norm) if "PARTIDO" in c), None)}
            continue
        if cab and len(l) > cab["nome"] and l[cab["nome"]] and not re.fullmatch(r"[\d\s.]*", l[cab["nome"]]):
            v, modo = _voto(l[cab["voto"]] if len(l) > cab["voto"] else "")
            votos.append({"nome": l[cab["nome"]], "partido": l[cab["partido"]] if cab["partido"] is not None and len(l) > cab["partido"] else "",
                          "voto": v, "modo": modo})
    if cab is None:
        motivo.append("cabeçalho (deputado/voto) não achado")
    if placar is None:
        motivo.append("placar SIM/NÃO/ABSTENÇÃO/BRANCO não achado")
    cont = {}
    for v in votos:
        cont[v["voto"]] = cont.get(v["voto"], 0) + 1
    estranhos = sorted(k for k in cont if k not in VALORES)
    if estranhos:
        motivo.append(f"valor de voto desconhecido: {estranhos}")
    if placar and any(placar[k] != cont.get(k, 0) for k in placar):
        motivo.append(f"placar {placar} != contagem {({k: cont.get(k, 0) for k in placar})}")
    nomes = [normalizar_nome(v["nome"]) for v in votos]
    if len(nomes) != len(set(nomes)):
        motivo.append("deputado repetido")
    data = re.search(r"Data\s*:?\s*(\d{2}/\d{2}/\d{4})", tudo)
    mat = re.search(r"MAT[ÉE]RIA\s*-\s*(.{0,160}?)(?=\s+RELAT|\s+\d+\.?ª|$)", tudo)
    return {"data": data_br(data.group(1)) if data else None, "materia": mat.group(1).strip() if mat else None,
            "placar": placar, "votos": votos, "contagem": cont, "placar_bate": not motivo, "motivo": motivo}


def parse_lista(html_):
    """Links das planilhas (e PDFs ao lado) na ordem da página."""
    xs = [urllib.parse.urljoin(BASE + "/", _html.unescape(u)) for u in
          re.findall(r'href="([^"]*/uploads/votacao_nominal_materia_csv/[^"]+\.xlsx)"', html_)]
    return list(dict.fromkeys(xs))


def _sigla(s):
    return normalizar_nome(re.split(r"\s+-\s+", s or "")[0])


def _partido_confere(pf, pc):
    a, b = _sigla(pf), normalizar_nome(pc)
    return bool(a and b) and (a == b or a.split()[0] == b.split()[0] or a.startswith(b) or b.startswith(a))


def indice_votos(votacoes, cadastro):
    por_nome = {}
    for d in cadastro:
        por_nome.setdefault(normalizar_nome(d["nome"]), []).append(d)
    pessoas, sem = {}, {}
    for vt in votacoes:
        for v in vt["votos"]:
            c = por_nome.get(normalizar_nome(v["nome"]), [])
            ok = len(c) == 1 and id_cadastro(c[0]) and _partido_confere(v["partido"], c[0].get("partido"))
            alvo = pessoas.setdefault(id_cadastro(c[0]), {}) if ok else sem.setdefault(f"{v['nome']} ({_sigla(v['partido'])})", {})
            b = alvo.setdefault("votos", {"nominais_da_casa": 0, "votou": 0, "sem_voto_registrado": 0})
            b["nominais_da_casa"] += 1
            b[VALORES[v["voto"]]] += 1
    return pessoas, sem


def coletar(args, cli=None):
    rel = {"casa": CASA, "inicio": agora()}
    prazo = Prazo(args.minutos)
    cache = Path(args.cache) if args.cache else RAIZ / "dados" / "indices" / "assembleias" / "cache" / "ce"
    cli = cli or Cliente(HOST, cache, prazo)
    try:
        cli.iniciar()
    except (Bloqueio, ErroFonte) as e:
        rel["bloqueios"] = {"robots": f"{agora()}: {e}"}
        return None, rel
    rel["robots"] = cli.robots_estado
    lidas, quarentena, links = [], [], []

    def _coleta():
        for p in range(1, MAX_PAGINAS):
            url = URL_LISTA if p == 1 else f"{URL_LISTA}?page={p}"
            novos = [u for u in parse_lista(pagina_seguinte(cli, url, p, fresco=True)) if u not in links]
            if not novos:
                break
            links.extend(novos)
        for u in links:
            vt = parse_planilha(xlsx_linhas(cli.get(u, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")))
            vt["xlsx"] = u
            if "estrutura_amostra" not in rel:
                rel["estrutura_amostra"] = {"xlsx": u, "linhas": len(vt["votos"]), "placar": vt["placar"], "motivo": vt["motivo"]}
            if vt["data"] and not (args.desde <= vt["data"] <= args.ate):
                continue
            (lidas if vt["placar_bate"] and vt["data"] else quarentena).append(vt)
    no_prazo(rel, "votos", _coleta)
    if any("votos" in rel.get(k, {}) for k in ("incompleto", "bloqueios", "erros")):
        lidas = []                        # lista parcial subcontaria nominais_da_casa: não grava; o cache retoma
    rel["votos"] = {"planilhas_listadas": len(links), "conferidas": len(lidas), "quarentena": len(quarentena),
                    "quarentena_motivos": [{"xlsx": q["xlsx"], "motivo": q["motivo"] or ["sem data"]} for q in quarentena[:60]]}
    pessoas, sem = indice_votos(lidas, carregar_cadastro(UF, args.cadastro)) if lidas else ({}, {})
    fontes, regras = {}, {}
    if lidas:
        fontes["votos"] = URL_LISTA
        regras["votos"] = ("votações nominais publicadas com planilha; entra só a planilha cuja contagem fecha com o placar "
                           "SIM/NÃO/ABSTENÇÃO/BRANCO dela mesma. Os quatro valores = votou; sem valor = sem voto registrado "
                           "(a fonte não diz se o deputado estava presente).")
    rel.update({"requisicoes": cli.requisicoes, "do_cache": cli.do_cache, "fim": agora()})
    idx = montar_indice(CASA, NOME_CASA, args.desde, args.ate, fontes, regras, [], pessoas, sem,
                        {"nao_coletado": {"presenca": "NÃO ACHADO no portal da transparência",
                                          "autoria": "API (CATÁLOGO) e páginas www2 não lidas",
                                          "relatoria": "NÃO ACHADO"},
                         "votacoes": [{"xlsx": v["xlsx"], "data": v["data"], "materia": v["materia"], "placar": v["placar"]} for v in lidas],
                         "relatorio": rel})
    return idx, rel


def main(argv=None):
    args = argumentos(__doc__.splitlines()[0], INDICES).parse_args(argv)
    idx, rel = coletar(args)
    gravar_json(RAIZ / "dados" / "indices" / "assembleias" / f"{CASA}-relatorio.json", rel)
    if idx is None:
        print(json.dumps(rel, ensure_ascii=False, indent=1))
        return 2
    gravar_json(Path(args.saida) if args.saida else RAIZ / "dados" / "indices" / f"{CASA}.json", idx)
    print(json.dumps({k: rel.get(k) for k in ("votos", "estrutura_amostra", "bloqueios", "erros", "incompleto")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
