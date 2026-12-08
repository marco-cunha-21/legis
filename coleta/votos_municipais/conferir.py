"""Confere votos-municipais*.json e grava verificacao.md e verificacao.json.
1 conferencia de placar; 2 recoleta de 10 votacoes por outra URL; 3 controles positivos;
4 cobertura."""
import json, os, sys, glob, re, random, copy, collections, datetime as dt
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sapl_votos, coletar

BASE = coletar.BASE
SEED = 20261112
CHAVES = {"Sim": "sim", "Não": "nao", "Abstenção": "abstencoes", "Abster": "abstencoes"}   # "Abster": Barra Mansa


def carregar():
    fs = sorted(glob.glob(os.path.join(BASE, "votos-municipais*.json")))
    camaras, votacoes, fora = [], [], []
    idx = [f for f in fs if f.endswith("-indice.json")]
    if idx:
        camaras = json.load(open(idx[0]))["camaras"]
        for f in fs:
            if f in idx:
                continue
            d = json.load(open(f))
            votacoes += d["votacoes"]
            fora += d["parlamentares_fora_da_lista"]
    else:
        d = json.load(open(os.path.join(BASE, "votos-municipais.json")))
        camaras, votacoes, fora = d["camaras"], d["votacoes"], d["parlamentares_fora_da_lista"]
    return fs, camaras, votacoes, fora


# ------------------------------------------------------------------ 1
def placar(v):
    """None = sem totais publicados; senao dict com contagem e divergencias."""
    t = v.get("totais") or {}
    if all(t.get(k) is None for k in ("sim", "nao", "abstencoes")):
        return None
    c = collections.Counter(CHAVES.get(x[1]) for x in v["votos"])
    diverg = {k: {"publicado": t.get(k), "individuais": c.get(k, 0)}
              for k in ("sim", "nao", "abstencoes") if t.get(k) is not None and t.get(k) != c.get(k, 0)}
    return {"ok": not diverg, "diverg": diverg, "zerados": all((t.get(k) or 0) == 0 for k in t)}


def check1(votacoes):
    res = collections.Counter()
    ex, porcam = [], collections.defaultdict(lambda: [0, 0])
    padrao = collections.Counter()
    for v in votacoes:
        p = placar(v)
        if p is None:
            res["sem_totais"] += 1
            continue
        res["com_totais"] += 1
        porcam[v["c"]][0] += 1
        if p["ok"]:
            res["batem"] += 1
            porcam[v["c"]][1] += 1
        else:
            res["divergem"] += 1
            if p["zerados"]:
                res["divergem_totais_zerados"] += 1
            padrao[",".join(sorted(p["diverg"]))] += 1
            ex.append({"c": v["c"], "id": v["id"], "u": v["u"], "totais": v["totais"],
                       "contagem_individual": dict(collections.Counter(x[1] for x in v["votos"])),
                       "diverg": p["diverg"]})
    return res, ex, porcam, padrao


# ------------------------------------------------------------------ 2
def check2(votacoes, camaras):
    host = {c["ibge"]: c["host"] for c in camaras}
    rnd = random.Random(SEED)
    pool = sorted(votacoes, key=lambda v: (v["c"], v["id"]))
    amostra = []
    usados = set()
    # no maximo uma por camara (paralelo entre hosts, nunca dentro do host)
    for v in rnd.sample(pool, len(pool)):
        if v["c"] in usados:
            continue
        usados.add(v["c"])
        amostra.append(v)
        if len(amostra) == 10:
            break

    def um(v):
        H = sapl_votos.Host(host[v["c"]])
        p = f"/api/sessao/votoparlamentar/?votacao={v['id']}&page_size=100"
        try:
            rows, urls, ok, tot, lista = coletar.paginate(H, p, max_pages=3)
        except sapl_votos.HostBlocked as e:
            return {"c": v["c"], "id": v["id"], "erro": e.reason}
        if rows is None:
            return {"c": v["c"], "id": v["id"], "erro": ok, "urls": urls}
        rows = [x for x in rows if x.get("votacao") == v["id"]]
        a = sorted((x[0], x[1]) for x in v["votos"])
        b = sorted((x.get("parlamentar"), x.get("voto")) for x in rows)
        return {"c": v["c"], "id": v["id"], "url": urls[0], "n_publicado": len(a), "n_recoleta": len(b),
                "igual": a == b, "so_publicado": sorted(set(a) - set(b))[:5],
                "so_recoleta": sorted(set(b) - set(a))[:5]}
    with ThreadPoolExecutor(10) as ex:
        return list(ex.map(um, amostra))


# ------------------------------------------------------------------ 3
PRIV = {
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "telefone": re.compile(r"\(\d{2}\)\s?9?\d{4}-?\d{4}\b|\b\d{2}\s9?\d{4}-\d{4}\b"),
    "cpf": re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b"),
}
PRIV_KEYS = re.compile(r'"(e?mail|telefone|fone|celular|cpf|rg|endereco|cep|data_nascimento|ip|user)"\s*:')


def grep_priv(texto):
    hits = {k: rx.findall(texto) for k, rx in PRIV.items()}
    hits["chave_sensivel"] = PRIV_KEYS.findall(texto)
    return {k: v for k, v in hits.items() if v}


def check3(votacoes, fs):
    out = {}
    # 3a: virar um voto plantado
    alvo = next((v for v in votacoes if (placar(v) or {}).get("ok") and
                 any(x[1] in ("Sim", "Não") for x in v["votos"])), None)
    if alvo:
        f = copy.deepcopy(alvo)
        virado = None
        for x in f["votos"]:
            if x[1] in ("Sim", "Não"):
                antes = x[1]
                x[1] = "Não" if antes == "Sim" else "Sim"
                virado = {"parlamentar": x[0], "de": antes, "para": x[1]}
                break
        out["virada"] = {"c": alvo["c"], "id": alvo["id"], "voto_virado": virado,
                         "antes": placar(alvo), "depois": placar(f)}
    # 3b: plantar dados pessoais
    plantado = json.dumps({"n": "Fulano Teste", "obs": "contato fulano.teste@exemplo.com.br, (62) 99876-5432, CPF 123.456.789-09",
                           "email": "x"}, ensure_ascii=False)
    out["plantado"] = grep_priv(plantado)
    # 3c: arquivos reais
    real = {}
    for f in fs:
        real[os.path.basename(f)] = grep_priv(open(f).read())
    out["real"] = real
    # 3d: cache bruto desta coleta (o que foi gravado ja sanitizado na hora da busca): so chaves
    nk, nf = collections.Counter(), 0
    for f in glob.glob(os.path.join(BASE, "cache", "*", "*.json")):
        nf += 1
        for k in PRIV_KEYS.findall(open(f).read()):
            nk[k] += 1
    out["cache"] = {"arquivos": nf, "chaves_sensiveis": dict(nk)}
    return out


def main():
    fs, camaras, votacoes, fora = carregar()
    r1, ex1, porcam, padrao = check1(votacoes)
    sem_c2 = "--sem-recoleta" in sys.argv
    r2 = [] if sem_c2 else check2(votacoes, camaras)
    r3 = check3(votacoes, fs)
    st = collections.Counter(c["status"] for c in camaras)
    cov = {
        "camaras": len(camaras),
        "com_nominal": sum(1 for c in camaras if c["status"] == "ok"),
        "so_simbolicas": st.get("so_simbolicas", 0),
        "sem_votacao_registrada": st.get("sem_votacao_registrada", 0),
        "sem_nominal_na_janela_contagem_indisponivel": st.get("sem_nominal_na_janela", 0),
        "inacessiveis": st.get("inacessivel", 0),
        "nao_coletadas": st.get("nao_coletada", 0),
        "cap_atingido": sum(1 for c in camaras if c.get("cap_atingido")),
        "motivos_inacessivel": dict(collections.Counter(c.get("motivo") for c in camaras if c["status"] == "inacessivel")),
    }
    json.dump({"check1": r1, "check1_padroes": padrao, "check1_exemplos": ex1[:50], "check2": r2, "check3": r3,
               "cobertura": cov}, open(os.path.join(BASE, "verificacao.json"), "w"), ensure_ascii=False, indent=1)
    md = render(fs, camaras, votacoes, fora, r1, ex1, porcam, padrao, r2, r3, cov)
    open(os.path.join(BASE, "verificacao.md"), "w").write(md)
    print(md[:3000])


def pct(a, b):
    return f"{100*a/b:.1f}%" if b else "n/d"


def render(fs, camaras, votacoes, fora, r1, ex1, porcam, padrao, r2, r3, cov):
    L = []
    A = L.append
    A("# Verificação — votos nominais municipais (SAPL)\n")
    A(f"Gerado em {dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}. Arquivos verificados: "
      + ", ".join(f"`{os.path.basename(f)}` ({os.path.getsize(f):,} bytes)" for f in fs) + ".\n")
    A(f"Universo: {len(camaras)} câmaras, {len(votacoes)} votações nominais, "
      f"{sum(len(v['votos']) for v in votacoes)} votos individuais.\n")
    A("## 1. Conferência de placar (totais publicados × votos individuais)\n")
    A("Para cada votação, conta os votos individuais `Sim`, `Não` e `Abstenção` e compara com "
      "`numero_votos_sim`, `numero_votos_nao` e `numero_abstencoes` do próprio registro de votação. "
      "Outros valores (ex.: `Não Votou`) não entram em nenhum total.\n")
    A(f"- Votações com totais publicados: {r1.get('com_totais',0)} (sem totais: {r1.get('sem_totais',0)})")
    A(f"- Batem nos três números: **{r1.get('batem',0)} ({pct(r1.get('batem',0), r1.get('com_totais',0))})**")
    A(f"- Divergem: {r1.get('divergem',0)} — destas, {r1.get('divergem_totais_zerados',0)} têm os três totais publicados = 0")
    cams_div = sorted([(c, n - k, n) for c, (n, k) in porcam.items() if n - k], key=lambda x: -x[1])
    A(f"- Câmaras com ao menos uma divergência: {len(cams_div)} de {len(porcam)}")
    if padrao:
        A("- Campos divergentes (combinação: votações): " + "; ".join(f"{k}: {v}" for k, v in padrao.most_common(8)))
    host = {c["ibge"]: c["host"] for c in camaras}
    if cams_div:
        A("\nCâmaras com mais divergências (ibge, host, divergentes/total):\n")
        for c, d, n in cams_div[:10]:
            A(f"- {c} {host.get(c)}: {d}/{n}")
    if ex1:
        A("\nExemplos de divergência:\n")
        for e in ex1[:8]:
            A(f"- {e['c']} votação {e['id']} ({e['u']}): publicado {e['totais']}, individuais {e['contagem_individual']}")
    A("\n## 2. Recoleta de 10 votações por outra URL (semente 20261112)\n")
    if not r2:
        A("Não executada desta vez.\n")
    else:
        A("Amostra: 10 votações sorteadas com `random.Random(20261112)`, no máximo uma por câmara. Recoleta por "
          "`/api/sessao/votoparlamentar/?votacao=<id>&page_size=100` (a coleta usou "
          "`?data_hora__gte=2025-02-01&o=-id&page_size=100&page=N`), comparando o conjunto (parlamentar, voto).\n")
        ok = sum(1 for x in r2 if x.get("igual"))
        n_erro = sum(1 for x in r2 if "erro" in x)
        A(f"Resultado: **{ok}/{len(r2) - n_erro} idênticas** entre as recoletadas"
          + (f"; {n_erro} não puderam ser recoletadas (erro de rede ou bloqueio) e não contam como diferença" if n_erro else "")
          + ".\n")
        A("| câmara | votação | publicado | recoleta | igual |\n|---|---|---|---|---|")
        for x in r2:
            if "erro" in x:
                A(f"| {x['c']} | {x['id']} | | erro: {x['erro']} | |")
            else:
                A(f"| {x['c']} | {x['id']} | {x['n_publicado']} | {x['n_recoleta']} | {'sim' if x['igual'] else 'NÃO'} |")
        dif = [x for x in r2 if not x.get("igual") and "erro" not in x]
        for x in dif:
            A(f"\n- {x['c']}/{x['id']}: só no publicado {x['so_publicado']}; só na recoleta {x['so_recoleta']}")
    A("\n## 3. Controles positivos\n")
    vr = r3.get("virada")
    if vr:
        A(f"**3a. Voto virado.** Cópia da votação {vr['c']}/{vr['id']} (placar batia) com o voto do parlamentar {vr['voto_virado']['parlamentar']} trocado de {vr['voto_virado']['de']} para {vr['voto_virado']['para']}. "
          f"Antes: ok={vr['antes']['ok']}. Depois: ok={vr['depois']['ok']}, divergências {vr['depois']['diverg']}. "
          + ("A checagem 1 pegou a troca." if not vr['depois']['ok'] else "A checagem 1 NÃO pegou a troca."))
    A(f"\n**3b. Dados pessoais plantados.** Texto com e-mail, telefone, CPF e uma chave `email`: "
      f"o grep acusou {json.dumps(r3['plantado'], ensure_ascii=False)}.")
    tot = {f: h for f, h in r3["real"].items() if h}
    A(f"\n**3c. Arquivos reais.** Mesmo grep nos {len(r3['real'])} arquivos de saída: "
      + ("**zero ocorrências**." if not tot else f"ocorrências: {json.dumps(tot, ensure_ascii=False)[:3000]}"))
    A(f"\n**3d. Cache bruto.** Nos {r3['cache']['arquivos']} arquivos de cache desta coleta (respostas gravadas já "
      f"sem campos pessoais), chaves sensíveis encontradas: {json.dumps(r3['cache']['chaves_sensiveis'], ensure_ascii=False) or '{}'}.")
    A("\n## 4. Cobertura\n")
    kept = collections.Counter(v.get("tipo_sessao") for v in votacoes)
    exc = collections.Counter(t for c in camaras for t in c.get("tipos_sessao_excluidos") or [])
    nexc = sum((c.get("descartadas") or {}).get("excluidas_sessao_nao_plenaria", 0) for c in camaras)
    A(f"Tipos de sessão nas votações mantidas: {json.dumps(dict(kept.most_common()), ensure_ascii=False)}\n")
    A(f"Tipos de sessão excluídos como não plenário ({nexc} votações nominais descartadas): "
      f"{json.dumps(dict(exc.most_common()), ensure_ascii=False)}\n")
    A(f"- Câmaras no universo (status 'ok' em vereadores.json): {cov['camaras']}")
    A(f"- Com ≥ 1 votação nominal na janela: **{cov['com_nominal']}**")
    A(f"- Só votações simbólicas (registros de votação sem nenhum voto individual): {cov['so_simbolicas']}")
    A(f"- Nenhum registro de votação desde 01/02/2025: {cov['sem_votacao_registrada']}")
    if cov["sem_nominal_na_janela_contagem_indisponivel"]:
        A(f"- Sem nominal, contagem de registros indisponível: {cov['sem_nominal_na_janela_contagem_indisponivel']}")
    A(f"- Inacessíveis: {cov['inacessiveis']} {json.dumps(cov['motivos_inacessivel'], ensure_ascii=False) if cov['motivos_inacessivel'] else ''}")
    if cov["nao_coletadas"]:
        A(f"- Não coletadas (coleta encerrada antes): {cov['nao_coletadas']}")
    A(f"- Cap de {coletar.CAP} atingido: {cov['cap_atingido']}")
    A("\n## 5. Ressalvas\n")
    for t in RESSALVAS:
        A("- " + t)
    return "\n".join(L) + "\n"


RESSALVAS = [
    "Regex de telefone: a primeira versão (`\\(?\\b\\d{2}\\)?\\s?9?\\d{4}-\\d{4}\\b`) acusou 2 números de processo "
    "em ementas do RS (`000068-0200`, `000072-0200`), que não são telefones; foi trocada por uma que exige DDD "
    "entre parênteses ou separado por espaço. A mesma conferência achou 1 e-mail institucional "
    "(secretaria estadual) dentro de uma ementa de MT; e-mails, CPFs e telefones em ementas agora são mascarados no build "
    "(contagem em meta.mascaramento_ementas). O resultado 'zero ocorrências' acima é depois dessas duas mudanças.",
    "Divergências de placar concentradas em 2 câmaras e com padrão claro: Bom Jesus do Amparo (MG) publica "
    "abstencoes=1 quando o voto individual é 'Não Votou'; São José da Boa Vista (PR) também diverge em 31/50. "
    "Fora delas, 7 divergências avulsas em 5 câmaras. Valores fora do padrão como 'Abster' e 'Ausente' não entram "
    "em nenhum total (contagem estrita de 'Sim', 'Não', 'Abstenção').",
    "Regra de sessão do plenário: definida durante a coleta, depois de ver que João Pessoa cadastra reuniões de "
    "comissão como sessão plenária. As 16 câmaras já concluídas sem o filtro foram refeitas (cache, sem rebuscar URLs). "
    "'Treinamento' e siglas de comissão (CLR, CLJR, CFO) entraram depois: 2 câmaras refeitas e as demais "
    "corrigidas por pós-filtro no build (essas podem ficar com menos de 150 votações mesmo com cap atingido). "
    "Tipos de sessão com nome ambíguo ('Fixa', 'Móvel') foram mantidos.",
    "João Pessoa (PB): nas 60 páginas de votos mais recentes (limite por câmara) só havia votações de reuniões de "
    "comissão; status sem_nominal_na_janela, nenhuma votação publicada. Pode haver votação nominal de plenário mais antiga.",
    "Simbólicas: contadas pela data de registro (data_hora) do registro de votação, não pela data da sessão, e "
    "incluem registros de sessões não plenárias; com cap atingido, só a partir do dia seguinte ao voto mais antigo "
    "coletado (camaras[].simbolicas_desde).",
    "Recência para o cap: id decrescente dos votos individuais (ordem de registro), não a data da sessão.",
    "51 votações têm a matéria sem retorno da API (sigla/ementa nulas, link da matéria mantido).",
    "4 câmaras não coletadas (coleta encerrada por tempo): Cupira (PE), Franca (SP), Sertaneja (PR), Vitorino (PR).",
    "tipo_votacao é o código numérico que o SAPL devolve; não foi traduzido para rótulo. 'Não Votou' é o valor que "
    "o painel grava para quem não votou; mantido como publicado.",
]


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sem-recoleta", action="store_true", help="pula a checagem 2 (não faz pedido de rede)")
    ap.parse_args()
    main()
