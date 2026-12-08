"""Monta votos-municipais.json (ou um arquivo por UF + indice) a partir de resultados/*.json."""
import json, os, sys, glob, collections, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import coletar

BASE = coletar.BASE
UF = {"11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP", "17": "TO", "21": "MA",
      "22": "PI", "23": "CE", "24": "RN", "25": "PB", "26": "PE", "27": "AL", "28": "SE", "29": "BA",
      "31": "MG", "32": "ES", "33": "RJ", "35": "SP", "41": "PR", "42": "SC", "43": "RS", "50": "MS",
      "51": "MT", "52": "GO", "53": "DF"}


def uf_de(ibge: str) -> str:
    """Câmara municipal: UF pelo código IBGE; assembleia: id "AL-<UF>" (mesma coleta, casa estadual)."""
    return ibge[3:] if ibge.startswith("AL-") else UF[ibge[:2]]
LIMITE = 12 * 1024 * 1024

REGRA = ("Votação nominal = registro de votação (RegistroVotacao, API do SAPL) com pelo menos um voto "
         "individual (VotoParlamentar). Janela: votações de sessões plenárias com data_inicio entre "
         f"{coletar.DESDE} e {coletar.HOJE} (data da sessão a que pertence o item da ordem do dia ou do expediente "
         "votado). Só sessões do plenário: ficam fora as votações em 'sessões plenárias' cujo tipo (TipoSessaoPlenaria) "
         "indica reunião de comissão, CPI, audiência pública, seminário/fórum/conferência, parlamento mirim/jovem, teste ou treinamento "
         "(regex em coletar.py: NAO_PLENARIA; 'Reunião' só conta como plenário quando qualificada como ordinária, "
         "extraordinária, especial, solene etc.); essas exclusões não contam para o cap e são listadas por câmara. "
         + "Ficam fora também as votações de teste ou treinamento do sistema, pela ementa (lista fechada em coletar.py: "
         "MARCAS_TESTE), listadas em meta.exclusoes_teste. "
         + ("Por câmara, as votações nominais da janela que o Legis leu; quando ele viu mais votos ou votações do que "
            "publica (teto de páginas, erro ou registro não devolvido pelo servidor), a câmara sai com incompleta = true "
            "e as datas da votação mais antiga e da mais recente publicadas. " if coletar.CAP >= 10**6 else
            "Por câmara, no máximo as {cap} votações nominais mais recentes por ordem de registro "
            "(id decrescente dos votos individuais); cap_atingido = havia mais votações nominais na janela. ") +
         "Tipo da votação (tipo_votacao do SAPL): 2 nominal, 1 simbólica, 3 secreta, 4 leitura. Só a nominal entra "
         "na contagem de votações nominais e de votos. Votação secreta sai com o resultado e os totais publicados e "
         "sem nenhum voto individual, mesmo que a câmara os tenha lançado. Simbólica e leitura com voto lançado saem "
         "com os votos, marcadas pelo tipo, fora da contagem de nominais. "
         "Voto: o texto exatamente como o SAPL publica (Sim, Não, Abstenção, Não Votou, ...); 'votos' conta só Sim, "
         "Não, Abstenção e Abster, e 'registros_de_voto' conta também Não Votou e Ausente. "
         "Simbólicas (registro sem nenhum voto individual) só são contadas, não listadas, e a contagem usa a "
         "data de registro (data_hora) do registro de votação a partir de 'simbolicas_desde', não a data da "
         "sessão. Totais (sim, nao, abstencoes) = os números publicados no próprio registro de votação. "
         "Câmaras = as que estão com status ok no arquivo de câmaras da coleta (VEREADORES_JSON).").replace("{cap}", str(coletar.CAP))


import re, importlib.util
# Dado pessoal em ementa: a mesma máscara da passada final do portal (portal/gerador/limpar_pessoais.py: CPF em
# qualquer grafia com dígito verificador, RG civil, telefone com DDD ou depois de palavra de contato, e-mail, data de
# nascimento). Importada, não copiada: os padrões antigos daqui deixavam passar grafias que a passada final pegava.
_LP = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "portal", "gerador", "limpar_pessoais.py"))
_spec = importlib.util.spec_from_file_location("limpar_pessoais", _LP)
limpar_pessoais = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(limpar_pessoais)
ROTULOS = {"cpf": "[CPF omitido]", "rg": "[RG omitido]", "telefone": "[telefone omitido]", "email": "[e-mail omitido]",
           "nascimento": "[data omitida]"}
MASCARADOS = collections.Counter()


def mascarar(t):
    if not isinstance(t, str):
        return t
    cont = collections.Counter()
    t = limpar_pessoais.limpar_texto(t, cont)
    for k, n in cont.items():
        if n:
            MASCARADOS[ROTULOS.get(k, k)] += n
    return t


def _mat_txt(m):
    m = m or {}
    return f"{m.get('sigla')} {m.get('numero')}/{m.get('ano')}" if m.get("sigla") else "matéria sem identificação"


def pos_filtro(r):
    """Aplica a regra de sessao do plenario vigente (coletar.e_plenaria) aos resultados ja coletados:
    remove votacoes cujo tipo de sessao a regra final exclui (ex.: siglas de comissao) e as votacoes de teste ou
    treinamento do sistema (coletar.e_teste, lista fechada de marcas na ementa), registradas em excluidas_teste."""
    vs = r.get("votacoes") or []
    teste = [(v, coletar.e_teste((v.get("materia") or {}).get("ementa"))) for v in vs]
    teste = [(v, mo) for v, mo in teste if mo]
    if teste:
        tids = {v["id"] for v, _ in teste}
        r = dict(r)
        r["excluidas_teste"] = [{"id": v["id"], "motivo": mo, "materia": _mat_txt(v.get("materia")),
                                 "ementa": (v.get("materia") or {}).get("ementa")} for v, mo in teste]
        r["votacoes"] = [v for v in vs if v["id"] not in tids]
        r["votos"] = [x for x in r.get("votos") or [] if x[0] not in tids]
        r["valores_voto"] = dict(collections.Counter(x[2] for x in r["votos"]))
        pids = {x[1] for x in r["votos"]}
        r["parlamentares_fora_da_lista"] = [p for p in r.get("parlamentares_fora_da_lista") or [] if p["id"] in pids]
        r["n_votacoes_nominais"] = len(r["votacoes"])
        r["notas"] = (r.get("notas") or []) + [f"{len(tids)} votações de teste ou treinamento do sistema retiradas (ementa)"]
        if not r["votacoes"]:
            r["status"] = "so_simbolicas" if r.get("n_registros_desde") else "sem_nominal_na_janela"
        vs = r["votacoes"]
    fora = [v for v in vs if not coletar.e_plenaria(v.get("tipo_sessao"))]
    if not fora:
        return r
    ids = {v["id"] for v in fora}
    r = dict(r)
    r["votacoes"] = [v for v in vs if v["id"] not in ids]
    r["votos"] = [x for x in r["votos"] if x[0] not in ids]
    r["valores_voto"] = dict(collections.Counter(x[2] for x in r["votos"]))
    pids = {x[1] for x in r["votos"]}
    r["parlamentares_fora_da_lista"] = [p for p in r.get("parlamentares_fora_da_lista") or [] if p["id"] in pids]
    r["excluidas_sessao_nao_plenaria"] = sorted(set(r.get("excluidas_sessao_nao_plenaria") or []) | ids)
    r["tipos_sessao_excluidos"] = sorted(set(r.get("tipos_sessao_excluidos") or []) | {v.get("tipo_sessao") for v in fora})
    r["n_votacoes_nominais"] = len(r["votacoes"])
    r["notas"] = (r.get("notas") or []) + [f"pós-filtro de tipo de sessão removeu {len(ids)} votações já coletadas"
                                            + ("; com o cap atingido, a câmara fica com menos de "
                                               f"{coletar.CAP} votações publicadas" if r.get("cap_atingido") else "")]
    if not r["votacoes"]:
        r["status"] = "so_simbolicas" if r.get("n_registros_desde") else "sem_nominal_na_janela"
    return r


# Controles do filtro de data feitos depois da coleta (controle_data.py), por host: usados quando o resultado não traz
# o seu (coletas anteriores a 12/11/2026, quando o controle entrou no coletor)
CONTROLES_DATA = {}


def carregar_controles(caminho=None):
    caminho = caminho or os.environ.get("CONTROLE_FILTRO_DATA") or os.path.join(BASE, "controle-filtro-data.json")
    CONTROLES_DATA.clear()
    if os.path.exists(caminho):
        CONTROLES_DATA.update(json.load(open(caminho, encoding="utf-8")).get("hosts") or {})
    return CONTROLES_DATA


def filtro_data(r):
    """O total de votos da API (votos_total_api) é mesmo "desde DESDE"? (Franca dá
    53.198 com data_hora__gte=2025-02-01 e com 2030-01-01; o servidor ignora o filtro.) Devolve (estado, prova):
      ignorado              o controle com data no futuro deu o mesmo total, ou a leitura achou voto de antes da janela
      aplicado              o controle com data no futuro deu 0
      conferido_pela_leitura sem controle, mas a leitura foi até o começo da janela sem achar voto de antes dela
      nao_verificado        nenhuma das provas acima (a leitura parou antes e não há controle)."""
    c = r.get("controle_filtro_data") or CONTROLES_DATA.get(r.get("host")) or {}
    notas = r.get("notas") or []
    if c.get("resultado") == "ignorado":
        return "ignorado", "controle_data_futura"
    if any(n.startswith("votos: filtro data_hora__gte nao aplicado") for n in notas):
        return "ignorado", "voto_anterior_a_janela_na_leitura"
    if c.get("resultado") == "aplicado":
        return "aplicado", "controle_data_futura"
    tot, lidos = r.get("votos_total_api"), r.get("votos_lidos")
    # leitura até o começo e o total batendo com o que foi lido (folga para votos lançados durante a leitura)
    bate = lidos is None or tot is None or tot <= lidos * 1.05 + 100
    if tot is not None and bate and (r.get("leitura_alcancou_inicio_da_janela") or (
            not r.get("cap_atingido") and not r.get("limite_paginas") and not r.get("votos_incompleto")
            and r.get("status") != "inacessivel")):
        return "conferido_pela_leitura", "leitura_ate_o_comeco_da_janela"
    return "nao_verificado", None


def leitura_ate_o_comeco(r):
    """A leitura dos votos chegou ao começo da janela (contagem dos lidos com data cobre a janela toda)? Coletas de antes
    da revisão não têm a marca; nelas vale a nota da página toda anterior à janela ou a leitura sem corte."""
    if r.get("leitura_alcancou_inicio_da_janela"):
        return True
    if any("toda anterior a" in n for n in r.get("notas") or []):
        return True
    return not (r.get("cap_atingido") or r.get("limite_paginas") or r.get("votos_incompleto")) and r.get("votos_lidos") is not None


def simbolicas_confiaveis(r):
    """Servidor que ignora o filtro de data em votoparlamentar e cujo registrovotacao não teve controle próprio:
    a contagem de simbólicas (total de registros "desde") pode ser a da história inteira; não sai."""
    if filtro_data(r)[0] != "ignorado":
        return True
    return (r.get("controle_filtro_data_registros") or {}).get("resultado") == "aplicado"


def resumo_camara(r):
    """Completude e período do que é publicado de uma câmara. incompleta = há votos ou votações
    da janela que o Legis viu existir e não publica: a leitura dos votos parou num teto de páginas ou num erro, ou o
    servidor não devolveu o registro (placar, matéria, sessão) de votações nominais vistas."""
    datas = sorted(v["data"] for v in r.get("votacoes") or [] if v.get("data"))
    mot = []
    if r.get("limite_paginas"):
        mot.append("limite_paginas")
    if r.get("votos_incompleto"):
        mot.append("votos_incompleto")
    if r.get("sem_registro"):
        mot.append("registros_nao_devolvidos")
    fd, fd_prova = filtro_data(r)
    tot = r.get("votos_total_api")
    out = {"incompleta": bool(mot), "motivos_incompleta": mot,
           "votacao_mais_antiga": datas[0] if datas else None, "votacao_mais_recente": datas[-1] if datas else None,
           # o total da API só sai como "desde o começo da janela" quando o filtro de data foi provado
           "votos_total_api": tot if fd in ("aplicado", "conferido_pela_leitura") else None,
           "filtro_data": fd, "filtro_data_prova": fd_prova,
           "votos_total_sistema": tot if fd == "ignorado" else None,
           "votos_janela_contados": (r.get("votos_lidos") if fd == "ignorado" and leitura_ate_o_comeco(r) else None),
           "votos_lidos": r.get("votos_lidos"),
           "votos_publicados": sum((r.get("valores_voto") or {}).values()),
           "votacoes_sem_registro": len(r.get("sem_registro") or []),
           # cada câmara é lida num momento; votação lançada depois da leitura (Pio XII e Pugmil,
           # 11/11/2026) não está aqui. A página diz até quando a câmara foi lida.
           "coletado_em": r.get("coletado_em"), "ate_coleta": r.get("ate")}
    if r.get("status") == "sem_nominal_na_janela":
        com = len(r.get("excluidas_sessao_nao_plenaria") or [])
        fj = len(r.get("fora_da_janela_por_data_da_sessao") or [])
        out["motivo_sem_nominal"] = ("comissao_e_fora_da_janela" if com and fj else "comissao" if com
                                     else "fora_da_janela" if fj else "nenhuma_votacao_vista")
    return out


# tipo_votacao do SAPL, com os mesmos códigos de legis/conferencia_sapl.py
TIPO_SIMBOLICA, TIPO_NOMINAL, TIPO_SECRETA, TIPO_LEITURA = 1, 2, 3, 4
VOTOS_DADOS = {"Sim", "Não", "Abstenção", "Abster"}


def e_nominal(v) -> bool:
    """Votação nominal: tipo 2, ou sem tipo informado (sistemas antigos não preenchem o campo)."""
    return v.get("tipo_votacao") in (TIPO_NOMINAL, None)


def votos_publicaveis(v, votos):
    """Voto individual de votação secreta nunca é publicado, mesmo que a câmara o tenha lançado."""
    return [] if v.get("tipo_votacao") == TIPO_SECRETA else votos


def contar_votacoes(votacoes) -> dict:
    nom = [v for v in votacoes if e_nominal(v)]
    regs = [x[1] for v in nom for x in v["votos"]]
    return {"votacoes_nominais": len(nom),
            "registros_de_voto": len(regs),
            "votos": sum(1 for x in regs if x in VOTOS_DADOS),
            "votacoes_secretas_sem_voto": sum(1 for v in votacoes if v.get("tipo_votacao") == TIPO_SECRETA),
            "votacoes_simbolicas_com_voto": sum(1 for v in votacoes if v.get("tipo_votacao") == TIPO_SIMBOLICA),
            "votacoes_leitura_com_voto": sum(1 for v in votacoes if v.get("tipo_votacao") == TIPO_LEITURA)}


def main():
    carregar_controles()
    ver = json.load(open(coletar.VER))
    cams = [c for c in ver["camaras"] if c.get("status") == "ok"]
    rs = {}
    for c in cams:
        p = os.path.join(coletar.RES, c["host"] + ".json")
        rs[c["host"]] = pos_filtro(json.load(open(p))) if os.path.exists(p) else None
    camaras, votacoes, fora = [], [], []
    vals = collections.Counter()
    tipos = collections.Counter()
    st = collections.Counter()
    mot = collections.Counter()
    testes = []
    for c in sorted(cams, key=lambda c: c["ibge"]):
        r = rs[c["host"]]
        if r is None:
            camaras.append({"ibge": c["ibge"], "uf": uf_de(c["ibge"]), "host": c["host"],
                            "status": "nao_coletada", "n_votacoes_nominais": None, "n_simbolicas": None,
                            "cap_atingido": None,
                            "motivo": "coleta encerrada por tempo antes de concluir esta câmara (host lento: "
                                      "60 s por requisição e filtro id__in ignorado em parte das consultas)"})
            st["nao_coletada"] += 1
            continue
        st[r["status"]] += 1
        if r["status"] == "inacessivel":
            mot[r.get("motivo")] += 1
        cm = {"ibge": c["ibge"], "uf": uf_de(c["ibge"]), "host": c["host"], "status": r["status"],
              "n_votacoes_nominais": r.get("n_votacoes_nominais"),
              "n_simbolicas": r.get("n_simbolicas") if simbolicas_confiaveis(r) else None,
              "simbolicas_desde": r.get("simbolicas_desde"),
              "cap_atingido": r.get("cap_atingido"), "valores_voto": r.get("valores_voto") or {}}
        if r.get("motivo"):
            cm["motivo"] = r["motivo"]
        extras = {k: len(r[k]) for k in ("sem_registro", "sem_sessao_identificada",
                                         "fora_da_janela_por_data_da_sessao",
                                         "excluidas_sessao_nao_plenaria") if r.get(k)}
        if extras:
            cm["descartadas"] = extras
        if r.get("tipos_sessao_excluidos"):
            cm["tipos_sessao_excluidos"] = r["tipos_sessao_excluidos"]
        cm.update(resumo_camara(r))
        if r.get("excluidas_teste"):
            cm["excluidas_teste"] = r["excluidas_teste"]
            testes.extend(dict(x, c=c["ibge"]) for x in r["excluidas_teste"])
        if r.get("notas"):
            cm["notas"] = r["notas"]
        camaras.append(cm)
        vals.update(r.get("valores_voto") or {})
        por = collections.defaultdict(list)
        for v, pid, voto in r.get("votos") or []:
            por[v].append([pid, voto])
        for v in r.get("votacoes") or []:
            tipos[str(v.get("tipo_votacao"))] += 1
            m = v["materia"]
            votacoes.append({"id": v["id"], "c": v["c"], "data": v["data"], "s": v["s"],
                             "tipo_sessao": v.get("tipo_sessao"),
                             "tipo_votacao": v.get("tipo_votacao"),
                             "materia": {"id": m["id"], "sigla": m["sigla"], "numero": m["numero"],
                                         "ano": m["ano"], "ementa": mascarar(m["ementa"]), "u": m["u"]},
                             "resultado": v["resultado"], "totais": v["totais"], "u": v["u"],
                             "votos": votos_publicaveis(v, por[v["id"]])})
        for p in r.get("parlamentares_fora_da_lista") or []:
            fora.append({"c": p["c"], "id": p["id"], "n": p["n"], "em_lista": False})
    conta = contar_votacoes(votacoes)
    meta = {
        "regra": REGRA,
        "janela": {"desde": coletar.DESDE, "ate": coletar.HOJE},
        "cap": coletar.CAP,
        "gerado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "fonte": "API REST do SAPL de cada câmara: /api/sessao/votoparlamentar/, /api/sessao/registrovotacao/, "
                 "/api/sessao/ordemdia/, /api/sessao/expedientemateria/, /api/sessao/sessaoplenaria/, "
                 "/api/materia/materialegislativa/, /api/materia/tipomaterialegislativa/, "
                 "/api/sessao/tiporesultadovotacao/, /api/parlamentares/parlamentar/",
        "contagens": {"camaras": len(cams), "por_status": dict(st), "inacessiveis_por_motivo": dict(mot),
                      "camaras_com_nominal": st.get("ok", 0),
                      "camaras_cap_atingido": sum(1 for x in camaras if x.get("cap_atingido")),
                      # câmaras em que o Legis publica menos do que viu existir na janela
                      "camaras_incompletas": sum(1 for x in camaras if x.get("incompleta")),
                      "camaras_incompletas_com_nominal": sum(1 for x in camaras if x.get("incompleta") and x["status"] == "ok"),
                      "camaras_limite_paginas": sum(1 for x in camaras if "limite_paginas" in (x.get("motivos_incompleta") or [])),
                      "camaras_registros_nao_devolvidos": sum(1 for x in camaras if "registros_nao_devolvidos" in (x.get("motivos_incompleta") or [])),
                      "votacoes_sem_registro": sum(x.get("votacoes_sem_registro") or 0 for x in camaras),
                      "votacoes_teste_excluidas": len(testes),
                      # câmaras cujo sistema ignora o filtro de data (total da API = história inteira) e as
                      # que nem o controle nem a leitura conferiram
                      "camaras_filtro_data_ignorado": sum(1 for x in camaras if x.get("filtro_data") == "ignorado"),
                      "camaras_filtro_data_nao_verificado": sum(1 for x in camaras if x.get("filtro_data") == "nao_verificado"
                                                                and x.get("status") != "inacessivel"),
                      **conta, "votos_individuais": conta["registros_de_voto"],
                      "simbolicas_contadas": sum(x["n_simbolicas"] or 0 for x in camaras),
                      "parlamentares_fora_da_lista": len(fora)},
        "valores_voto": dict(vals.most_common()),
        "mascaramento_ementas": dict(MASCARADOS) or {},
        "mascaramento_regra": "dado pessoal dentro de ementas, pela máscara de portal/gerador/limpar_pessoais.py: CPF (com "
                              "dígito verificador), RG civil, telefone, e-mail e data de nascimento viram [CPF omitido], "
                              "[RG omitido], [telefone omitido], [e-mail omitido], [data omitida]",
        "tipo_votacao_codigos": dict(tipos.most_common()),
        "exclusoes_teste": {"regra": "votação cuja ementa traz marca explícita de teste ou treinamento do sistema "
                                     "(lista fechada em coletar.py, MARCAS_TESTE); a votação sai da publicação e fica listada aqui",
                            "marcas": [m for m, _ in coletar.MARCAS_TESTE], "votacoes": testes},
        "limite_paginas_votos": coletar.MAX_PAG_VOTOS or None,
        "campos": {
            "votacoes[].id": "id do registro de votação no SAPL da câmara (único só dentro da câmara; chave = c + id)",
            "votacoes[].c": "código IBGE do município",
            "votacoes[].data": "data da sessão plenária",
            "votacoes[].s": "id da sessão plenária no SAPL",
            "votacoes[].tipo_sessao": "nome do tipo da sessão no SAPL",
            "votacoes[].tipo_votacao": "código tipo_votacao do item da pauta, como o SAPL devolve",
            "votacoes[].totais": "sim/nao/abstencoes publicados no registro de votação",
            "votacoes[].u": "página pública de resumo da sessão (https://<host>/sessao/<s>/resumo)",
            "votacoes[].votos": "[parlamentar_id, voto como publicado]",
            "materia.u": "https://<host>/materia/<id>",
            "camaras[].n_simbolicas": "registros de votação sem voto individual com data de registro >= simbolicas_desde",
            "camaras[].incompleta": "true = o Legis viu na janela mais votos ou votações do que publica (motivos_incompleta)",
            "camaras[].motivos_incompleta": "limite_paginas (leitura dos votos parou num teto de páginas), votos_incompleto "
                                            "(erro numa página de votos), registros_nao_devolvidos (votações nominais vistas "
                                            "sem o registro de votação: placar, matéria e sessão)",
            "camaras[].votacao_mais_antiga": "data da sessão da votação publicada mais antiga (e mais_recente, a mais nova)",
            "camaras[].votos_total_api": "votos individuais com data de registro na janela, segundo a paginação da API; "
                                         "só preenchido quando filtro_data é aplicado ou conferido_pela_leitura",
            "camaras[].filtro_data": "o servidor aplica o filtro data_hora__gte? aplicado (a mesma contagem com data no "
                                     "futuro deu 0), ignorado (deu o mesmo total, ou a leitura achou voto de antes da janela), "
                                     "conferido_pela_leitura (a leitura foi até o começo da janela) ou nao_verificado",
            "camaras[].votos_total_sistema": "só com filtro_data ignorado: o total da API, que é o da história inteira do sistema",
            "camaras[].votos_janela_contados": "só com filtro_data ignorado: votos com data de registro na janela, contados um a "
                                               "um na leitura (quando ela chegou ao começo da janela)",
            "camaras[].votos_lidos": "votos individuais que o Legis leu (antes de filtrar sessão e janela)",
            "camaras[].votos_publicados": "votos individuais publicados no portal para a câmara",
            "camaras[].votacoes_sem_registro": "votações nominais vistas e não publicadas porque o registro não veio",
            "camaras[].motivo_sem_nominal": "só em sem_nominal_na_janela: comissao, fora_da_janela (sessão antes da janela) ou os dois",
            "camaras[].coletado_em": "momento (UTC) em que o Legis leu a câmara; votos lançados depois não estão no arquivo",
            "camaras[].ate_coleta": "data final da janela usada na leitura desta câmara",
            "camaras[].excluidas_teste": "votações de teste ou treinamento retiradas: id, motivo, matéria, ementa",
        },
    }
    pr = {"encerrado_em": meta["gerado_em"], "alvo": len(cams), "concluidos": len(cams) - st.get("nao_coletada", 0),
          "por_status": dict(st), "nao_coletadas": [x["host"] for x in camaras if x["status"] == "nao_coletada"],
          "votacoes_nominais": conta["votacoes_nominais"], "votos_individuais": conta["registros_de_voto"],
          "nota": "coleta encerrada; saída final em votos-municipais*.json"}
    json.dump(pr, open(os.path.join(BASE, "progresso.json"), "w"), ensure_ascii=False, indent=1)
    out_all = {"meta": meta, "camaras": camaras, "votacoes": votacoes, "parlamentares_fora_da_lista": fora}
    s = json.dumps(out_all, ensure_ascii=False, separators=(",", ":"))
    for f in glob.glob(os.path.join(BASE, "votos-municipais*.json")):
        os.remove(f)
    if len(s.encode()) <= LIMITE:
        open(os.path.join(BASE, "votos-municipais.json"), "w").write(s)
        print("um arquivo", len(s.encode()))
        return
    ufs = sorted({x["uf"] for x in camaras})
    idx = {"meta": dict(meta, divisao="um arquivo por UF: votos-municipais-<UF>.json"), "arquivos": []}
    for uf in ufs:
        cs = [x for x in camaras if x["uf"] == uf]
        ib = {x["ibge"] for x in cs}
        vs = [v for v in votacoes if v["c"] in ib]
        fs = [p for p in fora if p["c"] in ib]
        o = {"meta": {"uf": uf, "regra": meta["regra"], "janela": meta["janela"], "cap": meta["cap"],
                      "gerado_em": meta["gerado_em"], "indice": "votos-municipais-indice.json"},
             "camaras": cs, "votacoes": vs, "parlamentares_fora_da_lista": fs}
        fn = f"votos-municipais-{uf}.json"
        b = json.dumps(o, ensure_ascii=False, separators=(",", ":"))
        open(os.path.join(BASE, fn), "w").write(b)
        idx["arquivos"].append({"uf": uf, "arquivo": fn, "bytes": len(b.encode()), "camaras": len(cs),
                                "votacoes": len(vs), "votos": sum(len(v["votos"]) for v in vs)})
    idx["camaras"] = camaras
    open(os.path.join(BASE, "votos-municipais-indice.json"), "w").write(
        json.dumps(idx, ensure_ascii=False, separators=(",", ":")))
    print("dividido por UF", len(ufs), "total", len(s.encode()))


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.epilog = "Pasta de trabalho: VOTOS_MUNICIPAIS_DIR (padrão dados/votos-municipais)."
    ap.parse_args()
    main()
