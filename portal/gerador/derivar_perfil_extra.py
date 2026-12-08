"""Junta os dados extras de cada casa federal num arquivo compacto por casa, para a ficha do portal.

Entrada (gerada pelos coletores coleta/indices/camara_extra.py e coleta/indices/senado_extra.py):
  <origem>/camara-extra/{comissoes,carreira,viagens,produtividade,emendas}.json   (id = id da API da Câmara)
  <origem>/senado-extra/{comissoes-cargos,presenca-comissoes,carreira,ceaps,viagens,produtividade}.json   (id = código)
Saída: <saida>/camara.json e <saida>/senado.json (o portal os baixa como dados/perfil/<casa>.json).

Só entra o que a ficha mostra: contagens, datas, textos oficiais curtos e links-modelo ({id}, {ano}, {orgao}...).
Fica de fora: listas de ids de evento e de reunião, o cálculo de conferência da presença em comissão da Câmara (a ficha mostra o número oficial da página),
nomes de pessoas (o portal já tem o nome do parlamentar) e qualquer dado pessoal. Nada é inferido: o que o arquivo de
origem não traz não aparece, e a ficha diz "ainda não coletado".

Procedência: número de um ano vai com o link da página daquele ano (*_por_ano: [..., prova]); total de
vários anos vai só com a lista dos anos somados (*_total: {..., anos}), sem link, porque nenhuma página mostra a soma. Na
produtividade da Câmara, os ids das proposições de primeiro autor de cada grupo (norma, arquivada, encerrada sem norma,
aguardando, sem situação) vão em `grupos`, para a ficha listar cada uma com a ficha oficial (fontes.ficha_proposicao):
"x de y" se reproduz contando a lista, não por uma busca da API que mistura tipos e coautorias.

Uso: python3 portal/gerador/derivar_perfil_extra.py [--origem DIR] [--saida DIR]
"""
from __future__ import annotations

import os
import argparse
import datetime as dt
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis.causa_pessoal import causa_publica, licenca_publica  # noqa: E402

SP = Path(os.environ.get("LEGIS_TRABALHO", "tmp/trabalho"))
ORIGEM = SP / "indices"
LIMITE_BYTES = 3_200_000   # ~3 MB antes de compactar, por casa

CAMARA_ARQS = ("comissoes", "carreira", "viagens", "produtividade", "emendas")
SENADO_ARQS = ("comissoes-cargos", "presenca-comissoes", "carreira", "ceaps", "viagens", "produtividade")

API = "https://dadosabertos.camara.leg.br/api/v2"
GRUPOS_PRODUTIVIDADE = ("norma", "arquivada", "encerrada_sem_norma", "aguardando", "sem_situacao")
SEN = "https://legis.senado.leg.br/dadosabertos"


def ler(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def _iso(s):
    return s[:10] if isinstance(s, str) and re.match(r"^\d{4}-\d{2}-\d{2}", s) else None


# Quatro senadores têm mais meses com despesa que meses em exercício. O texto antigo
# ("meses com despesa / meses de exercício") prometia uma razão que nunca passa de 100%; esta é a regra de verdade.
REGRA_CEAPS_MESES = ("Mês com despesa é o mês de competência em que o arquivo oficial da cota traz ao menos um lançamento do "
                     "senador; mês em exercício é o mês em que a API do Senado registra ao menos um dia de exercício dele. O número "
                     "de meses com despesa pode ser maior que o de meses em exercício: o arquivo traz lançamentos (alguns de valor "
                     "negativo) em mês em que a API não registra exercício, e não diz o motivo. Esses lançamentos ficam somados no "
                     "total e nos documentos (linhas do arquivo) e são contados à parte; não é erro do portal e nada foi apagado.")


def _licencas_publicas(lic: dict) -> dict:
    """Licenças do senador com o tipo que pode sair por pessoa (legis/causa_pessoal.licenca_publica): saúde, família
    e licença particular viram "Licença", sem sigla, e se somam nesse tipo. Vale também para carreira.json coletado
    antes da regra. Um tipo cuja sigla, em algum item da lista, é de saúde ou família vira "Licença" em por_tipo."""
    lista = [dict(x, **dict(zip(("tipo", "sigla"), licenca_publica(x.get("tipo"), x.get("sigla"))))) for x in lic.get("lista") or []]
    troca = {x.get("tipo"): licenca_publica(x.get("tipo"), x.get("sigla"))[0] for x in lic.get("lista") or []
             if licenca_publica(x.get("tipo"), x.get("sigla"))[0] != x.get("tipo")}
    pub = lambda t: troca.get(t) or licenca_publica(t)[0]  # noqa: E731
    por, dias_por = Counter(), Counter()
    for t, n in (lic.get("por_tipo") or {}).items():
        por[pub(t)] += n
    for t, n in (lic.get("dias_por_tipo") or {}).items():
        dias_por[pub(t)] += n
    return dict(lic, por_tipo=dict(por.most_common()), dias_por_tipo=dict(dias_por.most_common()), lista=lista)


def periodo_invertido(x) -> bool:
    """Registro com fim antes do início: o arquivo orgaosDeputados-L57 e a API /deputados/{id}/orgaos
    trazem vínculos que a Câmara registrou e anulou no dia seguinte (registro de Titular com fim antes do início). Não é período de exercício e não entra na ficha."""
    a, b = _iso(x.get("inicio")), _iso(x.get("fim"))
    return bool(a and b and b < a)


def juntar_periodos(lista):
    """Junta períodos contíguos ou sobrepostos do mesmo cargo (a API da Câmara repete a liderança a cada reconfirmação).
    lista: [(chave, inicio, fim)] ordenada; fim None = sem data de fim. Devolve [(chave, inicio, fim)]."""
    out = []
    for ch, ini, fim in sorted(lista, key=lambda x: (x[0], x[1] or "", x[2] or "9999")):
        if out and out[-1][0] == ch and out[-1][2] is not None and ini is not None:
            fim_ant = dt.date.fromisoformat(out[-1][2])
            if dt.date.fromisoformat(ini) <= fim_ant + dt.timedelta(days=1):
                if fim is None or fim > out[-1][2]:
                    out[-1] = (ch, out[-1][1], fim)
                continue
        out.append((ch, ini, fim))
    return sorted(out, key=lambda x: (x[1] or "", x[0]))


def sequencia_partidos(eventos):
    """[(data, sigla)] na primeira data e em cada troca (sigla diferente da anterior); eventos sem sigla não contam."""
    seq = []
    for e in eventos:
        p = e.get("partido")
        if not p:
            continue
        if not seq or seq[-1][1] != p:
            seq.append((e.get("data"), p))
    return seq


def _br(iso):
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}"


def _mediana(o):
    o = o or {}
    return [o.get("mediana"), o.get("n") or 0]


# ---------------------------------------------------------------- Câmara
def derivar_camara(pasta: Path) -> dict:
    A = {k: ler(pasta / f"{k}.json") for k in CAMARA_ARQS}
    com, car, via, pro, emd = (A[k] for k in CAMARA_ARQS)
    mc = com["meta"]
    janela = mc["janela"]
    orgaos, pessoas = {}, {}
    ids = set(com["pessoas"]) | set(car["pessoas"]) | set(via["pessoas"]) | set(pro["pessoas"]) | set(emd["pessoas"])

    for i in sorted(ids, key=lambda x: int(x)):
        o = {}
        c = com["pessoas"].get(i)
        if c is not None:
            cg = []
            for x in c["cargos"]["lista"]:
                if periodo_invertido(x):
                    continue
                oid = str(x["orgao_id"])
                orgaos[oid] = [x.get("sigla"), x.get("orgao"), x.get("tipo_orgao")]
                cg.append([oid, x["cargo"], _iso(x.get("inicio")), _iso(x.get("fim"))])
            o["cargos"] = cg
            o["mesa"] = [[m["cargo"], _iso(m.get("inicio")), _iso(m.get("fim"))] for m in c.get("mesa") or []]
            li_raw = [((l["titulo"], l["bancada"]), _iso(l.get("inicio")), _iso(l.get("fim"))) for l in c.get("liderancas") or []]
            o["liderancas"] = [[t, b, ini, fim] for (t, b), ini, fim in juntar_periodos(li_raw)]
            o["liderancas_registros"] = len(li_raw)
            pco = {}
            for ano, y in sorted((c.get("presenca_comissao_oficial") or {}).items()):
                # 4º item: dia em que a página foi lida (a justificativa da ausência chega depois)
                pco[ano] = [y["presencas"], y["ausencias_justificadas"], y["ausencias_nao_justificadas"]] + ([y["lido_em"]] if y.get("lido_em") else [])
            o["presenca_comissao"] = pco
            pof = c.get("presenca_comissao_oficial") or {}
            o["presenca_comissao_por_ano"] = {ano: [y["presencas"], y["ausencias_justificadas"], y["ausencias_nao_justificadas"],
                                                    y.get("prova")] for ano, y in sorted(pof.items())}
            o["presenca_comissao_total"] = {"presencas": sum(y["presencas"] for y in pof.values()),
                                            "reunioes": sum(y["reunioes"] for y in pof.values()), "anos": sorted(pof)}
        k = car["pessoas"].get(i)
        if k is not None:
            seq = sequencia_partidos(k["historico_na_janela"]["eventos"])
            o["carreira"] = {
                "escolaridade": k.get("escolaridade"),
                "profissoes": list(k.get("profissoes") or []),
                "ocupacoes": [[x.get("titulo"), x.get("entidade"), x.get("uf"), x.get("ano_inicio"), x.get("ano_fim")] for x in k.get("ocupacoes") or []],
                "mandatos_externos": [[x.get("cargo"), x.get("uf"), x.get("municipio"), x.get("ano_inicio"), x.get("ano_fim"), x.get("partido")] for x in k.get("mandatos_externos") or []],
                "legislaturas_anteriores": list(k.get("legislaturas_anteriores_na_camara") or []),
                "partidos": [[d, p] for d, p in seq],
                "trocas_de_partido": k["trocas_de_partido"],
                "saidas": [[s["data"], s["motivo"]] for s in k["saidas_do_exercicio"]["lista"]],
                "entradas": [[s["data"], s["motivo"]] for s in k["entradas_no_exercicio"]["lista"]],
            }
        v = via["pessoas"].get(i)
        if v is not None:
            o["viagens"] = {ano: y.get("viagens_missao_oficial") for ano, y in sorted(v["por_ano"].items())}
            com_dado = {ano: y for ano, y in sorted(v["por_ano"].items()) if y.get("viagens_missao_oficial") is not None}
            o["viagens_por_ano"] = {ano: [y["viagens_missao_oficial"], y.get("prova")] for ano, y in com_dado.items()}
            o["viagens_total"] = {"n": sum(y["viagens_missao_oficial"] for y in com_dado.values()), "anos": list(com_dado)}
            r = v.get("recursos_pagina_atual") or {}
            g = r.get("pessoal_gabinete")
            ga = r.get("pessoal_gabinete_ativos")
            o["recursos"] = {"passaporte_diplomatico": r.get("passaporte_diplomatico"), "imovel_funcional": r.get("imovel_funcional"),
                             "auxilio_moradia": r.get("auxilio_moradia"), "pessoal_gabinete": g if isinstance(g, int) else None,
                             # pessoas que passaram pelo gabinete no ano / ativas na data da coleta (só o ano corrente
                             # publica) e a frase literal da página; não é "secretários parlamentares"
                             "pessoal_gabinete_ativos": ga if isinstance(ga, int) else None,
                             "pessoal_gabinete_texto": r.get("pessoal_gabinete_texto")}
        p = pro["pessoas"].get(i)
        NL = pro.get("normas") or {}
        if p is not None:
            pa, co = p["primeiro_autor"], p["autor_ou_coautor"]
            o["produtividade"] = {
                "total": pa["total"], "norma": pa["norma"], "arquivada": pa["arquivada"], "encerrada_sem_norma": pa["encerrada_sem_norma"],
                "aguardando": pa["aguardando"], "sem_situacao": pa["sem_situacao"], "sem_situacao_apensada": pa.get("sem_situacao_apensada", 0),
                "por_tipo": pa.get("por_tipo") or {},
                "dias_ate_norma": _mediana(pa.get("dias_ate_norma")), "dias_ate_arquivar": _mediana(pa.get("dias_ate_arquivar")),
                "aguardando_idade": _mediana(pa.get("aguardando_idade_dias")),
                "normas": list((pa.get("ids") or {}).get("norma") or []),
                # a norma de cada uma, como a Câmara registra na tramitação e o Senado publica (produtividade.json,
                # campo normas, de coleta/indices/camara_extra.py normas): {id: {norma, u, prova}}; u = texto oficial
                # (normas.leg.br) ou null quando o Senado não achou a norma; prova = tramitação na Câmara
                "normas_lei": {str(x): {"norma": NL[str(x)]["rotulo"], "u": NL[str(x)].get("u"), "prova": NL[str(x)]["prova_camara"]}
                               for x in (pa.get("ids") or {}).get("norma") or [] if str(x) in NL},
                "grupos": {g: list((pa.get("ids") or {}).get(g) or []) for g in GRUPOS_PRODUTIVIDADE},
                "coautoria": {"total": co["total"], "norma": co["norma"], "arquivada": co["arquivada"], "aguardando": co["aguardando"]},
            }
        e = emd["pessoas"].get(i)
        if e is not None:
            o["emendas"] = {"total": e["primeiro_autor"]["total"], "por_tipo": e["primeiro_autor"].get("por_tipo") or {},
                            "proposicoes_emendadas": e["primeiro_autor"].get("proposicoes_emendadas"),
                            "coautoria": e["autor_ou_coautor"]["total"]}
        pessoas[i] = o

    fp = pro["meta"]["fonte"]
    return {
        "casa": "camara", "nome_casa": "Câmara dos Deputados",
        "derivado_em": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "janela": {"desde": janela["desde"], "ate": janela["ate"], "legislatura": janela.get("legislatura")},
        "gerado_em": {k: A[k]["meta"].get("gerado_em") for k in CAMARA_ARQS},
        "fontes": {
            "cargos": mc["fonte"]["membros"],
            "membros_orgao": API + "/orgaos/{orgao}/membros?dataInicio={inicio}",
            "orgaos_deputado": API + "/deputados/{id}/orgaos?dataInicio=" + janela["desde"] + "&itens=100",
            "mesa": API + "/legislaturas/57/mesa",
            "liderancas": mc["fonte"]["liderancas"],
            "pagina_ano": mc["fonte"]["oficial"],
            "historico": car["meta"]["fonte"]["historico"],
            "mandatos_externos": car["meta"]["fonte"]["mandatos_externos"],
            "deputado": car["meta"]["fonte"]["escolaridade"],
            "profissoes": API + "/deputados/{id}/profissoes",
            "ocupacoes": API + "/deputados/{id}/ocupacoes",
            "proposicoes_arquivos": fp["proposicoes"],
            "autores_arquivos": fp["autores"],
            "ficha_proposicao": fp["ficha"],
            "proposicoes_autor": API + "/proposicoes?idDeputadoAutor={id}&dataApresentacaoInicio=" + janela["desde"] + "&itens=100",
        },
        # Regras em português corrente, fiéis às do coletor (meta.regra de cada arquivo), sem nome de campo interno
        "regras": {
            "cargos": "Entra todo registro do arquivo oficial de membros de órgãos da legislatura 57 sem data de fim ou com fim "
                      "depois do início da janela. Cargo de direção ou relatoria = qualquer cargo que não seja titular nem suplente. "
                      "Registro com data de fim anterior à de início (vínculo que a Câmara registrou e anulou) não entra.",
            "mesa": "Composição da Mesa Diretora da legislatura 57 (arquivo legislaturasMesas, completado pela API).",
            "liderancas": "Lideranças e vice-lideranças publicadas pela Câmara para a legislatura 57, por bancada; períodos contíguos "
                          "ou sobrepostos do mesmo título na mesma bancada aparecem juntos.",
            "presenca_comissao": "Números que a página oficial do deputado publica em “Presença em Comissões” para cada ano: presenças, "
                                 "ausências justificadas e ausências não justificadas; o total de reuniões é a soma das três. O número é o da "
                                 "página no dia em que foi lida (quarto item de cada ano): a Câmara passa a ausência para justificada quando a "
                                 "justificativa chega, às vezes dias depois, e o Legis relê o ano corrente a cada coleta. A Câmara não "
                                 "publica a regra desse número nem a lista por reunião em página que o robots.txt permita ler "
                                 "(/deputados/*/* é proibido), e o número não coincide com o que se calcula pelos dados abertos de eventos.",
            "carreira": "Registros do histórico oficial do deputado desde o início da janela, na legislatura 57. Troca de partido = "
                        "mudança na sequência de siglas do histórico (a mesma sigla repetida não conta). Saída do exercício = registro "
                        "cujo texto oficial começa com “Saída” (licença, afastamento para cargo no Executivo, renúncia, perda de "
                        "mandato, falecimento) ou em que a situação passa de “Exercício” para outra, como a suplência por recontagem "
                        "ou retotalização de votos decidida pela Mesa. Entrada = registro “Entrada” (posse, reassunção) ou volta à "
                        "situação “Exercício” (titular por recontagem, restabelecimento do mandato). O motivo é o trecho oficial do "
                        "registro. Legislaturas anteriores = as anteriores à 57ª "
                        "que aparecem no histórico da API.",
            "viagens": "Número que a página oficial do deputado publica em “Viagens em missão oficial” para o ano. Destino, motivo, "
                       "datas e valores ficam numa página que o robots.txt da Câmara proíbe ler (/deputados/*/*) e não foram lidos.",
            "viagens_total": "Soma dos anos de 2023 a 2026 em que a página trouxe o número; ano sem o bloco é página sem o dado (em "
                             "geral, fora do exercício) e não conta como zero. A página conta por ano civil: 2023 pode incluir "
                             "janeiro, ainda da legislatura anterior.",
            "recursos": "Passaporte diplomático, imóvel funcional, auxílio-moradia e pessoal de gabinete, como a página oficial do ano "
                        "corrente publica (com as palavras dela). Pessoal de gabinete: pessoas que passaram pelo gabinete no ano e "
                        "quantas estão ativas na data da coleta (“N pessoas neste ano, sendo M ativas atualmente”); não é o número de "
                        "secretários parlamentares.",
            "produtividade": "Proposições dos tipos " + ", ".join(sorted(pro["universo"]["por_tipo"], key=lambda t: ("PL", "PLP", "PEC", "PDL", "PRC").index(t) if t in ("PL", "PLP", "PEC", "PDL", "PRC") else 9))
                             + " apresentadas desde " + _br(janela["desde"]) + " (arquivos anuais de 2023 a 2026, sem repetição). Primeiro "
                             "autor = primeira assinatura; coautoria = qualquer assinatura de deputado (RICD, art. 102). Proposição "
                             "sem situação no arquivo (em geral, apensada) não é classificada por inferência.",
            "produtividade_tempo": "Dias até a norma e até o arquivamento = data do último andamento menos a data de apresentação; como "
                                   "o último andamento pode ser posterior à sanção, é um teto. Idade das que aguardam = data de geração "
                                   "do arquivo menos a apresentação.",
            "produtividade_limite": "Proposição apensada cujo conteúdo foi aprovado dentro de outra fica como “Tramitando em Conjunto” "
                                    "ou arquivada: a norma conta só para a proposição que a Câmara marca como transformada em norma.",
            "emendas": "Emendas apresentadas desde " + _br(janela["desde"]) + " (de comissão, de plenário, de relator, ao substitutivo, "
                       "de redação, aglutinativas, subemendas e substitutivos). Primeiro autor = primeira assinatura. Ficam fora "
                       "emendas ao orçamento (do Congresso), emendas do Senado, textos adotados pela comissão e destaques.",
            "emendas_tipos": emd["meta"]["regra"]["tipos"],
            "emendas_aprovacao": "não calculada, porque a situação das emendas vem quase sempre vazia no arquivo",
        },
        "nao_publicado": {
            "viagens_detalhe": "destino, motivo, datas e valores das missões oficiais ficam numa página que o robots.txt da Câmara proíbe ler (Disallow: /deputados/*/*)",
            "presenca_comissao_lista": "a Câmara não publica, em página permitida pelo robots.txt, a regra nem a lista por reunião do número de presença em comissão",
        },
        "orgaos": dict(sorted(orgaos.items(), key=lambda x: int(x[0]))),
        "pessoas": pessoas,
    }


# ---------------------------------------------------------------- Senado
def meses_em_exercicio(mandatos, desde: str, ate: str) -> dict:
    """Meses (por ano) com ao menos um dia em exercício dentro da janela, a partir dos exercícios publicados."""
    d0, d1 = dt.date.fromisoformat(desde), dt.date.fromisoformat(ate)
    meses = set()
    for m in mandatos:
        for e in m.get("exercicios") or []:
            if not e.get("inicio"):
                continue
            a = max(dt.date.fromisoformat(e["inicio"][:10]), d0)
            b = min(dt.date.fromisoformat(e["fim"][:10]) if e.get("fim") else d1, d1)
            if a > b:
                continue
            y, mo = a.year, a.month
            while (y, mo) <= (b.year, b.month):
                meses.add((y, mo))
                y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    out = {}
    for y, _ in meses:
        out[str(y)] = out.get(str(y), 0) + 1
    return dict(sorted(out.items()))


def derivar_senado(pasta: Path) -> dict:
    A = {k: ler(pasta / f"{k}.json") for k in SENADO_ARQS}
    cc, pc, car, cea, via, pro = (A[k] for k in SENADO_ARQS)
    janela = cc["meta"]["janela"]
    desde, ate = janela["desde"], janela["ate"]
    orgaos, pessoas = {}, {}
    ids = set(cc["pessoas"]) | set(pc["pessoas"]) | set(car["pessoas"]) | set(via["pessoas"]) | set(pro["pessoas"])

    def org(x):
        orgaos[str(x["codigo"])] = [x.get("sigla"), x.get("nome"), x.get("casa")]
        return str(x["codigo"])

    for i in sorted(ids, key=lambda x: int(x)):
        o = {}
        c = cc["pessoas"].get(i)
        if c is not None:
            cm = c["comissoes"]
            o["comissoes"] = [[org(x), x["participacao"], _iso(x.get("inicio")), _iso(x.get("fim"))] for x in cm["lista"]]
            o["comissoes_n"] = {"titular": cm["titular"], "suplente": cm["suplente"], "titular_atual": cm["titular_atual"]}
            cg = c["cargos"]
            o["cargos"] = [[org(x), x["cargo"], _iso(x.get("inicio")), _iso(x.get("fim"))] for x in cg["lista"]
                           if not periodo_invertido(x)]
            o["cargos_n"] = {k: cg[k] for k in ("presidente", "vice", "relator", "outro")}
            o["mesa"] = [[org(x), x["cargo"], _iso(x.get("inicio")), _iso(x.get("fim"))] for x in cg.get("mesa") or []]
            o["liderancas"] = [[l.get("tipo"), l.get("unidade"), l.get("partido") or l.get("bloco"), l.get("ordem_vice"),
                                _iso(l.get("inicio")), _iso(l.get("fim"))] for l in (c.get("liderancas") or {}).get("lista") or []]
        p = pc["pessoas"].get(i)
        if p is not None:
            o["presenca_comissao"] = {
                "reunioes": p["reunioes"], "presente": p["presente"], "ausente": p["ausente"], "justificada": p["justificada"],
                "titular_nao_mencionado": p["titular_nao_mencionado"],
                "suplente_presente": p["como_suplente"]["presente"], "suplente_ausente": p["como_suplente"]["ausente_listado"],
                "sem_vinculo_presente": p["sem_vinculo_na_api"]["presente"], "sem_vinculo_ausente": p["sem_vinculo_na_api"]["ausente_listado"],
                "nao_membro": p["presente_como_nao_membro"],
                "fora_do_exercicio": p.get("fora_do_exercicio"),   # reuniões em que a ata o cita fora do exercício (não contam)
                "por_colegiado": {s: [n, (p.get("ausente_por_colegiado") or {}).get(s, 0)] for s, n in (p.get("por_colegiado") or {}).items()},
                "prova": p.get("prova"),
            }
        k = car["pessoas"].get(i)
        if k is not None:
            # mandato sem código, sem participação e sem exercício é registro fantasma do Senado
            # (coleta/indices/senado_extra.py, mandato_fantasma); sai também de coleta feita antes daquele conserto
            k = dict(k, mandatos=[m for m in k["mandatos"] if m.get("codigo_mandato") or m.get("participacao") or m.get("exercicios")])
            exj = []
            for m in k["mandatos"]:
                for e in m.get("exercicios") or []:
                    ini, fim = _iso(e.get("inicio")), _iso(e.get("fim"))
                    if ini and ini <= ate and (fim is None or fim >= desde):
                        exj.append([ini, fim, causa_publica(e.get("causa_fim"))])
            exj.sort()
            lic = _licencas_publicas(k.get("licencas") or {})
            o["carreira"] = {
                "mandatos": [[m.get("uf"), m.get("participacao"), list(m.get("legislaturas") or []), _iso(m.get("inicio")), _iso(m.get("fim")),
                              str(m["titular"]) if m.get("titular") else None] for m in k["mandatos"]],
                "exercicios_na_janela": exj,
                "dias_em_exercicio": k.get("dias_em_exercicio_na_janela"),
                "filiacoes": [[f.get("partido"), _iso(f.get("inicio")), _iso(f.get("fim"))] for f in k.get("filiacoes") or []],
                "partidos_na_janela": list(k.get("partidos_na_janela") or []),
                "trocou_de_partido": bool(k.get("trocou_de_partido_na_janela")),
                "formacao": [[x.get("curso"), x.get("grau"), x.get("instituicao")] for x in k.get("historico_academico") or []],
                "profissoes": [x.get("profissao") for x in k.get("profissoes") or []],
                "licencas": {"total": lic.get("total", 0), "dias": lic.get("dias", 0),
                             "por_tipo": {t: [n, (lic.get("dias_por_tipo") or {}).get(t, 0)] for t, n in (lic.get("por_tipo") or {}).items()},
                             "lista": [[_iso(x.get("inicio")), _iso(x.get("fim")), x.get("tipo")] for x in lic.get("lista") or []]},
                "meses_em_exercicio": meses_em_exercicio(k["mandatos"], desde, ate),
            }
        e = cea["pessoas"].get(i)
        if e is not None:
            o["ceaps"] = {"anos": {ano: {"total": y["total"], "documentos": y["documentos"], "meses_com_despesa": y["meses_com_despesa"],
                                         "por_tipo": y.get("por_tipo") or {}, "valores_ilegiveis": y.get("valores_ilegiveis", 0)}
                                   for ano, y in sorted(e["por_ano"].items())},
                          "total": e["total"], "documentos": e["documentos"]}
        v = via["pessoas"].get(i)
        if v is not None:
            mi = v.get("missoes_licenca") or {}
            o["viagens"] = {
                "missoes": {"total": mi.get("total", 0), "dias": mi.get("dias", 0), "por_ano": mi.get("por_ano") or {},
                            "lista": [[_iso(x.get("inicio")), _iso(x.get("fim")), x.get("tipo")] for x in mi.get("lista") or []]},
                "passagens": {ano: {"bilhetes_e_seguros": y["bilhetes_e_seguros"], "custo_reais": y["custo_reais"], "internacional": y["internacional"],
                                    "nacional": y["nacional"], "seguro": y["seguro"], "custo_ilegivel": y.get("custo_ilegivel", 0),
                                    "motivos": y.get("motivos") or {}}
                              for ano, y in sorted((v.get("passagens_oficiais") or {}).items())},
            }
        p = pro["pessoas"].get(i)
        if p is not None:
            def bloco(b):
                repetidas = [n for n, k in Counter(x.get("norma") for x in b.get("normas") or [] if x.get("norma")).items() if k > 1]
                if repetidas:
                    # a mesma norma contada por dois processos (fase 2, substitutivo da Câmara). O coletor conta
                    # por matéria; um arquivo de origem com repetição é de antes da correção: falha em vez de publicar.
                    raise ValueError(f"senador {i}: norma repetida na produtividade ({repetidas[0]}); "
                                     "regere com coleta/indices/senado_extra.py montar")
                return {"normativas": b["normativas"], "desfecho": b.get("desfecho") or {}, "por_tipo": b.get("por_tipo") or {},
                        "outras": b.get("outras", 0), "outras_por_tipo": b.get("outras_por_tipo") or {},
                        "normas": [[x["id"], x.get("identificacao"), x.get("norma")] for x in b.get("normas") or []]}
            o["produtividade"] = {"todas": bloco(p["todas"]), "primeiro_autor": bloco(p["primeiro_autor"])}
        pessoas[i] = o

    pm = pc["meta"]
    cm = cea["meta"]
    return {
        "casa": "senado", "nome_casa": "Senado Federal",
        "derivado_em": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "janela": {"desde": desde, "ate": ate, "legislatura": cc["meta"].get("legislatura")},
        "gerado_em": {k: A[k]["meta"].get("gerado_em") for k in SENADO_ARQS},
        "fontes": {
            "comissoes": cc["meta"]["fonte"]["comissoes"], "cargos": cc["meta"]["fonte"]["cargos"],
            "liderancas": cc["meta"]["fonte"]["liderancas"], "mesa": cc["meta"]["fonte"]["mesa_atual"],
            "agenda_comissoes": pm["fonte"]["agenda"],
            "mandatos": car["meta"]["fonte"]["mandatos"], "filiacoes": car["meta"]["fonte"]["filiacoes"],
            "formacao": car["meta"]["fonte"]["historicoAcademico"], "profissao": car["meta"]["fonte"]["profissao"],
            "licencas": car["meta"]["fonte"]["licencas"],
            "ceaps": cm["fonte"],
            "passagens": via["meta"]["fonte"]["passagens_oficiais"], "passagens_pagina": via["meta"]["fonte"]["pagina"],
            "processos": pro["meta"]["fonte"],
            "materia": "https://www25.senado.leg.br/web/atividade/materias/-/materia/{id}",
        },
        "regras": {
            "comissoes": cc["meta"]["regra"], "presenca_comissao": pm["regra"],
            "presenca_denominador": "Contam as reuniões com ata lida e conciliada de colegiado em que a API do Senado o dá como titular "
                                    "na data e em que a ata o põe como presente ou ausente (ou diz “os demais”). Suplência e vínculo que "
                                    "a API não traz ficam em contagens à parte; atas não lidas, sem o parágrafo de presença, mal lidas "
                                    "ou com “os demais” e nome que não casou ficam fora e estão contadas abaixo.",
            "presenca_aviso": pm.get("aviso"),
            "carreira": car["meta"]["regra"], "ceaps": cm["regra"], "ceaps_denominador": REGRA_CEAPS_MESES,
            "ceaps_lancamentos_fora_do_exercicio": int((cm.get("ligados_fora_do_exercicio") or {}).get("linhas") or 0),
            "viagens": via["meta"]["regra"],
            "produtividade": "Processos apresentados desde " + _br(desde) + " em que o senador é autor ou coautor (filtro da API). "
                             "Contam como proposições que podem virar norma PL, PLP, PEC, PDL, PRS e afins; requerimentos, indicações "
                             "e outros ficam à parte. Conta-se por matéria: a fase 2 (volta da Câmara) e o substitutivo ou a emenda "
                             "da Câmara são a mesma proposição, e cada norma conta uma vez. O desfecho da matéria é “virou norma” se "
                             "alguma das peças gerou norma; senão, o da peça mais recente. Desfecho de cada peça, nesta ordem: virou norma (norma gerada ou “transformada em norma”), "
                             "aprovada no Senado e enviada à Câmara, em tramitação, arquivada, prejudicada, retirada pelo autor, "
                             "rejeitada, vetada totalmente, tramitação encerrada, outra. Primeiro autor = o primeiro nome do campo de "
                             "autoria é o dele (nome parlamentar e UF).",
        },
        "atas": {"reunioes_na_agenda": pm.get("reunioes_na_agenda"), "reunioes_realizadas": pm.get("reunioes_realizadas"),
                 "contagem": pm.get("contagem") or {}},
        "ceaps_anos_lidos": cm.get("anos_lidos") or [],
        "ceaps_sem_linha": [x["codigo"] for x in cm.get("exerceram_sem_nenhuma_linha_no_csv") or []],
        "passagens_anos_lidos": via["meta"].get("anos_passagens_lidos") or [],
        "nao_publicado": {
            "passagens_ano_corrente": "passagens do ano corrente: só na página do senador em www25.senado.leg.br (não lida pelo coletor)",
            "diarias": "diárias: não há arquivo por senador num endereço que o coletor alcança",
            "recursos": "auxílio-moradia, imóvel funcional e pessoal de gabinete dos senadores ainda não foram coletados",
            "emendas": "emendas de senadores a projetos ainda não foram coletadas",
        },
        "orgaos": dict(sorted(orgaos.items(), key=lambda x: int(x[0]) if x[0].isdigit() else 0)),
        "pessoas": pessoas,
    }


def gravar(obj: dict, destino: Path) -> int:
    destino.parent.mkdir(parents=True, exist_ok=True)
    txt = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    destino.write_text(txt, encoding="utf-8")
    return len(txt.encode("utf-8"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--origem", default=str(ORIGEM), help="pasta com camara-extra/ e senado-extra/")
    ap.add_argument("--saida", required=True, help="pasta de saída (o portal usa dados/perfil/)")
    a = ap.parse_args(argv)
    org, sai = Path(a.origem), Path(a.saida)
    for casa, fn, sub in (("camara", derivar_camara, "camara-extra"), ("senado", derivar_senado, "senado-extra")):
        obj = fn(org / sub)
        n = gravar(obj, sai / f"{casa}.json")
        print(f"{casa}: {len(obj['pessoas'])} pessoas, {n / 1e6:.2f} MB -> {sai / (casa + '.json')}")
        if n > LIMITE_BYTES:
            raise SystemExit(f"{casa}.json passou do limite de {LIMITE_BYTES} bytes ({n})")


if __name__ == "__main__":
    main()
