"""Roda a regressão sobre N sessões e compara configurações com teste pareado.

As mesmas ocorrências passam por todas as configurações de viés, então a
comparação é pareada e o teste certo é McNemar, não diferença de porcentagem.
Com n=27, 22/27 contra 18/27 não distingue 81,5% de 74%; é preciso escala.

Todo número daqui é provisório até `pesquisa/experimentos/vies-no-decodificador/README.md` voltar
conferido: a separação entre "o ASR errou" e "o leitor pulou" é heurística.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from legis.armazenamento import Armazem
from legis.gabarito import (
    Caso,
    Colheita,
    Criterio,
    carregar_pareamento,
    colher,
)

log = logging.getLogger(__name__)

VIESES = ("semprompt", "comprompt", "hotwords")


# ---------------------------------------------------------------------------
# Estatística
# ---------------------------------------------------------------------------

def mcnemar_exato(b: int, c: int) -> float:
    """p bilateral do teste de McNemar, versão exata (binomial).

    `b` = acertou em A e errou em B; `c` = o contrário. As concordâncias não
    entram: é exatamente isso que torna o teste pareado: ele só olha onde as
    duas configurações discordaram.

    Exato e não qui-quadrado porque b+c costuma ser pequeno, e a aproximação
    mente justamente aí.
    """
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    cauda = sum(math.comb(n, i) for i in range(k + 1)) * (0.5 ** n)
    return min(1.0, 2 * cauda)


def wilson(acertos: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """IC de Wilson: a incerteza de cada taxa, à parte do teste da comparação."""
    if total == 0:
        return (0.0, 0.0)
    p = acertos / total
    d = 1 + z * z / total
    centro = (p + z * z / (2 * total)) / d
    meio = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / d
    return (max(0.0, centro - meio), min(1.0, centro + meio))


# ---------------------------------------------------------------------------
# Denominador comum
# ---------------------------------------------------------------------------

@dataclass
class Ocorrencia:
    """Uma citação da ata, vista por todas as configurações."""

    sessao: str
    indice: int
    entidade_id: str
    forma: str
    estados: dict[str, str] = field(default_factory=dict)

    @property
    def alguem_achou(self) -> bool:
        return "acertou" in self.estados.values()

    @property
    def todos_erraram(self) -> bool:
        return bool(self.estados) and set(self.estados.values()) == {"errou"}

    @property
    def decidivel(self) -> bool:
        """Entra no denominador comum?

        Sim se alguma configuração achou o nome: isso é prova de que foi
        falado, e transforma o `nao_lido` das outras em erro delas. Sim também
        se todas classificaram como erro. Não quando ninguém achou e há
        discordância sobre ter sido lido: aí é indecidível sem ouvir, e é
        contado à parte em vez de ser empurrado para um dos lados.
        """
        return self.alguem_achou or self.todos_erraram

    def acertou(self, vies: str) -> bool:
        return self.estados.get(vies) == "acertou"


def cruzar(colheitas: dict[str, list[Colheita]]) -> list[Ocorrencia]:
    """Cruza as colheitas por (sessão, índice da citação na ata)."""
    por_chave: dict[tuple[str, int], Ocorrencia] = {}
    for vies, lista in colheitas.items():
        for col in lista:
            if not col.localizada:
                continue
            for i, caso in enumerate(col.casos):
                chave = (col.video_id, i)
                oc = por_chave.get(chave)
                if oc is None:
                    oc = Ocorrencia(sessao=col.video_id, indice=i,
                                    entidade_id=caso.entidade_id, forma=caso.forma)
                    por_chave[chave] = oc
                oc.estados[vies] = caso.estado
    return [por_chave[k] for k in sorted(por_chave)]


# ---------------------------------------------------------------------------
# Execução
# ---------------------------------------------------------------------------

_JANELA_NO_NOME = re.compile(r"_(?P<inicio>\d+)-(?P<dur>\d+)_")


def transcricao_de(cidade: str, video_id: str, vies: str,
                   modelo: str = "large-v3") -> Path | None:
    """Transcrição que pode conter a leitura da ata.

    A ordenação importa: a leitura fica no começo da sessão, e ordenar os
    nomes de arquivo alfabeticamente escolhe "3300-600" antes de "830-350":
    a janela do debate, onde não há ata nenhuma, e a colheita devolve zero
    âncoras sem dizer por quê. Preferir sessão inteira; depois, a janela que
    começa mais cedo.
    """
    d = Armazem(cidade).dir_transcricoes
    candidatos = list(d.glob(f"{video_id}_{modelo}_*{vies}.json"))
    if not candidatos:
        return None

    def ordem(caminho: Path) -> tuple[int, float]:
        m = _JANELA_NO_NOME.search(caminho.name)
        return (1, float(m["inicio"])) if m else (0, 0.0)

    return sorted(candidatos, key=ordem)[0]


def rodar(
    cidade: str,
    vieses: Sequence[str] = VIESES,
    limite_sessoes: int | None = None,
    criterio: Criterio | None = None,
) -> dict[str, Any]:
    pares = [p for p in carregar_pareamento(cidade) if p.lida_em]
    colheitas: dict[str, list[Colheita]] = {v: [] for v in vieses}
    usadas: list[str] = []
    puladas: list[dict[str, str]] = []

    for par in sorted(pares, key=lambda p: p.numero):
        if limite_sessoes and len(usadas) >= limite_sessoes:
            break
        caminhos = {v: transcricao_de(cidade, par.lida_em, v) for v in vieses}
        faltando = [v for v, c in caminhos.items() if c is None]
        if faltando:
            continue                      # sessão ainda não transcrita nesses vieses
        ok = True
        temporario: dict[str, Colheita] = {}
        for v, caminho in caminhos.items():
            t = json.loads(caminho.read_text(encoding="utf-8"))
            col = colher(cidade, par, t, v, criterio)
            temporario[v] = col
            if not col.localizada:
                ok = False
        if not ok:
            puladas.append({"video_id": par.lida_em, "ata": par.numero,
                            "motivo": next(c.motivo for c in temporario.values()
                                           if c.motivo)})
            continue
        for v, col in temporario.items():
            colheitas[v].append(col)
        usadas.append(par.lida_em)

    ocorrencias = cruzar(colheitas)
    decidiveis = [o for o in ocorrencias if o.decidivel]

    por_vies: dict[str, Any] = {}
    for v in vieses:
        acertos = sum(o.acertou(v) for o in decidiveis)
        lo, hi = wilson(acertos, len(decidiveis))
        por_vies[v] = {
            "acertos": acertos,
            "denominador": len(decidiveis),
            "recall": round(acertos / len(decidiveis), 4) if decidiveis else None,
            "ic95": [round(lo, 4), round(hi, 4)],
            "nao_lido": sum(o.estados.get(v) == "nao_lido" for o in ocorrencias),
        }

    # Recall por nome: é o insumo da promoção automática a `grafia_dificil`.
    por_nome: dict[str, Any] = {}
    for o in decidiveis:
        d = por_nome.setdefault(o.entidade_id, {"forma": o.forma, "ocorrencias": 0,
                                                **{v: 0 for v in vieses}})
        d["ocorrencias"] += 1
        for v in vieses:
            d[v] += o.acertou(v)
    for eid, d in por_nome.items():
        for v in vieses:
            d[f"recall_{v}"] = round(d[v] / d["ocorrencias"], 4)

    comparacoes = []
    for i, a in enumerate(vieses):
        for b in list(vieses)[i + 1:]:
            bb = sum(o.acertou(a) and not o.acertou(b) for o in decidiveis)
            cc = sum(o.acertou(b) and not o.acertou(a) for o in decidiveis)
            comparacoes.append({
                "a": a, "b": b,
                "so_a": bb, "so_b": cc,
                "discordancias": bb + cc,
                "p_mcnemar": round(mcnemar_exato(bb, cc), 5),
            })

    return {
        "cidade": cidade,
        "provisorio": True,
        "sessoes": len(usadas),
        "sessoes_usadas": usadas,
        "sessoes_puladas": puladas,
        "ocorrencias_totais": len(ocorrencias),
        "ocorrencias_decidiveis": len(decidiveis),
        "ocorrencias_indecidiveis": len(ocorrencias) - len(decidiveis),
        "por_vies": por_vies,
        "por_nome": por_nome,
        "comparacoes": comparacoes,
        "criterio": vars(criterio or Criterio()),
    }


# ---------------------------------------------------------------------------
# Calibração
# ---------------------------------------------------------------------------

def amostrar_para_calibracao(
    cidade: str, vies: str = "hotwords",
    n_nao_lido: int = 20, n_errou: int = 10,
    criterio: Criterio | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Casos para conferência auditiva, com link ?t= para o segundo exato."""
    pares = {p.lida_em: p for p in carregar_pareamento(cidade) if p.lida_em}
    amostras: dict[str, list[dict[str, Any]]] = {"nao_lido": [], "errou": []}
    for vid, par in sorted(pares.items(), key=lambda kv: kv[1].numero):
        caminho = transcricao_de(cidade, vid, vies)
        if caminho is None:
            continue
        t = json.loads(caminho.read_text(encoding="utf-8"))
        col = colher(cidade, par, t, vies, criterio)
        if not col.localizada:
            continue
        for caso in col.casos:
            if caso.estado not in amostras:
                continue
            if len(amostras[caso.estado]) >= (
                    n_nao_lido if caso.estado == "nao_lido" else n_errou):
                continue
            t0 = int(caso.intervalo[0]) if caso.intervalo else 0
            amostras[caso.estado].append({
                "sessao": vid,
                "ata": col.numero_ata,
                "nome": caso.forma,
                "entidade_id": caso.entidade_id,
                "intervalo": caso.intervalo,
                "chars_ata": caso.chars_ata,
                "chars_falados": caso.chars_falados,
                "proporcao": caso.proporcao,
                "palavras": caso.palavras_no_intervalo,
                "link": f"https://www.youtube.com/watch?v={vid}&t={max(0, t0 - 3)}s",
            })
    return amostras


# ---------------------------------------------------------------------------
# Promoção automática a `grafia_dificil`
# ---------------------------------------------------------------------------

def nomes_a_promover(
    resultado: dict[str, Any], vies: str = "hotwords",
    limiar: float = 0.8, min_ocorrencias: int = 3,
) -> list[dict[str, Any]]:
    """Nomes cujo recall medido não chega ao limiar, na melhor configuração.

    O critério é medido, não intuído: a primeira medição supôs que `resolver_nome()`
    recuperaria a maior parte dos nomes errados e a medição mostrou 25%. Um
    nome que o ASR não alcança sozinho precisa do orçamento de hotwords;
    quem já vem certo, não.
    """
    saida = []
    for eid, d in resultado.get("por_nome", {}).items():
        if d["ocorrencias"] < min_ocorrencias:
            continue
        r = d.get(f"recall_{vies}")
        if r is not None and r < limiar:
            saida.append({"id": eid, "forma": d["forma"], "recall": r,
                          "acertos": d[vies], "ocorrencias": d["ocorrencias"],
                          "vies": vies})
    return sorted(saida, key=lambda x: x["recall"])


def aplicar_promocao(cidade: str, promover: Sequence[dict[str, Any]]) -> list[str]:
    """Escreve `grafia_dificil: true` no YAML, com o número que motivou.

    Edição por linha e não por serialização do YAML inteiro: o cadastro é
    documento editorial, cheio de comentário que explica por que cada nome
    está ali. Reserializar apagaria tudo isso.
    """
    caminho = Path("dados/cidades") / f"{cidade}.yaml"
    linhas = caminho.read_text(encoding="utf-8").splitlines()
    alvos = {p["id"]: p for p in promover}
    saida: list[str] = []
    aplicados: list[str] = []
    atual: str | None = None
    for i, linha in enumerate(linhas):
        m = re.match(r"  - id: (\S+)\s*$", linha)
        if m:
            atual = m.group(1)
        # comentário e marca antigos saem, para não acumular medições velhas
        if atual in alvos and (linha.strip().startswith("# medido:")
                               or linha.strip() == "grafia_dificil: true"):
            continue
        saida.append(linha)
        if atual in alvos and linha.strip().startswith("nome_parlamentar:"):
            p = alvos[atual]
            saida.append(
                f"    # medido: recall {p['recall']:.0%} "
                f"({p['acertos']}/{p['ocorrencias']}) com {p['vies']} na suíte de gabarito")
            saida.append("    grafia_dificil: true")
            aplicados.append(atual)
    caminho.write_text("\n".join(saida) + "\n", encoding="utf-8")
    return aplicados


def _main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("rodar", help="suíte de regressão pareada")
    p.add_argument("cidade")
    p.add_argument("--sessoes", type=int, default=None)
    p.add_argument("--vieses", nargs="+", default=list(VIESES))

    p = sub.add_parser("calibrar", help="amostra casos para conferência auditiva")
    p.add_argument("cidade")
    p.add_argument("--vies", default="hotwords")

    p = sub.add_parser("promover", help="marca grafia_dificil a partir da medição")
    p.add_argument("cidade")
    p.add_argument("--vies", default="hotwords")
    p.add_argument("--limiar", type=float, default=0.8)
    p.add_argument("--min-ocorrencias", type=int, default=3)
    p.add_argument("--aplicar", action="store_true",
                   help="escreve no YAML; sem isto só lista")

    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")

    if args.cmd == "rodar":
        print(json.dumps(rodar(args.cidade, args.vieses, args.sessoes),
                         ensure_ascii=False, indent=2))
    elif args.cmd == "promover":
        r = rodar(args.cidade)
        alvos = nomes_a_promover(r, args.vies, args.limiar, args.min_ocorrencias)
        for a in alvos:
            print(f"  {a['forma']:<28} recall {a['recall']:.0%} "
                  f"({a['acertos']}/{a['ocorrencias']}) com {a['vies']}")
        if not alvos:
            print("nenhum nome abaixo do limiar com ocorrências suficientes")
        elif args.aplicar:
            print("aplicados:", ", ".join(aplicar_promocao(args.cidade, alvos)))
        else:
            print("\n(use --aplicar para escrever no cadastro)")
    else:
        print(json.dumps(amostrar_para_calibracao(args.cidade, args.vies),
                         ensure_ascii=False, indent=2))
    return 0



if __name__ == "__main__":
    raise SystemExit(_main())
