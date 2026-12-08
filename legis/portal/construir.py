"""Monta o site do portal inteiro num diretório, sem publicar.

    construir(destino, camara_dir=..., senado_dir=..., sapl_dir=..., descoberta=..., vitalidade=...)

`max_por_casa` e `max_municipios` cortam quantas decisões/cidades ganham
página (as mais recentes / as com mais decisões); sem eles, não há limite.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Optional

from legis.portal import medida, modelo, paginas
from legis.portal.estilo import CSS, pagina
from legis.sapl_ingestao import Acervo


def _escrever(arq: Path, texto: str) -> None:
    arq.parent.mkdir(parents=True, exist_ok=True)
    arq.write_text(texto, encoding="utf-8")


def construir(destino: Path, camara_dir: Optional[Path] = None, senado_dir: Optional[Path] = None,
              sapl_dir: Optional[Path] = None, descoberta: Optional[dict] = None,
              vitalidade: Optional[dict] = None, artefato: bool = False,
              max_por_casa: Optional[int] = None, max_municipios: Optional[int] = None,
              hoje: Optional[str] = None, base_url: str = "",
              feeds_municipais: bool = True, assembleias_dir: Optional[Path] = None,
              camara_hist_dir: Optional[Path] = None, benchmark: Optional[dict] = None,
              correcoes: Optional[list] = None) -> dict[str, Any]:
    import datetime as _dt
    hoje = hoje or _dt.date.today().isoformat()
    descoberta = descoberta or {}
    vitalidade = vitalidade or {}
    decs: list = []
    pessoas: dict = {}
    barr: dict = {}
    pauta: list = []
    if camara_dir and (camara_dir / "cd_votacoes.jsonl").exists():
        d, p, b = modelo.camara(Acervo(camara_dir))
        decs += d; pessoas.update(p); barr["camara"] = [b]
        pauta = modelo.pauta_camara(Acervo(camara_dir), hoje)
    if camara_hist_dir and (camara_hist_dir / "cd_votacoes.jsonl").exists():
        # plenário de 2001 até o início da legislatura atual, dos arquivos anuais
        # (legis/congresso_historico.py): mesma Casa, mesmas pessoas, mesma conferência
        d, p, b = modelo.camara(Acervo(camara_hist_dir))
        decs += d
        for pid, pe in p.items():
            if pid in pessoas:
                pessoas[pid].votos += pe.votos
                pessoas[pid].discursos += pe.discursos
            else:
                pessoas[pid] = pe
        if "camara" in barr:
            b0 = barr["camara"][0]
            b0.inconsistentes += b.inconsistentes
            b0.nao_conferiveis += b.nao_conferiveis
            b0.exemplos += b.exemplos
        else:
            barr["camara"] = [b]
    if senado_dir and (senado_dir / "sf_votacoes.jsonl").exists():
        d, p, b = modelo.senado(Acervo(senado_dir))
        decs += d; pessoas.update(p); barr["senado"] = [b]
    municipios: dict = {}
    if sapl_dir and sapl_dir.exists():
        for pasta in sorted(sapl_dir.iterdir()):
            if not (pasta / "estado.json").exists():
                continue
            info = descoberta.get(pasta.name) or vitalidade.get(pasta.name) or {}
            d, p, b = modelo.municipal(Acervo(pasta), pasta.name, info.get("municipio", pasta.name),
                                       info.get("uf", ""))
            if not d:
                continue
            municipios[pasta.name] = (info, d, b)
            decs += d; pessoas.update(p)
            barr.setdefault("municipal", []).append(b)

    assembleias: dict = {}
    if assembleias_dir and assembleias_dir.exists():
        from legis.assembleias import ASSEMBLEIAS, SO_COLETA
        nomes = {uf: v[1] for uf, v in ASSEMBLEIAS.items()}
        for pasta in sorted(assembleias_dir.iterdir()):
            if not (pasta / "estado.json").exists() or pasta.name in SO_COLETA:   # coletada, ainda fora do portal
                continue
            uf = pasta.name
            nome = nomes.get(uf, f"Assembleia Legislativa ({uf})")
            d, p, b = modelo.municipal(Acervo(pasta), uf, nome, uf, casa="assembleia", nome_casa=nome)
            if not d:
                continue
            assembleias[uf] = (nome, d, b)
            decs += d; pessoas.update(p)
            barr.setdefault("assembleia", []).append(b)

    if max_municipios:
        manter = sorted(municipios, key=lambda k: -len(municipios[k][1]))[:max_municipios]
        for k in list(municipios):
            if k not in manter:
                ids = {d.id for d in municipios[k][1]}
                decs = [d for d in decs if d.id not in ids]
                pessoas = {pid: pe for pid, pe in pessoas.items() if pe.lugar != k}
                del municipios[k]

    por_id = {d.id: d for d in decs}
    com_pagina: set = set()
    for casa in ("camara", "senado"):
        xs = sorted((d for d in decs if d.casa == casa and d.tipo in ("nominal", "secreta")),
                    key=lambda d: (d.data, d.hora), reverse=True)
        if not max_por_casa:
            com_pagina |= {d.id for d in xs}
            continue
        # prévia com teto de arquivos: metade para as mais recentes, metade
        # espalhada pelos anos, para o arquivo antigo também ter página
        com_pagina |= {d.id for d in xs[:max_por_casa // 2]}
        anos: dict = defaultdict(list)
        for d in xs[max_por_casa // 2:]:
            anos[d.data[:4]].append(d)
        resto = max_por_casa - max_por_casa // 2
        while resto > 0 and any(anos.values()):
            for a in sorted(anos, reverse=True):
                if anos[a] and resto > 0:
                    com_pagina.add(anos[a].pop(0).id)
                    resto -= 1

    destino.mkdir(parents=True, exist_ok=True)
    _escrever(destino / "estilo.css", CSS)
    arquivos = 1

    # decisões do Congresso
    for d in decs:
        if d.id in com_pagina:
            _escrever(destino / d.casa / "d" / f"{d.id}.html",
                      pagina(f"{paginas.manchete(d)}: {paginas.titulo_curto(d)}",
                             paginas.pagina_decisao(d, "../../"), "../../", ativa=d.casa, casa=d.casa,
                             descricao=(d.ementa or d.o_que)[:200], script=paginas.FILTRO_JS))
            arquivos += 1
    for casa in ("camara", "senado"):
        ds = [d for d in decs if d.casa == casa]
        if not ds:
            continue
        n_pes = sum(1 for p in pessoas.values() if p.casa == casa)
        _escrever(destino / casa / "index.html",
                  pagina(modelo.CASAS[casa], paginas.pagina_casa(casa, ds, com_pagina, barr[casa][0], "../", n_pes),
                         "../", ativa=casa, casa=casa))
        arquivos += 1
        nom = [d for d in ds if d.tipo in ("nominal", "secreta")]
        for ano in sorted({d.data[:4] for d in nom if d.data}):
            _escrever(destino / casa / "ano" / f"{ano}.html",
                      pagina(f"{modelo.CASAS[casa]}, {ano}", paginas.pagina_ano(casa, ano, nom, com_pagina, "../../"),
                             "../../", ativa=casa, casa=casa))
            arquivos += 1

    # câmaras municipais
    cidades = []
    for ibge, v in vitalidade.items():
        if not v.get("vivo_90d"):
            continue
        cidades.append({"ibge": ibge, "municipio": v.get("municipio") or ibge, "uf": v.get("uf") or "",
                        "populacao": v.get("populacao"), "pagina": ibge in municipios,
                        "conferidas": len(municipios[ibge][1]) if ibge in municipios else 0,
                        "ultima": max((d.data for d in municipios[ibge][1] if d.data), default=None)
                        if ibge in municipios else None})
    for ibge, (info, ds, b) in municipios.items():
        if ibge not in {c["ibge"] for c in cidades}:
            cidades.append({"ibge": ibge, "municipio": info.get("municipio") or ibge, "uf": info.get("uf") or "",
                            "populacao": info.get("populacao"), "pagina": True, "conferidas": len(ds),
                            "ultima": max((d.data for d in ds if d.data), default=None)})
        _escrever(destino / "m" / f"{ibge}.html",
                  pagina(f"Câmara Municipal de {info.get('municipio', ibge)}",
                         paginas.pagina_municipio(ibge, info, ds, b, "../"), "../", ativa="municipal",
                         casa="municipal"))
        arquivos += 1
    for uf, (nome, ds, b) in assembleias.items():
        _escrever(destino / "a" / f"{uf}.html",
                  pagina(nome, paginas.pagina_municipio(uf, {"uf": uf}, ds, b, "../", nome=nome,
                                                        feed=f"feeds/a-{uf}.xml"),
                         "../", ativa="assembleia", casa="assembleia"))
        arquivos += 1
    _escrever(destino / "assembleias.html",
              pagina("Assembleias legislativas", paginas.pagina_assembleias(
                  sorted(((uf, nome, len(ds)) for uf, (nome, ds, b) in assembleias.items()), key=lambda t: t[1]), ""),
                  "", ativa="assembleia", casa="assembleia"))
    arquivos += 1
    if sapl_dir and sapl_dir.exists():
        from legis.lei_viral import agrupar, coletar
        projetos = coletar(sapl_dir, descoberta)
        grupos = agrupar(projetos)
        _escrever(destino / "mesmo-projeto.html",
                  pagina("O mesmo projeto em várias câmaras",
                         paginas.pagina_viral(grupos, set(municipios), "", n_projetos=len(projetos),
                                              n_camaras=len({x["ibge"] for x in projetos})), "", ativa="municipal",
                         casa="municipal"))
        arquivos += 1
    _escrever(destino / "municipios.html",
              pagina("Câmaras municipais", paginas.pagina_municipios(cidades, ""), "", ativa="municipal",
                     casa="municipal"))

    # pessoas: uma página que lê o fragmento certo
    frag: dict = defaultdict(dict)
    for pid, pe in pessoas.items():
        frag[paginas.fragmento(pid)][pid] = paginas.dados_pessoa(pe, por_id, com_pagina, "")
    for k, v in frag.items():
        _escrever(destino / "p" / f"{k}.json", json.dumps(v, ensure_ascii=False, separators=(",", ":")))
        arquivos += 1
    _escrever(destino / "pessoa.html",
              pagina("Parlamentar", "<div id='pessoa'><p class='miolo apagado' style='padding-top:40px'>Carregando…</p></div>", "",
                     script=paginas.PESSOA_JS))

    # busca
    indice = []
    ja_cidade = set()
    for c in cidades:
        if c["pagina"]:
            ja_cidade.add(c["ibge"])
            indice.append({"t": "lugar", "n": c["municipio"], "s": f"Câmara Municipal, {c['uf']}",
                           "u": f"m/{c['ibge']}.html", "k": "municipal", "x": paginas.UFS.get(c["uf"], "")})
    # Toda cidade do país entra na busca, com o estado dela aqui: quem procura a
    # própria cidade e não acha página merece saber por quê.
    vivas = {c["ibge"] for c in cidades}
    for ibge, dsc in descoberta.items():
        if ibge in ja_cidade or not dsc.get("municipio"):
            continue
        if ibge in vivas:
            st = "em coleta: a câmara vota num sistema aberto e estamos lendo"
        elif dsc.get("presente"):
            st = "a câmara tem sistema aberto, mas sem votação registrada nos últimos 90 dias"
        else:
            st = "não achamos um sistema aberto de votações desta câmara"
        indice.append({"t": "lugar", "n": dsc["municipio"], "s": f"{dsc.get('uf', '')}, {st}",
                       "u": f"municipios.html#{dsc.get('uf', '')}" if ibge in vivas else "como-conferimos.html",
                       "k": "municipal", "x": paginas.UFS.get(dsc.get("uf", ""), "")})
    for pid, pe in pessoas.items():
        papel = {"municipal": "vereador(a), ", "assembleia": "deputado(a) estadual, "}.get(pe.casa, "")
        sub = ", ".join(x for x in (papel + pe.nome_casa,
                                    "-".join(y for y in (pe.partido, pe.uf if pe.casa not in paginas.SAPL else None) if y))
                        if x)
        indice.append({"t": "pessoa", "n": pe.nome, "s": sub, "u": paginas.url_pessoa(pid), "k": pe.casa,
                       "x": paginas.UFS.get(pe.uf or "", "")})
    for d in decs:
        if d.id in com_pagina or d.casa in paginas.SAPL:
            indice.append({"t": "decisao", "n": paginas.titulo_curto(d) + " — " + paginas.manchete(d),
                           "s": paginas._corta((d.ementa or "") + " " + d.nome_casa, 160),
                           "u": paginas.url_decisao(d), "k": d.casa})
    indice.append({"t": "pagina", "n": "Como medimos a transcrição",
                   "s": "benchmark do Senado, trecho por trecho", "u": "como-medimos.html", "k": ""})
    indice.append({"t": "pagina", "n": "Correções", "s": "o que estava errado e o que mudou",
                   "u": "correcoes.html", "k": ""})
    _escrever(destino / "busca.json", json.dumps(indice, ensure_ascii=False, separators=(",", ":")))
    _escrever(destino / "busca.html", pagina("Buscar", paginas.pagina_busca(), "", ativa="busca", script=paginas.BUSCA_JS))
    _escrever(destino / "como-conferimos.html",
              pagina("Como conferimos", paginas.pagina_como(""), "", ativa="como"))
    med = medida.resumo(benchmark) if benchmark else None
    _escrever(destino / "como-medimos.html",
              pagina("Como medimos a transcrição", paginas.pagina_como_medimos(med, ""), "", ativa="como"))
    _escrever(destino / "correcoes.html",
              pagina("Correções", paginas.pagina_correcoes(correcoes or [], ""), "", ativa="como"))
    arquivos += 8

    # temas (Câmara) e feeds
    por_tema: dict = defaultdict(list)
    for d in decs:
        for t in d.temas:
            por_tema[t].append(d)
    pauta_tema: dict = defaultdict(list)
    for x in pauta:
        for t in x.get("temas") or []:
            pauta_tema[t].append(x)
    todos_temas = set(por_tema) | set(pauta_tema)
    for t in todos_temas:
        _escrever(destino / "temas" / f"{paginas.slug(t)}.html",
                  pagina(t, paginas.pagina_tema(t, por_tema.get(t, []), pauta_tema.get(t, []), "../", com_pagina),
                         "../", ativa="temas", casa="camara"))
        arquivos += 1
    contagem = sorted(((t, len([d for d in por_tema.get(t, []) if d.tipo != "simbolica"]) + len(pauta_tema.get(t, [])))
                       for t in todos_temas), key=lambda x: x[0])
    _escrever(destino / "temas.html", pagina("Temas", paginas.pagina_temas(contagem, ""), "", ativa="temas"))
    arquivos += 1

    def entradas(ds):
        ds = sorted((d for d in ds if d.tipo != "simbolica" or d.casa in paginas.SAPL),
                    key=lambda d: (d.data, d.hora), reverse=True)[:50]
        return [(d.id, f"{paginas.manchete(d)}: {paginas.titulo_curto(d)}", d.data,
                 paginas.url_decisao(d) if (d.id in com_pagina or d.casa in paginas.SAPL) else
                 f"{d.casa}/index.html",
                 paginas._corta(d.ementa or d.o_que, 400)) for d in ds]
    for t in todos_temas:
        es = [(f"pauta-{x['id']}", f"Na pauta: {x.get('titulo')}", (x.get("inicio") or "")[:10],
               f"temas/{paginas.slug(t)}.html", paginas._corta(x.get("ementa"), 400))
              for x in pauta_tema.get(t, [])] + entradas(por_tema.get(t, []))
        _escrever(destino / "feeds" / f"tema-{paginas.slug(t)}.xml",
                  paginas.atom(f"Legis: {t}", f"feeds/tema-{paginas.slug(t)}.xml", es, base_url))
        arquivos += 1
    for casa in ("camara", "senado"):
        ds = [d for d in decs if d.casa == casa]
        if ds:
            _escrever(destino / "feeds" / f"{casa}.xml",
                      paginas.atom(f"Legis: {modelo.CASAS[casa]}", f"feeds/{casa}.xml", entradas(ds), base_url))
            arquivos += 1
    for uf, (nome, ds, b) in assembleias.items():
        _escrever(destino / "feeds" / f"a-{uf}.xml",
                  paginas.atom(f"Legis: {nome}", f"feeds/a-{uf}.xml", entradas(ds), base_url))
        arquivos += 1
    if feeds_municipais:
        for ibge, (info, ds, b) in municipios.items():
            _escrever(destino / "feeds" / f"m-{ibge}.xml",
                      paginas.atom(f"Legis: Câmara Municipal de {info.get('municipio', ibge)}",
                                   f"feeds/m-{ibge}.xml", entradas(ds), base_url))
            arquivos += 1

    # capa
    # Capa: só o que diz alguma coisa sozinho. Nas Casas do SAPL, projeto sem
    # ementa ("Projeto de Lei nº 7662") não informa nada a quem lê.
    def informativa(d):
        return paginas.relevante(d) and (d.casa not in paginas.SAPL or bool(d.ementa))
    candidatos = [d for d in decs if d.tipo == "nominal" and d.votos and informativa(d)
                  and (d.id in com_pagina or d.casa in paginas.SAPL)]
    destaque = max(candidatos, key=lambda d: (d.data, d.hora), default=None)
    # a lista da capa mostra votações com placar: é onde o desenho do plenário diz algo
    vitrine = [d for d in decs if informativa(d) and d is not destaque and d.tipo in ("nominal", "secreta")]
    # capa é sobre agora: o último ano, a não ser que falte material
    um_ano = (_dt.date.fromisoformat(hoje) - _dt.timedelta(days=365)).isoformat()
    if sum(1 for d in vitrine if d.data >= um_ano) >= 6:
        vitrine = [d for d in vitrine if d.data >= um_ano]
    recentes, vistos, por_casa = [], set(), Counter()
    for d in sorted(vitrine, key=lambda d: (d.data, d.hora), reverse=True):
        k = (d.casa, d.lugar, d.materia or d.o_que, d.data)
        if k in vistos:          # mesma matéria no mesmo dia: fica a última votação
            continue
        if por_casa[(d.casa, d.lugar)] >= 2:   # uma câmara não ocupa a capa sozinha
            continue
        vistos.add(k)
        por_casa[(d.casa, d.lugar)] += 1
        recentes.append(d)
        if len(recentes) == 14:
            break
    resumo = []
    for casa, nome in (("municipal", "Câmaras municipais"), ("assembleia", "Assembleias legislativas"),
                       ("camara", "Câmara dos Deputados"),
                       ("senado", "Senado Federal")):
        bs = barr.get(casa, [])
        if not bs:
            continue
        resumo.append((casa, nome, sum(1 for d in decs if d.casa == casa),
                       sum(b.inconsistentes for b in bs), sum(b.nao_conferiveis for b in bs)))
    ufs = Counter(c["uf"] for c in cidades if c["pagina"])
    _escrever(destino / "index.html",
              pagina("Legis", paginas.pagina_inicial(destaque, recentes, resumo, sorted(
                  ufs.items(), key=lambda t: paginas.UFS.get(t[0], t[0])), "", com_pagina, pauta), "",
                  completo=not artefato, script=paginas.CIDADE_JS,
                  descricao="O que as câmaras municipais, a Câmara dos Deputados e o Senado decidiram, conferido."))
    arquivos += 2
    return {"arquivos": arquivos, "decisoes": len(decs), "com_pagina": len(com_pagina),
            "municipios_com_pagina": len(municipios), "assembleias": len(assembleias), "pessoas": len(pessoas),
            "por_casa": dict(Counter(d.casa for d in decs)), "temas": len(todos_temas),
            "pauta": len(pauta), "correcoes": len(correcoes or []),
            "benchmark_trechos": med["n_medidos"] if med else 0, "publicado": False}
