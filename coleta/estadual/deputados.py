#!/usr/bin/env python3
"""Monta a lista de deputados estaduais (deps_tmp.json) a partir do que foi baixado de cada assembleia.

Três origens, marcadas em cada registro no campo `procedencia`:
- "arquivo_bruto": resposta da API do SAPL (raw/sapl/) ou página HTML gravada como veio (raw/sites/);
- "pagina_sem_arquivo_bruto": página lida em 10/11/2026 sem cópia do arquivo; a leitura trouxe o conteúdo resumido,
  não a cópia byte a byte. As linhas foram transcritas para raw/paginas-lidas/<uf>.psv; não há arquivo bruto nem sha256
  dessas leituras. Vale para BA, CE, MS, MT, PA, RJ, SC e SP, que precisam ser lidas de novo com download direto.

    python3 coleta/estadual/deputados.py <pasta de trabalho>     # lê <pasta>/raw, grava <pasta>/deps_tmp.json

coleta/estadual/casas.py junta esta lista com a ficha de cada casa e grava estadual.json.
"""
import argparse
import collections
import html
import json
import os
import re

HOJE = '2026-11-10'
ARQUIVO_BRUTO = "arquivo_bruto"
PAGINA_SEM_ARQUIVO_BRUTO = "pagina_sem_arquivo_bruto"

# UF -> (arquivo em raw/paginas-lidas/, página oficial lida)
PAGINAS_LIDAS = {'SP': ('sp.psv', 'https://www.al.sp.gov.br/repositorioDados/deputados/deputados.xml'),
                 'RJ': ('rj.psv', 'https://www.alerj.rj.gov.br/Deputados/QuemSao'),
                 'SC': ('sc.psv', 'https://www.alesc.sc.gov.br/deputados'),
                 'CE': ('ce.psv', 'https://www.al.ce.gov.br/deputados'),
                 'BA': ('ba.psv', 'https://www.al.ba.gov.br/deputados/legislatura-atual'),
                 'MT': ('mt.psv', 'https://www.al.mt.gov.br/parlamento/deputados'),
                 'PA': ('pa.psv', 'https://www.alepa.pa.gov.br/Home/Page/Deputados'),
                 'MS': ('ms.psv', 'https://al.ms.gov.br/')}


def clean(s): return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', s))).strip()


class Lista:
    def __init__(self, hoje=HOJE):
        self.deps, self.hoje = [], hoje

    def add(self, uf, nome, partido, foto, u, fonte, procedencia=ARQUIVO_BRUTO):
        self.deps.append({"uf": uf, "nome": nome.strip(), "partido": (partido or None) and partido.strip() or None,
                          "foto": foto or None, "u": u or None, "fonte": fonte, "coletado_em": self.hoje,
                          "procedencia": procedencia})


def das_paginas_lidas(raw, lista):
    """Linhas de raw/paginas-lidas/<uf>.psv. SP: Id|Nome|Partido|Situacao (só Situacao=EXE entra); as demais:
    nome|partido|perfil|foto. '# ' e '#FORA' são comentário; '#SUPLENTE ' marca suplente em exercício, que entra."""
    for uf, (f, fonte) in PAGINAS_LIDAS.items():
        for line in open(os.path.join(raw, 'paginas-lidas', f), encoding='utf-8'):
            line = line.rstrip('\n')
            if not line or line.startswith('# ') or line.startswith('#FORA'):
                continue
            if line.startswith('#SUPLENTE '):
                line = line[len('#SUPLENTE '):]
            c = line.split('|')
            if uf == 'SP':
                if c[3] != 'EXE':
                    continue
                lista.add(uf, c[1], c[2], None, None, fonte, PAGINA_SEM_ARQUIVO_BRUTO)
            else:
                lista.add(uf, c[0], c[1], (c[3] if len(c) > 3 else '') or None, c[2] or None, fonte,
                          PAGINA_SEM_ARQUIVO_BRUTO)


def dos_arquivos_brutos(raw, lista):
    def J(p): return json.load(open(os.path.join(raw, p)))
    def T(p): return open(os.path.join(raw, p), errors='replace').read()
    add = lista.add

    # ---------- SAPL (ativo == True na legislatura vigente) ----------
    SAPL = {'AC': ('ac', 'https://sapl.al.ac.leg.br', 17), 'AL': ('al', 'https://sapl.al.al.leg.br', 35),
            'AM': ('am', 'https://sapl.al.am.leg.br', 20), 'PB': ('pb3', 'https://sapl3.al.pb.leg.br', 20),
            'PI': ('pi', 'https://sapl.al.pi.leg.br', 20), 'RO': ('ro', 'https://sapl.al.ro.leg.br', 11)}
    for uf, (k, base, leg) in SAPL.items():
        rs = J(f'sapl/{k}_leg_parlamentares.json')['results']
        fonte = f'{base}/api/parlamentares/legislatura/{leg}/parlamentares/'
        for x in rs:
            if not x.get('ativo'): continue
            p = x.get('partido')
            if p in ('Não possui filiação', '', None): p = None
            add(uf, x['nome_parlamentar'], p, x.get('fotografia'), f"{base}/parlamentar/{x['id']}", fonte)

    # ---------- TO: pagina /perfil do site (SAPL sem partido) ----------
    t = T('sites/to_perfil.html')
    for blk in re.findall(r'<div class="quadro-deputado-container".*?Ver página', t, flags=re.S):
        img = re.search(r'<img src="([^"]+)"[^>]*class="foto-deputado"', blk)
        nome = re.search(r'<h3>(.*?)</h3>', blk, re.S); part = re.search(r'<h5>(.*?)</h5>', blk, re.S)
        href = re.search(r'href="(/perfil/parlamentar/[^"]+)"', blk)
        add('TO', clean(nome.group(1)), clean(part.group(1)) if part else None, img.group(1) if img else None,
            'https://www.al.to.leg.br' + href.group(1) if href else None, 'https://www.al.to.leg.br/perfil')

    # ---------- PE: cards da pagina /parlamentares/ ----------
    t = T('sites/pe_list.html')
    sec = t[t.find('id="parlamentares-modo-fotos"'):]
    sec = sec[:sec.find('</ul>')]
    for li in re.findall(r"<li>(.*?)</li>", sec, flags=re.S):
        href = re.search(r"href='(/parlamentar/[^']+)'", li); img = re.search(r'<img [^>]*src="([^"]+)"', li)
        nome = re.search(r'parlamentares-nome">(.*?)</h2>', li, re.S); part = re.search(r'parlamentares-partido">(.*?)</span>', li, re.S)
        if not nome: continue
        add('PE', clean(nome.group(1)), clean(part.group(1)) if part else None, img.group(1) if img else None,
            'https://www.alepe.pe.gov.br' + href.group(1) if href else None, 'https://www.alepe.pe.gov.br/parlamentares/')

    # ---------- PR: cards de /deputados/conheca ----------
    t = T('sites/pr_conheca.html')
    for blk in re.split(r'<div class="deputado-card', t)[1:]:
        href = re.search(r'href="(https://www\.assembleia\.pr\.leg\.br/deputados/perfil/[^"]+)"', blk)
        img = re.search(r'<img src="([^"]+)"[^>]*alt="Foto d[oa] deputad[oa] ([^"]+)"', blk)
        nome = re.search(r'<h3[^>]*>(.*?)</h3>', blk, re.S); part = re.search(r'<p\s+class="text-gray-500 text-sm italic">(.*?)</p>', blk, re.S)
        if not nome: continue
        add('PR', clean(nome.group(1)), clean(part.group(1)) if part else None, img.group(1) if img else None,
            href.group(1) if href else None, 'https://www.assembleia.pr.leg.br/deputados/conheca')

    # ---------- RN: cards da pagina inicial ----------
    t = T('sites/rn_home.html')
    for blk in re.findall(r'<a href="(https://www\.al\.rn\.leg\.br/deputado/[^"]+)" class="card-deputies ?">(.*?)</a>', t, flags=re.S):
        href, body = blk
        img = re.search(r"background-image: url\('([^']+)'\)", body)
        nome = re.search(r'name-deputies">(.*?)</strong>', body, re.S); part = re.search(r'party-deputies">(.*?)</p>', body, re.S)
        add('RN', clean(nome.group(1)), clean(part.group(1)) if part else None, img.group(1) if img else None, href, 'https://www.al.rn.leg.br/')

    # ---------- RR: pagina deputados-estaduais-2023 ----------
    t = T('sites/rr_2023.html')
    for m in re.finditer(r'<a href="(https://al\.rr\.leg\.br/deputados/[^"]+)"[^>]*><img[^>]*src="([^"]+)"', t):
        rest = t[m.end():m.end() + 3000]
        nome = re.search(r'<h4[^>]*>(.*?)</h4>', rest, re.S); part = re.search(r'</h4>\s*<p[^>]*>(.*?)</p>', rest, re.S)
        add('RR', clean(nome.group(1)), clean(part.group(1)) if part else None, m.group(2), m.group(1), 'https://al.rr.leg.br/deputados-estaduais-2023/')

    # ---------- SE: portfolio da pagina inicial ----------
    t = T('sites/al.se.leg.br.html')
    for art in re.findall(r'<article class="qodef-portfolio-item.*?</article>', t, flags=re.S):
        href = re.search(r'href="(https://aleselegis\.al\.se\.leg\.br/spl/parlamentar\.aspx\?id=\d+)"', art)
        if not href: continue
        img = re.search(r'<img[^>]*src="([^"]+)"', art)
        nome = re.search(r'<h4 class="qodef-item-title">\s*<a[^>]*>(.*?)</a>', art, re.S)
        part = re.search(r'qodef-ptf-category-holder"><span>(.*?)</span>', art, re.S)
        add('SE', clean(nome.group(1)), clean(part.group(1)) if part else None, img.group(1) if img else None, href.group(1), 'https://al.se.leg.br/')


def deputados(raw, hoje=HOJE):
    lista = Lista(hoje)
    dos_arquivos_brutos(raw, lista)
    das_paginas_lidas(raw, lista)
    return lista.deps


def main(argv=None):
    ap = argparse.ArgumentParser(description="Monta deps_tmp.json a partir de <pasta>/raw.")
    ap.add_argument("pasta", help="pasta de trabalho com raw/sapl, raw/sites e raw/paginas-lidas")
    a = ap.parse_args(argv)
    deps = deputados(os.path.join(a.pasta, 'raw'))
    json.dump(deps, open(os.path.join(a.pasta, 'deps_tmp.json'), 'w'), ensure_ascii=False, indent=1)
    print(collections.Counter(d['uf'] for d in deps))


if __name__ == '__main__':
    main()
