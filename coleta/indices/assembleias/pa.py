#!/usr/bin/env python3
"""Votos nominais da ALEPA (Pará), no formato dos índices de pessoa.

    python3 coleta/indices/assembleias/pa.py --minutos 30             # coleta (retomável) e grava dados/indices/al-pa.json
    python3 coleta/indices/assembleias/pa.py --sem-rede                # refaz o índice só com o cache

Fonte (lida da página em 12/11/2026, sem cópia do arquivo):
https://www.alepa.pa.gov.br/Home/Page/VotacoesNominais lista as
votações nominais com links Legislativo/DetalhesVotacaoNominal?IdProposicao=<p>&IdVotacao=<v>&type=PDF (e DOC).
O PDF de uma votação traz blocos por voto ("SIM", "NÃO", "ABSTENÇÃO", "NÃO VOTARAM", cada um com "Quantidade: n"),
cada um com a tabela "Nome Partido". A página-índice só mostrou as votações de um dia: o histórico cresce a cada
execução (o cache guarda o que já foi visto); o passado fica para LAI.

Conferência embutida: uma votação só entra se, em todo bloco, o número de nomes lidos for igual ao "Quantidade"
impresso; senão vai para `divergentes`. Layout do texto do PDF (colunas) não foi amostrado: a leitura devolveu
o conteúdo, não o texto do pdftotext; o teste correspondente está marcado assim.

"NÃO VOTARAM" junta quem estava presente sem votar e quem estava fora: vai como `nao_votou`, sem dividir.

Educação: robots lido antes e respeitado, Crawl-delay, um pedido por vez, User-Agent
do projeto (legis/rede.py), TLS verificado, bloqueio encerra a coleta. Precisa de pdftotext ou pypdf.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from coleta.indices.assembleias.documentos import *  # noqa: E402,F403  (cliente, PDF, cadastro e casamento comuns)

CASA = "al-pa"
UF = "PA"
NOME_CASA = "Assembleia Legislativa do Estado do Pará"
INDICE = "https://www.alepa.pa.gov.br/Home/Page/VotacoesNominais"
DETALHE = "https://www.alepa.pa.gov.br/Legislativo/DetalhesVotacaoNominal?IdProposicao={p}&IdVotacao={v}&type=PDF"
CATEGORIAS = {"sim": "sim", "nao": "nao", "abstencao": "abstencao", "nao votaram": "nao_votou",
              "obstrucao": "obstrucao", "ausente": "ausente", "ausentes": "ausente"}


def ler_indice(html_txt):
    """Votações listadas: (IdProposicao, IdVotacao) com o texto da linha (data, matéria, turno)."""
    achados = {}
    for m in re.finditer(r"DetalhesVotacaoNominal\?IdProposicao=(\d+)(?:&amp;|&)IdVotacao=(\d+)", html_txt):
        chave = (m.group(1), m.group(2))
        if chave in achados:
            continue
        trecho = html_txt[max(0, m.start() - 800):m.start() + 400]
        texto = " ".join(html_para_linhas(trecho))
        data = re.findall(r"(\d{2})/(\d{2})/(\d{4})", texto)
        turno = re.findall(r"(\d)\s*º\s*turno", texto, re.I)
        achados[chave] = {"id_proposicao": chave[0], "id_votacao": chave[1],
                          "data_indice": f"{data[-1][2]}-{data[-1][1]}-{data[-1][0]}" if data else None,
                          "turno": int(turno[-1]) if turno else None,
                          "url": DETALHE.format(p=chave[0], v=chave[1])}
    return list(achados.values())


def _categoria(texto):
    n = norm(re.sub(r"Quantidade\s*:\s*\d+", "", texto, flags=re.I))
    return CATEGORIAS.get(n)


def ler_votacao(texto):
    """Blocos de voto do PDF. Devolve cabeçalho, linhas (nome, partido, voto), quantidades impressas e se bate."""
    linhas_txt = [ln.rstrip() for ln in texto.splitlines()]
    plano = re.sub(r"\s+", " ", texto)
    cab = {}
    m = re.search(r"Sess[ãa]o\s+(Ordin[áa]ria|Extraordin[áa]ria)\s+n[º°o.]*\s*(\d+)", plano, re.I)
    if m:
        cab["sessao"] = f"{m.group(1).capitalize()} {m.group(2)}"
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", plano)
    if m:
        cab["data"] = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    m = re.search(r"(Projeto de Lei Complementar|Projeto de Lei|Proposta de Emenda [^\n]{0,30}?|Projeto de "
                  r"Resolu[çc][ãa]o|Projeto de Decreto Legislativo|Veto[^\n]{0,20}?)\s+N\s*[º°o.]*\s*(\d+)\s*/\s*(\d{4})",
                  plano, re.I)
    if m:
        cab["materia"] = f"{m.group(1).strip()} {int(m.group(2))}/{m.group(3)}"
    m = re.search(r"(\d)\s*º\s*turno", plano, re.I)
    if m:
        cab["turno"] = int(m.group(1))
    atual, quant, nomes = None, {}, []
    for ln in linhas_txt:
        s = ln.strip()
        if not s:
            continue
        cat = _categoria(s)
        q = re.search(r"Quantidade\s*:\s*(\d+)", s, re.I)
        if cat:
            atual = cat
            quant.setdefault(atual, None)
            if q:
                quant[atual] = int(q.group(1))
            continue
        if q and atual and re.fullmatch(r"Quantidade\s*:\s*\d+", s, re.I):
            quant[atual] = int(q.group(1))
            continue
        if atual is None:
            continue
        partes = [p.strip() for p in re.split(r"\s{2,}|\t", s) if p.strip()]
        if norm(" ".join(partes)) in ("nome partido", "nome", "partido"):
            continue
        if len(partes) == 2 and not re.search(r"\d", partes[0]):
            nomes.append({"nome": partes[0], "partido": partes[1], "voto": atual})
        elif len(partes) >= 3 and norm(partes[0]) in ("deputado", "deputada"):
            nomes.append({"nome": partes[1], "partido": partes[2], "voto": atual})
    contagem = {c: sum(1 for x in nomes if x["voto"] == c) for c in quant}
    bate = bool(quant) and all(quant[c] is not None and quant[c] == contagem[c] for c in quant)
    return {"cabecalho": cab, "linhas": nomes, "quantidade": quant, "lidos": contagem, "bate": bate}


def montar(votacoes, cli, cadastro, desde, ate, estado):
    pessoas, sem_cad, candidatos, divergentes, ok = {}, {}, {}, [], []
    for v in sorted(votacoes, key=lambda x: (x.get("data_indice") or "", int(x["id_votacao"]))):
        arq = cli.arquivo(v["url"], ".pdf")
        if not arq.exists():
            continue
        r = ler_votacao(pdf_texto(arq))
        data = v.get("data_indice") or r["cabecalho"].get("data")      # a data do índice é a da votação
        if not data or not (desde.isoformat() <= data <= ate.isoformat()):
            continue
        if not r["bate"]:
            divergentes.append({"prova": v["url"], "data": data, "quantidade": r["quantidade"], "lidos": r["lidos"]})
            continue
        ok.append(v["url"])
        for ln in r["linhas"]:
            pid, cands = casar(ln["nome"], ln["partido"], cadastro)
            chave = pid or f"{ln['nome']} ({ln['partido']})"
            alvo = (pessoas if pid else sem_cad).setdefault(chave, {"votou": 0, "nao_votou": 0, "ausente": 0,
                                                                      "outros": {}, "aparicoes": 0, "prova": v["url"]})
            if not pid and cands:
                candidatos[chave] = [c["pid"] for c in cands]
            alvo["aparicoes"] += 1
            if ln["voto"] in ("sim", "nao", "abstencao"):
                alvo["votou"] += 1
            elif ln["voto"] in ("nao_votou", "ausente"):
                alvo[ln["voto"]] += 1
            else:
                alvo["outros"][ln["voto"]] = alvo["outros"].get(ln["voto"], 0) + 1
    n = len(ok)

    def bloco(x):
        b = {"nominais_da_casa": n, "votou": x["votou"], "nao_votou": x["nao_votou"],
             "nao_consta": n - x["aparicoes"], "prova": x["prova"]}
        if x["ausente"]:
            b["ausente"] = x["ausente"]
        if x["outros"]:
            b["outros"] = x["outros"]
        return {"votos": b}
    return {
        "casa": CASA, "nome_casa": NOME_CASA, "gerado_em": agora_utc(),
        "janela": {"desde": desde.isoformat(), "ate": ate.isoformat()},
        "fontes": {"votos": INDICE},
        "regras": {"votos": ("votação nominal = PDF da ALEPA por votação cujos blocos (SIM, NÃO, ABSTENÇÃO, NÃO "
                             "VOTARAM) têm tantos nomes quanto o 'Quantidade' impresso; votou = SIM, NÃO ou ABSTENÇÃO; "
                             "nao_votou = bloco 'NÃO VOTARAM' (a casa não separa presente sem voto de ausente); "
                             "nao_consta = votações da janela em que o nome não aparece em nenhum bloco")},
        "nao_publicado": [],
        "nao_coletado": ["presenca", "autoria", "relatoria"],
        "nao_coletado_motivo": {"presenca": "página de atas sem nenhuma ata no conteúdo lido (12/11/2026)",
                                "autoria": "página de proposições com 'Erro ao carregar os dados legislativos' (11/11)",
                                "relatoria": "não achado"},
        "pessoas": {k: bloco(x) for k, x in sorted(pessoas.items())},
        "sem_cadastro": {k: bloco(x) for k, x in sorted(sem_cad.items())},
        "candidatos_cadastro": candidatos,
        "cadastro_sem_casamento": sorted({c["pid"] for c in cadastro} - set(pessoas)),
        "divergentes": divergentes,
        "coleta": dict(estado, votacoes_listadas=len(votacoes), votacoes_bate=n, votacoes_divergentes=len(divergentes)),
    }


def main(argv=None):
    a = argumentos_comuns(argparse.ArgumentParser(description=__doc__.split("\n")[0]), CASA).parse_args(argv)
    desde, ate = dt.date.fromisoformat(a.desde), dt.date.fromisoformat(a.ate)
    cli = Cliente(a.cache, a.minutos, a.espera)
    lista = Path(a.cache) / "votacoes.json"
    votacoes = json.loads(lista.read_text()) if lista.exists() else []
    estado = {"completa": False, "bloqueio": None}
    if not a.sem_rede:
        try:
            pag = cli.baixar(INDICE, ".html", renovar=True)
            conhecidas = {(v["id_proposicao"], v["id_votacao"]) for v in votacoes}
            novas = [v for v in ler_indice(pag.read_text("utf-8", "replace"))
                     if (v["id_proposicao"], v["id_votacao"]) not in conhecidas]
            votacoes += novas
            gravar_json(lista, votacoes)
            cli.log(f"{len(novas)} votações novas no índice; {len(votacoes)} conhecidas")
            for v in votacoes:
                try:
                    cli.baixar(v["url"], ".pdf")
                except NaoAchado:
                    v["nao_achado"] = True
                    gravar_json(lista, votacoes)
            estado["completa"] = True
        except PrazoEsgotado:
            cli.log("prazo esgotado: rode de novo para continuar")
        except Bloqueio as e:
            estado["bloqueio"] = f"{e} ({agora_utc()})"
            cli.log(f"BLOQUEADO: {e}")
    estado["pedidos"] = cli.pedidos
    estado["faltam"] = sum(1 for v in votacoes if not cli.arquivo(v["url"], ".pdf").exists() and not v.get("nao_achado"))
    indice = montar(votacoes, cli, carregar_cadastro(UF, a.cadastro), desde, ate, estado)
    gravar_json(a.saida, indice)
    print(json.dumps(indice["coleta"], ensure_ascii=False))
    return 0 if not estado["bloqueio"] else 2


if __name__ == "__main__":
    sys.exit(main())
