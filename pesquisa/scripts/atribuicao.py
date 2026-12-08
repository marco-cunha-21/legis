#!/usr/bin/env python3
"""Mede a acurácia de atribuição de falante contra referência humana.

Fica em `pesquisa/scripts/` porque é ferramenta de medição, não contrato:
mudar o critério aqui não quebra o pacote.

O que mede: o núcleo da atribuição só pelo rito. O rito anuncia quem fala,
`resolver_falante` transforma o anúncio num id do cadastro, e o falante vale
até o próximo anúncio. O script aplica esse núcleo à saída do reconhecimento e
pontua contra a referência humana.

Dois caminhos de anúncio, ambos vindos do YAML da casa:

  por nome    "Vereador Fulano de Tal"           -> resolver_falante
  por cargo   "solicito ao segundo secretário"   -> quem_ocupa(cargo, data)

O segundo existe porque em Itaperuna o presidente entrega a palavra pelo
cargo, sem dizer nome.

Três números separados, porque têm gravidades diferentes
(docs/invariantes.md, tipos de erro de atribuição):

  cobertura   fração das palavras da referência que receberam um falante
  precisão    entre as atribuídas, fração correta
  tipo 1      atribuídas a outro vereador

Palavra sem anúncio anterior fica `desconhecido` (tipo 3): publica menos, não
publica errado. Baixa cobertura aqui é esperada.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from legis.avaliacao import carregar_referencia, normalizar_wer  # noqa: E402
from legis.cadastro import Cadastro, normalizar  # noqa: E402

# Cargos ditos por extenso no plenário -> como estão escritos no cadastro.
# Fica aqui, não no YAML, porque é regra da RÉGUA: o cadastro já declara o
# cargo canônico, e isto é só o mapa do que o ASR escreve para ele.
CARGOS_FALADOS = [
    (r"(?:segundo|2º|2°|2a)\s+secret[áa]ri[oa]", "2º Secretário da Mesa Diretora"),
    (r"(?:primeiro|1º|1°|1a)\s+secret[áa]ri[oa]", "1º Secretário da Mesa Diretora"),
    (r"vice[- ]presidente", "Vice-Presidente da Mesa Diretora"),
    (r"(?<!vice[- ])presidente", "Presidente da Mesa Diretora"),
]


def falante_por_turno(cad: Cadastro, segmentos, data: str):
    """(inicio_s, id|None) por segmento, pelo ritual. `None` = desconhecido."""
    atual = None
    proximo = None      # anunciado NESTE segmento; assume no SEGUINTE
    saida = []
    for seg in segmentos:
        texto = (seg.get("texto") or "").strip()
        # O anúncio pertence a quem ANUNCIA. "Vereador Fulano Exemplo" é
        # dito pelo presidente; o anunciado só começa a falar no segmento
        # seguinte. Sem este atraso de um segmento, toda concessão de palavra
        # gera um erro tipo 1 de um segmento: pequeno em palavras, grave em
        # natureza, porque é a fala do presidente saindo com o nome do outro.
        if proximo is not None:
            atual, proximo = proximo, None

        anunciado = None
        for padrao in cad.padroes_anuncio:
            if not padrao.search(texto):
                continue
            r = cad.resolver_falante(cad.limpar_ritual(texto), data)
            if r:
                anunciado = r[0]
            break
        else:
            norm = normalizar(texto)
            if re.search(r"solicit|conced|passo a palavra|convido", norm):
                for rx, cargo in CARGOS_FALADOS:
                    if re.search(rx, norm):
                        anunciado = cad.quem_ocupa(cargo, data)
                        break

        saida.append((float(seg["inicio"]), atual))
        if anunciado:
            proximo = anunciado
    return saida


def pontuar(cad: Cadastro, referencia: Path, transcricao: Path, data: str):
    linhas = carregar_referencia(referencia)
    t = json.loads(transcricao.read_text(encoding="utf-8"))
    segs = t["segmentos"]
    marcas = falante_por_turno(cad, segs, data)

    # Referência: nome do falante -> id do cadastro. Falha aqui é erro do
    # cadastro ou da referência, e precisa aparecer, não ser engolida.
    janelas = []
    for i, l in enumerate(linhas):
        fim = linhas[i + 1].inicio_s if i + 1 < len(linhas) else 1e9
        r = cad.resolver_falante(l.falante or "", data) if l.falante else None
        if l.falante and not r:
            print(f"AVISO: falante da referência não resolve: {l.falante!r}",
                  file=sys.stderr)
        janelas.append((l.inicio_s, fim, r[0] if r else None,
                        len(normalizar_wer(l.texto).split())))

    total = certas = erradas = sem_atrib = 0
    detalhe = []
    for ini, fim, esperado, n_pal in janelas:
        # falante que o ritual atribuiria no meio desta janela
        vigente = None
        for t_seg, quem in marcas:
            if ini <= t_seg < fim:
                vigente = quem
                break
        total += n_pal
        if vigente is None:
            sem_atrib += n_pal
            estado = "desconhecido"
        elif vigente == esperado:
            certas += n_pal
            estado = "ok"
        else:
            erradas += n_pal
            estado = "TIPO 1"
        detalhe.append((ini, esperado, vigente, n_pal, estado))

    atribuidas = certas + erradas
    return {
        "palavras_referencia": total,
        "cobertura": round(atribuidas / total, 4) if total else None,
        "precisao": round(certas / atribuidas, 4) if atribuidas else None,
        "tipo_1_palavras": erradas,
        "desconhecido_palavras": sem_atrib,
        "detalhe": detalhe,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cidade")
    ap.add_argument("referencia")
    ap.add_argument("transcricao")
    ap.add_argument("--data", required=True, help="data da sessão, AAAA-MM-DD")
    a = ap.parse_args()

    cad = Cadastro.carregar(Path("dados/cidades") / f"{a.cidade}.yaml")
    r = pontuar(cad, Path(a.referencia), Path(a.transcricao), a.data)

    print(f"palavras na referência: {r['palavras_referencia']}")
    print(f"cobertura : {r['cobertura']}  (fração com algum falante)")
    print(f"precisão  : {r['precisao']}  (entre as atribuídas)")
    print(f"TIPO 1    : {r['tipo_1_palavras']} palavras atribuídas a OUTRO vereador")
    print(f"desconhec.: {r['desconhecido_palavras']} palavras (tipo 3, tolerado)")
    print("\nturno a turno:")
    for ini, esp, vig, n, estado in r["detalhe"]:
        print(f"  [{int(ini)//60:02d}:{int(ini)%60:02d}] {n:>4}p  "
              f"esperado={esp or '—':<32} obtido={vig or 'desconhecido':<32} {estado}")
    return 1 if r["tipo_1_palavras"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
