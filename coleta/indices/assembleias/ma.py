#!/usr/bin/env python3
"""Presença em plenário da ALEMA (Maranhão), tirada do Diário da Assembleia, no formato dos índices de pessoa.

    python3 coleta/indices/assembleias/ma.py --minutos 60             # descobre e baixa Diários, grava dados/indices/al-ma.json
    python3 coleta/indices/assembleias/ma.py --urls lista.txt          # usa uma lista de URLs de Diário (uma por linha)
    python3 coleta/indices/assembleias/ma.py --sem-rede                # refaz o índice só com o cache

Fonte (lida da página em 12/11/2026, sem cópia do arquivo): Diário da Assembleia em PDF,
https://www.al.ma.leg.br/sitealema/wp-content/uploads/<ano>/<mês>/DIARIO_<n>_<dd.mm.aaaa>.pdf (o nome varia:
"DIARIO_<n>__<dd.mm.aaaa>.pdf", "DIARIO_<n>_<dd.mm.aaaa>-2.pdf"). A ata da sessão traz uma frase "presentes os Senhores
Deputados: ..." e outra "Ausentes os Senhores Deputados: ...", com os nomes separados por vírgula e "e".

Descoberta dos Diários: o site é WordPress; o coletor pede a API REST padrão do WordPress
(/sitealema/wp-json/wp/v2/media?search=DIARIO, documentada em developer.wordpress.org/rest-api) e fica só com PDFs
"DIARIO_*". Essa rota não foi amostrada (a leitura foi recusada); se ela não existir ou o robots proibir, a
coleta para e diz isso, e a alternativa é --urls com a lista de Diários.

Casamento: a ata dá só o nome (sem partido nem id), e nome sozinho não casa; por isso as contagens vão
para `sem_cadastro` (por nome, como a ata escreve) e o par nome -> id do cadastro, quando o nome é único na casa, vai
em `candidatos_cadastro` para uma pessoa conferir.

Educação: robots lido antes e respeitado, Crawl-delay, um pedido por vez, User-Agent
do projeto (legis/rede.py), TLS verificado, bloqueio encerra a coleta. Precisa de pdftotext (poppler) ou pypdf.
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

CASA = "al-ma"
UF = "MA"
NOME_CASA = "Assembleia Legislativa do Estado do Maranhão"
MIDIA = "https://www.al.ma.leg.br/sitealema/wp-json/wp/v2/media?search=DIARIO&per_page=100&page={pagina}" \
        "&orderby=date&order=desc&after={desde}T00:00:00"
_ABREV = re.compile(r"\b(Dr|Dra|Sr|Sra|Prof|Profa|Pe|Cel|Ten|Cap|Sgt|Maj|Gen|Des|Min)$", re.I)
_PRESENTES = re.compile(r"presentes\s+(?:os|as)\s+Senhor(?:es|as)\s+Deputad(?:os|as)\s*:\s*", re.I)
_AUSENTES = re.compile(r"Ausentes\s+(?:os|as)\s+Senhor(?:es|as)\s+Deputad(?:os|as)\s*:\s*", re.I)
_JUSTIF = re.compile(r"justificad", re.I)
_SESSAO = re.compile(r"Sess[ãa]o\s+(Ordin[áa]ria|Extraordin[áa]ria|Solene|Especial)\b(.{0,200}?)\brealizada\s+"
                     r"(?:no\s+dia\s+|em\s+)?((?:\d{1,2}|[a-zà-ú ]+?)\s+de\s+[a-zç]+\s+de\s+"
                     r"(?:\d{4}|dois\s+mil(?:\s+e\s+[a-zà-ú ]+?)?))"
                     r"(?=[,.;]|\s+(?:às|as|no|na|sob|com)\b)", re.I)
DELIBERATIVAS = {"ordinaria", "extraordinaria"}


def ler_midia(json_txt):
    """Resposta de /wp-json/wp/v2/media: [{id, date, source_url, ...}] -> URLs de PDF de Diário."""
    out, dados = [], json.loads(json_txt)
    if not isinstance(dados, list):
        return out
    for item in dados:
        u = item.get("source_url") or ""
        if re.search(r"/DIARIO_[^/]*\.pdf$", u, re.I):
            out.append({"url": u, "publicado": (item.get("date") or "")[:10]})
    return out


_INICIAL = re.compile(r"(?:^|[\s,])[A-ZÀ-Ú]$")      # "Fulana M. Exemplo"


def _ate_ponto(t, ini):
    """Fim da lista de nomes: primeiro '.' que não fecha abreviação (Dr., Sr., Prof.) nem inicial (M.)."""
    i = ini
    while True:
        j = t.find(".", i)
        if j < 0:
            return len(t)
        if not _ABREV.search(t[ini:j]) and not _INICIAL.search(t[ini:j]):
            return j
        i = j + 1


def separar_nomes(lista):
    partes = re.split(r",\s*|\s+e\s+(?=[A-ZÀ-Ú])", lista.strip())
    return [re.sub(r"\s+", " ", p).strip(" .;") for p in partes if p.strip(" .;")]


def ler_diario(texto):
    """Sessões com lista nominal: tipo, data (por extenso na ata), presentes, ausentes, se cita justificativa."""
    t = re.sub(r"-\s*\n\s*", "", texto)            # hifenização de fim de linha
    t = re.sub(r"\s+", " ", t)
    sessoes = []
    for m in _PRESENTES.finditer(t):
        fim = _ate_ponto(t, m.end())
        presentes = separar_nomes(t[m.end():fim])
        resto = t[fim:fim + 1500]
        a = _AUSENTES.search(resto)
        ausentes, just = [], False
        if a and a.start() < 300:
            fa = _ate_ponto(resto, a.end())
            ausentes = separar_nomes(resto[a.end():fa])
            just = bool(_JUSTIF.search(resto[a.start():fa + 200]))
        antes = list(_SESSAO.finditer(t[max(0, m.start() - 4000):m.start()]))
        s = antes[-1] if antes else None
        data = data_extenso(s.group(3)) if s else None
        sessoes.append({"tipo": norm(s.group(1)) if s else None, "data": data.isoformat() if data else None,
                        "presentes": presentes, "ausentes": ausentes, "cita_justificativa": just,
                        "trecho": t[m.start():m.start() + 120]})
    return sessoes


def montar(diarios, cli, cadastro, desde, ate, estado):
    porno, vistas, sem_data, nao_deliberativas, fora_lista = {}, {}, [], 0, {}
    nomes_cadastro = {norm(c["nome"]): c for c in cadastro}
    for d in sorted(diarios, key=lambda x: x["url"]):
        arq = cli.arquivo(d["url"], ".pdf")
        if not arq.exists():
            continue
        for s in ler_diario(pdf_texto(arq)):
            if not s["data"]:
                sem_data.append({"prova": d["url"], "trecho": s["trecho"]})
                continue
            if s["tipo"] not in DELIBERATIVAS:
                nao_deliberativas += 1
                continue
            if not (desde.isoformat() <= s["data"] <= ate.isoformat()):
                continue
            chave = (s["data"], s["tipo"], tuple(s["presentes"]))
            if chave in vistas:
                continue                      # a mesma ata republicada em outro Diário conta uma vez
            vistas[chave] = dict(s, prova=d["url"])
    sessoes = list(vistas.values())
    for s in sessoes:
        for nome in s["presentes"] + s["ausentes"]:
            if norm(nome) not in nomes_cadastro:
                fora_lista[nome] = fora_lista.get(nome, 0) + 1
    todos = sorted({n for s in sessoes for n in s["presentes"] + s["ausentes"]})
    sem_cad, candidatos = {}, {}
    for nome in todos:
        b = {"sessoes": len(sessoes), "presente": 0, "falta": 0, "justificada": 0, "sem_registro": 0, "prova": None}
        for s in sessoes:
            if nome in s["presentes"]:
                b["presente"] += 1
            elif nome in s["ausentes"]:
                b["falta"] += 1
                b["prova"] = b["prova"] or s["prova"]
            else:
                b["sem_registro"] += 1
        b["prova"] = b["prova"] or sessoes[0]["prova"]
        sem_cad[nome] = {"presenca": b}
        c = nomes_cadastro.get(norm(nome))
        if c:
            candidatos[nome] = c["pid"]
    return {
        "casa": CASA, "nome_casa": NOME_CASA, "gerado_em": agora_utc(),
        "janela": {"desde": desde.isoformat(), "ate": ate.isoformat()},
        "fontes": {"presenca": "https://www.al.ma.leg.br/sitealema/wp-content/uploads/ (Diário da Assembleia, PDF)"},
        "regras": {"presenca": ("sessão = ata de sessão ordinária ou extraordinária publicada no Diário com a frase "
                                "'presentes os Senhores Deputados:'; presente = nome nessa lista; falta = nome na lista "
                                "'Ausentes os Senhores Deputados:' (a ata não diz se a ausência foi justificada, então "
                                "justificada fica 0 salvo quando o trecho diz 'justificad'); sem_registro = nome que "
                                "não está em nenhuma das duas listas daquela sessão. A data é a da ata, por extenso, "
                                "não a da edição do Diário")},
        "nao_publicado": ["votos"],
        "nao_publicado_motivo": {"votos": ("as votações do plenário são simbólicas; o Diário nomeia só abstenções "
                                           "(ex.: Diário nº 050, 26/03/2026)")},
        "nao_coletado": ["autoria", "relatoria"],
        "nao_coletado_motivo": {"autoria": "SAPL da casa com certificado vencido e conexão caindo (11/11/2026)",
                                "relatoria": "idem"},
        "pessoas": {},
        "sem_cadastro": sem_cad,
        "sem_cadastro_motivo": "a ata traz só o nome, e o Legis não casa pessoa só pelo nome",
        "candidatos_cadastro": candidatos,
        "nomes_fora_do_cadastro": fora_lista,
        "sessoes_sem_data": sem_data,
        "coleta": dict(estado, diarios=len(diarios), sessoes_com_lista=len(sessoes),
                       sessoes_nao_deliberativas=nao_deliberativas,
                       presentes_mais_ausentes_por_sessao=sorted({len(s["presentes"]) + len(s["ausentes"])
                                                                  for s in sessoes})),
    }


def main(argv=None):
    p = argumentos_comuns(argparse.ArgumentParser(description=__doc__.split("\n")[0]), CASA)
    p.add_argument("--urls", help="arquivo com URLs de Diários (uma por linha), no lugar da descoberta")
    a = p.parse_args(argv)
    desde, ate = dt.date.fromisoformat(a.desde), dt.date.fromisoformat(a.ate)
    cli = Cliente(a.cache, a.minutos, a.espera)
    lista = Path(a.cache) / "diarios.json"
    diarios = json.loads(lista.read_text()) if lista.exists() else []
    estado = {"completa": False, "bloqueio": None}
    if not a.sem_rede:
        try:
            conhecidas = {d["url"] for d in diarios}
            if a.urls:
                novas = [{"url": u.strip()} for u in Path(a.urls).read_text().splitlines() if u.strip()]
            else:
                novas, pagina = [], 1
                while True:
                    try:
                        arq = cli.baixar(MIDIA.format(pagina=pagina, desde=desde.isoformat()), ".json", renovar=True)
                    except NaoAchado:
                        break
                    itens = ler_midia(arq.read_text("utf-8", "replace") or "[]")
                    if not itens and pagina > 1:
                        break
                    novas += itens
                    if not itens:
                        break
                    pagina += 1
            diarios += [d for d in novas if d["url"] not in conhecidas]
            gravar_json(lista, diarios)
            for d in diarios:
                try:
                    cli.baixar(d["url"], ".pdf")
                except NaoAchado:
                    d["nao_achado"] = True
                    gravar_json(lista, diarios)
            estado["completa"] = True
        except PrazoEsgotado:
            cli.log("prazo esgotado: rode de novo para continuar")
        except Bloqueio as e:
            estado["bloqueio"] = f"{e} ({agora_utc()})"
            cli.log(f"BLOQUEADO: {e}")
        except (json.JSONDecodeError, ValueError) as e:
            estado["bloqueio"] = f"descoberta pela API do WordPress não devolveu JSON ({e}); use --urls"
            cli.log(estado["bloqueio"])
    estado["pedidos"] = cli.pedidos
    estado["faltam"] = sum(1 for d in diarios if not cli.arquivo(d["url"], ".pdf").exists() and not d.get("nao_achado"))
    indice = montar(diarios, cli, carregar_cadastro(UF, a.cadastro), desde, ate, estado)
    gravar_json(a.saida, indice)
    print(json.dumps(indice["coleta"], ensure_ascii=False))
    return 0 if not estado["bloqueio"] else 2


if __name__ == "__main__":
    sys.exit(main())
