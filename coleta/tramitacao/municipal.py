#!/usr/bin/env python3
"""Etapa de cada tramitação municipal (SAPL) pelo texto do status, e as medidas pré-registradas (docs/portal.md).

Uso: municipal.py <pasta da coleta de tramitação> <pasta dados/votos do portal> <particao.json> <metade> <saida.json>
     metade = desenvolvimento | teste

A regra foi escrita lendo só os textos de status das câmaras de desenvolvimento. Ela lê a descrição e a sigla do
status (tabela statustramitacao de cada câmara). Não lê o texto livre da tramitação, norma, votação nem a etapa de
outra tramitação. O que não casa, ou é ambíguo, fica sem_regra ("andamento sem classificação") e nunca vira mudança.

Ordem: veto (deliberação, parecer, envio para sanção ou veto), norma, rejeição, envio à sanção, aprovação,
autógrafo, encerramento sem norma, parecer de comissão, apresentação, andamento.
"""
from __future__ import annotations

import argparse
import collections, glob, json, math, random, re, sys, unicodedata
from datetime import date, timedelta
from pathlib import Path


def norm(s) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFD", str(s or "").lower()).encode("ascii", "ignore").decode()).strip()


def _tem(t, p):
    return re.search(p, t) is not None


def etapa_texto(t: str) -> str | None:
    """Etapa de um texto de status. Ambíguo devolve None (fica sem_regra): chamar andamento de mudança é o erro a evitar."""
    t = norm(t)
    if not t:
        return None
    t = re.sub(r"\baprov\b\.?", "aprovado", t)                      # "aprov. pelo plenario"
    t = re.sub(r"\benc\. ao p\. ex\w*", "encaminhado ao executivo", t)   # "enc. ao p. ex"
    aprov = _tem(t, r"\baprovad[ao]") and not _tem(t, r"\b(nao|des)aprovad|\breprovad")
    # Veto: a deliberação da Câmara sobre o veto vem antes de tudo; parecer sobre o veto é parecer
    if _tem(t, r"\bveto"):
        if _tem(t, r"\bparecer"):
            return "parecer_comissao"
        if _tem(t, r"\bsancao") and _tem(t, r"aguard|encaminh|envi|remet|oficio|ou veto|/veto"):
            return "enviada_sancao"
        if _tem(t, r"transformad|convertid"):
            return "norma_publicada"
        if _tem(t, r"rejeit|derrub|reprovad"):
            return "veto_derrubado"
        if _tem(t, r"mantid|manutencao|acatad"):
            return "veto_mantido"
        if _tem(t, r"nao conhecido|intempestiv|promulgad"):
            return None
        # o veto como matéria em análise (lido, aguardando relator, na pauta) é andamento, não um veto novo
        if _tem(t, r"tramit|\blid[ao]\b|leitura|aguard|relator|inclus|pauta|ordem d[oe] dia|autuad|expediente|encaminh|mensagem|certidao|retirad|sessao|analise|comiss"):
            return "em_analise"
        if _tem(t, r"\bvetad[ao]|com veto|\bveto (total|parcial)|veto (recebido|apresentado|do executivo|do prefeito)|^veto$|parcialmente vetad"):
            return "vetada"
        return None
    if _tem(t, r"\bvetad[ao]"):
        return "vetada"
    # Virou norma
    if _tem(t, r"(transformad|convertid)[ao] (em|no|na|para) (lei|norma|resolucao|decreto|emenda)|\bsancionad[ao]|\bpromulgad[ao]"
               r"|(norma|lei|resolucao|decreto legislativo|emenda a lei organica)( juridica| municipal)? (publicad|sancionad|promulgad)"
               r"|virou lei|gerou (a )?(lei|norma)"):
        return "norma_publicada"
    # Rejeição da matéria (não de emenda, requerimento ou recurso); rejeição em comissão é parecer contrário
    if _tem(t, r"\brejeitad[ao]|\bnao aprovad[ao]|\breprovad[ao]|\bdesaprovad[ao]"):
        if _tem(t, r"\bemenda|\brequerimento|\brecurso|\burgencia|\bdestaque|\bsubstitutivo|\bparecer"):
            return None
        if _tem(t, r"\bcomiss|\bcspm|\bcflj|\bccj"):
            return "parecer_comissao"
        return "rejeitada"
    # Enviada à sanção ou promulgação (o autógrafo saiu da Câmara)
    if _tem(t, r"\bsancao|aguardando (a )?promulgacao|para promulgacao|autografo (assinado|encaminhado|enviado|remetido)"
               r"|(envi|encaminh|remet)\w* (ao|a|para (o|a)) (poder )?(executivo|prefeit|chefe do (poder )?executivo)|redacao final enviada ao executivo"):
        return "enviada_sancao"
    # Aprovada (inclusive "aprovada e arquivada": aprovar e arquivar o processo não é encerrar sem norma)
    if aprov:
        if _tem(t, r"\bemenda|\brequerimento|\burgencia|\bdestaque|\bsubstitutivo|\bpedido|\bvista\b"):
            return None
        if _tem(t, r"\bparecer|\bcomiss"):
            return "parecer_comissao"
        if _tem(t, r"\b(1|primeir[ao])\s*(o|a|º|ª)?\s*(turno|votacao|discussao)"):
            if _tem(t, r"aguard") or not _tem(t, r"\b(2|segund[ao])\b|\bunic|turno unico|redacao final"):
                return "em_analise"   # "aprovado em 1ª votação e aguardando 2ª votação"
        return "aprovada_casa"
    if _tem(t, r"autografo"):
        return "aprovada_casa"   # aguardando elaboração ou assinatura do autógrafo: aprovada, ainda na Câmara
    # Encerrada sem norma: arquivada, retirada pelo autor, prejudicada. Ambíguo (publicado/arquivado, norma
    # arquivada, tramitação concluída) não entra: pode ser uma lei que já saiu.
    if _tem(t, r"publicad|publica-se|conclu|\bnorma\b|\blei\b|sancion|promulg|transformad"):
        if _tem(t, r"(?<!des)arquiv"):
            return None
    if _tem(t, r"\bprejudicad[ao]|perd(eu|a) (a )?eficacia"):
        return "encerrada_sem_norma"
    if _tem(t, r"\bretirad[ao]|\bretirada\b"):
        if _tem(t, r"pauta|ordem do dia|solicita|pedido|requer|sessao|reuniao"):
            return "em_analise"
        if _tem(t, r"autor|definitiv|tramitacao|arquivad"):
            return "encerrada_sem_norma"
        return None
    if _tem(t, r"para (o )?arquivamento|aguardando (o )?arquivamento|posterior arquivamento|encaminhad[ao] (para|ao) arquiv|remetid[ao] ao arquivo"):
        return None   # arquivamento pedido ou a caminho: pode ser o fim administrativo de uma lei que já saiu
    if _tem(t, r"(?<!des)arquivad[ao]|\barquivamento\b"):
        return "encerrada_sem_norma"
    # Parecer de comissão (o jurídico da Casa não é comissão)
    if _tem(t, r"\bparecer|\brelatorio"):
        if _tem(t, r"juridic|procuradoria|assessoria|aguard|emissao|solicit|pedid|para parecer|encaminh|remessa"):
            return "em_analise"
        if _tem(t, r"favoravel|contrari|concluido|emitido|aprovado|recebido|reuniao conjunta|com parecer|exarado"):
            return "parecer_comissao"
        return None
    if _tem(t, r"\bprotocolad[ao]|\bapresentad[ao]|\bapresentacao\b|\bautuad[ao]|recebid[ao] (no|pelo) protocolo|\bprotocolo\b|entrada d[oa]|recebimento de (proposicao|projeto|materia)"):
        return "apresentada"
    if _tem(t, r"desarquiv|aguard|distribu|relator|ordem do dia|inclus|inclui|pauta|leitura|\blid[ao]\b|expediente|encaminh|recebid|despacho|analise|tramit|adiad|vista|discussao|"
               r"redacao final|comiss|secretaria|diretoria|departamento|juridic|procuradoria|assessoria|cumprindo prazo|prazo|em estudo|para providencias|remetid|enviad|devolu|\bturno\b|votacao|instruid|diligencia"):
        return "em_analise"
    return None


def etapa(sigla: str, descricao: str, texto: str = "") -> str:
    """Só o status: a descrição e, se ela não decidir, a sigla. O texto livre da tramitação não entra (ver desvio de 11/11)."""
    return etapa_texto(descricao) or etapa_texto(sigla) or "sem_regra"


DEPOIS_DA_APROVACAO = {"aprovada_casa", "enviada_sancao", "vetada", "veto_derrubado", "veto_mantido", "norma_publicada"}
MUDANCA = {"norma_publicada", "vetada", "veto_derrubado", "veto_mantido", "aprovada_casa", "rejeitada", "encerrada_sem_norma"}


def mudancas_da_materia(eventos, tem_norma: bool):
    """Eventos [(data, etapa)] de uma matéria -> [(data, etapa, conta_como_mudanca)], em ordem de data.

    Arquivamento depois de aprovação, envio à sanção ou norma, ou de matéria com norma vinculada pela câmara, é
    rotina de arquivo e sai como andamento, não como "encerrada sem norma" (a mesma regra da Câmara dos Deputados,
    docs/portal.md, desvio de 11/11). A mesma etapa repetida em seguida conta uma vez."""
    out, passou, anterior = [], tem_norma, None
    for d, e in sorted(eventos, key=lambda x: str(x[0])):
        conta = e in MUDANCA and e != anterior
        if e == "encerrada_sem_norma" and passou:
            conta = False
        if e in DEPOIS_DA_APROVACAO:
            passou = True
        out.append((d, e, conta))
        if e in MUDANCA:
            anterior = e
    return out


# ---------- carga ----------

def carregar(T: Path, camaras: set[str]):
    st = {}
    for f in glob.glob(str(T / "tabelas-*.json")):
        for ib, c in json.load(open(f, encoding="utf-8"))["camaras"].items():
            if ib in camaras:
                st[ib] = {s["id"]: (s.get("sigla") or "", s.get("descricao") or "") for s in c.get("statustramitacao") or []}
    tram = collections.defaultdict(list)   # (c, materia) -> [(data, etapa)]
    textos = collections.Counter(); por_etapa = collections.Counter(); n = 0
    for f in glob.glob(str(T / "tramitacoes-*.json")):
        for t in json.load(open(f, encoding="utf-8"))["tramitacoes"]:
            if t["c"] not in camaras:
                continue
            sg, de = st.get(t["c"], {}).get(t["status"], ("", ""))
            e = etapa(sg, de, t.get("texto") or "")
            tram[(t["c"], t["materia"])].append((t["data_tramitacao"], e))
            textos[(norm(de), e)] += 1; por_etapa[e] += 1; n += 1
    normas = {}
    for f in glob.glob(str(T / "normas-*.json")):
        for x in json.load(open(f, encoding="utf-8"))["normas"]:
            if x["c"] in camaras:
                normas[(x["c"], x["id"])] = x
    materias = {}
    for f in glob.glob(str(T / "materias-*.json")):
        for m in json.load(open(f, encoding="utf-8"))["materias"]:
            if m["c"] in camaras:
                materias[(m["c"], m["id"])] = m
    return tram, normas, materias, textos, por_etapa, n


def votacoes(V: Path, camaras: set[str]):
    out = []
    for f in glob.glob(str(V / "votos-municipais-*.json")):
        for v in json.load(open(f, encoding="utf-8"))["votacoes"]:
            if v["c"] in camaras and v.get("materia") and v.get("data"):
                out.append(v)
    return out


# ---------- medidas ----------

APROVOU = {"aprovada_casa", "enviada_sancao", "vetada", "veto_derrubado", "veto_mantido", "norma_publicada"}


def wilson(k, n, z=1.96):
    if not n:
        return None
    p = k / n; d = 1 + z * z / n; c = p + z * z / (2 * n); r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return [round((c - r) / d, 4), round((c + r) / d, 4)]


def _d(s):
    try:
        return date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def m1(vots, tram):
    casos = []
    for v in vots:
        r = norm(v.get("resultado"))
        aprovada = "aprovad" in r and "rejeitad" not in r and "nao aprovad" not in r
        rejeitada = "rejeitad" in r or "nao aprovad" in r
        if not (aprovada or rejeitada):
            continue
        k = (v["c"], v["materia"]["id"])
        if k not in tram:
            continue
        d0 = _d(v["data"]); alvo = APROVOU if aprovada else {"rejeitada"}
        ok = any(e in alvo and (dt := _d(d)) and d0 <= dt <= d0 + timedelta(days=15) for d, e in tram[k])
        casos.append({"c": v["c"], "materia": v["materia"]["id"], "votacao": v["id"], "tipo": "aprovada" if aprovada else "rejeitada", "concorda": ok})
    return casos


def m2(materias, normas, tram):
    casos = []
    for k, m in materias.items():
        if k not in tram:
            continue
        ds = [_d(normas[(m["c"], n)]["data"]) for n in m.get("normas") or [] if (m["c"], n) in normas and _d(normas[(m["c"], n)]["data"])]
        if not ds:
            continue
        dn = min(ds)
        ok = any(e in ("aprovada_casa", "enviada_sancao") and (dt := _d(d)) and dt <= dn for d, e in tram[k])
        casos.append({"c": m["c"], "materia": m["id"], "concorda": ok})
    return casos


def resumo(casos, filtro=lambda c: True):
    cs = [c for c in casos if filtro(c)]; k = sum(c["concorda"] for c in cs)
    por = collections.defaultdict(lambda: [0, 0])
    for c in cs:
        por[c["c"]][0] += c["concorda"]; por[c["c"]][1] += 1
    return {"n": len(cs), "concordam": k, "proporcao": round(k / len(cs), 4) if cs else None, "wilson95": wilson(k, len(cs)),
            "camaras": len(por), "camaras_com_zero": sum(1 for a, b in por.values() if a == 0),
            "por_camara": {c: [a, b] for c, (a, b) in sorted(por.items())}}


def controle_positivo(casos_fn, tram, casos, semente=20261111, n=100):
    """Planta em_analise nas tramitações de n casos concordantes e confere que a concordância cai exatamente n."""
    conc = [c for c in casos if c["concorda"]]
    alvo = random.Random(semente).sample(conc, min(n, len(conc)))
    chaves = {(c["c"], c["materia"]) for c in alvo}
    t2 = {k: ([(d, "em_analise") for d, _ in v] if k in chaves else v) for k, v in tram.items()}
    depois = casos_fn(t2)
    caiu = sum(c["concorda"] for c in casos) - sum(c["concorda"] for c in depois)
    afetados = sum(1 for c in casos if c["concorda"] and (c["c"], c["materia"]) in chaves)
    return {"plantados_materias": len(chaves), "casos_afetados": afetados, "queda": caiu, "ok": caiu == afetados and caiu > 0}


def main(argv=None):
    a = argv or sys.argv[1:]
    T, V, P, metade, saida = Path(a[0]), Path(a[1]), json.load(open(a[2], encoding="utf-8")), a[3], Path(a[4])
    cams = set(P[metade])
    tram, normas, materias, textos, por_etapa, n = carregar(T, cams)
    vots = votacoes(V, cams)
    c1, c2 = m1(vots, tram), m2(materias, normas, tram)
    sem = por_etapa["sem_regra"]
    dist = collections.Counter(k[0] for k in textos)
    out = {"metade": metade, "camaras": len(cams), "tramitacoes": n,
           "cobertura": {"tramitacoes_com_etapa": n - sem, "proporcao": round((n - sem) / n, 4) if n else None,
                         "status_distintos": len(dist), "status_distintos_sem_regra": len({k[0] for k in textos if k[1] == "sem_regra"})},
           "por_etapa": dict(por_etapa.most_common()),
           "M1_aprovadas": resumo(c1, lambda c: c["tipo"] == "aprovada"), "M1_rejeitadas": resumo(c1, lambda c: c["tipo"] == "rejeitada"),
           "M2": resumo(c2),
           "controle_M1": controle_positivo(lambda t: [c for c in m1(vots, t) if c["tipo"] == "aprovada"], tram, [c for c in c1 if c["tipo"] == "aprovada"]),
           "controle_M2": controle_positivo(lambda t: m2(materias, normas, t), tram, c2)}
    if metade == "desenvolvimento":   # só o desenvolvimento mostra os textos (para escrever a regra)
        out["textos_por_etapa"] = {e: [[t, k] for (t, ee), k in textos.most_common() if ee == e][:60] for e in por_etapa}
        out["discordantes_M1"] = [c for c in c1 if not c["concorda"] and c["tipo"] == "aprovada"][:200]
        out["discordantes_M2"] = [c for c in c2 if not c["concorda"]][:200]
    saida.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: (v if k in ("cobertura", "por_etapa") else {x: v[x] for x in ("n", "proporcao", "wilson95", "camaras_com_zero")} if isinstance(v, dict) and "n" in v else v)
                      for k, v in out.items() if k not in ("textos_por_etapa", "discordantes_M1", "discordantes_M2")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("tramitacao", help="pasta da coleta de tramitação")
    ap.add_argument("votos", help="pasta dados/votos do portal")
    ap.add_argument("particao", help="particao.json")
    ap.add_argument("metade", help="nome da metade da partição a medir")
    ap.add_argument("saida")
    a = ap.parse_args()
    main([a.tramitacao, a.votos, a.particao, a.metade, a.saida])
