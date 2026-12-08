"""Mede a transcrição em três números separados e lista os erros.

O WER global importa pouco. O que decide é:

  (2) a sigla local sobreviveu? Erro aqui não se recupera: "Comurg" virando
      "com urgência" é português legítimo, e nenhum casamento aproximado
      desfaz o que não está errado, só diferente.
  (3) o nome próprio resolve para o id certo, e quantas vezes resolveu para o
      id errado, em número absoluto. O alvo é zero.

A comparação entre duas configurações (com e sem `initial_prompt`) roda sem
referência humana: compara as duas hipóteses entre si.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from legis.armazenamento import Armazem
from legis.cadastro import Cadastro, marca_pendurada, normalizar

log = logging.getLogger(__name__)

# Janela de alinhamento entre referência e hipótese. A referência tem
# timestamp por linha; o Whisper corta por pausa. Não coincidem.
TOLERANCIA_S = 8.0

_LINHA = re.compile(
    r"^\[(?P<h>\d{1,2}):(?P<m>\d{2})(?::(?P<s>\d{2}))?\]\s*"
    r"(?:(?P<falante>[^:\[\]]{1,60}?):\s*)?(?P<texto>.*)$"
)


# ---------------------------------------------------------------------------
# Normalização para WER
# ---------------------------------------------------------------------------

def _por_extenso(n: str) -> str:
    try:
        from num2words import num2words
        return num2words(int(n), lang="pt_BR")
    except Exception:
        return n


def normalizar_wer(texto: str) -> str:
    """Minúsculas, sem pontuação, sem acento, números por extenso.

    Acento fora de propósito: "Goiania" por "Goiânia" não muda o que o leitor
    entende, e contá-lo como erro infla o WER sem informar nada. Já a decisão
    sobre número por extenso é o contrário: "12" e "doze" precisam contar
    como acerto, senão o WER mede formatação, não escuta.
    """
    t = unicodedata.normalize("NFKD", texto.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"\b\d+\b", lambda m: _por_extenso(m.group()), t)
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


# ---------------------------------------------------------------------------
# Referência humana
# ---------------------------------------------------------------------------

@dataclass
class LinhaReferencia:
    inicio_s: float
    falante: str | None
    texto: str


def carregar_referencia(caminho: Path) -> list[LinhaReferencia]:
    """Lê `[MM:SS] Falante: texto`, uma linha por fala.

    Fala é o que foi dito, não o que deveria ter sido: gaguejo, repetição e
    interrupção entram como ouvidos.
    """
    linhas: list[LinhaReferencia] = []
    for n, bruta in enumerate(caminho.read_text(encoding="utf-8").splitlines(), 1):
        bruta = bruta.strip()
        if not bruta or bruta.startswith("#"):
            continue
        m = _LINHA.match(bruta)
        if not m:
            raise ValueError(f"{caminho}:{n}: esperado '[MM:SS] texto', recebi {bruta[:60]!r}")
        if m.group("s"):
            t = int(m.group("h")) * 3600 + int(m.group("m")) * 60 + int(m.group("s"))
        else:
            t = int(m.group("h")) * 60 + int(m.group("m"))
        texto = m.group("texto").strip()
        if texto:
            linhas.append(LinhaReferencia(float(t), m.group("falante"), texto))
    if not linhas:
        raise ValueError(f"{caminho}: nenhuma linha de fala")
    return linhas


_INAUDIVEL = re.compile(r"\(\(\s*\?\s*\)\)")
_SOBREPOSTA = re.compile(r"^\s*\(\(\s*=\s*\)\)")
_DUVIDA = re.compile(r"\(\(\s*([^()?=][^()]*?)\s*\)\)")


def contar_marcas(linhas: Sequence[LinhaReferencia]) -> dict[str, int]:
    """Marcas do protocolo da referência (pesquisa/referencias.md), contadas à parte.

    As marcas não mudam o WER: `normalizar_wer` apaga `((?))` e `((=))` (só pontuação) e mantém a palavra
    de `((palavra))`. As palavras do sistema num trecho `((?))` contam como inserção, então o WER sai
    pessimista onde houver trecho inaudível; por isso o número de trechos sai junto.
    """
    return {
        "linhas": len(linhas),
        "trechos_inaudiveis": sum(len(_INAUDIVEL.findall(l.texto)) for l in linhas),
        "linhas_sobrepostas": sum(1 for l in linhas if _SOBREPOSTA.match(l.texto)),
        "palavras_em_duvida": sum(len(m.split()) for l in linhas for m in _DUVIDA.findall(l.texto)),
        "falante_desconhecido": sum(1 for l in linhas if (l.falante or "").strip() == "?"),
    }


def texto_da_hipotese(segmentos: Sequence[dict[str, Any]],
                      inicio: float, fim: float) -> str:
    """Texto da hipótese na janela [inicio, fim], por timestamp de palavra.

    Usa `palavras`, não fronteira de segmento: o Whisper corta por pausa e a
    fronteira de segmento não tem relação com a fronteira de fala.
    """
    saida: list[str] = []
    for seg in segmentos:
        if seg["fim"] < inicio or seg["inicio"] > fim:
            continue
        if seg.get("palavras"):
            saida += [p["palavra"] for p in seg["palavras"]
                      if inicio <= p["inicio"] <= fim]
        else:
            saida.append(seg["texto"])
    return " ".join(saida)


def janelas_da_referencia(
    linhas: Sequence[LinhaReferencia], tolerancia: float = TOLERANCIA_S
) -> list[tuple[LinhaReferencia, float, float]]:
    janelas = []
    for i, linha in enumerate(linhas):
        fim = linhas[i + 1].inicio_s if i + 1 < len(linhas) else linha.inicio_s + 60
        janelas.append((linha, linha.inicio_s - tolerancia, fim + tolerancia))
    return janelas


# ---------------------------------------------------------------------------
# (1) WER global
# ---------------------------------------------------------------------------

def wer_global(linhas: Sequence[LinhaReferencia],
               segmentos: Sequence[dict[str, Any]]) -> dict[str, float]:
    import jiwer

    ref = normalizar_wer(" ".join(l.texto for l in linhas))
    inicio = min(l.inicio_s for l in linhas) - TOLERANCIA_S
    fim = max(l.inicio_s for l in linhas) + 120
    hip = normalizar_wer(texto_da_hipotese(segmentos, inicio, fim))
    saida = jiwer.process_words(ref, hip)
    return {
        "wer": round(saida.wer, 4),
        "substituicoes": saida.substitutions,
        "insercoes": saida.insertions,
        "remocoes": saida.deletions,
        "palavras_referencia": len(ref.split()),
        "palavras_hipotese": len(hip.split()),
    }


# ---------------------------------------------------------------------------
# (2) Recall de entidade: siglas e termos locais
# ---------------------------------------------------------------------------

@dataclass
class OcorrenciaTermo:
    termo: str
    critico: bool
    colide_com: str | None
    momento_s: float
    acertou: bool
    escreveu: str = ""


def _contem(agulha_norm: str, palheiro_norm: str) -> bool:
    return f" {agulha_norm} " in f" {palheiro_norm} "


def recall_entidades(
    cad: Cadastro,
    linhas: Sequence[LinhaReferencia],
    segmentos: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """Para cada ocorrência de termo do cadastro na referência, ele aparece
    na hipótese alinhada por tempo?

    A lista de erros, com o que o ASR escreveu no lugar, vale mais que a
    porcentagem: é ela que diz se o próximo passo é hotwords, casamento
    fonético ou fine-tune.
    """
    termos = [(t.termo, normalizar(t.termo), t.critico, t.colide_com)
              for t in cad.config.vocabulario_extra]
    ocorrencias: list[OcorrenciaTermo] = []

    for linha, ini, fim in janelas_da_referencia(linhas):
        ref_norm = normalizar(linha.texto)
        janela = texto_da_hipotese(segmentos, ini, fim)
        janela_norm = normalizar(janela)
        for bruto, norm, critico, colide in termos:
            if not _contem(norm, ref_norm):
                continue
            acertou = _contem(norm, janela_norm)
            ocorrencias.append(OcorrenciaTermo(
                termo=bruto, critico=critico, colide_com=colide,
                momento_s=linha.inicio_s, acertou=acertou,
                escreveu="" if acertou else janela.strip()[:160],
            ))

    def taxa(itens: list[OcorrenciaTermo]) -> float | None:
        return round(sum(o.acertou for o in itens) / len(itens), 4) if itens else None

    criticas = [o for o in ocorrencias if o.critico]
    return {
        "ocorrencias": len(ocorrencias),
        "acertos": sum(o.acertou for o in ocorrencias),
        "recall": taxa(ocorrencias),
        "ocorrencias_criticas": len(criticas),
        "recall_criticos": taxa(criticas),
        "erros": [
            {"termo": o.termo, "critico": o.critico, "colide_com": o.colide_com,
             "momento_s": o.momento_s, "asr_escreveu": o.escreveu}
            for o in ocorrencias if not o.acertou
        ],
    }


# ---------------------------------------------------------------------------
# (3) Recall de nome próprio, em dois estágios
# ---------------------------------------------------------------------------

@dataclass
class OcorrenciaNome:
    vereador_id: str
    forma: str
    momento_s: float
    bruto_ok: bool
    resolvido_id: str | None
    resolvido_score: float | None

    @property
    def resolvido_ok(self) -> bool:
        return self.resolvido_id == self.vereador_id

    @property
    def falso_positivo(self) -> bool:
        return self.resolvido_id is not None and self.resolvido_id != self.vereador_id


def _ocorrencias_de_nome(cad: Cadastro, texto: str) -> list[tuple[str, str]]:
    """Formas de nome presentes num texto da referência (que é correta).

    Casamento exato, não aproximado: aqui não se está adivinhando, está se
    contando o que a pessoa realmente disse. Vence a forma mais longa, pra
    "<nome> <sobrenome>" não contar também como "Fulano".
    """
    alvo = f" {normalizar(texto)} "
    achados: list[tuple[str, str, int]] = []
    for ver in cad:
        for forma in ver.nomes:
            n = normalizar(forma)
            if n and f" {n} " in alvo:
                achados.append((ver.id, forma, len(n)))
    achados.sort(key=lambda a: -a[2])
    vistos: set[str] = set()
    saida = []
    for vid, forma, _ in achados:
        if vid in vistos:
            continue
        vistos.add(vid)
        saida.append((vid, forma))
    return saida


def _resolucoes_da_janela(cad: Cadastro, janela: str,
                          max_n: int = 4) -> dict[str, float]:
    """Todos os ids que a janela da hipótese produz, com o melhor score de cada.

    Devolve um conjunto, não um vencedor. A versão anterior devolvia só o
    melhor n-grama da janela, e isso quebrava exatamente onde a ata é mais
    útil: a chamada de presença põe dez nomes numa linha, os dez esperados
    eram comparados contra um único id, e nove viravam falso positivo em
    cascata. Em Itaperuna isso produziu 15 falsos positivos onde não havia
    nenhum: número que, pelo critério do projeto, manda parar tudo.

    Varre n-gramas porque é isso que a atribuição fará: ela não sabe onde o nome
    começa, só tem o texto.
    """
    palavras = janela.split()
    achados: dict[str, float] = {}
    for n in range(1, max_n + 1):
        for i in range(len(palavras) - n + 1):
            r = cad.resolver_nome(" ".join(palavras[i:i + n]))
            if not r:
                continue
            # Marca de parentesco pendurada: "<nome>" casa dentro
            # de "<nome> Filho" e credita o pai. O veto do sufixo de geração
            # mora em `resolver_nome`, e o recorte passa por fora dele: quem
            # varre n-grama tem de olhar adiante.
            if marca_pendurada(cad.resolver_nome, palavras, i, n, r[0]):
                continue
            if r[1] > achados.get(r[0], 0.0):
                achados[r[0]] = r[1]
    return achados


def recall_nomes(
    cad: Cadastro,
    linhas: Sequence[LinhaReferencia],
    segmentos: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    ocorrencias: list[OcorrenciaNome] = []
    for linha, ini, fim in janelas_da_referencia(linhas):
        pares = _ocorrencias_de_nome(cad, linha.texto)
        if not pares:
            continue
        janela = texto_da_hipotese(segmentos, ini, fim)
        janela_norm = normalizar(janela)
        achados = _resolucoes_da_janela(cad, janela)
        esperados = {vid for vid, _ in pares}
        for vid, forma in pares:
            # A pergunta é "algum n-grama da janela resolve para este nome?",
            # não "qual o melhor n-grama da janela?".
            ocorrencias.append(OcorrenciaNome(
                vereador_id=vid, forma=forma, momento_s=linha.inicio_s,
                bruto_ok=_contem(normalizar(forma), janela_norm),
                resolvido_id=vid if vid in achados else None,
                resolvido_score=achados.get(vid),
            ))
        # Falso positivo é id resolvido que não foi dito nesta janela, e só
        # ele. Nome esperado que não resolveu é perda de cobertura (tipo 3),
        # que se recupera reprocessando; os dois não podem ser somados.
        for vid, score in achados.items():
            if vid in esperados:
                continue
            ocorrencias.append(OcorrenciaNome(
                vereador_id="(nao dito)", forma="—", momento_s=linha.inicio_s,
                bruto_ok=False, resolvido_id=vid, resolvido_score=score,
            ))

    reais = [o for o in ocorrencias if o.vereador_id != "(nao dito)"]
    n = len(reais)
    falsos = [o for o in ocorrencias if o.vereador_id == "(nao dito)"]
    return {
        "ocorrencias": n,
        "recall_bruto": round(sum(o.bruto_ok for o in reais) / n, 4) if n else None,
        "recall_resolvido": round(sum(o.resolvido_ok for o in reais) / n, 4) if n else None,
        # número absoluto, de propósito: uma atribuição errada publicada é um
        # problema jurídico, não um ponto percentual.
        "falsos_positivos": len(falsos),
        "detalhe": [
            {"vereador_id": o.vereador_id, "forma": o.forma,
             "momento_s": o.momento_s, "bruto_ok": o.bruto_ok,
             "resolvido_id": o.resolvido_id, "score": o.resolvido_score}
            for o in ocorrencias
        ],
    }


# ---------------------------------------------------------------------------
# A/B do initial_prompt, não precisa de referência humana
# ---------------------------------------------------------------------------

def comparar_ab(cad: Cadastro, com: dict[str, Any],
                sem: dict[str, Any]) -> dict[str, Any]:
    """Compara duas hipóteses da mesma fatia de áudio, com e sem prompt.

    Sem referência humana isto mede evidência de efeito, e não recall. Se o
    prompt não move estes números, ele não está fazendo nada, e a conclusão
    não depende de ninguém transcrever à mão.
    """
    def texto(t: dict[str, Any]) -> str:
        return normalizar(" ".join(s["texto"] for s in t["segmentos"]))

    tc, ts = texto(com), texto(sem)

    def conta(agulha: str, palheiro: str) -> int:
        n = normalizar(agulha)
        return len(re.findall(rf"(?<!\w){re.escape(n)}(?!\w)", palheiro)) if n else 0

    linhas = []
    for t in cad.config.vocabulario_extra:
        c, s = conta(t.termo, tc), conta(t.termo, ts)
        col_c = conta(t.colide_com, tc) if t.colide_com else None
        col_s = conta(t.colide_com, ts) if t.colide_com else None
        if c or s or col_c or col_s:
            linhas.append({
                "termo": t.termo, "critico": t.critico,
                "com_prompt": c, "sem_prompt": s, "delta": c - s,
                "colide_com": t.colide_com,
                "colisao_com_prompt": col_c, "colisao_sem_prompt": col_s,
            })

    nomes = []
    for ver in cad:
        c = max(conta(f, tc) for f in ver.nomes)
        s = max(conta(f, ts) for f in ver.nomes)
        if c or s:
            nomes.append({"vereador_id": ver.id,
                          "nome": ver.nome_parlamentar,
                          "no_prompt": ver.nome_parlamentar in (
                              com["execucao"].get("initial_prompt") or ""),
                          "com_prompt": c, "sem_prompt": s, "delta": c - s})

    return {
        "palavras_com_prompt": len(tc.split()),
        "palavras_sem_prompt": len(ts.split()),
        "termos": sorted(linhas, key=lambda l: (-l["critico"], -abs(l["delta"]))),
        "nomes": sorted(nomes, key=lambda l: -abs(l["delta"])),
        "delta_termos_criticos": sum(l["delta"] for l in linhas if l["critico"]),
        "delta_nomes": sum(l["delta"] for l in nomes),
    }


# ---------------------------------------------------------------------------
# Fila de conferência de sigla: não é medição
# ---------------------------------------------------------------------------

def fila_siglas(cidade: str, modelo: str = "large-v3") -> dict[str, Any]:
    """Onde os vizinhos fonéticos das siglas locais aparecem, com link ?t=.

    Isto não mede recall de sigla, e não pode ser lido como se medisse. Não
    existe gabarito automático de sigla: a ata escreve o órgão porque é
    protocolo de tramitação, e o leitor não o pronuncia. Sigla falada vive em
    reclamação e em tribuna, "a Comurg não passou no meu setor", que é a
    mesma janela de debate da referência humana, e depende dela.

    O que isto é: uma fila para quando houver ouvido disponível, e uma
    resposta a "em que tipo de sessão vale gastar os 10 minutos seguintes".
    """
    cad = Cadastro.carregar(Path("dados/cidades") / f"{cidade}.yaml")
    arm = Armazem(cidade)
    titulos: dict[str, str] = {}
    for sid in arm.listar_sessoes():
        try:
            titulos[sid] = arm.carregar_sessao(sid).get("titulo") or ""
        except Exception:
            pass

    def genero(titulo: str) -> str:
        t = normalizar(titulo)
        for marca, rotulo in (("plenaria", "plenária"), ("especial", "especial"),
                              ("solene", "solene"), ("audiencia", "audiência"),
                              ("comissao", "comissão"), ("cei", "CEI")):
            if marca in t:
                return rotulo
        return "outro"

    achados: list[dict[str, Any]] = []
    por_termo: dict[str, dict[str, int]] = {}
    por_genero: dict[str, dict[str, int]] = {}

    for caminho in sorted(arm.dir_transcricoes.glob(f"*_{modelo}_*.json")):
        t = json.loads(caminho.read_text(encoding="utf-8"))
        vid = t["video_id"]
        g = genero(titulos.get(vid, ""))
        alvo = por_genero.setdefault(g, {"sessoes": 0, "termo": 0, "vizinho": 0})
        alvo["sessoes"] += 1
        for seg in t["segmentos"]:
            texto = normalizar(seg["texto"])
            for termo in cad.config.vocabulario_extra:
                for rotulo, agulha in (("termo", termo.termo),
                                       ("vizinho", termo.colide_com)):
                    if not agulha:
                        continue
                    n = len(re.findall(
                        rf"(?<!\w){re.escape(normalizar(agulha))}(?!\w)", texto))
                    if not n:
                        continue
                    d = por_termo.setdefault(
                        termo.termo, {"termo": 0, "vizinho": 0})
                    d[rotulo] += n
                    alvo[rotulo] += n
                    if rotulo == "vizinho":
                        achados.append({
                            "sessao": vid, "genero": g, "arquivo": caminho.name,
                            "termo": termo.termo, "escreveu": termo.colide_com,
                            "segundo": int(seg["inicio"]),
                            "texto": seg["texto"][:160],
                            "link": f"https://www.youtube.com/watch?v={vid}"
                                    f"&t={max(0, int(seg['inicio']) - 4)}s",
                        })
    return {
        "aviso": "fila de conferência, não medição de recall: a lista saiu da própria referência",
        "por_termo": por_termo,
        "por_genero_de_sessao": por_genero,
        "ocorrencias_de_vizinho": achados,
    }


# ---------------------------------------------------------------------------
# Modelo de referência para preencher à mão
# ---------------------------------------------------------------------------

def preparar_referencia(
    cidade: str, transcricao: Path, inicio_s: float, duracao_s: float,
    com_rascunho: bool = False,
) -> Path:
    """Gera o esqueleto da referência humana, com os timestamps já postos.

    Por padrão vem vazio. O rascunho do ASR economizaria tempo, mas quem
    corrige um rascunho ancora nele: erros plausíveis passam batidos e o WER
    sai otimista. Se o tempo apertar, `--com-rascunho` existe, e a medição
    tem de dizer que foi usado.
    """
    t = json.loads(transcricao.read_text(encoding="utf-8"))
    arm = Armazem(cidade)
    arm.preparar()
    destino = arm.dir_referencia / f"{t['video_id']}_{int(inicio_s)}.txt"
    if destino.exists():
        raise FileExistsError(f"{destino} já existe — não vou sobrescrever")

    fim_s = inicio_s + duracao_s
    linhas = [
        f"# sessao: {t['video_id']}",
        f"# trecho: {int(inicio_s)}s a {int(fim_s)}s",
        f"# rascunho_do_asr: {'sim' if com_rascunho else 'nao'}",
        "#",
        "# Uma linha por fala, formato: [MM:SS] Nome do vereador: o que foi dito",
        "#",
        "# Transcrever o que FOI dito, não o que deveria: gaguejo, repetição e",
        "# interrupção entram como ouvidos.",
        "#",
        "# Os timestamps abaixo vêm das pausas que o ASR detectou e são só um",
        "# andaime: junte, separe e corrija linhas à vontade. O que importa é que",
        "# o timestamp de cada linha bata com o áudio dentro de uns segundos —",
        "# é por ele que a medição alinha referência e hipótese.",
        "#",
        "# O nome do falante é opcional para o WER, mas é ele que permite",
        "# conferir a atribuição. Preencher compensa.",
        "",
    ]
    for seg in t["segmentos"]:
        if not (inicio_s <= seg["inicio"] < fim_s):
            continue
        mm, ss = divmod(int(seg["inicio"]), 60)
        texto = seg["texto"] if com_rascunho else ""
        linhas.append(f"[{mm:02d}:{ss:02d}] : {texto}")
    destino.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return destino


# ---------------------------------------------------------------------------
# Relatório
# ---------------------------------------------------------------------------

def medir(cidade: str, transcricao: Path, referencia: Path) -> dict[str, Any]:
    cad = Cadastro.carregar(Path("dados/cidades") / f"{cidade}.yaml")
    t = json.loads(transcricao.read_text(encoding="utf-8"))
    linhas = carregar_referencia(referencia)
    return {
        "transcricao": str(transcricao),
        "referencia": str(referencia),
        "execucao": t["execucao"],
        "marcas_da_referencia": contar_marcas(linhas),
        "wer_global": wer_global(linhas, t["segmentos"]),
        "entidades": recall_entidades(cad, linhas, t["segmentos"]),
        "nomes": recall_nomes(cad, linhas, t["segmentos"]),
    }


def _main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("preparar", help="gera o esqueleto da referência humana")
    p.add_argument("cidade")
    p.add_argument("transcricao")
    p.add_argument("--inicio", type=float, required=True)
    p.add_argument("--duracao", type=float, default=600.0)
    p.add_argument("--com-rascunho", action="store_true")

    p = sub.add_parser("medir", help="WER, recall de sigla e de nome")
    p.add_argument("cidade")
    p.add_argument("transcricao")
    p.add_argument("referencia")

    p = sub.add_parser("fila-siglas", help="fila de conferência de sigla (não é medição)")
    p.add_argument("cidade")

    p = sub.add_parser("ab", help="compara com e sem initial_prompt")
    p.add_argument("cidade")
    p.add_argument("com_prompt")
    p.add_argument("sem_prompt")

    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    if args.cmd == "preparar":
        d = preparar_referencia(args.cidade, Path(args.transcricao),
                                args.inicio, args.duracao, args.com_rascunho)
        print(f"preencha à mão: {d}")
    elif args.cmd == "medir":
        r = medir(args.cidade, Path(args.transcricao), Path(args.referencia))
        print(json.dumps(r, ensure_ascii=False, indent=2))
    elif args.cmd == "fila-siglas":
        print(json.dumps(fila_siglas(args.cidade), ensure_ascii=False, indent=2))
    elif args.cmd == "ab":
        cad = Cadastro.carregar(Path("dados/cidades") / f"{args.cidade}.yaml")
        com = json.loads(Path(args.com_prompt).read_text(encoding="utf-8"))
        sem = json.loads(Path(args.sem_prompt).read_text(encoding="utf-8"))
        print(json.dumps(comparar_ab(cad, com, sem), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
