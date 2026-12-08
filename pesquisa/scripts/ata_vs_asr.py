"""Mede o recall de nome contra a ata oficial lida em voz alta na sessão (Goiânia).

Análise exploratória, fora do pipeline. Está versionada porque produziu os
números de pesquisa/experimentos/vies-no-decodificador/README.md, que precisam
ser refazíveis.

A parte de siglas deu 0 de 8 porque o gabarito está errado para sigla: quem lê
a ata abrevia, lê os nomes e pula os órgãos ("Requerimento endereçado à SET"
não é dito). A ata serve de gabarito para nome. A seção de siglas fica no código
como registro do que foi tentado.

A medição de atribuição em debate exige referência humana; esta é uma medição
paralela, que usa como gabarito um documento que a própria Câmara publica: a
ata da sessão anterior, lida na íntegra no início de cada sessão. Leitura de
documento é mais fácil que fala espontânea, e por isso os números aqui são
teto, não média.
"""
import argparse
import json
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
ATA = RAIZ / "dados/goiania/referencia/ata-56a-sessao-ordinaria-12-08-26.pdf"


def limpo(t):
    return re.sub(r"\s+", " ", t)


def conta(agulha, palheiro):
    return len(re.findall(rf"(?<!\w){re.escape(agulha)}(?!\w)", palheiro, re.I))


def texto_transcricao(p):
    t = json.loads(Path(p).read_text(encoding="utf-8"))
    return limpo(" ".join(s["texto"] for s in t["segmentos"]))


def main(argv=None):
    argparse.ArgumentParser(description=__doc__.split("\n")[0]).parse_args(argv)
    sys.path.insert(0, str(RAIZ))
    from pypdf import PdfReader

    from legis.cadastro import Cadastro

    cad = Cadastro.carregar(RAIZ / "dados" / "cidades" / "goiania.yaml")
    ata = limpo("".join(p.extract_text() or "" for p in PdfReader(ATA).pages))

    VARIANTES = ["semprompt", "comprompt", "hotwords"]
    textos = {v: texto_transcricao(
        RAIZ / f"dados/goiania/transcricoes/KlZ_1WKUGsg_large-v3_830-350_{v}.json")
        for v in VARIANTES}
    com, sem = textos["comprompt"], textos["semprompt"]

    print("=" * 74)
    print("SIGLAS CRÍTICAS — gabarito: ata oficial da 56ª sessão")
    print("=" * 74)
    print(f"{'termo':<12} {'ata':>4} | {'sem':>4} {'prompt':>7} {'hotwd':>6} | colide_com")
    tot = {v: 0 for v in VARIANTES}
    tot_ata = 0
    for t in cad.config.vocabulario_extra:
        if not t.critico:
            continue
        n = conta(t.termo, ata)
        if not n:
            continue
        tot_ata += n
        achados = {v: min(conta(t.termo, textos[v]), n) for v in VARIANTES}
        for v in VARIANTES:
            tot[v] += achados[v]
        print(f"{t.termo:<12} {n:>4} | {achados['semprompt']:>4} "
              f"{achados['comprompt']:>7} {achados['hotwords']:>6} | {t.colide_com}")
    print("-" * 74)
    print(f"{'TOTAL':<12} {tot_ata:>4} | {tot['semprompt']:>4} "
          f"{tot['comprompt']:>7} {tot['hotwords']:>6}")
    for v in VARIANTES:
        print(f"  recall {v:<10} {tot[v]}/{tot_ata} = {tot[v]/tot_ata:.1%}")
    print()
    print("colisoes efetivamente escritas:")
    for t in cad.config.vocabulario_extra:
        if not t.critico or not conta(t.termo, ata):
            continue
        linha = {v: conta(t.colide_com, textos[v]) for v in VARIANTES}
        if any(linha.values()):
            print(f"  {t.colide_com!r:<26} " + "  ".join(f"{v}={linha[v]}" for v in VARIANTES))

    print()
    print("=" * 74)
    print("NOMES — gabarito: os vereadores nomeados na ata oficial")
    print("=" * 74)
    esperados = [v for v in cad if any(conta(f, ata) for f in v.nomes)]
    print(f"{len(esperados)} vereadores nomeados na ata\n")

    falsos = []
    for rot, txt in [(v, textos[v]) for v in VARIANTES]:
        bruto = resolvido = 0
        faltantes = []
        for v in esperados:
            ok = any(conta(f, txt) for f in v.nomes)
            bruto += ok
            # estágio 2: algum n-grama do texto resolve pro id certo?
            achou = False
            palavras = txt.split()
            for n in (1, 2, 3):
                for i in range(len(palavras) - n + 1):
                    r = cad.resolver_nome(" ".join(palavras[i:i + n]))
                    if r and r[0] == v.id:
                        achou = True
                        break
                if achou:
                    break
            resolvido += achou
            if not achou:
                faltantes.append(v.nome_parlamentar)
        print(f"{rot}:  bruto {bruto}/{len(esperados)} = {bruto/len(esperados):.1%}"
              f"   |  resolvido {resolvido}/{len(esperados)} = {resolvido/len(esperados):.1%}")
        print(f"   não recuperados: {', '.join(faltantes) or '—'}")

    print()
    print("=" * 74)
    print("FALSOS POSITIVOS — resolveu para quem a ata NÃO nomeia")
    print("=" * 74)
    nomeados = {v.id for v in esperados}
    for rot, txt in [(v, textos[v]) for v in VARIANTES]:
        palavras = txt.split()
        achados = {}
        for n in (1, 2, 3):
            for i in range(len(palavras) - n + 1):
                trecho = " ".join(palavras[i:i + n])
                r = cad.resolver_nome(trecho)
                if r and r[0] not in nomeados:
                    achados.setdefault(r[0], set()).add(trecho)
        print(f"{rot}: {len(achados)} vereador(es) fora da ata")
        for vid, trechos in achados.items():
            print(f"   {vid}: {sorted(trechos)[:4]}")


if __name__ == "__main__":
    main()
