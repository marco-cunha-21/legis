#!/usr/bin/env python3
"""Dados de "O que mudou" das câmaras municipais para o portal: um arquivo por UF e um índice.

Uso: portal_mudou_municipal.py <pasta da coleta de tramitação> <pasta dados/votos do portal> <pasta de saída>
                               [--desde 2025-02-01] [--conferir desenvolvimento.json teste.json]

Saída: <saída>/mudou-municipal/<UF>.json e <saída>/mudou-municipal/indice.json.

A etapa de cada tramitação é a da regra congelada (municipal.etapa) e o que conta como mudança é o de
municipal.mudancas_da_materia, calculado sobre todos os eventos da matéria (o arquivamento depois de uma aprovação
anterior a --desde continua sendo rotina de arquivo). Nada aqui muda a regra nem cria etapa.

Três fontes, sempre separadas no arquivo e na página:
- "mu": mudanças registradas na tramitação, com o texto do status como a câmara publicou. Aprovação ganha a votação
  nominal aprovada da mesma matéria nos 15 dias anteriores como segunda fonte, quando houver. Rejeição só sai com
  uma votação nominal rejeitada da mesma matéria na mesma janela (no teste pré-registrado a rejeição só pela
  tramitação concordou com a votação em 34%, n = 128); as outras ficam contadas em "rej_barradas".
- "sv": a votação nominal aprovou (ou rejeitou) e a tramitação coletada não registra nenhuma etapa de aprovação
  (nem rejeição) da matéria. Não vira etapa: a página diz "aprovada em votação nominal (a tramitação da câmara não
  registra)" e mostra a votação como prova. Fica fora o resultado que diz primeiro turno sem segundo nem turno único.
- "sn": a câmara publica uma norma vinculada à matéria e a tramitação não registra a etapa de norma.
"sv" e "sn" só saem nas câmaras com a coleta de tramitação completa: onde a coleta parou no limite de páginas, a
ausência na tramitação pode ser da coleta.

Taxa de registro por câmara ("reg"): das votações nominais aprovadas cuja matéria tem tramitação coletada, quantas
têm tramitação de aprovação (ou posterior) em até 15 dias. É exatamente o M1 de municipal.m1, por câmara.

Dado pessoal em texto livre (CPF, RG, telefone, e-mail, data de nascimento) sai pela máscara de
portal/gerador/limpar_pessoais.py, a mesma que coleta/votos_municipais/montar.py importa.
"""
from __future__ import annotations

import argparse, ast, collections, datetime as dt, glob, json, re, sys
from datetime import date, timedelta
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))
import municipal as M  # noqa: E402

JANELA = 15
EMENTA_MAX = 240


# ---------- limpeza de dado pessoal: a máscara do portal (portal/gerador/limpar_pessoais.py), importada ----------
# Antes os padrões eram lidos de coleta/votos_municipais/montar.py; os dois agora importam a mesma função de limpar_pessoais.py, que cobre CPF em
# qualquer grafia com dígito verificador, RG civil, data de nascimento e telefone sem DDD depois de palavra de contato.
import importlib.util as _ilu
_spec = _ilu.spec_from_file_location("limpar_pessoais", AQUI.parent.parent / "portal" / "gerador" / "limpar_pessoais.py")
limpar_pessoais = _ilu.module_from_spec(_spec); _spec.loader.exec_module(limpar_pessoais)
ROTULOS = {"cpf": "[CPF omitido]", "rg": "[RG omitido]", "telefone": "[telefone omitido]", "email": "[e-mail omitido]",
           "nascimento": "[data omitida]"}
MASCARADOS = collections.Counter()


def mascarar(t, campo="texto"):
    """limpar_pessoais.limpar_texto; conta por rótulo e também o campo onde achou."""
    if not isinstance(t, str):
        return t
    cont = collections.Counter()
    t = limpar_pessoais.limpar_texto(t, cont)
    for k, n in cont.items():
        if n:
            rot = ROTULOS.get(k, k)
            MASCARADOS[rot] += n
            MASCARADOS[f"{campo}:{rot}"] += n
    return t


def link(u):
    """Só http(s): qualquer outro esquema (javascript:, data:, relativo) sai como None."""
    u = (u or "").strip()
    return u if re.match(r"https?://[^\s\"'<>]+$", u, re.I) else None


# Tipo de norma que é norma publicada. Algumas câmaras cadastram como "norma" o autógrafo, moção, ata, portaria, veto
# ou emenda a projeto: esses saem como documento vinculado, nunca como prova de que a matéria virou norma.
NORMA_PUB = re.compile(r"^\W*(\d+\W*)*(lei|decreto|resolu|emenda|codigo|plano plurianual|regimento interno|estatuto|consolidacao)")
NORMA_NAO = re.compile(r"autograf|projeto|proposta|minuta|errata")
EMENDA_NORMA = re.compile(r"organic|organcia|\blom\b|regimento|constitucional")


def norma_publicada_tipo(descricao) -> bool:
    d = M.norm(descricao)
    if not NORMA_PUB.search(d) or NORMA_NAO.search(d):
        return False
    return not d.lstrip("0123456789 .-").startswith("emenda") or bool(EMENDA_NORMA.search(d))


def ementa(t):
    t = re.sub(r"\s+", " ", mascarar(t or "", "ementa")).strip()
    return t if len(t) <= EMENTA_MAX else t[:EMENTA_MAX - 1].rstrip() + "…"


# ---------- votação ----------

def _aprovada(r):   # o mesmo critério de municipal.m1
    r = M.norm(r)
    return "aprovad" in r and "rejeitad" not in r and "nao aprovad" not in r


def _rejeitada(r):
    r = M.norm(r)
    return "rejeitad" in r or "nao aprovad" in r


# Resultado processual: a votação foi sobre o rito (regime de urgência, pedido de vista,
# adiamento, retirada de pauta, dispensa de parecer ou de turno, o parecer da comissão, uma emenda), não sobre a
# matéria. "Aprovado o Regime de Urgência" não aprova o projeto; "APROVADO EM REGIME DE URGÊNCIA" aprova, e fica de
# fora. A página do portal usava a mesma lista.
PROCESSUAL = [
    ("vista", re.compile(r"\bvistas?\b")),
    ("adiamento", re.compile(r"adiament")),
    ("retirada", re.compile(r"\bretirad[ao]s?\b")),
    ("dispensa", re.compile(r"^\W*((aprovad|rejeitad|reprovad)[ao]s?\s+(a\s+|o\s+)?|aprovacao\s+d[oa]\s+(pedido\s+de\s+)?)?dispensa")),
    ("parecer", re.compile(r"^\W*((aprovad|rejeitad|reprovad|mantid)[ao]s?\s+(o\s+)?)?parecer\b")),
    ("emenda", re.compile(r"^\W*emendas?\b")),
]
URG_PEDIDO = re.compile(r"(pedido|requerimento)\s+de\s+(votacao\s+em\s+)?(regime\s+de\s+)?urgen")
URG_EM = re.compile(r"\bem\s+(regime\s+de\s+)?urgen")   # "aprovado em regime de urgência": a matéria foi aprovada


def _sem_acento(t):
    import unicodedata
    return re.sub("[\u0300-\u036f]", "", unicodedata.normalize("NFD", str(t or ""))).lower()


def processual(r):
    """Objeto processual da votação ('urgencia', 'vista', ...) ou None se o resultado é sobre a matéria."""
    t = re.sub(r"\s+", " ", _sem_acento(r)).strip()
    if "urgen" in t and (URG_PEDIDO.search(t) or not URG_EM.search(t)):
        return "urgencia"
    for nome, rx in PROCESSUAL:
        if rx.search(t):
            return nome
    return None


PRIMEIRO_TURNO = re.compile(r"\b(1|primeir[ao])\s*(o|a|º|ª)?\s*(turno|votacao|discussao)")
SEGUNDO_OU_UNICO = re.compile(r"\b(2|segund[ao])\s*(o|a|º|ª)?\s*(turno|votacao|discussao)|\bunic|redacao final")


def so_primeiro_turno(r):
    """Resultado que diz primeiro turno sem dizer segundo, turno único ou redação final: não é a aprovação da Casa."""
    r = M.norm(r)
    return bool(PRIMEIRO_TURNO.search(r)) and not SEGUNDO_OU_UNICO.search(r)


# ---------- carga ----------

def carregar(T: Path, V: Path):
    idx = json.load(open(T / "indice.json", encoding="utf-8"))
    info = {c["ibge"]: c for c in idx["camaras"]}
    st, tipos, hosts, tnorma = {}, {}, {}, {}
    for f in sorted(glob.glob(str(T / "tabelas-*.json"))):
        for ib, c in json.load(open(f, encoding="utf-8"))["camaras"].items():
            st[ib] = {s["id"]: (s.get("sigla") or "", s.get("descricao") or "") for s in c.get("statustramitacao") or []}
            tipos[ib] = {t["id"]: t for t in c.get("tipomaterialegislativa") or []}
            hosts[ib] = c.get("host")
            tnorma[ib] = {t["id"]: t for t in c.get("tiponormajuridica") or []}
    tram_txt = collections.defaultdict(list)   # (c, materia) -> [(data, etapa, descricao, sigla, decidiu_pela_sigla)]
    for f in sorted(glob.glob(str(T / "tramitacoes-*.json"))):
        for t in json.load(open(f, encoding="utf-8"))["tramitacoes"]:
            sg, de = st.get(t["c"], {}).get(t["status"], ("", ""))
            e = M.etapa(sg, de, t.get("texto") or "")
            pela_sigla = e != "sem_regra" and M.etapa_texto(de) is None
            tram_txt[(t["c"], t["materia"])].append((t["data_tramitacao"], e, de, sg, pela_sigla))
    tram = {k: [(d, e) for d, e, *_ in v] for k, v in tram_txt.items()}   # o mesmo formato de municipal.carregar
    normas = {}
    for f in sorted(glob.glob(str(T / "normas-*.json"))):
        for x in json.load(open(f, encoding="utf-8"))["normas"]:
            normas[(x["c"], x["id"])] = x
    materias = {}
    for f in sorted(glob.glob(str(T / "materias-*.json"))):
        for m in json.load(open(f, encoding="utf-8"))["materias"]:
            materias[(m["c"], m["id"])] = m
    camaras = {c for c, _ in tram}
    vots = M.votacoes(V, camaras)
    return {"meta": idx.get("meta") or {}, "info": info, "tipos": tipos, "tnorma": tnorma, "hosts": hosts, "tram_txt": tram_txt, "tram": tram,
            "normas": normas, "materias": materias, "camaras": camaras, "vots": vots}


def uf_de(ib, info):
    c = info.get(ib) or {}
    return c.get("uf") or {"11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP", "17": "TO", "21": "MA",
                           "22": "PI", "23": "CE", "24": "RN", "25": "PB", "26": "PE", "27": "AL", "28": "SE", "29": "BA",
                           "31": "MG", "32": "ES", "33": "RJ", "35": "SP", "41": "PR", "42": "SC", "43": "RS", "50": "MS",
                           "51": "MT", "52": "GO", "53": "DF"}[ib[:2]]


def tram_completa(c: dict) -> bool:
    return not (c.get("tram_incompleto") or c.get("tram_cap_atingido") or c.get("tram_materias_sem_consulta_por_cap"))


# ---------- montagem ----------

def _d(s):
    return M._d(s)


def montar(C, desde="2025-02-01", hoje=None):
    hoje = hoje or (str(C["meta"].get("gerado_em") or "")[:10] or date.today().isoformat())
    info, tipos, normas, materias, tram, tram_txt = C["info"], C["tipos"], C["normas"], C["materias"], C["tram"], C["tram_txt"]
    casos = M.m1(C["vots"], tram)
    reg = collections.defaultdict(lambda: {"aprovadas": [0, 0], "rejeitadas": [0, 0]})
    for x in casos:
        r = reg[x["c"]]["aprovadas" if x["tipo"] == "aprovada" else "rejeitadas"]
        r[0] += x["concorda"]; r[1] += 1
    vot_mat = collections.defaultdict(list)    # (c, materia) -> votações aprovadas ou rejeitadas
    for v in C["vots"]:
        if processual(v.get("resultado")):
            continue   # votação sobre o rito: não aprova, não rejeita e não confirma a matéria
        if _aprovada(v.get("resultado")) or _rejeitada(v.get("resultado")):
            vot_mat[(v["c"], v["materia"]["id"])].append(v)
    normas_da = collections.defaultdict(set)
    for (c, i), m in materias.items():
        for n in m.get("normas") or []:
            if (c, n) in normas:
                normas_da[(c, i)].add(n)
    for (c, n), x in normas.items():
        if x.get("materia") is not None and (c, x["materia"]) in materias:
            normas_da[(c, x["materia"])].add(n)

    cont = collections.Counter()
    saida = {}
    for ib in sorted(C["camaras"]):
        ci = info.get(ib) or {}
        completa = tram_completa(ci)
        mat_out, vot_out, mu, sv, sn = {}, {}, [], [], []
        tm_out, tn_out = {}, {}
        cnt = collections.Counter()
        host = C["hosts"].get(ib) or ci.get("host")

        def proprio(u, caminho):
            """Link oficial; omitido só quando é exatamente https://<host>/<caminho> (a página monta o mesmo endereço)."""
            u = link(u)
            return None if host and u == f"https://{host}/{caminho}" else (u or "")

        def materia(k):
            i = k[1]
            if i in mat_out:
                return True
            m = materias.get(k)
            if not m:
                return False
            ti = m.get("tipo")
            if ti not in tm_out:
                tp = tipos.get(ib, {}).get(ti) or {}
                tm_out[ti] = {"s": tp.get("sigla") or "", "tp": mascarar(tp.get("descricao") or "", "tipo")}
                if re.search(r"\bveto", M.norm((tp.get("sigla") or "") + " " + (tp.get("descricao") or ""))):
                    tm_out[ti]["veto"] = True
            o = {"ti": ti, "n": m.get("numero"), "a": m.get("ano"), "em": ementa(m.get("ementa"))}
            u = proprio(m.get("u"), f"materia/{i}")
            if u is not None:
                o["u"] = u
            ns = []
            for n in sorted(normas_da.get(k, ()), key=lambda n: (str(normas[(ib, n)].get("data") or ""), n)):
                x = normas[(ib, n)]
                tni = x.get("tipo")
                if tni not in tn_out:
                    tn = (C["tnorma"].get(ib, {}).get(tni) or {}).get("descricao") or ""
                    tn_out[tni] = {"tp": mascarar(tn, "tipo")}
                    if not norma_publicada_tipo(tn):
                        tn_out[tni]["pub"] = False
                no = {"id": n, "ti": tni, "n": x.get("numero"), "a": x.get("ano"), "d": x.get("data"), "t": mascarar(x.get("titulo") or "", "norma"),
                      "u": link(x.get("texto_integral"))}
                pu = proprio(x.get("u"), f"norma/{n}")
                if pu is not None:
                    no["p"] = pu
                ns.append(no)
            if ns:
                o["no"] = ns
            mat_out[i] = o
            return True

        def votacao(v):
            vid = v["id"]
            if vid not in vot_out:
                t = v.get("totais") or {}
                vot_out[vid] = {"d": v.get("data"), "r": mascarar(v.get("resultado") or "", "resultado"), "sim": t.get("sim"), "nao": t.get("nao"),
                                "abs": t.get("abstencoes"), "u": link(v.get("u"))}
            return vid

        chaves = sorted({k for k in tram if k[0] == ib} | {k for k in vot_mat if k[0] == ib and k in materias})
        for k in chaves:
            ev = sorted(tram_txt.get(k, []), key=lambda x: str(x[0]))
            tem_norma = bool(normas_da.get(k))
            out = M.mudancas_da_materia([(d, e) for d, e, *_ in ev], tem_norma)
            vs = vot_mat.get(k, [])
            vs_ap = [v for v in vs if _aprovada(v.get("resultado"))]
            vs_rej = [v for v in vs if _rejeitada(v.get("resultado"))]

            def na_janela(lista, d):
                dt_ = _d(d)
                if not dt_:
                    return None
                ok = [v for v in lista if (d0 := _d(v["data"])) and d0 <= dt_ <= d0 + timedelta(days=JANELA)]
                return max(ok, key=lambda v: (v["data"], v["id"])) if ok else None

            aprovou_tram = any(e in M.APROVOU for _, e, *_ in ev)
            rejeitou_tram = any(e == "rejeitada" for _, e, *_ in ev)
            norma_tram = False
            for (d, e, conta), (_, _, de, sg, pela_sigla) in zip(out, ev):
                if not conta:
                    continue
                if not d or str(d) < desde:
                    cnt["antes_de_desde"] += 1; continue
                if str(d)[:10] > hoje:
                    cnt["data_futura"] += 1; continue
                if not materia(k):
                    cnt["materia_fora_da_coleta"] += 1; continue
                item = {"m": k[1], "d": str(d)[:10], "e": e, "t": mascarar(de, "status")}
                if pela_sigla:
                    item["sg"] = mascarar(sg, "status")
                if e == "rejeitada":
                    v = na_janela(vs_rej, d)
                    if not v:
                        cnt["rej_barradas"] += 1; continue
                    item["v"] = votacao(v)
                elif e == "aprovada_casa":
                    v = na_janela(vs_ap, d)
                    if v:
                        item["v"] = votacao(v)
                if e == "norma_publicada":
                    norma_tram = True
                mu.append(item)
            if not completa:
                continue
            # só a votação: a tramitação coletada não registra aprovação (nem rejeição) desta matéria
            if not aprovou_tram and not rejeitou_tram and k in materias:
                fortes = [v for v in vs_ap if not so_primeiro_turno(v.get("resultado")) and str(v["data"]) >= desde]
                if fortes:
                    ult = max(fortes, key=lambda v: (v["data"], v["id"]))
                    materia(k)
                    sv.append({"m": k[1], "d": ult["data"], "tipo": "aprovada", "v": votacao(ult), "vs": [votacao(v) for v in sorted(fortes, key=lambda v: (v["data"], v["id"])) if v is not ult]})
                elif vs_rej and not vs_ap:
                    fr = [v for v in vs_rej if not so_primeiro_turno(v.get("resultado")) and str(v["data"]) >= desde]
                    if fr:
                        ult = max(fr, key=lambda v: (v["data"], v["id"]))
                        materia(k)
                        sv.append({"m": k[1], "d": ult["data"], "tipo": "rejeitada", "v": votacao(ult)})
                elif vs_ap:
                    cnt["sv_so_primeiro_turno"] += 1
            # só a norma: a câmara publica a norma vinculada e a tramitação não registra a etapa de norma
            if not norma_tram and not any(e == "norma_publicada" for _, e, *_ in ev) and normas_da.get(k) and materia(k):
                ns = [n for n in mat_out[k[1]].get("no", []) if tn_out[n["ti"]].get("pub", True) and n.get("d") and desde <= str(n["d"])[:10] <= hoje]
                if ns:
                    sn.append({"m": k[1], "d": str(ns[0]["d"])[:10], "no": ns[0]["id"]})
        for lst in (mu, sv, sn):
            lst.sort(key=lambda i: (i["d"], i["m"]), reverse=True)
        r = reg.get(ib)
        cam = {"h": host, "tc": completa,
               "reg": {"k": r["aprovadas"][0], "n": r["aprovadas"][1]} if r else {"k": 0, "n": 0},
               "reg_rej": {"k": r["rejeitadas"][0], "n": r["rejeitadas"][1]} if r else {"k": 0, "n": 0},
               "tm": {str(i): o for i, o in sorted(tm_out.items(), key=lambda x: str(x[0]))},
               "tn": {str(i): o for i, o in sorted(tn_out.items(), key=lambda x: str(x[0]))},
               "mat": {str(i): o for i, o in sorted(mat_out.items())}, "vot": {str(i): o for i, o in sorted(vot_out.items())},
               "mu": mu, "sv": sv, "sn": sn, "rej_barradas": cnt["rej_barradas"]}
        if cnt["data_futura"]:
            cam["data_futura"] = cnt["data_futura"]
        saida[ib] = cam
        cont.update(cnt)
        cont["mu"] += len(mu); cont["sv"] += len(sv); cont["sn"] += len(sn)
        cont.update(collections.Counter("mu:" + i["e"] for i in mu))
        cont.update(collections.Counter("sv:" + i["tipo"] for i in sv))
        cont["mu_com_votacao"] += sum(1 for i in mu if "v" in i)
    return saida, cont, hoje


REGRA = ("Etapa de cada tramitação pela regra municipal congelada em 11/11/2026 (coleta/tramitacao/municipal.py, "
         "docs/portal.md); mudança = " + ", ".join(sorted(M.MUDANCA)) + ", contada por mudancas_da_materia. "
         "Rejeição registrada na tramitação só entra com votação nominal rejeitada da mesma matéria nos 15 dias anteriores. "
         "Aprovação ganha a votação nominal aprovada da mesma matéria nos 15 dias anteriores como segunda fonte. "
         "Só votação (sv): votação nominal aprovada (ou rejeitada) de matéria cuja tramitação coletada não registra "
         "aprovação nem rejeição; resultado só de primeiro turno fica fora; não é etapa. Só norma (sn): norma vinculada "
         "pela câmara à matéria, de tipo que é norma publicada (lei, decreto, resolução, emenda à lei orgânica; autógrafo, "
         "moção, ata, portaria, veto e emenda a projeto não contam), com data no período, sem etapa de norma na tramitação. sv e sn só em câmaras com a "
         "coleta de tramitação completa (tc). reg = M1 da câmara: votações nominais aprovadas com tramitação de "
         "aprovação ou posterior em até 15 dias, sobre as votações aprovadas cuja matéria tem tramitação coletada.")

CAMPOS = {
    "camaras.<ibge>.h": "host do SAPL da câmara",
    "camaras.<ibge>.tc": "coleta de tramitação completa (false = parou no limite de páginas; sv e sn ficam vazios)",
    "camaras.<ibge>.reg": "{k, n}: das n votações nominais aprovadas com matéria na coleta de tramitação, k têm tramitação de aprovação em até 15 dias (M1)",
    "camaras.<ibge>.reg_rej": "{k, n}: o mesmo para votações rejeitadas e tramitação de rejeição (medida secundária, fraca)",
    "camaras.<ibge>.tm.<id>": "tipo de matéria da câmara: s sigla, tp nome, veto (tipo de veto: o resultado da votação é sobre o veto)",
    "camaras.<ibge>.tn.<id>": "tipo de norma da câmara: tp nome, pub: false quando não é norma publicada (autógrafo, moção, ata, portaria, veto, emenda a projeto)",
    "camaras.<ibge>.mat.<id>": "matéria: ti tipo (em tm), n número, a ano, em ementa (até 240 caracteres), u página oficial (ausente = exatamente https://<h>/materia/<id>; vazio = a câmara não publica link http), no normas vinculadas [{id, ti tipo (em tn), n, a, d, t título, u texto integral, p página da norma (ausente = https://<h>/norma/<id>)}]",
    "camaras.<ibge>.vot.<id>": "votação nominal: d data da sessão, r resultado como publicado, sim, nao, abs (totais publicados), u resumo da sessão",
    "camaras.<ibge>.mu[]": "mudança registrada na tramitação: m matéria, d data, e etapa, t descrição do status como a câmara publicou, sg sigla do status quando foi ela que decidiu, v votação nominal que confirma",
    "camaras.<ibge>.sv[]": "só votação: m matéria, d data, tipo aprovada|rejeitada, v votação, vs outras votações que também aprovaram",
    "camaras.<ibge>.sn[]": "só norma: m matéria, d data da norma, no id da norma em mat.<m>.no",
    "camaras.<ibge>.rej_barradas": "rejeições registradas só na tramitação, sem votação nominal que as confirme (não aparecem)",
}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("coleta"); ap.add_argument("votos"); ap.add_argument("saida")
    ap.add_argument("--desde", default="2025-02-01"); ap.add_argument("--hoje", default=None)
    ap.add_argument("--conferir", nargs="*", default=[])
    a = ap.parse_args(argv)
    MASCARADOS.clear()
    C = carregar(Path(a.coleta), Path(a.votos))
    cams, cont, hoje = montar(C, a.desde, a.hoje)
    pasta = Path(a.saida) / "mudou-municipal"
    pasta.mkdir(parents=True, exist_ok=True)
    gerado = dt.date.today().isoformat()
    base_meta = {"desde": a.desde, "dados_de": hoje, "gerado_em": gerado, "regra": REGRA, "janela_dias": JANELA,
                 "fonte": "API SAPL de cada câmara: tramitação, matérias, normas e tabelas (coleta de " + hoje + "); votações nominais do Legis (dados/votos)"}
    por_uf = collections.defaultdict(dict)
    for ib, c in cams.items():
        por_uf[uf_de(ib, C["info"])][ib] = c
    for f in pasta.glob("*.json"):
        f.unlink()
    idx = {"meta": dict(base_meta, campos=CAMPOS, mascaramento=dict(sorted(MASCARADOS.items())),
                        mascaramento_regra="CPF, RG, telefone, e-mail e data de nascimento em texto livre trocados por [CPF omitido], [RG omitido], [telefone omitido], [e-mail omitido], [data omitida] (máscara de portal/gerador/limpar_pessoais.py)",
                        contagens={k: v for k, v in sorted(cont.items())}),
           "arquivos": [], "camaras": []}
    for uf in sorted(por_uf):
        o = {"meta": dict(base_meta, uf=uf, indice="indice.json"), "camaras": por_uf[uf]}
        b = json.dumps(o, ensure_ascii=False, separators=(",", ":"))
        (pasta / f"{uf}.json").write_text(b, encoding="utf-8")
        cs = por_uf[uf]
        idx["arquivos"].append({"uf": uf, "arquivo": f"{uf}.json", "bytes": len(b.encode()), "camaras": len(cs),
                                "mu": sum(len(c["mu"]) for c in cs.values()), "sv": sum(len(c["sv"]) for c in cs.values()),
                                "sn": sum(len(c["sn"]) for c in cs.values())})
        for ib, c in sorted(cs.items()):
            idx["camaras"].append({"ibge": ib, "uf": uf, "h": c["h"], "tc": c["tc"], "reg": c["reg"], "mu": len(c["mu"]), "sv": len(c["sv"]), "sn": len(c["sn"]),
                                   "ult": max([i["d"] for i in c["mu"] + c["sv"] + c["sn"]], default=None)})
    (pasta / "indice.json").write_text(json.dumps(idx, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    res = {"camaras": len(cams), "com_taxa": sum(1 for c in cams.values() if c["reg"]["n"]), **{k: v for k, v in sorted(cont.items())},
           "mascarados": dict(MASCARADOS)}
    # Conferência: a taxa por câmara tem de ser o M1 por câmara já publicado no pré-registro
    if a.conferir:
        pre = {}
        for f in a.conferir:
            pre.update(json.load(open(f, encoding="utf-8"))["M1_aprovadas"]["por_camara"])
        nossas = {ib: [c["reg"]["k"], c["reg"]["n"]] for ib, c in cams.items() if c["reg"]["n"]}
        dif = {ib: (nossas.get(ib), pre.get(ib)) for ib in set(pre) | set(nossas) if nossas.get(ib) != pre.get(ib)}
        res["conferencia_M1"] = {"camaras_pre_registro": len(pre), "camaras_aqui": len(nossas), "divergentes": len(dif), "exemplos": dict(list(dif.items())[:5])}
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return res


if __name__ == "__main__":
    main()
