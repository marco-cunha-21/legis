#!/usr/bin/env python3
"""Situação dos dados do portal: o que foi coletado quando, o que falhou, o que está velho e os erros conhecidos.

Uso: status.py <pasta dados do portal> <saida status.json> [--publicacoes dados/portal/publicacoes.jsonl]
                [--erros dados/portal/erros-conhecidos.json] [--hoje AAAA-MM-DD]

Só lê o que os arquivos do portal registram. Nada é estimado: arquivo que não registra quando foi coletado
sai como "sem data", e isso já é um defeito a corrigir no gerador dele.

Para cada fonte:
  data         a data mais forte que o arquivo registra, com o tipo dela: "coleta" (quando o dado foi pedido à
               fonte), "geracao" (quando o arquivo do portal foi montado; a coleta pode ser anterior) ou
               "dados_ate" (até quando o conteúdo vai)
  estado       "falhou"        a última tentativa falhou depois da última coleta boa: o portal mostra o último
                               resultado preservado, não o atual
               "desatualizado" a data passou do limite da cadência da fonte
               "falha_parcial" a fonte respondeu, mas uma parte dela (uma casa, por exemplo) não
               "sem_data"      o arquivo não registra data
               "atual"         nenhum dos casos acima
  exibindo     "atual" ou "preservado"
  rotina       "semanal", "mensal", "fixa" (não muda) ou "manual" (sem rotina automática ainda: coletado à mão; vale o
               mesmo prazo das semanais para virar "desatualizado")
  falhas_parciais  o que não respondeu ou não pôde ser lido na última coleta (cada item com o texto para o leitor)
  lacunas      o que a fonte não publica, bloqueia ou ainda não publicou; não muda o estado
"""
from __future__ import annotations

import argparse, datetime as dt, glob, hashlib, json, os
from pathlib import Path


BRASILIA = __import__("zoneinfo").ZoneInfo("America/Sao_Paulo")


def _d_brasilia(v):
    """Data em Brasília: um horário com fuso (UTC ou outro) vira o dia de Brasília; data sem horário fica como está.
    A página mostra datas em horário de Brasília, e a idade ("há 1 dia") precisa ser contada no mesmo fuso
    (um arquivo das 21h de Brasília aparecia como "há 1 dia" por ser 00h em UTC)."""
    d = _d(v)
    if not d or len(v) <= 10:
        return d
    try:
        x = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return d
    return x.astimezone(BRASILIA).date().isoformat() if x.tzinfo else d


def _d(v):
    """Primeiros 10 caracteres de uma data ISO; None se não for data."""
    if not isinstance(v, str) or len(v) < 10:
        return None
    try:
        dt.date.fromisoformat(v[:10])
        return v[:10]
    except ValueError:
        return None


def _ler(pasta: Path, rel: str):
    p = pasta / rel
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return None


def _meta(j, *chaves):
    """Primeiro valor de data entre as chaves, no topo ou em j['meta']."""
    if not isinstance(j, dict):
        return None
    for lugar in (j, j.get("meta") if isinstance(j.get("meta"), dict) else {}):
        for k in chaves:
            if _d(lugar.get(k)):
                return lugar.get(k)
    return None


# Cadência esperada (dias até a fonte ser considerada desatualizada). Semanal = 8: a rotina semanal mais um dia.
SEMANAL, MENSAL, ESTATICA = 8, 35, None
# Sem rotina automática (índices de presença, perfis, listas das assembleias): coleta feita à mão. O prazo para
# "desatualizado" é o mesmo das semanais, e a página diz que não há rotina.
MANUAL = "manual"
ROTINA = {SEMANAL: "semanal", MENSAL: "mensal", ESTATICA: "fixa", MANUAL: "manual"}
PRAZO = {MANUAL: SEMANAL}

FONTES = [
    # id, nome, quem publica a fonte, arquivo no portal, chaves de data (em ordem de força), tipo da data, cadência
    ("cadastro_camara", "Deputados federais em exercício", "Câmara dos Deputados", "cadeiras.json", None, "coleta", SEMANAL),
    ("cadastro_senado", "Senadores em exercício", "Senado Federal", "cadeiras.json", None, "coleta", SEMANAL),
    ("cadastro_assembleias", "Deputados estaduais (assembleias com dados abertos)", "Assembleias legislativas", "cadeiras.json", None, "coleta", SEMANAL),
    ("votacoes_camara", "Votações e fidelidade na Câmara", "Câmara dos Deputados", "federal.json", ("gerado_em",), "geracao", SEMANAL),
    ("votacoes_senado", "Votações nominais no Senado", "Senado Federal", "senado-votos.json", ("gerado_em",), "geracao", SEMANAL),
    ("proposicoes", "Proposições de 2025 e 2026", "Câmara dos Deputados", "proposicoes-2025-2026.json", ("gerado_em",), "geracao", SEMANAL),
    ("tramitacao", "O que mudou (tramitação federal)", "Câmara dos Deputados", "mudou-federal.json", ("gerado_em",), "geracao", SEMANAL),
    ("pecs", "Propostas de Emenda à Constituição", "Câmara dos Deputados", "pecs.json", ("gerado_em",), "geracao", SEMANAL),
    ("comissoes", "Comissões", "Câmara dos Deputados e Senado Federal", "comissoes.json", ("gerado_em",), "geracao", SEMANAL),
    ("frentes", "Frentes parlamentares", "Câmara dos Deputados", "frentes.json", ("baixado_em",), "coleta", MENSAL),
    ("ceap", "Cota parlamentar (gastos)", "Câmara dos Deputados", "ceap.json", ("gerado_em",), "geracao", MENSAL),
    ("discursos", "O que disseram em plenário", "Câmara dos Deputados e Senado Federal", "discursos/resumo.json", ("gerado_em",), "geracao", SEMANAL),
    ("votos_municipais", "Votações nominais nas câmaras municipais", "Câmaras municipais (SAPL)", "votos-municipais-indice.json", ("gerado_em",), "geracao", SEMANAL),
    ("votos_estaduais", "Votações nas assembleias", "Assembleias legislativas (SAPL e dados abertos da ALRN)", "votos/votos-estaduais.json", ("gerado_em",), "geracao", SEMANAL),
    ("vereadores", "Vereadores e presença em sessão", "Câmaras municipais (SAPL)", "vereadores.json", ("gerado_em",), "geracao", SEMANAL),
    ("mandatos_municipais", "Mandatos municipais (entradas e saídas)", "Câmaras municipais (SAPL)", "cadeiras-municipais.json", ("gerado_em",), "geracao", SEMANAL),
    ("municipios", "Municípios e câmaras", "IBGE e câmaras municipais", "municipal.json", ("gerado_em",), "geracao", MENSAL),
    ("eleitos", "Eleitos em 2024", "Tribunal Superior Eleitoral", "eleitos/resumo.json", ("gerado_em",), "geracao", ESTATICA),
]

# Sem eleição municipal por lei: o DF não tem municípios; Fernando de Noronha é distrito estadual.
SEM_ELEICAO_MUNICIPAL = {("DF", "Brasília"), ("PE", "Fernando de Noronha")}

CASA_DO_CADASTRO = {"cadastro_camara": ["camara"], "cadastro_senado": ["senado"]}


def _falhas_de_cadastro(cad):
    """Última falha registrada por casa, em cadeiras.json['mudancas'] (vem de dados/cadastros/mudancas.jsonl)."""
    out = {}
    for m in (cad or {}).get("mudancas") or []:
        if m.get("tipo") in ("falha_fonte", "alerta_tamanho") and _d(m.get("em")):
            if m["casa"] not in out or m["em"] > out[m["casa"]]["em"]:
                out[m["casa"]] = m
    return out


def _cadastro(fid, cad):
    """Para os cadastros: uma linha por casa, cada uma com a coleta boa e a última falha."""
    falhas = _falhas_de_cadastro(cad)
    casas = []
    if fid == "cadastro_assembleias":
        for k, a in sorted(((cad or {}).get("assembleias") or {}).items()):
            casas.append((k, a.get("casa", k), a.get("coletado_em")))
    else:
        for k in CASA_DO_CADASTRO[fid]:
            casas.append((k, k, (cad or {}).get(f"{k}_coletado_em") or (cad or {}).get("gerado_em")))
    det = []
    for k, nome, ok in casas:
        f = falhas.get(k)
        falhou = bool(f and (not ok or f["em"] > ok))
        det.append({"id": k, "nome": nome, "coleta_ok": ok, "ultima_falha": f and {"em": f["em"], "detalhe": f.get("detalhe") or f.get("tipo")},
                    "exibindo": "preservado" if falhou else "atual"})
    return det


def _plural(n, um, varios):
    return f"{n} {um if n == 1 else varios}"


def _motivo_bloqueio(prova: str) -> str:
    """A prova do bloqueio é técnica (nomes de função, caminhos); para o leitor, só o motivo em palavras."""
    m = []
    if "recaptcha" in prova.lower():
        m.append("a página da fonte exige reCAPTCHA")
    if "robots" in prova.lower():
        m.append("o robots.txt da fonte proíbe o caminho dos dados")
    if "login" in prova.lower():
        m.append("a fonte exige login")
    return " e ".join(m) or "a fonte não deixou ler"


NOME_INDICE = {"presenca": "presença", "votos": "votos nominais", "autoria": "autoria", "relatoria": "relatoria"}


def _indices(j):
    """Falhas e lacunas de um arquivo de dados/indices/: o que não foi lido, o que a fonte bloqueia."""
    falhas, lacunas = [], []
    pess = j.get("pessoas") or {}
    for k in ("presenca", "autoria", "relatoria", "votos"):
        n = sum(1 for p in pess.values() if (((p or {}).get(k) or {}).get("cobertura") or {}).get("meses_sem_leitura"))
        if n:
            falhas.append({"id": k, "texto": f"{_plural(n, 'pessoa', 'pessoas')} com meses de {NOME_INDICE[k]} que não puderam ser lidos; "
                                              "o número delas é o das planilhas lidas e pode ser menor que o real"})
    blq = {b.get("o_que"): b for b in j.get("bloqueios") or []}
    for b in blq.values():
        lacunas.append(f"{b.get('o_que')}: não coletado, porque {_motivo_bloqueio(str(b.get('prova') or ''))}"
                       + (f" (tentado em {b['quando']})" if b.get("quando") else ""))
    for k in j.get("nao_coletado") or []:
        nome = NOME_INDICE.get(k, k)
        if not any(nome.split()[0] in (o or "") for o in blq):
            lacunas.append(f"{nome}: ainda não coletado")
    lig = ((j.get("diagnostico") or {}).get("ligacao_com_problema")) or {}
    if lig:
        lacunas.append(f"{_plural(len(lig), 'deputado cuja planilha', 'deputados cujas planilhas')} não puderam ser "
                       "ligadas a uma ficha do Legis, por diferença de nome")
    m = j.get("medicoes") or {}
    reg = m.get("registro") or {}
    if reg.get("sem_registro"):
        lista = reg.get("sem_registro_lista") or []
        sem_dsf = sum(1 for x in lista if "ainda não publicado" in x)
        lacunas.append(f"{reg['sem_registro']} das {reg.get('sessoes_deliberativas_agenda')} sessões deliberativas sem a lista de "
                       f"comparecimento lida: {sem_dsf} ainda sem o Diário publicado e {reg['sem_registro'] - sem_dsf} com o Diário "
                       "publicado sem a lista legível")
    for k in ("falhas_relatoria", "falhas_autoria"):
        if m.get(k):
            falhas.append({"id": k, "texto": f"{_plural(len(m[k]), 'consulta', 'consultas')} de {k.split('_')[1]} que falharam"})
    if reg.get("diarios_com_erro"):
        falhas.append({"id": "diarios", "texto": f"{_plural(len(reg['diarios_com_erro']), 'Diário', 'Diários')} do Senado que não puderam ser lidos"})
    return falhas, lacunas


NOME_PARTE = {"comissoes": "comissões", "comissoes-cargos": "cargos em comissões", "presenca-comissoes": "presença em comissões",
              "ceaps": "cota de gastos do Senado", "carreira": "carreira", "viagens": "viagens", "produtividade": "produtividade", "emendas": "emendas"}


def _perfil(j):
    partes = [{"id": k, "nome": NOME_PARTE.get(k, k.replace("-", " ")), "coleta_ok": v} for k, v in sorted((j.get("gerado_em") or {}).items()) if _d(v)]
    np = j.get("nao_publicado") or {}
    lacunas = [str(v) for v in (np.values() if isinstance(np, dict) else np)]
    return partes, lacunas


def _assembleias(j):
    """Uma linha por assembleia: a data da lista (a própria, quando a casa veio do cadastro diário) e a situação."""
    ger = _d(j.get("gerado_em"))
    casas, falhas, lacunas = [], [], []
    div = []
    for c in j.get("casas") or []:
        st = c.get("status") or ""
        fora = "alcan" in st
        casas.append({"id": c.get("uf"), "nome": c.get("nome") or c.get("uf"), "coleta_ok": None if fora else (c.get("lista_coletada_em") or ger),
                      "ultima_falha": None, "exibindo": "atual"})
        if fora:
            falhas.append({"id": c.get("uf"), "texto": f"a lista da {c.get('nome') or c.get('uf')} não foi alcançada pela coleta e não está no Legis"})
        elif "diverg" in st:
            div.append(c.get("uf"))
    if div:
        lacunas.append(f"{_plural(len(div), 'assembleia', 'assembleias')} com lista diferente do número de cadeiras ({', '.join(div)}); "
                       "a página de cada uma explica")
    return casas, falhas, lacunas


def _extras(pasta: Path):
    """Fontes que dependem dos arquivos presentes: um arquivo de índices e um de perfil por casa, e as listas das assembleias."""
    out = []
    for p in sorted((pasta / "indices").glob("*.json")):
        if p.stem.endswith("-listas"):   # parte pesada do arquivo da casa (derivar_indices_leves.py), não é fonte própria
            continue
        j = _ler(pasta, f"indices/{p.name}") or {}
        out.append((f"indices_{p.stem}", f"Presença, faltas, autoria e relatoria: {j.get('nome_casa') or p.stem}", j.get("nome_casa") or p.stem,
                    f"indices/{p.name}", ("gerado_em",), "geracao", MANUAL))
    for p in sorted((pasta / "perfil").glob("*.json")):
        j = _ler(pasta, f"perfil/{p.name}") or {}
        out.append((f"perfil_{p.stem}", f"Comissões, carreira, viagens e produtividade: {j.get('nome_casa') or p.stem}", j.get("nome_casa") or p.stem,
                    f"perfil/{p.name}", None, "geracao", MANUAL))
    if (pasta / "estadual.json").exists():
        j = _ler(pasta, "estadual.json") or {}
        n = len(j.get("casas") or [])
        out.append(("assembleias_listas", f"Deputados estaduais: as listas das {n} assembleias", "Assembleias legislativas (site, SAPL ou dados abertos de cada uma)",
                    "estadual.json", ("gerado_em",), "geracao", MANUAL))
    return out


def _sha(p: Path):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def avaliar(pasta: Path, hoje: dt.date, publicado: dict | None = None):
    cad = _ler(pasta, "cadeiras.json")
    fontes = []
    for fid, nome, quem, arq, chaves, tipo, rot in FONTES + _extras(pasta):
        j = _ler(pasta, arq)
        cad_dias = PRAZO.get(rot, rot)
        if fid == "cadastro_assembleias" and isinstance(j, dict):
            nome = f"Deputados estaduais: {_plural(len(j.get('assembleias') or {}), 'assembleia', 'assembleias')} com a lista lida automaticamente"
        f = {"id": fid, "nome": nome, "fonte": quem, "arquivo": "dados/" + arq, "tipo_data": tipo, "cadencia_dias": cad_dias, "rotina": ROTINA[rot]}
        if j is None:
            f.update(estado="ausente", exibindo=None, data=None)
            fontes.append(f); continue
        if fid.startswith("cadastro_"):
            det = _cadastro(fid, j)
            f["casas"] = det
            boas = [c["coleta_ok"] for c in det if _d(c["coleta_ok"])]
            f["data"] = min(boas) if boas else None
            f["exibindo"] = "preservado" if any(c["exibindo"] == "preservado" for c in det) else "atual"
        else:
            f["data"] = _meta(j, *chaves) if chaves else None
            f["exibindo"] = "atual"
        if fid.startswith("indices_"):
            fp, lac = _indices(j)
            if fp:
                f["falhas_parciais"] = fp
            if lac:
                f["lacunas"] = lac
        if fid.startswith("perfil_"):
            f["partes"], lac = _perfil(j)
            f["data"] = min((x["coleta_ok"] for x in f["partes"]), default=None) or _meta(j, "derivado_em")
            if lac:
                f["lacunas"] = lac
        if fid == "assembleias_listas":
            f["casas"], fp, lac = _assembleias(j)
            if fp:
                f["falhas_parciais"] = fp
            if lac:
                f["lacunas"] = lac
        # falhas por casa nas votações das assembleias
        if fid == "votos_estaduais":
            ruins = {uf: c.get("status") for uf, c in (j.get("casas") or {}).items() if c.get("status") == "inacessivel"}
            if ruins:
                f["falhas_parciais"] = [{"id": uf, "status": s} for uf, s in sorted(ruins.items())]
        if fid == "votos_municipais":
            m = j.get("meta") or {}
            f["dados_ate"] = (m.get("janela") or {}).get("ate")
            ina = (m.get("contagens") or {}).get("inacessiveis_por_motivo") or {}
            if ina:
                f["falhas_parciais"] = [{"id": k, "status": v} for k, v in sorted(ina.items())]
        if fid == "discursos":
            pm = j.get("por_mes") or {}
            meses = sorted({x[1] for x in pm if isinstance(x, list) and len(x) > 1})
            if meses:
                f["dados_ate"] = meses[-1]
        # estado
        d = _d_brasilia(f["data"])
        f["idade_dias"] = (hoje - dt.date.fromisoformat(d)).days if d else None
        if f["exibindo"] == "preservado":
            f["estado"] = "falhou"
        elif not d:
            f["estado"] = "sem_data"
        elif cad_dias is not None and f["idade_dias"] > cad_dias:
            f["estado"] = "desatualizado"
        elif f.get("falhas_parciais"):
            f["estado"] = "falha_parcial"
        else:
            f["estado"] = "atual"
        # comparação com a versão publicada (tamanho por arquivo, que é o que a listagem dá)
        if publicado is not None:
            p = pasta / arq
            pub = publicado.get("dados/" + arq)
            f["na_publicacao"] = "ausente" if pub is None else ("igual" if pub == p.stat().st_size else "diferente")
        fontes.append(f)
    return fontes


def detectores(pasta: Path):
    """Erros conhecidos que o próprio dado mostra; cada um sai com a contagem atual e com o arquivo e o campo
    de onde a contagem sai (`arquivo`, `campo`), para a página ligar o número à prova."""
    out = []
    vr = _ler(pasta, "votos/resumo.json") or {}
    v = vr.get("verificacao") or {}
    if v.get("placar_diverge"):
        out.append({"id": "placar_municipal", "onde": "Votações nas câmaras municipais", "tipo": "inconsistencia_da_fonte",
                    "o_que": f"{v['placar_diverge']} votações em que o placar publicado pela câmara não bate com a soma dos votos individuais",
                    "n": v["placar_diverge"], "de": v.get("placar_conferido"), "estado": "aberto",
                    "como_aparece": "a votação mostra os dois números e o aviso de divergência",
                    "arquivo": "dados/votos/resumo.json", "campo": "verificacao.placar_diverge (de verificacao.placar_conferido)"})
    junc = vr.get("juncao") or {}
    # Definição: nomes (código do parlamentar no SAPL de cada câmara, contado uma vez por câmara) que votaram numa votação
    # nominal publicada e não estão na lista de vereadores do Legis daquela câmara, por isso aparecem sem ficha. São duas
    # partes de copiar_votos_municipais.py, somadas aqui: fora_da_lista (câmara com lista: votou e não está nela) e
    # fora_da_lista_camara_sem_lista (câmara que não publica lista de presença: ninguém dela tem ficha). Revisão de
    # 12/11/2026: a linha mostrava só a primeira parte (304 de 556).
    fl, fs = junc.get("fora_da_lista") or 0, junc.get("fora_da_lista_camara_sem_lista") or 0
    if fl or fs:
        ncs = len(junc.get("camaras_sem_lista") or [])
        partes = (f": {fl} em câmaras com lista (votaram e não estão nela) e {fs} em "
                  f"{ncs} {'câmara que não publica' if ncs == 1 else 'câmaras que não publicam'} lista de presença"
                  if fs else "")
        out.append({"id": "fora_da_lista", "onde": "Votações nas câmaras municipais", "tipo": "lacuna",
                    "o_que": f"{fl + fs} nomes que votaram e aparecem sem ficha, porque não estão na lista de vereadores do Legis para a câmara{partes}",
                    "n": fl + fs, "estado": "aberto", "como_aparece": "o voto aparece com o nome como a câmara escreveu, sem ficha",
                    "arquivo": "dados/votos/resumo.json",
                    "campo": "juncao.fora_da_lista + juncao.fora_da_lista_camara_sem_lista" if "fora_da_lista_camara_sem_lista" in junc else "juncao.fora_da_lista",
                    **({"detalhe": {"camara_com_lista": fl, "camara_sem_lista": fs}} if "fora_da_lista_camara_sem_lista" in junc else {})})
    ix = _ler(pasta, "votos-municipais-indice.json") or {}
    c = (ix.get("meta") or {}).get("contagens") or {}
    cap = (ix.get("meta") or {}).get("cap")
    if c.get("camaras_cap_atingido") and str(cap) not in ("0", "None"):
        out.append({"id": "limite_150", "onde": "Votações nas câmaras municipais", "tipo": "lacuna",
                    "o_que": f"{c['camaras_cap_atingido']} câmaras com só as {cap} votações nominais mais recentes da janela",
                    "n": c["camaras_cap_atingido"], "de": c.get("camaras_com_nominal"), "estado": "aberto",
                    "como_aparece": "a página da câmara diz que a lista foi cortada",
                    "arquivo": "dados/votos-municipais-indice.json", "campo": "meta.contagens.camaras_cap_atingido"})
    pe = _ler(pasta, "pecs.json") or {}
    for x in pe.get("conferencia") or []:
        out.append({"id": f"pec_{x['id']}", "onde": "PECs", "tipo": "registro_dividido",
                    "o_que": f"{x['pec']}: a situação publicada diz '{x['situacao']}', mas este registro não tem o evento de promulgação; a promulgação está no outro registro da mesma PEC",
                    "n": 1, "estado": "tratado", "como_aparece": "a página da PEC liga os dois registros",
                    "arquivo": "dados/pecs.json", "campo": "conferencia"})
    el = _ler(pasta, "eleitos/resumo.json") or {}
    for uf, m in el.get("municipios_sem_eleitos_no_arquivo") or []:
        if (uf, m) in SEM_ELEICAO_MUNICIPAL:
            continue
        out.append({"id": f"eleitos_{uf}_{m}", "onde": "Eleitos em 2024", "tipo": "a_conferir",
                    "o_que": f"{m} ({uf}) ficou sem eleito: não achamos o município no arquivo de candidatos de 2024 do TSE. "
                             "Pode ser falta no arquivo ou falha do nosso pareamento de nomes; ainda não conferido",
                    "n": 1, "estado": "aberto", "como_aparece": "o município aparece sem a lista de eleitos",
                    "arquivo": "dados/eleitos/resumo.json", "campo": "municipios_sem_eleitos_no_arquivo"})
    ds = _ler(pasta, "discursos/resumo.json") or {}
    pr = (ds.get("pronunciamentos") or {}).get("senado")
    sem = pr - (ds.get("senado_com_texto_integral") or 0) if pr else 0
    if sem > 0:
        out.append({"id": "senado_sem_texto", "onde": "O que disseram em plenário", "tipo": "lacuna",
                    "o_que": f"{sem} de {pr} pronunciamentos do Senado ainda sem o texto integral (só o resumo oficial)",
                    "n": sem, "de": pr, "estado": "aberto", "como_aparece": "o pronunciamento leva ao texto no site do Senado",
                    "arquivo": "dados/discursos/resumo.json", "campo": "pronunciamentos.senado menos senado_com_texto_integral"})
    pp = _ler(pasta, "proposicoes-2025-2026.json") or {}
    if pp and not (pp.get("meta") or {}).get("complemento_api"):
        out.append({"id": "proposicoes_sem_complemento", "onde": "Proposições de 2025 e 2026", "tipo": "lacuna",
                    "o_que": "as proposições desta atualização não foram conferidas contra a lista da API da Câmara; "
                             "as cadastradas com atraso (que os arquivos anuais não trazem) podem faltar",
                    "n": None, "estado": "aberto", "como_aparece": "a ficha do deputado pode mostrar menos proposições que o site da Câmara",
                    "arquivo": "dados/proposicoes-2025-2026.json", "campo": "meta.complemento_api (ausente)"})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("dados"); ap.add_argument("saida")
    ap.add_argument("--publicacoes", default="dados/portal/publicacoes.jsonl")
    ap.add_argument("--erros", default="dados/portal/erros-conhecidos.json")
    ap.add_argument("--hoje")
    ap.add_argument("--relato", help="endereço do serviço de relatos (portal/api), quando ligado")
    a = ap.parse_args(argv)
    hoje = dt.date.fromisoformat(a.hoje) if a.hoje else dt.datetime.now(BRASILIA).date()
    pasta = Path(a.dados)
    pubs = [json.loads(l) for l in open(a.publicacoes, encoding="utf-8") if l.strip()] if os.path.exists(a.publicacoes) else []
    ult = pubs[-1] if pubs else None
    fontes = avaliar(pasta, hoje, (ult or {}).get("arquivos"))
    curados = json.load(open(a.erros, encoding="utf-8")) if os.path.exists(a.erros) else []
    out = {
        "gerado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "hoje": hoje.isoformat(),
        "publicacao": ult and {k: v for k, v in ult.items() if k != "arquivos"},
        "fontes": fontes,
        "contagens": {e: sum(1 for f in fontes if f["estado"] == e) for e in ("atual", "falha_parcial", "desatualizado", "falhou", "sem_data", "ausente")},
        "erros_conhecidos": detectores(pasta) + curados,
        "reportar": {"ativo": True, "destino": a.relato.rstrip("/") + "/api/relato"} if a.relato else
                    {"ativo": False, "destino": None,
                     "pendente": "ligar o serviço de relatos (portal/api) e passar o endereço dele em --relato"},
        "regras": __doc__.split("Para cada fonte:")[1].strip(),
    }
    Path(a.saida).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out["contagens"], ensure_ascii=False), "| erros conhecidos:", len(out["erros_conhecidos"]))


if __name__ == "__main__":
    main()
