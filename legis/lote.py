"""Baixa, transcreve e colhe gabarito das sessões pareadas com ata, uma por vez.

Um vídeo por vez: baixar → transcrever nos dois vieses → colher. O oráculo é a
colheita contra o PDF assinado da ata, que não precisa de ninguém ouvindo nada;
é o que torna esta tarefa um loop de verdade em vez de uma rajada com relatório.

Três propriedades que o desenho protege, e o motivo de cada uma:

- Retomável. O estado vive em disco e o que já existe não é refeito. Um
  lote de 20 horas que precise recomeçar do zero a cada interrupção não é
  retomável, é um brinquedo.
- Sem rajada. A pausa entre downloads é contada em disco (ver
  `ingestao.esperar_a_vez`), então matar o processo e recomeçar não zera o
  relógio. Foi uma rajada que derrubou o acesso ao YouTube em agosto de 2026.
- Para em bloqueio, não contorna. `BloqueioDeRede` encerra o lote inteiro
  com relatório. Pular para o próximo vídeo depois que o servidor pediu
  silêncio é insistir com o custo recaindo sobre o acesso público ao vídeo da
  Câmara.

O lote não toca no gabarito e não recalibra limiar. `colher` e `suite.rodar`
são leitura pura; o que este módulo escreve é áudio, transcrição e o próprio
estado.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any, Sequence

from legis import asr, ingestao, suite
from legis.armazenamento import Armazem, ErroArmazenamento, agora_utc
from legis.cadastro import Cadastro
from legis.gabarito import Pareamento, _pdf_valido, carregar_pareamento
from legis.ingestao import BloqueioDeRede

log = logging.getLogger(__name__)

VIESES_PADRAO = ("hotwords", "semprompt")

# A leitura da ata fica no começo da sessão, que não é o começo do vídeo. A
# transmissão abre antes de a Casa começar, e a espera varia muito: 10,3 min de
# silêncio em KlZ_1WKUGsg contra 27,3 min em sDG9Po0Jjxw. Janela fixa a partir
# do zero erra a leitura em qualquer sessão com espera longa, e transcrever a
# sessão inteira com large-v3 custa quatro vezes o necessário.
#
# Medido nas duas sessões disponíveis, a leitura começa junto com a fala:
#
#   KlZ_1WKUGsg    fala em 616 s   ata colhida em 830–1180 s   (+214 s)
#   sDG9Po0Jjxw    fala em 1636 s  pico de nomes em 1886 s     (+250 s)
#
# 25 min a partir do início da fala é ~4x a folga observada. Se ainda assim a
# leitura cair fora, `colher` devolve `localizada: false`, a suíte pula a
# sessão dizendo por quê e o lote registra o caso: o erro aparece, não passa.
JANELA_ATA_S = 1500.0

# Sonda barata para achar o início da fala. O VAD torna silêncio quase grátis
# (10 min de silêncio saem em 1 s), então ela varre a sessão inteira por ~1% do
# custo de uma passada `large-v3`.
MODELO_SONDA = "tiny"

RELATA_A_CADA = 5


def caminho_estado(cidade: str) -> Path:
    return Armazem(cidade).raiz / "lote-colheita.json"


def carregar_estado(cidade: str) -> dict[str, Any]:
    p = caminho_estado(cidade)
    if not p.exists():
        return {"cidade": cidade, "criado_em": agora_utc(), "sessoes": {}}
    return json.loads(p.read_text(encoding="utf-8"))


def salvar_estado(cidade: str, estado: dict[str, Any]) -> None:
    estado["atualizado_em"] = agora_utc()
    caminho_estado(cidade).write_text(
        json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8")


def ja_baixado(cidade: str, video_id: str) -> bool:
    arm = Armazem(cidade)
    if not arm.existe_sessao(video_id):
        return False
    s = arm.carregar_sessao(video_id)
    return bool(s.get("original")) and arm.verificar_integridade(video_id)


def caminho_sonda(cidade: str, video_id: str) -> Path:
    nome = asr.nome_saida(video_id, MODELO_SONDA, "semprompt", None, None)
    return Armazem(cidade).dir_transcricoes / f"{nome}.json"


def inicio_da_fala(cidade: str, video_id: str) -> float:
    """Primeiro segundo com fala, por uma passada `tiny` na sessão inteira.

    Fica em cache: a sonda é barata, mas não é de graça, e o lote é retomável.
    Devolve 0.0 se a sonda não achar fala nenhuma: aí a janela começa do zero
    e o `colher` decide se deu ou não.
    """
    destino = caminho_sonda(cidade, video_id)
    if not destino.exists():
        log.info("%s: sondando início da fala com %s", video_id, MODELO_SONDA)
        asr.transcrever(cidade, video_id, modelo=MODELO_SONDA,
                        vies="semprompt")
    segs = json.loads(destino.read_text(encoding="utf-8"))["segmentos"]
    if not segs:
        log.warning("%s: a sonda não encontrou fala nenhuma na sessão inteira",
                    video_id)
        return 0.0
    return float(segs[0]["inicio"])


def ata_legivel(cidade: str, par: Pareamento) -> bool:
    """O PDF da ata existe e abre?

    Esta checagem custa milissegundos e vale horas. O oráculo do lote é a ata:
    sem PDF legível, transcrever a sessão produz zero gabarito: o ASR roda, o
    arquivo fica no disco, e a colheita devolve nada sem ninguém entender por
    quê. Em 2026-08-17, 36 dos 44 arquivos em `atas/` eram páginas de desafio
    anti-robô salvas com extensão `.pdf` e versionadas como se fossem dado;
    das 24 atas pareadas, só uma abria. Sem esta guarda o lote gastaria ~15 h
    de CPU para não medir nada.
    """
    return _pdf_valido(Armazem(cidade).raiz / par.arquivo)


def alvos(cidade: str, so_confirmados: bool = False,
          incluir_suspeitos: bool = True) -> list[Pareamento]:
    """Pares que podem virar medição, em ordem de número de ata.

    `so_confirmados` existe para o dia em que a conferência humana tiver
    passado pelo pareamento. Hoje nenhum par está `confirmado: true`, então
    ligá-lo produz lote vazio, e isso é dito em voz alta, não silenciosamente
    tratado como "nada a fazer".
    """
    pares = [p for p in carregar_pareamento(cidade) if p.lida_em]
    if so_confirmados:
        pares = [p for p in pares if p.confirmado]
    if not incluir_suspeitos:
        pares = [p for p in pares if not p.suspeito]
    return sorted(pares, key=lambda p: p.numero)


def falta_fazer(cidade: str, par: Pareamento, vieses: Sequence[str],
                janela_s: float | None, modelo: str) -> list[str]:
    """O que ainda falta para esta sessão: 'baixar' e/ou 'asr:<vies>'.

    A existência da transcrição é consultada pela mesma função que a suíte usa
    para achá-la (`suite.transcricao_de`). Prever o nome do arquivo aqui
    duplicaria a regra de nomeação e sairia do ar assim que a janela mudasse:
    e a janela agora depende do início da fala, que varia por sessão.
    """
    vid = par.lida_em or ""
    pendente: list[str] = []
    if not ja_baixado(cidade, vid):
        pendente.append("baixar")
    for v in vieses:
        if suite.transcricao_de(cidade, vid, v, modelo) is None:
            pendente.append(f"asr:{v}")
    return pendente


def processar(
    cidade: str,
    par: Pareamento,
    vieses: Sequence[str],
    janela_s: float | None,
    modelo: str,
    pausa_s: float | None,
) -> dict[str, Any]:
    """Leva uma sessão de par de ata a transcrições prontas para colher.

    `BloqueioDeRede` não é capturado aqui de propósito: quem decide parar o
    lote é o laço, e ele precisa distinguir "este vídeo falhou" de "o alvo
    fechou a porta".
    """
    vid = par.lida_em or ""
    reg: dict[str, Any] = {"ata": par.numero, "video_id": vid,
                           "data_ata": par.data_ata, "em": agora_utc()}

    if not ja_baixado(cidade, vid):
        log.info("ata %d → %s: baixando", par.numero, vid)
        ingestao.baixar_historico(cidade, vid, pausa_s=pausa_s)
        reg["baixado"] = True
    else:
        reg["baixado"] = "já estava"

    if janela_s is None:
        inicio = None
    else:
        inicio = inicio_da_fala(cidade, vid)
        reg["inicio_da_fala_s"] = round(inicio, 1)
        reg["janela"] = [round(inicio, 1), janela_s]
        log.info("ata %d → %s: fala começa em %.0fs (%.1f min); janela "
                 "%.0f–%.0fs", par.numero, vid, inicio, inicio / 60,
                 inicio, inicio + janela_s)

    feitos = []
    for v in vieses:
        if suite.transcricao_de(cidade, vid, v, modelo) is not None:
            feitos.append(f"{v}:já")
            continue
        log.info("ata %d → %s: ASR %s", par.numero, vid, v)
        asr.transcrever(cidade, vid, modelo=modelo, vies=v,
                        inicio_s=inicio, duracao_s=janela_s)
        feitos.append(f"{v}:novo")
    reg["asr"] = feitos
    reg["estado"] = "ok"
    return reg


def _fmt_relatorio(r: dict[str, Any]) -> tuple[str, list[float]]:
    """Texto do relatório acumulado e a lista de p-valores encontrados."""
    linhas = [
        f"  sessões usadas: {r['sessoes']}  "
        f"(ocorrências decidíveis: {r['ocorrencias_decidiveis']}"
        f" de {r['ocorrencias_totais']})",
    ]
    for v, x in r["por_vies"].items():
        ic = x.get("ic95") or [None, None]
        linhas.append(
            f"    {v:<10} {x['acertos']:>3}/{x['denominador']:<3} "
            f"recall={x['recall']}  IC95=[{ic[0]}, {ic[1]}]")
    ps: list[float] = []
    linhas.append("  McNemar (pareado):")
    for c in r["comparacoes"]:
        ps.append(c["p_mcnemar"])
        marca = "  <-- p < 0,05" if c["p_mcnemar"] < 0.05 else ""
        linhas.append(
            f"    {c['a']:<10} vs {c['b']:<10} "
            f"só_a={c['so_a']:<3} só_b={c['so_b']:<3} "
            f"p={c['p_mcnemar']}{marca}")
    if r.get("sessoes_puladas"):
        linhas.append(f"  puladas: {len(r['sessoes_puladas'])} "
                      f"(leitura da ata não localizada na janela)")
        for s in r["sessoes_puladas"]:
            linhas.append(f"    ata {s['ata']} ({s['video_id']}): {s['motivo']}")
    return "\n".join(linhas), ps


def relatar(cidade: str, vieses: Sequence[str]) -> dict[str, Any] | None:
    """Roda a suíte sobre tudo que já existe e imprime o acumulado.

    Falha de relatório não derruba o lote: o relatório é observação, e perder
    doze horas de transcrição porque uma sessão gravou um JSON truncado seria
    trocar o trabalho caro pelo barato.
    """
    try:
        r = suite.rodar(cidade, list(vieses))
    except Exception as e:                      # noqa: BLE001, ver docstring
        log.error("relatório falhou (o lote continua): %s: %s",
                  type(e).__name__, e)
        return None
    texto, ps = _fmt_relatorio(r)
    print(f"\n=== acumulado ({r['sessoes']} sessões) ===\n{texto}", flush=True)
    if any(p < 0.05 for p in ps):
        print("\n  *** ALGUM PAR CRUZOU p < 0,05. A diferença entre viéses "
              "passou a ser sustentada pelo teste pareado — a decisão do "
              "hotwords deixa de ser provisória por falta de evidência. "
              "Continuando o lote. ***\n", flush=True)
    return r


def rodar_lote(
    cidade: str,
    vieses: Sequence[str] = VIESES_PADRAO,
    janela_s: float | None = JANELA_ATA_S,
    modelo: str = "large-v3",
    limite: int | None = None,
    pausa_s: float | None = None,
    relata_a_cada: int = RELATA_A_CADA,
    so_confirmados: bool = False,
) -> dict[str, Any]:
    estado = carregar_estado(cidade)
    estado.setdefault("sessoes", {})
    estado["janela_s"] = janela_s
    estado["vieses"] = list(vieses)

    pares = alvos(cidade, so_confirmados=so_confirmados)
    if not pares:
        aviso = ("nenhum par elegível: "
                 + ("--so-confirmados está ligado e nenhum par tem "
                    "`confirmado: true` (a conferência humana não passou)"
                    if so_confirmados else "não há pareamento com vídeo"))
        log.warning(aviso)
        estado["ultimo_aviso"] = aviso
        salvar_estado(cidade, estado)
        return estado

    max_tentativas = Cadastro.carregar(
        Path("dados/cidades") / f"{cidade}.yaml").config.ingestao.max_tentativas

    # Guarda barata antes da cara: sem ata legível não há o que colher.
    sem_ata = [p for p in pares if not ata_legivel(cidade, p)]
    pares = [p for p in pares if ata_legivel(cidade, p)]
    if sem_ata:
        estado["sem_ata_legivel"] = [p.numero for p in sem_ata]
        log.warning(
            "%d de %d sessões estão FORA do lote: o PDF da ata não abre "
            "(atas %s). Rode `python -m legis.gabarito baixar-atas %s <ano> "
            "--pausa 25` antes — transcrevê-las produziria zero gabarito.",
            len(sem_ata), len(sem_ata) + len(pares),
            ", ".join(str(p.numero) for p in sem_ata[:12])
            + ("…" if len(sem_ata) > 12 else ""), cidade)
    if not pares:
        estado["ultimo_aviso"] = (
            "nenhuma sessão tem ata legível; o oráculo do lote não existe")
        salvar_estado(cidade, estado)
        return estado

    fila = [p for p in pares
            if falta_fazer(cidade, p, vieses, janela_s, modelo)]
    prontas_antes = len(pares) - len(fila)
    print(f"{len(pares)} pares com ata legível | {prontas_antes} já completas | "
          f"{len(fila)} na fila", flush=True)
    if limite:
        fila = fila[:limite]
        print(f"limite: processando {len(fila)}", flush=True)

    concluidas = 0
    for i, par in enumerate(fila, start=1):
        vid = par.lida_em or ""
        anterior = estado["sessoes"].get(vid, {})
        tentativas = int(anterior.get("tentativas", 0))
        if tentativas >= max_tentativas:
            log.warning("ata %d (%s) já falhou %d vezes; pulando. Motivo da "
                        "última: %s", par.numero, vid, tentativas,
                        anterior.get("motivo", "—")[:120])
            continue
        try:
            log.info("[%d/%d] ata %d (%s)", i, len(fila), par.numero, vid)
            reg = processar(cidade, par, vieses, janela_s, modelo, pausa_s)
            reg["tentativas"] = tentativas + 1
            estado["sessoes"][vid] = reg
            concluidas += 1
        except BloqueioDeRede as e:
            estado["sessoes"][vid] = {
                **anterior, "ata": par.numero, "video_id": vid,
                "estado": "bloqueio", "motivo": str(e)[:400],
                "tentativas": tentativas + 1, "em": agora_utc()}
            estado["parado_por"] = "bloqueio_de_rede"
            estado["parado_em"] = agora_utc()
            salvar_estado(cidade, estado)
            print("\n" + "=" * 70, file=sys.stderr)
            print("LOTE PARADO — BLOQUEIO DE REDE", file=sys.stderr)
            print("=" * 70, file=sys.stderr)
            print(f"ata {par.numero} ({vid})\n\n{e}", file=sys.stderr)
            print(
                "\nNada foi contornado. O lote é retomável: corrija o acesso "
                "(ou espere) e rode o mesmo comando de novo — o que já foi "
                "baixado e transcrito não será refeito.", file=sys.stderr)
            raise
        except (ErroArmazenamento, RuntimeError, OSError, ValueError) as e:
            log.error("ata %d (%s) falhou: %s", par.numero, vid, e)
            estado["sessoes"][vid] = {
                **anterior, "ata": par.numero, "video_id": vid,
                "estado": "falhou", "motivo": str(e)[:400],
                "tentativas": tentativas + 1, "em": agora_utc()}
            salvar_estado(cidade, estado)
            continue

        salvar_estado(cidade, estado)
        if concluidas % relata_a_cada == 0:
            estado["ultimo_relatorio"] = relatar(cidade, vieses)
            salvar_estado(cidade, estado)

    if concluidas % relata_a_cada != 0 or concluidas == 0:
        estado["ultimo_relatorio"] = relatar(cidade, vieses)
    estado["terminado_em"] = agora_utc()

    # Estado final inequívoco. "terminou" não é resposta: um lote que tentou 21
    # sessões e falhou nas 21 também termina. Quem lê o log tem de saber, na
    # última linha e sem interpretar, se pode seguir adiante, e o custo de
    # errar essa leitura é retomar um lote que precisava de intervenção, ou
    # esperar por um que já acabou.
    falhas = [s for s in estado["sessoes"].values() if s.get("estado") == "falhou"]
    estado["resultado"] = "CONCLUIDO" if concluidas and not falhas else "FALHOU"
    print("\n" + "=" * 70, flush=True)
    if concluidas and not falhas:
        print(f"CONCLUÍDO — {concluidas} sessão(ões) processada(s), 0 falhas.",
              flush=True)
    else:
        motivos: dict[str, int] = {}
        for s in falhas:
            chave = (s.get("motivo") or "sem motivo registrado").split("\n")[0][:110]
            motivos[chave] = motivos.get(chave, 0) + 1
        if concluidas:
            print(f"FALHOU PARCIALMENTE — {concluidas} processada(s), "
                  f"{len(falhas)} falha(s).", flush=True)
        else:
            print(f"FALHOU — nenhuma sessão processada, "
                  f"{len(falhas)} falha(s).", flush=True)
        for m, n in sorted(motivos.items(), key=lambda kv: -kv[1]):
            print(f"  {n:>3}x  {m}", flush=True)
        print("  O acumulado abaixo NÃO inclui as sessões que falharam.",
              flush=True)
    print("=" * 70, flush=True)
    salvar_estado(cidade, estado)
    return estado


def _main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("colheita", help="baixa, transcreve e colhe, em lote")
    p.add_argument("cidade")
    p.add_argument("--vieses", nargs="+", default=list(VIESES_PADRAO))
    p.add_argument("--janela", type=float, default=JANELA_ATA_S,
                   help="segundos a transcrever a partir do INÍCIO DA FALA, "
                        "localizado por sonda tiny (0 = sessão inteira)")
    p.add_argument("--modelo", default="large-v3")
    p.add_argument("--limite", type=int, default=None,
                   help="processa no máximo N sessões nesta execução")
    p.add_argument("--pausa", type=float, default=None,
                   help="segundos entre downloads (padrão: do YAML da cidade)")
    p.add_argument("--a-cada", type=int, default=RELATA_A_CADA,
                   help="relatar a suíte a cada N sessões concluídas")
    p.add_argument("--so-confirmados", action="store_true",
                   help="só pares com `confirmado: true` (hoje: nenhum)")

    p = sub.add_parser("estado", help="mostra o que falta, sem tocar em nada")
    p.add_argument("cidade")
    p.add_argument("--vieses", nargs="+", default=list(VIESES_PADRAO))
    p.add_argument("--janela", type=float, default=JANELA_ATA_S)
    p.add_argument("--modelo", default="large-v3")

    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    janela = None if getattr(args, "janela", None) == 0 else args.janela

    try:
        if args.cmd == "colheita":
            rodar_lote(args.cidade, args.vieses, janela, args.modelo,
                       args.limite, args.pausa, args.a_cada,
                       args.so_confirmados)
        elif args.cmd == "estado":
            pares = alvos(args.cidade)
            pend = 0
            for par in pares:
                falta = falta_fazer(args.cidade, par, args.vieses, janela,
                                    args.modelo)
                pend += bool(falta)
                marca = "ok  " if not falta else "    "
                print(f"{marca}ata {par.numero:>3}  {par.lida_em}  "
                      f"{par.data_ata}  {'; '.join(falta) or 'completa'}")
            print(f"\n{len(pares) - pend} completas, {pend} pendentes")
    except BloqueioDeRede:
        return 2
    except ErroArmazenamento as e:
        print(f"ERRO: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
