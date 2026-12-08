#!/usr/bin/env python3
"""Índices de pessoa (presença, autoria, relatoria, votos) das assembleias fora do SAPL que a coleta alcança:
PE (ALEPE), RN (ALRN), PR (ALEP), SE (ALESE) e RR (ALE-RR), no mesmo formato dos outros índices de pessoa.

Uso:
  api_estaduais.py coletar pe-frequencia [--minutos 100]   # índice de reuniões por dia + lista de frequência (HTML)
  api_estaduais.py coletar rn-relatoria  [--minutos 20]    # tabela de relatores + processos por relator (API ALRN)
  api_estaduais.py coletar pr            [--minutos 100]   # índice "Atividade por parlamentar" + planilhas (ALEP)
  api_estaduais.py gerar [--ufs PE,RN,PR,SE,RR]            # só do disco, sem rede; grava al-<uf>.json
  api_estaduais.py estado                                  # quanto já foi lido e quanto falta

Fontes de cada casa e o que ficou bloqueado: docstring de cada bloco abaixo e campo `bloqueios` da saída.

Regras (as de coleta/assembleias_api.py, cujo Cliente é reusado):
  - robots.txt antes do primeiro pedido a cada host; Crawl-delay obedecido; um pedido por vez por host;
  - User-Agent do projeto (legis/rede.py); TLS verificado;
  - 401/403/429, CAPTCHA ou login encerram a coleta daquele host sem nova tentativa (BLOQUEADO, registrado);
  - coleta retomável: cada resposta fica no cache e não é pedida de novo (salvo o índice dos últimos dias da ALEPE,
    que pode ganhar lista depois);
  - nenhum dado pessoal: o bloco `pessoa` da ALRN (CPF, nascimento) e o nome de assessor/servidor que aparece nas
    planilhas da ALEP e na distribuição da ALRN não vão para o cache nem para a saída.
Ids: o do portal (`uf-slug(nome)` do estadual.json, como coleta/indices/sapl.py), ligado à fonte por uma segunda
chave descrita em `ligacao_ids` de cada arquivo. Quem não liga vai para `sem_cadastro`, com contagem.
"""
from __future__ import annotations

import os
import argparse
import datetime as dt
import gzip
import html as _html
import importlib.util
import io
import json
import re
import sys
import time
import unicodedata
import urllib.parse
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

RAIZ = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("assembleias_api", RAIZ / "coleta" / "assembleias_api.py")
AA = importlib.util.module_from_spec(_SPEC)
sys.modules.setdefault("assembleias_api", AA)
_SPEC.loader.exec_module(AA)

_SPEC_CE = importlib.util.spec_from_file_location("cadastro_estadual", RAIZ / "coleta" / "indices" / "cadastro_estadual.py")
CE = importlib.util.module_from_spec(_SPEC_CE)
_SPEC_CE.loader.exec_module(CE)

S = Path(os.environ.get("LEGIS_TRABALHO", "tmp/trabalho"))
CACHE = S / "indices" / "cache-api"
SAIDA = S / "indices" / "api"
ESTADUAL = S / "legis-juntos" / "dados" / "estadual.json"
ACERVO = RAIZ / "dados" / "assembleias"
CADASTROS = RAIZ / "dados" / "cadastros"
DESDE = "2025-02-01"

NOME_CASA = {"PE": "Assembleia Legislativa de Pernambuco", "RN": "Assembleia Legislativa do Rio Grande do Norte",
             "PR": "Assembleia Legislativa do Paraná", "SE": "Assembleia Legislativa de Sergipe",
             "RR": "Assembleia Legislativa de Roraima"}


# ---------------------------------------------------------------------------------------------------------------
# comum


def norm(s: Any) -> str:
    """O `norm` do portal: sem acento, minúsculo, só [a-z0-9] separados por espaço."""
    s = unicodedata.normalize("NFD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def id_portal(uf: str, nome: str) -> str:
    return CE.id_portal(uf, nome)          # o mesmo de coleta/indices/cadastro_estadual.py (x._id da ficha)


def hoje() -> str:
    return dt.date.today().isoformat()


def ler_json(p: Path) -> Any:
    b = p.read_bytes()
    return json.loads(gzip.decompress(b) if p.suffix == ".gz" else b)


def gravar_bytes(p: Path, b: bytes) -> None:
    AA.gravar_gz(p, b) if p.suffix == ".gz" else _gravar_cru(p, b)


def _gravar_cru(p: Path, b: bytes) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    t = p.with_suffix(p.suffix + ".tmp")
    t.write_bytes(b)
    t.replace(p)


def ler_bytes(p: Path) -> bytes:
    b = p.read_bytes()
    return gzip.decompress(b) if p.suffix == ".gz" else b


def deputados(estadual: dict, uf: str) -> list[dict]:
    out = []
    for x in estadual["deputados"]:
        if x["uf"] == uf:
            out.append({**x, "id_portal": id_portal(uf, x["n"])})
    ids = Counter(d["id_portal"] for d in out)
    rep = [k for k, n in ids.items() if n > 1]
    if rep:
        raise ValueError(f"{uf}: id do portal repetido {rep}: não dá para ligar sem ambiguidade")
    return out


def esqueleto(uf: str, fontes: dict, regras: dict) -> dict:
    return {"casa": f"al-{uf.lower()}", "nome_casa": NOME_CASA[uf],
            "gerado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "janela": {"desde": DESDE, "ate": hoje()}, "fontes": fontes, "regras": regras,
            "nao_publicado": [], "provas_nao_publicado": {}, "nao_coletado": [], "bloqueios": [],
            "pessoas": {}, "sem_cadastro": {"contagem": 0, "registros": {}}, "ligacao_ids": None,
            "diagnostico": {}}


def bloqueio(onde: str, o_que: str, quando: str, prova: str, caminho: str) -> dict:
    return {"o_que": o_que, "onde": onde, "quando": quando, "prova": prova, "caminho_alternativo": caminho}


def finalizar(out: dict) -> dict:
    for k in ("presenca", "autoria", "relatoria", "votos"):
        tem = any(k in p for p in out["pessoas"].values())
        if not tem and k not in out["nao_publicado"] and k not in out["nao_coletado"]:
            out["nao_coletado"].append(k)
    out["pessoas"] = {k: out["pessoas"][k] for k in sorted(out["pessoas"]) if out["pessoas"][k]}
    out["sem_cadastro"]["contagem"] = len(out["sem_cadastro"]["registros"])
    ruins = links_invalidos(out)
    if ruins:
        raise ValueError(f"{out['casa']}: {len(ruins)} links que não são endereço concreto, ex.: {ruins[:3]}")
    return out


# ---------------------------------------------------------------------------------------------------------------
# links de prova: todo link gravado é um endereço concreto, conferível com um GET. Modelo ('{codigo}',
# '<id>', 'AAAA-MM-DD') e texto descritivo ('(planilhas ... por mês)') ficam fora dos campos de link; a descrição de
# como os endereços se montam vai em `fontes_detalhe`, que é texto.

LINK_OK = re.compile(r"^https?://[^\s{}<>()\[\]|\\^`\"]+$")
# chaves cujo valor é link (ou dict/lista de links); dentro de sessoes_por_categoria e planilhas o link é `url`
CHAVES_LINK = {"prova", "provas", "provas_presenca", "prova_item", "url", "url_por_id", "fontes", "pagina_pessoa",
               "lista_pessoa"}


def links_invalidos(obj: Any, caminho: str = "", em_link: bool = False, texto: bool = False) -> list[str]:
    """Caminhos de todo valor de link que não casa LINK_OK, e de todo texto fora dos campos de link que comece por
    http e não seja um endereço limpo. Campo de link vazio (None) não é link e passa. Em `bloqueios` e `diagnostico`
    o campo `prova` é o relato do que foi tentado (texto), não um link: lá só vale a segunda regra."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            t = texto or k in ("bloqueios", "diagnostico")
            out += links_invalidos(v, f"{caminho}.{k}", (em_link or k in CHAVES_LINK) and not t, t)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out += links_invalidos(v, f"{caminho}[{i}]", em_link, texto)
    elif isinstance(obj, str):
        if (em_link or obj.startswith("http")) and not LINK_OK.match(obj):
            out.append(f"{caminho}: {obj[:120]}")
    return out


# ---------------------------------------------------------------------------------------------------------------
# justificativa de ausência: requerimento ou comunicação em que o parlamentar justifica a própria falta
# não é produção legislativa e não entra em autoria.total; vai em autoria.justificativas_de_ausencia.
# Regras medidas nas ementas da janela (ALRN: 7.672 processos; ALEP: coluna ASSUNTO das planilhas; ALEPE: 12.628
# itens, nenhum caso). A lista é fechada: o que não casar continua autoria.

JUSTIFICATIVA_AUSENCIA = [
    # 'Justificativa', 'Justifica', e as grafias com erro publicadas: 'Justiticativa', 'JUSTICATIVA', 'Jusitica',
    # 'Jusificativa', 'Jjustificativa'
    # 'ausência de X' fica de fora (pedido de informações: 'que justifique a ausência de atualização dos dados'),
    # salvo 'ausência de sessão', 'de deputado' e 'de <dia>', que são a falta do próprio parlamentar
    ("justificativa de ausência",
     re.compile(r"\bj+u\w*\s+(?:d[aeo]s?\s+|a\s+)?(?:minhas?\s+)?aus[êe]ncias?\b(?!\s+de\s+(?!deputad|sess|\d))", re.I)),
    ("justificativa de (não) comparecimento", re.compile(r"\bjustificativa\s+d[eo]\s+meu\s+comparecimento", re.I)),
    ("requer que seja [registrada/justificada] a ausência",
     re.compile(r"\brequer\w*\s+que\s+seja\s+(?:registrad[ao]\s+)?(?:a\s+)?(?:justificad[ao]\s+)?(?:a\s+)?aus[êe]ncia", re.I)),
    ("impossibilidade de comparecimento", re.compile(r"\bimpossibilidade\s+de\s+(?:meu\s+)?comparecimento", re.I)),
    ("ementa que começa por 'ausência por/nas/da...'",
     re.compile(r"^\s*(?:a\s+)?aus[êe]ncia\s+(?:por|das?|nas?|dos?|em|ocorr\w*)\b", re.I)),
    ("comunica/registra/declara ausência",
     re.compile(r"\b(?:comunic\w*|registr\w*|declara\w*)\s+(?:de\s+|a\s+|as\s+)?aus[êe]ncias?\b(?!\s+de\s+(?!deputad))", re.I)),
    ("estarei ausente", re.compile(r"\bestarei\s+ausente\b", re.I)),
]
# As regras de ementa só valem para requerimento, comunicação, indicação e ofício (ALRN: REQ, REQINFOR, COM, IND, OF;
# ALEPE: REQ, IND; ALEP: REQ, IND). Projeto de lei sobre 'declaração de ausência' (instituto do Código Civil) ou sobre
# abono de faltas é produção legislativa e nunca casa. O assunto da ALEP vale para qualquer tipo (é a casa que diz).
TIPOS_COM_JUSTIFICATIVA = {"REQ", "REQINFOR", "COM", "IND", "OF"}
# ALEP: a própria casa classifica o assunto da proposição (coluna ASSUNTO); inclui pedido e comunicação de ausência
# do país, que também não são produção.
ASSUNTO_AUSENCIA_PR = "AUSÊNCIA / FALTA"
REGRA_JUSTIFICATIVAS = (
    "requerimento ou comunicação em que o parlamentar justifica ou comunica a própria ausência (ementa casada por "
    "uma das regras de JUSTIFICATIVA_AUSENCIA em coleta/indices/api_estaduais.py: 'justificativa de ausência' "
    "(com as grafias erradas publicadas), 'requer que seja [registrada/justificada] a ausência', 'impossibilidade de "
    "comparecimento', ementa que começa por 'ausência por/nas/da', 'comunica/registra/declara ausência', 'estarei "
    "ausente'; só em requerimento, comunicação, indicação ou ofício; na ALEP também o assunto 'AUSÊNCIA / FALTA' que a "
    "própria ALEP dá à proposição, que inclui pedido e comunicação de ausência do país) não é produção legislativa: "
    "sai de autoria.total, de primeiro_autor e de por_tipo e vai contado em autoria.justificativas_de_ausencia "
    "(total, por_tipo, ids, url_por_id); 'ausência de medicamentos', 'ausência de pavimentação' e afins não casam")


def e_justificativa_ausencia(ementa: str | None, assunto: str | None = None, tipo: str | None = None) -> str | None:
    """Nome da regra que casa (ou None). `tipo`: sigla da proposição; fora de TIPOS_COM_JUSTIFICATIVA só o assunto da
    ALEP vale. Sem tipo (chamada direta), as regras de ementa valem."""
    if assunto and norm(assunto) == norm(ASSUNTO_AUSENCIA_PR):
        return "assunto AUSÊNCIA / FALTA (ALEP)"
    if tipo is not None and tipo.upper() not in TIPOS_COM_JUSTIFICATIVA:
        return None
    e = " ".join((ementa or "").split())
    for nome, rx in JUSTIFICATIVA_AUSENCIA:
        if rx.search(e):
            return nome
    return None


def bloco_justificativas() -> dict:
    return {"total": 0, "por_tipo": Counter(), "ids": [], "url_por_id": {}, "regra": Counter()}


def fechar_justificativas(b: dict) -> dict:
    return {**b, "por_tipo": dict(b["por_tipo"]), "regra": dict(b["regra"])}


# ---------------------------------------------------------------------------------------------------------------
# PE: ALEPE. Presença: www.alepe.pe.gov.br/reunioes/?field-filter-data=dd/mm/aaaa (índice do dia) e
# /frequencia/?docid=<n> (lista nominal com partido, em quatro blocos, e quadro de totais). Autoria: listas da API
# dadosabertos.alepe.pe.gov.br (acervo de assembleias_api.py pe proposicoes). Votos: não achado (levantamento).

PE_HOST = "www.alepe.pe.gov.br"
PE_REUNIOES_DIA = "https://www.alepe.pe.gov.br/reunioes/?field-filter-data={d}"
PE_FREQ = "https://www.alepe.pe.gov.br/frequencia/?docid={n}"
PE_DELIBERATIVAS = {"ORDINÁRIA", "EXTRAORDINÁRIA"}
# título do bloco (como a ALEPE escreve, sem caixa) -> estado; o que não estiver aqui vira desconhecido:<título>
PE_BLOCOS = {"deputados faltosos": "falta", "deputados em missao autorizada": "missao_autorizada",
             "deputados licenciados": "licenca", "deputados presentes": "presente"}
# linha do quadro de totais -> estado
PE_QUADRO = {"compareceram": "presente", "faltaram": "falta", "em missao autorizada": "missao_autorizada",
             "licenciados": "licenca"}
PE_CADEIRAS = 49
_RE_LINHA_REUNIAO = re.compile(r"<tr>\s*<td>(\d\d/\d\d/\d{4})</td>\s*<td>(\d+)</td>\s*<td>([^<]+)</td>(.*?)</tr>", re.S)


def pe_reunioes_dia(html: str, dia: str) -> list[dict]:
    """Linhas do índice de reuniões de um dia. Levanta ValueError se aparecer linha de outro dia (filtro ignorado)."""
    out = []
    for d, num, tipo, resto in _RE_LINHA_REUNIAO.findall(html):
        iso = AA.data_br(d)
        if iso != dia:
            raise ValueError(f"índice de {dia} trouxe linha de {iso}")
        docs = dict((k, int(v)) for k, v in re.findall(r"/(atas|frequencia|expediente)/\?docid=(\d+)", resto))
        out.append({"data": iso, "numero": int(num), "tipo": " ".join(tipo.split()).upper(),
                    "frequencia": docs.get("frequencia"), "ata": docs.get("atas"), "expediente": docs.get("expediente")})
    return out


def _celulas(tr: str) -> list[str]:
    return [" ".join(_html.unescape(re.sub(r"<[^>]+>", " ", c)).split()) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]


def pe_frequencia(html: str) -> dict:
    """Lista de frequência de uma reunião: cabeçalho, blocos nominais (nome, partido), total de cada bloco e quadro."""
    cab = re.search(r'proposicao-list-header.*?<p>(.*?)</p>', html, re.S)
    if not cab:
        raise ValueError("página sem cabeçalho de lista de frequência")
    txt = " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", cab.group(1))).split())
    m_num = re.match(r"(\d+)\s*a?\s*REUNI[ÃA]O\s+(\S+)", txt, re.I)
    datas = re.findall(r"\d\d/\d\d/\d{4}", txt)
    blocos, totais_bloco, quadro, quadro_total, outros = {}, {}, {}, None, []
    for tab in re.findall(r"<table[^>]*>(.*?)</table>", html, re.S):
        ths = [" ".join(_html.unescape(re.sub(r"<[^>]+>", " ", t)).split()) for t in re.findall(r"<th[^>]*>(.*?)</th>", tab, re.S)]
        linhas = [_celulas(tr) for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tab, re.S)]
        linhas = [l for l in linhas if l]
        if len(ths) == 1:
            chave = norm(ths[0])
            estado = PE_BLOCOS.get(chave, f"desconhecido:{ths[0]}")
            nomes, tot = [], None
            for l in linhas:
                if len(l) == 2 and l[0].lower() == "total":
                    tot = int(l[1]) if l[1].isdigit() else None
                elif len(l) == 2:
                    nomes.append({"nome": l[0], "partido": l[1] or None})
                else:
                    outros.append(l)
            blocos[estado] = nomes
            totais_bloco[estado] = tot
        elif [norm(t) for t in ths] == ["situacao", "quantidade"]:
            for l in linhas:
                if len(l) != 2:
                    continue
                k = norm(l[0])
                v = int(l[1]) if l[1].isdigit() else None
                if k == "total":
                    quadro_total = v
                else:
                    quadro[PE_QUADRO.get(k, f"desconhecido:{l[0]}")] = v
    return {"numero": int(m_num.group(1)) if m_num else None, "tipo": (m_num.group(2).upper() if m_num else None),
            "data": AA.data_br(datas[-1]) if datas else None, "cabecalho": txt, "blocos": blocos,
            "totais_bloco": totais_bloco, "quadro": quadro, "quadro_total": quadro_total, "linhas_estranhas": outros}


def pe_controle(f: dict, cadeiras: int = PE_CADEIRAS) -> dict:
    """Conferências de uma lista: nº de nomes = total do bloco = linha do quadro; soma = total do quadro = cadeiras;
    ninguém em dois blocos; nenhum bloco ou linha desconhecida. Cada chave True é um problema."""
    r: dict = {}
    r["bloco_difere_do_seu_total"] = sorted(k for k, v in f["blocos"].items() if f["totais_bloco"].get(k) != len(v))
    r["bloco_difere_do_quadro"] = sorted(k for k, v in f["blocos"].items() if not k.startswith("desconhecido")
                                         and f["quadro"].get(k) != len(v))
    r["quadro_sem_bloco"] = sorted(k for k, v in f["quadro"].items() if v and k not in f["blocos"])
    soma = sum(len(v) for v in f["blocos"].values())
    r["soma_difere_do_quadro"] = f["quadro_total"] != soma
    r["quadro_difere_das_cadeiras"] = f["quadro_total"] != cadeiras
    nomes = Counter(x["nome"] for v in f["blocos"].values() for x in v)
    r["nome_em_dois_blocos"] = sorted(n for n, c in nomes.items() if c > 1)
    r["desconhecido"] = sorted([k for k in f["blocos"] if k.startswith("desconhecido")]
                               + [k for k in f["quadro"] if k.startswith("desconhecido")])
    r["linhas_estranhas"] = len(f["linhas_estranhas"])
    # Medido: a ALEPE lista o licenciado e o suplente que o substitui, então o total passa de 49 (50 e 51 em 2025-26).
    # O que não pode é passar de 49 mais que o número de licenciados, ou ficar abaixo de 49.
    exc = (f["quadro_total"] or 0) - cadeiras
    r["acima_das_cadeiras"] = exc
    r["total_incoerente_com_licencas"] = exc < 0 or exc > len(f["blocos"].get("licenca", []))
    r["ok"] = not any(v for k, v in r.items() if k not in ("quadro_difere_das_cadeiras", "acima_das_cadeiras"))
    return r


def _dias(desde: str, ate: str) -> Iterable[str]:
    d, f = dt.date.fromisoformat(desde), dt.date.fromisoformat(ate)
    while d <= f:
        yield d.isoformat()
        d += dt.timedelta(days=1)


def coletar_pe_frequencia(cli, cache: Path, desde: str, ate: str, prazo: float, refazer_dias: int = 10) -> dict:
    base = cache / "pe"
    rel: dict = {"dias": 0, "dias_novos": 0, "listas_novas": 0, "erros": {}}
    recentes = (dt.date.fromisoformat(ate) - dt.timedelta(days=refazer_dias)).isoformat()
    reunioes = []
    # dias mais recentes primeiro: se o prazo cair, o que falta é o mais antigo
    for dia in sorted(_dias(desde, ate), reverse=True):
        if time.monotonic() > prazo:
            rel["parou"] = "prazo"
            break
        p = base / "reunioes" / f"{dia}.html.gz"
        if not p.exists() or dia >= recentes:
            dd = f"{dia[8:10]}/{dia[5:7]}/{dia[:4]}"
            try:
                corpo, _ = cli.get(PE_REUNIOES_DIA.format(d=dd), "text/html")
                pe_reunioes_dia(corpo.decode("utf-8", "replace"), dia)
            except AA.Bloqueio:
                raise
            except (AA.ErroFonte, ValueError) as e:
                rel["erros"][dia] = str(e)[:200]
                if len(rel["erros"]) >= 20:
                    rel["parou"] = "erros demais"
                    break
                continue
            gravar_bytes(p, corpo)
            rel["dias_novos"] += 1
        rel["dias"] += 1
        linhas = pe_reunioes_dia(ler_bytes(p).decode("utf-8", "replace"), dia)
        reunioes += linhas
        for r in linhas:
            if r["tipo"] not in PE_DELIBERATIVAS or not r["frequencia"]:
                continue
            q = base / "frequencia" / f"{r['frequencia']}.html.gz"
            if q.exists():
                continue
            if time.monotonic() > prazo:
                rel["parou"] = "prazo"
                break
            try:
                corpo, _ = cli.get(PE_FREQ.format(n=r["frequencia"]), "text/html")
                pe_frequencia(corpo.decode("utf-8", "replace"))
            except AA.Bloqueio:
                raise
            except (AA.ErroFonte, ValueError) as e:
                rel["erros"][f"frequencia {r['frequencia']}"] = str(e)[:200]
                continue
            gravar_bytes(q, corpo)
            rel["listas_novas"] += 1
        if rel.get("parou"):
            break
    rel["requisicoes"] = cli.requisicoes
    rel["robots"] = cli.robots_estado
    return rel


def pe_ler_cache(cache: Path, desde: str, ate: str) -> tuple[list[dict], dict, list[str]]:
    """Reuniões do índice (dias em cache) com a lista parseada, e os dias da janela que faltam no cache."""
    base = cache / "pe"
    reunioes, faltam = [], []
    for dia in _dias(desde, ate):
        p = base / "reunioes" / f"{dia}.html.gz"
        if not p.exists():
            faltam.append(dia)
            continue
        for r in pe_reunioes_dia(ler_bytes(p).decode("utf-8", "replace"), dia):
            if r["frequencia"]:
                q = base / "frequencia" / f"{r['frequencia']}.html.gz"
                if q.exists():
                    b = ler_bytes(q)
                    r["lista"] = pe_frequencia(b.decode("utf-8", "replace"))
                    r["sha256"] = AA.sha256(b)
            reunioes.append(r)
    return reunioes, {}, faltam


def cad_nomes(cad: dict) -> set[str]:
    return {m["nome"] for m in cad["membros"]}


def pe_cadastro() -> dict:
    return json.loads((CADASTROS / "al-pe.json").read_text(encoding="utf-8"))


def pe_ligacao(estadual: dict, cad: dict) -> dict[str, list[tuple[str, str]]]:
    """norm(nome de exibição) -> [(id do portal, partido)]. O id vem do slug do perfil (id do cadastro al-pe.json
    = fim do link `u`) por cadastro_estadual.mapa(); o nome e o partido do cadastro são as chaves para ligar a
    grafia do sistema da ALEPE (que não publica id nas listas nem nos autores)."""
    m = CE.mapa(estadual, "PE").get("PE", {"oficial": {}})["oficial"]
    by, falta = defaultdict(list), []
    for x in cad["membros"]:
        pid = m.get(CE.id_oficial(x.get("u")))
        if pid is None:
            falta.append(x["id"])
            continue
        by[norm(x["nome"])].append((pid, x["partido"]))
    if falta:
        raise ValueError(f"PE: membros de al-pe.json sem ligação pelo link do perfil: {falta}")
    return dict(by)


def _listas(reunioes: list[dict]) -> list[dict]:
    return sorted((r for r in reunioes if r["tipo"] in PE_DELIBERATIVAS and r.get("lista")), key=lambda r: (r["data"], r["numero"]))


def pe_por_slug(estadual: dict, cad: dict) -> dict[str, tuple[str, str]]:
    """id do cadastro al-pe.json (= slug do perfil /parlamentar/<slug>/, a chave que a ALEPE publica) -> (id do
    portal, partido do cadastro)."""
    m = CE.mapa(estadual, "PE").get("PE", {"oficial": {}})["oficial"]
    out = {}
    for x in cad["membros"]:
        pid = m.get(CE.id_oficial(x.get("u")))
        if pid is not None:
            out[x["id"]] = (pid, x["partido"])
    return out


# Grafia antiga que a ALEPE trocou no meio da janela. As linhas da lista de frequência não trazem id nenhum: a
# classe .dep<n> e o menu /parlamentar/<slug> da página são a lista do site no dia da leitura (os 49 atuais, com o
# nome de exibição de hoje), não ficam presos às linhas, e a grafia antiga não aparece em nenhum dos dois (conferido
# nas 245 listas em cache). Por isso a ligação da grafia antiga é escrita aqui, à mão, presa ao slug do perfil, com a
# prova; e pe_conferir_anterior() a confere nas listas a cada build (nunca na mesma lista que a grafia atual, toda
# antes dela, mesmo partido do cadastro em toda lista), parando o build se falhar.
class _DadosJson:
    """Lido de dados/ só no primeiro uso (importar o módulo não toca o disco)."""
    def __init__(self, rel, conv=None):
        self._rel, self._conv, self._v = rel, conv, None

    def _carregar(self):
        if self._v is None:
            import json as _j
            from pathlib import Path as _P
            v = _j.loads((_P(__file__).resolve().parents[2] / self._rel).read_text(encoding="utf-8"))
            self._v = self._conv(v) if self._conv else v
        return self._v

    def __getattr__(self, k):
        return getattr(self._carregar(), k)

    def __iter__(self):
        return iter(self._carregar())

    def __contains__(self, k):
        return k in self._carregar()

    def __getitem__(self, k):
        return self._carregar()[k]

    def __len__(self):
        return len(self._carregar())


PE_GRAFIA_ANTERIOR = _DadosJson("dados/cidades/pe-grafias-anteriores.json")
# Pares (grafia sem cadastro, id do portal) que a trava de partição acusaria e que são pessoas distintas, com prova.
PE_PESSOAS_DISTINTAS: dict[tuple[str, str], str] = {}


def _ocorrencias(listas: list[dict]) -> dict[str, list[tuple[int, str | None]]]:
    """grafia -> [(índice da lista, partido impresso)]"""
    occ = defaultdict(list)
    for i, r in enumerate(listas):
        for nomes in r["lista"]["blocos"].values():
            for x in nomes:
                occ[x["nome"]].append((i, x["partido"]))
    return occ


def pe_conferir_anterior(listas: list[dict], grafia: str, pid: str, partido_cad: str, mapa: dict[str, str]) -> dict:
    """Confere uma entrada de PE_GRAFIA_ANTERIOR nas listas; ValueError se a troca de grafia não for limpa."""
    occ = _ocorrencias(listas)
    antigas = occ.get(grafia, [])
    atuais = [o for g, os_ in occ.items() if g != grafia and mapa.get(g) == pid for o in os_]
    if not antigas:
        return {"listas": 0}
    ia, iv = {i for i, _ in antigas}, {i for i, _ in atuais}
    if ia & iv:
        raise ValueError(f"PE: grafia anterior {grafia!r} e a grafia atual de {pid} na mesma lista "
                         f"({[listas[i]['frequencia'] for i in sorted(ia & iv)][:5]}): não é troca de grafia")
    if iv and max(ia) > min(iv):
        raise ValueError(f"PE: grafia anterior {grafia!r} aparece depois da grafia atual de {pid}; tem de vir toda antes")
    errado = sorted({pa for _, pa in antigas if not _partido_equivalente(pa, partido_cad)}, key=str)
    if errado:
        raise ValueError(f"PE: grafia anterior {grafia!r} com partido {errado} na lista e {partido_cad} no cadastro")
    return {"listas": len(ia), "primeira": listas[min(ia)]["frequencia"], "ultima": listas[max(ia)]["frequencia"]}


def pe_nomes_sistema(reunioes: list[dict], by: dict[str, list[tuple[str, str]]], anteriores: dict | None = None,
                     por_slug: dict[str, tuple[str, str]] | None = None) -> tuple[dict[str, str], dict]:
    """Grafia do sistema da ALEPE -> id do portal. O cadastro usa o nome de exibição; as listas de frequência e os
    autores da API usam a grafia do sistema (que pode diferir em acento e caixa). Uma grafia liga quando (1) sem acento e sem caixa bate com um único deputado do cadastro e (2) o
    partido que a lista de frequência mais recente imprime ao lado dela é o do cadastro (2ª chave). Depois, as
    grafias antigas escritas em `anteriores` (PE_GRAFIA_ANTERIOR) ligam pelo slug do perfil, conferidas nas listas."""
    ultimo = {}
    listas = _listas(reunioes)
    for r in listas:
        for nomes in r["lista"]["blocos"].values():
            for x in nomes:
                ultimo[x["nome"]] = (x["partido"], r["data"])
    mapa, prob = {}, {}
    for nome, (pa, quando) in ultimo.items():
        cands = by.get(norm(nome), [])
        if len(cands) != 1:
            prob[nome] = {"motivo": "sem cadastro" if not cands else "ambíguo", "ultima_lista": quando}
            continue
        pid, pcad = cands[0]
        if not _partido_equivalente(pa, pcad):
            prob[nome] = {"motivo": "partido da lista mais recente difere do cadastro", "lista": pa, "cadastro": pcad,
                          "ultima_lista": quando}
            continue
        mapa[nome] = pid
    for grafia, ent in (anteriores or {}).items():
        if grafia not in ultimo:
            continue
        if grafia in mapa:
            raise ValueError(f"PE: grafia anterior {grafia!r} já liga sozinha a {mapa[grafia]}; tire de PE_GRAFIA_ANTERIOR")
        alvo = (por_slug or {}).get(ent["cadastro"])
        if alvo is None:
            raise ValueError(f"PE: grafia anterior {grafia!r} aponta para {ent['cadastro']!r}, fora do cadastro")
        pe_conferir_anterior(listas, grafia, alvo[0], alvo[1], mapa)
        mapa[grafia] = alvo[0]
        prob.pop(grafia, None)
    return mapa, prob


def pe_trava_particao(reunioes: list[dict], mapa: dict[str, str]) -> list[dict]:
    """Trava: grafia sem cadastro cujas listas são exatamente as listas em que uma pessoa do cadastro não
    aparece (disjuntas das dela e em mesmo número) completaria a partição dessa pessoa: é o desenho de grafia trocada
    não ligada. Devolve os casos; gerar_pe para o build com qualquer caso fora de PE_PESSOAS_DISTINTAS."""
    listas = _listas(reunioes)
    occ = _ocorrencias(listas)
    todas = set(range(len(listas)))
    da_pessoa = defaultdict(set)
    for g, os_ in occ.items():
        if g in mapa:
            da_pessoa[mapa[g]] |= {i for i, _ in os_}
    out = []
    for pid, ix in sorted(da_pessoa.items()):
        fora = todas - ix
        if not fora:
            continue
        for g, os_ in sorted(occ.items()):
            if g in mapa:
                continue
            ig = {i for i, _ in os_}
            if ig == fora:
                out.append({"grafia": g, "pessoa": pid, "listas": len(ig),
                            "partidos": sorted({pa or "" for _, pa in os_}),
                            "primeira": listas[min(ig)]["frequencia"], "ultima": listas[max(ig)]["frequencia"]})
    return out


def _corridas(ix: Iterable[int]) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for i in sorted(ix):
        if out and out[-1][1] == i - 1:
            out[-1][1] = i
        else:
            out.append([i, i])
    return [tuple(r) for r in out]


def pe_exercicio(listas: list[dict], chave) -> tuple[dict[str, set[int]], dict]:
    """Licença com suplente em exercício. A ALEPE lista o licenciado no bloco 'Deputados Licenciados' e, se
    um suplente foi convocado, lista também o suplente; o total do quadro passa então de 49 por um a cada suplente.
    A lista não diz qual suplente cobre qual licenciado; a regra liga os dois pela coincidência das datas: a corrida
    (listas consecutivas) de licença do titular começa na mesma lista em que começa a corrida de presença na lista de
    uma única outra pessoa, e as duas terminam juntas (ou o titular não volta mais às listas e o suplente segue, que é
    a vaga). Cada lista é conferida: nº de licenciados com suplente = total do quadro - 49. Lista que não fecha não
    tira ninguém do exercício (a licença fica como justificada) e é apontada.
    Devolve chave -> índices das listas em licença com suplente, e o diagnóstico."""
    pres, lic = defaultdict(set), defaultdict(set)
    for i, r in enumerate(listas):
        for b, nomes in r["lista"]["blocos"].items():
            for x in nomes:
                k = chave(x["nome"])
                pres[k].add(i)
                if b == "licenca":
                    lic[k].add(i)
    corr = {k: _corridas(v) for k, v in pres.items()}
    pares, ambiguos = [], []
    for k in sorted(lic, key=str):
        for a, b in _corridas(lic[k]):
            cands = []
            for j in pres:
                if j == k:
                    continue
                for a2, b2 in corr[j]:
                    if a2 == a and (b2 == b or (b2 > b and not any(b < i <= b2 for i in pres[k]))):
                        cands.append(j)
                        break
            if len(cands) == 1:
                pares.append({"licenciado": k, "suplente": cands[0], "de": a, "ate": b})
            elif cands:
                ambiguos.append({"licenciado": k, "candidatos": sorted(cands, key=str),
                                 "de": listas[a]["frequencia"], "ate": listas[b]["frequencia"]})
    cobre = defaultdict(set)
    for p in pares:
        for i in range(p["de"], p["ate"] + 1):
            cobre[i].add(p["licenciado"])
    fecha, sem_fechar = set(), []
    for i, r in enumerate(listas):
        L = r["lista"]
        exc = (L["quadro_total"] or 0) - PE_CADEIRAS
        if len(cobre[i]) == exc and pe_controle(L)["ok"]:
            fecha.add(i)
        else:
            sem_fechar.append({"docid": r["frequencia"], "data": r["data"], "acima_de_49": exc,
                               "licenciados_com_suplente_pela_regra": len(cobre[i])})
    fora = defaultdict(set)
    for i in fecha:
        for k in cobre[i]:
            fora[k].add(i)
    diag = {"listas_que_fecham": len(fecha), "listas_sem_fechar": sem_fechar, "candidatos_ambiguos": ambiguos,
            "pares": [{"licenciado": p["licenciado"], "suplente": p["suplente"], "listas": p["ate"] - p["de"] + 1,
                       "de": listas[p["de"]]["frequencia"], "ate": listas[p["ate"]]["frequencia"]} for p in pares]}
    return dict(fora), diag


# Categorias que juntam outras na ficha: a prova de "justificada" é a sessão mais recente de qualquer das partes.
PE_JUNTAS = {"justificada": ("missao_autorizada", "licenca"), "fora_do_exercicio": ("fora_da_lista", "licenca_com_suplente")}


def _inverter(d: dict[int, str]) -> dict[str, set[int]]:
    out = defaultdict(set)
    for i, c in d.items():
        out[c].add(i)
    return dict(out)


def sessoes_e_provas(por_cat: dict[str, list[tuple[str, str]]], juntas: dict[str, tuple[str, ...]] | None = None) -> dict:
    """Provas de presença por categoria. por_cat: categoria -> [(data, URL oficial da lista da sessão)]. Devolve
    sessoes_por_categoria (todas as sessões de cada categoria, em ordem de data), provas (categoria -> a sessão mais
    recente em que a pessoa está naquela categoria; categoria sem sessão não tem prova) e prova (= provas.presente,
    o link da contagem de presença; sem presença nenhuma, None)."""
    sp = {c: [{"data": d, "url": u} for d, u in sorted(v)] for c, v in sorted(por_cat.items()) if v}
    provas = {c: v[-1]["url"] for c, v in sp.items()}
    for j, partes in (juntas or {}).items():
        cand = [sp[c][-1] for c in partes if c in sp]
        if cand:
            provas[j] = max(cand, key=lambda x: x["data"])["url"]
    return {"prova": provas.get("presente"), "provas": provas, "sessoes_por_categoria": sp}


def pe_presenca(reunioes: list[dict], mapa: dict[str, str]) -> tuple[dict, dict, dict]:
    """Por pessoa: sessões em exercício (denominador), o bloco em que ela está em cada uma, e as sessões da casa em
    que ela estava fora do exercício (fora da lista que fecha, ou licenciada com suplente em exercício)."""
    delib = [r for r in reunioes if r["tipo"] in PE_DELIBERATIVAS]
    com_lista = _listas(reunioes)
    sem_lista = [r for r in delib if not r.get("lista")]
    por, sem, partidos = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    controles = []
    cat_de = defaultdict(dict)                   # pid -> índice da lista -> categoria
    def chave(nome):
        return mapa.get(nome, nome)
    lic_sup, dex = pe_exercicio(com_lista, chave)
    presente_em = defaultdict(set)
    for i, r in enumerate(com_lista):
        L = r["lista"]
        c = pe_controle(L)
        controles.append({"data": r["data"], "tipo": r["tipo"], "numero": r["numero"], "docid": r["frequencia"], **c})
        for estado, nomes in L["blocos"].items():
            for x in nomes:
                pid = mapa.get(x["nome"])
                k = chave(x["nome"])
                e = "licenca_com_suplente" if estado == "licenca" and i in lic_sup.get(k, ()) else estado
                presente_em[k].add(i)
                if pid is None:
                    sem[x["nome"]][e] += 1
                    continue
                por[pid][e] += 1
                partidos[pid][norm(PE_SIGLA_LISTA.get((x["partido"] or "").upper(), x["partido"]))] += 1
                cat_de[pid][i] = e
    ok = {i for i, c in enumerate(controles) if c["ok"]}
    pessoas = {}
    for pid, ct in por.items():
        fora_lista = [i for i in range(len(com_lista)) if i not in presente_em[pid]]
        fl = sum(1 for i in fora_lista if i in ok)            # lista que fecha sem o nome: cadeira com outra pessoa
        sr = len(fora_lista) - fl                             # lista com problema sem o nome: sem registro
        for i in fora_lista:
            cat_de[pid][i] = "fora_da_lista" if i in ok else "sem_registro"
        ls = ct.get("licenca_com_suplente", 0)
        b = {"sessoes_da_casa": len(com_lista), "sessoes": len(com_lista) - fl - ls,
             "presente": ct.get("presente", 0), "falta": ct.get("falta", 0),
             "justificada": ct.get("missao_autorizada", 0) + ct.get("licenca", 0),
             "missao_autorizada": ct.get("missao_autorizada", 0), "licenca": ct.get("licenca", 0),
             "sem_registro": sr, "fora_do_exercicio": fl + ls,
             "fora_do_exercicio_detalhe": {"fora_da_lista": fl, "licenca_com_suplente": ls},
             "sessoes_sem_lista": len(sem_lista)}
        b.update(sessoes_e_provas({c: [(com_lista[i]["data"], PE_FREQ.format(n=com_lista[i]["frequencia"]))
                                       for i in sorted(ix)] for c, ix in _inverter(cat_de[pid]).items()},
                                  PE_JUNTAS))
        outros = {k: v for k, v in ct.items() if k.startswith("desconhecido")}
        if outros:
            b["outros"] = outros                      # bloco desconhecido: dentro de sessoes, fora das categorias
        pessoas[pid] = b
    diag = {"reunioes_no_indice": len(reunioes), "por_tipo": dict(Counter(r["tipo"] for r in reunioes)),
            "deliberativas": len(delib), "deliberativas_com_lista": len(com_lista), "sessoes_sem_lista": len(sem_lista),
            "sem_lista": [f"{r['data']} {r['tipo']} {r['numero']}" for r in sem_lista][:60],
            "listas_ok": sum(1 for c in controles if c["ok"]),
            "listas_com_problema": [c for c in controles if not c["ok"]][:40],
            "primeira": min((r["data"] for r in com_lista), default=None),
            "ultima": max((r["data"] for r in com_lista), default=None),
            "mais_de_um_partido_nas_listas": {pid: dict(v) for pid, v in partidos.items() if len(v) > 1},
            "exercicio": dex}
    return pessoas, {k: dict(v) for k, v in sem.items()}, diag


# A ALEPE abrevia algumas siglas na lista de frequência (medido nas listas de 2026); equivalência escrita.
PE_SIGLA_LISTA = {"REPUBL": "Republicanos", "PODE": "Podemos", "SOLID": "Solidariedade", "CIDAD": "Cidadania"}


def _partido_equivalente(lista: str | None, cad: str | None) -> bool:
    if lista is None or cad is None:
        return False
    if norm(lista) == norm(cad):
        return True
    ex = PE_SIGLA_LISTA.get(lista.upper())
    return ex is not None and norm(ex) == norm(cad)


PE_TIPO_SIGLA = {"PROJETO DE LEI ORDINÁRIA": "PLO", "PROJETO DE LEI COMPLEMENTAR": "PLC",
                 "PROPOSTA DE EMENDA A CONSTITUIÇÃO": "PEC", "PROJETO DE RESOLUÇÃO": "PR",
                 "PROJETO DE DECRETO LEGISLATIVO": "PDL"}


# Endereço de uma proposição na API da ALEPE: o que o portal de proposições da casa (proposicoes.alepe.pe.gov.br) pede
# para mostrar o detalhe (código main.js, 12/11/2026): .../projetos/?docid=<docid>&tipoprop=<p|r|i>, para os três
# tipos; docid é único (número/ano repete: indicacoes 8501/2025 tem dois itens). Conferido com GET em 12/11/2026.
PE_TIPOPROP = {"projetos": "p", "requerimentos": "r", "indicacoes": "i"}


def pe_url_item(it: dict) -> str:
    if it.get("docid"):
        return f"{AA.PE_API}/projetos/?" + urllib.parse.urlencode({"docid": it["docid"], "tipoprop": PE_TIPOPROP[it["tipo_endpoint"]]})
    return AA.pe_url_detalhe(it["tipo_endpoint"], it["numero"], it["ano"])


def pe_autoria(itens: list[dict], por_nome: dict[str, str], desde: str, ate: str) -> tuple[dict, dict, dict]:
    pessoas = defaultdict(lambda: {"total": 0, "primeiro_autor": 0, "por_tipo": Counter(), "ids": [], "url_por_id": {},
                                   "_ult": ("", None), "justificativas_de_ausencia": bloco_justificativas()})
    sem = defaultdict(Counter)
    fora, sem_data, sem_autor, just = 0, 0, 0, 0
    for it in itens:
        d = it.get("data_publicacao")
        if not d:
            sem_data += 1
            continue
        if not (desde <= d <= ate):
            fora += 1
            continue
        if not it.get("autores"):
            sem_autor += 1
            continue
        if it["tipo_endpoint"] == "projetos":
            tipo = PE_TIPO_SIGLA.get((it.get("tipo") or "").strip().upper(), (it.get("tipo") or "PROJETO").strip().upper())
        else:
            tipo = {"requerimentos": "REQ", "indicacoes": "IND"}[it["tipo_endpoint"]]
        chave = f"{it['tipo_endpoint']}/{it['ano']}/{it['numero']}"
        regra = e_justificativa_ausencia(it.get("ementa"), tipo=tipo)
        just += bool(regra)
        for i, a in enumerate(it["autores"]):
            if (a.get("tipo") or "").upper() != "DEPUTADO":
                continue
            pid = por_nome.get(a.get("nome"))
            if pid is None:
                sem[a.get("nome")][tipo] += 1
                continue
            b = pessoas[pid]
            if regra:
                j = b["justificativas_de_ausencia"]
                j["total"] += 1
                j["por_tipo"][tipo] += 1
                j["regra"][regra] += 1
                j["ids"].append(chave)
                j["url_por_id"][chave] = pe_url_item(it)
                continue
            b["total"] += 1
            b["primeiro_autor"] += (i == 0)
            b["por_tipo"][tipo] += 1
            b["ids"].append(chave)
            b["url_por_id"][chave] = pe_url_item(it)
            if (d, chave) > b["_ult"]:
                b["_ult"] = (d, chave)
    out = {}
    for pid, b in pessoas.items():
        ult = b.pop("_ult")
        out[pid] = {**b, "por_tipo": dict(b["por_tipo"]), "prova": b["url_por_id"].get(ult[1]),
                    "justificativas_de_ausencia": fechar_justificativas(b["justificativas_de_ausencia"])}
    diag = {"itens": len(itens), "fora_da_janela": fora, "sem_data_publicacao": sem_data, "sem_autor": sem_autor,
            "justificativas_de_ausencia_na_janela": just}
    return out, {k: dict(v) for k, v in sem.items()}, diag


def autoria_vazia() -> dict:
    return {"total": 0, "primeiro_autor": 0, "por_tipo": {}, "ids": [], "url_por_id": {}, "prova": None,
            "justificativas_de_ausencia": fechar_justificativas(bloco_justificativas())}


def gerar_pe(estadual: dict, cache: Path, acervo: Path, desde: str = DESDE, ate: str | None = None) -> dict:
    ate = ate or hoje()
    cad = pe_cadastro()
    by = pe_ligacao(estadual, cad)
    out = esqueleto("PE", {
        "presenca": "https://www.alepe.pe.gov.br/reunioes/",
        "autoria": "https://dadosabertos.alepe.pe.gov.br/",
    }, {
        "presenca": ("sessão da casa = reunião ORDINÁRIA ou EXTRAORDINÁRIA do índice de reuniões da ALEPE com lista de "
                     "frequência publicada (solenes fora); sessoes_da_casa = todas elas; sessoes (denominador) = as "
                     "sessões da casa em que a pessoa estava em exercício; fora_do_exercicio = sessoes_da_casa - sessoes, "
                     "com o detalhe em fora_do_exercicio_detalhe: fora_da_lista = lista que fecha (conferência abaixo) "
                     "sem o nome, ou seja, a cadeira com outra pessoa; licenca_com_suplente = no bloco 'Deputados "
                     "Licenciados' com suplente em exercício na mesma lista. A lista não diz qual suplente cobre qual "
                     "licenciado: o par sai da coincidência das datas (a corrida de listas consecutivas em licença do "
                     "titular começa na lista em que começa a corrida de presença de uma única outra pessoa, e as duas "
                     "acabam juntas, ou o titular não volta mais e o suplente fica na vaga), e cada lista é conferida "
                     "contra o quadro: nº de licenciados com suplente = total do quadro - 49; lista que não fecha não "
                     "tira ninguém do exercício (a licença fica em licenca) e vai para diagnostico.presenca.exercicio. O "
                     "cadastro (dados/cadastros/al-pe.json) dá só quem é a pessoa: não marca suplente para 48 dos 49. "
                     "Em exercício: presente = bloco 'Deputados Presentes'; falta = bloco 'DEPUTADOS FALTOSOS'; "
                     "justificada = missão autorizada + licença sem suplente (as duas listas próprias da ALEPE, que não "
                     "as chama de falta), com o detalhe em missao_autorizada e licenca; sem_registro = lista com "
                     "problema na conferência sem o nome; presente + falta + justificada + sem_registro = sessoes; "
                     "sessoes + fora_do_exercicio = sessoes_da_casa. Cada lista é conferida: nomes de cada bloco = total "
                     "do bloco = linha do quadro de totais, soma = total do quadro, e o total só passa de 49 até o "
                     "número de licenciados (a ALEPE lista o licenciado e o suplente). Em sem_cadastro, "
                     "licenca_com_suplente vem separado de licenca pela mesma regra"),
        "autoria": ("proposições (projetos, requerimentos, indicações) com data de publicação na janela, listadas pela "
                    "API da ALEPE; total = vezes em que a pessoa aparece como autor do tipo DEPUTADO; primeiro_autor = "
                    "primeira na ordem publicada; ids = tipo/ano/número, url_por_id = o XML da proposição na API "
                    "(mostra os autores); prova = o XML da proposição mais recente dela: a ALEPE publica a lista por "
                    "autor só no portal de proposições, montada no navegador (o HTML sem script não mostra a lista), "
                    "e a página do perfil (pagina_pessoa) liga a essa lista. Justificativa de ausência: "
                    + REGRA_JUSTIFICATIVAS + " (na ALEPE, nenhum caso na janela: a casa registra missão e licença nas "
                    "próprias listas de frequência)"),
    })
    out["fontes_detalhe"] = {
        "presenca": ("índice de reuniões por dia em www.alepe.pe.gov.br/reunioes/?field-filter-data=dd/mm/aaaa e uma "
                     "lista de frequência por reunião em www.alepe.pe.gov.br/frequencia/?docid=N; cada sessão de cada "
                     "pessoa tem o endereço em presenca.sessoes_por_categoria"),
        "autoria": ("listas por tipo e ano em dadosabertos.alepe.pe.gov.br/api/v1/proposicoes/TIPO/?ano=AAAA (TIPO = "
                    "projetos, requerimentos, indicacoes); cada proposição tem o endereço em autoria.url_por_id")}
    out["ligacao_ids"] = ("id = uf-slug(nome) do estadual.json (que para PE vem de dados/cadastros/al-pe.json). A "
                          "grafia do sistema da ALEPE (listas de frequência e autores da API) liga a uma pessoa quando, "
                          "sem acento e sem caixa, bate com um único nome do cadastro e o partido impresso na lista de "
                          "frequência mais recente é o do cadastro (2ª chave). As linhas da lista não trazem id (a classe "
                          ".dep<n> e o menu /parlamentar/<slug> da página são a lista do site no dia da leitura, com o "
                          "nome de hoje); grafia que a ALEPE trocou no meio da janela liga só por entrada escrita em "
                          "PE_GRAFIA_ANTERIOR, presa ao slug do perfil e com prova, conferida nas listas a cada build "
                          "(nunca na mesma lista que a grafia atual, toda antes dela, mesmo partido). Trava: grafia de "
                          "sem_cadastro cujas listas são exatamente as que faltam a uma pessoa do cadastro para completar "
                          "as dela para o build. A autoria usa só grafias assim ligadas, letra a letra; grafia de autor "
                          "que não aparece nas listas vai para sem_cadastro.")
    # presença
    reunioes, _, faltam = pe_ler_cache(cache, desde, ate)
    slug = pe_por_slug(estadual, cad)
    mapa, prob = pe_nomes_sistema(reunioes, by, anteriores=PE_GRAFIA_ANTERIOR, por_slug=slug)
    trava = [t for t in pe_trava_particao(reunioes, mapa) if (t["grafia"], t["pessoa"]) not in PE_PESSOAS_DISTINTAS]
    if trava:
        raise ValueError(f"PE: grafia sem cadastro completa a partição de pessoa do cadastro (grafia trocada não ligada?): "
                         f"{trava}. Prove e escreva em PE_GRAFIA_ANTERIOR ou PE_PESSOAS_DISTINTAS.")
    out["diagnostico"]["ligacao"] = {"grafias_ligadas": len(mapa), "pessoas_ligadas": len(set(mapa.values())),
                                     "grafias_anteriores": {g: {"pessoa": mapa[g], **pe_conferir_anterior(
                                         _listas(reunioes), g, *slug[e["cadastro"]], mapa), "prova": e["prova"]}
                                         for g, e in PE_GRAFIA_ANTERIOR.items() if g in mapa},
                                     "trava_particao": "nenhum caso",
                                     "grafias_sem_ligacao": prob,
                                     "grafia_diferente_do_cadastro": sorted(n for n in mapa if n not in cad_nomes(cad))}
    if reunioes or not faltam:
        pres, sem_p, diag = pe_presenca(reunioes, mapa)
        diag["dias_da_janela"] = len(list(_dias(desde, ate)))
        diag["dias_sem_indice_no_cache"] = len(faltam)
        out["diagnostico"]["presenca"] = diag
        if faltam:
            out["etapas_incompletas"] = {"presenca": f"{len(faltam)} dias da janela sem índice lido (de {faltam[0]} a {faltam[-1]})"}
            out["nao_coletado"].append("presenca")
        else:
            for pid, b in pres.items():
                out["pessoas"].setdefault(pid, {})["presenca"] = b
            for nome, ct in sem_p.items():
                out["sem_cadastro"]["registros"].setdefault(nome, {})["presenca"] = ct
    else:
        out["nao_coletado"].append("presenca")
    # autoria
    itens_p = acervo / "PE" / "itens.json"
    if itens_p.exists():
        itens = json.loads(itens_p.read_text(encoding="utf-8"))["itens"]
        aut, sem_a, diag = pe_autoria(itens, mapa, desde, ate)
        out["diagnostico"]["autoria"] = diag
        perfil = {d["id_portal"]: d.get("u") for d in deputados(estadual, "PE")}
        for pid, b in aut.items():
            out["pessoas"].setdefault(pid, {})["autoria"] = {**b, "pagina_pessoa": perfil.get(pid)}
        for nome, ct in sem_a.items():
            out["sem_cadastro"]["registros"].setdefault(nome, {})["autoria"] = ct
        # quem tem grafia ligada e não aparece como autor: 0 verificado (a lista foi lida inteira)
        for pid in set(mapa.values()):
            if pid not in aut:
                out["pessoas"].setdefault(pid, {})["autoria"] = {**autoria_vazia(), "pagina_pessoa": perfil.get(pid)}
    # relatoria e votos
    rel = pe_relatoria_acervo(acervo)
    out["diagnostico"]["relatoria"] = rel
    out["nao_coletado"].append("relatoria")
    out["nao_achado"] = {"relatoria": (
        "a API de proposições publica os pareceres (comissão, data, tipo e texto), mas o XSD do projeto "
        "(https://dadosabertos.alepe.pe.gov.br/api/xsds/get.php?arquivo=ProjetoXML.xsd) não tem elemento de relator, "
        f"e o nome do relator não aparece no texto: {rel['com_nome_de_relator']} de {rel['pareceres']} pareceres "
        f"lidos (de {rel['proposicoes_lidas']} proposições com tramitação em disco). O portal de proposições da casa "
        "(https://proposicoes.alepe.pe.gov.br/, para onde o site redireciona) lê o mesmo XML da API e mostra só "
        "comissão, data, tipo, relatório, parecer e conclusão (código main.29724183.js, 12/11/2026). Não verificado: o "
        "Diário Oficial (assinaturas dos pareceres); não achado não é prova de que a ALEPE não publique"),
        "votos": ("voto por deputado: não há seção de votação no site nem recurso de votação na API de "
                                   "dados abertos (levantamento de 11/11/2026); "
                                   "não achado não é prova de que a ALEPE não publique")}
    out["nao_coletado"].append("votos")
    return finalizar(out)


_RE_RELATOR_NOME = re.compile(r"[Rr]elator[a]?\s*:\s*Deputad[oa]\s+\S|Deputad[oa]\s+[^,.;]{3,40},\s*[Rr]elator|"
                              r"[Rr]elatoria\s+d[oa]\s+Deputad[oa]\s+\S")


def pe_relatoria_acervo(acervo: Path) -> dict:
    """Procura relator nominal nos pareceres que a API publica (acervo de assembleias_api.py pe proposicoes)."""
    import xml.etree.ElementTree as ET
    n_prop, n_par, com_nome, exemplos = 0, 0, 0, []
    for f in sorted((acervo / "PE" / "proposicoes").glob("*/*/*.xml.gz")):
        n_prop += 1
        r = ET.fromstring(ler_bytes(f))
        for p in r.iter("parecer"):
            n_par += 1
            txt = " ".join((p.findtext(t) or "") for t in ("relatorio", "parecerRelator", "conclusao", "discussao"))
            m = _RE_RELATOR_NOME.search(txt)
            if m:
                com_nome += 1
                exemplos.append(m.group(0)[:80])
    return {"proposicoes_lidas": n_prop, "pareceres": n_par, "com_nome_de_relator": com_nome, "exemplos": exemplos[:5],
            "regra_de_busca": _RE_RELATOR_NOME.pattern}


# ---------------------------------------------------------------------------------------------------------------
# RN: ALRN (API do portal da transparência legislativa). Presença, proposições e votos: acervo de
# coleta/assembleias_api.py (dados/assembleias/RN). Relatoria: `comissao[].relator` das listas de processo, ligado ao
# id pela tabela `entidade-base/relator` (id + nome, publicada pela própria ALRN), e conferido contra o filtro
# `processo?relator=<id>`.

RN_HOST = "api-transparencialegislativa.al.rn.leg.br"
RN_RELATORES = AA.RN_API + "/entidade-base/relator"
RN_POR_RELATOR = AA.RN_API + "/processo?relator={id}&tamanhoPagina=500&pagina={p}"
CAMPOS_FORA = AA.CAMPOS_PESSOAIS | {"assessor"}


def sem_pessoal(x: Any) -> Any:
    if isinstance(x, dict):
        return {k: sem_pessoal(v) for k, v in x.items() if k not in CAMPOS_FORA}
    if isinstance(x, list):
        return [sem_pessoal(v) for v in x]
    return x


def coletar_rn_relatoria(cli, cache: Path, prazo: float) -> dict:
    base = cache / "rn"
    rel: dict = {"relatores": 0, "paginas_novas": 0, "erros": {}}
    p = base / "relatores.json"
    if not p.exists():
        corpo, _ = cli.get(RN_RELATORES)
        AA.gravar_json(p, {"fonte": RN_RELATORES, "sha256": AA.sha256(corpo), "coletado_em": AA.agora(),
                           "dados": sem_pessoal(json.loads(corpo))})
    tab = json.loads(p.read_text(encoding="utf-8"))["dados"]["dados"]
    rel["relatores"] = len(tab)
    for r in tab:
        pag = 0
        while True:
            if time.monotonic() > prazo:
                rel["parou"] = "prazo"
                break
            q = base / "por_relator" / f"{r['id']}-p{pag}.json.gz"
            if not q.exists():
                url = RN_POR_RELATOR.format(id=r["id"], p=pag)
                try:
                    corpo, _ = cli.get(url)
                    j = sem_pessoal(json.loads(corpo))
                except AA.Bloqueio:
                    raise
                except (AA.ErroFonte, ValueError) as e:
                    rel["erros"][f"{r['id']}-p{pag}"] = str(e)[:200]
                    break
                AA.gravar_gz(q, json.dumps({"fonte": url, "sha256": AA.sha256(corpo), "coletado_em": AA.agora(), **j},
                                           ensure_ascii=False).encode())
                rel["paginas_novas"] += 1
            j = ler_json(q)
            vistos = (pag + 1) * 500
            if not j.get("dados") or vistos >= (j.get("total") or 0):
                break
            pag += 1
        if rel.get("parou"):
            break
    rel["requisicoes"] = cli.requisicoes
    rel["robots"] = cli.robots_estado
    return rel


def rn_cadastro() -> dict:
    return json.loads((CADASTROS / "al-rn.json").read_text(encoding="utf-8"))


def rn_ligacao(estadual: dict, cad: dict) -> dict[str, str]:
    """id da API da ALRN -> id do portal, sem nome: cada membro do cadastro al-rn.json tem o id da API e o link do
    perfil no site (`u`, /deputado/<id do site>/...); o id do site leva ao id do portal por
    cadastro_estadual.mapa() (que liga o estadual.json pelo mesmo link)."""
    m = CE.mapa(estadual, "RN").get("RN", {"oficial": {}})["oficial"]
    out, falta = {}, []
    for x in cad["membros"]:
        pid = m.get(CE.id_oficial(x.get("u")))
        if pid is None:
            falta.append(str(x["id"]))
        else:
            out[str(x["id"])] = pid
    if falta:
        raise ValueError(f"RN: membros de al-rn.json sem ligação pelo link do perfil: {falta}")
    if len(set(out.values())) != len(out):
        raise ValueError("RN: dois ids da API para o mesmo id do portal")
    return out


def rn_presenca(pres: list[dict], liga: dict[str, str], desde: str, ate: str,
                sem_lista: int | None = None) -> tuple[dict, dict, dict]:
    """`sem_lista`: sessões de plenário realizadas na janela (reunioes.json) sem lista em disco."""
    pres = [p for p in pres if p["data"] and desde <= p["data"] <= ate]
    por = defaultdict(Counter)
    sem = defaultdict(Counter)
    cats = defaultdict(lambda: defaultdict(list))          # pid -> categoria -> [(data, lista da sessão)]
    nome_cat = {"ausencia_justificada": "justificada"}
    for s in sorted(pres, key=lambda s: s["inicio"] or ""):
        for r in s["registros"]:
            pid = liga.get(r["id"])
            if pid is None:
                sem[r["id"]][r["estado"]] += 1
                continue
            por[pid][r["estado"]] += 1
            cats[pid][nome_cat.get(r["estado"], r["estado"])].append((s["data"], s["fonte"]))
    pessoas = {}
    for pid, ct in por.items():
        n = sum(ct.values())
        b = {"sessoes": n, "presente": ct.get("presente", 0), "falta": None,
             "justificada": ct.get("ausencia_justificada", 0), "sem_registro": ct.get("sem_registro", 0),
             "sessoes_sem_lista": sem_lista, **sessoes_e_provas(dict(cats[pid]))}
        outros = {k: v for k, v in ct.items() if k.startswith("desconhecido")}
        if outros:
            b["outros"] = outros
        pessoas[pid] = b
    diag = {"sessoes_com_lista": len(pres), "por_tipo": dict(Counter(p["tipo"] for p in pres)),
            "primeira": min((p["data"] for p in pres), default=None), "ultima": max((p["data"] for p in pres), default=None),
            "registros": sum(len(p["registros"]) for p in pres),
            "sessoes_com_24": sum(1 for p in pres if len(p["registros"]) == 24)}
    return pessoas, {k: dict(v) for k, v in sem.items()}, diag


def rn_listas(acervo: Path) -> list[dict]:
    out = {}
    for p in sorted((acervo / "RN" / "listas").glob("processo-*.json.gz")):
        for x in ler_json(p)["dados"]:
            out[x["id"]] = x
    return list(out.values())


RN_PROCESSO = AA.RN_API + "/processo/{id}"
# Lista oficial das proposições de uma pessoa: o filtro que a página /parlamentar/<id> do portal da ALRN usa
# (bundle.js, 12/11/2026), pelo id da INICIATIVA (iniciativa.id, não o id do parlamentar). Conferido com GET para uma
# iniciativa: o total devolvido é o mesmo do disco.
RN_LISTA_AUTOR = AA.RN_API + "/processo?iniciativa={ini}&dataInicio={desde}&pagina=0&tamanhoPagina=500"


def rn_autoria(itens: list[dict], liga: dict[str, str], desde: str, ate: str) -> tuple[dict, dict, dict]:
    pessoas = defaultdict(lambda: {"total": 0, "primeiro_autor": 0, "por_tipo": Counter(), "ids": [], "url_por_id": {},
                                   "_ult": ("", None), "_ini": set(),
                                   "justificativas_de_ausencia": bloco_justificativas()})
    sem = defaultdict(Counter)
    fora, orgao, just = 0, 0, 0
    for x in itens:
        d = AA.data_rn(x.get("dataEntrada"))
        if not d or not (desde <= d <= ate):
            fora += 1
            continue
        ini = x.get("iniciativa") or {}
        par = ini.get("parlamentar") or {}
        if ini.get("tipo") != "PARLAMENTAR" or par.get("id") is None:
            orgao += 1
            continue
        t = ((x.get("propositura") or {}).get("tipo") or {})
        sigla = (t.get("sigla") or "").strip() or (t.get("descricao") or "SEM SIGLA").strip().upper()
        pid = liga.get(str(par["id"]))
        if pid is None:
            sem[str(par["id"])][sigla] += 1
            continue
        b = pessoas[pid]
        if ini.get("id") is not None:
            b["_ini"].add(ini["id"])
        i = str(x["id"])
        regra = e_justificativa_ausencia(x.get("ementa"), tipo=sigla)
        if regra:
            just += 1
            j = b["justificativas_de_ausencia"]
            j["total"] += 1
            j["por_tipo"][sigla] += 1
            j["regra"][regra] += 1
            j["ids"].append(i)
            j["url_por_id"][i] = RN_PROCESSO.format(id=i)
            continue
        b["total"] += 1
        b["primeiro_autor"] += 1
        b["por_tipo"][sigla] += 1
        b["ids"].append(i)
        b["url_por_id"][i] = RN_PROCESSO.format(id=i)
        if (x.get("dataEntrada") or "", i) > b["_ult"]:
            b["_ult"] = (x.get("dataEntrada") or "", i)
    out = {}
    for pid, b in pessoas.items():
        ult, ini = b.pop("_ult"), b.pop("_ini")
        # lista oficial da pessoa só quando a iniciativa dela é um id só (dois ids: não se sabe qual a página usa)
        lista = RN_LISTA_AUTOR.format(ini=next(iter(ini)), desde=desde) if len(ini) == 1 else None
        out[pid] = {**b, "por_tipo": dict(b["por_tipo"]), "lista_pessoa": lista,
                    "prova": lista or b["url_por_id"].get(ult[1]),
                    "prova_item": b["url_por_id"].get(ult[1]),
                    "justificativas_de_ausencia": fechar_justificativas(b["justificativas_de_ausencia"])}
    return out, {k: dict(v) for k, v in sem.items()}, {"processos": len(itens), "fora_da_janela": fora,
                                                       "iniciativa_de_orgao": orgao,
                                                       "justificativas_de_ausencia_na_janela": just}


def rn_relatoria(itens: list[dict], relatores: list[dict], por_filtro: dict[str, set[int]] | None,
                 liga: dict[str, str], desde: str, ate: str,
                 designacoes: dict[int, set[str]] | None = None,
                 tramitacao: dict[int, dict[str, dict]] | None = None) -> tuple[dict, dict, dict]:
    """Relatoria = par (processo, comissão) em que a pessoa é o relator publicado na distribuição do processo.
    O nome do relator liga ao id pela tabela de relatores da ALRN (descrição exata); nome ambíguo ou ausente da
    tabela não liga. `por_filtro`: id -> processos devolvidos por processo?relator=<id> (conferência).
    `tramitacao` (rn_tramitacao_comissoes): por par, se a comissão já deliberou (encerrada) ou não (em_curso), e se
    houve redistribuição antes do relator atual. Quem foi redistribuído para fora não aparece: a ALRN não publica o
    relator anterior (nem no evento, nem na distribuição), então `substituido` é null."""
    nome_id = defaultdict(set)
    for r in relatores:
        nome_id[" ".join((r.get("descricao") or "").split())].add(str(r["id"]))
    pessoas = defaultdict(lambda: {"total": 0, "tipo_contagem": "designacao", "so_relator_atual": True,
                                   "encerrada": 0, "em_curso": 0, "sem_tramitacao": 0,
                                   "pares_com_redistribuicao_anterior": 0, "substituido": None,
                                   "por_orgao": Counter(), "ids": [], "url_por_id": {}, "_ult": ("", None)})
    sem = defaultdict(Counter)
    ambiguo, fora, pares = Counter(), 0, 0
    do_disco = defaultdict(set)
    for x in itens:
        d = AA.data_rn(x.get("dataEntrada"))
        if not d or not (desde <= d <= ate):
            fora += 1
            continue
        for c in x.get("comissao") or []:
            nome = " ".join((c.get("relator") or "").split())
            if not nome:
                continue
            pares += 1
            ids = nome_id.get(nome, set())
            if len(ids) > 1:
                ambiguo[nome] += 1
                continue
            if not ids:
                sem[nome][c.get("sigla") or "?"] += 1
                continue
            i = next(iter(ids))
            do_disco[i].add(x["id"])
            pid = liga.get(i)
            if pid is None:
                sem[nome][c.get("sigla") or "?"] += 1
                continue
            b = pessoas[pid]
            b["total"] += 1
            b["por_orgao"][c.get("sigla") or "?"] += 1
            k_ = f"{x['id']}:{c.get('sigla')}"
            b["ids"].append(k_)
            b["url_por_id"][k_] = RN_PROCESSO.format(id=x["id"])
            if (x.get("dataEntrada") or "", k_) > b["_ult"]:
                b["_ult"] = (x.get("dataEntrada") or "", k_)
            t = (tramitacao or {}).get(x["id"])
            if t is None:
                b["sem_tramitacao"] += 1
            else:
                tc = t.get(c.get("sigla"), {})
                b["encerrada" if tc.get("deliberacao") else "em_curso"] += 1
                b["pares_com_redistribuicao_anterior"] += bool(tc.get("redistribuicao"))
    out = {}
    for pid, b in pessoas.items():
        ult = b.pop("_ult")
        # prova: o processo de entrada mais recente em que ela é a relatora publicada (a ALRN não publica lista de
        # relatoria por pessoa que cubra a janela: o filtro processo?relator= para em 2024)
        out[pid] = {**b, "por_orgao": dict(b["por_orgao"]), "prova": b["url_por_id"].get(ult[1])}
    if tramitacao is None:
        for b in out.values():
            for k in ("encerrada", "em_curso", "sem_tramitacao", "pares_com_redistribuicao_anterior"):
                b[k] = None
    conf = None
    if por_filtro is not None:
        # O filtro processo?relator=<id> foi conferido em 12/11/2026 e só devolve processos até 2024: não cobre a
        # janela. Fica a contagem, para que a conferência volte a valer se a ALRN atualizar o filtro.
        janela = {x["id"] for x in itens if desde <= (AA.data_rn(x.get("dataEntrada")) or "") <= ate}
        a = {(i, p) for i, ps in do_disco.items() for p in ps}
        b = {(i, p) for i, ps in por_filtro.items() for p in ps if p in janela}
        conf = {"processos_devolvidos_pelo_filtro": sum(len(v) for v in por_filtro.values()),
                "do_filtro_na_janela": len(b), "da_lista_na_janela": len(a), "nos_dois": len(a & b)}
    diag = {"pares_processo_comissao_com_relator": pares, "fora_da_janela": fora,
            "nome_ambiguo_na_tabela": dict(ambiguo), "conferencia_filtro_relator": conf}
    if tramitacao is not None:
        jan = [x["id"] for x in itens if desde <= (AA.data_rn(x.get("dataEntrada")) or "") <= ate]
        tt = Counter()
        for i in jan:
            for sig, tc in (tramitacao.get(i) or {}).items():
                tt["designacoes_na_janela"] += tc.get("designacao", 0)
                tt["redistribuicoes_na_janela"] += tc.get("redistribuicao", 0)
        diag["tramitacao"] = {**{k: tt.get(k, 0) for k in ("designacoes_na_janela", "redistribuicoes_na_janela")},
                              "processos_da_janela": len(jan),
                              "processos_sem_tramitacao": sum(1 for i in jan if i not in tramitacao),
                              "relator_anterior_identificavel": 0,
                              "por_que": ("o evento de tramitação 'Redistribuição a outra relatoria' não traz o nome nem "
                                          "o id do relator (campos: id, observacao, linkDOE, origem, situacaoProcesso; "
                                          "observacao vazia em todos os eventos de designação/redistribuição lidos) e a "
                                          "distribuição do processo só publica o relator atual")}
    if designacoes is not None:
        ct = Counter()
        for x in itens:
            if not (desde <= (AA.data_rn(x.get("dataEntrada")) or "") <= ate):
                continue
            for c in x.get("comissao") or []:
                tem = c.get("sigla") in designacoes.get(x["id"], set())
                if (c.get("relator") or "").strip():
                    ct["com_relator_e_evento_de_designacao" if tem else "com_relator_sem_evento_de_designacao"] += 1
                elif tem:
                    ct["evento_de_designacao_sem_relator_publicado"] += 1
        diag["conferencia_tramitacao"] = dict(ct)
    return out, {k: dict(v) for k, v in sem.items()}, diag


RN_DESIGNACAO = ("Relator designado", "Redistribuição a outra relatoria")
RN_DELIBERACAO = ("Matéria aprovada", "Matéria rejeitada", "Matéria prejudicada")


def rn_tramitacao_comissoes(eventos: dict[int, list[dict]]) -> dict[int, dict[str, dict]]:
    """processo -> sigla da comissão -> {designacao, redistribuicao, deliberacao}: contagem dos eventos da
    tramitação com origem na comissão."""
    out: dict[int, dict[str, dict]] = {}
    for pid, evs in eventos.items():
        por = defaultdict(lambda: {"designacao": 0, "redistribuicao": 0, "deliberacao": 0})
        for e in evs:
            sig = ((((e.get("origem") or {}).get("setor") or {}).get("comissao")) or {}).get("sigla")
            if not sig:
                continue
            nome = ((e.get("situacaoProcesso") or {}).get("nome") or "").strip()
            if nome.startswith(RN_DESIGNACAO[0]):
                por[sig]["designacao"] += 1
            elif nome.startswith(RN_DESIGNACAO[1]):
                por[sig]["redistribuicao"] += 1
            elif nome.startswith(RN_DELIBERACAO):
                por[sig]["deliberacao"] += 1
            else:
                por[sig]           # comissão com tramitação, sem evento das três classes
        out[pid] = {k: dict(v) for k, v in por.items()}
    return out


def rn_tramitacao_disco(acervo: Path) -> dict[int, list[dict]]:
    return {int(f.name.split(".")[0]): ler_json(f) for f in (acervo / "RN" / "processos").glob("*.tramitacao.json.gz")}


def rn_designacoes(acervo: Path) -> dict[int, set[str]]:
    """processo -> siglas das comissões em que a tramitação registra designação/redistribuição de relator."""
    out = defaultdict(set)
    for f in (acervo / "RN" / "processos").glob("*.tramitacao.json.gz"):
        pid = int(f.name.split(".")[0])
        for e in ler_json(f):
            nome = (e.get("situacaoProcesso") or {}).get("nome") or ""
            if nome.startswith(RN_DESIGNACAO):
                sig = ((((e.get("origem") or {}).get("setor") or {}).get("comissao")) or {}).get("sigla")
                out[pid].add(sig)
    return dict(out)


def rn_por_filtro_disco(cache: Path) -> dict[str, set[int]] | None:
    base = cache / "rn" / "por_relator"
    if not base.exists():
        return None
    out = defaultdict(set)
    for p in base.glob("*-p*.json.gz"):
        i = p.name.split("-p")[0]
        out[i] |= {x["id"] for x in ler_json(p).get("dados") or []}
    return dict(out)


def rn_completo_filtro(cache: Path) -> bool:
    p = cache / "rn" / "relatores.json"
    if not p.exists():
        return False
    tab = json.loads(p.read_text(encoding="utf-8"))["dados"]["dados"]
    for r in tab:
        pag = 0
        while True:
            q = cache / "rn" / "por_relator" / f"{r['id']}-p{pag}.json.gz"
            if not q.exists():
                return False
            j = ler_json(q)
            if not j.get("dados") or (pag + 1) * 500 >= (j.get("total") or 0):
                break
            pag += 1
    return True


def rn_votos(acervo: Path, liga: dict[str, str], desde: str, ate: str) -> tuple[dict, dict, dict]:
    """Votações nominais de plenário que vão ao portal (mesma seleção de coleta/estadual/portal_api.py: conferência
    e veto de assembleias_api.py). Para cada uma e cada pessoa: votou; senão, presente na lista da sessão (não votou
    presente); senão, ausência justificada (ausente_justificado) ou evento nulo (sem_registro). `ausente` (ausência
    sem justificativa, como no Senado) é null: a ALRN não marca falta."""
    base = acervo / "RN"
    regs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((base / "votos").glob("*/[0-9]*.json"))]
    regs = [g for g in regs if g.get("data") and desde <= g["data"] <= ate]
    pres = AA._presenca_disco(base)
    sel, vet = [], Counter()
    for g in regs:
        if not g["nominal"]:
            continue
        m = AA.veto_portal(AA.conferir_votacao(g, pres.get(g["reuniao"])))
        if m:
            vet["_total"] += 1
            vet.update(m)
        else:
            sel.append(g)
    pessoas = defaultdict(Counter)
    sem = defaultdict(Counter)
    ex = defaultdict(dict)        # pid -> categoria -> (data, votação, lista da sessão), a mais recente
    secretas = sum(1 for g in sel if g["tipo_votacao"] == "S")
    lista_sessao = {}
    for p_ in sorted((base / "presenca").glob("*.json")):
        j_ = json.loads(p_.read_text(encoding="utf-8"))
        lista_sessao[j_.get("reuniao")] = j_.get("fonte")
    for g in sorted(sel, key=lambda g: (g["data"], g.get("resultado_votacao_id") or 0)):
        votou = {v["id"] for v in g["votos"]}
        ses = {p["id"]: p["estado"] for p in pres[g["reuniao"]]}
        for i in set(ses) | votou:
            pid = liga.get(i)
            if i in votou:
                k = "votou"
            elif ses.get(i) == "presente":
                k = "nao_votou_presente"
            elif ses.get(i) == "ausencia_justificada":
                k = "ausente_justificado"
            else:
                k = "sem_registro"
            if pid is None:
                sem[i][k] += 1
            else:
                pessoas[pid][k] += 1
                # votação secreta não serve de prova: o extrato é da casa, mas a ficha não liga voto secreto
                if g["tipo_votacao"] != "S" and g.get("fonte"):
                    ex[pid][k] = (g["data"], g["fonte"], lista_sessao.get(g["reuniao"]))
    out = {}
    for pid, ct in pessoas.items():
        out[pid] = {"nominais_da_casa": sum(ct.values()), "votou": ct.get("votou", 0),
                    "nao_votou_presente": ct.get("nao_votou_presente", 0), "ausente": None,
                    "ausente_justificado": ct.get("ausente_justificado", 0), "sem_registro": ct.get("sem_registro", 0),
                    "prova": ex[pid].get("votou", (None, None))[1],
                    "provas": {k: v[1] for k, v in sorted(ex[pid].items())},
                    "provas_presenca": {k: v[2] for k, v in sorted(ex[pid].items()) if v[2]}}
        if secretas:
            out[pid]["secretas_so_participacao"] = secretas
    diag = {"votacoes_na_janela": len(regs), "nominais": sum(1 for g in regs if g["nominal"]),
            "nominais_usadas": len(sel), "secretas_usadas_so_participacao": secretas,
            "nominais_fora": vet.pop("_total", 0), "motivos_fora": dict(vet),
            "primeira": min((g["data"] for g in sel), default=None), "ultima": max((g["data"] for g in sel), default=None)}
    return out, {k: dict(v) for k, v in sem.items()}, diag


def gerar_rn(estadual: dict, cache: Path, acervo: Path, desde: str = DESDE, ate: str | None = None) -> dict:
    ate = ate or hoje()
    liga = rn_ligacao(estadual, rn_cadastro())
    out = esqueleto("RN", {
        "presenca": AA.RN_API + f"/reuniao?dataInicio={desde}&dataFim={ate}&tamanhoPagina=1000&pagina=0",
        "autoria": AA.RN_API + f"/processo?dataInicio={desde}&pagina=0&tamanhoPagina=500",
        "relatoria": RN_RELATORES,
        "votos": AA.RN_API + "/processo/ultimas-votacoes?pagina=0&tamanhoPagina=300",
    }, {
        "presenca": ("sessão = Sessão Plenária Ordinária, Extraordinária ou Extraordinária-Vetos realizada, com lista da "
                     "API; presente = evento 'presenca'; justificada = 'ausencia-justificada'; evento nulo = sem_registro "
                     "(a ALRN não marca falta, por isso 'falta' é null; votou implica 'presenca', conferido em 209 votações)"),
        "autoria": ("processos com data de entrada na janela cuja iniciativa é PARLAMENTAR, ligados pelo id do "
                    "parlamentar que a API publica; a ALRN publica um autor por processo (primeiro_autor = total); "
                    "emendas não entram (a lista não traz a data da emenda); url_por_id = o processo na API; prova = "
                    "lista_pessoa = a lista oficial dos processos dela na janela (o filtro processo?iniciativa= que a "
                    "página do parlamentar no portal da ALRN usa), que traz também as justificativas de ausência; "
                    "prova_item = o processo mais recente contado. Justificativa de ausência: " + REGRA_JUSTIFICATIVAS),
        "relatoria": ("tipo_contagem = designacao: par (processo, comissão) com data de entrada do processo na janela "
                      "em que a pessoa é o relator ATUAL publicado na distribuição (so_relator_atual = true); "
                      "redistribuição troca o relator e o anterior deixa de contar, porque a ALRN não publica quem era "
                      "(nem no evento de tramitação, nem na distribuição): substituido = null e o total da casa de "
                      "redistribuições está em diagnostico.relatoria.tramitacao; pares_com_redistribuicao_anterior = "
                      "pares da pessoa em que houve redistribuição antes dela; encerrada = a comissão já registrou "
                      "'Matéria aprovada/rejeitada/prejudicada' na tramitação; em_curso = ainda não; sem_tramitacao = "
                      "tramitação fora do disco; encerrada + em_curso + sem_tramitacao = total; "
                      "nome do relator ligado ao id pela tabela de relatores da ALRN; conferido contra os eventos "
                      "'Relator designado'/'Redistribuição a outra relatoria' da tramitação na mesma comissão (o filtro "
                      "processo?relator=<id> da API só devolve processos até 2024 e não serve de conferência); "
                      "url_por_id = o processo na API, cuja distribuição (comissao[].relator) mostra a pessoa; prova = "
                      "o processo de entrada mais recente dela (não há lista de relatoria por pessoa que cubra a janela)"),
        "votos": ("votações nominais de plenário da janela que passam na conferência de assembleias_api.py (as mesmas do "
                  "portal); votou = consta do extrato; não votou presente = presente na lista da sessão e fora do "
                  "extrato; ausente_justificado = ausência justificada na lista da sessão; sem_registro = evento nulo "
                  "na lista da sessão; ausente (ausência sem justificativa) = null, porque a ALRN não marca falta; "
                  "votou + nao_votou_presente + ausente_justificado + sem_registro = nominais_da_casa; nas secretas só "
                  "a participação; provas = por categoria, a votação aberta mais recente em que a pessoa está naquela "
                  "categoria (extrato da votação), e provas_presenca = a lista de presença da mesma sessão; votação "
                  "secreta nunca é prova"),
    })
    out["fontes_detalhe"] = {
        "presenca": "lista de cada sessão em .../reuniao/presenca/ID (endereço de cada sessão em presenca.sessoes_por_categoria)",
        "autoria": "processo a processo em .../processo/ID (endereço em autoria.url_por_id)",
        "relatoria": "distribuição de cada processo em .../processo/ID, campo comissao[].relator",
        "votos": "extrato de cada votação em .../processo/ID/detalhamento-votacao/REUNIAO (votos.provas)"}
    out["ligacao_ids"] = ("id = id do portal (uf-slug do nome, como a ficha), obtido por coleta/indices/cadastro_estadual.py "
                          "a partir do link do perfil (`u`, /deputado/<id do site>/...); cada membro de "
                          "dados/cadastros/al-rn.json tem o mesmo link e o id do parlamentar na API, e presença, autoria "
                          "e votos ligam por esse id da API; a relatoria liga o nome publicado pelo id da tabela "
                          "entidade-base/relator (mesmo id do parlamentar). Nenhum casamento por nome solto.")
    pres = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((acervo / "RN" / "presenca").glob("*.json"))]
    rj = acervo / "RN" / "reunioes.json"
    realizadas = None
    if rj.exists():
        realizadas = {r["id"] for r in json.loads(rj.read_text(encoding="utf-8"))["reunioes"]
                      if (r.get("tipoReuniao") or {}).get("id") in AA.RN_PLENARIO and r.get("situacao") == "R"
                      and desde <= (AA.data_rn(r.get("dataInicio")) or "") <= ate}
    com = {p["reuniao"] for p in pres}
    pp, sem_p, dp = rn_presenca(pres, liga, desde, ate, len(realizadas - com) if realizadas is not None else None)
    dp["realizadas_no_indice_da_api"] = len(realizadas) if realizadas is not None else None
    out["diagnostico"]["presenca"] = dp
    for pid, b in pp.items():
        out["pessoas"].setdefault(pid, {})["presenca"] = b
    for i, ct in sem_p.items():
        out["sem_cadastro"]["registros"].setdefault(f"id {i}", {})["presenca"] = ct
    itens = rn_listas(acervo)
    pa, sem_a, da = rn_autoria(itens, liga, desde, ate)
    out["diagnostico"]["autoria"] = da
    for pid in liga.values():
        out["pessoas"].setdefault(pid, {})["autoria"] = pa.get(pid, autoria_vazia())
    for i, ct in sem_a.items():
        out["sem_cadastro"]["registros"].setdefault(f"id {i}", {})["autoria"] = ct
    relp = cache / "rn" / "relatores.json"
    if relp.exists():
        tab = json.loads(relp.read_text(encoding="utf-8"))["dados"]["dados"]
        filtro = rn_por_filtro_disco(cache) if rn_completo_filtro(cache) else None
        pr_, sem_r, dr = rn_relatoria(itens, tab, filtro, liga, desde, ate, rn_designacoes(acervo),
                                      tramitacao=rn_tramitacao_comissoes(rn_tramitacao_disco(acervo)))
        if filtro is not None:
            datas = [AA.data_rn(x.get("dataEntrada")) for p in (cache / "rn" / "por_relator").glob("*.json.gz")
                     for x in ler_json(p).get("dados") or []]
            dr["conferencia_filtro_relator"]["ultima_entrada_devolvida"] = max((d for d in datas if d), default=None)
        dr["filtro_completo"] = filtro is not None
        out["diagnostico"]["relatoria"] = dr
        for pid in liga.values():
            out["pessoas"].setdefault(pid, {})["relatoria"] = pr_.get(pid, {
                "total": 0, "tipo_contagem": "designacao", "so_relator_atual": True, "encerrada": 0, "em_curso": 0,
                "sem_tramitacao": 0, "pares_com_redistribuicao_anterior": 0, "substituido": None, "por_orgao": {},
                "ids": [], "url_por_id": {}, "prova": None})
        for n, ct in sem_r.items():
            out["sem_cadastro"]["registros"].setdefault(n, {})["relatoria"] = ct
    else:
        out["nao_coletado"].append("relatoria")
    pv, sem_v, dv = rn_votos(acervo, liga, desde, ate)
    out["diagnostico"]["votos"] = dv
    for pid, b in pv.items():
        out["pessoas"].setdefault(pid, {})["votos"] = b
    for i, ct in sem_v.items():
        out["sem_cadastro"]["registros"].setdefault(f"id {i}", {})["votos"] = ct
    return finalizar(out)


# ---------------------------------------------------------------------------------------------------------------
# PR: ALEP. Presença e votos: transparencia.assembleia.pr.leg.br/plenario/{presenca-em-plenario,controle-de-votacao}
# atrás de reCAPTCHA, e os dados vêm de /api/..., que o robots.txt proíbe: BLOQUEADO. Autoria e relatoria: página
# "Atividade Legislativa por Parlamentar" (atributo data-deputados com id dep-<n> e as planilhas mensais por
# deputado em storage2.assembleia.pr.leg.br, sem robots.txt).

PR_TRANSP = "transparencia.assembleia.pr.leg.br"
PR_STORAGE = "storage2.assembleia.pr.leg.br"
PR_ATIVIDADE = "https://transparencia.assembleia.pr.leg.br/plenario/atividade-por-parlamentar"
PR_TIPOS = {"Autoria_Proposicoes": "autoria", "Relatoria_Proposicoes": "relatoria"}
_RE_PERIODO = re.compile(r"(\d\d/\d\d/\d{4})\s*(?:at[ée]|a)\s*(\d\d/\d\d/\d{4})|(\d\d)/(\d{4})", re.I)


def pr_indice(html: str) -> list[dict]:
    m = re.search(r"data-deputados='(.*?)'>", html, re.S)
    if not m:
        raise ValueError("página sem data-deputados")
    return json.loads(_html.unescape(m.group(1)))


def pr_periodo(s: str) -> tuple[str, str] | None:
    m = _RE_PERIODO.search(s or "")
    if not m:
        return None
    if m.group(1):
        a, b = AA.data_br(m.group(1)), AA.data_br(m.group(2))
        if b is None:                  # a ALEP escreve às vezes o dia 31 de mês de 30 dias: vale o fim do mês
            d, mes, ano = (int(x) for x in m.group(2).split("/"))
            b = (dt.date(ano + (mes == 12), mes % 12 + 1, 1) - dt.timedelta(days=1)).isoformat() if 1 <= mes <= 12 else None
        return (a, b) if a and b else None
    mes, ano = int(m.group(3)), int(m.group(4))
    fim = (dt.date(ano + (mes == 12), mes % 12 + 1, 1) - dt.timedelta(days=1))
    return dt.date(ano, mes, 1).isoformat(), fim.isoformat()


def pr_meses(per: tuple[str, str] | None, desde: str, ate: str) -> set[str]:
    """Meses ('AAAA-MM') de um período que caem na janela."""
    if not per:
        return set()
    a, b = max(per[0], desde)[:7], min(per[1], ate)[:7]
    out, y, m = set(), int(a[:4]), int(a[5:7])
    while f"{y:04d}-{m:02d}" <= b:
        out.add(f"{y:04d}-{m:02d}")
        y, m = (y + (m == 12), m % 12 + 1)
    return out


def pr_sem_publicacao(indice: list[dict], desde: str, ate: str) -> dict[tuple[str, str], set[str]]:
    """(dep, índice) -> meses em que a própria ALEP declara 'Não houve proposições ...' (campo sem_publicacoes)."""
    out = defaultdict(set)
    for p in indice:
        for t in p["tipos"]:
            if t["tipo"] not in PR_TIPOS:
                continue
            for l in t["legislaturas"]:
                if l.get("numero") != 20:
                    continue
                for d in l.get("sem_publicacoes") or []:
                    txt = d.get("observacao") or d.get("subtitulo") or ""
                    if not re.search(r"N[ãa]o houve", txt):
                        continue
                    out[(p["id"], PR_TIPOS[t["tipo"]])] |= pr_meses(pr_periodo(txt), desde, ate)
    return dict(out)


def pr_documentos(indice: list[dict], desde: str) -> list[dict]:
    out = []
    for p in indice:
        for t in p["tipos"]:
            if t["tipo"] not in PR_TIPOS:
                continue
            for l in t["legislaturas"]:
                if l.get("numero") != 20:
                    continue
                for doc in l["documentos"]:
                    per = pr_periodo(doc.get("subtitulo") or doc.get("titulo") or "")
                    # 'atualizado até MM/AAAA' no nome do arquivo: planilha acumulada desde o início da legislatura,
                    # embora o subtítulo diga só o mês (dois casos conferidos nas linhas)
                    acum = next((m for a in doc["arquivos"] for m in [re.search(r"atualizado at[ée]\s*(\d\d/\d{4})",
                                 a.get("nome") or "", re.I)] if m), None)
                    ini = re.match(r"(\d{4})", l.get("anos") or "")
                    if acum and ini and per:
                        fim = pr_periodo("Período: " + acum.group(1))
                        per = (f"{ini.group(1)}-02-01", fim[1]) if fim else per
                    if per is None or per[1] < desde:
                        continue
                    xs = [a["url"] for a in doc["arquivos"] if a.get("tipo") == "xlsx"]
                    out.append({"dep": p["id"], "nome": p["nome"], "indice": PR_TIPOS[t["tipo"]], "titulo": doc.get("titulo"),
                                "periodo": per, "xlsx": xs, "pdf": [a["url"] for a in doc["arquivos"] if a.get("tipo") == "pdf"]})
    return out


def _arq(cache: Path, url: str) -> Path:
    return cache / "pr" / "arquivos" / urllib.parse.urlsplit(url).path.rsplit("/", 2)[-2] / urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1]


def coletar_pr(cli_t, cli_s, cache: Path, desde: str, prazo: float) -> dict:
    base = cache / "pr"
    rel: dict = {"documentos": 0, "planilhas_novas": 0, "erros": {}}
    p = base / "atividade.html.gz"
    if not p.exists():
        corpo, _ = cli_t.get(PR_ATIVIDADE, "text/html")
        pr_indice(corpo.decode("utf-8", "replace"))
        gravar_bytes(p, corpo)
    docs = pr_documentos(pr_indice(ler_bytes(p).decode("utf-8", "replace")), desde)
    rel["documentos"] = len(docs)
    rel["sem_xlsx"] = sum(1 for d in docs if not d["xlsx"])
    for d in docs:
        for u in d["xlsx"]:
            q = _arq(cache, u)
            if q.exists():
                continue
            if time.monotonic() > prazo:
                rel["parou"] = "prazo"
                break
            try:
                corpo, tipo = cli_s.get(u, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                if not corpo.startswith(b"PK"):
                    raise ValueError(f"não é xlsx ({tipo})")
            except AA.Bloqueio:
                raise
            except (AA.ErroFonte, ValueError) as e:
                rel["erros"][u] = str(e)[:200]
                if len(rel["erros"]) >= 30:
                    rel["parou"] = "erros demais"
                    break
                continue
            _gravar_cru(q, corpo)
            rel["planilhas_novas"] += 1
        if rel.get("parou"):
            break
    rel["requisicoes"] = cli_t.requisicoes + cli_s.requisicoes
    rel["robots"] = {PR_TRANSP: cli_t.robots_estado, PR_STORAGE: cli_s.robots_estado}
    return rel


def _linhas_xlsx(b: bytes) -> list[tuple]:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(b), read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        ws.reset_dimensions()          # algumas planilhas da ALEP declaram dimensão A1 e têm centenas de linhas
        out += [tuple(r) for r in ws.iter_rows(values_only=True)]
    return out


def _s(v: Any) -> str:
    return " ".join(str(v).split()) if v is not None else ""


_RE_PROP_PR = re.compile(r"^\((\w+)\)\s*-\s*.*?(\d+/\d{4})?\s*$")


def pr_chave(prop: str | None, protocolo: str | None) -> str:
    """'(PRO) - PROJETO DE LEI - 286/2025' e '(PRO) - PROJETO DE LEI 286/2025' -> 'PRO 286/2025'; sem número, o
    protocolo entra na chave."""
    m = _RE_PROP_PR.match(prop or "")
    if m and m.group(2):
        return f"{m.group(1)} {m.group(2)}"
    return f"{m.group(1) if m else '?'} (protocolo {protocolo})"


def pr_ler_autoria(b: bytes) -> dict:
    """Planilha 'RELAÇÃO COMPLETA DE PROPOSIÇÕES' da ALEP, em um dos dois moldes publicados:
    A (tabela): filtros (período, tipo, autor) e uma linha por proposição, com data de entrada;
    B (relatório RPT_PROPOSICAO_COMPLETA_ALEP): cabeçalho com o período, um bloco por proposição (sem data) e
    'TOTAL DE REGISTROS'. Planilha só com o título fica com `vazia` True."""
    rows = _linhas_xlsx(b)
    filtros, linhas, cab = {}, [], None
    molde, periodo_b, total_b, atual = None, None, None, None
    cels = [[_s(v) for v in r] for r in rows]
    nao_vazias = [c for c in cels if any(c)]
    if len(nao_vazias) <= 1:
        return {"molde": None, "vazia": True, "autor_filtro": None, "periodo": None, "tipo_filtro": None, "linhas": [],
                "total_publicado": None}
    for c in cels:
        if not any(c):
            continue
        txt = " ".join(v for v in c if v)
        if molde is None and re.match(r"PERÍODO(\s*\(DT\. ENTRADA\))?:", txt):
            molde = "B"
            m = re.search(r"PERÍODO[^:]*:\s*(\d\d/\d\d/\d{4}\s*ATÉ\s*\d\d/\d\d/\d{4})", txt)
            periodo_b = m.group(1) if m else None
            continue
        if molde == "B":
            if "RESUMO QUANTITATIVO" in txt:
                break
            m = re.search(r"TOTAL DE REGISTROS:\s*(\d+)", txt)
            if m:
                total_b = int(m.group(1))
                continue
            nz = [v for v in c if v]
            if re.match(r"^\(\w+\)\s*-", nz[0]):
                prot = nz[nz.index("PROTOCOLO D.A.P.:") + 1] if "PROTOCOLO D.A.P.:" in nz and nz.index("PROTOCOLO D.A.P.:") + 1 < len(nz) else None
                atual = {"proposicao": nz[0], "data": None, "protocolo": prot, "autores": [], "assunto": None,
                         "ementa": None, "sem_rotulo": []}
                linhas.append(atual)
            elif nz[0] == "AUTORES:" and atual is not None and len(nz) > 1:
                atual["autores"] = [a.strip() for a in nz[1].split(",") if a.strip()]
            elif nz[0] in ("ASSUNTO:", "EMENTA:") and atual is not None:
                atual[norm(nz[0])] = " ".join(nz[1:]) or None
            elif atual is not None and len(nz) == 1 and not nz[0].endswith(":"):
                atual["sem_rotulo"].append(nz[0])        # o relatório às vezes perde o rótulo (assunto, ementa)
            continue
        if cab is None and c[0].endswith(":") and len(c) > 1:
            molde = "A"
            filtros[norm(c[0])] = [x for x in c[1:] if x]
        elif cab is None and c[0] == "PROPOSIÇÃO":
            cab = c
        elif cab is not None and c[0]:
            d = dict(zip(cab, c))
            linhas.append({"proposicao": d.get("PROPOSIÇÃO"), "data": AA.data_br(d.get("DATA")),
                           "protocolo": d.get("PROTOCOLO D.A.P.") or None,
                           "autores": [a.strip() for a in (d.get("AUTORES") or "").split(",") if a.strip()],
                           "assunto": d.get("ASSUNTO") or None, "ementa": d.get("EMENTA") or None, "sem_rotulo": []})
    if molde == "A" and cab is None:
        raise ValueError("planilha de autoria (molde A) sem cabeçalho PROPOSIÇÃO")
    if molde is None:
        raise ValueError("planilha de autoria fora dos moldes conhecidos")
    if molde == "B":
        return {"molde": "B", "vazia": False, "autor_filtro": None, "periodo": periodo_b, "tipo_filtro": None,
                "linhas": linhas, "total_publicado": total_b}
    return {"molde": "A", "vazia": False, "autor_filtro": (filtros.get("autor") or [None])[0],
            "periodo": (filtros.get("periodo dt entrada") or [None])[0], "tipo_filtro": filtros.get("tipo de proposicao"),
            "linhas": linhas, "total_publicado": None}


def pr_ler_relatoria(b: bytes) -> dict:
    """RPT_LISTA_ACOES_RELATOR: cabeçalho (período, classificação, relator), grupos por local de tramitação com as
    ações e o 'TOTAL POR LOCAL', e o 'TOTAL POR RELATOR'. O nome do usuário que emitiu não é lido."""
    rows = _linhas_xlsx(b)
    cab, relator, local, linhas, totais_local, total_rel = {}, None, None, [], {}, None
    col = {}
    for r in rows:
        c = [_s(v) for v in r]
        nz = [(i, v) for i, v in enumerate(c) if v]
        if not nz:
            continue
        txt = " ".join(v for _, v in nz)
        if "PERÍODO:" in txt and "RELATOR/RESPONSÁVEL" in txt and not cab:
            m = re.search(r"PERÍODO:\s*(.*?)\s*CLASSIFICAÇÃO:\s*(.*?)\s*RELATOR/RESPONSÁVEL:\s*(.*)$", txt)
            if m:
                cab = {"periodo": m.group(1), "classificacao": m.group(2), "relator": m.group(3).strip()}
            continue
        if "PROPOSIÇÃO" in c and "DATA DA AÇÃO" in c:
            col = {v: i for i, v in enumerate(c) if v}
            continue
        if txt.startswith("RELATOR:"):
            relator = txt.split(":", 1)[1].strip()
            continue
        if txt.startswith("LOCAL DE TRAMITAÇÃO:"):
            local = txt.split(":", 1)[1].strip()
            continue
        m = re.match(r"TOTAL POR LOCAL:\s*(\d+)", txt)
        if m:
            totais_local.setdefault(local, []).append(int(m.group(1)))
            continue
        m = re.match(r"TOTAL POR RELATOR:\s*(\d+)", txt)
        if m:
            total_rel = int(m.group(1))
            continue
        if "RESUMO POR LOCAL" in txt:
            break                       # o resumo repete os grupos em outra forma; os detalhes já foram lidos
        if col and c[col["PROPOSIÇÃO"]] and re.match(r"^[A-Z]{2,5} - ", c[col["PROPOSIÇÃO"]]):
            linhas.append({"proposicao": c[col["PROPOSIÇÃO"]], "data": AA.data_br(c[col["DATA DA AÇÃO"]]),
                           "acao": c[col["AÇÃO"]] if "AÇÃO" in col else None, "local": local, "relator": relator})
    if not cab:
        raise ValueError("planilha de relatoria sem cabeçalho PERÍODO/RELATOR")
    return {**cab, "linhas": linhas, "totais_local": totais_local, "total_relator": total_rel}


def pr_controle_relatoria(r: dict) -> dict:
    """Linhas lidas por local = TOTAL POR LOCAL; soma = TOTAL POR RELATOR; relator dos grupos = do cabeçalho."""
    ct = Counter(x["local"] for x in r["linhas"])
    dif = {k: (ct.get(k, 0), sum(v)) for k, v in r["totais_local"].items() if ct.get(k, 0) != sum(v)}
    sem_total = sorted(k for k in ct if k not in r["totais_local"])
    rel_dif = sorted({x["relator"] for x in r["linhas"] if x["relator"] != r["relator"]} - {None})
    soma = len(r["linhas"])
    out = {"local_difere_do_total": dif, "local_sem_total": sem_total,
           "total_relator_difere": r["total_relator"] is not None and r["total_relator"] != soma,
           "relator_do_grupo_difere": rel_dif}
    out["ok"] = not any(v for v in out.values())
    return out


PR_GABINETE = "GABINETE DO RELATOR (comissão não informada)"


def pr_cobertura(casa: set[str], lidos: set[str], declarados: set[str], publicados: set[str]) -> dict:
    """Meses da janela que a ALEP publicou para alguém (casa), repartidos para uma pessoa: lidos; declarados 'Não
    houve'; com documento publicado e não lido; sem publicação dentro da série dela (entre o primeiro e o último mês
    com documento ou declaração: lacuna); fora da série (antes do primeiro ou depois do último: a ALEP não publicou
    nada dela, o que acontece quem sai do exercício, como um deputado que virou secretário; o exercício em si não
    foi lido de fonte nenhuma, por isso meses_em_exercicio é null). meses_sem_leitura = tudo o que não foi lido nem
    declarado (campo antigo, mantido)."""
    lid = lidos & casa
    dec = (declarados - lidos) & casa
    pub = (publicados | declarados) & casa
    nl = (pub - lid - dec)
    serie = {m for m in casa if pub and min(pub) <= m <= max(pub)}
    sp = serie - pub
    fora = casa - serie
    return {"meses_publicados_na_casa": len(casa), "meses_lidos": len(lid), "meses_declarados_sem_proposicao": len(dec),
            "meses_publicados_nao_lidos": sorted(nl), "meses_sem_publicacao": sorted(sp),
            "meses_fora_da_serie": sorted(fora), "serie": [min(pub), max(pub)] if pub else None,
            "meses_em_exercicio": None, "completa": not (nl or sp or fora),
            "meses_sem_leitura": sorted(casa - lid - dec)}


def _e_comissao(local: str | None) -> bool:
    return bool(local) and "GABINETE" not in local.upper()


def _sem_tratamento(n: str | None) -> str:
    return norm(re.sub(r"^\s*DEPUTAD[OA]\s+", "", n or "", flags=re.I))


def pr_ligacao(estadual: dict, indice_nomes: dict[str, str], cabecalhos: dict[str, Counter]) -> tuple[dict, dict, dict]:
    """dep-<n> (id que a página 'Atividade por parlamentar' da ALEP dá a cada deputado) -> id do portal.
    Chaves de nome, todas publicadas pela ALEP: o nome do estadual.json (página de deputados), o fim do endereço do
    perfil (u: /deputados/perfil/<slug>), o nome do índice ('<nome do índice>') e o nome parlamentar impresso nas
    planilhas daquele dep-<n> ('DEPUTADO <NOME>'). Liga quando o nome do índice (ou, se ele não bater com
    ninguém, o das planilhas) leva a um único deputado; um deputado ligado a dois dep-<n> não liga.
    Devolve também, por pessoa, as grafias aceitas na conferência linha a linha (as que não são de outro deputado)."""
    deps = deputados(estadual, "PR")
    chave = defaultdict(set)
    for d in deps:
        chave[norm(d["n"])].add(d["id_portal"])
        slug = (d.get("u") or "").rstrip("/").rsplit("/", 1)[-1]
        if slug:
            chave[norm(slug.replace("-", " "))].add(d["id_portal"])
    liga, prob = {}, {}
    for dep in sorted(set(indice_nomes) | set(cabecalhos)):
        c_ind = chave.get(norm(indice_nomes.get(dep)), set())
        c_cab = set().union(*[chave.get(_sem_tratamento(h), set()) for h in cabecalhos.get(dep, {}) if h and "," not in h]) \
            if cabecalhos.get(dep) else set()
        cands = c_ind or c_cab
        if len(cands) == 1:
            liga[dep] = next(iter(cands))
        else:
            prob[dep] = {"motivo": "nenhum nome igual" if not cands else "nome leva a mais de um deputado",
                         "indice": indice_nomes.get(dep), "planilhas": sorted(h for h in cabecalhos.get(dep, {}) if h),
                         "candidatos": sorted(cands)}
    uso = Counter(liga.values())
    for dep, pid in list(liga.items()):
        if uso[pid] > 1:
            prob[dep] = {"motivo": "deputado ligado a mais de um dep-<n>", "candidatos": [pid]}
            del liga[dep]
    por_pid = {d["id_portal"]: d for d in deps}
    nomes = {}
    for dep, pid in liga.items():
        d = por_pid[pid]
        ns = {norm(d["n"]), norm(indice_nomes.get(dep))}
        slug = (d.get("u") or "").rstrip("/").rsplit("/", 1)[-1]
        if slug:
            ns.add(norm(slug.replace("-", " ")))
        for h in cabecalhos.get(dep, {}):
            k = _sem_tratamento(h)
            if h and "," not in h and chave.get(k, {pid}) == {pid}:
                ns.add(k)
        nomes[pid] = {n for n in ns if n}
    return liga, nomes, prob


def pr_de_outro(h: str | None, pid: str, estadual_chave: dict[str, set[str]]) -> bool:
    """Cabeçalho de planilha com o nome de OUTRO deputado (planilha publicada no lugar errado)."""
    if not h or "," in h:
        return False
    c = estadual_chave.get(_sem_tratamento(h), set())
    return bool(c) and pid not in c


def pr_justificativa(x: dict, tipo: str | None = None) -> str | None:
    """Justificativa de ausência na ALEP: assunto 'AUSÊNCIA / FALTA' (coluna ASSUNTO do molde A, rótulo 'ASSUNTO:' do molde B, ou a
    linha sem rótulo que o relatório às vezes imprime no lugar) ou ementa casada pelas regras comuns."""
    assunto = x.get("assunto") or next((t for t in x.get("sem_rotulo") or [] if norm(t) == norm(ASSUNTO_AUSENCIA_PR)), None)
    return e_justificativa_ausencia(x.get("ementa") or " ".join(x.get("sem_rotulo") or []), assunto, tipo)


def gerar_pr(estadual: dict, cache: Path, desde: str = DESDE, ate: str | None = None) -> dict:
    ate = ate or hoje()
    out = esqueleto("PR", {"autoria": PR_ATIVIDADE, "relatoria": PR_ATIVIDADE}, {
        "autoria": ("linhas das planilhas mensais 'Autoria de Proposições' da ALEP (20ª legislatura) com data de "
                    "entrada na janela; total = proposições distintas em que a pessoa é autora; primeiro_autor = "
                    "primeira na coluna AUTORES; tipo = sigla da proposição; total 0 só quando a ALEP declara 'Não "
                    "houve proposições' em todos os meses publicados; `cobertura` (vale também para relatoria) reparte os meses "
                    "que a ALEP publicou para alguém na janela: meses_lidos, meses_declarados_sem_proposicao, "
                    "meses_publicados_nao_lidos, meses_sem_publicacao (lacuna dentro da série da pessoa) e "
                    "meses_fora_da_serie (antes da primeira ou depois da última publicação dela: a ALEP para de "
                    "publicar quem sai do exercício); meses_em_exercicio = null (exercício não lido de fonte); "
                    "completa = nenhum mês nas três últimas; com completa = false o total é 'pelo menos', não da janela; "
                    "planilha com 'atualizado até MM/AAAA' no nome é acumulada desde 01/02/2023; a ALEP não publica "
                    "lista única por pessoa: planilhas = as planilhas mensais dela que foram lidas (período e "
                    "endereço), url_por_id = a planilha em que a proposição foi lida, prova = a planilha do mês mais "
                    "recente com proposição contada (o cabeçalho AUTOR traz o nome dela). Justificativa de ausência: "
                    + REGRA_JUSTIFICATIVAS),
        "relatoria": ("tipo_contagem = parecer: pareceres emitidos, não designações. Ações de relator das planilhas "
                      "mensais 'Relatoria de Proposições' (classificação 'Emissão de Parecer') com data da ação na "
                      "janela; designação sem parecer emitido não aparece nas planilhas e não conta; total = pares "
                      "distintos (proposição, comissão); parecer registrado só no gabinete do relator (sem linha de "
                      "comissão da mesma proposição na janela) conta uma vez, com órgão 'GABINETE DO RELATOR (comissão "
                      "não informada)', e o número vai em so_no_gabinete (o mesmo "
                      "parecer no gabinete e na comissão conta uma vez, pela comissão); cada planilha é conferida contra "
                      "os seus 'TOTAL POR LOCAL' e 'TOTAL POR RELATOR'; planilhas = as planilhas mensais de relatoria "
                      "dela que foram lidas; url_por_id = a planilha em que o parecer foi lido; prova = a planilha do "
                      "mês mais recente com parecer contado (o cabeçalho RELATOR/RESPONSÁVEL traz o nome dela)"),
    })
    out["fontes_detalhe"] = {k: ("página 'Atividade Legislativa por Parlamentar' da ALEP, que lista por deputado as "
                                 "planilhas mensais em storage2.assembleia.pr.leg.br; a de cada proposição está em "
                                 f"{k}.url_por_id") for k in ("autoria", "relatoria")}
    out["bloqueios"] = [
        bloqueio("https://transparencia.assembleia.pr.leg.br/plenario/presenca-em-plenario", "presença em plenário",
                 "11 e 12/11/2026", "formulário com reCAPTCHA (window.tokenRecaptcha/grecaptcha.execute na página) e "
                 "dados servidos por /api/presenca*, caminho proibido pelo robots.txt (Disallow: /api/)",
                 "LAI pedindo a exportação em lote (2023-2026), citando a página; ou acordo de uso com a ALEP"),
        bloqueio("https://transparencia.assembleia.pr.leg.br/plenario/controle-de-votacao", "votos nominais",
                 "11 e 12/11/2026", "reCAPTCHA no formulário; dados em /api/votacoes e /api/votacoes/dados-abertos, "
                 "proibidos pelo robots.txt (Disallow: /api/)", "LAI pedindo /api/votacoes/dados-abertos em lote"),
        bloqueio("http://webservices.assembleia.pr.leg.br/api/public", "API de proposições", "12/11/2026",
                 "o host não resolve a partir da rede de coleta (código 000) e só tem http://; consultas.assembleia.pr.leg.br manda "
                 "token de reCAPTCHA em cada pedido (RecaptchaPrivateToken)", "não necessário para autoria/relatoria: "
                 "as planilhas por parlamentar cobrem os dois"),
    ]
    out["nao_coletado"] += ["presenca", "votos"]
    p = cache / "pr" / "atividade.html.gz"
    if not p.exists():
        out["nao_coletado"] += ["autoria", "relatoria"]
        return finalizar(out)
    docs = pr_documentos(pr_indice(ler_bytes(p).decode("utf-8", "replace")), desde)
    faltam = [u for d in docs for u in d["xlsx"] if not _arq(cache, u).exists()]
    lidos = defaultdict(list)
    nomes = defaultdict(set)
    erros, controles, moldes, autoria_total_difere = {}, [], Counter(), []
    for d in docs:
        for u in d["xlsx"]:
            q = _arq(cache, u)
            if not q.exists():
                continue
            try:
                r = pr_ler_autoria(q.read_bytes()) if d["indice"] == "autoria" else pr_ler_relatoria(q.read_bytes())
            except ImportError:         # openpyxl ausente não é "planilha fora do molde": para
                raise
            except Exception as e:      # planilha fora do molde: conta, não some
                erros[u] = str(e)[:160]
                continue
            nomes[d["dep"]].add(r["autor_filtro"] if d["indice"] == "autoria" else r["relator"])
            if d["indice"] == "relatoria":
                c = pr_controle_relatoria(r)
                controles.append({"url": u, **c})
            else:
                moldes[r["molde"] or "vazia"] += 1
                if r["total_publicado"] is not None and r["total_publicado"] != len(r["linhas"]):
                    autoria_total_difere.append({"url": u, "publicado": r["total_publicado"], "lidas": len(r["linhas"])})
            lidos[(d["dep"], d["indice"])].append((d, u, r))
    indice_nomes = {x["id"]: x["nome"] for x in pr_indice(ler_bytes(p).decode("utf-8", "replace"))}
    liga, nomes_pid, prob = pr_ligacao(estadual, indice_nomes, {k: Counter(v) for k, v in nomes.items()})
    chave_est = defaultdict(set)
    for d_ in deputados(estadual, "PR"):
        chave_est[norm(d_["n"])].add(d_["id_portal"])
    out["ligacao_ids"] = ("id = uf-slug(nome) do estadual.json (página de deputados da ALEP); ligado ao id dep-<n> da "
                          "página 'Atividade por parlamentar' (2ª chave) quando o nome do índice ou o nome parlamentar "
                          "impresso nas planilhas desse dep-<n> é, sem acento e sem caixa, o de um único deputado do "
                          "estadual.json (ou o fim do endereço do perfil dele); depois, linha a linha, a pessoa tem de "
                          "constar dos AUTORES (autoria) ou ser o RELATOR do grupo (relatoria); planilha com o nome de "
                          "outro deputado no cabeçalho é descartada e contada")
    aut = defaultdict(dict)
    relat = defaultdict(dict)
    gab = defaultdict(dict)
    descartes = Counter()
    de_outro = []
    aceitas = Counter()
    meses_lidos = defaultdict(set)
    planilhas = defaultdict(list)             # (dep, índice) -> [{periodo, url}] das planilhas aceitas
    meses_doc = defaultdict(set)              # meses com documento publicado para a pessoa (lido ou não)
    for d in docs:
        meses_doc[(d["dep"], d["indice"])] |= pr_meses(d["periodo"], desde, ate)
    indice = pr_indice(ler_bytes(p).decode("utf-8", "replace"))
    sem_pub = pr_sem_publicacao(indice, desde, ate)
    meses_pub = {ind: set().union(*([pr_meses(d["periodo"], desde, ate) for d in docs if d["indice"] == ind]
                                    + [v for (dp, i), v in sem_pub.items() if i == ind])) for ind in ("autoria", "relatoria")}
    for (dep, ind), lst in lidos.items():
        pid = liga.get(dep)
        ns = nomes_pid.get(pid, set())
        for d, u, r in lst:
            cab = r["autor_filtro"] if ind == "autoria" else r["relator"]
            if pid and pr_de_outro(cab, pid, chave_est):
                de_outro.append({"dep": dep, "url": u, "cabecalho": cab})
                descartes[f"{ind}: planilha com nome de outro deputado"] += 1
                continue
            aceitas[(dep, ind)] += 1
            meses_lidos[(dep, ind)] |= pr_meses(d["periodo"], desde, ate)
            planilhas[(dep, ind)].append({"periodo": f"{d['periodo'][0]} a {d['periodo'][1]}", "url": u})
            for x in r["linhas"]:
                # molde B não traz data por linha: vale o período do documento, que tem de estar todo na janela
                quando = x["data"] or (d["periodo"][0] if d["periodo"][0] >= desde else None)
                if not quando or not (desde <= quando <= ate):
                    continue
                if ind == "autoria":
                    if pid and not any(_sem_tratamento(a) in ns for a in x["autores"]):
                        descartes["autoria: linha sem a pessoa entre os autores"] += 1
                        continue
                    aut[dep][pr_chave(x["proposicao"], x["protocolo"])] = (x, u, quando)
                else:
                    if pid and _sem_tratamento(x["relator"]) not in ns:
                        descartes["relatoria: linha com outro relator"] += 1
                        continue
                    chave_p = pr_chave("(" + x["proposicao"].replace(" - ", ") - ", 1), None)
                    if _e_comissao(x["local"]):
                        relat[dep][(chave_p, x["local"])] = (x, u, quando)
                    else:                   # parecer registrado no gabinete do relator
                        gab[dep][chave_p] = (x, u, quando)
    # parecer só no gabinete: conta uma vez, se a mesma proposição não tem linha de comissão do mesmo relator na janela
    so_gab = Counter()
    for dep, ps in gab.items():
        com = {k[0] for k in relat[dep]}
        for chave_p, xu in ps.items():
            if chave_p not in com:
                relat[dep][(chave_p, PR_GABINETE)] = xu
                so_gab[dep] += 1
            else:
                descartes["relatoria: parecer no gabinete com linha de comissão da mesma proposição"] += 1
    for dep in set(aut) | set(relat) | set(liga):
        pid = liga.get(dep)
        ns = nomes_pid.get(pid, {norm(indice_nomes.get(dep))})
        alvo = out["pessoas"].setdefault(pid, {}) if pid else out["sem_cadastro"]["registros"].setdefault(dep, {})
        cob = {}
        for ind in ("autoria", "relatoria"):
            lid, sp = meses_lidos.get((dep, ind), set()), sem_pub.get((dep, ind), set())
            cob[ind] = pr_cobertura(meses_pub[ind], lid, sp, meses_doc.get((dep, ind), set()) | lid)
        if aceitas[(dep, "autoria")] or (sem_pub.get((dep, "autoria"), set()) >= meses_pub["autoria"] and meses_pub["autoria"]):
            b = {"total": 0, "primeiro_autor": 0, "por_tipo": Counter(), "ids": [], "url_por_id": {}}
            j = bloco_justificativas()
            ult = ("", None)
            for chave, (x, u, quando) in sorted(aut[dep].items()):
                regra = pr_justificativa(x, chave.split(" ", 1)[0])
                if regra:
                    j["total"] += 1
                    j["por_tipo"][chave.split(" ", 1)[0]] += 1
                    j["regra"][regra] += 1
                    j["ids"].append(chave)
                    j["url_por_id"][chave] = u
                    continue
                b["total"] += 1
                b["primeiro_autor"] += bool(x["autores"]) and _sem_tratamento(x["autores"][0]) in ns
                b["por_tipo"][chave.split(" ", 1)[0]] += 1
                b["ids"].append(chave)
                b["url_por_id"][chave] = u
                ult = max(ult, (quando, u))
            b["por_tipo"] = dict(b["por_tipo"])
            b["prova"] = ult[1]
            b["planilhas"] = sorted(planilhas[(dep, "autoria")], key=lambda x: x["periodo"])
            b["justificativas_de_ausencia"] = fechar_justificativas(j)
            b["cobertura"] = cob["autoria"]
            alvo["autoria"] = b
        if aceitas[(dep, "relatoria")] or (sem_pub.get((dep, "relatoria"), set()) >= meses_pub["relatoria"] and meses_pub["relatoria"]):
            b = {"total": 0, "tipo_contagem": "parecer", "so_no_gabinete": so_gab[dep], "por_orgao": Counter(), "ids": [],
                 "url_por_id": {}}
            ult = ("", None)
            for (prop, local), (x, u, quando) in sorted(relat[dep].items()):
                orgao = local if local == PR_GABINETE else re.sub(r"^\d+\s*-\s*", "", local)
                b["total"] += 1
                b["por_orgao"][orgao] += 1
                b["ids"].append(f"{prop} | {orgao}")
                b["url_por_id"][f"{prop} | {orgao}"] = u
                ult = max(ult, (quando, u))
            b["por_orgao"] = dict(b["por_orgao"])
            b["prova"] = ult[1]
            b["planilhas"] = sorted(planilhas[(dep, "relatoria")], key=lambda x: x["periodo"])
            b["cobertura"] = cob["relatoria"]
            alvo["relatoria"] = b
        if not pid:
            alvo["nome_no_indice"] = indice_nomes.get(dep)
        elif not any(k in alvo for k in ("autoria", "relatoria")):
            # Ligado, mas sem planilha aceita nem todos os meses declarados 'Não houve' (caso visto
            # na ALEP: nada publicado do deputado na janela). Sem bloco ele sumia do arquivo, sem aviso; agora fica, com
            # a cobertura de cada índice, e o portal diz "não verificado" (nunca zero)
            alvo["sem_planilha_na_janela"] = {"autoria": cob["autoria"], "relatoria": cob["relatoria"],
                                              "nome_no_indice": indice_nomes.get(dep)}
    out["pessoas"].pop(None, None)
    out["diagnostico"] = {"documentos_na_janela": len(docs), "planilhas": sum(len(d["xlsx"]) for d in docs),
                          "planilhas_faltando": len(faltam), "documentos_sem_xlsx": sum(1 for d in docs if not d["xlsx"]),
                          "erros_de_leitura": erros, "ligacao_com_problema": prob, "descartes": dict(descartes),
                          "planilhas_com_nome_de_outro_deputado": de_outro[:30],
                          "deputados_ligados": len(liga),
                          "estadual_sem_dep": sorted({d_["id_portal"] for d_ in deputados(estadual, "PR")} - set(liga.values())),
                          "autoria_moldes": dict(moldes), "autoria_total_publicado_difere": autoria_total_difere[:30],
                          "relatoria_controles_ok": sum(1 for c in controles if c["ok"]),
                          "relatoria_controles_com_problema": [c for c in controles if not c["ok"]][:30],
                          "deputados_no_indice": len({d['dep'] for d in docs})}
    if faltam:
        out["etapas_incompletas"] = {"autoria_relatoria": f"{len(faltam)} planilhas ainda não baixadas"}
        for p_ in out["pessoas"].values():
            p_.pop("autoria", None)
            p_.pop("relatoria", None)
        for p_ in out["sem_cadastro"]["registros"].values():
            p_.pop("autoria", None)
            p_.pop("relatoria", None)
        out["nao_coletado"] += ["autoria", "relatoria"]
    return finalizar(out)


# ---------------------------------------------------------------------------------------------------------------
# SE e RR: nada de pessoa alcançável pela coleta (provas em `bloqueios`).


def gerar_se(estadual: dict) -> dict:
    out = esqueleto("SE", {}, {})
    out["bloqueios"] = [
        bloqueio("https://aleselegis.al.se.leg.br/spl/", "sistema legislativo (proposições, autoria, relatoria, sessões)",
                 "11 e 12/11/2026", "o servidor fecha a conexão TLS (curl: 'Recv failure: Connection reset by peer' no "
                 "SSL_connect) e o robots.txt barra a leitura automática da página; não é a rede de coleta (outros hosts .leg.br abrem)",
                 "outra rede; ou LAI pedindo exportação de proposições com autor e relator e listas de presença"),
        bloqueio("https://webmail.al.se.leg.br/",
                 "atas/registro das sessões (consulta no iframe da página al.se.leg.br/atas-das-sessoes-legislativas/)", "12/11/2026", "'DRS - Consulta registro das sessões' exige CAPTCHA de imagem "
                 "(/DefaultCaptcha/Generate) em cada pesquisa; não contornado", "LAI pedindo as atas 2025-2026 em PDF"),
    ]
    out["nao_achado"] = {"presenca": "nenhuma lista de presença fora do SPL e das atas acima",
                         "votos": "nenhum voto por deputado fora do SPL e das atas acima"}
    out["nao_coletado"] = ["presenca", "autoria", "relatoria", "votos"]
    out["ligacao_ids"] = "nada a ligar"
    return finalizar(out)


def gerar_rr(estadual: dict) -> dict:
    out = esqueleto("RR", {}, {})
    out["bloqueios"] = [
        bloqueio("https://sapl.al.rr.leg.br/", "SAPL inteiro (sessões, presença, matérias, autoria, relatoria, votos)",
                 "10, 11 e 12/11/2026", "HTTP 403 do Apache em todas as rotas, inclusive /robots.txt (12/11: "
                 "curl https://sapl.al.rr.leg.br/robots.txt -> 403 text/html, 199 bytes); não contornado",
                 "outra rede; ou pedido à ALE-RR para liberar a API pública do SAPL; ou LAI"),
        bloqueio("https://diarios.al.rr.leg.br/", "Diário da Assembleia (presença e votação, se publicadas)",
                 "12/11/2026", "o host não responde a partir da rede de coleta (código 000: problema da rede, não bloqueio da casa); "
                 "o índice, lido da página em 12/11/2026, sem cópia do arquivo, lista as edições 4760 a 4765 de 03 a "
                 "10/11/2026 (PDF wp-content/uploads/AAAA/MM/DIARIO-ALE-RR-ED.-NNNN-DD.MM.AAAA.pdf), mas o robots.txt "
                 "recusou o PDF a essa leitura; conteúdo não verificado", "ler os PDFs de outra rede, com cliente que o "
                 "robots aceite; ou LAI"),
    ]
    out["nao_achado"] = {"site": ("o site al.rr.leg.br (WordPress): os tipos de conteúdo legislativo (projetos, atas, "
                                  "autoria) param em 2019-2021 pelos sitemaps (último lastmod de projetos_de_leis_ord: "
                                  "2021-05-26); https://transparencia.al.rr.leg.br/ só tem dados fiscais")}
    out["nao_coletado"] = ["presenca", "autoria", "relatoria", "votos"]
    out["ligacao_ids"] = "nada a ligar"
    return finalizar(out)


# ---------------------------------------------------------------------------------------------------------------


def estado(cache: Path, acervo: Path) -> dict:
    out = {}
    dias = list(_dias(DESDE, hoje()))
    lidos = sum(1 for d in dias if (cache / "pe" / "reunioes" / f"{d}.html.gz").exists())
    try:
        reun, _, _ = pe_ler_cache(cache, DESDE, hoje())
        com = [r for r in reun if r["tipo"] in PE_DELIBERATIVAS and r["frequencia"]]
        out["PE"] = {"dias_lidos": lidos, "dias": len(dias), "listas_no_indice_lido": len(com),
                     "listas_lidas": sum(1 for r in com if r.get("lista"))}
    except Exception as e:     # noqa: BLE001
        out["PE"] = {"erro": str(e)[:200]}
    out["RN"] = {"relatores": (cache / "rn" / "relatores.json").exists(), "filtro_completo": rn_completo_filtro(cache)}
    p = cache / "pr" / "atividade.html.gz"
    if p.exists():
        docs = pr_documentos(pr_indice(ler_bytes(p).decode("utf-8", "replace")), DESDE)
        us = [u for d in docs for u in d["xlsx"]]
        out["PR"] = {"planilhas": len(us), "baixadas": sum(1 for u in us if _arq(cache, u).exists())}
    else:
        out["PR"] = {"indice": False}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cache", default=str(CACHE))
    ap.add_argument("--saida", default=str(SAIDA))
    ap.add_argument("--estadual", default=str(ESTADUAL))
    ap.add_argument("--acervo", default=str(ACERVO))
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("coletar")
    c.add_argument("alvo", choices=["pe-frequencia", "rn-relatoria", "pr"])
    c.add_argument("--minutos", type=float, default=60)
    c.add_argument("--desde", default=DESDE)
    g = sub.add_parser("gerar")
    g.add_argument("--ufs", default="PE,RN,PR,SE,RR")
    sub.add_parser("estado")
    a = ap.parse_args(argv)
    cache, saida, acervo = Path(a.cache), Path(a.saida), Path(a.acervo)
    if a.cmd == "estado":
        print(json.dumps(estado(cache, acervo), ensure_ascii=False, indent=1))
        return 0
    if a.cmd == "gerar":
        est = json.loads(Path(a.estadual).read_text(encoding="utf-8"))
        for uf in [u.strip().upper() for u in a.ufs.split(",") if u.strip()]:
            if uf == "PE":
                o = gerar_pe(est, cache, acervo)
            elif uf == "RN":
                o = gerar_rn(est, cache, acervo)
            elif uf == "PR":
                o = gerar_pr(est, cache)
            elif uf == "SE":
                o = gerar_se(est)
            else:
                o = gerar_rr(est)
            AA.gravar_json(saida / f"al-{uf.lower()}.json", o)
            blocos = {b: sum(1 for p in o["pessoas"].values() if b in p) for b in ("presenca", "autoria", "relatoria", "votos")}
            print(uf, "pessoas", len(o["pessoas"]), blocos, "sem_cadastro", o["sem_cadastro"]["contagem"],
                  "nao_coletado", o["nao_coletado"], "nao_publicado", o["nao_publicado"])
        return 0
    prazo = time.monotonic() + a.minutos * 60
    t0 = AA.agora()
    try:
        if a.alvo == "pe-frequencia":
            rel = coletar_pe_frequencia(AA.Cliente(PE_HOST, espera_minima_s=1.5), cache, a.desde, hoje(), prazo)
        elif a.alvo == "rn-relatoria":
            rel = coletar_rn_relatoria(AA.Cliente(RN_HOST), cache, prazo)
        elif a.alvo == "pr":
            rel = coletar_pr(AA.Cliente(PR_TRANSP, espera_minima_s=10), AA.Cliente(PR_STORAGE, espera_minima_s=2),
                             cache, a.desde, prazo)
    except AA.Bloqueio as e:
        rel = {"bloqueio": str(e)[:300]}
    except AA.ErroFonte as e:
        rel = {"erro": str(e)[:300]}
    rel = {"inicio": t0, "fim": AA.agora(), **rel}
    log = cache / "execucoes.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"alvo": a.alvo, **rel}, ensure_ascii=False) + "\n")
    print(json.dumps(rel, ensure_ascii=False)[:2000])
    return 1 if "bloqueio" in rel or "erro" in rel else 0


if __name__ == "__main__":
    raise SystemExit(main())
