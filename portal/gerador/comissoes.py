#!/usr/bin/env python3
"""Comissões da Câmara e do Senado com os membros atuais: dados/comissoes.json do portal.

Uso:
  comissoes.py --saida <comissoes.json> [--hoje AAAA-MM-DD] [--cache <pasta>] [--coletar] [--sem-api]

Até 12/11/2026 este arquivo era gerado por um script fora do repositório, o que impedia saber como o arquivo publicado
foi feito. A versão daqui traz uma correção:

Câmara. O montador antigo lia só o arquivo orgaosDeputados-L57. O arquivo não traz alguns registros que a API
/deputados/{id}/orgaos traz; quem só estava na API sumia da comissão, mas aparecia na própria ficha. Agora os membros
são a UNIÃO do arquivo com a API, pela mesma função que os índices usam (carregar_membros de
coleta/indices/camara_extra.py: chave deputado, órgão, cargo e início; o mesmo registro nas duas fontes conta uma vez).
  Membro atual: registro com início ≤ data de referência e fim vazio ou depois dela. Com mais de um registro
  Titular/Suplente atual para a mesma pessoa no mesmo órgão, vale o de início mais recente (empate: Titular). Os outros
  cargos (Presidente, Vice-Presidente, Relator...) vão em "cargo"; só cargo sem Titular/Suplente atual sai com
  titular_ou_suplente nulo e um aviso (não se deduz nada).
  Comissões: as permanentes sem data de fim e as especiais, externas e CPIs sem data de fim e com membro atual; a
  TESTECOM (comissão fictícia de teste da própria Câmara) fica de fora.
  Nome: o do arquivo (nomeDeputado); para quem só aparece na API, o nome parlamentar de /deputados/{id} (cache sem
  dado pessoal de camara_extra.py).
Senado. /composicao/lista/{permanente,temporaria,cpi}.json e os nomes de /senador/lista/atual.json, como antes. Só
  código, nome, partido, UF, tipo de vaga, cargo e bloco são lidos; o cache guarda o arquivo sem e-mail, telefone,
  endereço e nascimento.

Rede (só com --coletar): um pedido por vez, User-Agent do projeto (legis/rede.py), TLS verificado, ritmo
de camara_extra.pedir (0,55 s na API da Câmara) e 2 s no Senado. Cache em disco: sem --coletar, nada é baixado, e o que
falta no cache vira aviso. --sem-api monta só com o arquivo (a versão antiga, para comparar).
"""
from __future__ import annotations

import argparse, collections, datetime as dt, http.client, importlib.util, json, os, re, sys, time, unicodedata
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("camara_extra", RAIZ / "coleta/indices/camara_extra.py")
CE = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(CE)

CAM_ORG = "https://dadosabertos.camara.leg.br/arquivos/orgaos/json/orgaos.json"
CAM_MEM = "https://dadosabertos.camara.leg.br/arquivos/orgaosDeputados/json/orgaosDeputados-L57.json"
CAM_API = "https://dadosabertos.camara.leg.br/api/v2/deputados/{id}/orgaos"
SF = "https://legis.senado.leg.br/dadosabertos/composicao/lista/{}.json"
SF_ATUAL = "https://legis.senado.leg.br/dadosabertos/senador/lista/atual.json"
TEMP = {"Comissão Especial", "Comissão Externa", "Comissão Parlamentar de Inquérito"}
TIPOS_SF = (("permanente", "ComissoesPermanentes"), ("temporaria", "ComissoesTemporarias"), ("cpi", "ComissoesInquerito"))
CONTATO = re.compile(r"mail|telefone|fone|fax|nascimento|endereco|endereço|cpf", re.I)
COLUNAS = ["casa_parlamentar_id", "nome", "titular_ou_suplente", "cargo"]


def hoje_brasilia() -> str:
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=3)).date().isoformat()


def L(x):
    if x is None or isinstance(x, str):
        return []
    return x if isinstance(x, list) else [x]


def _chave_nome(s):
    t = unicodedata.normalize("NFD", s or "")
    return re.sub("[̀-ͯ]", "", t).casefold()


# ---------------------------------------------------------------- Câmara

def membros_atuais(registros: list[dict], ref: str) -> dict:
    """registros: os de um deputado num órgão (formato de carregar_membros). -> {titular_ou_suplente, cargo, data_inicio}
    ou None se nada está vigente na data de referência."""
    at = [r for r in registros if (r.get("ini") or "") <= ref and (not r.get("fim") or r["fim"] > ref)]
    if not at:
        return None
    ts = [r for r in at if r.get("cargo") in ("Titular", "Suplente")]
    ts.sort(key=lambda r: (r.get("ini") or "", r["cargo"] == "Titular"), reverse=True)
    outros = sorted({r["cargo"] for r in at if r.get("cargo") and r["cargo"] not in ("Titular", "Suplente")})
    return {"titular_ou_suplente": ts[0]["cargo"] if ts else None, "cargo": "; ".join(outros) or None,
            "data_inicio": ts[0].get("ini") if ts else None}


def nome_api(dep: str) -> str | None:
    f = CE.CACHE / "api" / (CE._nome_cache(f"{CE.API}/deputados/{dep}") + ".json")
    if not f.exists():
        return None
    st = (json.loads(f.read_text(encoding="utf-8")).get("dados") or {}).get("ultimoStatus") or {}
    return st.get("nome")


def comissoes_camara(orgaos: list[dict], arquivo_mem: list[dict], membros: dict[str, list[dict]], ref: str, avisos: list):
    nomes = {}
    for m in arquivo_mem:
        nomes[CE._id_uri(m["uriDeputado"])] = m.get("nomeDeputado")
    por_org: dict[str, dict] = collections.defaultdict(dict)
    so_api = collections.Counter()
    for dep, rs in membros.items():
        por_o = collections.defaultdict(list)
        for r in rs:
            por_o[r["orgao"]].append(r)
        for oid, xs in por_o.items():
            a = membros_atuais(xs, ref)
            if a:
                por_org[oid][dep] = a
                if all(x.get("fonte") == "api" for x in xs if x.get("cargo") in ("Titular", "Suplente")) and a["titular_ou_suplente"]:
                    so_api[oid] += 1
    out = []
    for o in orgaos:
        oid = CE._id_uri(o["uri"])
        t = o.get("tipoOrgao")
        if t == "Comissão Permanente" and not o.get("dataFim"):
            pass
        elif t in TEMP and not o.get("dataFim") and por_org.get(oid) and o.get("sigla") != "TESTECOM":
            pass
        else:
            continue
        ms = []
        for dep, a in por_org.get(oid, {}).items():
            nome = nomes.get(dep) or nome_api(dep)
            if not nome:
                avisos.append(f"Câmara {o['sigla']}: deputado {dep} sem nome no arquivo nem no cache da API (fica de fora)")
                continue
            ms.append([int(dep), nome, a["titular_ou_suplente"], a["cargo"]])
        ms.sort(key=lambda m: (_chave_nome(m[1]), m[0]))
        sem_tipo = sum(1 for m in ms if m[2] is None)
        if sem_tipo:
            avisos.append(f"Câmara {o['sigla']}: {sem_tipo} membro(s) só com cargo, sem registro Titular/Suplente ativo")
        out.append({"casa": "Câmara dos Deputados", "id": int(oid), "sigla": o["sigla"], "nome": o["nome"], "tipo": t,
                    "situacao": o.get("descricaoSituacao") or None,
                    "n_titulares": sum(1 for m in ms if m[2] == "Titular"), "n_suplentes": sum(1 for m in ms if m[2] == "Suplente"),
                    "fonte": {"orgao_api": o["uri"], "orgaos_arquivo": CAM_ORG, "membros_arquivo": CAM_MEM,
                              "membros_api": CAM_API, "pagina": o.get("urlWebsite") or None},
                    "membros_atuais": ms, "colunas_membros": COLUNAS,
                    **({"membros_so_na_api": so_api[oid]} if so_api.get(oid) else {})})
    return out


def coletar_camara(minutos: float) -> int:
    """Baixa o que falta no cache (arquivos em lote e /deputados/{id}/orgaos de cada deputado do arquivo). Um por vez."""
    for nome in ("orgaos", "orgaosDeputados-L57"):
        f = CE.CACHE / "arquivos" / f"{nome}.json"
        if not f.exists():
            (CE.CACHE / "arquivos").mkdir(parents=True, exist_ok=True)
            corpo = CE.pedir(CE.ARQUIVOS[nome], timeout=600); json.loads(corpo)
            tmp = f.with_suffix(".tmp"); tmp.write_bytes(corpo); tmp.replace(f)
    fim, n = time.monotonic() + minutos * 60, 0
    deps = sorted({CE._id_uri(m["uriDeputado"]) for m in CE.arquivo("orgaosDeputados-L57")}, key=int)
    for d in deps:
        if time.monotonic() > fim:
            break
        caminho = f"/deputados/{d}/orgaos?dataInicio={CE.DESDE}&itens=100&ordem=ASC&ordenarPor=dataInicio"
        f = CE.CACHE / "api" / (CE._nome_cache(CE.API + caminho) + ".json")
        if not f.exists():
            CE.api_json(caminho); n += 1
    return n


def deps_sem_api(arquivo_mem) -> list[str]:
    deps = sorted({CE._id_uri(m["uriDeputado"]) for m in arquivo_mem}, key=int)
    falta = []
    for d in deps:
        caminho = f"/deputados/{d}/orgaos?dataInicio={CE.DESDE}&itens=100&ordem=ASC&ordenarPor=dataInicio"
        if not (CE.CACHE / "api" / (CE._nome_cache(CE.API + caminho) + ".json")).exists():
            falta.append(d)
    return falta


# ---------------------------------------------------------------- Senado

def sem_contato(x):
    if isinstance(x, dict):
        return {k: sem_contato(v) for k, v in x.items() if not CONTATO.search(k)}
    if isinstance(x, list):
        return [sem_contato(v) for v in x]
    return x


_ult_sf = [0.0]


def senado(url: str, cache: Path, coletar: bool):
    f = cache / (CE._nome_cache(url) + ".json")
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    if not coletar:
        return None
    for n in range(4):
        falta = 2.0 - (time.monotonic() - _ult_sf[0])
        if falta > 0:
            time.sleep(falta)
        _ult_sf[0] = time.monotonic()
        try:
            corpo = json.loads(CE.pedir(url, timeout=180))
            break
        except (http.client.IncompleteRead, json.JSONDecodeError, ConnectionError) as e:   # resposta cortada: tenta de novo
            if n == 3:
                raise RuntimeError(f"falhou {url}: {e}") from e
            time.sleep(5 * (n + 1))
    d = {"url": url, "baixado_em": CE.agora(), "dados": sem_contato(corpo)}
    cache.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp"); tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8"); tmp.replace(f)
    return d


def comissoes_senado(cache: Path, coletar: bool, avisos: list):
    at = senado(SF_ATUAL, cache, coletar)
    if at is None:
        avisos.append("Senado: lista de senadores em exercício ausente do cache (rode com --coletar)")
        return None
    sen = L(at["dados"]["ListaParlamentarEmExercicio"]["Parlamentares"]["Parlamentar"])
    sen_nome = {s["IdentificacaoParlamentar"]["CodigoParlamentar"]: s["IdentificacaoParlamentar"]["NomeParlamentar"] for s in sen}
    out, fora = [], set()
    for tipo, raiz in TIPOS_SF:
        d = senado(SF.format(tipo), cache, coletar)
        if d is None:
            avisos.append(f"Senado: composição {tipo} ausente do cache (rode com --coletar)")
            return None
        for c in L(d["dados"][raiz]["Colegiados"]["Colegiado"]):
            cargos = collections.defaultdict(list)
            for cg in L((c.get("Cargos") or {}).get("Cargo")):
                if cg.get("Http"):
                    cargos[cg["Http"]] += L(cg.get("Cargo"))
            ms, vagos = [], 0
            for b in L((c.get("MembrosBloco") or {}).get("MembroBloco")):
                if not isinstance(b, dict):
                    continue
                for p in L((b.get("Membros") or {}).get("Parlamentar")):
                    if p.get("NomeParlamentar") == "VAGO" or not p.get("Http"):
                        vagos += 1
                        continue
                    cod = p["Http"]
                    nome = sen_nome.get(cod)
                    if nome is None:
                        fora.add(cod)
                        nome = re.sub(r"^Senadora? ", "", p["NomeParlamentar"])
                    ms.append([int(cod), nome, p.get("TipoVaga"), "; ".join(x.title() for x in cargos.get(cod, [])) or None])
            if not ms:
                avisos.append(f"Senado {c['SiglaColegiado']}: composição não publicada nos dados abertos (lista vazia)")
            cod = c["CodigoColegiado"]
            out.append({"casa": "Senado Federal", "id": int(cod), "sigla": c["SiglaColegiado"], "nome": c["NomeColegiado"],
                        "tipo": c.get("DescricaoTipoColegiado"), "situacao": None,
                        "n_titulares": sum(1 for m in ms if m[2] == "Titular"), "n_suplentes": sum(1 for m in ms if m[2] == "Suplente"),
                        "vagas_sem_membro": vagos,
                        "fonte": {"dados": SF.format(tipo), "pagina": f"https://legis.senado.leg.br/comissoes/comissao?codcol={cod}"},
                        "membros_atuais": ms, "colunas_membros": COLUNAS})
    if fora:
        avisos.append(f"Senado: {len(fora)} código(s) de membro fora da lista de senadores em exercício: {sorted(fora)} (nome mantido do arquivo de composição)")
    return out


# ---------------------------------------------------------------- montagem

def montar(ref: str, cache_sf: Path, coletar: bool = False, com_api: bool = True, senado_antigo: list | None = None):
    avisos: list[str] = []
    mem = CE.arquivo("orgaosDeputados-L57")
    if com_api:
        falta = deps_sem_api(mem)
        if falta:
            avisos.append(f"Câmara: {len(falta)} deputado(s) sem /deputados/{{id}}/orgaos no cache; para eles vale só o arquivo")
    membros = CE.carregar_membros(com_api=com_api)
    cam = comissoes_camara(CE.arquivo("orgaos"), mem, membros, ref, avisos)
    sen = comissoes_senado(cache_sf, coletar, avisos)
    if sen is None and senado_antigo is not None:
        sen = senado_antigo
        avisos.append("Senado: composição não remontada (sem cache); mantida a do arquivo anterior")
    meta = {"gerado_em": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
            "fontes": {"camara_arquivos": "https://dadosabertos.camara.leg.br/arquivos/",
                       "camara_referencia_temas": "https://dadosabertos.camara.leg.br/api/v2/referencias/proposicoes/codTema",
                       "senado_dados_abertos": "https://legis.senado.leg.br/dadosabertos/"},
            "data_referencia": ref,
            "camara_arquivos_baixados_em": {n: CE.baixado_em(n) for n in ("orgaos", "orgaosDeputados-L57")},
            "regra_camara": ("membro atual = registro com início até a data de referência e sem fim ou com fim depois dela, na "
                             "união do arquivo orgaosDeputados-L57 com a API /deputados/{id}/orgaos" if com_api else
                             "membro atual = registro do arquivo orgaosDeputados-L57 com início até a data de referência e sem fim ou com fim depois dela"),
            "montado_por": "portal/gerador/comissoes.py",
            "avisos_comissoes": avisos}
    return {"meta": meta, "comissoes": cam + (sen or [])}


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--saida", required=True)
    a.add_argument("--hoje", default=None, help="data de referência dos membros atuais (padrão: hoje em Brasília)")
    a.add_argument("--cache", help="pasta do cache da Câmara (padrão: o de coleta/indices/camara_extra.py)")
    a.add_argument("--cache-senado", help="pasta do cache do Senado (padrão: <cache>/senado-composicao)")
    a.add_argument("--coletar", action="store_true", help="baixar o que falta no cache (um pedido por vez)")
    a.add_argument("--minutos", type=float, default=30)
    a.add_argument("--sem-api", action="store_true", help="só o arquivo, como o montador antigo")
    a.add_argument("--senado-de", help="comissoes.json anterior: usa o Senado dele se o cache do Senado faltar")
    o = a.parse_args(argv)
    if o.cache:
        CE.CACHE = Path(o.cache)
    ref = o.hoje or hoje_brasilia()
    dt.date.fromisoformat(ref)
    if o.coletar:
        print("câmara: baixados", coletar_camara(o.minutos), "pedidos novos", flush=True)
    antigo = None
    if o.senado_de:
        antigo = [c for c in json.load(open(o.senado_de, encoding="utf-8"))["comissoes"] if c.get("casa") == "Senado Federal"]
    out = montar(ref, Path(o.cache_senado) if o.cache_senado else CE.CACHE / "senado-composicao", o.coletar, not o.sem_api, antigo)
    saida = Path(o.saida)
    tmp = saida.with_name(saida.name + ".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, saida)       # arquivo novo, nunca reescrito no lugar
    c = collections.Counter((x["casa"], x["tipo"]) for x in out["comissoes"])
    print(json.dumps({"comissoes": {f"{k[0]} / {k[1]}": v for k, v in sorted(c.items())},
                      "membros": sum(len(x["membros_atuais"]) for x in out["comissoes"]),
                      "avisos": len(out["meta"]["avisos_comissoes"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
