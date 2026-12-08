#!/usr/bin/env python3
"""Fatia os arquivos grandes do portal por deputado, para a ficha não baixar os dados de todos.

Uso: fatiar.py <pasta dados do portal> [--baldes 32] [--baldes-votos 32]

Medido antes (gzip): a ficha de um deputado baixava 3,0 MB, quase tudo de dois arquivos com os 513 deputados:
proposicoes-2025-2026.json (5,5 MB cru) e ceap.json (2,5 MB cru); os comprovantes de um ano (ceap-docs-AAAA.json,
7 a 12 MB cru) vinham inteiros para mostrar as linhas de uma pessoa.

Os deputados vão em baldes (32 por padrão), não um arquivo por pessoa: um arquivo por pessoa daria ~4.000 arquivos,
acima do limite da prévia (511 por versão). balde(titular) = código % N para código numérico; para titular que não
é número (lideranças), a soma dos bytes UTF-8 do nome % N. É a mesma regra de balde() no portal.

Gera, sem tocar nos arquivos inteiros (eles continuam publicados, para quem quiser baixar tudo, e a busca e as
páginas de tema seguem usando o de proposições):
  ceap-indice.json                    ceap.json sem o detalhe por deputado: nome e, por ano, total, n, partido, uf
                                      (o que o ranking usa); meta, ranking, categorias e lideranças inteiros
  ceap/<balde>.json                   {titular: registro completo de ceap.json, idêntico}
  ceap-docs/<ano>/<balde>.json        {titular: comprovantes do ano}, com --baldes-docs baldes (8): as mesmas linhas do arquivo do ano, com a tabela de
                                      fornecedores reduzida aos que aparecem nelas (índices renumerados)
  proposicoes-dep/<balde>.json        {"deputados": nomes dos autores citados, "por_dep": {deputado: [índices]},
                                      "proposicoes": linhas}, com meta, situações e temas do arquivo inteiro
  discursos-texto/<casa>-<b>.json     o texto integral dos discursos, tirado de discursos/<casa>-<b>.json (que fica só
                                      com data, tipo, sumário, palavras-chave e link, e "t": 1 onde há texto). A ficha
                                      baixa a lista; o texto vem quando o leitor abre uma transcrição ou procura nelas.
                                      Idempotente: arquivo já dividido é conferido e deixado como está. Rodar depois de
                                      coleta/discursos/portal.py, que grava os baldes com o texto junto.
  vereadores-indice.json              vereadores.json sem a foto, para a busca por nome e as listas: um grupo por trecho
                                      contínuo de uma câmara, [c, prefixo do link, linhas], linha = [id, n, p, ult, r, sess, u]
                                      (p e sess nulos = ausentes; r nulo = "api"; u nulo = prefixo + id; nulos do fim cortados)
  vereadores/<balde>.json             {"vereadores": registros completos de vereadores.json, idênticos e na mesma ordem}, um
                                      balde por câmara: balde(c). A ficha e a página da câmara baixam só este arquivo.
  votos-camaras/<balde>.json          as votações nominais municipais por câmara, tiradas de votos/votos-municipais-<UF>.json:
                                      {"metas": {uf: meta}, "camaras": {ibge: {"uf", "camara", "votacoes", "fora"}}}, com
                                      balde(ibge) em --baldes-votos baldes. A ficha do vereador e a página da câmara baixam
                                      o balde da câmara, não o arquivo da UF inteira (até 6 MB cru em MG).
  fatias.json                         número de baldes, contagens e o sha256 de cada arquivo inteiro de origem

Confere antes de terminar: a soma das linhas fatiadas é igual à do arquivo inteiro, por arquivo; cada linha volta
idêntica ao trocar o índice do fornecedor; nenhum registro de ceap.json fica sem fatia. Falha alto se não fechar.
"""
from __future__ import annotations

import hashlib, json, re, shutil, sys
from pathlib import Path


def balde(titular, n: int) -> int:
    t = str(titular)
    return int(t) % n if re.fullmatch(r"\d+", t) else sum(t.encode("utf-8")) % n


def _grava(p: Path, obj) -> int:
    p.parent.mkdir(parents=True, exist_ok=True)
    b = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    p.write_bytes(b)
    return len(b)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class NaoFecha(Exception):
    pass


def _por_balde(d: dict, n: int) -> dict:
    out = {}
    for k, v in d.items():
        out.setdefault(balde(k, n), {})[k] = v
    return out


def fatiar_ceap(D: Path, n: int) -> dict:
    j = json.loads((D / "ceap.json").read_text(encoding="utf-8"))
    leve = {k: {"nome": r["nome"], "anos": {a: {c: v[c] for c in ("total", "n", "partido", "partidos", "partido_nota", "uf") if c in v}
                                           for a, v in r["anos"].items()}} for k, r in j["por_deputado"].items()}
    for b, regs in _por_balde(j["por_deputado"], n).items():
        _grava(D / "ceap" / f"{b}.json", regs)
    ind = {**{k: v for k, v in j.items() if k != "por_deputado"}, "por_deputado": leve,
           "fatiado": {"baldes": n, "detalhe": "ceap/<balde>.json", "origem": "ceap.json"}}
    tam = _grava(D / "ceap-indice.json", ind)
    volta = {}
    for p in (D / "ceap").glob("*.json"):
        volta.update(json.loads(p.read_text(encoding="utf-8")))
    if volta != j["por_deputado"]:
        raise NaoFecha("ceap: os baldes não reconstituem por_deputado")
    return {"deputados": len(j["por_deputado"]), "bytes_indice": tam}


def fatiar_docs(D: Path, n: int) -> dict:
    out, arquivos = {}, {}
    for arq in sorted(D.glob("ceap-docs-*.json")):
        ano = arq.stem.rsplit("-", 1)[1]
        j = json.loads(arq.read_text(encoding="utf-8"))
        cab = {k: v for k, v in j.items() if k not in ("docs", "fornecedores", "nu_deputado")}
        por = {}
        for r in j["docs"]:
            por.setdefault(str(r[0]), []).append(r)
        total = 0
        for b, grupo in _por_balde(por, n).items():
            usados = sorted({r[3] for ls in grupo.values() for r in ls if isinstance(r[3], int)})
            novo = {v: i for i, v in enumerate(usados)}
            forn = [j["fornecedores"][u] for u in usados]
            docs = {}
            for tit, linhas in grupo.items():
                docs[tit] = [[*r[:3], novo[r[3]] if isinstance(r[3], int) else r[3], *r[4:]] for r in linhas]
                for a, c in zip(linhas, docs[tit]):   # cada linha volta idêntica pela tabela reduzida
                    if a[:3] + a[4:] != c[:3] + c[4:] or (isinstance(a[3], int) and j["fornecedores"][a[3]] != forn[c[3]]):
                        raise NaoFecha(f"ceap-docs {ano}: linha diferente em {tit}")
                total += len(linhas)
            nu = {t: j["nu_deputado"][t] for t in grupo if t in j.get("nu_deputado", {})}
            arquivos[(ano, b)] = {**cab, "nu_deputado": nu, "fornecedores": forn, "docs": docs}
        if total != len(j["docs"]):
            raise NaoFecha(f"ceap-docs {ano}: {total} linhas fatiadas, {len(j['docs'])} no arquivo")
        out[ano] = {"titulares": len(por), "linhas": total, "origem": arq.name, "sha256_origem": _sha(arq)}
    # 8 baldes por ano (não 32): a prévia aceita no máximo 511 arquivos por versão (12/11/2026: com os índices das
    # casas e as fontes locais, 16 por ano passava do limite)
    for (ano, b), conteudo in arquivos.items():
        _grava(D / "ceap-docs" / ano / f"{b}.json", conteudo)
    return out


def fatiar_proposicoes(D: Path, n: int) -> dict:
    arq = D / "proposicoes-2025-2026.json"
    j = json.loads(arq.read_text(encoding="utf-8"))
    por = {}
    for i, r in enumerate(j["proposicoes"]):
        for a in dict.fromkeys(x for x in (r[7] or []) if isinstance(x, int)):
            por.setdefault(str(a), []).append(i)
    cab = {k: v for k, v in j.items() if k not in ("proposicoes", "deputados")}
    pares = 0
    for b, grupo in _por_balde(por, n).items():
        idx = sorted({i for l in grupo.values() for i in l}); novo = {v: k for k, v in enumerate(idx)}
        rs = [j["proposicoes"][i] for i in idx]
        nomes = {str(a): j["deputados"][str(a)] for r in rs for a in (r[7] or [])
                 if isinstance(a, int) and str(a) in j["deputados"]}
        _grava(D / "proposicoes-dep" / f"{b}.json",
               {**cab, "deputados": nomes, "por_dep": {d: [novo[i] for i in l] for d, l in grupo.items()}, "proposicoes": rs})
        pares += sum(len(l) for l in grupo.values())
    esperado = sum(len(dict.fromkeys(x for x in (r[7] or []) if isinstance(x, int))) for r in j["proposicoes"])
    if pares != esperado:
        raise NaoFecha(f"proposições: {pares} pares autor-proposição nas fatias, {esperado} no arquivo")
    return {"deputados": len(por), "pares_autor_proposicao": pares, "origem": arq.name, "sha256_origem": _sha(arq)}


def dividir_discursos(D: Path) -> dict:
    out = {"divididos": 0, "ja_divididos": 0, "com_texto": 0}
    for arq in sorted((D / "discursos").glob("*-*.json")):
        j = json.loads(arq.read_text(encoding="utf-8"))
        itens = [x for v in j["por_id"].values() for x in v]
        alvo = D / "discursos-texto" / arq.name
        if not any("tx" in x for x in itens):
            if any(x.get("t") for x in itens) and not alvo.exists():
                raise NaoFecha(f"discursos: {arq.name} já foi dividido e o texto sumiu ({alvo.name})")
            out["ja_divididos"] += 1; out["com_texto"] += sum(1 for x in itens if x.get("t")); continue
        textos, lista = {}, {}
        for pid, v in j["por_id"].items():
            textos[pid] = [x.get("tx") or "" for x in v]
            lista[pid] = [{**{k: y for k, y in x.items() if k != "tx"}, **({"t": 1} if x.get("tx") else {})} for x in v]
        _grava(alvo, textos)
        volta = {pid: [{**{k: y for k, y in x.items() if k != "t"}, "tx": textos[pid][i]} for i, x in enumerate(v)] for pid, v in lista.items()}
        if volta != {pid: [{**x, "tx": x.get("tx") or ""} for x in v] for pid, v in j["por_id"].items()}:
            raise NaoFecha(f"discursos: {arq.name} não se reconstitui")
        _grava(arq, {**j, "por_id": lista})
        out["divididos"] += 1; out["com_texto"] += sum(1 for v in textos.values() for x in v if x)
    return out


CAMPOS_VEREADOR = ("c", "id", "n", "f", "u", "ult", "r", "p", "sess")


def _vereadores_do_indice(ind: dict) -> list:
    """Reconstitui, na ordem do arquivo, os registros sem a foto: a mesma regra de vereadoresDoIndice() no portal."""
    out = []
    for c, pref, linhas in ind["grupos"]:
        for l in linhas:
            id_, n, p, ult, r, sess, u = (list(l) + [None] * 7)[:7]
            v = {"c": c, "id": id_, "n": n, "u": u if u is not None else f"{pref}{id_}", "ult": ult, "r": r if r is not None else "api"}
            if p is not None:
                v["p"] = p
            if sess is not None:
                v["sess"] = sess
            out.append(v)
    return out


def fatiar_vereadores(D: Path, n: int) -> dict:
    """vereadores.json (1,7 MB cru) em um índice leve sem foto e em baldes por câmara com o registro completo."""
    arq = D / "vereadores.json"
    j = json.loads(arq.read_text(encoding="utf-8"))
    vs = j["vereadores"]
    novos = sorted({k for v in vs for k in v} - set(CAMPOS_VEREADOR))
    if novos:
        raise NaoFecha(f"vereadores: campo novo em vereadores.json ({', '.join(novos)}); decidir se vai ao índice da busca")
    grupos = []
    for v in vs:
        c = str(v["c"])
        if not grupos or grupos[-1][0] != c:
            grupos.append([c, None, []])
        grupos[-1][2].append(v)
    for g in grupos:   # prefixo do link: o mais comum entre os registros cujo link termina no id
        cont = {}
        for v in g[2]:
            u, s_id = v.get("u"), str(v["id"])
            if isinstance(u, str) and u.endswith(s_id):
                cont[u[:-len(s_id)]] = cont.get(u[:-len(s_id)], 0) + 1
        g[1] = max(cont, key=cont.get) if cont else None
        linhas = []
        for v in g[2]:
            l = [v["id"], v["n"], v.get("p"), v.get("ult"), None if v.get("r") == "api" else v.get("r"), v.get("sess"),
                 None if g[1] is not None and v.get("u") == f"{g[1]}{v['id']}" else v.get("u")]
            while len(l) > 4 and l[-1] is None:
                l.pop()
            linhas.append(l)
        g[2] = linhas
    cab = {k: v for k, v in j.items() if k != "vereadores"}
    ind = {**cab, "origem": arq.name, "sha256_origem": _sha(arq),
           "fatiado": {"baldes": n, "detalhe": "vereadores/<balde>.json", "chave": "balde(c)"},
           "campos": ["id", "n", "p", "ult", "r", "sess", "u"], "grupos": grupos}
    tam = _grava(D / "vereadores-indice.json", ind)
    sem_foto = [{k: x for k, x in v.items() if k != "f"} for v in vs]
    if _vereadores_do_indice(json.loads((D / "vereadores-indice.json").read_text(encoding="utf-8"))) != sem_foto:
        raise NaoFecha("vereadores: o índice não reconstitui vereadores.json (sem a foto), na mesma ordem")
    por = {b: [] for b in range(n)}
    for v in vs:
        por[balde(str(v["c"]), n)].append(v)
    for b, l in por.items():   # todos os baldes, mesmo vazios: a ficha de câmara sem vereador não recebe 404
        _grava(D / "vereadores" / f"{b}.json", {**cab, "vereadores": l})
    volta = []
    for b in range(n):
        lb = json.loads((D / "vereadores" / f"{b}.json").read_text(encoding="utf-8"))["vereadores"]
        if any(balde(str(v["c"]), n) != b for v in lb):
            raise NaoFecha(f"vereadores: registro fora do balde da câmara em vereadores/{b}.json")
        volta += lb
    if sorted(volta, key=lambda v: (str(v["c"]), v["id"])) != sorted(vs, key=lambda v: (str(v["c"]), v["id"])):
        raise NaoFecha(f"vereadores: {len(volta)} registros nos baldes, {len(vs)} no arquivo, ou algum diferente")
    return {"vereadores": len(vs), "camaras": len({g[0] for g in grupos}), "bytes_indice": tam,
            "origem": arq.name, "sha256_origem": _sha(arq)}


def fatiar_votos_municipais(D: Path, n: int) -> dict:
    """votos/votos-municipais-<UF>.json em baldes por câmara (balde(ibge)): a ficha e a câmara baixam só a sua."""
    baldes, ufs, de_quem = {b: {"metas": {}, "camaras": {}} for b in range(n)}, {}, {}
    for arq in sorted((D / "votos").glob("votos-municipais-*.json")):
        j = json.loads(arq.read_text(encoding="utf-8"))
        uf = j["meta"]["uf"]
        fatias = {}
        def fatia(ibge):
            ibge = str(ibge)
            if ibge not in fatias:
                if de_quem.get(ibge, uf) != uf:
                    raise NaoFecha(f"votos municipais: câmara {ibge} em dois arquivos ({de_quem[ibge]} e {uf})")
                de_quem[ibge] = uf
                fatias[ibge] = {"uf": uf, "camara": None, "votacoes": [], "fora": []}
            return fatias[ibge]
        for c in j.get("camaras", []):
            fatia(c["ibge"])["camara"] = c
        for v in j["votacoes"]:
            fatia(v["c"])["votacoes"].append(v)
        for x in j.get("parlamentares_fora_da_lista", []):
            fatia(x["c"])["fora"].append(x)
        for ibge, f in fatias.items():
            b = baldes[balde(ibge, n)]
            b["metas"][uf] = j["meta"]; b["camaras"][ibge] = f
        ufs[uf] = {"camaras": len(fatias), "votacoes": len(j["votacoes"]), "origem": arq.name, "sha256_origem": _sha(arq), "_j": j}
    for b, conteudo in baldes.items():
        _grava(D / "votos-camaras" / f"{b}.json", conteudo)
    volta = {}
    for b in range(n):
        jb = json.loads((D / "votos-camaras" / f"{b}.json").read_text(encoding="utf-8"))
        for ibge, f in jb["camaras"].items():
            if balde(ibge, n) != b or ibge in volta:
                raise NaoFecha(f"votos municipais: câmara {ibge} fora do seu balde ou repetida")
            if jb["metas"].get(f["uf"]) != ufs[f["uf"]]["_j"]["meta"]:
                raise NaoFecha(f"votos municipais: meta de {f['uf']} diferente no balde {b}")
            volta[ibge] = f
    for uf, r in ufs.items():
        j = r.pop("_j")
        mine = [x for x in volta.values() if x["uf"] == uf]
        nv = sum(len(x["votacoes"]) for x in mine)
        if nv != len(j["votacoes"]):
            raise NaoFecha(f"votos municipais {uf}: {nv} votações nas fatias, {len(j['votacoes'])} no arquivo")
        for ibge, f in volta.items():   # cada câmara: as mesmas votações e os mesmos ausentes da lista, na mesma ordem
            if f["uf"] != uf:
                continue
            if f["votacoes"] != [v for v in j["votacoes"] if str(v["c"]) == ibge] \
                    or f["fora"] != [x for x in j.get("parlamentares_fora_da_lista", []) if str(x["c"]) == ibge] \
                    or f["camara"] != next((c for c in j.get("camaras", []) if str(c["ibge"]) == ibge), None):
                raise NaoFecha(f"votos municipais {uf}: a câmara {ibge} não se reconstitui")
        if sum(len(x["fora"]) for x in mine) != len(j.get("parlamentares_fora_da_lista", [])):
            raise NaoFecha(f"votos municipais {uf}: parlamentares fora da lista perdidos no caminho")
    return {"baldes": n, "camaras": len(volta), "ufs": ufs}


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(); ap.add_argument("dados"); ap.add_argument("--baldes", type=int, default=32)
    ap.add_argument("--baldes-votos", type=int, default=32)
    ap.add_argument("--baldes-docs", type=int, default=8)
    a = ap.parse_args(argv)
    D, n = Path(a.dados), a.baldes
    for d in ("ceap", "ceap-docs", "proposicoes-dep", "vereadores", "votos-camaras"):
        if (D / d).exists():
            shutil.rmtree(D / d)
    try:
        r = {"baldes": n, "ceap": fatiar_ceap(D, n), "ceap_docs": fatiar_docs(D, a.baldes_docs), "proposicoes": fatiar_proposicoes(D, n)}
        if (D / "discursos").exists():
            r["discursos"] = dividir_discursos(D)
        if (D / "vereadores.json").exists():
            r["vereadores"] = fatiar_vereadores(D, n)
        if (D / "votos").exists() and any((D / "votos").glob("votos-municipais-*.json")):
            r["votos_municipais"] = fatiar_votos_municipais(D, a.baldes_votos)
    except NaoFecha as e:
        raise SystemExit(f"fatiamento recusado: {e}")
    r["sha256_ceap"] = _sha(D / "ceap.json")
    _grava(D / "fatias.json", r)
    print(json.dumps({"ceap": r["ceap"], "anos_docs": {a: v["titulares"] for a, v in r["ceap_docs"].items()},
                      "proposicoes": r["proposicoes"]["deputados"],
                      **({"vereadores": r["vereadores"]["vereadores"]} if "vereadores" in r else {}),
                      **({"camaras_votos": r["votos_municipais"]["camaras"]} if "votos_municipais" in r else {})}, ensure_ascii=False))


if __name__ == "__main__":
    main()
