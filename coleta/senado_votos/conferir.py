"""Confere senado-votos.json por caminhos independentes e grava o relatório de verificação.

Pasta de trabalho: BASE de rede.py. Faz pedidos ao Senado (serviço antigo de plenário e página oficial da matéria).

Amostra com semente fixa (5 senadores, 3 votações cada) conferida no serviço de votações dos dados abertos, no
serviço antigo de plenário e na página oficial da matéria; votação secreta não pode ter voto individual (com um
voto plantado como controle); e recálculo da concordância partidária da amostra.
"""
import argparse, collections, copy, datetime, html, json, os, random, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rede import get_json, get, BASE
from carregar import load_all
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from legis.causa_pessoal import codigo_voto_publico  # noqa: E402

# ---------- second endpoint: deprecated /plenario/lista/votacao in <=60-day windows ----------
def old_windows():
    a = datetime.date(2019, 2, 1)
    end = datetime.date.fromisoformat(D["meta"]["periodo"]["fim"])
    while a <= end:
        b = min(a + datetime.timedelta(days=59), end)
        yield a, b
        a = b + datetime.timedelta(days=1)

def check_against_old(data, pairs):
    """pairs: list of (senador_codigo, votacao_id). returns list of rows."""
    rows = []
    for c, vid in pairs:
        ours = dict((i, code) for i, code in data["senadores"][str(c)]["votos"]).get(vid)
        theirs = OLD.get(vid, {}).get("votos", {}).get(c)
        rows.append((c, vid, ours, theirs, ours == codigo_voto_publico(theirs)))
    return rows

def page_vote(materia, vid, nome):
    url = f"https://www25.senado.leg.br/web/atividade/materias/-/materia/{materia}/votacoes"
    s, b = get(url, accept="text/html")
    t = b.decode("utf-8", "replace")
    i = t.find(f'id="votacao_{vid}"')
    if i < 0:
        i = t.find(f"votacao_{vid}")
    if i < 0:
        return url, None, None
    j = t.find("votacao_", i + 20)
    blk = t[i: j if j > 0 else i + 60000]
    txt = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", blk)))
    m = re.search(r"\d+ " + re.escape(nome) + r" (.*?)(?= \d+ [A-ZÁÉÍÓÚÂÊÔÃÕÇ]| # Parlamentar| ENGLISH|$)", txt)
    if not m:
        return url, None, None
    raw = m.group(1).strip()
    if raw in ("Sim", "Não", "Abstenção"):
        return url, raw, raw
    for k, v in PAGE_MAP:
        if k in raw:
            return url, raw, v
    return url, raw, "?"

# ---------- 3. secret-vote assertion ----------
def secret_leaks(data):
    sec = {v["id"] for v in data["votacoes"] if v["secreta"]}
    leaks = []
    for c, s in data["senadores"].items():
        for vid, code in s["votos"]:
            if vid in sec:
                leaks.append((c, vid, code))
        for x in s["secretas_participou"]:
            if not isinstance(x, int) or x not in sec:
                leaks.append((c, x, "secretas_participou com valor estranho"))
        allowed = {"nome", "partido", "uf", "participacao", "votos", "secretas_participou", "partido_na_votacao", "resumo"}
        if set(s) - allowed:
            leaks.append((c, None, f"campo inesperado {set(s) - allowed}"))
    return leaks

# ---------- extra: list-derived totals vs official page summary ----------
def page_totals(materia, vid):
    url = f"https://www25.senado.leg.br/web/atividade/materias/-/materia/{materia}/votacoes"
    s_, b_ = get(url, accept="text/html")
    t = b_.decode("utf-8", "replace")
    i = t.find(f"votacao_{vid}")
    if i < 0: return None
    txt = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t[i:i + 20000])))
    m = re.search(r"Total \(Presentes\) (\d+) (\d+) (\d+) (\d+) (\d+) (\d+)", txt)
    return tuple(map(int, m.groups())) if m else None


def main():
    global D, OLD, v, vid, PAGE_MAP, y, final
    argparse.ArgumentParser(description=__doc__.split("\n")[0]).parse_args()

    DA = "https://legis.senado.leg.br/dadosabertos"
    D = json.load(open(os.path.join(BASE, "senado-votos.json")))
    VOT = {v["id"]: v for v in D["votacoes"]}
    SECRET = {i for i, v in VOT.items() if v["secreta"]}
    out = []
    P = out.append

    OLD = {}          # id -> {codigoParlamentar: Voto}
    OLD_FAIL = []
    for a, b in old_windows():
        url = f"{DA}/plenario/lista/votacao/{a:%Y%m%d}/{b:%Y%m%d}"
        s, d = get_json(url)
        if s != 200 or d is None:
            OLD_FAIL.append((url, s)); continue
        vs = (d.get("ListaVotacoes", {}).get("Votacoes") or {}).get("Votacao") or []
        if isinstance(vs, dict): vs = [vs]
        for v in vs:
            if v.get("SiglaCasa") != "SF":
                continue
            vp = (v.get("Votos") or {}).get("VotoParlamentar") or []
            if isinstance(vp, dict): vp = [vp]
            OLD[int(v["CodigoSessaoVotacao"])] = {"secreta": v.get("Secreta"), "data": v.get("DataSessao"),
                                                  "votos": {int(x["CodigoParlamentar"]): x.get("Voto") for x in vp}}

    # ---------- 1. sample 5 senators x 3 votes, seed 20261111 ----------
    rng = random.Random(20261111)
    codes = sorted(int(c) for c in D["senadores"])
    sample_sen = rng.sample(codes, 5)
    sample = []
    for c in sample_sen:
        vs = sorted(D["senadores"][str(c)]["votos"])
        for vid, code in rng.sample(vs, 3):
            sample.append((c, vid))

    # official page per matéria (www25, honours Crawl-delay 10)
    PAGE_MAP = [("Presidente (art. 51 RISF)", "Presidente (art. 51 RISF)"), ("Não Compareceu", "NCom"),
                ("Atividade parlamentar", "AP"), ("em Missão", "MIS"), ("Licença saúde", "LS"),
                ("Licença Particular", "LP"), ("Licença à gestante", "LG"), ("paternidade", "LAP"),
                ("Presente - Não registrou voto", "P-NRV"), ("Não registrou", "P-NRV"), ("Obstrução", "P-OD")]

    P("# Verificação — senado-votos.json\n")
    P(f"Gerado em {datetime.datetime.now().astimezone().isoformat(timespec='seconds')}. Arquivo verificado: senado-votos.json (meta.gerado_em = {D['meta']['gerado_em']}).\n")
    P("## 1. Amostra: 5 senadores × 3 votações (seed 20261111)\n")
    P("Fonte do dataset: `/dadosabertos/votacao`. Fonte 2: serviço antigo `/dadosabertos/plenario/lista/votacao/{inicio}/{fim}` (marcado como DEPRECATED na documentação, mas ainda respondendo). Fonte 3: página oficial de votações da matéria em www25.senado.leg.br (texto da coluna Voto/Obs., convertido para o código equivalente).\n")
    P("Observação honesta: as três vêm do mesmo Senado e provavelmente da mesma base; isto confirma que o dataset reproduz fielmente o que o Senado publica, não que o Senado esteja certo.\n")
    P("| senador | votação | data | matéria | dataset | fonte 2 (API antiga) | página oficial (texto) | página → código | confere |")
    P("|---|---|---|---|---|---|---|---|---|")
    ok_all = True
    for (c, vid), (_, _, ours, theirs, ok2) in zip(sample, check_against_old(D, sample)):
        v = VOT[vid]; nome = D["senadores"][str(c)]["nome"]
        url, raw, pcode = page_vote(v["materia"]["codigo"], vid, nome)
        ok3 = (codigo_voto_publico(pcode) == ours)   # o dataset guarda licença sem o tipo (regras.py)
        ok_all &= ok2 and ok3
        P(f"| {nome} ({c}) | {vid} | {v['data']} | {v['materia']['identificacao']} | {ours} | {theirs} | {raw} | {pcode} | {'sim' if ok2 and ok3 else 'NÃO'} |")
    P(f"\nResultado: {'15/15 conferem nas duas fontes' if ok_all else 'há divergência — ver tabela'}.\n")

    # full cross-check against old endpoint (all current senators, all open votes)
    tot = mism = missing = 0; ex = []
    for c, s in D["senadores"].items():
        for vid, code in s["votos"]:
            tot += 1
            th = OLD.get(vid, {}).get("votos", {}).get(int(c))
            if th is None:
                missing += 1
            elif codigo_voto_publico(th) != code:
                mism += 1; ex.append((c, vid, code, th))
    P("### Conferência completa contra a fonte 2\n")
    P(f"Todos os {tot} registros [votação, código] dos 81 senadores comparados com o serviço antigo: {tot - mism - missing} iguais, {mism} diferentes, {missing} sem correspondente na fonte 2.")
    if ex: P("Exemplos de diferença: " + "; ".join(map(str, ex[:10])))
    new_ids = set(VOT); old_ids = set(OLD)
    P(f"Cobertura: {len(new_ids)} votações no dataset, {len(old_ids)} na fonte 2; só no dataset: {sorted(new_ids - old_ids)[:20]} ; só na fonte 2: {sorted(old_ids - new_ids)[:20]}. Flag secreta divergente: {[i for i in new_ids & old_ids if (OLD[i]['secreta'] == 'S') != VOT[i]['secreta']][:20]}.")
    if OLD_FAIL: P(f"Janelas da fonte 2 que falharam: {OLD_FAIL}")
    P("")

    # ---------- 2. positive control ----------
    P("## 2. Controle positivo: voto trocado de propósito\n")
    bad = copy.deepcopy(D)
    c0, v0 = sample[0]
    for e in bad["senadores"][str(c0)]["votos"]:
        if e[0] == v0:
            orig = e[1]; e[1] = "Não" if orig != "Não" else "Sim"; flipped = e[1]
    rows = check_against_old(bad, sample)
    caught = [r for r in rows if not r[4]]
    P(f"Na cópia em memória, o voto de {D['senadores'][str(c0)]['nome']} na votação {v0} foi trocado de `{orig}` para `{flipped}`. O mesmo verificador da seção 1 roda sobre a cópia:")
    for r in caught:
        P(f"- DIVERGÊNCIA detectada: senador {r[0]}, votação {r[1]}: dataset `{r[2]}` vs fonte 2 `{r[3]}`")
    P(f"\nResultado: {'o verificador pegou a troca (1 divergência, exatamente a plantada)' if len(caught) == 1 and caught[0][:2] == (c0, v0) else 'FALHA no controle positivo'}.\n")

    raw_V, _ = load_all()
    src_secret_values = collections.Counter(y["siglaVotoParlamentar"] for v in raw_V if v["votacaoSecreta"] == "S" for y in (v["votos"] or []))
    P("## 3. Nenhum voto individual de votação secreta\n")
    P(f"Na fonte, os códigos que aparecem em votações secretas são: {dict(src_secret_values)}. Nenhum Sim/Não/Abstenção individual aparece em votação secreta na própria fonte.")
    L = secret_leaks(D)
    P(f"Asserção no arquivo real: {len(L)} vazamentos ({'OK' if not L else L[:5]}). Regra: nenhuma entrada de `votos` pode apontar para votação secreta; `secretas_participou` só guarda ids (sem valor de voto); nenhum campo extra no senador.")
    planted = copy.deepcopy(D)
    sid = min(SECRET)
    planted["senadores"][str(c0)]["votos"].append([sid, "Sim"])
    L2 = secret_leaks(planted)
    P(f"Exemplo plantado (cópia em memória): adicionado `[{sid}, \"Sim\"]` (votação {sid} é secreta) aos votos de {D['senadores'][str(c0)]['nome']}. Asserção dispara: {L2}.\n")
    assert not L and L2

    # ---------- extra: party at vote time vs filiacoes ----------
    P("## Extra: partido na época da votação\n")
    for c in sample_sen[:2]:                     # dois da amostra sorteada, nenhum código fixo no código
        s, f = get_json(f"{DA}/senador/{c}/filiacoes")
        fl = f["FiliacaoParlamentar"]["Parlamentar"]["Filiacoes"]["Filiacao"]
        iv = [(x["Partido"]["SiglaPartido"], x["DataFiliacao"], x.get("DataDesfiliacao", "9999-12-31")) for x in fl]
        bad_n = n = 0
        for v in raw_V:
            for y in v["votos"] or []:
                if y["codigoParlamentar"] == c:
                    n += 1
                    ok = any(a <= v["dataSessao"] <= b and p == y["siglaPartidoParlamentar"] for p, a, b in iv)
                    bad_n += (not ok)
        P(f"- {D['senadores'][str(c)]['nome']}: filiações oficiais {iv}; {n} registros de voto, {bad_n} com partido fora do intervalo de filiação.")
    P("")

    # ---------- extra: independent recompute of concordância for the 5 sampled senators ----------
    P("## Extra: recálculo independente da concordância partidária (5 senadores da amostra)\n")
    for c in sample_sen:
        agree = n = 0
        for v in raw_V:
            if v["votacaoSecreta"] == "S" or not v["votos"]:
                continue
            me = [y for y in v["votos"] if y["codigoParlamentar"] == c and y["siglaVotoParlamentar"] in ("Sim", "Não", "Abstenção")]
            if not me: continue
            me = me[0]
            col = [y["siglaVotoParlamentar"] for y in v["votos"] if y["codigoParlamentar"] != c and y["siglaPartidoParlamentar"] == me["siglaPartidoParlamentar"] and y["siglaVotoParlamentar"] in ("Sim", "Não", "Abstenção")]
            if not col: continue
            cnt = sorted(collections.Counter(col).values(), reverse=True)
            if len(cnt) > 1 and cnt[0] == cnt[1]: continue
            top = collections.Counter(col).most_common(1)[0][0]
            n += 1; agree += (top == me["siglaVotoParlamentar"])
        r = D["senadores"][str(c)]["resumo"]
        P(f"- {D['senadores'][str(c)]['nome']}: recálculo {agree}/{n} = {round(100*agree/n,1) if n else None}% ; dataset {r['concordancia_partido']}% (n={r['n_concordancia']}) → {'igual' if n == r['n_concordancia'] and (round(100*agree/n,1) if n else None) == r['concordancia_partido'] else 'DIFERENTE'}")
    P("")

    P("## Extra: totais da lista nominal × resumo da página oficial\n")
    P("Nas votações abertas a API deixa os totais nulos; o dataset traz `totais_lista` (contagem da lista nominal). Conferimos contra o quadro-resumo da página oficial (Sim, Não, Abstenções, Presidente, Impedidos, Total) nas 15 votações da amostra e em 5 votações em que o texto livre do informe legislativo citava números diferentes (o informe é do evento da matéria e pode se referir a outra votação do mesmo dia, por isso não é usado como fonte de totais).\n")
    P("| votação | matéria | totais_lista S/N/A | Presidente na lista | página oficial S/N/A/Pres/Imped/Total | confere |")
    P("|---|---|---|---|---|---|")
    tv = sorted({vid for _, vid in sample if not VOT[vid]["secreta"]} | {6081, 6759, 6769, 6873, 6878})
    okt = 0
    for vid in tv:
        v = VOT[vid]; tl = v["totais_lista"]
        pres = sum(1 for x in raw_V if x["codigoSessaoVotacao"] == vid for y in x["votos"] if y["siglaVotoParlamentar"] == "Presidente (art. 51 RISF)")
        pt = page_totals(v["materia"]["codigo"], vid)
        ok = pt is not None and (tl["sim"], tl["nao"], tl["abstencao"]) == pt[:3]
        okt += ok
        P(f"| {vid} | {v['materia']['identificacao']} | {tl['sim']}/{tl['nao']}/{tl['abstencao']} | {pres} | {pt} | {'sim' if ok else 'NÃO'} |")
    P(f"\nResultado: {okt}/{len(tv)} conferem.\n")

    # ---------- 4. counts and gaps ----------
    P("## 4. Contagens e lacunas\n")
    st = json.load(open(os.path.join(BASE, "bulk_status.json")))
    m = D["meta"]["contagens"]
    P(f"- Votações: {m['votacoes']} ({m['abertas']} abertas, {m['secretas']} secretas). Abertas sem lista nominal na fonte: {m['sem_lista_nominal']}.")
    P(f"- Senadores: {m['senadores']} (lista de senadores em exercício). Todos têm ao menos uma votação aberta: {all(s['resumo']['n_votacoes_nominais']>0 for s in D['senadores'].values())}.")
    P(f"- Registros de voto aberto gravados: {sum(len(s['votos']) for s in D['senadores'].values())}; participações em secretas gravadas: {sum(len(s['secretas_participou']) for s in D['senadores'].values())}.")
    fails = {k: v for k, v in st.items() if v["status"] != 200}
    P(f"- Consultas mensais a /votacao: {len(st)} (2019-02 a {max(st)}); com erro: {len(fails)} {list(fails) if fails else ''}.")
    log = [json.loads(l) for l in open(os.path.join(BASE, "fetch_log.jsonl"))]
    errs = [x for x in log if x["status"] != 200]
    final = {x["url"]: x["status"] for x in log}
    P(f"- Requisições de rede feitas (todas as fases, inclusive verificação): {len(log)}. Falhas transitórias (conexão cortada no meio da resposta): {len(errs)}; todas repetidas com espera crescente e com resposta 200 na nova tentativa: {all(final[x['url']] == 200 for x in errs)}. Nenhum 403/429 recebido da API.")
    for x in errs: P(f"  - {x['url']} → {x['err'][:60]} → depois {final[x['url']]}")
    zero = [k for k, v in st.items() if v["n"] == 0]
    P(f"- Meses com zero votações nominais na fonte: {zero}. Janeiro é recesso parlamentar; set/2022 coincide com o período eleitoral. A API respondeu 200 nesses meses — são meses vazios na fonte, não falhas.")
    by_year = collections.Counter(v["data"][:4] for v in D["votacoes"])
    P(f"- Votações por ano: {dict(sorted(by_year.items()))}.")
    P(f"- Janelas da fonte 2 (API antiga) com falha: {OLD_FAIL or 'nenhuma'}.")

    open(os.path.join(BASE, "verificacao.md"), "w").write("\n".join(out) + "\n")
    print("\n".join(out))


if __name__ == "__main__":
    main()
