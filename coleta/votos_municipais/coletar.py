"""Coleta votacoes nominais (voto por vereador) via API SAPL, para as camaras com
status 'ok' em vereadores.json. Um host por thread; paralelo entre hosts, nunca
dentro do host. Cliente: sapl_votos.py (HostSapl de coleta/_http.py com a lista branca das votações).

Regra (fixada antes da coleta):
- janela: votacoes de sessoes plenarias com data_inicio entre DESDE e HOJE;
- nominal = registro de votacao com >= 1 VotoParlamentar;
- por camara, no maximo CAP votacoes nominais, as mais recentes por ordem de
  registro (id decrescente dos votos individuais); CAP=0: todas;
- os votos individuais da janela sao lidos ate o fim da lista (sem limite de paginas desde 12/11/2026;
  MAX_PAG_VOTOS > 0 recoloca um teto e marca limite_paginas); quando o servidor ignora id__in, cada
  registro que faltar e buscado pelo detalhe /<id>/ (ou pela lista inteira, se for mais barato), sem teto;
- votacao de teste ou treinamento (ementa com marca explicita, lista fechada em MARCAS_TESTE) fica fora;
- simbolicas (registro sem voto individual) so contadas, pela data de registro;
- teste de controle do filtro de data: a mesma contagem com uma data no futuro
  (DATA_FUTURA). Se der o mesmo numero, o servidor ignora data_hora__gte (Franca: 53.198 com 2025 e com 2030) e o
  total da API e o da historia inteira do sistema, nao "desde DESDE"; o portal so usa o total quando o controle da 0.
"""
import argparse, json, os, re, sys, time, threading, traceback, datetime as dt, collections, math
from concurrent.futures import ThreadPoolExecutor, as_completed
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sapl_votos

BASE = sapl_votos.BASE
VER = os.environ.get("VEREADORES_JSON", os.path.join(os.path.dirname(BASE), "vereadores", "vereadores.json"))
RES = os.path.join(BASE, "resultados")
DESDE = os.environ.get("DESDE", "2025-02-01")
# HOJE fixo deixava a coleta semanal presa na janela da primeira coleta; agora é a data do dia
HOJE = os.environ.get("HOJE") or dt.date.today().isoformat()
# Data no futuro do teste de controle do filtro data_hora__gte: dez anos depois de HOJE, sem registro possivel
DATA_FUTURA = (dt.date.fromisoformat(HOJE) + dt.timedelta(days=3650)).isoformat()
# CAP=0: sem limite (todas as votações nominais da janela)
CAP = int(os.environ.get("CAP", "150")) or 10**9
# Teto de paginas de votos por camara. Era 60 (6.000 votos): em 96 camaras a coleta parava ali e o portal dizia
# "todas as votacoes do periodo". 0 = sem teto, ate o fim da lista.
MAX_PAG_VOTOS = int(os.environ.get("MAX_PAG_VOTOS", "0") or 0)
# Votacao de teste ou de treinamento do sistema: lista fechada de marcas explicitas na ementa. Nao entra
# palavra solta como "teste" ou "treinamento" (ha "teste do pezinho", "espaco para treinamento" em ementas reais).
MARCAS_TESTE = [
    ("treinamento de votacao ou do sistema", r"treinamento d[eao]s? (vota[cç]|sistema|painel|sapl)"),
    ("teste de votacao ou do sistema", r"testes? d[eao]s? (vota[cç]|sistema|painel|sapl)"),
    ("teste no sistema", r"testes? n[oa]s? (sistema|painel|sapl)"),
    ("materia ficticia", r"(proposta|projeto|mat[eé]ria|vota[cç][aã]o|requerimento|indica[cç][aã]o|mo[cç][aã]o) fict[ií]ci"),
    ("votacao ou materia de teste", r"(vota[cç][aã]o|mat[eé]ria|projeto|proposta|requerimento) (de |para )?testes?\b"),
    ("para fins de teste", r"para fins? de testes?"),
    ("simulacao de votacao", r"simula[cç][aã]o de vota"),
    ("ementa so 'teste'", r"^\W*testes?\W*\d*\W*$"),
]
_MARCAS_TESTE = [(m, re.compile(rx, re.I)) for m, rx in MARCAS_TESTE]


def e_teste(ementa):
    """Marca de votacao de teste/treinamento na ementa (lista fechada), ou None."""
    if not isinstance(ementa, str):
        return None
    for motivo, rx in _MARCAS_TESTE:
        if rx.search(ementa):
            return motivo
    return None
# Tipos de "sessao plenaria" que nao sao sessao do plenario: algumas camaras cadastram reunioes
# de comissao, audiencias e o parlamento mirim/jovem como SessaoPlenaria. Votacoes nessas sessoes
# ficam fora (nao contam para o cap). Tipo sem nome: mantido e marcado.
import re
NAO_PLENARIA = re.compile(r"comiss|audi[eê]ncia|\bccj|\bcpi\b|semin[aá]rio|f[oó]rum|confer[eê]ncia|"
                          r"mirim|jovem|juvenil|estudantil|crian[cç]a|teste|treinamento|simula", re.I)
# "Reuniao" so e plenario quando qualificada como as sessoes do plenario (uso comum em MG)
REUNIAO = re.compile(r"reuni[aã]o", re.I)
REUNIAO_PLEN = re.compile(r"ordin[aá]ria|extraordin|especial|solene|preparat|plen[aá]ri|itinerante|virtual|remota|h[ií]brida", re.I)


# sigla de comissao (maiusculas, comeca com C, 2-7 letras: CLR, CLJR, CFO, CCJRLP...); sensivel a caixa
SIGLA_COMISSAO = re.compile(r"\bC[A-Z]{1,6}\b")


def e_plenaria(nome):
    if nome is None:
        return True
    if NAO_PLENARIA.search(nome) or SIGLA_COMISSAO.search(nome):
        return False
    if REUNIAO.search(nome) and not REUNIAO_PLEN.search(nome):
        return False
    return True
WORKERS = int(os.environ.get("WORKERS", "40"))
LOG = None             # BASE/run.log, aberto por main(); importar o módulo não cria arquivo
plock = threading.Lock()


def log(*a):
    if LOG is not None:
        LOG.write(time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a) + "\n")


def abrir_log():
    """Cria a pasta de resultados e abre o log da coleta; chamada por main()."""
    global LOG
    os.makedirs(RES, exist_ok=True)
    if LOG is None:
        LOG = open(os.path.join(BASE, "run.log"), "a", buffering=1)


class Falha(Exception):
    pass


def as_results(b):
    if isinstance(b, list):
        return b, {"_lista": True}
    if isinstance(b, dict) and "results" in b:
        return b["results"], (b.get("pagination") or {})
    return None, None


def paginate(H, path, max_pages=8):
    out, urls = [], []
    st, b, u = H.get_json(path)
    urls.append(u)
    res, pag = as_results(b) if st == 200 else (None, None)
    if res is None:
        return None, urls, f"http_{st}", None, False
    if pag.get("_lista"):
        return res, urls, "ok", len(res), True
    out += res
    total = pag.get("total_entries")
    page = 1
    while pag.get("next_page") and page < max_pages:
        page = pag["next_page"]
        sep = "&" if "?" in path else "?"
        st, b, u = H.get_json(f"{path}{sep}page={page}")
        urls.append(u)
        res, pag = as_results(b) if st == 200 else (None, None)
        if res is None:
            return out, urls, f"pagina_{page}_http_{st}", total, False
        out += res
    ok = "ok" if (total is None or len(out) >= total) else "incompleto"
    return out, urls, ok, total, False


def chunks(xs, n=100):
    xs = list(xs)
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def fetch_by_ids(H, endpoint, ids, r, key):
    """GET endpoint?id__in=... em lotes de 100 e confere que o filtro foi aplicado.
    Servidor que ignora id__in: a partir dai, os ids que faltam vem pelo detalhe /<id>/, um pedido por id,
    ou pela lista inteira do endpoint quando ela custa menos paginas que os pedidos por id. Sem teto: o teto de 30
    detalhes descartava em silencio 1.208 votacoes nominais em 9 camaras."""
    out = {}
    ids = sorted(set(i for i in ids if isinstance(i, int)))
    ign = r.setdefault("filtro_id_in_ignorado", {})
    for ch in chunks(ids, 100):
        if key in ign:
            break
        s = set(ch)
        p = f"{endpoint}?id__in={','.join(map(str, ch))}&page_size=100"
        st, b, u = H.get_json(p)
        r["urls"].setdefault(key, []).append(u)
        rows, pag = as_results(b) if st == 200 else (None, None)
        if rows is None:
            raise Falha(f"{key}_http_{st}")
        tot = (pag or {}).get("total_entries")
        if any(x.get("id") not in s for x in rows) or (isinstance(tot, int) and tot > len(ch)):
            msg = f"{key}: filtro id__in ignorado pelo servidor; filtrado localmente"
            if msg not in r["notas"]:
                r["notas"].append(msg)
            ign[key] = (pag or {}).get("total_entries")
        else:
            # filtro aplicado: as paginas seguintes do mesmo lote (servidor com page_size menor que 100)
            page = 1
            while (pag or {}).get("next_page") and page < 20:
                page = pag["next_page"]
                st, b, u = H.get_json(f"{p}&page={page}")
                r["urls"].setdefault(key, []).append(u)
                more, pag = as_results(b) if st == 200 else (None, None)
                if more is None:
                    break
                rows = rows + more
                if any(x.get("id") not in s for x in more):   # filtro ignorado descoberto numa página seguinte
                    ign[key] = (pag or {}).get("total_entries")
                    msg = f"{key}: filtro id__in ignorado pelo servidor; filtrado localmente"
                    if msg not in r["notas"]:
                        r["notas"].append(msg)
                    break
        for x in rows:
            if x.get("id") in s:
                out[x["id"]] = x
    falta = [i for i in ids if i not in out]
    if falta and key in ign and ign[key] and math.ceil(ign[key] / 100) < len(falta):
        rows, urls, ok, tot, lista = paginate(H, f"{endpoint}?page_size=100", max_pages=10**6)
        r["urls"].setdefault(key, []).extend(urls)
        fs = set(falta)
        for x in rows or []:
            if x.get("id") in fs:
                out[x["id"]] = x
        falta = [i for i in ids if i not in out]
    for i in falta:
        st, b, u = H.get_json(f"{endpoint}{i}/")
        r["urls"].setdefault(key, []).append(u)
        if st == 200 and isinstance(b, dict) and b.get("id") == i:
            out[i] = b
    falta = [i for i in ids if i not in out]
    return out, falta


def d10(s):
    return s[:10] if isinstance(s, str) else None


def controle_filtro_data(H, r, endpoint, total_janela, chave):
    """Teste de controle do filtro de data: pede a mesma contagem com data_hora__gte = DATA_FUTURA.
    resultado: "aplicado" (deu 0: o filtro funciona), "ignorado" (deu o mesmo total: o servidor ignora o filtro e o
    total e o da historia inteira), "inconclusivo" (outro numero) ou "nao_verificado" (o pedido falhou)."""
    p = f"{endpoint}?data_hora__gte={DATA_FUTURA}&page_size=1"
    st, b, u = H.get_json(p)
    r["urls"]["controle_filtro_data_" + chave] = u
    rows, pag = as_results(b) if st == 200 else (None, None)
    tf = None
    if rows is None or pag.get("_lista"):
        res = "nao_verificado"
    else:
        tf = pag.get("total_entries")
        if tf == 0:
            res = "aplicado"
        elif isinstance(tf, int) and tf == total_janela:
            res = "ignorado"
        else:
            res = "inconclusivo"
    if res == "ignorado":
        msg = f"{chave}: filtro data_hora__gte ignorado pelo servidor (mesmo total com {DATA_FUTURA})"
        if msg not in r["notas"]:
            r["notas"].append(msg)
    return {"data_futura": DATA_FUTURA, "total_janela": total_janela, "total_futuro": tf, "resultado": res, "url": u}


def coletar(cam, nomes_lista):
    host, ibge = cam["host"], cam["ibge"]
    H = sapl_votos.Host(host)
    r = {"ibge": ibge, "host": host, "status": None, "notas": [], "urls": {}, "cap": CAP,
         "desde": DESDE, "ate": HOJE}
    try:
        H.load_robots()
        r["crawl_delay"] = H.delay
        base = f"/api/sessao/votoparlamentar/?data_hora__gte={DESDE}&o=-id&page_size=100"
        votos, seen = [], collections.OrderedDict()
        vids_seen = set()
        page, exhausted, target = 1, False, CAP + 1
        reg, ordm, expd, ses = {}, {}, {}, {}
        reg_falta, ord_falta, exp_falta, ses_falta = set(), set(), set(), set()
        tipos_ses = None
        sem_votacao = 0
        while True:
            while not exhausted and len(seen) < target:
                if MAX_PAG_VOTOS and page > MAX_PAG_VOTOS:
                    r["notas"].append(f"limite de {MAX_PAG_VOTOS} paginas de votos atingido")
                    r["limite_paginas"] = True
                    break
                p = base if page == 1 else f"{base}&page={page}"
                st, b, u = H.get_json(p)
                if st == 404 and page > 1:
                    # 404 no meio da leitura passou numa segunda tentativa nas três câmaras medidas (guardar_resposta, em coleta/_http.py)
                    st, b, u = H.get_json(p)
                r["urls"].setdefault("votos", []).append(u)
                rows, pag = as_results(b) if st == 200 else (None, None)
                if rows is None:
                    if page == 1:
                        raise Falha(f"votos_http_{st}")
                    r["notas"].append(f"votos pagina {page}: http_{st}; parado aqui")
                    r["votos_incompleto"] = True
                    exhausted = True
                    break
                if pag.get("_lista"):
                    r["notas"].append(f"votos: API devolve lista simples ({len(rows)}); filtro e ordem locais")
                    rows = [x for x in rows if (d10(x.get("data_hora")) or "") >= DESDE]
                    rows.sort(key=lambda x: -(x.get("id") or 0))
                    exhausted = True
                    r["leitura_alcancou_inicio_da_janela"] = True   # lista inteira, filtrada aqui
                else:
                    if page == 1:
                        r["votos_total_api"] = pag.get("total_entries")
                        r["controle_filtro_data"] = controle_filtro_data(
                            H, r, "/api/sessao/votoparlamentar/", pag.get("total_entries"), "votos")
                    bad = [x for x in rows if not ((d10(x.get("data_hora")) or "") >= DESDE)]
                    if bad:
                        # a leitura chegou a votos de antes da janela: a contagem dos lidos com data cobre a janela toda
                        r["leitura_alcancou_inicio_da_janela"] = True
                        msg = "votos: filtro data_hora__gte nao aplicado em parte dos registros; filtrado localmente"
                        if msg not in r["notas"]:
                            r["notas"].append(msg)
                        if len(bad) == len(rows) and rows:
                            # ordem -id: pagina inteira anterior a janela = o resto da lista tambem e (servidor que
                            # ignora o filtro de data devolveria o historico inteiro)
                            r["notas"].append(f"votos: pagina {page} toda anterior a {DESDE}; leitura encerrada nela")
                            exhausted = True
                        rows = [x for x in rows if x not in bad]
                    ids = [x.get("id") for x in rows]
                    if ids != sorted(ids, reverse=True):
                        msg = "votos: ordem -id nao respeitada"
                        if msg not in r["notas"]:
                            r["notas"].append(msg)
                    if not pag.get("next_page"):
                        exhausted = True
                        r["leitura_alcancou_inicio_da_janela"] = True   # fim da lista
                    page += 1
                for x in rows:
                    if x.get("id") in vids_seen:
                        continue
                    vids_seen.add(x.get("id"))
                    v = x.get("votacao")
                    if not isinstance(v, int):
                        sem_votacao += 1
                        continue
                    votos.append(x)
                    seen.setdefault(v, None)
            order = list(seen)
            partial_tail = (not exhausted) or r.get("limite_paginas") or r.get("votos_incompleto")
            complete = order[:-1] if partial_tail else order
            # ---- registros
            need = [v for v in complete if v not in reg and v not in reg_falta]
            if need:
                got, falta = fetch_by_ids(H, "/api/sessao/registrovotacao/", need, r, "registros")
                reg.update(got)
                reg_falta |= set(falta)
            oids = {reg[v].get("ordem") for v in complete if v in reg} - set(ordm) - ord_falta - {None}
            eids = {reg[v].get("expediente") for v in complete if v in reg} - set(expd) - exp_falta - {None}
            if oids:
                got, falta = fetch_by_ids(H, "/api/sessao/ordemdia/", oids, r, "ordemdia")
                ordm.update(got); ord_falta |= set(falta)
            if eids:
                got, falta = fetch_by_ids(H, "/api/sessao/expedientemateria/", eids, r, "expedientemateria")
                expd.update(got); exp_falta |= set(falta)

            def item(v):
                g = reg.get(v) or {}
                if g.get("ordem") in ordm:
                    return ordm[g["ordem"]], "ordem"
                if g.get("expediente") in expd:
                    return expd[g["expediente"]], "expediente"
                return None, None
            sids = set()
            for v in complete:
                it, _ = item(v)
                if it and isinstance(it.get("sessao_plenaria"), int):
                    sids.add(it["sessao_plenaria"])
            sids -= set(ses) | ses_falta
            if sids:
                got, falta = fetch_by_ids(H, "/api/sessao/sessaoplenaria/", sids, r, "sessoes")
                ses.update(got); ses_falta |= set(falta)
            if ses and tipos_ses is None:
                rows, urls, ok, tot, _ = paginate(H, "/api/sessao/tiposessaoplenaria/?page_size=100", max_pages=3)
                r["urls"]["tiposessao"] = urls
                tipos_ses = {x["id"]: x.get("nome") for x in rows or [] if isinstance(x.get("id"), int)}

            def tsessao(v):
                it, _ = item(v)
                s = ses.get(it.get("sessao_plenaria")) if it else None
                if not s:
                    return None
                t = s.get("tipo")
                return t if isinstance(t, str) else (tipos_ses or {}).get(t)

            def plenaria(v):
                return e_plenaria(tsessao(v))

            def sdata(v):
                it, _ = item(v)
                if not it:
                    return None
                s = ses.get(it.get("sessao_plenaria"))
                return d10(s.get("data_inicio")) if s else None
            datawin = [v for v in complete if (sdata(v) or "") >= DESDE and sdata(v) <= HOJE]
            inwin = [v for v in datawin if plenaria(v)]
            if len(inwin) >= CAP or exhausted or r.get("limite_paginas") or r.get("votos_incompleto"):
                break
            target = len(seen) + (CAP - len(inwin))
        sel = inwin[:CAP]
        r["cap_atingido"] = (len(inwin) > CAP) or (len(inwin) == CAP and not exhausted)
        r["n_votacoes_vistas"] = len(complete)
        r["excluidas_sessao_nao_plenaria"] = sorted(v for v in datawin if not plenaria(v))
        r["tipos_sessao_vistos"] = dict(collections.Counter(str(tsessao(v)) for v in datawin))
        r["tipos_sessao_excluidos"] = sorted({tsessao(v) for v in datawin if not plenaria(v)})
        r["sem_registro"] = sorted(v for v in complete if v not in reg)
        r["sem_sessao_identificada"] = sorted(v for v in complete if v in reg and sdata(v) is None)
        r["fora_da_janela_por_data_da_sessao"] = sorted(v for v in complete if sdata(v) and not (DESDE <= sdata(v) <= HOJE))
        r["votos_sem_votacao"] = sem_votacao
        r["votos_lidos"] = len(vids_seen)
        r["paginas_votos_lidas"] = len(r["urls"].get("votos") or [])
        # ---- tipos, materias
        tipos_res, tipos_mat = {}, {}
        if sel:
            rows, urls, ok, tot, _ = paginate(H, "/api/sessao/tiporesultadovotacao/?page_size=100", max_pages=3)
            r["urls"]["tiporesultado"] = urls
            tipos_res = {x["id"]: x.get("nome") for x in rows or [] if isinstance(x.get("id"), int)}
            mids = {reg[v].get("materia") for v in sel} - {None}
            mats, mfalta = fetch_by_ids(H, "/api/materia/materialegislativa/", mids, r, "materias")
            if mfalta:
                r["notas"].append(f"materias sem retorno: {len(mfalta)}")
            tids = {m.get("tipo") for m in mats.values()} - {None}
            if tids:
                rows, urls, ok, tot, _ = paginate(H, "/api/materia/tipomaterialegislativa/?page_size=100", max_pages=5)
                r["urls"]["tipomateria"] = urls
                tipos_mat = {x["id"]: x.get("sigla") for x in rows or [] if isinstance(x.get("id"), int)}
        else:
            mats = {}
        # ---- votacoes de saida
        selset = set(sel)
        vs, vv = [], []
        porvot = collections.defaultdict(list)
        for x in votos:
            if x["votacao"] in selset:
                porvot[x["votacao"]].append(x)
        valores = collections.Counter()
        dup = 0
        for v in sel:
            g = reg[v]
            it, onde = item(v)
            m = mats.get(g.get("materia")) or {}
            em = m.get("ementa")
            if isinstance(em, str):
                em = " ".join(em.split())
                if len(em) > 300:
                    em = em[:299].rstrip() + "…"
            sid = it.get("sessao_plenaria")
            res = tipos_res.get(g.get("tipo_resultado_votacao"))
            if res is None and isinstance(g.get("__str__"), str) and "Votação: " in g["__str__"]:
                res = g["__str__"].rsplit("Votação: ", 1)[1].strip()
            vs.append({
                "id": v, "c": ibge, "data": sdata(v), "s": sid, "onde": onde, "tipo_sessao": tsessao(v),
                "tipo_votacao": it.get("tipo_votacao"),
                "materia": {"id": g.get("materia"), "sigla": tipos_mat.get(m.get("tipo")),
                            "numero": m.get("numero"), "ano": m.get("ano"), "ementa": em,
                            "u": f"https://{host}/materia/{g.get('materia')}" if g.get("materia") else None},
                "resultado": res,
                "totais": {"sim": g.get("numero_votos_sim"), "nao": g.get("numero_votos_nao"),
                           "abstencoes": g.get("numero_abstencoes")},
                "u": f"https://{host}/sessao/{sid}/resumo",
            })
            ps = set()
            for x in sorted(porvot[v], key=lambda x: x["id"]):
                pid = x.get("parlamentar")
                if pid in ps:
                    dup += 1
                ps.add(pid)
                vv.append([v, pid, x.get("voto")])
                valores[x.get("voto")] += 1
        if dup:
            r["notas"].append(f"{dup} votos repetidos (mesmo parlamentar, mesma votacao)")
        r["votacoes"] = vs
        r["votos"] = vv
        r["valores_voto"] = dict(valores)
        # ---- parlamentares fora da lista
        pids = {x[1] for x in vv if isinstance(x[1], int)}
        fora = sorted(pids - set(nomes_lista))
        fl = []
        if fora:
            got, falta = fetch_by_ids(H, "/api/parlamentares/parlamentar/", fora, r, "parlamentares")
            for pid in fora:
                n = (got.get(pid) or {}).get("nome_parlamentar")
                fl.append({"c": ibge, "id": pid, "n": n})
        r["parlamentares_fora_da_lista"] = fl
        # ---- simbolicas (contagem por data de registro)
        if r["cap_atingido"] and votos:
            d0 = min(d10(x.get("data_hora")) for x in votos)
            D = (dt.date.fromisoformat(d0) + dt.timedelta(days=1)).isoformat()
            nominais = {x["votacao"] for x in votos if d10(x.get("data_hora")) >= D}
        else:
            D = DESDE
            nominais = set(seen)
        if r.get("votos_incompleto") or r.get("limite_paginas"):
            r["n_simbolicas"] = None
            r["notas"].append("simbolicas nao contadas (votos incompletos)")
        else:
            st, b, u = H.get_json(f"/api/sessao/registrovotacao/?data_hora__gte={D}&page_size=1")
            r["urls"]["contagem_registros"] = u
            rows, pag = as_results(b) if st == 200 else (None, None)
            T = None
            if rows is not None and not pag.get("_lista"):
                if all((d10(x.get("data_hora")) or "") >= D for x in rows):
                    T = pag.get("total_entries")
                    # a primeira linha dentro do periodo nao prova o filtro (a ordem pode ser decrescente)
                    cr = controle_filtro_data(H, r, "/api/sessao/registrovotacao/", T, "registros")
                    r["controle_filtro_data_registros"] = cr
                    if cr["resultado"] == "ignorado" and T:
                        r["notas"].append("registros: filtro data_hora__gte ignorado; simbolicas nao contadas")
                        T = None
                else:
                    r["notas"].append("registros: filtro data_hora__gte nao aplicado; simbolicas nao contadas")
            elif rows is not None:
                T = len([x for x in rows if (d10(x.get("data_hora")) or "") >= D])
            r["n_registros_desde"] = T
            r["n_simbolicas"] = (T - len(nominais)) if T is not None else None
            if r["n_simbolicas"] is not None and r["n_simbolicas"] < 0:
                r["notas"].append(f"contagem de simbolicas negativa ({r['n_simbolicas']}); anulada")
                r["n_simbolicas"] = None
        r["simbolicas_desde"] = D
        r["n_votacoes_nominais"] = len(vs)
        T = r.get("n_registros_desde")
        if vs:
            r["status"] = "ok"
        elif T:
            r["status"] = "so_simbolicas"
        elif T == 0:
            r["status"] = "sem_votacao_registrada"
        else:
            r["status"] = "sem_nominal_na_janela"
        return r
    except sapl_votos.HostBlocked as e:
        r["status"] = "inacessivel"
        r["motivo"] = e.reason
        return r
    except Falha as e:
        r["status"] = "inacessivel"
        r["motivo"] = str(e)
        return r
    except Exception as e:
        r["status"] = "inacessivel"
        r["motivo"] = "erro_interno:" + type(e).__name__
        r["traceback"] = traceback.format_exc()[-2000:]
        return r
    finally:
        r["requisicoes_novas"] = H.nreq


def main(argv=None):
    ap = argparse.ArgumentParser(description="Coleta votações nominais (voto por vereador) via API do SAPL.")
    ap.add_argument("hosts", nargs="*", help="só estes hosts (padrão: todas as câmaras com status ok)")
    sel = ap.parse_args(argv).hosts
    abrir_log()
    d = json.load(open(VER))
    cams = [c for c in d["camaras"] if c.get("status") == "ok"]
    lista = collections.defaultdict(dict)
    for v in d["vereadores"]:
        lista[v["c"]][v["id"]] = v["n"]
    if sel:
        cams = [c for c in cams if c["host"] in sel]
    cams.sort(key=lambda c: -(c.get("n_vereadores") or 0))
    redo = os.environ.get("REDO_INACESSIVEL") == "1"
    # REFAZER=1 com hosts na linha de comando: coleta de novo esses hosts mesmo com resultado recente (recoleta das
    # camaras incompletas, coleta/votos_municipais/recoleta.py)
    refazer = os.environ.get("REFAZER") == "1" and bool(sel)

    refresh = float(os.environ.get("REFRESH_DIAS", "0") or 0)

    def pend(c):
        p = os.path.join(RES, c["host"] + ".json")
        if not os.path.exists(p) or refazer:
            return True
        if refresh and time.time() - os.path.getmtime(p) > refresh * 86400:
            return True   # resultado velho: coleta de novo (atualização semanal)
        if redo:
            return json.load(open(p))["status"] == "inacessivel"
        return False
    todo = [c for c in cams if pend(c)]
    log(f"alvo={len(cams)} pendentes={len(todo)} workers={WORKERS}")
    t0 = time.time()
    done = 0
    with ThreadPoolExecutor(WORKERS) as ex:
        futs = {ex.submit(coletar, c, lista[c["ibge"]]): c for c in todo}
        for f in as_completed(futs):
            c = futs[f]
            r = f.result()
            r["coletado_em"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
            final = os.path.join(RES, c["host"] + ".json")
            tmp = final + ".tmp"
            json.dump(r, open(tmp, "w"), ensure_ascii=False)
            os.replace(tmp, final)
            done += 1
            log(f"[{done}/{len(todo)}] {c['host']} {r['status']} {r.get('motivo','')} nom={r.get('n_votacoes_nominais')} simb={r.get('n_simbolicas')} cap={r.get('cap_atingido')} req={r.get('requisicoes_novas')} {int(time.time()-t0)}s")
            with plock:
                write_progress(cams, t0)
    log("fim")


def write_progress(cams, t0):
    st = collections.Counter()
    mot = collections.Counter()
    nv = nvt = 0
    for c in cams:
        p = os.path.join(RES, c["host"] + ".json")
        if os.path.exists(p):
            r = json.load(open(p))
            st[r["status"]] += 1
            nv += r.get("n_votacoes_nominais") or 0
            nvt += len(r.get("votos") or [])
            if r["status"] == "inacessivel":
                mot[r.get("motivo")] += 1
    pr = {"atualizado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
          "alvo": len(cams), "concluidos": sum(st.values()), "por_status": st,
          "inacessiveis_por_motivo": mot, "votacoes_nominais": nv, "votos_individuais": nvt,
          "segundos_nesta_rodada": int(time.time() - t0),
          "nota": "resultados parciais utilizaveis em resultados/<host>.json"}
    tmp = os.path.join(BASE, "progresso.json.tmp")
    json.dump(pr, open(tmp, "w"), ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(BASE, "progresso.json"))


if __name__ == "__main__":
    main()
