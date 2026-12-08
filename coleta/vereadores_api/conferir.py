"""Confere vereadores.json contra o acervo e as cadeiras legais e grava verificacao.md.

Uso: python3 conferir.py [--spot]   (--spot refaz 5 pedidos ao SAPL e compara com o arquivo)
"""
import argparse, json, os, re, sys, glob, random, collections, subprocess, copy
_ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
_ap.add_argument("--spot", action="store_true", help="refaz 5 pedidos ao SAPL e compara com o arquivo")
import coletar, sapl_vereadores


def max_cadeiras(pop):
    for lim, n in FAIXAS:
        if pop <= lim:
            return n
    return 55


def checar_cadeiras(n, pop):
    """Retorna motivo do alerta ou None."""
    if pop is None:
        return "sem_populacao"
    mx = max_cadeiras(pop)
    if n > mx:
        return f"acima_do_maximo({n}>{mx})"
    if n < 9:
        return f"abaixo_de_9({n})"
    return None


def main():
    global NOME, RES, FAIXAS, arq, api, ib
    ARGS = _ap.parse_args()

    BASE = coletar.BASE
    OUT = os.path.join(BASE, "vereadores.json")
    D = json.load(open(OUT))
    MUNI = json.load(open(coletar.MUNI))
    POP = {m["ibge"]: m.get("pop") for m in MUNI["municipios"]}
    NOME = {m["ibge"]: f'{m["m"]}/{m["uf"]}' for m in MUNI["municipios"]}
    RES = {}
    for p in glob.glob(os.path.join(BASE, "resultados", "*.json")):
        r = json.load(open(p))
        RES[r["ibge"]] = r

    # CF art. 29, IV (redacao da EC 58/2009): limite maximo de vereadores por faixa populacional
    FAIXAS = [(15000, 9), (30000, 11), (50000, 13), (80000, 15), (120000, 17), (160000, 19),
              (300000, 21), (450000, 23), (600000, 25), (750000, 27), (900000, 29), (1050000, 31),
              (1200000, 33), (1350000, 35), (1500000, 37), (1800000, 39), (2400000, 41),
              (3000000, 43), (4000000, 45), (5000000, 47), (6000000, 49), (7000000, 51),
              (8000000, 53)]


    L = []
    w = L.append

    w("# Verificação — vereadores em exercício via API do SAPL\n")
    c = D["meta"]["contagens"]
    w(f"Gerado a partir de `vereadores.json` ({D['meta']['gerado_em']}). Regra: K = {D['meta']['K']} sessões "
      f"mais recentes entre {D['meta']['desde']} e {D['meta']['ate']}.\n")
    w("```\n" + json.dumps(c, ensure_ascii=False, indent=1) + "\n```\n")

    # ------------------------------------------------------------------ 1. arquivo
    w("## 1. Comparação com o acervo (86 câmaras em municipal.json)\n")
    w("O acervo usa a regra \"presente em qualquer sessão desde 01/02/2025\" sobre um arquivo completo; "
      "a API usa só as 5 sessões mais recentes. Direção esperada: **só-acervo ≥ só-API**. "
      "Só-acervo = quem saiu (suplente que devolveu a cadeira, licenciado, cassado, falecido) ou quem faltou "
      "às 5 últimas sessões. Só-API deveria ser raro: alguém que só começou a aparecer depois do corte do "
      "acervo (o acervo tem data própria por câmara, campo `ult`), ou registro novo.\n")
    arq = collections.defaultdict(dict)
    for v in MUNI["vereadores"]:
        arq[v["c"]][v["id"]] = v
    api = collections.defaultdict(dict)
    for v in D["vereadores"]:
        api[v["c"]][v["id"]] = v
    tot_o = tot_a = tot_b = 0
    linhas = []
    sem_api = []
    CST = {cm["ibge"]: cm for cm in D["camaras"]}
    for ib in sorted(arq, key=lambda i: NOME.get(i, i)):
        r = RES.get(ib)
        if r:
            r = dict(r, status=CST[ib]["status"])
        A = set(arq[ib])
        if not r or r["status"] != "ok":
            sem_api.append((ib, r["status"] if r else "nao_tentada", (r or {}).get("motivo")))
            continue
        B = set(api[ib])
        o, a, b = A & B, B - A, A - B
        tot_o += len(o); tot_a += len(a); tot_b += len(b)
        ult_arq = max((x.get("ult") or "") for x in arq[ib].values())
        sess = r.get("sessoes_usadas") or []
        so_api = ", ".join(f'{api[ib][i]["n"]} ({api[ib][i]["ult"]})' for i in sorted(a))
        so_arq = ", ".join(f'{arq[ib][i]["n"]} ({arq[ib][i].get("ult")})' for i in sorted(b))
        linhas.append(f"| {NOME.get(ib)} | {len(A)} | {len(B)} | {len(o)} | {len(a)} | {len(b)} | "
                      f"{ult_arq} | {sess[-1]['data'] if sess else ''}…{sess[0]['data'] if sess else ''} | "
                      f"{so_api} | {so_arq} |")
    n_cmp = len(linhas)
    w(f"Câmaras comparáveis (acervo e API com lista): **{n_cmp}** de {len(arq)}.\n")
    uni = tot_o + tot_a + tot_b
    if uni:
        w(f"Total: sobreposição **{tot_o}**, só-API **{tot_a}**, só-acervo **{tot_b}**. "
          f"Concordância (sobreposição/união) = **{tot_o/uni:.1%}**; da lista da API, {tot_o/max(1,tot_o+tot_a):.1%} "
          f"está no acervo; do acervo, {tot_o/max(1,tot_o+tot_b):.1%} está na API.\n")
    w("| Câmara | acervo | API | ambos | só-API | só-acervo | última data do acervo | janela K (API) | só-API (nome, ult) | só-acervo (nome, ult no acervo) |")
    w("|---|---|---|---|---|---|---|---|---|---|")
    L += linhas
    w("\nLeitura dos só-API: quem aparece só na API está em sessões posteriores à última data do acervo (esperado) ou "
      "numa câmara cujo acervo está incompleto (o desacordo é do acervo); a tabela acima diz em qual caso cada câmara está.\n")
    if sem_api:
        w("\nCâmaras do acervo sem lista pela API:\n")
        for ib, st, mo in sem_api:
            w(f"- {NOME.get(ib)} ({ib}): {st}{' — ' + mo if mo else ''}")
    w("")

    # ------------------------------------------------------------------ 2. cadeiras
    w("## 2. Checagem de cadeiras (CF art. 29, IV)\n")
    w("Máximo por faixa populacional da EC 58/2009 (9 até 15 mil hab. … 55 acima de 8 milhões). "
      "Alerta quando a contagem passa do máximo da faixa ou fica abaixo de 9. População: campo `pop` de municipal.json. "
      "Acima do máximo é esperado quando, dentro da janela de 5 sessões, um suplente assumiu e o titular voltou "
      "(os dois aparecem). Abaixo de 9 costuma indicar câmara que registra presença de forma incompleta.\n")
    flag = []
    for cm in D["camaras"]:
        if cm["status"] != "ok":
            continue
        mo = checar_cadeiras(cm["n_vereadores"], POP.get(cm["ibge"]))
        if mo:
            flag.append((cm, mo))
    zero = [cm for cm in D["camaras"] if cm["status"] == "ok" and 0 in (cm.get("presentes_por_sessao") or [])]
    w(f"Câmaras com lista: {c['com_lista']}; com alerta: **{len(flag)}** "
      f"({sum(1 for _, m in flag if m.startswith('acima'))} acima do máximo, {sum(1 for _, m in flag if m.startswith('abaixo'))} abaixo de 9). "
      f"Câmaras com lista em que ao menos uma das K sessões tem zero presenças registradas (janela efetiva < 5): {len(zero)}.\n")
    if flag:
        w("| Câmara | pop | máx. | n | alerta | presentes por sessão (K mais recentes) |")
        w("|---|---|---|---|---|---|")
        for cm, mo in sorted(flag, key=lambda x: x[1]):
            p = POP.get(cm["ibge"])
            w(f"| {NOME.get(cm['ibge'])} | {p} | {max_cadeiras(p) if p else ''} | {cm['n_vereadores']} | {mo} | {cm.get('presentes_por_sessao')} |")
    w("")

    ex = D["meta"].get("excluidos", {}).get("registros", [])
    w(f"**Registros excluídos depois da checagem** ({len(ex)}): a checagem de cadeiras achou registros que a regra de presença pega "
      "mas que não são vereadores (participantes de sessões que não são de vereadores e registros de teste). Saem da lista por regra explícita de nome (" + D["meta"].get("excluidos", {}).get("regra", "") +
      "); no meta só ficam câmara e id. Os números acima já são depois da exclusão.\n")
    nk = collections.Counter(len(cm["sessoes_usadas"]) for cm in D["camaras"] if cm["status"] in ("ok", "sem_presenca_registrada", "so_registros_excluidos"))
    w(f"Sessões disponíveis na janela (câmaras com ≥1 sessão): {dict(sorted(nk.items()))} (chave = nº de sessões usadas, valor = câmaras). "
      "Câmaras com menos de 5 sessões desde 01/02/2025 usam todas as que têm.\n")
    w(f"Janela antiga: {c.get('com_lista_janela_antiga')} câmaras com lista ({c.get('vereadores_em_janela_antiga')} vereadores) têm a sessão "
      "mais recente na API anterior a 2026-08-12; a lista delas descreve quem estava em exercício naquela data.\n")

    # ------------------------------------------------------------------ 3. controles positivos
    w("## 3. Controles positivos\n")
    # 3a. sessao falsa
    alvo = None
    for ib, r in sorted(RES.items()):
        if r["status"] == "ok" and len(r.get("sessoes_usadas") or []) == coletar.K and not r.get("presenca_por_sessao"):
            alvo = r
            break
    if alvo:
        H = sapl_vereadores.Host(alvo["host"])
        st, b, u = H.get_json(alvo["urls"]["sessoes"])  if False else (None, None, None)
        # tudo do cache local: nenhuma requisicao
        ses_c = H.cached(alvo["urls"]["sessoes"])
        sess, _ = coletar.as_results(ses_c["body"])
        pres = []
        for u in alvo["urls"]["presenca"]:
            cc = H.cached(u)
            rs, _ = coletar.as_results(cc["body"])
            pres += rs
        chosen = coletar.pick_sessions(sess)
        q0, n0, _ = coletar.contar(chosen, pres, "x")
        fake = {"id": -999, "data_inicio": coletar.HOJE, "hora_inicio": "23:59", "tipo": 1, "legislatura": None}
        fake_pres = [{"id": -1, "sessao_plenaria": -999, "parlamentar": 999999}]
        chosen2 = coletar.pick_sessions(sess + [fake])
        q1, n1, _ = coletar.contar(chosen2, pres + fake_pres, "x")
        caiu = [s for s in chosen if s["id"] not in {x["id"] for x in chosen2}]
        sumiram = sorted(set(q0) - set(q1))
        entraram = sorted(set(q1) - set(q0))
        w(f"**3a. Sessão falsa** — câmara {NOME.get(alvo['ibge'])}, só com dados do cache local (nenhuma requisição). "
          f"Original: sessões {[s['data_inicio'][:10] for s in chosen]} → {len(q0)} vereadores. "
          f"Com uma sessão falsa datada {coletar.HOJE} (id -999) e um presente plantado (parlamentar 999999): "
          f"sessões {[s['data_inicio'][:10] for s in chosen2]} → {len(q1)}. "
          f"Saiu da janela a sessão {[ (s['id'], s['data_inicio'][:10]) for s in caiu]}; "
          f"entraram {entraram}; saíram {sumiram} (presentes só na sessão que caiu). "
          f"{'OK: a contagem reage.' if 999999 in q1 and 999999 not in q0 and len(chosen2)==coletar.K else 'FALHOU'}\n")
        # a mesma sessao falsa antes de 2025-02-01 nao pode entrar
        fake_old = dict(fake, data_inicio="2025-01-31")
        chosen3 = coletar.pick_sessions(sess + [fake_old])
        w(f"Variante: sessão falsa datada 2025-01-31 (fora do intervalo) → entra na janela? "
          f"{'sim (FALHOU)' if any(s['id']==-999 for s in chosen3) else 'não (OK)'}. "
          f"Sessão falsa datada no futuro (2026-12-01) → entra? "
          f"{'sim (FALHOU)' if any(s['id']==-999 for s in coletar.pick_sessions(sess+[dict(fake,data_inicio='2026-12-01')])) else 'não (OK)'}.\n")
        w(f"Câmara sem sessão: pick_sessions([]) = {coletar.pick_sessions([])} → status 'sem_sessao_recente' no coletor.\n")
    # 3b. checagem de cadeiras plantada
    casos = [(12, 10000), (5, 200000), (30, 900000), (9, 10000), (21, 200000)]
    w("**3b. Checagem de cadeiras plantada:**\n")
    w("| n plantado | pop | máx. | alerta |")
    w("|---|---|---|---|")
    for n, p in casos:
        w(f"| {n} | {p} | {max_cadeiras(p)} | {checar_cadeiras(n, p) or '— (sem alerta, esperado)'} |")
    w("\nEsperado: os três primeiros disparam, os dois últimos não.\n")

    # ------------------------------------------------------------------ 4. grep
    w("## 4. Busca por e-mail, telefone e CPF nas saídas e no cache\n")
    PAT = {
        "email": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
        "telefone": r"\(?\b[1-9][0-9]\)?[ .-]?9?[0-9]{4}[ .-][0-9]{4}\b",
        "cpf": r"\b[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}\b",
        "chave_sensivel": r"\"(email|telefone|telefone_residencial|celular|cpf|endereco_residencial|data_nascimento|cep_residencial)\"\s*:",
    }
    alvos = [OUT, os.path.join(BASE, "progresso.json"), os.path.join(BASE, "resultados"), os.path.join(BASE, "cache")]
    w("Alvos: `vereadores.json`, `progresso.json`, `resultados/` e `cache/` inteiro (respostas brutas, já limpas antes de "
      "gravar; os robots.txt entram na busca). O arquivo plantado (`probe/plantado.txt`, fora dos alvos) prova que os padrões disparam.\n")
    w("| padrão | ocorrências nas saídas | ocorrências no arquivo plantado |")
    w("|---|---|---|")
    plant = os.path.join(BASE, "probe", "plantado.txt")
    os.makedirs(os.path.dirname(plant), exist_ok=True)
    open(plant, "w").write('{"email": "fulano.teste@exemplo.com.br", "telefone": "(62) 99876-5432", "cpf": "123.456.789-09"}\n')
    detalhes = {}
    for k, rx in PAT.items():
        out = subprocess.run(["grep", "-rEoh", rx] + alvos, capture_output=True, text=True).stdout.split("\n")
        out = [x for x in out if x]
        pl = subprocess.run(["grep", "-Eoh", rx, plant], capture_output=True, text=True).stdout.split("\n")
        pl = [x for x in pl if x]
        detalhes[k] = collections.Counter(out).most_common(15)
        w(f"| {k} | {len(out)} | {len(pl)} |")
    w("")
    for k, v in detalhes.items():
        if v:
            w(f"Ocorrências de `{k}` (até 15 distintas): " + "; ".join(f"`{a}`×{b}" for a, b in v))
    w("")

    # ------------------------------------------------------------------ 5. spot-check
    w("## 5. Spot-check de 5 vereadores (semente 20261111)\n")
    rng = random.Random(20261111)
    pool = sorted(D["vereadores"], key=lambda v: (v["c"], v["id"]))
    amostra = rng.sample(pool, 5) if len(pool) >= 5 else pool
    spot_file = os.path.join(BASE, "probe", "spot.json")
    spot = json.load(open(spot_file)) if os.path.exists(spot_file) else {}
    if ARGS.spot:
        from concurrent.futures import ThreadPoolExecutor

        def um(v):
            r = RES[v["c"]]
            full = [x for x in r["vereadores"] if x["id"] == v["id"]][0]
            sid = [s["id"] for s in r["sessoes_usadas"] if s["id"] in full["sids"] and s["data"] == v["ult"]][0]
            H = sapl_vereadores.Host(r["host"])
            path = f"/api/sessao/sessaoplenariapresenca/?sessao_plenaria={sid}&parlamentar={v['id']}"
            try:
                st, b, u = H.get_json(path)
                rs, _ = coletar.as_results(b) if st == 200 else (None, None)
                hit = [x for x in (rs or []) if x.get("sessao_plenaria") == sid and x.get("parlamentar") == v["id"]]
                return f"{v['c']}:{v['id']}", {"url": u, "status": st, "n_registros": len(rs or []), "confere": bool(hit),
                                               "sid": sid, "data": v["ult"]}
            except sapl_vereadores.HostBlocked as e:
                return f"{v['c']}:{v['id']}", {"url": path, "status": e.reason, "confere": None, "sid": sid}
        falta = [v for v in amostra if f"{v['c']}:{v['id']}" not in spot]
        with ThreadPoolExecutor(5) as ex:
            for k, val in ex.map(um, falta):
                spot[k] = val
        json.dump(spot, open(spot_file, "w"), ensure_ascii=False, indent=1)
    w("Nova requisição, com URL diferente da usada na coleta: presença filtrada por sessão **e** parlamentar "
      "(`?sessao_plenaria=<id>&parlamentar=<id>`), na sessão em que a pessoa teve a última presença.\n")
    w("| câmara | vereador | id | sessão (data) | URL | HTTP | confere |")
    w("|---|---|---|---|---|---|---|")
    for v in amostra:
        s = spot.get(f"{v['c']}:{v['id']}", {})
        w(f"| {NOME.get(v['c'])} | {v['n']} | {v['id']} | {s.get('sid')} ({s.get('data')}) | {s.get('url','(não executado)')} | {s.get('status')} | {s.get('confere')} |")
    w("")
    w(f"Todas as checagens feitas até agora (incluindo uma amostra anterior, sorteada antes da exclusão dos registros de "
      f"Câmara Mirim/teste): {len(spot)} vereadores, {sum(1 for x in spot.values() if x.get('confere'))} conferem; "
      f"registros devolvidos por consulta: {sorted(set(x.get('n_registros') for x in spot.values()))}.\n")
    w("## 6. Ressalvas\n")
    w("- A regra é a fixada antes da coleta; não foi ajustada depois de ver os dados. A única intervenção posterior é a exclusão "
      "dos 9 registros de Câmara Mirim/teste (seção 2), feita por regra de nome explícita.")
    w("- Muitas câmaras não registram presença em todas as sessões: em " + str(c.get("com_lista_e_sessao_sem_presenca_na_janela")) +
      " câmaras com lista, ao menos uma das 5 sessões tem zero presenças, então a janela efetiva é menor e a chance de perder "
      "alguém aumenta. " + str(c.get("sem_presenca_registrada")) + " câmaras têm sessões desde 01/02/2025 mas nenhuma presença registrada nas 5 mais recentes "
      "(ex.: Votorantim, Fortaleza): ficam sem lista, como manda a regra.")
    w("- 'Em exercício' quer dizer presente numa das 5 sessões mais recentes **que a câmara publicou no SAPL**. Em " +
      str(c.get("com_lista_janela_antiga")) + " câmaras essa sessão mais recente é anterior a 12/08/2026 (até fev/2025): marcadas "
      "`janela_antiga` em camaras[].")
    w("- Contagem acima do máximo constitucional: a explicação provável é suplente e titular dentro da mesma janela (não conferido caso a caso); a lista não distingue os dois.")
    w("- Partido: texto livre do SAPL, sem normalização (há 'UNIÃO', 'UB', 'União Brasil'…), e às vezes desatualizado (PMDB, PRB, "
      "PR, DEM, PSL, PTB…). É a filiação que o endpoint da legislatura devolve, não uma checagem com o TSE.")
    w("- Foto: URL exatamente como o SAPL devolve (muitas em http://). Não foi testado se cada URL de foto responde.")
    w("- Pode haver a mesma pessoa com dois registros de parlamentar na mesma câmara (1 caso de nome repetido achado: "
      "código 4103404).")
    open(os.path.join(BASE, "verificacao.md"), "w").write("\n".join(L) + "\n")
    print("\n".join(L[:12]))
    print("flags:", len(flag), "cmp:", n_cmp, tot_o, tot_a, tot_b)


if __name__ == "__main__":
    main()
