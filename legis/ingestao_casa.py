"""Baixa o áudio que a própria câmara publica no site dela.

Desde 13/09/2026 o CDN do YouTube recusa a máquina de coleta, e insistir ali
seria contornar termo de plataforma. A saída é pegar na fonte. Algumas
câmaras já servem a fonte: publicam o arquivo da sessão no próprio site e
declaram o endereço no campo `url_audio` da sessão no SAPL. Medido no acervo
SAPL coletado em 2026-10-27, com arquivo de 2026: Uruguaiana/RS (MP3 da
íntegra no site da Casa), Boa Vista/RR (Nextcloud da Casa), Parnamirim/RN e
Campo Largo/PR.

Este módulo não descobre nada pela rede. A lista de sessões vem do acervo SAPL
que o job diário já coleta (`dados/sapl-nacional/acervo/<ibge>/sessoes.jsonl`),
com a URL e o sha256 da página de onde saiu. Daqui só sai uma requisição por
sessão, ao arquivo de áudio, e nada mais.

Mesmas garantias de `legis/ingestao.py`, pelos mesmos motivos:

- Original byte a byte, com sha256 (invariante 8). Sem reencode.
- Idempotente. Sessão já baixada e íntegra não é pedida de novo.
- Sem rajada. A pausa entre downloads é contada em disco
  (`ingestao.esperar_a_vez`); matar e recomeçar não zera o relógio.
- Para em recusa. 403, 429 ou 503 encerram o lote inteiro
  (`BloqueioDeRede`). robots.txt que proíbe o caminho também.
- Corpo errado não vira áudio. Página HTML servida sob o nome do arquivo
  (o que o site de Goiânia faz com o desafio anti-robô) é recusada pelo tipo e
  pelos primeiros bytes, não salva como se fosse a sessão.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import logging
import sys
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from legis import ingestao
from legis.armazenamento import Armazem, ErroArmazenamento, agora_utc
from legis.cadastro import Cadastro, normalizar
from legis.censo import ua_de
from legis.ingestao import BloqueioDeRede

log = logging.getLogger(__name__)

RAIZ_ACERVO = Path("dados/sapl-nacional/acervo")
RAIZ_DESCOBERTA = Path("dados/sapl-nacional/descoberta.jsonl")
UA = ua_de("arquivo de sessao publicado pela propria camara")
TIMEOUT_S = 60.0
BLOCO = 1 << 16
# Arquivo menor que isto é página de erro, aviso ou arquivo vazio.
MINIMO_BYTES = 200_000
RECUSA = {403, 429, 503}

# Assinaturas dos formatos que câmaras publicam. O tipo declarado pelo
# servidor é conferido também, mas servidor de câmara erra Content-Type com
# frequência (MP3 como application/octet-stream é o comum), e os primeiros
# bytes não mentem.
ASSINATURAS = (
    (b"ID3", "mp3"),
    (b"\xff\xfb", "mp3"), (b"\xff\xf3", "mp3"), (b"\xff\xf2", "mp3"),
    (b"OggS", "ogg"),
    (b"RIFF", "wav"),
    (b"fLaC", "flac"),
    (b"\x1aE\xdf\xa3", "webm"),
)


class CorpoNaoEAudio(ErroArmazenamento):
    """O servidor respondeu 200, mas o que veio não é o áudio da sessão."""


def formato(primeiros: bytes) -> str | None:
    for marca, ext in ASSINATURAS:
        if primeiros.startswith(marca):
            return ext
    # MP4/M4A: 'ftyp' no byte 4
    if primeiros[4:8] == b"ftyp":
        return "m4a" if primeiros[8:11] == b"M4A" else "mp4"
    return None


# ---------------------------------------------------------------------------
# De onde vem a lista
# ---------------------------------------------------------------------------

def ibge_da_cidade(cidade: str, uf: str,
                   descoberta: Path = RAIZ_DESCOBERTA) -> str:
    """Código IBGE pela descoberta nacional, sem rede e sem digitar à mão."""
    alvo = normalizar(cidade)
    achados = []
    if descoberta.exists():
        for linha in descoberta.open(encoding="utf-8"):
            try:
                r = json.loads(linha)
            except json.JSONDecodeError:
                continue
            if normalizar(r.get("municipio") or "") == alvo and \
                    (r.get("uf") or "").upper() == uf.upper():
                achados.append(str(r["ibge"]))
    if len(achados) != 1:
        raise ErroArmazenamento(
            f"{cidade}/{uf}: {len(achados)} registros na descoberta em "
            f"{descoberta}; preciso de exatamente um")
    return achados[0]


def url_baixavel(url: str) -> str:
    """A URL do arquivo, a partir da URL que a Casa declarou.

    Compartilhamento de Nextcloud (`/s/<token>`) é a página de visualização;
    o arquivo está em `/s/<token>/download`, que é o botão "Baixar" da mesma
    página: a mesma coisa que a Casa oferece a qualquer visitante.
    """
    u = url.strip()
    partes = [x for x in urllib.parse.urlsplit(u).path.split("/") if x]
    if len(partes) >= 2 and partes[-2] == "s":
        return u.rstrip("/") + "/download"
    return u


def _legis_videos(url: str) -> tuple[str, str] | None:
    """(URL da API, id) se `url` é página do Legis Vídeos, a plataforma de
    vídeo que a Assembleia Legislativa do RN hospeda para câmaras
    (`<casa>.al.rn.leg.br/video/<n>`, como a de Parnamirim declara no SAPL).

    A página é um aplicativo em JavaScript: o arquivo não está nela, está na
    API que a própria página consulta, `api-legisvideos-<casa>.al.rn.leg.br`.
    """
    p = urllib.parse.urlsplit(url)
    partes = [x for x in p.path.split("/") if x]
    if p.netloc.endswith(".al.rn.leg.br") and len(partes) == 2 and \
            partes[0] == "video" and partes[1].isdigit():
        return f"https://api-legisvideos-{p.netloc}/", partes[1]
    return None


def resolver(url: str, abrir: "Abrir") -> tuple[str, dict[str, Any] | None]:
    """URL do arquivo e, quando a plataforma descreve a sessão, o registro dela."""
    lv = _legis_videos(url)
    if not lv:
        return url_baixavel(url), None
    api, vid = lv
    req = urllib.request.Request(f"{api}video/{vid}", headers={"User-Agent": UA})
    try:
        with abrir(req, TIMEOUT_S) as r:
            corpo = r.read()
    except urllib.error.HTTPError as e:
        if e.code in RECUSA:
            raise BloqueioDeRede(f"{api} respondeu {e.code}") from e
        raise ErroArmazenamento(f"{api}video/{vid}: HTTP {e.code}") from e
    except (urllib.error.URLError, OSError) as e:
        raise ErroArmazenamento(f"{api}video/{vid}: sem resposta: {e}") from e
    try:
        d = json.loads(corpo)
        h = d["hash"]
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        raise ErroArmazenamento(f"{api}video/{vid}: resposta sem hash") from e
    if not isinstance(h, str) or not h.isalnum():
        raise ErroArmazenamento(f"{api}video/{vid}: hash inesperado {h!r}")
    return f"{api}video/show/{h}.mp4", {
        "plataforma": "legis-videos", "url": f"{api}video/{vid}",
        "sha256": hashlib.sha256(corpo).hexdigest(), "corpo": corpo,
        # A transcrição que a plataforma publica é automática e, quando não
        # revisada, é saída de outro ASR, não é referência, e não entra em
        # gabarito nenhum. Fica guardada como evidência do que a Casa publicou.
        "tem_transcricao": bool(d.get("transcricao")),
        "revisao_transcricao": d.get("revisaoTranscricao"),
        "titulo": d.get("titulo"), "descricao": d.get("descricao"),
        "duracao": d.get("duracao"),
    }


def sessoes_com_audio(ibge: str, acervo: Path = RAIZ_ACERVO,
                      desde: dt.date | None = None) -> list[dict[str, Any]]:
    """Sessões do SAPL da Casa que declaram arquivo de áudio, mais novas primeiro."""
    arq = acervo / ibge / "sessoes.jsonl"
    if not arq.exists():
        raise ErroArmazenamento(f"acervo SAPL ausente: {arq}")
    vistas: dict[int, dict[str, Any]] = {}
    for linha in arq.open(encoding="utf-8"):
        try:
            item = json.loads(linha)
        except json.JSONDecodeError:
            continue
        r = item.get("registro") or {}
        url = (r.get("url_audio") or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            continue
        data = r.get("data_inicio") or ""
        try:
            dia = dt.date.fromisoformat(data[:10])
        except ValueError:
            continue
        if desde and dia < desde:
            continue
        vistas[int(r["id"])] = {
            "sessao_id": f"sapl-{int(r['id'])}",
            "sapl_id": int(r["id"]),
            "titulo": r.get("__str__"),
            "data": dia.isoformat(),
            "hora_inicio": r.get("hora_inicio"),
            "url_audio": url,
            "url_video": (r.get("url_video") or "").strip() or None,
            "upload_ata": r.get("upload_ata"),
            "fonte": item.get("fonte"),
            "sha256_pagina": item.get("sha256_pagina"),
        }
    return sorted(vistas.values(), key=lambda s: (s["data"], s["sapl_id"]),
                  reverse=True)


# ---------------------------------------------------------------------------
# A requisição
# ---------------------------------------------------------------------------

Abrir = Callable[[urllib.request.Request, float], Any]


def _abrir_padrao(req: urllib.request.Request, timeout: float):
    return urllib.request.urlopen(req, timeout=timeout)


_ROBOTS: dict[tuple[int, str], urllib.robotparser.RobotFileParser | bool] = {}


def permitido(url: str, abrir: Abrir = _abrir_padrao) -> bool:
    """robots.txt do host do arquivo. Sem robots = sem regra; erro = não sei.

    Lido uma vez por host em cada execução (a chave inclui o `abrir`, para que
    testes com servidores falsos diferentes não se contaminem)."""
    p = urllib.parse.urlsplit(url)
    chave = (id(abrir), p.netloc)
    if chave in _ROBOTS:
        rp0 = _ROBOTS[chave]
        return rp0 if isinstance(rp0, bool) else rp0.can_fetch(UA, url)
    _ROBOTS[chave] = r = _ler_robots(p, abrir)
    return r if isinstance(r, bool) else r.can_fetch(UA, url)


def _ler_robots(p: urllib.parse.SplitResult, abrir: Abrir):
    robots = f"{p.scheme}://{p.netloc}/robots.txt"
    rp = urllib.robotparser.RobotFileParser()
    try:
        with abrir(urllib.request.Request(robots, headers={"User-Agent": UA}),
                   TIMEOUT_S) as r:
            rp.parse(r.read().decode("utf-8", "replace").splitlines())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return False        # convenção do robotparser: negado = tudo
        if 400 <= e.code < 500:
            return True         # sem robots.txt: sem regra declarada
        raise ErroArmazenamento(f"robots.txt de {p.netloc} respondeu {e.code}")
    except (urllib.error.URLError, OSError) as e:
        raise ErroArmazenamento(f"robots.txt de {p.netloc} sem resposta: {e}")
    return rp


def baixar(cidade: str, s: dict[str, Any], abrir: Abrir = _abrir_padrao,
           forcar: bool = False) -> dict[str, Any]:
    """Baixa o arquivo de uma sessão. Idempotente."""
    arm = Armazem(cidade)
    arm.preparar()
    sid = s["sessao_id"]
    if not forcar and arm.existe_sessao(sid):
        reg = arm.carregar_sessao(sid)
        if reg.get("original") and arm.verificar_integridade(sid):
            log.info("%s: já baixado e íntegro", sid)
            return reg

    if not permitido(s["url_audio"], abrir):
        raise BloqueioDeRede(f"robots.txt proíbe {s['url_audio']}. Não se baixa.")
    url, plataforma = resolver(s["url_audio"], abrir)
    if not permitido(url, abrir):
        raise BloqueioDeRede(f"robots.txt de {urllib.parse.urlsplit(url).netloc} "
                             f"proíbe {url}. Não se baixa.")

    parcial = arm.dir_originais / f"{sid}.parcial"
    h = hashlib.sha256()
    total = 0
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with abrir(req, TIMEOUT_S) as r:
            tipo = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if tipo.startswith("text/"):
                raise CorpoNaoEAudio(f"{sid}: {url} respondeu {tipo!r}, não áudio")
            primeiros = r.read(BLOCO)
            ext = formato(primeiros)
            if ext is None:
                raise CorpoNaoEAudio(
                    f"{sid}: os primeiros bytes de {url} não são de nenhum "
                    f"formato de áudio conhecido ({primeiros[:16]!r}, {tipo!r})")
            with parcial.open("wb") as fh:
                bloco = primeiros
                while bloco:
                    fh.write(bloco)
                    h.update(bloco)
                    total += len(bloco)
                    bloco = r.read(BLOCO)
            declarado = r.headers.get("Content-Length")
    except urllib.error.HTTPError as e:
        parcial.unlink(missing_ok=True)
        if e.code in RECUSA:
            raise BloqueioDeRede(
                f"{urllib.parse.urlsplit(url).netloc} respondeu {e.code} para "
                f"{url}. Parar e esperar; não insistir.") from e
        raise ErroArmazenamento(f"{sid}: HTTP {e.code} em {url}") from e
    except (urllib.error.URLError, OSError) as e:
        parcial.unlink(missing_ok=True)
        raise ErroArmazenamento(f"{sid}: sem resposta de {url}: {e}") from e
    except CorpoNaoEAudio:
        parcial.unlink(missing_ok=True)
        raise

    if declarado and declarado.isdigit() and int(declarado) != total:
        parcial.unlink(missing_ok=True)
        raise ErroArmazenamento(
            f"{sid}: download incompleto ({total} de {declarado} bytes)")
    if total < MINIMO_BYTES:
        parcial.unlink(missing_ok=True)
        raise CorpoNaoEAudio(f"{sid}: só {total} bytes; não é uma sessão")

    final = arm.dir_originais / f"{sid}.{ext}"
    parcial.replace(final)
    if plataforma:
        # acompanhante (.json): `caminho_original` não o confunde com o áudio
        (arm.dir_originais / f"{sid}.plataforma.json").write_bytes(plataforma.pop("corpo"))
    sessao = {
        "video_id": sid,                 # chave do Armazem; aqui não é vídeo
        "cidade": cidade,
        "url": s["url_audio"],
        "titulo": s.get("titulo"),
        "data": s.get("data"),
        "hora_inicio": s.get("hora_inicio"),
        "status": "baixado",
        "origem": "casa",
        "sapl": {k: s.get(k) for k in ("sapl_id", "fonte", "sha256_pagina",
                                       "upload_ata", "url_video")},
        "plataforma": plataforma,
        "original": {
            "arquivo": str(final.relative_to(arm.raiz)),
            "ext": ext,
            "url_baixada": url,
            "content_type": tipo,
            "filesize": total,
            "sha256": h.hexdigest(),
            "baixado_em": agora_utc(),
        },
    }
    arm.salvar_sessao(sessao)
    return sessao


def baixar_lote(cidade: str, sessoes: Iterable[dict[str, Any]], maximo: int,
                abrir: Abrir = _abrir_padrao,
                esperar: Callable[[str, float], float] | None = None,
                marcar: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Até `maximo` sessões novas, uma por vez, com a pausa da Casa entre elas."""
    cfg = Cadastro.carregar(ingestao.caminho_cadastro(cidade)).config.ingestao
    esperar = esperar or ingestao.esperar_a_vez
    marcar = marcar or ingestao.marcar_download
    arm = Armazem(cidade)
    feitas, ja, falhas = [], 0, []
    for s in sessoes:
        if len(feitas) + len(falhas) >= maximo:   # falha também é pedido feito
            break
        if arm.existe_sessao(s["sessao_id"]) and \
                (arm.carregar_sessao(s["sessao_id"]).get("original") or {}).get("sha256"):
            ja += 1
            continue
        esperar(cidade, cfg.pausa_casa_s)
        try:
            reg = baixar(cidade, s, abrir)
            feitas.append({"sessao": s["sessao_id"], "data": s["data"],
                           "bytes": reg["original"]["filesize"],
                           "sha256": reg["original"]["sha256"]})
        except BloqueioDeRede:
            marcar(cidade)
            raise
        except ErroArmazenamento as e:
            falhas.append({"sessao": s["sessao_id"], "erro": str(e)[:300]})
            log.warning("%s", e)
        marcar(cidade)
    return {"cidade": cidade, "baixadas": feitas, "ja_tinha": ja, "falhas": falhas}


def _main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cidade", help="slug de dados/cidades/<slug>.yaml")
    ap.add_argument("--desde", help="AAAA-MM-DD; sessões a partir desta data")
    ap.add_argument("--max", type=int, default=1, help="sessões novas nesta rodada")
    ap.add_argument("--listar", action="store_true", help="só lista, não baixa")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    cad = Cadastro.carregar(ingestao.caminho_cadastro(a.cidade))
    if cad.config.ingestao.fonte != "casa":
        print(f"{a.cidade}: ingestao.fonte é {cad.config.ingestao.fonte!r}, "
              "não 'casa'", file=sys.stderr)
        return 2
    ibge = ibge_da_cidade(cad.cidade, cad.uf)
    desde = dt.date.fromisoformat(a.desde) if a.desde else None
    lista = sessoes_com_audio(ibge, desde=desde)
    if a.listar:
        for s in lista:
            print(s["data"], s["sessao_id"], s["url_audio"])
        print(f"{len(lista)} sessões com áudio da Casa", file=sys.stderr)
        return 0
    try:
        r = baixar_lote(a.cidade, lista, a.max)
    except BloqueioDeRede as e:
        print(json.dumps({"cidade": a.cidade, "parado": str(e)[:500]},
                         ensure_ascii=False))
        return 3
    print(json.dumps(r, ensure_ascii=False))
    return 0 if not r["falhas"] else 1


if __name__ == "__main__":
    sys.exit(_main())
