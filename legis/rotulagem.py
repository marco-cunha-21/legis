"""Lê e valida a referência de falante, rotulada sem transcrição.

O problema que este formato resolve está medido: a R2 de Itaperuna tem 13
turnos, e sobre 13 turnos o intervalo de Wilson da precisão de atribuição é
[0,12, 0,65]. Ela detecta a presidência sair de 0/733 e não distingue 0,80
de 0,75, então não consegue provar um ganho fino da atribuição por voz.

Transcrever à mão é caro, mas a atribuição por voz não precisa de texto:
precisa saber quem fala e quando troca. Isso se lê da
plaquinha do vídeo, sem digitar uma palavra do que foi dito, e é ordens de
grandeza mais barato.

O formato, inteiro:

    [MM:SS] Nome na plaquinha     troca de turno
    [MM:SS] ?                     alguém fala e não dá para saber quem
    [MM:SS] -                     ninguém fala (intervalo, corte, mudo)
    [MM:SS] Nome +                entrou por cima de quem falava (aparte)
    [FIM MM:SS]                   fim da última fala

Cinco construções, e a escolha de parar em cinco é deliberada: quem rotula uma
hora de vídeo erra em formato complicado, e erro de formato no gabarito é pior
que ausência de gabarito.

Três decisões que o formato carrega, e o porquê de cada uma:

1. O rótulo é o que está escrito na plaquinha, não o id do cadastro. Se
   quem rotula já resolver "<nome>" para `fulano-exemplo`, perdemos
   a capacidade de medir a resolução: o sistema seria avaliado contra um
   gabarito que já fez o trabalho dele. A R2 existente faz assim e está certa.

2. `?` é resposta legítima e obrigatória. Sem um jeito barato de dizer "não
   sei", quem rotula chuta, e chute vira verdade no padrão-ouro. O `?` é o que
   mantém o gabarito honesto, e ele também mede: trecho que o humano não
   identifica é trecho que o sistema não deveria ser cobrado por acertar.

3. `-` separa silêncio de fala não identificada. Sem ele, um intervalo de
   dez minutos fica atribuído a quem falou por último, e a medição credita ou
   pune o sistema por tempo em que ninguém falou.

O formato não é transcrição, não substitui a R2 e não serve para medir WER.
Ele mede atribuição e fronteira de turno, que é o que a atribuição por voz
muda.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from legis.cadastro import Cadastro

CONJUNTOS = ("dev", "teste", "reserva")

_LINHA = re.compile(
    r"^\[(?P<h>\d{1,2}):(?P<m>\d{2})(?::(?P<s>\d{2}))?\]\s*(?P<rotulo>.*?)\s*$"
)
_FIM = re.compile(r"^\[FIM\s+(?P<h>\d{1,2}):(?P<m>\d{2})(?::(?P<s>\d{2}))?\]\s*$")
_CABECALHO = re.compile(r"^#\s*(?P<chave>[a-z_]+)\s*:\s*(?P<valor>.*?)\s*$")


class ErroRotulagem(Exception):
    """Formato inválido. Gabarito malformado não entra em medição nenhuma."""


@dataclass(frozen=True)
class Turno:
    inicio_s: float
    rotulo: str | None      # o que está na plaquinha; None quando `?`
    silencio: bool = False  # `-`
    sobreposto: bool = False  # `+`
    linha: int = 0

    @property
    def identificado(self) -> bool:
        return self.rotulo is not None and not self.silencio


@dataclass
class Rotulagem:
    video_id: str
    cidade: str
    conjunto: str
    rotulado_por: str
    rotulado_em: str
    consultou_asr: bool
    turnos: list[Turno]
    fim_s: float | None

    @property
    def duracao_rotulada_s(self) -> float:
        if not self.turnos:
            return 0.0
        fim = self.fim_s if self.fim_s is not None else self.turnos[-1].inicio_s
        return fim - self.turnos[0].inicio_s

    def resumo(self, cad: Cadastro | None = None,
               data: str | None = None) -> dict[str, Any]:
        ident = [t for t in self.turnos if t.identificado]
        desconhecidos = [t for t in self.turnos if t.rotulo is None and not t.silencio]
        silencios = [t for t in self.turnos if t.silencio]
        r: dict[str, Any] = {
            "video_id": self.video_id,
            "conjunto": self.conjunto,
            "turnos": len(self.turnos),
            "identificados": len(ident),
            "nao_identificados": len(desconhecidos),
            "silencios": len(silencios),
            "sobreposicoes": sum(1 for t in self.turnos if t.sobreposto),
            "duracao_rotulada_s": round(self.duracao_rotulada_s, 1),
            "rotulos_distintos": len({t.rotulo for t in ident}),
        }
        if cad is not None and data is not None:
            nao_resolvem = sorted({
                t.rotulo for t in ident
                if t.rotulo and not cad.resolver_falante(t.rotulo, data)
            })
            r["rotulos_que_nao_resolvem"] = nao_resolvem
        return r


def _segundos(m: re.Match[str]) -> float:
    if m.group("s"):
        return int(m.group("h")) * 3600 + int(m.group("m")) * 60 + int(m.group("s"))
    return int(m.group("h")) * 60 + int(m.group("m"))


def carregar(caminho: Path) -> Rotulagem:
    """Lê e VALIDA. Erro de formato levanta, nunca vira turno silencioso."""
    cab: dict[str, str] = {}
    turnos: list[Turno] = []
    fim_s: float | None = None
    anterior = -1.0

    for n, bruta in enumerate(caminho.read_text(encoding="utf-8").splitlines(), 1):
        linha = bruta.strip()
        if not linha:
            continue
        if linha.startswith("#"):
            m = _CABECALHO.match(linha)
            if m:
                cab[m.group("chave")] = m.group("valor")
            continue

        mf = _FIM.match(linha)
        if mf:
            if fim_s is not None:
                raise ErroRotulagem(f"{caminho}:{n}: mais de um [FIM]")
            fim_s = _segundos(mf)
            continue

        m = _LINHA.match(linha)
        if not m:
            raise ErroRotulagem(
                f"{caminho}:{n}: esperado '[MM:SS] rótulo' ou '[FIM MM:SS]', "
                f"recebi {linha[:60]!r}"
            )
        t = _segundos(m)
        # Tempo que anda para trás quase sempre é dígito trocado, e passaria
        # despercebido produzindo janela de duração negativa lá na medição.
        if t < anterior:
            raise ErroRotulagem(
                f"{caminho}:{n}: tempo {linha[:12]} é ANTERIOR ao da linha de "
                f"cima ({int(anterior)//60:02d}:{int(anterior)%60:02d}). "
                "Rotulagem é em ordem cronológica."
            )
        anterior = t

        rotulo = m.group("rotulo")
        sobreposto = rotulo.endswith("+")
        if sobreposto:
            rotulo = rotulo[:-1].strip()

        if rotulo == "-":
            if sobreposto:
                raise ErroRotulagem(f"{caminho}:{n}: silêncio não pode ser sobreposto")
            turnos.append(Turno(t, None, silencio=True, linha=n))
        elif rotulo == "?":
            turnos.append(Turno(t, None, sobreposto=sobreposto, linha=n))
        elif not rotulo:
            raise ErroRotulagem(
                f"{caminho}:{n}: rótulo vazio. Use `?` para 'não sei quem é' e "
                "`-` para 'ninguém fala' — os dois são respostas legítimas, e "
                "deixar em branco não é."
            )
        else:
            turnos.append(Turno(t, rotulo, sobreposto=sobreposto, linha=n))

    faltando = [c for c in ("sessao", "cidade", "conjunto", "rotulado_por",
                            "rotulado_em", "consultou_asr") if c not in cab]
    if faltando:
        raise ErroRotulagem(
            f"{caminho}: cabeçalho incompleto, faltam {faltando}. "
            "Cada campo existe por um motivo; `conjunto` decide dev/teste e "
            "`consultou_asr` é a declaração de não-contaminação."
        )
    if cab["conjunto"] not in CONJUNTOS:
        raise ErroRotulagem(
            f"{caminho}: conjunto {cab['conjunto']!r} fora de {CONJUNTOS}"
        )
    consultou = cab["consultou_asr"].strip().lower()
    if consultou not in ("sim", "nao", "não"):
        raise ErroRotulagem(f"{caminho}: consultou_asr deve ser 'sim' ou 'nao'")
    if consultou == "sim":
        raise ErroRotulagem(
            f"{caminho}: `consultou_asr: sim`. Rotulagem feita olhando a saída "
            "do ASR não é padrão-ouro — é o sistema avaliado contra um gabarito "
            "que ele ajudou a escrever. "
            "O arquivo fica registrado, mas NÃO entra em medição."
        )
    if not turnos:
        raise ErroRotulagem(f"{caminho}: nenhum turno")
    if fim_s is not None and fim_s < turnos[-1].inicio_s:
        raise ErroRotulagem(f"{caminho}: [FIM] é anterior ao último turno")

    return Rotulagem(
        video_id=cab["sessao"], cidade=cab["cidade"], conjunto=cab["conjunto"],
        rotulado_por=cab["rotulado_por"], rotulado_em=cab["rotulado_em"],
        consultou_asr=False, turnos=turnos, fim_s=fim_s,
    )


def janelas(r: Rotulagem) -> list[tuple[float, float, str | None]]:
    """(inicio, fim, rótulo) por turno. Silêncio sai da lista.

    Silêncio não é janela de medição: não há falante a acertar nem a errar, e
    incluí-lo creditaria ou puniria o sistema por tempo em que ninguém falou.
    """
    saida: list[tuple[float, float, str | None]] = []
    for i, t in enumerate(r.turnos):
        fim = (r.turnos[i + 1].inicio_s if i + 1 < len(r.turnos)
               else (r.fim_s if r.fim_s is not None else t.inicio_s))
        if t.silencio:
            continue
        saida.append((t.inicio_s, fim, t.rotulo))
    return saida


def _main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("conferir", help="valida um arquivo de rotulagem")
    c.add_argument("arquivo", type=Path)
    c.add_argument("--cidade", help="confere se os rótulos resolvem no cadastro")
    c.add_argument("--data", help="data da sessão, AAAA-MM-DD")
    a = ap.parse_args(argv)

    try:
        r = carregar(a.arquivo)
    except ErroRotulagem as e:
        print(f"REPROVADO: {e}", file=sys.stderr)
        return 1

    cad = Cadastro.carregar(Path("dados/cidades") / f"{a.cidade}.yaml") if a.cidade else None
    res = r.resumo(cad, a.data)
    for k, v in res.items():
        print(f"  {k}: {v}")
    if res.get("rotulos_que_nao_resolvem"):
        print("\nAVISO: rótulos que o cadastro não resolve — é lacuna do "
              "cadastro ou grafia da plaquinha, e precisa de decisão humana. "
              "NÃO é erro do rotulador.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
