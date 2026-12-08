#!/usr/bin/env python3
"""Situação do mandato de cada vereador listado no portal e homônimos na mesma casa.

Uso:
  mandato_vereadores.py --mandatos <mandatos-municipais.json> --dados <pasta dados/ do portal> --saida <vereadores-mandato.json>

Entrada:
  - mandatos-municipais.json: saída bruta de coleta/cadastros/mandatos_sapl.py (traz o código do parlamentar, "p",
    em cada mandato). Não usar cadeiras-municipais.json: ele não tem o código, e casar evento com vereador pelo nome
    é exatamente o risco de atribuição que este script existe para evitar.
  - <dados>/vereadores.json, <dados>/municipal.json (datas das sessões usadas na regra de presença),
    <dados>/votos/votos-municipais-<UF>.json (último voto e parlamentares fora da lista),
    <dados>/federal.json e <dados>/estadual.json (só para contar homônimos fora das câmaras municipais).

Saída: arquivo NOVO (não reescreve nenhum arquivo existente).
  camaras_com_mandatos: câmaras cujo cadastro de mandatos foi lido (para a ficha dizer "sem fim nem afastamento").
  situacoes: { "<ibge>-<id>": {...} } só para quem não tem mandato vigente no SAPL na data da coleta:
    t      "saiu" | "afastado" | "sem_mandato" (nenhum mandato vigente e nenhum registro de saída: cadastro incompleto)
    d      data do fim do mandato (saiu); null em afastado: o SAPL guarda o tipo de afastamento no mandato, sem data
    causa  motivo como a câmara publicou (tipo de fim ou de afastamento), ou null
    u      página oficial do mandato no SAPL (https)
    ult    última presença em sessão no momento da geração (a página compara com o valor atual de vereadores)
    uv     data do último voto nominal registrado, ou null
    classe "fim" (fim ≥ última presença e ≥ último voto), "fim_conflito" (há presença ou voto depois do fim),
           "afastado_sem_data_ausente_depois" (sem presença nas sessões usadas depois da última presença),
           "afastado_sem_data_presente_na_ultima", "sem_mandato_no_cadastro"
    sessoes_depois  sessões usadas pela regra de presença (municipal.json, vl.ses) posteriores à última presença
  homonimos: grupos de parlamentares da mesma casa com o mesmo nome de exibição (nome normalizado como a função
    norm() do portal: sem acento, minúsculas, só letras e dígitos). Rótulo de cada um: o partido, se for único no
    grupo; senão partido e código; sem partido, o código.
    Nas câmaras municipais, cada grupo de dois ganha "relacao" (em 12/11/2026, 11 de 12 grupos eram o
    mesmo vereador com dois códigos no SAPL, e a ficha dizia "outro vereador" e mostrava só parte dos votos):
      pessoas_distintas  os dois votaram na mesma votação ao menos uma vez (duas pessoas votando ao mesmo tempo);
      mesma_pessoa       as três provas juntas: (1) mesmo nome normalizado; (2) o mesmo mandato oficial no cadastro
                         de mandatos da câmara (os dois códigos com mandatos de titular, com início e fim iguais,
                         sem afastamento); (3) nenhuma votação em comum e os períodos de voto separados (um para de
                         votar antes de o outro começar). E só quando um dos dois tem ficha: os votos do outro código
                         são somados na ficha, com a nota que diz os dois códigos;
      indefinido         o resto: a página diz "a câmara tem dois cadastros com este nome", sem afirmar que são a
                         mesma pessoa nem que são duas. Juntar errado atribui voto a outra pessoa; na dúvida, não junta.
    prova: votações em comum, primeiro e último voto de cada código e se o mandato é igual.
  mesma_pessoa: {"<ibge>-<código sem ficha>": {"para": "<ibge>-<código com ficha>", "codigos": [sem ficha, com ficha]}}

  teto_cadeiras: câmaras que listam mais vereadores do que as cadeiras eleitas (em 12/11/2026, 43
    câmaras; Fortaleza 49 para 43, Bayeux 21 para 17, Porto Velho 25 para 23). Teto = número de eleitos para vereador
    no TSE (dados/eleitos/eleitos-2024-<UF>.json, consulta_cand_2024). Para cada uma: cadeiras, listados, excedente,
    regra da lista e última presença, e os listados que o cadastro de mandatos explica, com o motivo:
      fim_de_mandato        fim registrado (classe fim ou fim_conflito acima)
      afastamento           afastamento registrado (sem data; ver abaixo)
      sem_mandato           nenhum mandato vigente no cadastro
      suplente              mandato vigente de suplente (titular = falso), com início
      mandato_temporario    mandato vigente que começa depois do início ou acaba antes do fim da legislatura
    situacao: "explicado" (motivos ≥ excedente), "parcial", "a_camara_nao_registra_fim" (cadastro lido, nenhum motivo)
    ou "sem_cadastro_de_mandatos" (o Legis não leu mandatos desta câmara). Fora de "explicado", o Legis não pode dizer
    que os listados estão em exercício: a frase de cada câmara diz isso. Ninguém é tirado da lista nem dado como saído
    por causa do teto; o teto só impede a página de chamar todos de "em exercício".

Regra da situação, por parlamentar (código do SAPL), na legislatura vigente na data da coleta dos mandatos:
  1. se algum mandato está vigente na data da coleta (início ≤ data ≤ fim, sem afastamento) → nada (em exercício);
  2. senão, olha o mandato mais recente: fim ≤ data da coleta e antes do fim da legislatura → "saiu" na data do fim;
     afastamento do tipo "A" (afastamento, não fim) → "afastado", sem data;
  3. qualquer outro caso (nenhum mandato no cadastro, por exemplo) vira "sem_mandato" (cadastro incompleto, não
     saída), e a ficha diz isso sem tirar o "presente nas sessões mais recentes".
Por que afastamento não tem data nem vira "afastado" na ficha: o SAPL guarda só o tipo de afastamento no mandato, e
o campo pode continuar preenchido depois que o período acaba.

Datas do afastamento escritas na observação do mandato (texto livre da câmara: data de início em dd/mm/aaaa ou por
extenso, e às vezes um prazo em dias). A mesma regra das assembleias (legis/sapl_indices.py: eventos_afastamento e
intervalos_fora, importadas, não copiadas): da observação saem só as datas e o tipo do evento (saída ou entrada),
nunca o texto nem o motivo. Acréscimos daqui, antes de chamar a regra: data por extenso ("<dia> de <mês> de <ano>") vira
dd/mm/aaaa, e o prazo em dias ("por N dias", "pelo período de N dias") vira o retorno em início + prazo, só quando
a observação tem uma saída só e nenhuma entrada (sem ambiguidade). A observação vem do cache da coleta de mandatos
(pasta cache/ ao lado de mandatos-municipais.json, ou --cache-mandatos); sem cache, nada muda.
  periodos      [[início, fim]] fora de exercício pela observação (fim "9999-12-31" = sem retorno escrito)
  prazo_dias    o prazo lido, quando houve
  classe        com período: "afastado_datado_vigente" (a data da coleta está no período, sem presença dentro dele),
                "afastado_datado_encerrado" (o período terminou antes da coleta), "afastado_datado_conflito" (há
                presença em sessão dentro do período: os dois registros são da câmara e não batem)
Cargo em outro nível (quem tem mandato de vereador e está em exercício na Câmara dos Deputados: a ficha de
vereador tem de dizer). outro_cargo: {"<ibge>-<id>": {...}} só com prova forte;
na dúvida, não liga (ligar errado põe o cargo de uma pessoa na ficha de outra). As três condições juntas:
  (1) nome igual (norm), um só vereador com esse nome na câmara e um só deputado federal com esse nome no portal;
  (2) registro oficial da Câmara dos Deputados (perfil/camara.json, carreira.mandatos_externos, do histórico oficial)
      de mandato de Vereador(a) na mesma cidade e UF da câmara;
  (3) nenhuma presença na câmara municipal depois do início do exercício atual na Câmara (as duas casas não se sobrepõem).
  Nome igual sozinho não basta: a maior parte dos pares vereador-deputado com o mesmo nome não tem (2).
Campos: casa, id, sexo (dados/sexo.json, campo oficial; sem ele, null), desde/ate (exercício pelo histórico oficial),
em_exercicio, saiu_camara (data de fim ou de início de afastamento no mandato municipal, quando há), prova.
Sessões sem presença lançada para ninguém da câmara (depois da última presença de todos) não contam como sessão sem
presença dele (caso visto numa câmara em novembro de 2026).
"""
import argparse, collections, datetime as dt, hashlib, json, re, sys, unicodedata
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))
from legis.sapl_indices import eventos_afastamento, intervalos_fora  # noqa: E402  (a regra das assembleias)

URL_OK = re.compile(r"^https://[A-Za-z0-9.-]+/")


def norm(s):
    """Igual a norm() do portal: NFD, sem marcas combinantes, minúsculas, não alfanumérico vira espaço."""
    t = unicodedata.normalize("NFD", str(s or ""))
    t = re.sub("[̀-ͯ]", "", t).lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


# Tipo de afastamento que é dado de saúde ou de família da pessoa: nenhum dado de saúde ou de família de pessoa nomeada
# é publicado no portal (docs/privacidade.md). O tipo não sai; a ficha diz que foi omitido e o link do mandato continua.
from legis.causa_pessoal import RE_CAUSA_PESSOAL  # noqa: E402  (a mesma regra do Senado e do pacote de dados)


def _sem_pessoal(s):
    if s and s.get("causa") and RE_CAUSA_PESSOAL.search(s["causa"]):
        s["causa"], s["causa_omitida"] = None, True
    return s


def situacao(mandatos, hoje, fim_leg):
    """mandatos: os do mesmo parlamentar na legislatura (formato de mandatos_sapl.py). Devolve dict ou None.
    Tipo de afastamento ou de fim que é dado de saúde ou de família sai como causa None e causa_omitida True."""
    return _sem_pessoal(_situacao(mandatos, hoje, fim_leg))


def _situacao(mandatos, hoje, fim_leg):
    if not mandatos:
        return None
    if any((m.get("inicio") or "") <= hoje <= (m.get("fim") or "9999") and not m.get("afastamento") for m in mandatos):
        return None
    m = max(mandatos, key=lambda m: (m.get("inicio") or "", m.get("fim") or ""))
    u = m.get("u") if URL_OK.match(m.get("u") or "") else None
    if m.get("fim") and m["fim"] <= hoje and m["fim"] < (fim_leg or "9999"):
        return {"t": "saiu", "d": m["fim"], "causa": m.get("causa_fim") or m.get("afastamento"), "u": u}
    if m.get("afastamento") and m.get("afastamento_tipo") == "A":
        return {"t": "afastado", "d": None, "causa": m["afastamento"], "u": u}
    return None


MESES = {m: i for i, m in enumerate(("janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto",
                                     "setembro", "outubro", "novembro", "dezembro"), 1)}
RE_DATA_EXTENSO = re.compile(r"\b(\d{1,2})\s*[ºo°]?\s+de\s+(janeiro|fevereiro|mar[cç]o|abril|maio|junho|julho|agosto|"
                             r"setembro|outubro|novembro|dezembro)\s+de\s+(\d{4})\b", re.I)
RE_PRAZO = re.compile(r"(?:\bpor|\bprazo\s+de|\bper[ií]odo\s+de|\bdurante)\s+(\d{1,4})\s*(?:\([^)]{0,40}\))?\s*dias\b", re.I)


def _extenso_para_numeros(texto):
    def f(m):
        mes = MESES[unicodedata.normalize("NFD", m.group(2).lower()).encode("ascii", "ignore").decode()]
        return f"{int(m.group(1)):02d}/{mes:02d}/{m.group(3)}"
    return RE_DATA_EXTENSO.sub(f, texto or "")


def periodos_afastamento(obs):
    """Períodos fora de exercício pela observação do mandato: {"periodos": [[ini, fim]], "prazo_dias": n|None} ou None.
    Só datas e tipo de evento saem daqui (eventos_afastamento de legis/sapl_indices.py); o texto e o motivo não."""
    if not (obs or "").strip():
        return None
    t = _extenso_para_numeros(obs)
    ev = eventos_afastamento(t)["obs_eventos"]
    prazo = None
    saidas = [e for e in ev if e[1] == "saida"]
    if len(saidas) == 1 and not any(e[1] in ("entrada", "renuncia") for e in ev):
        ps = {int(x) for x in RE_PRAZO.findall(t)}
        if len(ps) == 1:
            prazo = ps.pop()
            if 0 < prazo <= 730:
                ret = (dt.date.fromisoformat(saidas[0][0]) + dt.timedelta(days=prazo)).isoformat()
                ev = ev + [[ret, "entrada"]]
            else:
                prazo = None
    per, _ = intervalos_fora(ev)
    # "0000-01-01" (estado antes do primeiro evento) e data lida errada (ano de dois dígitos fora de época) não saem
    per = [list(x) for x in per if "2000-01-01" <= x[0] <= x[1]]
    return {"periodos": per, "prazo_dias": prazo} if per else None


def observacoes_do_cache(pasta, host):
    """{id do mandato: observação} das respostas de /api/parlamentares/mandato/ guardadas pela coleta de mandatos.
    O texto fica só na memória: quem chama guarda as datas (periodos_afastamento)."""
    out = {}
    d = Path(pasta) / host if pasta else None
    if not d or not d.is_dir():
        return out
    for f in d.glob("*.json"):
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if "/api/parlamentares/mandato/" not in str(c.get("url")) or not isinstance(c.get("body"), (dict, list)):
            continue
        b = c["body"]
        rows = b.get("results") if isinstance(b, dict) and "results" in b else (b if isinstance(b, list) else [b])
        for m in rows or []:
            if isinstance(m, dict) and isinstance(m.get("id"), int) and m.get("observacao"):
                out[m["id"]] = m["observacao"]
    return out


def id_mandato(u):
    m = re.search(r"/parlamentar/mandato/(\d+)/?$", u or "")
    return int(m.group(1)) if m else None


def classe(s, ult, uv, sessoes_depois):
    if s["t"] == "afastado" and s.get("periodos"):
        ini, fim = max(s["periodos"])   # o período mais recente
        if ult and ini <= ult <= fim:
            return "afastado_datado_conflito"
        return "afastado_datado_vigente" if fim >= (s.get("ref") or "") else "afastado_datado_encerrado"
    if s["t"] == "afastado":
        return "afastado_sem_data_ausente_depois" if sessoes_depois else "afastado_sem_data_presente_na_ultima"
    depois = max(ult or "", uv or "")
    return "fim" if s["d"] >= depois else "fim_conflito"


def rotulos(grupo):
    """grupo: lista de (id, partido ou None). Devolve {id: rótulo}."""
    cont = collections.Counter(p for _, p in grupo if p)
    out = {}
    for i, p in grupo:
        out[i] = p if p and cont[p] == 1 else (f"{p}, código {i}" if p else f"código {i}")
    return out


def pares(n):
    return n * (n - 1) // 2


def _chave_mandatos(ms):
    """Mandatos de um código como conjunto comparável; None se não há mandato de titular vigente e sem afastamento."""
    if not ms or any(m.get("afastamento") for m in ms) or not all(m.get("titular") is True for m in ms):
        return None
    return sorted({(m.get("inicio") or "", m.get("fim") or "") for m in ms})


def relacao_homonimos(g, mandatos_da_casa, votos_por_codigo):
    """g: grupo de grupos_homonimos (casa municipal). mandatos_da_casa: lista de mandatos (formato de mandatos_sapl.py)
    ou None; votos_por_codigo: {id: {votacao_id: data}}. Devolve (relacao, prova). Ver o docstring do módulo."""
    ids = [x["id"] for x in g["membros"]]
    vs = {i: votos_por_codigo.get(i) or {} for i in ids}
    comum = set.intersection(*(set(v) for v in vs.values())) if ids else set()
    prova = {"votacoes_em_comum": len(comum),
             "votos": {str(i): ({"n": len(v), "de": min(v.values()), "ate": max(v.values())} if v else {"n": 0}) for i, v in vs.items()}}
    if comum:
        return "pessoas_distintas", prova
    if len(ids) != 2 or mandatos_da_casa is None:
        prova["mandato_igual"] = None
        return "indefinido", prova
    ch = [_chave_mandatos([m for m in mandatos_da_casa if m.get("p") == i]) for i in ids]
    prova["mandato_igual"] = bool(ch[0] and ch[0] == ch[1])
    if prova["mandato_igual"]:
        prova["mandato"] = [list(x) for x in ch[0]]   # [[início, fim]] do mandato de titular comum aos dois códigos
    a, b = (vs[i] for i in ids)
    separados = bool(a) and bool(b) and (max(a.values()) < min(b.values()) or max(b.values()) < min(a.values()))
    prova["periodos_separados"] = separados
    com_ficha = [x for x in g["membros"] if x["ficha"]]
    if prova["mandato_igual"] and separados and len(com_ficha) == 1:
        return "mesma_pessoa", prova
    return "indefinido", prova


def grupos_homonimos(membros):
    """membros: lista de dicts com casa, id, n, p (opcional), ficha (bool). Agrupa por (casa, norm(n))."""
    g = collections.defaultdict(list)
    for x in membros:
        g[(x["casa"], norm(x["n"]))].append(x)
    out = []
    for (casa, nn), xs in sorted(g.items()):
        if len(xs) < 2 or not nn:
            continue
        r = rotulos([(x["id"], x.get("p")) for x in xs])
        out.append({"casa": casa, "nome": xs[0]["n"], "membros": [{"id": x["id"], "n": x["n"], "p": x.get("p"), "ficha": x["ficha"], "rotulo": r[x["id"]]} for x in xs]})
    return out


MOTIVO_TXT = {"fim_de_mandato": ("fim de mandato", "fins de mandato"),
              "afastamento": ("afastamento", "afastamentos"),
              "sem_mandato": ("vereador sem mandato vigente no cadastro", "vereadores sem mandato vigente no cadastro"),
              "suplente": ("suplente com mandato vigente", "suplentes com mandato vigente"),
              "mandato_temporario": ("mandato temporário vigente", "mandatos temporários vigentes")}


def cadeiras_tse(eleitos_uf):
    """eleitos_uf: arquivos eleitos-2024-<UF>.json. Devolve {ibge: {n, eleicao}} (n = eleitos para vereador)."""
    out = {}
    for j in eleitos_uf:
        for ib, m in (j.get("municipios") or {}).items():
            v = m.get("vereadores") or {}
            if v.get("eleitos"):
                out[str(ib)] = {"n": len(v["eleitos"]), "eleicao": v.get("eleicao")}
    return out


def _data_br(d):
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}" if d and len(d) >= 10 else (d or "data não informada")


def _motivo(v, ms, leg, s, hoje):
    """Por que um listado pode não ocupar uma das cadeiras eleitas: dict ou None (nada no cadastro)."""
    if s:
        if s["t"] == "saiu":
            return {"motivo": "fim_de_mandato", "d": s["d"], "causa": s.get("causa"), "u": s.get("u"), "conflito": s.get("classe") == "fim_conflito"}
        if s["t"] == "afastado":
            return {"motivo": "afastamento", "causa": s.get("causa"), "u": s.get("u"),
                    "presente_na_ultima": s.get("classe") in ("afastado_sem_data_presente_na_ultima", "afastado_datado_conflito"),
                    **({"periodos": s["periodos"]} if s.get("periodos") else {})}
        if s["t"] == "sem_mandato":
            return {"motivo": "sem_mandato"}
    li, lf = (leg or {}).get("inicio") or "", (leg or {}).get("fim") or "9999"
    vig = [m for m in ms if (m.get("inicio") or "") <= hoje <= (m.get("fim") or "9999") and not m.get("afastamento")]
    for m in sorted(vig, key=lambda m: m.get("inicio") or "", reverse=True)[:1]:   # só o mandato vigente mais recente
        u = m.get("u") if URL_OK.match(m.get("u") or "") else None
        if m.get("titular") is False:
            return {"motivo": "suplente", "inicio": m.get("inicio"), "fim": m.get("fim"), "u": u}
        if (m.get("inicio") or "") > li or (m.get("fim") or "9999") < lf:
            return {"motivo": "mandato_temporario", "inicio": m.get("inicio"), "fim": m.get("fim"), "u": u}
    return None


def teto_cadeiras(V, cam, sit, cad, hoje):
    """Câmaras com mais listados do que cadeiras eleitas (TSE). Ver o docstring do módulo."""
    por_c = collections.defaultdict(list)
    for v in V["vereadores"]:
        por_c[str(v["c"])].append(v)
    out, cont = {}, collections.Counter()
    cont["camaras_com_lista"] = len(por_c)
    cont["camaras_sem_cadeiras_no_tse"] = sum(1 for c in por_c if c not in cad)
    for c, vs in sorted(por_c.items()):
        if c not in cad or len(vs) <= cad[c]["n"]:
            continue
        n, k = len(vs), cad[c]["n"]
        r = cam.get(c)
        exp = []
        for v in sorted(vs, key=lambda v: (v.get("ult") or "", str(v["id"]))):
            ms = [m for m in (r or {}).get("mandatos") or [] if m.get("p") == int(v["id"])]
            mo = _motivo(v, ms, (r or {}).get("legislatura"), sit.get(f"{c}-{v['id']}"), hoje) if r else None
            if mo:
                exp.append({"id": v["id"], "n": v["n"], "ult": v.get("ult"), **mo})
        e = n - k
        situ = ("sem_cadastro_de_mandatos" if not r else "explicado" if len(exp) >= e
                else "parcial" if exp else "a_camara_nao_registra_fim")
        ult = max((v.get("ult") or "" for v in vs), default="") or None
        regra = dict(collections.Counter(v.get("r") or "?" for v in vs))
        base = f"{n} vereadores listados para {k} cadeiras eleitas (TSE, eleição de {(cad[c].get('eleicao') or '2024')[:4]})."
        if situ == "explicado":
            mot = collections.Counter(x["motivo"] for x in exp)
            frase = base + (" A lista é de quem teve presença em sessão, e inclui quem passou pela cadeira no período: o cadastro "
                            "de mandatos da câmara registra ") + "; ".join(f"{q} {MOTIVO_TXT[m][q > 1]}" for m, q in mot.most_common()) + "."
        elif situ == "sem_cadastro_de_mandatos":
            frase = base + (f" O Legis não leu o cadastro de mandatos desta câmara e não sabe quem saiu; a lista é de quem tem "
                            f"presença registrada em sessão (a mais recente em {_data_br(ult)}). Por isso não diz que os {n} estão em exercício.")
        else:
            falta = e - len(exp)
            frase = base + (f" O cadastro de mandatos explica {len(exp)} de {e}; para {falta} a câmara não registra fim de mandato, "
                            f"afastamento nem suplência (pode ser suplência sem registro ou mudança de cadeiras depois da eleição; "
                            f"o Legis não sabe qual). Por isso não diz que os {n} estão em exercício.")
        out[c] = {"cadeiras": k, "fonte_cadeiras": "TSE consulta_cand_2024 (dados/eleitos), eleitos para vereador", "listados": n,
                  "excedente": e, "regra_da_lista": regra, "ultima_presenca": ult, "cadastro_de_mandatos": bool(r),
                  "situacao": situ, "explicados": exp, "sem_explicacao": max(0, e - len(exp)), "frase": frase}
        cont[situ] += 1
        cont["vereadores_acima_das_cadeiras"] += e
        cont["vereadores_acima_sem_explicacao"] += max(0, e - len(exp))
    cont["camaras_acima_das_cadeiras"] = len(out)
    return {"fonte": "TSE consulta_cand_2024, número de eleitos para vereador (dados/eleitos/eleitos-2024-<UF>.json)",
            "regra": "teto = eleitos para vereador; explicados = listados com fim de mandato, afastamento, suplência, mandato "
                     "temporário ou sem mandato no cadastro de mandatos do SAPL (pelo código do parlamentar)",
            "contagens": dict(sorted(cont.items())), "camaras": out}


def _exercicio_camara(car):
    """(início, fim) do exercício mais recente pelo histórico (carreira.entradas / saidas); fim None = em exercício."""
    ent = sorted(d for d, _ in car.get("entradas") or [])
    sai = sorted(d for d, _ in car.get("saidas") or [])
    if not ent:
        return None, None
    ini = ent[-1]
    fim = next((d for d in sai if d >= ini), None)
    return ini, fim


def outro_cargo(V, mun, fed, perfil_camara, sexo=None, sit=None, fora_camara=None):
    """Ver o docstring do módulo (cargo em outro nível). Devolve ({chave do vereador: ligação}, contagens)."""
    cont = collections.Counter()
    if not fed or not perfil_camara:
        return {}, cont
    pessoas = perfil_camara.get("pessoas") or {}
    deps = collections.defaultdict(list)
    for d in fed.get("deputados", []):
        deps[norm(d["n"])].append(d)
    munn = {str(m["ibge"]): m for m in mun.get("municipios", [])}
    por_nome = collections.Counter((str(v["c"]), norm(v["n"])) for v in V["vereadores"])
    out = {}
    for v in V["vereadores"]:
        c, nn = str(v["c"]), norm(v["n"])
        ds = deps.get(nn) or []
        if not ds:
            continue
        cont["mesmo_nome"] += 1
        m = munn.get(c) or {}
        if len(ds) != 1 or por_nome[(c, nn)] != 1:
            cont["nome_repetido"] += 1
            continue
        d = ds[0]
        car = (pessoas.get(str(d["id"])) or {}).get("carreira") or {}
        ext = [e[:5] for e in car.get("mandatos_externos") or [] if str(e[0]).startswith("Vereador")
               and e[1] == m.get("uf") and norm(e[2]) == norm(m.get("m"))]
        if not ext:
            continue
        ini, fim = _exercicio_camara(car)
        if not ini:
            cont["sem_exercicio_na_camara"] += 1
            continue
        em_ex = fim is None and str(d["id"]) not in (fora_camara or {})
        if em_ex and (v.get("ult") or "") >= ini:
            cont["sobreposicao_nao_ligado"] += 1   # presença na câmara municipal depois de entrar na Câmara: não liga
            continue
        s = (sit or {}).get(f"{c}-{v['id']}") or {}
        saiu = s.get("d") if s.get("t") == "saiu" else (max(s["periodos"])[0] if s.get("periodos") else None)
        out[f"{c}-{v['id']}"] = {"casa": "camara", "id": str(d["id"]), "sexo": (sexo or {}).get(str(d["id"])),
                                 "desde": ini, "ate": fim, "em_exercicio": em_ex, "saiu_camara": saiu,
                                 "fonte": f"https://dadosabertos.camara.leg.br/api/v2/deputados/{d['id']}/historico",
                                 "prova": {"nome_igual": True, "mandato_externo": ext,
                                           "ultima_presenca_na_camara_municipal": v.get("ult")}}
        cont["ligados"] += 1
    return out, cont


def gerar(M, V, mun, votos_uf, fed=None, est=None, cad=None, cache_mandatos=None, perfil_camara=None, sexo=None,
          situacao_camara=None):
    hoje = M["gerado_em"]
    cam = {str(r["ibge"]): r for r in M["camaras"] if r.get("status") == "ok"}
    sess = {str(m["ibge"]): (m.get("vl") or {}).get("ses") or [] for m in mun.get("municipios", [])}
    ult_voto, fora = {}, {}
    for j in votos_uf:
        for v in j.get("votacoes", []):
            for pid, _ in v.get("votos", []):
                k = f"{v['c']}-{pid}"
                if v.get("data") and (ult_voto.get(k) or "") < v["data"]:
                    ult_voto[k] = v["data"]
        for x in j.get("parlamentares_fora_da_lista", []):
            fora[f"{x['c']}-{x['id']}"] = x
    sit, cont = {}, collections.Counter()
    # última presença de qualquer vereador da câmara: sessão depois dela não tem presença lançada para ninguém
    ult_camara = collections.defaultdict(str)
    for v in V["vereadores"]:
        ult_camara[str(v["c"])] = max(ult_camara[str(v["c"])], v.get("ult") or "")
    obs_cache = {}
    for v in V["vereadores"]:
        c = str(v["c"]); k = f"{c}-{v['id']}"
        r = cam.get(c)
        if not r:
            continue
        ms = [m for m in r.get("mandatos") or [] if m.get("p") == int(v["id"])]
        s = situacao(ms, hoje, (r.get("legislatura") or {}).get("fim"))
        if s is None:
            if not any((m.get("inicio") or "") <= hoje <= (m.get("fim") or "9999") and not m.get("afastamento") for m in ms):
                # nenhum mandato vigente e nenhum registro de saída: cadastro incompleto, mostrado como tal (não como saída)
                sit[k] = {"t": "sem_mandato", "d": None, "causa": None, "u": None, "ult": v.get("ult"), "uv": ult_voto.get(k),
                          "classe": "sem_mandato_no_cadastro", "sessoes_depois": []}
                cont["sem_mandato_no_cadastro"] += 1
            continue
        s["ult"], s["uv"] = v.get("ult"), ult_voto.get(k)
        # depois da última presença, as sessões usadas pela regra de presença em que ele não aparece; sem as sessões
        # em que a câmara não lançou presença de ninguém
        s["sessoes_depois"] = sorted({d for d in sess.get(c, []) if s["ult"] and s["ult"] < d <= ult_camara[c]}, reverse=True)
        if s["t"] == "afastado" and cache_mandatos and r.get("host"):
            if r["host"] not in obs_cache:
                obs_cache[r["host"]] = observacoes_do_cache(cache_mandatos, r["host"])
            pa = periodos_afastamento(obs_cache[r["host"]].get(id_mandato(s.get("u"))))
            if pa:
                s.update(pa)
                s["ref"] = hoje
                cont["afastamento_com_data_na_observacao"] += 1
        s["classe"] = classe(s, s["ult"], s["uv"], s["sessoes_depois"])
        sit[k] = s
        cont[s["classe"]] += 1
    cont["vereadores_com_saida_ou_afastamento"] = sum(1 for s in sit.values() if s["t"] in ("saiu", "afastado"))
    # o que muda na ficha: deixa de dizer "presente nas sessões mais recentes" (fim, conflito, afastado sem presença depois)
    cont["deixam_de_aparecer_em_exercicio"] = sum(1 for s in sit.values() if s["classe"] in ("fim", "fim_conflito", "afastado_sem_data_ausente_depois", "afastado_datado_vigente"))

    membros = []
    listados = set()
    for v in V["vereadores"]:
        k = f"{v['c']}-{v['id']}"; listados.add(k)
        membros.append({"casa": f"camara-municipal:{v['c']}", "id": int(v["id"]), "n": v["n"], "p": v.get("p"), "ficha": True})
    for k, x in fora.items():
        if k not in listados:
            membros.append({"casa": f"camara-municipal:{x['c']}", "id": int(x["id"]), "n": x["n"], "p": None, "ficha": False})
    if fed:
        for d in fed.get("deputados", []):
            membros.append({"casa": "camara-dos-deputados", "id": int(d["id"]), "n": d["n"], "p": d.get("p"), "ficha": True})
        for s in fed.get("senadores", []):
            membros.append({"casa": "senado", "id": int(s["id"]), "n": s["n"], "p": s.get("p"), "ficha": True})
    if est:
        for i, d in enumerate(est.get("deputados", [])):
            membros.append({"casa": f"assembleia:{d['uf']}", "id": i, "n": d["n"], "p": d.get("p"), "ficha": True})
    hom = grupos_homonimos(membros)
    # relação entre os membros de cada grupo municipal (pelo código, pelos votos e pelo cadastro de mandatos)
    votos_cod = collections.defaultdict(dict)   # (c, id) -> {votacao: data}
    for j in votos_uf:
        for v in j.get("votacoes", []):
            for pid, _ in v.get("votos", []):
                if isinstance(pid, int) and v.get("data"):
                    votos_cod[(str(v["c"]), pid)][v["id"]] = v["data"]
    mesma = {}
    rel_cont = collections.Counter()
    for g in hom:
        if not g["casa"].startswith("camara-municipal:"):
            continue
        c = g["casa"].split(":", 1)[1]
        r = cam.get(c)
        rel, prova = relacao_homonimos(g, (r or {}).get("mandatos") if r else None,
                                       {x["id"]: votos_cod.get((c, x["id"])) for x in g["membros"]})
        g["relacao"], g["prova"] = rel, prova
        rel_cont[rel] += 1
        if rel == "mesma_pessoa":
            fic = next(x for x in g["membros"] if x["ficha"])
            out = next(x for x in g["membros"] if not x["ficha"])
            mesma[f"{c}-{out['id']}"] = {"para": f"{c}-{fic['id']}", "codigos": [out["id"], fic["id"]]}
    por_tipo = collections.Counter()
    for g in hom:
        tipo = g["casa"].split(":")[0]
        if tipo == "camara-municipal":
            nf = sum(1 for x in g["membros"] if x["ficha"])
            tipo += ":ambos_com_ficha" if nf == len(g["membros"]) else ":com_fora_da_lista"
        por_tipo[tipo] += pares(len(g["membros"]))
    cont_h = {"grupos": len(hom), "pares": sum(pares(len(g["membros"])) for g in hom), "pares_por_tipo": dict(sorted(por_tipo.items())),
              "municipais_por_relacao": dict(sorted(rel_cont.items()))}
    oc, oc_cont = outro_cargo(V, mun, fed, perfil_camara, (sexo or {}).get("camara"), sit,
                              (situacao_camara or {}).get("deputados"))
    return {"gerado_em": hoje, "mandatos_coletados_em": M["gerado_em"],
            "outro_cargo": dict(sorted(oc.items())), "outro_cargo_contagens": dict(sorted(oc_cont.items())),
            "fonte": "SAPL de cada câmara: /api/parlamentares/mandato (via coleta/cadastros/mandatos_sapl.py), casado pelo código do parlamentar",
            "regra": "situação só para quem não tem mandato vigente na data da coleta e tem fim de mandato ou afastamento registrado; "
                     "fim = data do fim do mandato; afastamento: o SAPL não guarda a data no campo do mandato; quando a "
                     "observação do mandato escreve datas (ou início e prazo em dias), o período sai em periodos, só com "
                     "as datas (a regra das assembleias, legis/sapl_indices.py); ref = data da coleta dos mandatos",
            "contagens": dict(sorted(cont.items())), "homonimos_contagens": cont_h,
            "camaras_com_mandatos": sorted(cam),
            "situacoes": dict(sorted(sit.items())), "homonimos": hom, "mesma_pessoa": dict(sorted(mesma.items())),
            **({"teto_cadeiras": teto_cadeiras(V, cam, sit, cad, hoje)} if cad is not None else {})}


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--mandatos", required=True)
    a.add_argument("--dados", required=True)
    a.add_argument("--saida", required=True)
    a.add_argument("--eleitos", help="pasta com eleitos-2024-<UF>.json (padrão: <dados>/eleitos)")
    a.add_argument("--cache-mandatos", help="cache da coleta de mandatos, para as datas da observação (padrão: cache/ ao "
                                            "lado do arquivo de --mandatos, se existir)")
    o = a.parse_args(argv)
    D = Path(o.dados)
    saida = Path(o.saida)
    nao_sobrescrever = {"vereadores.json", "cadeiras-municipais.json", "municipal.json", "federal.json", "estadual.json"}
    if saida.name in nao_sobrescrever:
        sys.exit(f"recusado: {saida.name} é arquivo existente do portal; a saída deve ser um arquivo novo")
    ld = lambda p: json.load(open(p, encoding="utf-8"))
    votos = [ld(p) for p in sorted((D / "votos").glob("votos-municipais-*.json"))]
    pe = Path(o.eleitos) if o.eleitos else D / "eleitos"
    eleitos = [ld(p) for p in sorted(pe.glob("eleitos-2024-*.json"))]
    out = gerar(ld(o.mandatos), ld(D / "vereadores.json"), ld(D / "municipal.json"), votos,
                ld(D / "federal.json") if (D / "federal.json").exists() else None,
                ld(D / "estadual.json") if (D / "estadual.json").exists() else None,
                cadeiras_tse(eleitos) if eleitos else None,
                perfil_camara=ld(D / "perfil/camara.json") if (D / "perfil/camara.json").exists() else None,
                sexo=ld(D / "sexo.json") if (D / "sexo.json").exists() else None,
                situacao_camara=ld(D / "situacao-camara.json") if (D / "situacao-camara.json").exists() else None,
                cache_mandatos=o.cache_mandatos or (Path(o.mandatos).parent / "cache"
                                                    if (Path(o.mandatos).parent / "cache").is_dir() else None))
    saida.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"contagens": out["contagens"], "homonimos": out["homonimos_contagens"],
                      "teto_cadeiras": (out.get("teto_cadeiras") or {}).get("contagens", "sem eleitos do TSE: teto não aplicado")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
