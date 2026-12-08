"""Benchmark de transcrição contra as notas taquigráficas do Senado.

O Senado publica nos dados abertos as notas taquigráficas de cada sessão junto
com o áudio de cada trecho:

    GET /dadosabertos/taquigrafia/notas/sessao/{idSessao}

devolve a sessão em quartos (trechos de cerca de 4 minutos). Cada quarto traz o
texto, com o nome de quem fala em cada turno ("O SR. PRESIDENTE (...) –"), a
hora de início e fim e `linkAudio`, o áudio oficial do mesmo trecho. Áudio e
referência humana já vêm alinhados pela própria Casa.

Ressalvas:

- A taquigrafia é texto editado: tira hesitação, repetição e muleta e ajusta
  concordância. O WER contra ela é a distância até o registro oficial e
  superestima o erro de escuta. Remoções e substituições saem separadas, para
  distinguir "o taquígrafo limpou" (inserção do reconhecimento) de "o
  reconhecimento errou".
- O nome do orador nos cabeçalhos é uma referência de atribuição muito boa,
  mas o cabeçalho não é falado e sai do texto antes do WER.
- Senado não é câmara municipal: microfone melhor, fala mais formal, nomes
  mais conhecidos. O número é teto para a câmara, não estimativa dela.
- A referência de cada quarto é recortada no trecho ancorado pela hipótese, e
  esse trecho muda com a configuração; comparar configurações exige a mesma
  referência (ver `pesquisa/reproduzir.py`).

Rede: só legis.senado.leg.br. O JSON vem de /dadosabertos/ (cliente com a
exceção de robots descrita em `legis/senado.py`). O áudio vem do endereço que o
próprio JSON publica em `linkAudio` (/escriba-servicosweb/sessao/audio), cuja
página aponta o arquivo em /escriba-servicosweb/sessao/stream. A função que
baixa recusa qualquer outro caminho.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from legis import rede
from legis.armazenamento import Armazem, ErroArmazenamento, agora_utc
from legis.censo import ua_de

CASA = "senado"
HOST = "legis.senado.leg.br"
CAMINHOS_AUDIO = ("/escriba-servicosweb/sessao/audio", "/escriba-servicosweb/sessao/stream")
UA = ua_de("referencia taquigrafica e audio oficial de sessoes do Senado")
PAUSA_S = 3.0
RAIZ_REF = Path("dados") / CASA / "referencia"
MIN_PALAVRAS = 120          # quarto com menos que isso é intervalo, chamada ou silêncio

_STREAM = re.compile(r'src="(?:https?:)?//legis\.senado\.leg\.br(/escriba-servicosweb/sessao/stream\?arq=[^"]+)"')


class ForaDoEscopo(ErroArmazenamento):
    """Endereço fora do que o JSON oficial publica. Não se pede."""


# ---------------------------------------------------------------------------
# Texto taquigráfico
# ---------------------------------------------------------------------------

# "O SR. FULANO (Bloco/PARTIDO - UF. Para discursar.) –"
# "A SRA. PRESIDENTE (Fulana. Bloco/...) –"
#
# Aparte (correção de 06/11/2026, registrada em pesquisa/protocolos/pergunta-e-hipoteses.md antes de
# qualquer comparação nova): quem aparteia vem em caixa mista e no começo da
# linha, "O Sr. <nome> (Bloco Parlamentar Exemplo/PX - ZZ) –".
# O padrão só aceitava caixa alta, então o cabeçalho do aparte ficava dentro do
# texto falado (42 palavras em 9.675 nos 24 quartos, contadas como remoção de
# toda configuração) e a fala do aparteante saía com o rótulo do orador
# principal na medida de atribuição. Na forma em caixa mista o parêntese é
# obrigatório e o cabeçalho tem de abrir a linha: "o Sr. Presidente" dito em
# plenário não tem nem uma coisa nem outra.
_INFO = r"\((?P<{g}>[^()]*(?:\([^()]*\)[^()]*)*)\)"
_CABECALHO = re.compile(
    r"\b(?P<art>O SR\.|A SRA\.)\s+(?P<rot>[A-ZÁÉÍÓÚÂÊÔÃÕÇÜ][A-ZÁÉÍÓÚÂÊÔÃÕÇÜ .'\-]{1,60}?)\s*"
    r"(?:" + _INFO.format(g="info") + r")?\s*[–—-]\s+"
    r"|(?m:^)(?P<art2>O Sr\.|A Sra\.)\s+(?P<rot2>[A-ZÁÉÍÓÚÂÊÔÃÕÇÜ][\wÀ-ÿ .'\-]{1,60}?)\s*"
    + _INFO.format(g="info2") + r"\s*[–—-]\s+")
# Rubricas da taquigrafia: não foram faladas.
_RUBRICA = re.compile(
    r"\((?:Pausa|Palmas|Risos|Soa a campainha|Manifesta[çc][ãa]o[^)]*|Interven[çc][ãa]o fora do microfone[^)]*|"
    r"Fora do microfone[^)]*|Procede-se[^)]*|Tumulto[^)]*|Apupos[^)]*|Apoiamento[^)]*|Vaias[^)]*|"
    r"Inaud[ií]vel[^)]*|Muito bem[^)]*)\.?\)", re.I)


def turnos(texto: str) -> list[dict[str, str]]:
    """Separa o quarto em turnos: [{"orador": ..., "texto": ...}].

    O orador é o nome no cabeçalho. Para presidente o nome vem dentro do
    parêntese ("PRESIDENTE (<nome>. ...)"); fica `presidente` + nome.
    Texto antes do primeiro cabeçalho é continuação do quarto anterior, com
    orador `?`, não se inventa quem é.
    """
    saida: list[dict[str, str]] = []
    pos = 0
    atual = "?"
    for m in _CABECALHO.finditer(texto):
        trecho = texto[pos:m.start()].strip()
        if trecho:
            saida.append({"orador": atual, "texto": trecho})
        rot = re.sub(r"\s+", " ", m.group("rot") or m.group("rot2")).strip().upper()
        info = (m.group("info") or m.group("info2") or "").strip()
        if rot.upper().startswith("PRESIDENTE") and info:
            nome = info.split(".")[0].strip()
            atual = f"PRESIDENTE: {nome}"
        else:
            atual = rot
        pos = m.end()
    resto = texto[pos:].strip()
    if resto:
        saida.append({"orador": atual, "texto": resto})
    return saida


def falado(texto: str) -> str:
    """Só o que foi dito: sem cabeçalhos de orador e sem rubricas."""
    corpo = " ".join(t["texto"] for t in turnos(texto))
    return re.sub(r"\s+", " ", _RUBRICA.sub(" ", corpo)).strip()


# ---------------------------------------------------------------------------
# Escolha dos quartos
# ---------------------------------------------------------------------------

def _itens(q: dict) -> list[dict]:
    """`itens` vem como lista, como objeto único ou com strings no meio."""
    x = q.get("itens") or []
    if isinstance(x, dict):
        x = x.get("item") or [x]
    if isinstance(x, dict):
        x = [x]
    return [i for i in x if isinstance(i, dict)]


def quartos_da_sessao(notas: dict) -> list[dict[str, Any]]:
    nt = notas.get("notasTaquigraficas") or notas
    sessao = (nt.get("dadosSessao") or {})
    out = []
    todos = sorted(nt.get("quartos") or [], key=lambda q: int(q.get("sequencia") or 0))
    for i, q in enumerate(todos):
        texto = q.get("texto") or ""
        if not texto.strip() or not q.get("linkAudio"):
            continue
        out.append({
            # Os taquígrafos repartem o texto entre quartos pelo sentido, não
            # pelo relógio: a frase que começa no fim de um trecho de áudio
            # costuma estar escrita no quarto seguinte. Os vizinhos entram para
            # o alinhamento por âncoras em `medir_quarto`.
            "texto_anterior": (todos[i - 1].get("texto") or "") if i > 0 else "",
            "texto_seguinte": (todos[i + 1].get("texto") or "") if i + 1 < len(todos) else "",
            "codigo": int(q["codigo"]),
            "sequencia": q.get("sequencia"),
            "inicio": q.get("dataInicio"),
            "fim": q.get("dataFim"),
            "texto": texto,
            "link_audio": q["linkAudio"],
            "sessao_codigo": sessao.get("codigo"),
            "sessao_descricao": f"{sessao.get('descricao') or ''}, {sessao.get('dataExtenso') or ''}".strip(", "),
            "palavras": len(falado(texto).split()),
            "oradores": sorted({t["orador"] for t in turnos(texto)} - {"?"}),
            # A taquigrafia também publica, por quarto, a lista estruturada de
            # quem tem a palavra, com o código do parlamentar. É a referência
            # de atribuição: id oficial, não nome lido de cabeçalho.
            "falas": [{"nome": (i.get("orador") or {}).get("nome") or i.get("nomeOrador"),
                       "codigo_parlamentar": (i.get("orador") or {}).get("codigoOriginal"),
                       "tipo": (i.get("orador") or {}).get("nomeTipo"),
                       "papel": i.get("papelPalavra")}
                      for i in _itens(q) if i.get("tipo") == "Palavra"],
        })
    return out


def amostrar(quartos: Sequence[dict[str, Any]], k: int, semente: int) -> list[dict[str, Any]]:
    """k quartos com fala de verdade, sorteados com semente fixa (reprodutível).

    O sorteio é sobre quartos com pelo menos MIN_PALAVRAS faladas: a medição é
    de fala, e um quarto de chamada nominal ou intervalo mediria silêncio.
    """
    elegiveis = sorted((q for q in quartos if q["palavras"] >= MIN_PALAVRAS),
                       key=lambda q: q["codigo"])
    rng = random.Random(semente)
    return sorted(rng.sample(elegiveis, min(k, len(elegiveis))), key=lambda q: q["codigo"])


# ---------------------------------------------------------------------------
# Áudio
# ---------------------------------------------------------------------------

Abrir = Callable[[urllib.request.Request, float], Any]


def _abrir_padrao(req: urllib.request.Request, timeout: float):
    """O pedido real, pelas regras de legis/rede.py: robots.txt conferido antes, e 401, 403 ou 429 param o host."""
    rede.conferir(req.full_url)
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 429):
            raise rede.parar(req.full_url, e.code, e.headers) from None
        raise


def _no_escopo(url: str) -> str:
    p = urllib.parse.urlsplit(url if "://" in url else "https:" + url)
    if p.netloc != HOST or not p.path.startswith(CAMINHOS_AUDIO):
        raise ForaDoEscopo(f"{url}: fora de {HOST}{CAMINHOS_AUDIO}")
    return urllib.parse.urlunsplit(("https", p.netloc, p.path, p.query, ""))


def _get(url: str, abrir: Abrir, timeout: float = 120.0) -> tuple[bytes, str]:
    req = urllib.request.Request(_no_escopo(url), headers={"User-Agent": UA})
    with abrir(req, timeout) as r:
        return r.read(), (r.headers.get("Content-Type") or "")


def url_do_arquivo(link_audio: str, abrir: Abrir = _abrir_padrao) -> str:
    """A página de `linkAudio` é um player; o arquivo é o `src` do <audio>."""
    corpo, _ = _get(link_audio, abrir, 60.0)
    m = _STREAM.search(corpo.decode("utf-8", "replace"))
    if not m:
        raise ErroArmazenamento(f"{link_audio}: página sem <audio src> do escriba")
    return _no_escopo(f"https://{HOST}{m.group(1)}")


def escrever_referencia(q: dict[str, Any], raiz_ref: Path = RAIZ_REF) -> Path:
    raiz_ref.mkdir(parents=True, exist_ok=True)
    ref = {k: q.get(k) for k in ("codigo", "sequencia", "inicio", "fim", "texto", "texto_anterior",
                                 "texto_seguinte", "sessao_codigo", "sessao_descricao", "oradores",
                                 "falas", "link_audio", "palavras")}
    ref["fonte"] = f"https://{HOST}/dadosabertos/taquigrafia/notas/sessao/{q['sessao_codigo']}"
    destino = raiz_ref / f"{sessao_id(q)}.json"
    destino.write_text(json.dumps(ref, ensure_ascii=False, indent=1), encoding="utf-8")
    return destino


def sessao_id(q: dict[str, Any]) -> str:
    return f"q{q['codigo']}"


def baixar_quarto(q: dict[str, Any], abrir: Abrir = _abrir_padrao,
                  dormir: Callable[[float], None] = time.sleep,
                  raiz_ref: Path = RAIZ_REF) -> dict[str, Any]:
    """Áudio original byte a byte + referência, com procedência. Idempotente."""
    arm = Armazem(CASA)
    arm.preparar()
    sid = sessao_id(q)
    escrever_referencia(q, raiz_ref)
    if arm.existe_sessao(sid):
        reg = arm.carregar_sessao(sid)
        if reg.get("original") and arm.verificar_integridade(sid):
            return reg
    arquivo_url = url_do_arquivo(q["link_audio"], abrir)
    dormir(PAUSA_S)
    corpo, tipo = _get(arquivo_url, abrir)
    if not corpo.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")):
        raise ErroArmazenamento(f"{sid}: o arquivo não é MP3 ({corpo[:16]!r}, {tipo!r})")
    destino = arm.dir_originais / f"{sid}.mp3"
    destino.write_bytes(corpo)
    reg = {
        "video_id": sid,
        "cidade": CASA,
        "url": q["link_audio"],
        "titulo": f"Senado — {q['sessao_descricao']}, trecho {q['sequencia']}",
        "status": "baixado",
        "origem": "senado-escriba",
        "referencia": str((raiz_ref / f"{sid}.json")),
        "original": {
            "arquivo": str(destino.relative_to(arm.raiz)),
            "ext": "mp3",
            "url_baixada": arquivo_url,
            "content_type": tipo,
            "filesize": len(corpo),
            "sha256": hashlib.sha256(corpo).hexdigest(),
            "baixado_em": agora_utc(),
        },
    }
    arm.salvar_sessao(reg)
    return reg


# ---------------------------------------------------------------------------
# Medição
# ---------------------------------------------------------------------------

ANCORA_MIN = 5   # palavras seguidas idênticas para contar como âncora

# Rubricas que dizem: aqui há áudio que a taquigrafia não transcreve (vídeo
# exibido, hino, música). O ASR transcreve esse áudio, a referência não tem
# o texto, e o resultado parece erro sem ser. A regra olha só a referência,
# nunca o resultado: quarto com essa rubrica sai do número principal e é
# reportado à parte.
_NAO_TAQUIGRAFADO = re.compile(
    r"\((?:Procede-se [àa] (?:exibi[çc][ãa]o|execu[çc][ãa]o)|Execu[çc][ãa]o d[oa]|Exibi[çc][ãa]o de)[^)]*\)", re.I)


def tem_audio_sem_taquigrafia(*textos: str) -> bool:
    return any(_NAO_TAQUIGRAFADO.search(t or "") for t in textos)


def _ancoras(r: list[str], h: list[str]) -> tuple[int, int, int, int] | None:
    """(a_r, b_r, a_h, b_h): do primeiro ao último bloco comum de >= ANCORA_MIN palavras."""
    import difflib
    blocos = [b for b in difflib.SequenceMatcher(None, r, h, autojunk=False).get_matching_blocks()
              if b.size >= ANCORA_MIN]
    if not blocos:
        return None
    return blocos[0].a, blocos[-1].a + blocos[-1].size, blocos[0].b, blocos[-1].b + blocos[-1].size


# Formas de tratamento: a taquigrafia abrevia ("V. Exa.", "Sr."), quem fala diz
# por extenso ("Vossa Excelência", "Senhor"). É a mesma palavra; contar como
# erro mede convenção de escrita, não escuta (a mesma razão de os números irem
# por extenso em normalizar_wer). Medido nos 23 trechos: é a substituição mais
# frequente do Whisper puro ("v exa" -> "vossa excelencia", 18 vezes). A
# troca é aplicada igual aos dois lados, depois da normalização de sempre, e o
# número sai à parte (`wer_formas_equivalentes`): o WER principal não muda.
FORMAS_EQUIVALENTES = [
    (r"\bvossas excelencias\b", "v exas"), (r"\bvossa excelencia\b", "v exa"),
    (r"\bv exª\b", "v exa"), (r"\bsenhoras\b", "sras"), (r"\bsenhores\b", "srs"),
    (r"\bsenhora\b", "sra"), (r"\bsenhor\b", "sr"), (r"\bexcelentissimo\b", "exmo"),
    (r"\bexcelentissima\b", "exma"),
]


def formas_equivalentes(texto_normalizado: str) -> str:
    for padrao, canonico in FORMAS_EQUIVALENTES:
        texto_normalizado = re.sub(padrao, canonico, texto_normalizado)
    return texto_normalizado


def medir_quarto(referencia_texto: str, hipotese: str, nomes: Iterable[str] = (),
                 anterior: str = "", seguinte: str = "", cad: Any = None) -> dict[str, Any]:
    """WER com as três parcelas separadas + recall de nome de parlamentar.

    Alinhamento por âncoras. O quarto taquigráfico e o trecho de áudio não
    têm a mesma fronteira: os taquígrafos repartem o texto pelo sentido, e a
    frase que soa no fim do áudio costuma estar escrita no quarto seguinte (e
    vice-versa). Medido no primeiro lote: com fronteira ingênua, 3 de 18
    quartos davam WER de 0,48 a 1,02 com a transcrição visivelmente correta.
    Por isso: a referência é anterior + este + seguinte, e o que se compara é o
    trecho entre a primeira e a última âncora (>= ANCORA_MIN palavras iguais
    seguidas). A regra é a mesma para todo quarto e todo viés.

    O que fica fora do trecho ancorado não some: sai em
    `palavras_hipotese_fora`: áudio sem texto taquigráfico (vídeo exibido,
    hino, fala fora do microfone) ou alucinação de borda. Se crescer, é sinal.

    Recall de nome: nomes do cadastro na referência ancorada; acerto =
    min(ocorrências na referência, na hipótese ancorada).
    """
    import jiwer

    from legis.avaliacao import normalizar_wer

    r = (" ".join(x for x in (normalizar_wer(falado(anterior)) if anterior else "",
                              normalizar_wer(falado(referencia_texto)),
                              normalizar_wer(falado(seguinte)) if seguinte else "") if x)).split()
    h = normalizar_wer(hipotese).split()
    anc = _ancoras(r, h)
    if anc is None:
        ref_w = normalizar_wer(falado(referencia_texto)).split()
        hip_w, fora, ancorado = h, 0, False
    else:
        a_r, b_r, a_h, b_h = anc
        ref_w, hip_w, fora, ancorado = r[a_r:b_r], h[a_h:b_h], len(h) - (b_h - a_h), True
    ref, hip = " ".join(ref_w), " ".join(hip_w)
    s = jiwer.process_words(ref, hip)
    acertos, total, perdidos = 0, 0, []
    for nome in nomes:
        alvo = normalizar_wer(nome)
        if len(alvo) < 4:
            continue
        padrao = re.compile(rf"\b{re.escape(alvo)}\b")
        r_n = len(padrao.findall(ref))
        if not r_n:
            continue
        h_n = len(padrao.findall(hip))
        total += r_n
        acertos += min(r_n, h_n)
        if h_n < r_n:
            perdidos.append(nome)
    resolucao = _resolucao(cad, ref, hip) if cad is not None else None
    s_eq = jiwer.process_words(formas_equivalentes(ref), formas_equivalentes(hip))
    eq_ref = len(formas_equivalentes(ref).split())
    return {
        "formas_equivalentes": {"palavras_referencia": eq_ref, "substituicoes": s_eq.substitutions,
                                "remocoes": s_eq.deletions, "insercoes": s_eq.insertions,
                                "wer": round(s_eq.wer, 4)},
        "resolucao": resolucao,
        "audio_sem_taquigrafia": tem_audio_sem_taquigrafia(referencia_texto),
        "ancorado": ancorado,
        "palavras_referencia": len(ref_w),
        "palavras_hipotese": len(hip_w),
        "palavras_hipotese_fora": fora,
        "wer": round(s.wer, 4),
        "substituicoes": s.substitutions,
        "remocoes": s.deletions,
        "insercoes": s.insertions,
        "nomes_na_referencia": total,
        "nomes_acertados": acertos,
        "nomes_perdidos": sorted(set(perdidos)),
    }


def _som(p: str) -> str:
    """Grafia aproximada pelo som, só para o filtro de começo de palavra:
    nomes que diferem só na primeira letra ("Cafira"/"Kafira" é o tipo) abrem igual."""
    p = p.lower()
    p = p[1:] if p.startswith("h") else p
    for a, b in (("z", "s"), ("k", "c"), ("y", "i"), ("w", "v"), ("ph", "f"), ("ç", "s"), ("qu", "c")):
        p = p.replace(a, b)
    return p


TRATAMENTO = {"senador", "senadora", "presidente", "presidenta", "vereador", "vereadora", "deputado",
              "deputada", "ministro", "ministra", "sr", "sra", "senhor", "senhora", "excelencia"}


def _ids_resolvidos(cad: Any, texto: str, estrito: bool = False) -> set[str]:
    """Ids que o resolvedor do sistema encontra num texto normalizado.

    Varre n-gramas do mais longo para o mais curto e consome as palavras de
    cada casamento: um nome com grafia errada resolve para o certo, e o sobrenome de
    dentro dele não pode depois virar outra pessoa. (A varredura de
    `avaliacao._resolucoes_da_janela` não consome, e por isso conta os dois.)

    Só tenta n-gramas que começam por palavra cujas 3 primeiras letras abrem
    algum nome do cadastro, comparando pelo som aproximado (`_som`): varrer
    tudo leva minutos por quarto. Custo conhecido: nome cujo começo o ASR troca
    por outro som não é tentado: o número sai conservador.

    `estrito`: nome de uma palavra só conta logo depois de um tratamento
    ("senador Fulano", "presidente Fulano"). Medido no Senado: sem isso, um nome de
    lugar com prenome dentro vira um senador, e um nome de pessoa citada vira outro senador.
     É a política candidata; medir as duas antes de mudar o resolvedor.
    """
    from legis.cadastro import marca_pendurada, normalizar
    prefixos = {_som(t)[:3] for v in cad for f in v.nomes for t in normalizar(f).split() if len(t) >= 3}
    palavras = texto.split()
    usadas = [False] * len(palavras)
    ids: set[str] = set()
    for n in range(4, 0, -1):
        for i in range(len(palavras) - n + 1):
            if _som(palavras[i])[:3] not in prefixos or any(usadas[i:i + n]):
                continue
            if n == 1 and estrito and (i == 0 or palavras[i - 1] not in TRATAMENTO):
                continue
            r = cad.resolver_nome(" ".join(palavras[i:i + n]))
            if r and not marca_pendurada(cad.resolver_nome, palavras, i, n, r[0]):
                ids.add(r[0])
                for k in range(i, i + n):
                    usadas[k] = True
    return ids


def _resolucao(cad: Any, ref: str, hip: str) -> dict[str, Any]:
    """Segundo estágio do sistema: o nome ouvido, resolvido para um id do cadastro.

    O mesmo resolvedor roda na referência (texto correto) e na hipótese (texto
    do ASR). A diferença entre os dois é o efeito do ASR sobre a resolução:
    `nao_encontrados` são parlamentares que o erro de escuta fez sumir;
    `a_mais` são ids que só o texto errado produziu: candidatos a erro tipo 1
    causado pelo ASR.

    Isso não mede a precisão do resolvedor em texto correto, para isso falta
    um gabarito de menções. Mas o que ele resolve na referência sem que o nome
    completo esteja lá vai em `revisar` para leitura humana: é onde mora o
    falso positivo do próprio resolvedor ("São Paulo" virando o nome de um senador).
    """
    from legis.avaliacao import _ocorrencias_de_nome
    completos = {vid for vid, _ in _ocorrencias_de_nome(cad, ref)}
    saida = {}
    for rotulo, estrito in (("padrao", False), ("estrito", True)):
        ids_ref = _ids_resolvidos(cad, ref, estrito)
        ids_hip = _ids_resolvidos(cad, hip, estrito)
        saida[rotulo] = {"ids_referencia": sorted(ids_ref), "encontrados": sorted(ids_ref & ids_hip),
                         "nao_encontrados": sorted(ids_ref - ids_hip), "a_mais": sorted(ids_hip - ids_ref),
                         "revisar": sorted(ids_ref - completos)}
    return saida


def agregar_com_recorte(medidas: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Número principal sem os quartos com áudio não taquigrafado; o total ao lado."""
    limpos = [m for m in medidas if not m.get("audio_sem_taquigrafia")]
    return {"principal": agregar(limpos), "todos": agregar(medidas),
            "quartos_com_audio_sem_taquigrafia": len(medidas) - len(limpos)}


def agregar(medidas: Sequence[dict[str, Any]]) -> dict[str, Any]:
    n = sum(m["palavras_referencia"] for m in medidas) or 1
    tot = {k: sum(m[k] for m in medidas) for k in
           ("substituicoes", "remocoes", "insercoes", "nomes_na_referencia", "nomes_acertados",
            "palavras_referencia", "palavras_hipotese")}
    tot["palavras_hipotese_fora"] = sum(m.get("palavras_hipotese_fora", 0) for m in medidas)
    tot["quartos_sem_ancora"] = sum(1 for m in medidas if not m.get("ancorado", True))
    for rotulo in ("padrao", "estrito"):
        res = [m["resolucao"][rotulo] for m in medidas if (m.get("resolucao") or {}).get(rotulo)]
        if not res:
            continue
        na_ref = sum(len(r["ids_referencia"]) for r in res)
        enc = sum(len(r["encontrados"]) for r in res)
        tot[f"resolucao_{rotulo}"] = {
            "parlamentares_na_referencia": na_ref, "encontrados": enc,
            "a_mais": sum(len(r["a_mais"]) for r in res),
            "a_revisar": sum(len(r.get("revisar", [])) for r in res),
            "recall": round(enc / na_ref, 4) if na_ref else None}
    eq = [m["formas_equivalentes"] for m in medidas if m.get("formas_equivalentes")]
    if eq:
        n_eq = sum(x["palavras_referencia"] for x in eq) or 1
        tot["wer_formas_equivalentes"] = round(sum(x["substituicoes"] + x["remocoes"] + x["insercoes"]
                                                   for x in eq) / n_eq, 4)
        tot["taxa_substituicao_formas_equivalentes"] = round(sum(x["substituicoes"] for x in eq) / n_eq, 4)
    wers = sorted(m["wer"] for m in medidas)
    tot["wer_mediana_por_quarto"] = wers[len(wers) // 2] if wers else None
    return {
        "quartos": len(medidas),
        **tot,
        "wer": round((tot["substituicoes"] + tot["remocoes"] + tot["insercoes"]) / n, 4),
        "taxa_substituicao": round(tot["substituicoes"] / n, 4),
        "taxa_remocao": round(tot["remocoes"] / n, 4),
        "taxa_insercao": round(tot["insercoes"] / n, 4),
        "recall_nomes": (round(tot["nomes_acertados"] / tot["nomes_na_referencia"], 4)
                         if tot["nomes_na_referencia"] else None),
    }
