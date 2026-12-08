#!/usr/bin/env python3
"""Votos nominais da ALEMS (Mato Grosso do Sul), no formato dos índices de pessoa.

    python3 coleta/indices/assembleias/ms.py --minutos 60            # coleta (retomável) e grava dados/indices/al-ms.json
    python3 coleta/indices/assembleias/ms.py --sem-rede               # refaz o índice só com o que está no cache

Fonte (lida da página em 12/11/2026, sem cópia do arquivo): Portal da Transparência da ALEMS, "Atas das Reuniões" >
"Sessões Ordinárias" > "Notas Taquigráficas" > ano > mês > PDF por sessão
(http://www.transparencia.al.ms.gov.br/pages/index.php/gerdocumento/2040). Cada PDF é a ata da sessão ("ATA Nº <n> <n>ª
SESSÃO ORDINÁRIA REALIZADA EM <data>"); votação nominal vem como chamada, uma linha por deputado:
"DEPUTADO <NOME> (<Partido>): Sim.", seguida do total por extenso ("São <n> votos favoráveis e ...").

O que a ata não traz: lista nominal de presença (só "verificada a lista de presença", o total de presentes e as
ausências justificadas). Por isso `presenca` vai em `nao_publicado`.

Conferência embutida: cada votação nominal só entra se o número de "Sim" e de "Não" lidos bater com o placar por
extenso da própria ata; a que não bate vai para `divergentes`, com a URL.

Educação: robots.txt de cada origem lido antes do primeiro pedido (e a coleta para se ele proibir); Crawl-delay
obedecido, intervalo mínimo de --espera; um pedido por vez; User-Agent do projeto (legis/rede.py); TLS
verificado; 401/403/429/CAPTCHA/checagem de robô encerram a coleta. Precisa de pdftotext (poppler) ou pypdf.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from coleta.indices.assembleias.documentos import *  # noqa: E402,F403  (cliente, PDF, cadastro e casamento comuns)

CASA = "al-ms"
UF = "MS"
NOME_CASA = "Assembleia Legislativa do Estado de Mato Grosso do Sul"
RAIZ_ATAS = "http://www.transparencia.al.ms.gov.br/pages/index.php/gerdocumento/2040"
# categorias seguidas a partir da raiz, pelo texto do link (o resto, como CCJR e Solenes, fica de fora)
SEGUIR = re.compile(r"^(sess(ões|oes) (ordin|extraordin)[a-zá]+|notas taquigr[áa]ficas|ata|\d{4}|"
                    r"jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)$", re.I)
_MES = {m: i + 1 for i, m in enumerate("jan fev mar abr mai jun jul ago set out nov dez".split())}


def ler_categoria(html_txt, base):
    """Pasta do portal: links 'Rótulo +' para outras pastas e linhas de tabela com PDF em /uploads/."""
    pastas = []
    for href, rotulo in re.findall(r'(?is)<a\b[^>]*?href="([^"]*gerdocumento/\d+)"(?:[^>"\']|"[^"]*"|\'[^\']*\')*>(.*?)</a>',
                                   html_txt):
        texto = sem_tags(rotulo)
        texto = re.sub(r"\s*\+\s*$", "", texto)
        pastas.append((texto, urllib.parse.urljoin(base, href)))
    docs = []
    for linha in re.findall(r"(?is)<tr\b.*?</tr>", html_txt):
        m = re.search(r'href="([^"]*/uploads/[^"]+\.pdf)"', linha, re.I)
        if not m:
            continue
        texto = " ".join(html_para_linhas(linha))
        d = re.search(r"(\d{2})-(\d{2})-(\d{4})", texto)
        tipo = re.search(r"\b(ORDIN[ÁA]RIA|EXTRAORDIN[ÁA]RIA|SOLENE)\b", texto, re.I)
        docs.append({"url": urllib.parse.urljoin(base, m.group(1)),
                     "data": f"{d.group(3)}-{d.group(2)}-{d.group(1)}" if d else None,
                     "tipo": tipo.group(1).upper() if tipo else None})
    return pastas, docs


_VOTO = re.compile(r"DEPUTAD[OA]\s+([^()\n]{2,60}?)\s*\(([^()\n]{1,40})\)\s*[—–-]+\s*"
                   r"(Sim|N[ãa]o|Absten[çc][ãa]o|Ausente|Obstru[çc][ãa]o|Votou)\s*[.;]?", re.I)
_MATERIA = re.compile(r"(Projeto de Lei Complementar|Projeto de Lei|Proposta de Emenda Constitucional|"
                      r"Proposta de Emenda [àa] Constitui[çc][ãa]o|Projeto de Resolu[çc][ãa]o|"
                      r"Projeto de Decreto Legislativo|Veto(?: Total| Parcial)?)\s+n[º°o.]*\s*(\d+)\s*/\s*(\d{4})", re.I)
_PLACAR = re.compile(r"S[ãa]o\s+([a-zà-ú0-9 ]+?)\s+votos?\s+favor[áa]ve(?:is|l)\s+e\s+([a-zà-ú0-9 ]+?)\s+"
                     r"votos?\s+contr[áa]rios?", re.I)
_CABECALHO = re.compile(r"ATA\s+N[º°o.]*\s*(\d+)\s+(\d+)\s*[ªa]?\s*SESS[ÃA]O\s+(ORDIN[ÁA]RIA|EXTRAORDIN[ÁA]RIA)"
                        r"\s+REALIZADA\s+EM\s+(\d{2})/(\d{2})/(\d{4})", re.I)


def _voto_norm(v):
    n = norm(v)
    return {"sim": "sim", "nao": "nao", "abstencao": "abstencao", "ausente": "ausente", "obstrucao": "obstrucao",
            "votou": "votou"}.get(n, n)


def ler_ata(texto):
    """Votações nominais de uma ata. Cada uma: matéria, linhas (nome, partido, voto), placar por extenso, bate?"""
    t = re.sub(r"\s+", " ", texto)
    cab = _CABECALHO.search(t)
    sessao = None
    if cab:
        sessao = {"ata": int(cab.group(1)), "numero": int(cab.group(2)), "tipo": cab.group(3).upper(),
                  "data": f"{cab.group(6)}-{cab.group(5)}-{cab.group(4)}"}
    blocos, atual, fim_ant = [], [], None
    for m in _VOTO.finditer(t):
        if atual and (m.start() - fim_ant) > 40:
            blocos.append(atual)
            atual = []
        atual.append(m)
        fim_ant = m.end()
    if atual:
        blocos.append(atual)
    votacoes = []
    for bloco in blocos:
        ini, fim = bloco[0].start(), bloco[-1].end()
        materias = list(_MATERIA.finditer(t[max(0, ini - 2500):ini]))
        mat = materias[-1] if materias else None
        plac = _PLACAR.search(t[fim:fim + 500])
        linhas = [{"nome": limpar_nome(m.group(1)), "partido": m.group(2).strip(), "voto": _voto_norm(m.group(3))}
                  for m in bloco]
        sim = sum(1 for x in linhas if x["voto"] == "sim")
        nao = sum(1 for x in linhas if x["voto"] == "nao")
        fav = numero_extenso(plac.group(1)) if plac else None
        con = numero_extenso(plac.group(2)) if plac else None
        votacoes.append({
            "materia": f"{mat.group(1)} {int(mat.group(2))}/{mat.group(3)}" if mat else None,
            "linhas": linhas, "sim": sim, "nao": nao,
            "placar": {"favoraveis": fav, "contrarios": con, "texto": plac.group(0) if plac else None},
            "placar_bate": plac is not None and fav == sim and con == nao,
        })
    return sessao, votacoes


def coletar(cli, desde, ate, log, lista):
    """Percorre as pastas a partir da raiz, grava a lista de PDFs da janela em `lista` e baixa os que faltam."""
    vistos, docs, fila = set(), [], [("raiz", RAIZ_ATAS)]
    while fila:
        rotulo, url = fila.pop(0)
        if url in vistos:
            continue
        vistos.add(url)
        caminho = cli.baixar(url, ".html", renovar=True)
        pastas, achados = ler_categoria(caminho.read_text("utf-8", "replace"), url)
        for texto, u in pastas:
            n = norm(texto)
            if not SEGUIR.match(texto) and not SEGUIR.match(n):
                continue
            if re.fullmatch(r"\d{4}", n) and not (desde.year <= int(n) <= ate.year):
                continue
            if n[:3] in _MES and re.fullmatch(r"\d{4}", norm(rotulo)):
                ano = int(norm(rotulo))
                if dt.date(ano, _MES[n[:3]], 28) < desde.replace(day=1):
                    continue
            fila.append((texto, u))
        for d in achados:
            if d["data"] and desde.isoformat() <= d["data"] <= ate.isoformat():
                docs.append(d)
    antigos = {d["url"]: d for d in (json.loads(lista.read_text()) if lista.exists() else [])}
    for d in docs:
        if antigos.get(d["url"], {}).get("nao_achado"):
            d["nao_achado"] = True
    gravar_json(lista, docs)
    log(f"{len(docs)} PDFs na janela; baixando os que faltam")
    for d in docs:
        try:
            cli.baixar(d["url"], ".pdf")
        except NaoAchado:
            d["nao_achado"] = True
            gravar_json(lista, docs)
    return docs


def montar(docs, cache_cli, cadastro, desde, ate, estado):
    pessoas, sem_cad, candidatos = {}, {}, {}
    divergentes, votacoes_ok, sessoes = [], 0, set()
    for d in sorted(docs, key=lambda x: (x["data"] or "", x["url"])):
        arq = cache_cli.arquivo(d["url"], ".pdf")
        if not arq.exists():
            continue
        sessao, votacoes = ler_ata(pdf_texto(arq))
        chave = (sessao["data"], sessao["tipo"], sessao["numero"]) if sessao else d["url"]
        if chave in sessoes:
            continue        # a mesma sessão em duas pastas (notas taquigráficas e ata) conta uma vez
        sessoes.add(chave)
        for i, v in enumerate(votacoes):
            ident = f"{d['url']}#votacao-{i + 1}"
            if not v["placar_bate"]:
                divergentes.append({"prova": ident, "data": d["data"], "materia": v["materia"], "sim": v["sim"],
                                    "nao": v["nao"], "placar": v["placar"]})
                continue
            votacoes_ok += 1
            for ln in v["linhas"]:
                pid, cands = casar(ln["nome"], ln["partido"], cadastro)
                alvo = pessoas.setdefault(pid, {"aparicoes": 0, "votou": 0, "ausente": 0, "outros": {},
                                                 "prova": ident}) if pid else \
                    sem_cad.setdefault(f"{ln['nome']} ({ln['partido']})", {"aparicoes": 0, "votou": 0, "ausente": 0,
                                                                          "outros": {}, "prova": ident})
                if not pid and cands:
                    candidatos[f"{ln['nome']} ({ln['partido']})"] = [c["pid"] for c in cands]
                alvo["aparicoes"] += 1
                if ln["voto"] in ("sim", "nao", "abstencao", "votou"):
                    alvo["votou"] += 1
                elif ln["voto"] == "ausente":
                    alvo["ausente"] += 1
                else:
                    alvo["outros"][ln["voto"]] = alvo["outros"].get(ln["voto"], 0) + 1
    def bloco(x):
        b = {"nominais_da_casa": votacoes_ok, "votou": x["votou"], "ausente": x["ausente"],
             "nao_consta": votacoes_ok - x["aparicoes"], "prova": x["prova"]}
        if x["outros"]:
            b["outros"] = x["outros"]
        return {"votos": b}
    casados = {c["pid"] for c in cadastro}
    return {
        "casa": CASA, "nome_casa": NOME_CASA, "gerado_em": agora_utc(),
        "janela": {"desde": desde.isoformat(), "ate": ate.isoformat()},
        "fontes": {"votos": RAIZ_ATAS},
        "regras": {
            "votos": ("votação nominal = bloco de chamada na ata da sessão ('DEPUTADO X (PARTIDO) — Sim.') cujo "
                      "número de Sim e Não bate com o placar por extenso da própria ata; votou = Sim, Não ou "
                      "Abstenção; ausente = a ata escreve 'Ausente'; nao_consta = votações nominais da janela em "
                      "que o nome não aparece na chamada (a ata não diz se estava ausente ou presente sem votar)"),
        },
        "nao_publicado": ["presenca"],
        "nao_publicado_motivo": {"presenca": ("as atas citam 'verificada a lista de presença' e o total de presentes, "
                                              "mas não reproduzem a lista nominal; só as ausências justificadas")},
        "nao_coletado": ["autoria", "relatoria"],
        "nao_coletado_motivo": {"autoria": "SGPL atrás de checagem de robô ('Validando acesso...'), não contornada",
                                "relatoria": "idem"},
        "pessoas": {pid: bloco(x) for pid, x in sorted(pessoas.items())},
        "sem_cadastro": {k: bloco(x) for k, x in sorted(sem_cad.items())},
        "candidatos_cadastro": candidatos,
        "cadastro_sem_casamento": sorted(casados - set(pessoas)),
        "divergentes": divergentes,
        "coleta": dict(estado, atas_lidas=len(sessoes), votacoes_nominais=votacoes_ok + len(divergentes),
                       votacoes_placar_bate=votacoes_ok),
    }


def main(argv=None):
    a = argumentos_comuns(argparse.ArgumentParser(description=__doc__.split("\n")[0]), CASA).parse_args(argv)
    desde, ate = dt.date.fromisoformat(a.desde), dt.date.fromisoformat(a.ate)
    cli = Cliente(a.cache, a.minutos, a.espera)
    lista = Path(a.cache) / "documentos.json"
    estado = {"completa": False, "bloqueio": None, "pedidos": 0}
    docs = json.loads(lista.read_text()) if lista.exists() else []
    if not a.sem_rede:
        try:
            docs = coletar(cli, desde, ate, cli.log, lista)
            estado["completa"] = True
        except PrazoEsgotado:
            docs = json.loads(lista.read_text()) if lista.exists() else docs
            cli.log("prazo esgotado: rode de novo para continuar")
        except Bloqueio as e:
            docs = json.loads(lista.read_text()) if lista.exists() else docs
            estado["bloqueio"] = f"{e} ({agora_utc()})"
            cli.log(f"BLOQUEADO: {e}")
    estado["pedidos"] = cli.pedidos
    estado["faltam"] = sum(1 for d in docs if not cli.arquivo(d["url"], ".pdf").exists() and not d.get("nao_achado"))
    indice = montar(docs, cli, carregar_cadastro(UF, a.cadastro), desde, ate, estado)
    gravar_json(a.saida, indice)
    print(json.dumps(indice["coleta"], ensure_ascii=False))
    return 0 if not estado["bloqueio"] else 2


if __name__ == "__main__":
    sys.exit(main())
