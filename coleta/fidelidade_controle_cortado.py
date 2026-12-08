#!/usr/bin/env python3
"""Controle da leitura de nome de bloco cortado em fidelidade_camara.py (orientação de bancada com "..." no fim).

Para cada nome de bloco inteiro que aparece nos arquivos votacoesOrientacoes, corta o nome em todos os pontos
possíveis e confere se partidos_certos_do_cortado devolve só partidos que estão no bloco. Imprime quantos cortes
devolveram partido de fora (tem de ser 0) e, para os nomes cortados reais, o que a regra devolve.

    python3 coleta/fidelidade_controle_cortado.py <pasta com o<ano>.json>
"""
import argparse, collections, glob, importlib.util as u, json
from pathlib import Path

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("pasta", help="pasta com os arquivos o<ano>.json (votacoesOrientacoes da Câmara)")


def main():
    D = ap.parse_args().pasta.rstrip('/') + '/'
    s = u.spec_from_file_location('fidelidade_camara', str(Path(__file__).resolve().parent / 'fidelidade_camara.py'))
    m = u.module_from_spec(s); s.loader.exec_module(m)
    inteiros=collections.Counter(); cortados=collections.Counter()
    for f in sorted(glob.glob(D+'o*.json')):
        for x in json.load(open(f))['dados']:
            b=(x.get('siglaBancada') or '').strip()
            if m.cortado(b): cortados[b]+=1
            elif m.partidos_do_bloco(b, set(m.PARTIDOS)): inteiros[b]+=1
    testes=fora=devolveu=0; exemplos=[]
    for b in inteiros:
        verdade=set(m.partidos_do_bloco(b,set(m.PARTIDOS)))
        pre='Bl ' if b.startswith('Bl ') else ''
        corpo=b[len(pre):]
        for k in range(1,len(corpo)):
            for suf in ('...','..'):
                c=pre+corpo[:k]+suf
                r=m.partidos_certos_do_cortado(c); testes+=1
                if r:
                    devolveu+=1
                    extra=set(r)-verdade
                    if extra: fora+=1; exemplos.append((b,c,sorted(extra)))
    print('nomes inteiros de bloco:',len(inteiros),'cortes testados:',testes,'cortes com partidos devolvidos:',devolveu,'com partido FORA do bloco:',fora)
    for e in exemplos[:20]: print(' ',e)
    print('nomes cortados reais:',len(cortados))
    for b,n in cortados.most_common(): print(' ',n,b,m.partidos_certos_do_cortado(b))


if __name__ == "__main__":
    main()
