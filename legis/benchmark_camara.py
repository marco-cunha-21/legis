"""Benchmark de transcrição contra as notas taquigráficas da Câmara dos Deputados.

A Câmara publica, para cada sessão do Plenário, as notas taquigráficas no
Escriba (escriba.camara.leg.br/escriba-servicosweb/html/{evento}), em trechos
de 4 minutos; cada trecho traz o link do áudio oficial do mesmo trecho no
servidor da Câmara (imagem.camara.leg.br/internet/audio/exibeaudio.asp?...),
cuja página aponta um MP3 em imagem.camara.leg.br/internet/audio/mp3/. Nada
vem do YouTube.

As ressalvas são as do Senado (`legis/benchmark_senado.py`): a taquigrafia é
texto editado, então o WER superestima o erro de escuta e remoções e
substituições saem separadas; o cabeçalho do orador não é falado e sai antes do
WER; e a Câmara não é câmara municipal, então o número é teto, não estimativa.

Rede: só escriba.camara.leg.br (notas), imagem.camara.leg.br (áudio, nos dois
caminhos acima) e dadosabertos.camara.leg.br (lista de sessões e cadastro). A
função que baixa recusa qualquer outro endereço.
"""
from __future__ import annotations

import hashlib
import html
import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Sequence

from legis import rede
from legis.armazenamento import Armazem, ErroArmazenamento, agora_utc
from legis.benchmark_senado import MIN_PALAVRAS, falado, turnos
from legis.censo import ua_de

CASA = "camara-deputados"
UA = ua_de("referencia taquigrafica e audio oficial de sessoes da Camara dos Deputados")
PAUSA_S = 3.0
RAIZ_REF = Path("dados") / CASA / "referencia"
ESCRIBA = "https://escriba.camara.leg.br/escriba-servicosweb/html/{evento}"
HOST_AUDIO = "imagem.camara.leg.br"
CAMINHOS_AUDIO = ("/internet/audio/exibeaudio.asp", "/internet/audio/mp3/")

_LINHA = re.compile(r"<tr\b.*?</tr>", re.S | re.I)
_AUDIO = re.compile(r"abreAudio\('(https://imagem\.camara\.leg\.br/internet/audio/exibeaudio\.asp\?[^']+)'\)")
_TEXTO = re.compile(r'<td class="justificado">(.*)</td>', re.S)
_MP3 = re.compile(r'<source\s+src="(mp3/[^"]+\.mp3)"', re.I)


class ForaDoEscopo(ErroArmazenamento):
    """Endereço fora do que a página oficial publica. Não se pede."""


def _texto_html(fr: str) -> str:
    fr = re.sub(r"(?i)<br\s*/?>|</div>|</p>", "\n", fr)
    fr = re.sub(r"<[^>]+>", "", fr)
    t = html.unescape(fr)
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()


def _hora(s: str) -> str:
    a, m, d, h, mi, se = (int(x) for x in s.split(","))
    return f"{a:04d}-{m:02d}-{d:02d}T{h:02d}:{mi:02d}:{se:02d}"


def quartos_do_escriba(pagina: str, evento: int | str) -> list[dict[str, Any]]:
    """Linhas do Escriba -> quartos no mesmo formato do Senado (texto, início, fim, link do áudio)."""
    linhas = []
    for bloco in _LINHA.findall(pagina):
        a = _AUDIO.search(bloco)
        t = _TEXTO.search(bloco)
        if not a or not t:
            continue
        link = html.unescape(a.group(1))
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)
        linhas.append({"link_audio": link, "cod_gravacao": (q.get("codGravacao") or [""])[0],
                       "inicio": _hora(q["hrInicio"][0]), "fim": _hora(q["hrFim"][0]), "texto": _texto_html(t.group(1))})
    out = []
    for i, l in enumerate(linhas):
        texto = l["texto"]
        if not texto:
            continue
        out.append({
            "texto_anterior": linhas[i - 1]["texto"] if i > 0 else "",
            "texto_seguinte": linhas[i + 1]["texto"] if i + 1 < len(linhas) else "",
            "codigo": f"{evento}-{i + 1:03d}", "sequencia": i + 1, "inicio": l["inicio"], "fim": l["fim"],
            "texto": texto, "link_audio": l["link_audio"], "sessao_codigo": str(evento),
            "palavras": len(falado(texto).split()),
            "oradores": sorted({t["orador"] for t in turnos(texto)} - {"?"}),
        })
    return out


def amostrar(quartos: Sequence[dict[str, Any]], k: int, semente: int) -> list[dict[str, Any]]:
    elegiveis = sorted((q for q in quartos if q["palavras"] >= MIN_PALAVRAS), key=lambda q: q["codigo"])
    rng = random.Random(semente)
    return sorted(rng.sample(elegiveis, min(k, len(elegiveis))), key=lambda q: q["codigo"])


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
    p = urllib.parse.urlsplit(url)
    if p.netloc != HOST_AUDIO or not p.path.startswith(CAMINHOS_AUDIO):
        raise ForaDoEscopo(f"{url}: fora de {HOST_AUDIO}{CAMINHOS_AUDIO}")
    return urllib.parse.urlunsplit(("https", p.netloc, p.path, p.query, ""))


def _get(url: str, abrir: Abrir, timeout: float = 120.0) -> tuple[bytes, str]:
    req = urllib.request.Request(_no_escopo(url), headers={"User-Agent": UA})
    with abrir(req, timeout) as r:
        return r.read(), (r.headers.get("Content-Type") or "")


def url_do_arquivo(link_audio: str, abrir: Abrir = _abrir_padrao) -> str:
    """A página do áudio é um player; o arquivo é o <source> do <audio>, relativo a /internet/audio/."""
    corpo, _ = _get(link_audio, abrir, 60.0)
    m = _MP3.search(corpo.decode("utf-8", "replace"))
    if not m:
        raise ErroArmazenamento(f"{link_audio}: página sem <source> de MP3")
    return _no_escopo(f"https://{HOST_AUDIO}/internet/audio/{m.group(1)}")


def sessao_id(q: dict[str, Any]) -> str:
    return "q" + str(q["codigo"]).replace("-", "_")


def escrever_referencia(q: dict[str, Any], raiz_ref: Path = RAIZ_REF) -> Path:
    raiz_ref.mkdir(parents=True, exist_ok=True)
    ref = {k: q.get(k) for k in ("codigo", "sequencia", "inicio", "fim", "texto", "texto_anterior", "texto_seguinte",
                                 "sessao_codigo", "oradores", "link_audio", "palavras")}
    ref["fonte"] = ESCRIBA.format(evento=q["sessao_codigo"])
    destino = raiz_ref / f"{sessao_id(q)}.json"
    destino.write_text(json.dumps(ref, ensure_ascii=False, indent=1), encoding="utf-8")
    return destino


def baixar_quarto(q: dict[str, Any], abrir: Abrir = _abrir_padrao, dormir: Callable[[float], None] = time.sleep,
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
    reg = {"video_id": sid, "cidade": CASA, "url": q["link_audio"],
           "titulo": f"Câmara dos Deputados — sessão {q['sessao_codigo']}, trecho {q['sequencia']}",
           "status": "baixado", "origem": "camara-escriba", "referencia": str(raiz_ref / f"{sid}.json"),
           "original": {"arquivo": str(destino.relative_to(arm.raiz)), "ext": "mp3", "url_baixada": arquivo_url,
                        "content_type": tipo, "filesize": len(corpo), "sha256": hashlib.sha256(corpo).hexdigest(),
                        "baixado_em": agora_utc()}}
    arm.salvar_sessao(reg)
    return reg
