"""Baixa o áudio de uma sessão do canal da câmara e arquiva o original.

Deliberadamente não classifica tipo de sessão. Heurística de título é trabalho
que não desarrisca nada nesta altura do projeto: a escolha do vídeo é manual
enquanto a pergunta em aberto for "o ASR acerta sigla local?".

Baixa `bestaudio` sem reencode: ver `armazenamento.py` pro porquê.
"""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Sequence

from legis.armazenamento import (
    Armazem,
    ErroArmazenamento,
    _exigir,
    agora_utc,
    sha256_arquivo,
)
from legis.cadastro import Cadastro

log = logging.getLogger(__name__)

# Sintomas conhecidos, para a mensagem de erro dizer qual hipótese quebrou em
# vez de despejar stderr.
SINTOMAS = {
    "não é um bot": "o cliente escolhido caiu na verificação de robô do YouTube",
    "not a bot": "o cliente escolhido caiu na verificação de robô do YouTube",
    "HTTP Error 403": "o cliente lista os formatos mas é barrado ao baixar",
    "Unsupported language code": "código de idioma inválido (use 'pt', não 'pt-BR')",
    "Unable to recognize tab": "aba de canal inexistente",
    "This channel does not have": "aba de canal vazia neste canal",
}

# Sintomas que não se resolvem trocando de cliente, porque não são sobre o
# cliente: são o servidor dizendo "pare". Tentar o próximo cliente aqui é
# a mesma rajada que já derrubou o acesso uma vez, então a cadeia é abortada
# na hora.
BLOQUEIOS_DUROS = {
    "HTTP Error 429": "limite de taxa (429) — o YouTube pediu para parar",
    "Too Many Requests": "limite de taxa (429) — o YouTube pediu para parar",
    "rate-limit": "limite de taxa declarado pelo YouTube",
    "captcha": "o YouTube apresentou CAPTCHA",
    "CAPTCHA": "o YouTube apresentou CAPTCHA",
    "Sign in to confirm your age": "o YouTube exigiu login (confirmação de idade)",
    "Please sign in": "o YouTube exigiu login",
    "cookies": "o YouTube exigiu cookies de sessão autenticada",
}


class BloqueioDeRede(ErroArmazenamento):
    """O alvo pediu para parar: login, CAPTCHA ou limite de taxa.

    É categoricamente diferente de "este cliente falhou". A cadeia de clientes
    existe porque o cliente que baixa muda sem aviso. Insistir depois que o
    servidor pediu para parar é contorno, e o custo dele não recai sobre quem
    insiste: recai sobre o acesso público ao vídeo da Câmara.

    Quem captura isto deve parar o lote e reportar, nunca pular para o
    próximo vídeo.
    """


def e_bloqueio(stderr: str) -> str | None:
    """Explicação se `stderr` indica bloqueio duro; `None` caso contrário."""
    for marca, explicacao in BLOQUEIOS_DUROS.items():
        if marca in stderr:
            return explicacao
    return None


def e_403_apos_listagem(stderr: str) -> bool:
    """O YouTube listou os formatos e recusou a mídia?

    Essa combinação é a assinatura de bloqueio no CDN: os metadados vêm de
    `youtube.com` e a mídia de `*.googlevideo.com`, que é outro host. Quando o
    primeiro responde e o segundo recusa, o acesso à mídia foi fechado para
    nós, seja qual for o cliente.

    O yt-dlp escreve exatamente isto quando acontece:

        ERROR: unable to download video data: HTTP Error 403: Forbidden

    Não é bloqueio quando acontece em um cliente só: em 20/08/2026 o `mweb` deu
    esse 403 e o `tv` baixou o vídeo inteiro em seguida. Por isso a decisão de
    bloqueio fica no fim da cadeia, não na primeira ocorrência: ver `_yt_dlp`.
    """
    return "unable to download video data" in stderr and "403" in stderr


def caminho_cadastro(cidade: str) -> Path:
    return Path("dados/cidades") / f"{cidade}.yaml"


def diagnostico(stderr: str) -> str:
    for marca, explicacao in SINTOMAS.items():
        if marca in stderr:
            return explicacao
    return "causa não reconhecida"


def _yt_dlp(args: list[str], cfg: Any = None) -> str:
    """Roda o yt-dlp tentando os clientes do cadastro, em ordem.

    Cadeia de tentativa em vez de cliente fixo porque o alvo muda sem aviso:
    em 2026-08-17 `tv` funcionava de manhã e à tarde só `mweb` passava. Sem a
    cadeia, isso vira uma tarde de depuração daqui a três meses.
    """
    clientes = list(cfg.clientes) if cfg else ["mweb", "tv", "ios"]
    idioma = cfg.idioma if cfg else "pt"
    ultimo = ""
    clientes_com_403: list[str] = []
    for cliente in clientes:
        cmd = [
            _exigir("yt-dlp"),
            "--extractor-args", f"youtube:lang={idioma};youtube:player_client={cliente}",
            "--no-progress", *args,
        ]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0:
            if cliente != clientes[0]:
                log.warning(
                    "cliente %r falhou; %r funcionou. Considere reordenar "
                    "`ingestao.clientes` no YAML da cidade.", clientes[0], cliente)
            return r.stdout
        ultimo = r.stderr
        if e_403_apos_listagem(ultimo):
            clientes_com_403.append(cliente)
        # Bloqueio duro aborta a cadeia: os clientes seguintes seriam mais
        # requisições contra quem acabou de pedir silêncio.
        bloqueio = e_bloqueio(ultimo)
        if bloqueio:
            raise BloqueioDeRede(
                f"PARADO no cliente {cliente!r}: {bloqueio}. Nenhum outro "
                f"cliente foi tentado — insistir aqui é contornar, não "
                f"depurar.\n{ultimo[-1500:]}")
        log.info("cliente %s falhou: %s", cliente, diagnostico(ultimo))
    # Todos os clientes esgotados. Se o último sintoma foi verificação de robô,
    # o alvo está fechado para nós, seja qual for o cliente.
    if "not a bot" in ultimo or "não é um bot" in ultimo:
        raise BloqueioDeRede(
            f"todos os clientes {clientes} caíram na verificação de robô. "
            f"Isto não é cliente errado — é bloqueio. Parar e esperar.\n"
            f"{ultimo[-1500:]}")
    # 403 na mídia em todos os clientes, com a listagem funcionando em todos:
    # o acesso ao CDN foi fechado para este IP/egresso. Classificar isto como
    # falha comum foi o que fez o lote de 20/08/2026 seguir por 21 sessões
    # pedindo a mesma coisa a quem já tinha recusado seis vezes.
    if len(clientes_com_403) == len(clientes):
        raise BloqueioDeRede(
            f"todos os {len(clientes)} clientes listaram os formatos e foram "
            f"barrados na mídia com 403. Os metadados vêm de youtube.com e a "
            f"mídia de googlevideo.com: o primeiro responde e o segundo "
            f"recusa, então não é o cliente que está errado — é o acesso à "
            f"mídia fechado para este IP. Parar e esperar; não trocar de "
            f"cliente nem insistir.\n{ultimo[-1500:]}")
    raise ErroArmazenamento(
        f"yt-dlp falhou com todos os clientes {clientes}: {diagnostico(ultimo)}\n"
        f"{ultimo[-1500:]}"
    )


def listar_canal(
    cidade: str,
    limite: int = 40,
    abas: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Lista o canal e salva `dados/<cidade>/canal.json`. Não baixa nada.

    Varre `/streams` além de `/videos` porque sessão de câmara é transmissão
    ao vivo: no canal de Goiânia, a aba `/videos` não tem uma sessão sequer.
    """
    cad = Cadastro.carregar(caminho_cadastro(cidade))
    base = cad.config.canal_youtube.rstrip("/")
    cfg = cad.config.ingestao
    abas = tuple(abas) if abas is not None else tuple(cfg.abas_canal)
    arm = Armazem(cidade)
    arm.preparar()

    itens: dict[str, dict[str, Any]] = {}
    for aba in abas:
        url = base if base.endswith(f"/{aba}") else f"{base}/{aba}"
        try:
            saida = _yt_dlp(["--flat-playlist", "--dump-json",
                             "--playlist-end", str(limite), url], cfg)
        except ErroArmazenamento as e:
            log.warning("aba %s indisponível: %s", aba, str(e)[:200])
            continue
        for linha in saida.splitlines():
            linha = linha.strip()
            if not linha.startswith("{"):
                continue
            v = json.loads(linha)
            vid = v.get("id")
            if not vid or vid in itens:
                continue
            itens[vid] = {
                "video_id": vid,
                "titulo": v.get("title"),
                "duracao_s": v.get("duration"),
                "publicado_em": v.get("upload_date") or v.get("release_timestamp"),
                "url": f"https://www.youtube.com/watch?v={vid}",
                "aba": aba,
                "ao_vivo": v.get("live_status") in ("is_live", "is_upcoming"),
            }

    lista = sorted(itens.values(), key=lambda i: -(i["duracao_s"] or 0))
    (arm.raiz / "canal.json").write_text(
        json.dumps(lista, ensure_ascii=False, indent=2), encoding="utf-8")

    # Registra cada vídeo como sessão "listada", sem baixar. Saber que o vídeo
    # existiu tem valor próprio: se ele sumir do canal, fica o registro.
    for i in lista:
        if arm.existe_sessao(i["video_id"]):
            continue
        arm.salvar_sessao({
            "video_id": i["video_id"],
            "cidade": cidade,
            "url": i["url"],
            "titulo": i["titulo"],
            "duracao_s": i["duracao_s"],
            "publicado_em": i["publicado_em"],
            "status": "listado",
            "listado_em": agora_utc(),
        })
    return lista


def baixar(cidade: str, video_id: str, forcar: bool = False) -> dict[str, Any]:
    """Baixa o áudio original. Idempotente.

    Rodar duas vezes não rebaixa nem reprocessa: se o arquivo está lá e o
    sha256 confere, sai na hora.
    """
    cfg = Cadastro.carregar(caminho_cadastro(cidade)).config.ingestao
    arm = Armazem(cidade)
    arm.preparar()

    sessao: dict[str, Any]
    if arm.existe_sessao(video_id):
        sessao = arm.carregar_sessao(video_id)
    else:
        sessao = {
            "video_id": video_id,
            "cidade": cidade,
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "status": "listado",
        }

    if not forcar and sessao.get("original"):
        if arm.verificar_integridade(video_id):
            log.info("%s: já baixado e íntegro", video_id)
            return sessao
        log.warning("%s: sha256 não confere, rebaixando", video_id)

    saida = arm.dir_originais / f"{video_id}.%(ext)s"
    _yt_dlp([
        "-f", "bestaudio",          # sem reencode: o original é o artefato
        "--no-playlist",
        "--write-info-json",
        "--no-overwrites" if not forcar else "--force-overwrites",
        "-o", str(saida),
        sessao["url"],
    ], cfg)

    caminho = arm.caminho_original(video_id)
    if caminho is None:
        raise ErroArmazenamento(f"{video_id}: yt-dlp não produziu arquivo")

    info_path = arm.dir_originais / f"{video_id}.info.json"
    info: dict[str, Any] = {}
    if info_path.exists():
        info = json.loads(info_path.read_text(encoding="utf-8"))

    sessao.update({
        "titulo": info.get("title", sessao.get("titulo")),
        "duracao_s": info.get("duration", sessao.get("duracao_s")),
        "publicado_em": info.get("upload_date", sessao.get("publicado_em")),
        "status": "baixado",
        "original": {
            "arquivo": str(caminho.relative_to(arm.raiz)),
            "ext": caminho.suffix.lstrip("."),
            "format_id": info.get("format_id"),
            "acodec": info.get("acodec"),
            "abr": info.get("abr"),
            "filesize": caminho.stat().st_size,
            "filesize_relatado": info.get("filesize") or info.get("filesize_approx"),
            "sha256": sha256_arquivo(caminho),
            "baixado_em": agora_utc(),
        },
        # info.json inteiro: é o que permite reconstruir o contexto do vídeo
        # depois que ele sair do ar.
        "info": info,
    })
    arm.salvar_sessao(sessao)
    return sessao


def caminho_ritmo(cidade: str) -> Path:
    """Onde fica a marca do último download. Fora do git: é estado, não dado."""
    return Armazem(cidade).raiz / "tmp" / "ultimo-download.json"


def esperar_a_vez(cidade: str, pausa_s: float | None = None) -> float:
    """Dorme o que falta para completar `pausa_s` desde o último download.

    A marca vive em disco, não em memória, porque o lote é retomável: matar o
    processo e recomeçar não pode zerar a pausa e virar rajada. Devolve os
    segundos efetivamente dormidos.
    """
    cfg = Cadastro.carregar(caminho_cadastro(cidade)).config.ingestao
    pausa = cfg.pausa_historico_s if pausa_s is None else pausa_s
    marca = caminho_ritmo(cidade)
    marca.parent.mkdir(parents=True, exist_ok=True)
    if marca.exists():
        try:
            ultimo = float(json.loads(marca.read_text())["monotonic_wall"])
        except (ValueError, KeyError, json.JSONDecodeError):
            ultimo = 0.0
        falta = pausa - (time.time() - ultimo)
        if falta > 0:
            log.info("ritmo: aguardando %.0fs antes do próximo download", falta)
            time.sleep(falta)
            return falta
    return 0.0


def marcar_download(cidade: str) -> None:
    marca = caminho_ritmo(cidade)
    marca.parent.mkdir(parents=True, exist_ok=True)
    marca.write_text(
        json.dumps({"monotonic_wall": time.time(), "em": agora_utc()}),
        encoding="utf-8")


def baixar_historico(
    cidade: str,
    video_id: str,
    pausa_s: float | None = None,
    forcar: bool = False,
) -> dict[str, Any]:
    """`baixar()` em regime histórico: um por vez, com pausa antes.

    Não faz laço de propósito. Quem itera é o lote, que precisa intercalar
    transcrição entre um download e outro, e essa intercalação é, sozinha,
    a melhor educação de rede que existe aqui: meia hora de ASR entre dois
    toques no YouTube.

    `BloqueioDeRede` sobe sem tratamento: o lote tem de parar, não pular.
    """
    arm = Armazem(cidade)
    if not forcar:
        sessao = (arm.carregar_sessao(video_id)
                  if arm.existe_sessao(video_id) else {})
        if sessao.get("original") and arm.verificar_integridade(video_id):
            log.info("%s: já baixado e íntegro, sem tocar na rede", video_id)
            return sessao
    esperar_a_vez(cidade, pausa_s)
    try:
        return baixar(cidade, video_id, forcar=forcar)
    finally:
        # marca mesmo em falha: tentativa falha também é requisição feita
        marcar_download(cidade)


def _main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("listar", help="lista o canal, ordenado por duração")
    p.add_argument("cidade")
    p.add_argument("--limite", type=int, default=40)

    p = sub.add_parser("baixar", help="baixa o áudio original de um vídeo")
    p.add_argument("cidade")
    p.add_argument("video_id")
    p.add_argument("--forcar", action="store_true")
    p.add_argument("--historico", action="store_true",
                   help="regime histórico: respeita a pausa entre downloads")
    p.add_argument("--pausa", type=float, default=None,
                   help="segundos entre downloads (padrão: do YAML da cidade)")

    p = sub.add_parser("verificar", help="recomputa sha256 dos originais")
    p.add_argument("cidade")
    p.add_argument("video_id", nargs="?")

    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    try:
        if args.cmd == "listar":
            for i in listar_canal(args.cidade, args.limite):
                d = (i["duracao_s"] or 0) // 60
                vivo = " [AO VIVO]" if i["ao_vivo"] else ""
                print(f"{d:>5}min  {i['video_id']}  {(i['titulo'] or '')[:64]}{vivo}")

        elif args.cmd == "baixar":
            s = (baixar_historico(args.cidade, args.video_id, args.pausa,
                                  args.forcar)
                 if args.historico
                 else baixar(args.cidade, args.video_id, args.forcar))
            o = s["original"]
            print(f"{s['video_id']}  {s['titulo']}")
            print(f"  {o['arquivo']}  {o['filesize']/1e6:.1f} MB  "
                  f"{o['ext']}/{o['format_id']}  sha256={o['sha256'][:16]}...")

        elif args.cmd == "verificar":
            arm = Armazem(args.cidade)
            alvos = [args.video_id] if args.video_id else arm.listar_sessoes()
            ruim = 0
            for vid in alvos:
                s = arm.carregar_sessao(vid)
                if not s.get("original"):
                    continue
                ok = arm.verificar_integridade(vid)
                ruim += not ok
                print(f"{'ok  ' if ok else 'RUIM'}  {vid}")
            return 1 if ruim else 0
    except (ErroArmazenamento, Exception) as e:
        if isinstance(e, ErroArmazenamento):
            print(f"ERRO: {e}", file=sys.stderr)
            return 1
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
