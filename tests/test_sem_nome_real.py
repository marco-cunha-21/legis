"""Nenhum nome de pessoa real fora de dados/ e pesquisa/resultados/ (regra em docs/fixtures.md).

A lista (sha256 do nome normalizado) fica fora do público, no repositório de trabalho, porque sha256 sem sal de nome se
reverte por dicionário. O teste a lê do caminho em LEGIS_NOMES_REAIS e só pula quando a variável não existe; com a
variável apontando para um arquivo que não existe, falha.

A lista tem oito partes:
- `completos`: nome completo, nome parlamentar, nome civil, variações e apelidos de todos os cadastros reais, mais as
  subsequências de duas a seis palavras e o par prenome + sobrenome;
- `tokens`: cada palavra de nome com quatro letras ou mais que não é palavra comum, prenome muito comum nem sobrenome
  muito comum (Silva, Santos...);
- `codigos`: os códigos reais (CodigoParlamentar, ids das casas) com quatro dígitos ou mais; o de quatro dígitos só conta
  em linha com palavra de pessoa (parlamentar, senador, id...), porque colide com ano e contagem;
- `prenomes`: prenomes em uso por 5 candidatos ou mais (TSE, 2024), os únicos que lista de palavras sem contexto
  (`LISTAS`) pode ter.
- `ids`: os ids reais por casa (assembleias, câmaras municipais pelo código IBGE, Câmara e Senado), curtos inclusive;
- `fonetica`: a chave sonora de cada palavra de nome, para a grafia próxima;
- `prenomes_raros`: prenomes em uso por 1 a 299 candidatos, que junto de cargo são nome de gente;
- `comuns_fonetica`: palavras comuns, que a conferência de grafia próxima não acusa.

O texto é normalizado antes da busca: caixa, acento, quebra de linha, camelCase, URL (%20) e entidade HTML (&aacute;) não
escondem nome. A sequência de
palavras corre pelo arquivo inteiro, então nome quebrado entre duas linhas é achado. Roda sobre `git ls-files` ou,
fora de um repositório git (a árvore de `git archive`), sobre os arquivos de texto da árvore.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import unicodedata
from pathlib import Path
from urllib.parse import unquote
import html

import pytest

RAIZ = Path(__file__).resolve().parents[1]
_LISTA = os.environ.get("LEGIS_NOMES_REAIS")
if not _LISTA:
    pytest.skip("sem LEGIS_NOMES_REAIS (a lista de nomes reais fica no repositório de trabalho)", allow_module_level=True)
assert Path(_LISTA).exists(), f"LEGIS_NOMES_REAIS aponta para {_LISTA}, que não existe"
_D = json.loads(Path(_LISTA).read_text())
H, H1, HC, HP = set(_D["completos"]), set(_D["tokens"]), set(_D["codigos"]), set(_D["prenomes"])
IDS = {casa: set(v) for casa, v in _D["ids"].items()}
FON, HPR, HCF = set(_D["fonetica"]), set(_D["prenomes_raros"]), set(_D["comuns_fonetica"])
FORA = ("dados/", "pesquisa/resultados/")
PULAR_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache"}

# Exceções da regra (docs/fixtures.md): (sha256 da forma normalizada, arquivo ou "*" para qualquer um, motivo). O sha256
# é para o nome não aparecer aqui; a sequência inteira é pulada. Só topônimo, palavra de código que coincide com
# nome e número que coincide com código (segundo de áudio, código de evento).
EXCECOES = [
# <excecoes>
    ("3683e5af40a71868f845acc390c6d8f9b063ce3172c31d471fd91c4a39863f7c", "*",
     "topônimo: distrito estadual de PE"),
    ("b95ca981537e1423342966614d43fd5e74ed37f087004dba26f907a3dfa1efa5", "*",
     "topônimo: rua de Itaperuna (RJ)"),
    ("868979a772d33afa50b867e3a1905e98c5184d087b84f520a3a09241e7ca0d6d", "coleta/votos_municipais/conferir.py",
     "topônimo: município do PR"),
    ("d7defa0f4a1b054897587c6d338e45affb0622499188c8626e150475114f29b1", "coleta/tse/eleitos_municipais.py",
     "topônimo: município do PA"),
    ("b62645156f7747187beb315a578aca4182cd37bbec3ae39261b622e7b17addc0", "coleta/tse/eleitos_municipais.py",
     "topônimo: município do PA"),
    ("bc60658f292c2897ef9cd33f080079757cdc2b6a07687219413e6116eb1bf027", "coleta/pec/trilha.py",
     "palavra de código: a palavra Câmara escrita como expressão regular"),
# </excecoes>
]
# Lista de palavras sem contexto (uma por linha): pode ter prenome em uso (5 candidatos ou mais no TSE), nunca apelido
# nem prenome raro ou sobrenome, que identificam sozinhos; sem contexto, palavras vizinhas não formam nome.
LISTAS = ("coleta/ceap/prenomes.txt",)
# A citação de autoria do dono (README, CITATION, LICENSE, pyproject) é a outra exceção: o nome vem de CITATION.cff.
AUTORIA = ("README.md", "CITATION.cff", "LICENSE", "pyproject.toml")


def _dono() -> set[str]:
    c = RAIZ / "CITATION.cff"
    if not c.exists():
        return set()
    t = c.read_text(encoding="utf-8")
    return {w for m in re.finditer(r"(?:family|given)-names:\s*\"([^\"]+)\"", t) for w, _ in _palavras(m.group(1))}


# código de quatro dígitos colide com ano, limite e contagem: só conta perto de palavra de pessoa
CONTEXTO_CODIGO = re.compile(r"(?i)parlamentar|senador|deputad|perfil|\bid\b|autor|relator|vereador")


def _sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


# Letras de outro alfabeto que se passam por latinas (homóglifos): cirílico e grego mais comuns.
_CONFUSAVEIS = {0x0430: 97, 0x0435: 101, 0x043e: 111, 0x0440: 112, 0x0441: 99, 0x0443: 121, 0x0445: 120, 0x0456: 105, 0x0458: 106, 0x0455: 115, 0x0410: 65, 0x0412: 66, 0x0415: 69, 0x041a: 75, 0x041c: 77, 0x041d: 72, 0x041e: 79, 0x0420: 80, 0x0421: 67, 0x0422: 84, 0x0425: 88, 0x0406: 73, 0x0408: 74, 0x0405: 83, 0x0501: 100, 0x0261: 103, 0x03b1: 97, 0x03b5: 101, 0x03bf: 111, 0x03c1: 112, 0x03c4: 116, 0x03c5: 117, 0x03c7: 120, 0x0391: 65, 0x0392: 66, 0x0395: 69, 0x0397: 72, 0x0399: 73, 0x039a: 75, 0x039c: 77, 0x039d: 78, 0x039f: 79, 0x03a1: 80, 0x03a4: 84, 0x03a7: 88, 0x03a5: 89, 0x0396: 90}   # código de origem: código da letra latina
_INVISIVEIS = re.compile("[\u00ad\u200b\u200c\u200d\u2060\ufeff]")      # hífen invisível, largura zero


def normalizar_texto(texto: str) -> str:
    """O que esconderia nome sem mudar o que se lê: escape JSON (\\u00ea), forma de compatibilidade (largura cheia,
    ligaduras: NFKC), caractere invisível, homóglifo de outro alfabeto, letras separadas por ponto ("F.u.l.a.n.o") e
    hifenização na quebra de linha ("Fula-\\nno"). Nome escrito de trás para frente não é desfeito (limite escrito em
    docs/fixtures.md).
    O número de linhas não muda: a palavra hifenizada é juntada na linha de cima."""
    texto = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), texto)
    texto = unicodedata.normalize("NFKC", texto)
    texto = _INVISIVEIS.sub("", texto).translate(_CONFUSAVEIS)
    # letras soltas separadas por ponto ("F.u.l.a.n.o"): três ou mais viram a palavra ("S.A." vira "SA", sem efeito)
    texto = re.sub(r"(?<![\w.])(?:[A-Za-zÀ-ÿ]\.){2,}[A-Za-zÀ-ÿ](?![\w])\.?", lambda m: m.group(0).replace(".", ""), texto)
    return re.sub(r"([A-Za-zÀ-ÿ])-[ \t]*\n([ \t]*)([a-zà-ÿ]+)", lambda m: m.group(1) + m.group(3) + "\n" + m.group(2), texto)


def _palavras(texto: str) -> list[tuple[str, int]]:
    """(palavra normalizada, linha) de todo o texto; camelCase vira duas palavras."""
    out = []
    for n, linha in enumerate(normalizar_texto(texto).split("\n"), 1):
        linha = html.unescape(unquote(linha.replace("+", " ")))   # "Fulano%20Exemplo" em URL, "&aacute;" em HTML
        linha = re.sub(r"([a-zà-ÿ])([A-ZÀ-Ý])", r"\1 \2", linha)
        for w in re.findall(r"[a-z0-9]+", _sem_acento(linha).lower()):
            out.append((w, n))
    return out


def nomes_reais(texto: str, autoria: bool = False, lista: bool = False, arquivo: str = "") -> list[str]:
    out = []
    HE = {e for e, onde, _ in EXCECOES if onde in ("*", arquivo)}
    p = _palavras(texto)
    ws = [w for w, _ in p]
    dono = _dono() if autoria else set()
    pular = set()
    for i in range(len(ws)):
        for k in range(1, 7):
            if i + k <= len(ws) and _h(" ".join(ws[i:i + k])) in HE:
                pular.update(range(i, i + k))
    for i, (w, n) in enumerate(p):
        if i in pular:
            continue
        for k in range(2, 7) if not lista else ():
            if i + k <= len(ws) and _h(" ".join(ws[i:i + k])) in H and not set(ws[i:i + k]) <= dono \
                    and not pular & set(range(i, i + k)):
                out.append(f"linha {n}: nome")
                break
        if len(w) >= 4 and not w.isdigit() and _h(w) in H1 and w not in dono and not (lista and _h(w) in HP):
            out.append(f"linha {n}: palavra de nome")
    for n, linha in enumerate(normalizar_texto(texto).split("\n"), 1):
        for c in re.findall(r"(?<![0-9A-Fa-f])\d{4,}(?![0-9A-Fa-f])", linha):
            if _h(c) in HC and _h(c) not in HE and (len(c) >= 5 or CONTEXTO_CODIGO.search(linha)):
                out.append(f"linha {n}: código {c}")
    return out


# --- id curto junto de nome -----------------------------------------------------------------------------------------
# Em teste e fixture, um id em posição de id de pessoa ("id": n, P(n, ...), /parlamentar/n, "parlamentar": n,
# CodigoParlamentar) na mesma linha de um nome de pessoa (duas palavras com maiúscula entre aspas) não pode existir na
# fonte real que a linha ou o arquivo usa. Fontes conferidas, as que os testes usam: o SAPL e o cadastro da
# assembleia que o arquivo cita (sapl.al.xx, "al-xx" ou sapl_assembleia(..., "XX")), a câmara municipal cujo código
# IBGE está na mesma linha e o Senado quando a linha fala de senador. A lista traz, por casa, o sha256 de todos os ids
# reais, curtos inclusive. Limite: id sem nome na linha, ou de casa que o arquivo não cita, não é conferido.
_NOME_NA_LINHA = re.compile(   # nome de pessoa entre aspas: duas palavras com maiúscula ou mais, título opcional
    r"""["'](?!(?:Sess[ãa]o|Comiss[ãa]o|Projeto|Partido|Mesa|Casa|Câmara|Camara|Assembleia|Senado)\b)"""
    r"""(?:Dra?\.?\s+)?[A-ZÀ-Ý][A-Za-zÀ-ÿ'’]+(?:\s+(?:d[aeo]s?\s+)?[A-ZÀ-Ý][A-Za-zÀ-ÿ'’]+)+["']""")
_ID_DE_PESSOA = re.compile(r"""["'](?:id|parlamentar|CodigoParlamentar|codigoParlamentar)["']\s*:\s*["']?(\d+)"""
                           r"""|\bP\((\d+),|/parlamentar/(\d+)|/senador/(\d+)""")


def _assembleias(texto: str) -> set[str]:
    ufs = re.findall(r"sapl\d?\.al\.([a-z]{2})\.|[\"']al-([a-z]{2})[\"']|sapl_assembleia\([^)]*[\"']([A-Z]{2})[\"']", texto)
    return {"al-" + u.lower() for t in ufs for u in t if u}


def ids_reais_junto_de_nome(texto: str) -> list[str]:
    al = _assembleias(texto)
    out = []
    for n, linha in enumerate(texto.split("\n"), 1):
        if not _NOME_NA_LINHA.search(linha):
            continue
        casas = set(al) | {"mun:" + i for i in re.findall(r"(?<!\d)(\d{7})(?!\d)", linha)}
        if re.search(r"(?i)senad|CodigoParlamentar", linha):
            casas.add("senado")
        for g in _ID_DE_PESSOA.findall(linha):
            x = next(v for v in g if v)
            if any(_h(x) in IDS.get(c, ()) for c in casas):
                out.append(f"linha {n}: id {x}")
    return out


# --- grafia variante -------------------------------------------------------------------------------------------------
# 1. Prenome em uso por poucos (1 a 299 candidatos no TSE, quatro letras ou mais) logo depois de vereador(a), senador(a)
#    ou deputado(a), ou logo antes ("Fulana, vereadora"): junto de cargo, o prenome é nome de gente, mesmo fora do
#    cadastro.
# 2. Grafia fonética próxima de palavra de nome do cadastro: a chave sonora do projeto (legis/correcao_lexica.chave)
#    da palavra bate com a de uma palavra de nome; em palavra longa (chave de oito letras ou mais) vale também uma
#    letra a mais ou a menos. Só palavra com maiúscula e cinco letras ou mais, fora das palavras comuns. Chave curta
#    com uma letra de diferença ficou de fora: dava mais de mil falsos positivos em nomes inventados e verbos.
_CARGO = r"(?:vereador|vereadora|senador|senadora|deputado|deputada)"
_PAL = r"[A-ZÀ-Ý][A-Za-zÀ-ÿ'’]+"
_DEPOIS = re.compile(rf"(?i:\b{_CARGO})\s+({_PAL}(?:\s+{_PAL})?)")
_ANTES = re.compile(rf"({_PAL}),?\s+(?:o\s+|a\s+)?(?i:{_CARGO})\b")


def _chave():
    import importlib.util
    import sys
    if "correcao_lexica_detector" not in sys.modules:
        spec = importlib.util.spec_from_file_location("correcao_lexica_detector", RAIZ / "legis" / "correcao_lexica.py")
        m = importlib.util.module_from_spec(spec)
        sys.modules["correcao_lexica_detector"] = m
        spec.loader.exec_module(m)
    return sys.modules["correcao_lexica_detector"].chave


def grafias_variantes(texto: str, arquivo: str = "") -> list[str]:
    HE = {e for e, onde, _ in EXCECOES if onde in ("*", arquivo)}
    texto = normalizar_texto(texto)
    chave = _chave()
    out = []
    for n, linha in enumerate(texto.split("\n"), 1):
        for m in list(_DEPOIS.finditer(linha)) + list(_ANTES.finditer(linha)):
            for w in m.group(1).split():
                k = " ".join(x for x, _ in _palavras(w))
                if len(k) >= 4 and k.isalpha() and _h(k) in HPR and _h(k) not in HE:
                    out.append(f"linha {n}: prenome {w!r} junto de cargo")
        for w in re.findall(r"(?<![\w-])[A-ZÀ-Ý][a-zà-ÿ]{4,}", linha):
            n_ = " ".join(x for x, _ in _palavras(w))
            if _h(n_) in H1 or _h(n_) in HE or _h(n_) in HCF:
                continue                                    # nome exato (outra conferência), exceção ou palavra comum
            k = chave(w)
            viz = {k[:i] + k[i + 1:] for i in range(len(k))} if len(k) >= 8 else set()
            if k and any(_h(v) in FON for v in {k} | viz):
                out.append(f"linha {n}: grafia próxima de nome {w!r}")
    return out


# Id em link de perfil de assembleia, em qualquer arquivo (código, doc, teste): o host diz a casa, e o id não pode
# existir nela, nem com um 9 na frente de um id que existe. Conferido: sapl/al.xx.leg.br, al.xx.gov.br e os hosts próprios de RJ, SC, MG e SE.
_HOST_UF = {"alerj": "rj", "alesc": "sc", "almg": "mg", "aleselegis": "se"}
_URL_PESSOA = re.compile(r"(?:\bal\.([a-z]{2})\.(?:leg|gov)\.br|(alerj|alesc|almg|aleselegis))[^\s\"'<>]*?"
                         r"(?:/parlamentar/|/deputados?/|PerfilDeputado/|[?&]id=)(\d+)")


def ids_reais_em_url(texto: str) -> list[str]:
    out = []
    for n, linha in enumerate(texto.split("\n"), 1):
        for uf, host, x in _URL_PESSOA.findall(linha):
            casa = "al-" + (uf or _HOST_UF[host])
            if _h(x) in IDS.get(casa, ()):
                out.append(f"linha {n}: id {x} de {casa} em link de perfil")
            elif x[0] == "9" and len(x) >= 4 and _h(x[1:].lstrip("0") or "0") in IDS.get(casa, ()):
                out.append(f"linha {n}: id {x} de {casa} em link de perfil (9 na frente de id real)")
    return out


# --- id derivado de id real ------------------------------------------------------------------------------------------
# Id inventado não pode ser id real disfarçado. Acusa o número que, trocado só o primeiro dígito, cai num código da
# Câmara ou do Senado (o "9" + resto que já foi usado aqui): em qualquer linha quando ele começa por 9 (quatro a seis
# dígitos), e em linha com palavra de pessoa ou chave de id quando tem cinco ou seis; e, em qualquer linha, o número de 4 ou 5 dígitos começado por 9 cujo resto (três dígitos ou mais) é
# código da Câmara ou do Senado. Limites: deslocamento constante qualquer não é conferido, porque toda sequência fixa
# (990880, 990881...) cairia em algum id real denso; e id curto de assembleia ou de câmara municipal (1 a 4 dígitos,
# quase todo número pequeno é id de alguma casa) só é conferido pela regra de id junto de nome.
_TODOS_IDS = set().union(*IDS.values()) | HC
_IDS_FEDERAIS = IDS.get("senado", set()) | IDS.get("camara", set()) | HC     # Senado, Câmara e códigos de 4+ dígitos
_CTX_ID = re.compile(r"(?i)parlamentar|senador|deputad|perfil|\bid\b|[\"']id[\"']|autor|relator|vereador|codigo|c[oó]digo")


def ids_derivados(texto: str) -> list[str]:
    out = []
    for n, linha in enumerate(texto.split("\n"), 1):
        ctx = bool(_CTX_ID.search(linha))
        for x in re.findall(r"(?<![0-9A-Fa-f.,/-])(\d{4,6})(?![0-9A-Fa-f])", linha):
            if _h(x) in _TODOS_IDS or x == "9999":
                continue                                  # o próprio id real é a outra conferência; 9999 é sentinela
            resto = x[1:]
            achado = None
            if (ctx and len(x) >= 5) or x[0] == "9":
                for d in "123456789":
                    cand = d + resto
                    if d != x[0] and not (len(cand) == 4 and 1900 <= int(cand) <= 2099) and _h(cand) in _IDS_FEDERAIS:
                        achado = d + "…"
                        break
            if not achado and x[0] == "9" and len(x) in (4, 5) and len(resto.lstrip("0")) >= 3 \
                    and _h(resto.lstrip("0")) in _IDS_FEDERAIS:
                achado = "9 + id"
            if achado:
                out.append(f"linha {n}: id {x} derivado de id real ({achado})")
        # a sequência inventada deste repositório começa por 990; o resto dela não pode ser id real de casa nenhuma
        for x in re.findall(r"(?<![0-9A-Fa-f.,/-])990(\d{1,5})(?![0-9A-Fa-f])", linha):
            if _h(x.lstrip("0") or "0") in _TODOS_IDS:
                out.append(f"linha {n}: id 990{x} é 990 seguido de id real")
    return out


def _arquivos() -> list[str]:
    r = subprocess.run(["git", "ls-files"], cwd=RAIZ, capture_output=True, text=True)
    if r.returncode == 0 and (RAIZ / ".git").exists():
        fs = r.stdout.split("\n")
    else:
        fs = []
        for d, dirs, arqs in os.walk(RAIZ):
            dirs[:] = [x for x in dirs if x not in PULAR_DIRS]
            fs += [os.path.relpath(os.path.join(d, a), RAIZ) for a in arqs]
    return sorted(f for f in fs if f and not f.startswith(FORA))


BINARIOS = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".woff", ".woff2", ".ttf", ".otf", ".pdf", ".zip", ".gz",
            ".parquet", ".wav", ".mp3", ".mp4", ".sqlite")


def _texto(p: Path) -> str | None:
    """Texto do arquivo: UTF-8, UTF-16 (pelo BOM ou pelo padrão de NUL alternado), e arquivo com NUL perdido no meio
    lido sem os NUL. Só os formatos binários de BINARIOS ficam de fora."""
    if p.suffix.lower() in BINARIOS:
        return None
    b = p.read_bytes()
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b.decode("utf-16", errors="replace")
    if b"\0" in b[:4096]:
        amostra = b[:4096]
        if amostra[1::2].count(0) > len(amostra) // 4:
            return b.decode("utf-16-le", errors="replace")
        if amostra[0::2].count(0) > len(amostra) // 4:
            return b.decode("utf-16-be", errors="replace")
        b = b.replace(b"\0", b"")
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("latin-1")


def test_nenhum_nome_real_fora_de_dados_e_resultados():
    achados, lidos = {}, 0
    for f in _arquivos():
        p = RAIZ / f
        if not p.is_file():
            continue
        t = _texto(p)
        if t is None:
            nome = nomes_reais(f.replace("/", " ").replace("_", " "), arquivo=f)   # binário: só o nome do arquivo
            if nome:
                achados[f] = [f"nome do arquivo: {x}" for x in nome]
            continue
        lidos += 1
        a = nomes_reais(t, autoria=f in AUTORIA, lista=f in LISTAS, arquivo=f)
        a += [f"nome do arquivo: {x}" for x in nomes_reais(f.replace("/", " ").replace("_", " "), arquivo=f)]
        if f not in LISTAS:
            a += grafias_variantes(t, f) + ids_reais_em_url(t) + ids_derivados(t)
        if a:
            achados[f] = a[:5] + ([f"... e mais {len(a) - 5}"] if len(a) > 5 else [])
    assert lidos > 100, f"só {lidos} arquivos lidos"
    assert not achados, achados


def test_nenhum_id_real_junto_de_nome_em_teste():
    achados = {}
    for f in _arquivos():
        if not (f.startswith("tests/") or f == "scripts/gerar_fixtures.py") or f == "tests/test_sem_nome_real.py":
            continue
        t = _texto(RAIZ / f)
        if t is None:
            continue
        a = ids_reais_junto_de_nome(t)
        if a:
            achados[f] = a[:5] + ([f"... e mais {len(a) - 5}"] if len(a) > 5 else [])
    assert not achados, achados


def _vereadores_publicos():
    import yaml
    d = yaml.safe_load((RAIZ / "dados" / "cidades" / "goiania.yaml").read_text(encoding="utf-8"))
    return [v["nome_parlamentar"] for v in d["vereadores"]]


def test_controle_positivo_grafia_variante():
    """Os nomes vêm do cadastro público (dados/cidades/goiania.yaml), para nenhum nome real ficar escrito aqui."""
    nomes = _vereadores_publicos()
    prenome = next(n.split()[0] for n in nomes if _h(_palavras(n.split()[0])[0][0]) in HPR)
    assert grafias_variantes(f"# o presidente convidou a vereadora {prenome}")          # prenome raro depois do cargo
    assert grafias_variantes(f"{prenome}, vereadora do bairro")                         # antes do cargo
    chave = _chave()
    longa = next(w for n in nomes for w in n.split() if len(chave(w)) >= 8 and _h(chave(w)) in FON)
    variante = longa + "a"                                                               # uma letra a mais
    assert _h(_palavras(variante)[0][0]) not in H1 and grafias_variantes(f"conserta {variante} para o id")
    assert not grafias_variantes("a vereadora Fulana Exemplo e o Plenário")              # controle negativo


def test_controle_positivo_disfarces_de_texto(tmp_path):
    """Cada disfarce, aplicado a um nome do cadastro público, ainda é achado; o mesmo texto sem nome não."""
    real = next(n for n in _vereadores_publicos() if len(n.split()) >= 2 and len(n.split()[-1]) >= 6)
    a, b = real.split()[0], real.split()[-1]
    disfarces = {
        "escape JSON": "".join(f"\\u{ord(c):04x}" for c in real),
        "largura zero": real.replace(" ", " \u200b").replace(b, b[:2] + "\u200b" + b[2:]),
        "hífen invisível": real.replace(b, b[:3] + "\u00ad" + b[3:]),
        "hifenização na quebra": f"{a} {b[:3]}-\n{b[3:].lower()} disse",
        "homóglifo cirílico": real.translate(str.maketrans("aeoAEO", "аеоАЕО")),
        "largura cheia": "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in real),
        "letras separadas por ponto": " ".join(".".join(p) for p in real.split()),
    }
    for nome, texto in disfarces.items():
        assert texto != real and nomes_reais(texto), nome
    (tmp_path / "u16.txt").write_bytes(("x = " + real).encode("utf-16"))
    (tmp_path / "nul.txt").write_bytes(("x = " + real).encode("utf-8").replace(b" ", b" \0", 1))
    for arq in ("u16.txt", "nul.txt"):
        assert nomes_reais(_texto(tmp_path / arq)), arq
    assert nomes_reais(f"tests/fixtures/{_palavras(real)[0][0]}_{_palavras(real)[-1][0]}.json".replace("/", " ").replace("_", " "))
    assert not nomes_reais("Fulano\u200b Exemplo, \\u0046ulana Exemplo")                   # controle negativo
    assert not nomes_reais("F.u.l.a.n.o E.x.e.m.p.l.o, S.A.")                                # pontos sem nome real


def test_controle_positivo_entidade_html():
    from html.entities import codepoint2name
    real = next(n for n in _vereadores_publicos() if len(n.split()) >= 2 and any(ord(c) in codepoint2name and c.isalpha()
                                                                                 for c in n))
    cifrado = "".join(f"&{codepoint2name[ord(c)]};" if ord(c) in codepoint2name and c.isalpha() else c for c in real)
    assert "&" in cifrado and nomes_reais(cifrado.replace(" ", "&nbsp;"))


def test_controle_positivo_id_derivado():
    # o código real vem da própria lista, para nenhum código real ficar escrito aqui
    real = next(str(i) for i in range(10 ** 3, 10 ** 4) if _h(str(i)) in IDS["senado"] and i // 1000 != 9
                and not 1900 <= i <= 2099)
    assert ids_derivados(f'"id": "9{real[1:]}"')                    # primeiro dígito trocado por 9
    assert ids_derivados(f"processo 9{real}")                        # 9 + id real, sem contexto
    assert not ids_derivados('"id": "990880"')                       # a sequência fixa passa
    curto = _id_real_da_lista("al-pb")
    assert ids_derivados(f'"id": "990{int(curto):03d}"')             # 990 seguido de id real
    assert ids_derivados("câmara 990" + f"0{int(curto):03d}")        # também com sete dígitos e sem contexto


def test_controle_positivo_id_real_em_link_de_perfil():
    # o id vem dos dados públicos (dados/cidades/documentos-das-casas.json, ALPB), para nenhum id real ficar escrito aqui
    real = _id_real_da_lista("al-pb")
    assert ids_reais_em_url(f"https://sapl.al.pb.leg.br/parlamentar/{real}")
    nove = "9" + _id_real_da_lista("al-pb", 3)
    assert ids_reais_em_url("https://sapl.al.pb.leg.br/parlamentar/" + nove)              # 9 na frente de id real
    assert not ids_reais_em_url("https://www.al.mt.gov.br/parlamento/deputados/990597/perfil "
                                "https://aleselegis.al.se.leg.br/spl/parlamentar.aspx?id=990582")


def _id_real_da_lista(casa: str, digitos: int | None = None) -> str:
    """Um id real lido da lista (por busca nos números pequenos), para nenhum id real ficar escrito neste arquivo."""
    faixa = range(10 ** (digitos - 1), 10 ** digitos) if digitos else range(1, 100000)
    return next(str(i) for i in faixa if _h(str(i)) in IDS[casa])


def test_controle_positivo_id_curto_real():
    # o id real vem da própria lista (o menor número cujo sha256 está entre os ids da ALPB); o 902 não existe lá
    real = _id_real_da_lista("al-pb")
    assert ids_reais_junto_de_nome(f'C.sapl_assembleia("h", 20, "PB")\nparl = [P({real}, "Dr Fulana Exemplo", False, True)]')
    assert not ids_reais_junto_de_nome('C.sapl_assembleia("h", 20, "PB")\nparl = [P(902, "Dr Fulana Exemplo", False, True)]')


def test_controle_positivo_nome_do_cadastro_publico_e_achado():
    import yaml
    d = yaml.safe_load((RAIZ / "dados" / "cidades" / "goiania.yaml").read_text(encoding="utf-8"))
    real = next(v["nome_parlamentar"] for v in d["vereadores"] if len(v["nome_parlamentar"].split()) >= 2)
    assert nomes_reais(f'fala = "Com a palavra o vereador {real}."')
    a, b = real.split(" ", 1)
    assert nomes_reais(f"# o vereador {a.upper()}\n# {b.lower()} falou")       # caixa e quebra de linha
    assert not nomes_reais('fala = "Com a palavra o vereador Fulano Exemplo."')
