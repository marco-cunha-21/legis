#!/usr/bin/env python3
"""Deputados, autoria e votos nominais de plenário da ALESP (SP), no formato dos índices de pessoa.

Só biblioteca padrão. Roda pela rotina de coleta/indices/assembleias/rodar.sh.

    python3 coleta/indices/assembleias/sp.py --minutos 60 [--desde 2023-02-01] [--so deputados,autoria,votos]

Fontes (todas oficiais, www.al.sp.gov.br; robots.txt de 12/11/2026 não proíbe nenhuma delas; o que está marcado
como verificado foi lido da página em 12/11/2026, sem cópia do arquivo):
  deputados  repositorioDados/deputados/deputados.xml            XML  verificado (94 com Situacao=EXE)
  autoria    repositorioDados/processo_legislativo/documento_autor.zip + proposituras.zip   XML compactado;
             dicionários em repositorioDados/docs/processo_legislativo/*.pdf lidos     catálogo (ZIP não amostrado)
             naturezasSpl.xml (sigla do tipo)                                          verificado (1 = PL, 7 = Req.)
  votos      alesp/votacoes-no-plenario/?anoSessao=<ano> (índice HTML) e um PDF por votação
             (repositorio/ementario/votacoes/<uuid>.pdf)          verificado (texto do PDF)
Não publicado como dado aberto: presença de plenário e relator (propositura_parecer.xml não traz o relator).

Chave das pessoas: IdDeputado do deputados.xml (o estadual.json de SP não tem id).
Dado pessoal: o deputados.xml traz e-mail, telefone, sala, placa de veículo, aniversário e matrícula; só
IdDeputado, IdSPL, nome, partido e situação saem do parser.
"""
from __future__ import annotations

import html as _html
import json
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from coleta.indices.assembleias.paginas import *  # noqa: E402,F403  (cliente, texto, cadastro e saída comuns)

import io
import xml.etree.ElementTree as ET
import zipfile
import zlib

CASA, UF, NOME_CASA = "al-sp", "SP", "Assembleia Legislativa do Estado de São Paulo"
HOST = "www.al.sp.gov.br"
URL_DEPUTADOS = f"https://{HOST}/repositorioDados/deputados/deputados.xml"
URL_AUTORES = f"https://{HOST}/repositorioDados/processo_legislativo/documento_autor.zip"
URL_PROPOSITURAS = f"https://{HOST}/repositorioDados/processo_legislativo/proposituras.zip"
URL_NATUREZAS = f"https://{HOST}/repositorioDados/processo_legislativo/naturezasSpl.xml"
URL_VOTACOES = f"https://{HOST}/alesp/votacoes-no-plenario/?anoSessao={{ano}}"
INDICES = ("deputados", "autoria", "votos")
CAMPOS_DEPUTADO = ("IdDeputado", "IdSPL", "NomeParlamentar", "Partido", "Situacao")   # o resto é descartado


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _filhos(el):
    return {_local(c.tag): (c.text or "").strip() for c in el}


# ------------------------------------------------------------------------------------------------ deputados
def parse_deputados(xml_bytes):
    """deputados.xml -> [{IdDeputado, IdSPL, NomeParlamentar, Partido, Situacao}] (contato descartado aqui)."""
    raiz = ET.fromstring(xml_bytes)
    out = []
    for el in raiz.iter():
        f = _filhos(el)
        if "IdDeputado" in f and "NomeParlamentar" in f:
            out.append({k: f.get(k) for k in CAMPOS_DEPUTADO})
    if not out:
        raise ErroFonte("deputados.xml sem registro <IdDeputado>/<NomeParlamentar>: formato mudou")
    return out


# ------------------------------------------------------------------------------------------------ autoria
def _registros_xml(stream, exigidos):
    """Percorre um XML grande e devolve os registros (dict de filhos) que têm todos os campos exigidos."""
    for _, el in ET.iterparse(stream, events=("end",)):
        if len(el) and exigidos <= {_local(c.tag) for c in el}:
            yield _filhos(el)
            el.clear()


def registros_zip(zip_bytes, exigidos):
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        for nome in z.namelist():
            if nome.lower().endswith(".xml"):
                with z.open(nome) as f:
                    yield from _registros_xml(f, exigidos)


def data_alesp(s):
    """'2026-03-11T00:00:00', '2026-03-11' ou '11/03/2026' -> '2026-03-11'."""
    s = (s or "").strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else data_br(s)


def parse_naturezas(xml_bytes):
    """naturezasSpl.xml -> {idNatureza: sgNatureza}. Tags lidas pelo leitor em 12/11/2026 (idNatureza, nmNatureza,
    sgNatureza, tpNatureza; o PDF do dicionário escreve com maiúscula, o XML com minúscula, por isso a comparação
    ignora caixa). Sem os campos, devolve {} e por_tipo cai para 'natureza:<id>'."""
    out = {}
    try:
        raiz = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return out
    for el in raiz.iter():
        f = {k.lower(): v for k, v in _filhos(el).items()}
        i = f.get("idnatureza")
        sig = f.get("sgnatureza") or f.get("sigla") or f.get("nmnatureza")
        if i and sig:
            out[i] = sig
    return out


def escolher_chave_autor(autores, deputados):
    """Diz se o IdAutor do documento_autor.xml é o IdDeputado ou o IdSPL. O dicionário só diz 'Identificador do
    autor'. Decide pela concordância de nome (NomeAutor = NomeParlamentar) entre os pares que casam; exige 90%.
    Devolve (campo, prova)."""
    prova = {}
    for campo in ("IdDeputado", "IdSPL"):
        nomes = {d[campo]: normalizar_nome(d["NomeParlamentar"]) for d in deputados if d.get(campo)}
        pares = [(a["IdAutor"], a.get("NomeAutor", "")) for a in autores if a["IdAutor"] in nomes]
        ok = sum(1 for i, n in pares if normalizar_nome(n) == nomes[i])
        prova[campo] = {"pares": len(pares), "nome_confere": ok}
    melhor = max(prova, key=lambda c: prova[c]["nome_confere"])
    p = prova[melhor]
    if p["pares"] == 0 or p["nome_confere"] < 0.9 * p["pares"]:
        return None, prova
    return melhor, prova


def indice_autoria(autores, proposituras, naturezas, deputados, desde, ate):
    """Conta proposituras por deputado na janela (data de entrada no sistema). O arquivo junta autores e
    apoiadores sem distinguir: o total é 'autor ou apoiador', e primeiro_autor não sai."""
    campo, prova = escolher_chave_autor(autores, deputados)
    info = {"chave_autor": campo, "prova_chave": prova, "proposituras_lidas": len(proposituras),
            "registros_autor": len(autores)}
    if campo is None:
        raise ErroFonte(f"IdAutor não confere com IdDeputado nem IdSPL (prova: {prova})")
    id_dep = {d[campo]: d["IdDeputado"] for d in deputados if d.get(campo)}
    na_janela = {}
    for p in proposituras.values():
        d = data_alesp(p.get("DtEntradaSistema"))
        if d and desde <= d <= ate:
            na_janela[p["IdDocumento"]] = p
    pessoas, fora_janela, sem_prop = {}, 0, 0
    for a in autores:
        dep = id_dep.get(a["IdAutor"])
        if dep is None:
            continue                     # autor que não é deputado em exercício (Executivo, ex-deputado, etc.)
        p = na_janela.get(a["IdDocumento"])
        if p is None:
            if a["IdDocumento"] in proposituras:
                fora_janela += 1
            else:
                sem_prop += 1
            continue
        b = pessoas.setdefault(dep, {"autoria": {"total": 0, "por_tipo": {}, "ids": []}})["autoria"]
        if a["IdDocumento"] in b["ids"]:
            continue
        tipo = naturezas.get(p.get("IdNatureza") or "", f"natureza:{p.get('IdNatureza')}")
        b["total"] += 1
        b["por_tipo"][tipo] = b["por_tipo"].get(tipo, 0) + 1
        b["ids"].append(a["IdDocumento"])
    info.update({"fora_da_janela": fora_janela, "autor_sem_propositura_no_arquivo": sem_prop})
    return pessoas, info


# ------------------------------------------------------------------------------------------------ votos (PDF)
def _pdf_objetos(b):
    for m in re.finditer(rb"(\d+)\s+(\d+)\s+obj\b(.*?)endobj", b, re.S):
        yield m.group(3)


def _pdf_stream(obj):
    m = re.search(rb"stream\r?\n(.*?)\r?\nendstream", obj, re.S) or re.search(rb"stream\r?\n(.*?)endstream", obj, re.S)
    if not m:
        return None
    dados, dic = m.group(1), obj[:m.start()]
    if b"/FlateDecode" in dic:
        try:
            return zlib.decompress(dados)
        except zlib.error:
            try:
                return zlib.decompressobj().decompress(dados)
            except zlib.error:
                return None
    if re.search(rb"/Filter", dic):
        return None                       # outro filtro (ASCII85, LZW...): não tratado, e fica registrado
    return dados


def _cmap(s):
    """ToUnicode CMap -> {código(bytes): texto}."""
    out = {}
    for bloco in re.findall(rb"beginbfchar(.*?)endbfchar", s, re.S):
        for a, u in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", bloco):
            out[bytes.fromhex(a.decode())] = bytes.fromhex(u.decode()).decode("utf-16-be", "replace")
    for bloco in re.findall(rb"beginbfrange(.*?)endbfrange", s, re.S):
        for a, z, u in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", bloco):
            ini, fim, n = int(a, 16), int(z, 16), len(a) // 2
            base = int(u, 16)
            for k in range(ini, min(fim, ini + 4096) + 1):
                out[k.to_bytes(n, "big")] = chr(base + k - ini) if base + k - ini < 0x110000 else "?"
    return out


_TOKEN = re.compile(rb"\((?:\\.|[^\\)])*\)|<[0-9A-Fa-f\s]*>|\[|\]|/[^\s/\[\]()<>]+|-?\d*\.?\d+|[A-Za-z'\"*]+", re.S)


def _literal(t):
    s, out, i = t[1:-1], bytearray(), 0
    esc = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"(": b"(", b")": b")", b"\\": b"\\"}
    while i < len(s):
        c = s[i:i + 1]
        if c == b"\\" and i + 1 < len(s):
            n = s[i + 1:i + 2]
            if n in esc:
                out += esc[n]; i += 2; continue
            m = re.match(rb"[0-7]{1,3}", s[i + 1:i + 4])
            if m:
                out.append(int(m.group(), 8) & 0xFF); i += 1 + len(m.group()); continue
            i += 1; continue
        out += c; i += 1
    return bytes(out)


def _decodificar(raw, hexa, mapa1, mapa2):
    if hexa and mapa2 and len(raw) % 2 == 0:
        return "".join(mapa2.get(raw[i:i + 2], "") for i in range(0, len(raw), 2))
    if mapa1:
        return "".join(mapa1.get(raw[i:i + 1], raw[i:i + 1].decode("cp1252", "replace")) for i in range(len(raw)))
    return raw.decode("cp1252", "replace")


def pdf_linhas(b):
    """Texto de um PDF simples em linhas (agrupa por posição vertical, ordena por x). Só biblioteca padrão:
    FlateDecode, Tj/TJ/'/\", Td/TD/Tm/T*, ToUnicode. Não é um leitor geral de PDF; o que ele não entende sai
    vazio, e a votação vai para a quarentena (placar não confere), nunca vira número."""
    streams = [s for s in (_pdf_stream(o) for o in _pdf_objetos(b)) if s]
    mapa = {}
    for s in streams:
        if b"begincmap" in s:
            mapa.update(_cmap(s))
    mapa1 = {k: v for k, v in mapa.items() if len(k) == 1}
    mapa2 = {k: v for k, v in mapa.items() if len(k) == 2}
    paginas = []
    for s in streams:
        if b"BT" not in s or b"begincmap" in s:
            continue
        segs, pilha = [], []
        x = y = lx = ly = 0.0
        tl = 0.0
        for m in _TOKEN.finditer(s):
            t = m.group()
            if t[:1] == b"(":
                pilha.append(("s", _literal(t), False))
            elif t[:1] == b"<":
                h = re.sub(rb"\s", b"", t[1:-1])
                pilha.append(("s", bytes.fromhex((h + b"0" * (len(h) % 2)).decode()), True))
            elif t in (b"[", b"]"):
                pilha.append(("a", t, None))
            elif re.fullmatch(rb"-?\d*\.?\d+", t):
                pilha.append(("n", float(t), None))
            elif t[:1] == b"/":
                pilha.append(("nome", t, None))
            else:
                op = t
                nums = [v for k, v, _ in pilha if k == "n"]
                if op == b"Tm" and len(nums) >= 6:
                    x = lx = nums[-2]; y = ly = nums[-1]
                elif op in (b"Td", b"TD") and len(nums) >= 2:
                    lx += nums[-2]; ly += nums[-1]; x, y = lx, ly
                    if op == b"TD":
                        tl = -nums[-1]
                elif op == b"TL" and nums:
                    tl = nums[-1]
                elif op in (b"T*", b"'", b'"'):
                    ly -= tl; x, y = lx, ly
                if op in (b"Tj", b"'", b'"', b"TJ"):
                    partes = []
                    for k, v, hexa in pilha:
                        if k == "s":
                            partes.append(_decodificar(v, hexa, mapa1, mapa2))
                        elif k == "n" and op == b"TJ" and v < -180:
                            partes.append(" ")
                    txt = "".join(partes)
                    if txt.strip():
                        segs.append((round(y, 0), x, txt))
                    x += 1  # ordem estável para segmentos seguidos na mesma linha
                pilha = []
        linhas = {}
        for yy, xx, txt in segs:
            linhas.setdefault(yy, []).append((xx, txt))
        paginas.append([" ".join(t for _, t in sorted(v)).strip() for _, v in sorted(linhas.items(), key=lambda kv: -kv[0])])
    return [l for p in paginas for l in p if l]


VOTOS_VALIDOS = {"SIM": "votou", "NAO": "votou", "ABSTENCAO": "votou", "BRANCO": "votou", "EM BRANCO": "votou",
                 "OBSTRUCAO": "nao_votou_presente", "AUSENTE": "ausente", "LICENCIADO": "fora"}
_RE_LINHA_VOTO = re.compile(
    r"(?:(?<=\s)|^)(?:(?P<flag>[LP])\s+)?(?P<nome>[A-ZÀ-Ý][A-ZÀ-Ý0-9.'´`\- ]*?)\s+"
    r"(?P<partido>FED\s+[A-Z]+/[A-Z]+|[A-Z][A-Z0-9]*(?:/[A-Z]+)?)\s*"
    r"(?P<voto>Sim|Não|Abstenção|Em Branco|Branco|Obstrução|Ausente|Licenciado|---)(?=\s|$)")


def _sem_acento(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).upper()


def parse_votacao(linhas):
    """Linhas do 'Relatório de Verificação de Votação' -> {sessao, data, materia, votos[], total, placar_bate}.
    Rejeita (placar_bate False) se o total publicado não fechar com os votos lidos."""
    txt = "\n".join(linhas)
    cab = re.search(r"(\d+)\s*ª\s*Sess[aã]o\s+(Ordin[aá]ria|Extraordin[aá]ria|[A-Za-zçãé]+)\s+de\s+(\d{2}/\d{2}/\d{4})", txt)
    votos = []
    for l in linhas:
        if re.search(r"Parlamentar\s+Partido\s+Voto", l):
            continue
        for m in _RE_LINHA_VOTO.finditer(l):
            votos.append({"nome": " ".join(m.group("nome").split()), "partido": m.group("partido"),
                          "voto": m.group("voto"), "presidente": m.group("flag") == "P"})
    cont = {}
    for v in votos:
        cont[_sem_acento(v["voto"])] = cont.get(_sem_acento(v["voto"]), 0) + 1
    votaram = sum(n for k, n in cont.items() if VOTOS_VALIDOS.get(k) == "votou")
    presid = sum(1 for v in votos if v["voto"] == "---" and v["presidente"])
    tot = re.search(r"\bTotal\s*:?\s*(\d+)", txt)
    vsim = re.search(r"Votos\s+Sim\s*:?\s*(\d+)\b", txt)
    estranhos = sorted({v["voto"] for v in votos if _sem_acento(v["voto"]) not in VOTOS_VALIDOS
                        and not (v["voto"] == "---" and v["presidente"])})
    motivo = []
    if not votos:
        motivo.append("nenhuma linha de voto reconhecida")
    if tot is None:
        motivo.append("total não achado")
    elif int(tot.group(1)) not in (votaram, votaram + presid):
        motivo.append(f"total publicado {tot.group(1)} != votos lidos {votaram} (+{presid} presidente)")
    if vsim and int(vsim.group(1)) != cont.get("SIM", 0):
        motivo.append(f"'Votos Sim' {vsim.group(1)} != linhas Sim {cont.get('SIM', 0)}")
    if estranhos:
        motivo.append(f"valor de voto desconhecido: {estranhos}")
    nomes = [normalizar_nome(v["nome"]) for v in votos]
    if len(nomes) != len(set(nomes)):
        motivo.append("deputado repetido na lista")
    return {"sessao": f"{cab.group(1)}ª {cab.group(2)}" if cab else None, "data": data_br(cab.group(3)) if cab else None,
            "votos": votos, "contagem": cont, "total_publicado": int(tot.group(1)) if tot else None,
            "placar_bate": not motivo, "motivo": motivo}


def parse_indice_votacoes(html_):
    """Página do ano -> [{data, pdf, materia}]. Uma linha da tabela por votação."""
    out = []
    for tr in re.findall(r"(?is)<tr\b.*?</tr>", html_):
        pdf = re.search(r'href="([^"]*/repositorio/ementario/votacoes/[0-9a-fA-F-]+\.pdf)"', tr)
        if not pdf:
            continue
        cel = re.findall(r"(?is)<td\b[^>]*>(.*?)</td>", tr)
        out.append({"data": data_br(texto(tr)), "pdf": urllib.parse.urljoin(f"https://{HOST}/", _html.unescape(pdf.group(1))),
                    "materia": texto(cel[2]) if len(cel) > 2 else texto(tr)[:200]})
    return out


def _partido_confere(partido_pdf, partido_cad):
    if not partido_cad:
        return False
    tokens = set(re.split(r"[\s/]+", _sem_acento(partido_pdf))) - {"FED"}
    cad = _sem_acento(partido_cad)
    return cad in tokens or any(t and (cad.startswith(t) or t.startswith(cad)) for t in tokens if len(t) >= 3)


def indice_votos(votacoes, deputados):
    """Votações conferidas -> blocos 'votos' por IdDeputado. Casa por nome normalizado e partido (segunda chave);
    o que não casar vai para sem_cadastro com a contagem."""
    por_nome = {}
    for d in deputados:
        por_nome.setdefault(normalizar_nome(d["NomeParlamentar"]), []).append(d)
    pessoas, sem = {}, {}
    for vt in votacoes:
        for v in vt["votos"]:
            classe = "nao_votou_presente" if (v["voto"] == "---" and v["presidente"]) else VOTOS_VALIDOS[_sem_acento(v["voto"])]
            if classe == "fora":
                continue                                   # licenciado: não estava no exercício nesta votação
            c = por_nome.get(normalizar_nome(v["nome"]), [])
            ok = len(c) == 1 and _partido_confere(v["partido"], c[0].get("Partido"))
            alvo = pessoas.setdefault(c[0]["IdDeputado"], {}) if ok else sem.setdefault(f"{v['nome']} ({v['partido']})", {})
            b = alvo.setdefault("votos", {"nominais_da_casa": 0, "votou": 0, "nao_votou_presente": 0, "ausente": 0})
            b["nominais_da_casa"] += 1
            b[classe] += 1
    return pessoas, sem


# ------------------------------------------------------------------------------------------------ coleta
def coletar(args, cli=None, cadastro_dir=None):
    rel = {"casa": CASA, "inicio": agora()}
    prazo = Prazo(args.minutos)
    cache = Path(args.cache) if args.cache else RAIZ / "dados" / "indices" / "assembleias" / "cache" / "sp"
    cli = cli or Cliente(HOST, cache, prazo)
    so = set(args.so.split(","))
    try:
        cli.iniciar()
    except (Bloqueio, ErroFonte) as e:
        rel["bloqueios"] = {"robots": f"{agora()}: {e}"}
        return None, rel
    rel["robots"] = cli.robots_estado
    deputados = no_prazo(rel, "deputados", lambda: parse_deputados(cli.get(URL_DEPUTADOS, "application/xml", max_idade_h=20)))
    if not deputados:
        return None, rel
    exe = [d for d in deputados if (d.get("Situacao") or "").upper() == "EXE"]
    rel["deputados"] = {"registros": len(deputados), "em_exercicio": len(exe)}
    pessoas = {d["IdDeputado"]: {} for d in exe}
    sem_cadastro, fontes, regras, extras = {}, {"deputados": URL_DEPUTADOS}, {}, {}

    if "autoria" in so:
        def _autoria():
            aut = list(registros_zip(cli.get(URL_AUTORES, "application/zip", max_idade_h=20), {"IdDocumento", "IdAutor"}))
            props = {p["IdDocumento"]: p for p in registros_zip(cli.get(URL_PROPOSITURAS, "application/zip", max_idade_h=20),
                                                                 {"IdDocumento", "IdNatureza"})}
            try:
                nat = parse_naturezas(cli.get(URL_NATUREZAS, "application/xml", max_idade_h=24 * 7))
            except ErroFonte:
                nat = {}
            return indice_autoria(aut, props, nat, deputados, args.desde, args.ate)
        r = no_prazo(rel, "autoria", _autoria)
        if r:
            pa, info = r
            rel["autoria"] = info
            for k, v in pa.items():
                somar(pessoas.setdefault(k, {}), v)
            fontes["autoria"] = URL_AUTORES
            regras["autoria"] = ("proposituras com data de entrada no sistema na janela em que o deputado consta no "
                                 "documento_autor.xml, que junta autores e apoiadores sem distinguir; por isso não há "
                                 "primeiro_autor. Tipo pela natureza do documento (naturezasSpl.xml).")

    if "votos" in so:
        lidas, quarentena = [], []
        def _votos():
            for ano in range(int(args.desde[:4]), int(args.ate[:4]) + 1):
                idx = parse_indice_votacoes(decodificar(cli.get(URL_VOTACOES.format(ano=ano), "text/html", fresco=(ano == int(args.ate[:4])))))
                for it in idx:
                    if not it["data"] or not (args.desde <= it["data"] <= args.ate):
                        continue
                    vt = parse_votacao(pdf_linhas(cli.get(it["pdf"], "application/pdf")))
                    vt.update({"pdf": it["pdf"], "materia": it["materia"], "data_indice": it["data"]})
                    (lidas if vt["placar_bate"] else quarentena).append(vt)
        no_prazo(rel, "votos", _votos)
        if "votos" in rel.get("incompleto", {}) or "votos" in rel.get("bloqueios", {}) or "votos" in rel.get("erros", {}):
            lidas = []                    # lista parcial subcontaria nominais_da_casa: não grava; o cache retoma
        rel["votos"] = {"votacoes_conferidas": len(lidas), "quarentena": len(quarentena),
                        "quarentena_motivos": [{"pdf": q["pdf"], "motivo": q["motivo"]} for q in quarentena[:50]]}
        if lidas:
            pv, sv = indice_votos(lidas, deputados)
            for k, v in pv.items():
                somar(pessoas.setdefault(k, {}), v)
            for k, v in sv.items():
                somar(sem_cadastro.setdefault(k, {}), v)
            fontes["votos"] = URL_VOTACOES.format(ano=args.ate[:4])
            regras["votos"] = ("votações de plenário com painel publicadas em PDF (uma por arquivo); entra só a "
                               "votação cujo total publicado fecha com os votos lidos. Sim/Não/Abstenção/Branco = votou; "
                               "Obstrução e presidente da sessão = não votou presente; Licenciado fica fora daquela votação.")
            extras["votacoes"] = [{"pdf": v["pdf"], "data": v["data"] or v["data_indice"], "sessao": v["sessao"],
                                   "materia": v["materia"], "contagem": v["contagem"]} for v in lidas]
    rel.update({"requisicoes": cli.requisicoes, "do_cache": cli.do_cache, "fim": agora()})
    extras["cadastro_fonte"] = [{"id": d["IdDeputado"], "nome": d["NomeParlamentar"], "partido": d["Partido"],
                                 "situacao": d["Situacao"]} for d in deputados]
    extras["relatorio"] = rel
    extras["nao_coletado"] = {"presenca": "NÃO ACHADO: o portal de dados abertos só tem presença em comissão",
                              "relatoria": "NÃO ACHADO: propositura_parecer.xml não traz o relator"}
    idx = montar_indice(CASA, NOME_CASA, args.desde, args.ate, fontes, regras, [],
                        {k: v for k, v in pessoas.items()}, sem_cadastro, extras)
    return idx, rel


def main(argv=None):
    args = argumentos(__doc__.splitlines()[0], INDICES).parse_args(argv)
    idx, rel = coletar(args)
    saida = Path(args.saida) if args.saida else RAIZ / "dados" / "indices" / f"{CASA}.json"
    gravar_json(RAIZ / "dados" / "indices" / "assembleias" / f"{CASA}-relatorio.json", rel)
    if idx is None:
        print(json.dumps(rel, ensure_ascii=False, indent=1))
        return 2
    gravar_json(saida, idx)
    print(json.dumps({k: rel.get(k) for k in ("deputados", "autoria", "votos", "bloqueios", "erros", "incompleto")},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
