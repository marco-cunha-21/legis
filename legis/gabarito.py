"""Colhe gabarito de nome próprio da ata lida em voz alta, sem ninguém ouvir o áudio.

Toda sessão começa com a leitura em voz alta da ata da sessão anterior, e essa
ata é publicada em PDF assinado. Existe, portanto, um trecho por sessão onde
texto oficial e áudio estão alinhados: um gerador semanal de gabarito.

O que este módulo não faz, de propósito:

- Não colhe sigla. A ata escreve "Requerimento endereçado à SET"; o leitor
  diz "apresentaram matérias os vereadores...". A sigla está no documento
  porque é protocolo de tramitação, não porque foi pronunciada. Usá-la como
  gabarito produziria erro de ASR onde não houve fala.
- Não conta compressão do leitor como erro. Essa é a distinção central e
  está em `classificar()`.

Limite que precisa viajar junto com todo número daqui: o trecho da ata é o
registro acústico mais fácil da sessão: leitor único, fala lida, microfone de
mesa, sem sobreposição, sem emoção. Serve como sinal relativo ("hotwords
melhorou") e superestima o absoluto.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import yaml

from legis import rede
from legis.armazenamento import Armazem
from legis.cadastro import Cadastro, marca_pendurada, normalizar

log = logging.getLogger(__name__)

# Quanto tempo de gravação procurar, contado do início da transcrição, não do
# início do vídeo. A leitura vem logo após a abertura e o trecho bíblico; em
# 13/08/2026 começou aos 13:59 de um vídeo que começa a falar aos 10:16.
#
# Já foi timestamp absoluto, e isso quebrou silenciosamente quando o lote
# passou a transcrever uma janela ancorada no início da fala em vez da sessão
# inteira: a ata 33 tem transcrição de 1636 s a 3135 s, o corte em 1800
# absoluto varria só os primeiros 164 s dela, e a colheita achou 1 âncora de
# 45 nomes. Com o corte relativo, acha 68 menções. Nenhum erro foi levantado:
# a sessão só saiu como "leitura não localizada".
JANELA_BUSCA_S = 1800.0

# Alinhamento de sequência sobre entidades, não sobre palavras: o que se
# compara é "a ordem em que os nomes aparecem", e lacunas são esperadas dos
# dois lados (o leitor comprime; o ASR erra).
NW_ACERTO = 2.0
NW_ERRO = -1.0
NW_LACUNA = -1.0

# Abaixo disto, a leitura não foi localizada e a sessão é descartada em vez de
# produzir número inventado.
MIN_ANCORAS = 5

# Duas menções da mesma pessoa a menos disto são a mesma citação, recortada.
JANELA_FUSAO_S = 2.0
MIN_FRACAO_ANCORAS = 0.25


class ErroGabarito(Exception):
    pass


# ---------------------------------------------------------------------------
# Pareamento ata ↔ vídeo
# ---------------------------------------------------------------------------

# O sufixo opcional (-1, -2) aparece quando a Casa republica a mesma ata.
_ATA_ARQ = re.compile(
    r"ata-da-(?P<num>\d+)a-sessao[a-z-]*?-(?P<d>\d{1,2})-(?P<m>\d{1,2})-(?P<a>\d{2,4})"
    r"(?:-\d+)?\.pdf$"
)

# Sessões são terça, quarta e quinta. A ata de uma sessão é lida na seguinte,
# então o intervalo normal é de 1 a 7 dias. Acima disso o par pode ser
# legítimo (recesso) ou pode ser falta de vídeo na listagem, e a diferença
# não se decide por data. Marca-se `suspeito` e quem arbitra é o alinhamento:
# se os nomes da ata não aparecem no áudio, a colheita descarta a sessão.
MAX_DIAS_ENTRE_SESSOES = 7
_TITULO_DATA = re.compile(r"(?P<d>\d{2})/(?P<m>\d{2})/(?P<a>\d{4})")


@dataclass
class Pareamento:
    numero: int
    data_ata: str
    arquivo: str
    lida_em: str | None = None
    data_video: str | None = None
    titulo_video: str | None = None
    origem: str = "automatico"
    dias_ate_leitura: int | None = None
    suspeito: bool = False
    # A calibração humana marca isto. Enquanto for falso, todo número derivado
    # sai como provisório.
    confirmado: bool = False


def _data_do_arquivo(nome: str) -> tuple[int, dt.date] | None:
    m = _ATA_ARQ.search(nome)
    if not m:
        return None
    ano = int(m["a"])
    ano += 2000 if ano < 100 else 0
    try:
        return int(m["num"]), dt.date(ano, int(m["m"]), int(m["d"]))
    except ValueError:
        return None


def _data_do_titulo(titulo: str) -> dt.date | None:
    m = _TITULO_DATA.search(titulo or "")
    if not m:
        return None
    try:
        return dt.date(int(m["a"]), int(m["m"]), int(m["d"]))
    except ValueError:
        return None


def caminho_pareamento(cidade: str) -> Path:
    return Armazem(cidade).raiz / "pareamento-atas.yaml"


def parear(cidade: str, so_plenarias: bool = True) -> list[Pareamento]:
    """Casa cada ata com o vídeo da sessão seguinte, onde ela é lida.

    O pareamento é por data e fica gravado em YAML para ser conferível e
    corrigível: linha com `origem: manual` nunca é sobrescrita. Presumir o
    pareamento sem registrar seria fabricar procedência.
    """
    arm = Armazem(cidade)
    canal = json.loads((arm.raiz / "canal.json").read_text(encoding="utf-8"))
    videos = []
    for v in canal:
        if so_plenarias and "plen" not in (v.get("titulo") or "").lower():
            continue
        d = _data_do_titulo(v.get("titulo") or "")
        if d:
            videos.append((d, v))
    videos.sort(key=lambda x: x[0])

    existentes = {p.arquivo: p for p in carregar_pareamento(cidade)}

    # Correção humana é soberana, e reserva o vídeo que ocupa.
    manuais: list[Pareamento] = []
    reservados: set[str] = set()
    brutos: list[tuple[int, dt.date, str, Pareamento | None]] = []
    invalidas: list[str] = []
    for pdf in sorted((arm.raiz / "atas").glob("*.pdf")):
        # Conta só ata válida, nunca arquivo com extensão `.pdf`: um HTML de
        # reCAPTCHA salvo como `.pdf` fabricaria um par que a colheita depois
        # descarta sem dizer por quê.
        if not _pdf_valido(pdf):
            invalidas.append(pdf.name)
            continue
        info = _data_do_arquivo(pdf.name)
        if not info:
            log.warning("nome de ata fora do padrão, ignorada: %s", pdf.name)
            continue
        numero, data_ata = info
        rel = str(pdf.relative_to(arm.raiz))
        anterior = existentes.get(rel)
        if anterior and anterior.origem == "manual":
            manuais.append(anterior)
            if anterior.lida_em:
                reservados.add(anterior.lida_em)
            continue
        brutos.append((numero, data_ata, rel, anterior))

    def _candidato(data_ata: dt.date) -> tuple[dt.date, dict] | None:
        return next(((d, v) for d, v in videos
                     if d > data_ata and v["video_id"] not in reservados), None)

    # O pareamento é um-para-um: a sessão seguinte lê exatamente uma ata, a
    # imediatamente anterior a ela. Sem essa restrição, um único vídeo é
    # reivindicado por toda ata que o antecede, e quando faltam vídeos na
    # listagem do canal (aqui: o canal começa em 21/05, as atas em 25/02), o
    # primeiro vídeo disponível acumula dezenas de atas com 80 dias de
    # intervalo. Pareamento fabricado é pior que pareamento ausente: ele entra
    # na colheita e vira número.
    melhor: dict[str, dt.date] = {}
    for _n, data_ata, _rel, _ant in brutos:
        seg = _candidato(data_ata)
        if seg and data_ata > melhor.get(seg[1]["video_id"], dt.date.min):
            melhor[seg[1]["video_id"]] = data_ata

    saida: list[Pareamento] = list(manuais)
    sem_video = 0
    for numero, data_ata, rel, anterior in brutos:
        seg = _candidato(data_ata)
        if seg and melhor.get(seg[1]["video_id"]) != data_ata:
            seg = None                      # outra ata está mais perto do vídeo
            sem_video += 1
        dias = (seg[0] - data_ata).days if seg else None
        saida.append(Pareamento(
            numero=numero,
            data_ata=data_ata.isoformat(),
            arquivo=rel,
            lida_em=seg[1]["video_id"] if seg else None,
            data_video=seg[0].isoformat() if seg else None,
            titulo_video=seg[1]["titulo"] if seg else None,
            dias_ate_leitura=dias,
            suspeito=dias is None or dias > MAX_DIAS_ENTRE_SESSOES,
            # Confirmação humana vale para um par; sem vídeo não há par.
            confirmado=bool(anterior.confirmado) if (anterior and seg) else False,
        ))
    if invalidas:
        log.warning(
            "%d arquivo(s) em atas/ NÃO são PDF e ficaram fora do pareamento: "
            "%s. Provável reCAPTCHA salvo com extensão .pdf; peça por LAI "
            "em vez de repetir o download.",
            len(invalidas), ", ".join(invalidas[:8]))
    if sem_video:
        log.warning(
            "%d atas ficaram sem vídeo: o primeiro vídeo posterior a elas "
            "pertence a uma ata mais próxima. A sessão em que foram lidas não "
            "está na listagem do canal.", sem_video)

    saida.sort(key=lambda p: p.numero)
    caminho_pareamento(cidade).write_text(
        yaml.safe_dump([asdict(p) for p in saida], allow_unicode=True,
                       sort_keys=False),
        encoding="utf-8")
    return saida


def carregar_pareamento(cidade: str) -> list[Pareamento]:
    p = caminho_pareamento(cidade)
    if not p.exists():
        return []
    dados = yaml.safe_load(p.read_text(encoding="utf-8")) or []
    return [Pareamento(**d) for d in dados]


# ---------------------------------------------------------------------------
# Download das atas
# ---------------------------------------------------------------------------

ASSINATURA_PDF = b"%PDF"


def _pdf_valido(caminho: Path) -> bool:
    """PDF de verdade: assinatura correta e pelo menos uma página.

    A checagem de assinatura vem primeiro porque é ela que separa "PDF
    corrompido" de "não é PDF nenhum". O que o site devolve sob limite de taxa
    é uma página de reCAPTCHA com extensão `.pdf`, e ela começa com `<html`.
    Deixar isso para o pypdf descobrir gasta um parse e polui o log com
    `invalid pdf header` como se fosse aviso, quando é o diagnóstico.
    """
    try:
        with caminho.open("rb") as fh:
            if fh.read(len(ASSINATURA_PDF)) != ASSINATURA_PDF:
                return False
    except OSError:
        return False
    try:
        from pypdf import PdfReader
        return len(PdfReader(str(caminho)).pages) > 0
    except Exception:
        return False


class BloqueioDeCaptcha(ErroGabarito):
    """O site respondeu com desafio anti-robô no lugar do arquivo.

    Sobe imediatamente e interrompe o lote. Continuar depois disto é insistir
    contra quem pediu silêncio, e o custo não recai sobre quem insiste: recai
    sobre o acesso público ao documento. O que fica pendente vira pedido de
    LAI, não mais requisição.
    """


def e_captcha(bruto: bytes) -> bool:
    """O corpo recebido é página de desafio, e não o arquivo pedido?"""
    if bruto[:len(ASSINATURA_PDF)] == ASSINATURA_PDF:
        return False
    amostra = bruto[:4096].lower()
    return any(m in amostra for m in
               (b"recaptcha", b"captcha", b"challenge", b"sha1(",
                b"will redirect", b"<html"))


def baixar_atas(cidade: str, ano: int, pausa: float | None = None,
                limite: int | None = None) -> dict[str, int]:
    """Baixa as atas de um ano, validando cada PDF.

    Valida porque o site devolve página HTML de erro com o nome do PDF
    quando limita a taxa: 56 requisições seguidas produziram 49 arquivos de
    4,7 KB que só falham quando alguém tenta lê-los, muito depois. Arquivo
    inválido é apagado em vez de ficar no disco parecendo dado.

    `limite` é o teto de atas novas por execução, e existe para a execução
    agendada. É a mesma regra da ingestão de vídeo, "uma sessão nova por vez, no ritmo
    natural, nunca em rajada", aplicada às atas: foi rajada que derrubou o
    acesso, e um ciclo que rodasse depois de semanas de intervalo pediria
    dezenas de arquivos de uma vez, reproduzindo exatamente a causa.

    Com teto, a fila drena em algumas noites e o pedido nunca vira rajada. O
    que sobra é relatado em `restantes`, para que "parou no teto" não se
    confunda com "não havia mais nada".
    """
    import time
    import urllib.error
    import urllib.request

    from legis.censo import ua_de

    cad = Cadastro.carregar(Path("dados/cidades") / f"{cidade}.yaml")
    cfg = cad.config.atas
    if not cfg.indice:
        raise ErroGabarito(
            f"{cidade}: declare `atas.indice` no YAML para baixar atas")
    indice = cfg.indice.format(ano=ano)
    base = (cfg.base_pdf or indice).format(ano=ano).rstrip("/")
    pausa = cfg.pausa_s if pausa is None else pausa

    destino = Armazem(cidade).raiz / "atas"
    destino.mkdir(parents=True, exist_ok=True)

    def buscar(url: str) -> bytes:
        rede.conferir(url)          # robots.txt e host parado depois de 401, 403 ou 429
        req = urllib.request.Request(url, headers={
            "User-Agent": ua_de("atas em PDF para gabarito de nome"),
            "Accept-Encoding": "gzip, deflate",
            "Accept-Language": "pt-BR,pt;q=0.9",
        })
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                bruto = r.read()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 429):
                raise rede.parar(url, e.code, e.headers) from None
            raise
        if r.headers.get("Content-Encoding") == "gzip":
            import gzip
            bruto = gzip.decompress(bruto)
        return bruto

    html = buscar(indice).decode("utf-8", "replace")
    nomes = sorted(set(re.findall(r"ata-[a-z0-9-]*\.pdf", html)))
    if not nomes:
        # Zero atas quase sempre quer dizer a página de desafio
        # anti-robô servida no lugar do índice. Devolver 0 sem erro faria
        # a colheita seguinte parecer vazia por falta de dado.
        baixo = html.lower()
        desafio = any(m in baixo for m in
                      ("recaptcha", "captcha", "challenge", "will redirect"))
        raise ErroGabarito(
            f"nenhuma ata encontrada em {indice}. "
            + ("O site respondeu com reCAPTCHA no lugar do índice — é limite "
               "de taxa deste IP, não erro de configuração. Esperar e repetir "
               "com --pausa maior; foi o que 56 requisições seguidas causaram."
               if desafio else
               "Confira `atas.indice` no YAML: o padrão de URL pode ter mudado.")
        )
    log.info("%d atas listadas em %s", len(nomes), indice)

    contagem = {"ja_tinha": 0, "baixadas": 0, "falhas": 0, "restantes": 0}
    pendentes = [n for n in nomes
                 if not (destino / n).exists() or not _pdf_valido(destino / n)]
    for i, nome in enumerate(nomes):
        alvo = destino / nome
        if alvo.exists() and _pdf_valido(alvo):
            contagem["ja_tinha"] += 1
            continue
        if limite is not None and contagem["baixadas"] >= limite:
            # Teto atingido. Não é "acabou": conta o que ficou, para que a
            # próxima volta saiba que tem trabalho e o relatório não pareça
            # completo.
            contagem["restantes"] += 1
            continue
        # Baixa para temporário e só move depois de validar. Escrever direto no
        # destino deixa uma página de reCAPTCHA no caminho do `.pdf` durante as
        # tentativas, e se o processo morre nessa janela, o lixo fica no disco
        # parecendo dado. Foi exatamente assim que 4 atas sobreviveram: o
        # processo foi interrompido entre a escrita e a validação.
        temporario = alvo.with_suffix(".pdf.parcial")
        for tentativa in range(4):
            try:
                bruto = buscar(f"{base}/{nome}")
            except Exception as e:
                log.debug("%s: %s", nome, e)
                time.sleep(pausa * (tentativa + 2))
                continue
            if e_captcha(bruto):
                temporario.unlink(missing_ok=True)
                faltam = [n for n in pendentes if n != nome or True]
                faltam = [n for n in faltam
                          if not (destino / n).exists()
                          or not _pdf_valido(destino / n)]
                raise BloqueioDeCaptcha(
                    f"reCAPTCHA no lugar de {nome!r}. PARADO — nenhuma outra "
                    f"ata foi pedida.\n"
                    f"{len(faltam)} pendentes: "
                    + ", ".join(faltam[:12])
                    + ("…" if len(faltam) > 12 else "")
                    + "\nNão contorne o desafio. Espere e repita com --pausa "
                      "maior, ou peça por LAI.")
            temporario.write_bytes(bruto)
            if _pdf_valido(temporario):
                temporario.replace(alvo)
                contagem["baixadas"] += 1
                break
            temporario.unlink(missing_ok=True)
            time.sleep(pausa * (tentativa + 2))
        else:
            temporario.unlink(missing_ok=True)
            alvo.unlink(missing_ok=True)
            contagem["falhas"] += 1
            log.warning("não baixou e NÃO deixou arquivo: %s", nome)
        time.sleep(pausa)
    return contagem


# ---------------------------------------------------------------------------
# Extração: sequência ordenada de nomes na ata
# ---------------------------------------------------------------------------

@dataclass
class MencaoAta:
    posicao: int
    entidade_id: str
    tipo: str
    forma: str


def texto_do_pdf(caminho: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as e:  # pragma: no cover
        raise ErroGabarito("extrair ata exige pypdf: pip install -e '.[pdf]'") from e
    bruto = "".join(p.extract_text() or "" for p in PdfReader(str(caminho)).pages)
    return re.sub(r"\s+", " ", bruto)


def nomes_da_ata(cad: Cadastro, texto: str,
                 data: str | None = None) -> list[MencaoAta]:
    """Sequência ordenada de pessoas citadas na ata, na ordem do documento.

    Passa por `resolver_mencao()` e não por casamento direto: o PDF traz o
    nome oficial em caixa alta e o casamento é fácil, mas o que entra no
    gabarito tem de ser id do cadastro, nunca string solta. E é aqui que
    ex-vereador citado como autor de projeto entra, com a lista de falantes
    ele sairia de fora.
    """
    norm = normalizar(texto)
    # mapa posição-no-normalizado → todas as formas conhecidas
    achados: list[tuple[int, int, str, str]] = []
    formas: list[tuple[str, str]] = []
    for ver in cad:
        formas += [(f, ver.id) for f in ver.nomes]
    for ent in cad.config.entidades:
        formas += [(f, ent.id) for f in ent.nomes]

    for forma, pid in formas:
        alvo = normalizar(forma)
        if len(alvo) < 4:
            continue
        for m in re.finditer(rf"(?<!\w){re.escape(alvo)}(?!\w)", norm):
            achados.append((m.start(), m.end(), pid, forma))

    # sobreposição: vence a forma mais longa ("<nome> <sobrenome>" engole
    # "Fulano"), senão a mesma citação conta duas vezes.
    achados.sort(key=lambda a: (a[0], -(a[1] - a[0])))
    saida: list[MencaoAta] = []
    fim_anterior = -1
    for ini, fim, pid, forma in achados:
        if ini < fim_anterior:
            continue
        r = cad.resolver_mencao(forma, data)
        if r is None:
            # forma ambígua no cadastro; não entra no gabarito
            continue
        rid, tipo, _ = r
        if rid != pid:
            continue
        saida.append(MencaoAta(posicao=ini, entidade_id=rid, tipo=tipo, forma=forma))
        fim_anterior = fim
    return saida


# ---------------------------------------------------------------------------
# Detecção: sequência de nomes na transcrição, com tempo
# ---------------------------------------------------------------------------

@dataclass
class MencaoAudio:
    inicio_s: float
    fim_s: float
    entidade_id: str
    trecho: str
    score: float


def palavras_de(transcricao: dict[str, Any]) -> list[dict[str, Any]]:
    saida: list[dict[str, Any]] = []
    for seg in transcricao["segmentos"]:
        if seg.get("palavras"):
            saida += seg["palavras"]
        else:
            saida.append({"palavra": seg["texto"], "inicio": seg["inicio"],
                          "fim": seg["fim"], "prob": None})
    return saida


def nomes_no_audio(
    cad: Cadastro,
    transcricao: dict[str, Any],
    ate_s: float = JANELA_BUSCA_S,
    max_n: int = 4,
    data: str | None = None,
) -> list[MencaoAudio]:
    """Varre n-gramas da transcrição e devolve as menções que resolvem.

    Varredura por n-grama porque é o que a atribuição terá: não se sabe onde o
    nome começa, só há texto.
    """
    todas = palavras_de(transcricao)
    # `ate_s` é duração a partir do início da transcrição, não instante do
    # relógio do vídeo. Uma transcrição de janela começa onde a fala começa,
    # que em Goiânia varia de 10 a 27 minutos.
    origem = todas[0]["inicio"] if todas else 0.0
    limite = origem + ate_s
    palavras = [p for p in todas if p["inicio"] <= limite]
    so_texto = [p["palavra"] for p in palavras]
    achados: list[MencaoAudio] = []
    i = 0
    while i < len(palavras):
        melhor: tuple[float, int, str] | None = None   # (score, n, id)
        for n in range(1, max_n + 1):
            if i + n > len(palavras):
                break
            trecho = " ".join(p["palavra"] for p in palavras[i:i + n])
            r = cad.resolver_mencao(trecho, data)
            # `>=` e não `>`: no empate vence o n-grama maior. Sem isso
            # "a vereadora Fulana" (que resolve por uma palavra só) ganha de
            # "a vereadora <nome>" e o sobrenome vira uma segunda menção.
            if r and (melhor is None or r[2] >= melhor[0]):
                melhor = (r[2], n, r[0])
        if melhor and marca_pendurada(
                lambda t: cad.resolver_mencao(t, data), so_texto,
                i, melhor[1], melhor[2]):
            # "<nome>" casa dentro de "<nome> Filho" e
            # credita o pai. O veto do sufixo de geração está em `resolver_mencao`, e o
            # recorte passa por fora dele: quem varre sequência tem de olhar
            # adiante. Avança uma palavra, não `n`: o que vem depois ainda
            # pode ser nome de outra pessoa.
            i += 1
            continue
        if melhor:
            score, n, pid = melhor
            achados.append(MencaoAudio(
                inicio_s=palavras[i]["inicio"],
                fim_s=palavras[i + n - 1]["fim"],
                entidade_id=pid,
                trecho=" ".join(p["palavra"] for p in palavras[i:i + n]),
                score=score,
            ))
            i += n                      # não reaproveita palavra já consumida
        else:
            i += 1

    # A mesma pessoa nomeada duas vezes em sequência imediata é uma citação
    # só que o recorte partiu ao meio. Duplicá-la desalinha a sequência.
    fundidas: list[MencaoAudio] = []
    for m in achados:
        anterior = fundidas[-1] if fundidas else None
        if (anterior and anterior.entidade_id == m.entidade_id
                and m.inicio_s - anterior.fim_s <= JANELA_FUSAO_S):
            anterior.fim_s = m.fim_s
            anterior.trecho = f"{anterior.trecho} {m.trecho}"
            anterior.score = max(anterior.score, m.score)
            continue
        fundidas.append(m)
    return fundidas


# ---------------------------------------------------------------------------
# Alinhamento Needleman-Wunsch sobre entidades
# ---------------------------------------------------------------------------

def alinhar(
    referencia: Sequence[str], hipotese: Sequence[str]
) -> list[tuple[int | None, int | None]]:
    """Alinhamento global com lacunas dos dois lados.

    Sobre entidades, não sobre palavras: o sinal é a ordem em que os nomes
    aparecem. Lacuna na hipótese = o nome não foi achado (erro do ASR ou
    compressão do leitor: quem decide é `classificar`). Lacuna na
    referência = o ASR achou nome que a ata não tem.
    """
    n, m = len(referencia), len(hipotese)
    pont = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        pont[i][0] = pont[i - 1][0] + NW_LACUNA
    for j in range(1, m + 1):
        pont[0][j] = pont[0][j - 1] + NW_LACUNA
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            diag = pont[i - 1][j - 1] + (
                NW_ACERTO if referencia[i - 1] == hipotese[j - 1] else NW_ERRO)
            pont[i][j] = max(diag, pont[i - 1][j] + NW_LACUNA,
                             pont[i][j - 1] + NW_LACUNA)

    i, j = n, m
    caminho: list[tuple[int | None, int | None]] = []
    while i > 0 or j > 0:
        if i > 0 and j > 0:
            diag = pont[i - 1][j - 1] + (
                NW_ACERTO if referencia[i - 1] == hipotese[j - 1] else NW_ERRO)
            if pont[i][j] == diag:
                caminho.append((i - 1, j - 1))
                i, j = i - 1, j - 1
                continue
        if i > 0 and pont[i][j] == pont[i - 1][j] + NW_LACUNA:
            caminho.append((i - 1, None))
            i -= 1
            continue
        caminho.append((None, j - 1))
        j -= 1
    caminho.reverse()
    return caminho


# ---------------------------------------------------------------------------
# Classificação: acertou / errou / nao_lido
# ---------------------------------------------------------------------------

@dataclass
class Criterio:
    """Limiares de 'o trecho foi lido?'. Explícitos porque são falíveis.

    A primeira versão perguntava "houve fala no intervalo?" e classificou
    100% dos vãos como erro do ASR: em leitura corrida sempre há fala, então
    a pergunta não separava nada. O sinal certo é de proporção: entre duas
    âncoras, a ata tem N caracteres de texto; se o leitor os leu, o áudio
    dali contém fala de tamanho compatível. Se contém muito menos, ele pulou.
    """

    # Fração mínima do texto da ata que precisa ter sido efetivamente falada
    # no intervalo para a ausência do nome contar como erro do ASR.
    fracao_texto_falado: float = 0.6
    # Piso absoluto: vão praticamente mudo é compressão, não erro.
    min_palavras: float = 3.0
    min_fala_s: float = 1.2


@dataclass
class Caso:
    entidade_id: str
    forma: str
    tipo: str
    estado: str                      # acertou | errou | nao_lido
    inicio_s: float | None = None    # quando acertou
    trecho_asr: str = ""
    intervalo: tuple[float, float] | None = None
    palavras_no_intervalo: float = 0.0
    fala_no_intervalo_s: float = 0.0
    # diagnóstico da decisão, para a calibração poder ser conferida
    chars_ata: int = 0
    chars_falados: int = 0
    proporcao: float | None = None

    @property
    def no_denominador(self) -> bool:
        """Só acertou e errou. `nao_lido` não é desempenho do ASR."""
        return self.estado in ("acertou", "errou")


def _fala_no_intervalo(palavras: Sequence[dict[str, Any]],
                       t1: float, t2: float) -> tuple[int, float, int]:
    n = 0
    dur = 0.0
    chars = 0
    for p in palavras:
        if p["fim"] <= t1 or p["inicio"] >= t2:
            continue
        n += 1
        dur += min(p["fim"], t2) - max(p["inicio"], t1)
        chars += len(p["palavra"])
    return n, dur, chars


def classificar(
    ata: Sequence[MencaoAta],
    audio: Sequence[MencaoAudio],
    palavras: Sequence[dict[str, Any]],
    criterio: Criterio | None = None,
) -> list[Caso]:
    """O miolo metodológico: separar erro do ASR de compressão do leitor.

    Sem essa separação, ou se conta compressão como erro (infla o erro), ou se
    remove do denominador tudo que o ASR não achou (circular: remove
    exatamente os erros). A heurística é a única forma de decidir sem ouvir, e
    ela é falível: por isso `pesquisa/experimentos/vies-no-decodificador/README.md` existe e por isso
    todo número sai provisório até ela voltar conferida.
    """
    criterio = criterio or Criterio()
    caminho = alinhar([m.entidade_id for m in ata], [m.entidade_id for m in audio])

    tempo_por_i: dict[int, float] = {}
    trecho_por_i: dict[int, str] = {}
    for i, j in caminho:
        if i is not None and j is not None and ata[i].entidade_id == audio[j].entidade_id:
            tempo_por_i[i] = audio[j].inicio_s
            trecho_por_i[i] = audio[j].trecho
    if not tempo_por_i:
        return []

    ancoras = sorted((i, tempo_por_i[i], ata[i].posicao) for i in tempo_por_i)
    casos: list[Caso] = []
    lacunas: list[int] = []

    def liberar() -> None:
        if not lacunas:
            return
        antes = [a for a in ancoras if a[0] < lacunas[0]]
        depois = [a for a in ancoras if a[0] > lacunas[-1]]
        k = len(lacunas)

        if antes and depois:
            _, t1, p1 = antes[-1]
            _, t2, p2 = depois[0]
            chars_ata = max(p2 - p1, 1)
        else:
            # vão na borda da leitura: sem os dois lados não há proporção a
            # medir, então decide só o piso absoluto.
            t1 = antes[-1][1] if antes else ancoras[0][1]
            t2 = depois[0][1] if depois else ancoras[-1][1]
            if t2 <= t1:
                t2 = t1 + 0.5
            chars_ata = 0

        n_pal, dur, chars_asr = _fala_no_intervalo(palavras, t1, t2)
        mudo = n_pal / k < criterio.min_palavras and dur / k < criterio.min_fala_s
        proporcao = (chars_asr / chars_ata) if chars_ata else None
        comprimiu = proporcao is not None and proporcao < criterio.fracao_texto_falado
        estado = "nao_lido" if (mudo or comprimiu) else "errou"

        for i in lacunas:
            casos.append(Caso(
                entidade_id=ata[i].entidade_id, forma=ata[i].forma,
                tipo=ata[i].tipo, estado=estado,
                intervalo=(round(t1, 2), round(t2, 2)),
                palavras_no_intervalo=round(n_pal / k, 2),
                fala_no_intervalo_s=round(dur / k, 2),
                chars_ata=chars_ata, chars_falados=chars_asr,
                proporcao=round(proporcao, 3) if proporcao is not None else None,
            ))
        lacunas.clear()

    for i, j in caminho:
        if i is None:
            continue                       # ASR achou nome que a ata não tem
        if i in tempo_por_i:
            liberar()
            casos.append(Caso(
                entidade_id=ata[i].entidade_id, forma=ata[i].forma,
                tipo=ata[i].tipo, estado="acertou",
                inicio_s=tempo_por_i[i], trecho_asr=trecho_por_i[i],
            ))
        else:
            lacunas.append(i)
    liberar()
    casos.sort(key=lambda c: (c.inicio_s if c.inicio_s is not None
                              else (c.intervalo[0] if c.intervalo else 0.0)))
    return casos


# ---------------------------------------------------------------------------
# Colheita de uma sessão
# ---------------------------------------------------------------------------

@dataclass
class Colheita:
    video_id: str
    numero_ata: int
    data_ata: str
    vies: str
    localizada: bool
    ancoras: int
    nomes_na_ata: int
    casos: list[Caso] = field(default_factory=list)
    motivo: str = ""

    @property
    def denominador(self) -> int:
        return sum(c.no_denominador for c in self.casos)

    @property
    def acertos(self) -> int:
        return sum(c.estado == "acertou" for c in self.casos)

    @property
    def nao_lidos(self) -> int:
        return sum(c.estado == "nao_lido" for c in self.casos)


def colher(
    cidade: str,
    par: Pareamento,
    transcricao: dict[str, Any],
    vies: str,
    criterio: Criterio | None = None,
) -> Colheita:
    cad = Cadastro.carregar(Path("dados/cidades") / f"{cidade}.yaml")
    arm = Armazem(cidade)
    texto = texto_do_pdf(arm.raiz / par.arquivo)
    ata = nomes_da_ata(cad, texto, par.data_ata)
    audio = nomes_no_audio(cad, transcricao, data=par.data_video)
    palavras = palavras_de(transcricao)

    casos = classificar(ata, audio, palavras, criterio)
    ancoras = sum(c.estado == "acertou" for c in casos)
    localizada = ancoras >= MIN_ANCORAS and (
        not ata or ancoras / len(ata) >= MIN_FRACAO_ANCORAS)
    return Colheita(
        video_id=par.lida_em or "", numero_ata=par.numero, data_ata=par.data_ata,
        vies=vies, localizada=localizada, ancoras=ancoras,
        nomes_na_ata=len(ata), casos=casos if localizada else [],
        motivo="" if localizada else
               f"leitura não localizada ({ancoras} âncoras de {len(ata)} nomes)",
    )


def _main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("parear", help="casa ata com o vídeo onde ela é lida")
    p.add_argument("cidade")

    p = sub.add_parser("baixar-atas", help="baixa e valida as atas de um ano")
    p.add_argument("--limite", type=int, default=None,
                   help="teto de atas NOVAS nesta execução (modo corrente)")
    p.add_argument("cidade")
    p.add_argument("ano", type=int)
    p.add_argument("--pausa", type=float, default=None)

    p = sub.add_parser("colher", help="colhe o gabarito de uma sessão")
    p.add_argument("cidade")
    p.add_argument("transcricao")
    p.add_argument("--vies", default="?")

    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    if args.cmd == "baixar-atas":
        c = baixar_atas(args.cidade, args.ano, args.pausa, args.limite)
        print(f"já tinha {c['ja_tinha']} | baixadas {c['baixadas']} | "
              f"falhas {c['falhas']} | restantes {c['restantes']}")
        if c["restantes"]:
            print(f"{c['restantes']} atas ficaram para a próxima volta — "
                  "teto de modo corrente, não fim da fila")
        if c["falhas"]:
            print("falhas costumam ser limite de taxa do site; "
                  "rode de novo com --pausa maior")
    elif args.cmd == "parear":
        pares = parear(args.cidade)
        firmes = [p for p in pares if p.lida_em and not p.suspeito]
        print(f"{len(pares)} atas | {len(firmes)} pareadas com intervalo normal | "
              f"{len(pares) - len(firmes)} suspeitas → {caminho_pareamento(args.cidade)}")
        for p in pares:
            marca = "  " if not p.suspeito else "?!"
            print(f"{marca} {p.numero:>3}ª {p.data_ata} → {p.lida_em or '—':<12} "
                  f"{p.data_video or '':<12} {p.dias_ate_leitura}d")

    elif args.cmd == "colher":
        t = json.loads(Path(args.transcricao).read_text(encoding="utf-8"))
        pares = {p.lida_em: p for p in carregar_pareamento(args.cidade)}
        par = pares.get(t["video_id"])
        if not par:
            print(f"ERRO: {t['video_id']} não está pareado com nenhuma ata",
                  file=sys.stderr)
            return 1
        c = colher(args.cidade, par, t, args.vies)
        print(json.dumps({
            "video_id": c.video_id, "ata": c.numero_ata,
            "localizada": c.localizada, "motivo": c.motivo,
            "nomes_na_ata": c.nomes_na_ata, "ancoras": c.ancoras,
            "denominador": c.denominador, "acertos": c.acertos,
            "nao_lidos": c.nao_lidos,
            "recall": round(c.acertos / c.denominador, 4) if c.denominador else None,
        }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
