#!/usr/bin/env python3
"""O caminho de cada PEC na Câmara: marcos lidos da tramitação oficial, com regra fixa (docs/verificacoes.md).

Uso: trilha.py <pasta da coleta (pecs.jsonl ou cache/)> <saida pecs.json> [<pasta da coleta do Senado>]

Com a pasta do Senado (cache/processo/<id>.json, de /dadosabertos/processo/{id}), cada PEC ligada por identificador
oficial ganha as etapas do Senado (CCJ, 1º e 2º turno no Plenário); ver o bloco "Senado Federal" abaixo.

A tramitação muda de forma com o tempo. Antes de 2000 quase todo registro vem com código 5 e descrição "Não Informado",
e o que aconteceu está só no texto, em maiúsculas ("APROVAÇÃO UNANIME DO PARECER DO RELATOR ... PELA ADMISSIBILIDADE");
a comissão especial tem a sigla genérica CESP. De 2000 a ~2018 a aprovação de parecer usa o código 240 "Aprovação";
depois, o 336. Por isso as regras leem o texto do registro, e o código só onde ele basta. Ver docs/verificacoes.md, "Desvios e
correções (12/11/2026)".

Marcos (a data é a do primeiro evento que casa com a regra; o texto oficial do evento vai junto como prova):
  apresentada               código 100, ou texto "Apresentação (e leitura) da Proposta/PEC"; sem nenhum dos dois, a
                            dataApresentacao da ficha, com "fonte": "ficha"
  apensada                  código 129 "Despacho de Apensação" -> a principal sai do despacho ("Apense-se à(ao) PEC-221/2019")
  ccjc_admitida / ccjc_inadmitida
                            órgão CCJ* com código 336 ou texto "Aprovado/Aprovação (unânime) do Parecer" (ou, no Plenário,
                            "Aprovado o Parecer ... da Comissão de Constituição e Justiça"); o sentido é a conclusão do
                            próprio texto ou, se ele não diz, do último parecer do relator (322/328), e vale a conclusão
                            que se refere a esta PEC ("desta", ou o número dela), não a das apensadas
  comissao_especial         primeiro evento na comissão especial desta PEC: órgão "PEC<num><aa>" com o número dela (ou
                            que cite o número dela no texto), ou "CESP" (antes de 2003, sem número)
  comissao_de_outra         evento na comissão especial de outra PEC (em geral a principal); fica no registro, mas não é
                            etapa desta PEC
  comissao_especial_aprovada  comissão especial desta PEC, código 336 ou texto de aprovação do parecer (não a redação
                            para o segundo turno)
  plenario_1turno / plenario_2turno
                            PLEN, texto de aprovação da proposta/substitutivo/emenda aglutinativa com o turno na mesma
                            frase ou na abertura do registro ("VOTAÇÃO EM SEGUNDO TURNO. ... APROVAÇÃO DO PROJETO");
                            não conta "conclui pela aprovação" (parecer), registro de prejudicialidade, nem a frase que
                            cita o número de outra PEC; placar "Sim: N; Não: M" (ou "SIM-N; NÃO-M") do trecho da aprovação
  enviada_senado            "Remessa ao Senado Federal", "vai ao Senado Federal" ou "Despacho ao Senado Federal", salvo
                            quando o texto cita só outra PEC
  promulgada                código 251, ou texto "Transformad[ao] na Emenda Constitucional", "PROMULGADA. EMENDA
                            CONSTITUCIONAL Nº" (aviso do Senado copiado na tramitação) ou "autógrafo ... da Emenda
                            Constitucional"; número da Emenda do texto (ano de dois dígitos vira quatro); se o texto diz
                            "Promulgada em dd/mm/aaaa", essa é a data, e a do registro vai em "d_registro"
  prejudicada               código 435 "Declaração de Prejudicialidade"; ou PLEN/MESA com texto que começa por
                            "Declarada prejudicada" / "Prejudicada pela/em face/face/por"; ou PLEN 1240 "Matéria...".
                            Não conta o texto que fala da PEC "apensada a esta"
  arquivada / desarquivada  descrição "Arquivamento" / "Desarquivamento", ou texto que começa por "Arquivad[ao]" /
                            "Desarquivad[ao]" (a última vale para o estado atual)

Conferência C1 (fonte independente da leitura de códigos): "promulgada" pela regra × situação atual publicada pela
Câmara "Transformado em Norma Jurídica". Divergência sai em "conferencia", com "tipo" e "explicacao" tirados dos
próprios registros ("sem_explicacao" se não houver). Registros com o mesmo número (a PEC que volta do Senado como
substitutivo ganha outro registro) ficam ligados em "outros_registros"; registros que viraram a mesma Emenda (a PEC da
Câmara que volta como PEC do Senado com outro número), em "mesma_emenda".

Estado final ("fim"; ver estado_final): a situação oficial mais recente entre a Câmara (statusProposicao) e cada processo
do Senado ligado à PEC (situacaoAtual, dataSituacaoAtual). Se ela encerra a PEC (promulgada, rejeitada, arquivada,
prejudicada, retirada, devolvida), esse é o estado final, com a casa, o texto oficial, a data e o link; "Em andamento" só
quando nenhuma casa a encerrou. A trilha da Câmara sozinha não basta: quando o Senado rejeita uma PEC, a tramitação da
Câmara não registra nada.
"""
import argparse
import collections, json, re, sys
from pathlib import Path

ORDEM = ["apresentada", "ccjc_admitida", "comissao_especial", "comissao_especial_aprovada", "plenario_1turno",
         "plenario_2turno", "enviada_senado", "promulgada"]
ROTULO = {"apresentada": "Apresentada", "apensada": "Apensada a outra PEC", "ccjc_admitida": "CCJ: admitida",
          "ccjc_inadmitida": "CCJ: inadmitida", "comissao_especial": "Comissão especial instalada",
          "comissao_especial_aprovada": "Comissão especial: parecer aprovado", "plenario_1turno": "Plenário: aprovada em 1º turno",
          "plenario_2turno": "Plenário: aprovada em 2º turno", "enviada_senado": "Enviada ao Senado",
          "promulgada": "Promulgada como Emenda Constitucional", "prejudicada": "Declarada prejudicada",
          "comissao_de_outra": "Na comissão especial de outra PEC",
          "arquivada": "Arquivada", "desarquivada": "Desarquivada"}
ORG_PEC = re.compile(r"^PEC(\d+)")
ORG_CESP = re.compile(r"^CESP")          # comissão especial antes de 2003: sigla genérica, sem o número da PEC
ORG_CCJ = re.compile(r"^CCJ")            # CCJC; CCJR e variantes nos registros antigos
# "Aprovado o Parecer", "Aprovado por Unanimidade o Parecer", "APROVAÇÃO UNANIME DO PARECER DO RELATOR" (antes de 2000,
# código 5 "Não Informado"; de 2000 a ~2018, código 240 "Aprovação"; depois, código 336 "Aprovação do Parecer")
APROV_PARECER = re.compile(r"\bAprova(?:d[oa]|[çc][ãa]o)\b\s*,?(?:\s*(?:un[aâ]nime|por\s+unanimidade|unanimemente)\s*,?)?\s*(?:d?o\s+)?Parecer\b", re.I)
# parecer da CCJ proferido e votado no próprio Plenário (sessões remotas de 2020-2021)
CCJ_EM_PLENARIO = re.compile(r"Aprovad[oa]s?\s+(?:os?\s+)?Parecer(?:es)?\b[^.;]{0,80}?Comiss[ãa]o\s+de\s+Constitui[çc][ãa]o\s+e\s+Justi[çc]a", re.I)
REDACAO_2T = re.compile(r"reda[çc][ãa]o\s+(?:do\s+vencido\s+)?para\s+(?:a\s+)?(?:aprecia[çc][ãa]o\s+(?:em\s+)?|o\s+)?(?:segundo|2º)\s+turno", re.I)
TURNO = re.compile(r"\b(?:em|no)\s+(primeiro|segundo|1[º°o]|2[º°o])\s+turno", re.I)
CTX_TURNO = re.compile(r"\b(?:vota[çc][ãa]o|discuss[ãa]o)(?:\s+e\s+vota[çc][ãa]o)?\s+em\s+(primeiro|segundo|1[º°o]|2[º°o])\s+turno", re.I)
APROV_PEC = re.compile(r"\bAprova(?:d[ao]s?|[çc][ãa]o)\b\s*,?\s*(?:(?:em|no)\s+(?:primeiro|segundo|1[º°o]|2[º°o])\s+turno\s*,?\s*)?"
                       r"(?:d?[oa]s?\s+|esta\s+)?(?:Proposta|PEC\b|Substitutivo|Emenda\s+Aglutinativa|Mat[ée]ria|Projeto)", re.I)
PREJ_DE_OUTRA = re.compile(r"^\s*(?:Declarad[ao]\s+)?prejudicad|(?:em\s+)?face\s+(?:d?[àa]|da)\s+aprova", re.I)
APENSA_A_ESTA = re.compile(r"apensad[ao]s?\s+[àa]\s+est[ae]\b|apensad[ao]s?\s+a\s+esta", re.I)   # fala de outra PEC
NUM_PEC = re.compile(r"(?:\bPEC|Proposta\s+de\s+Emenda\s+(?:[àa]\s+)?Constitui[çc][ãa]o|Proposta\s+de\s+Emenda\s+Constitucional)"
                     r"\s*(?:n[º°.]*\s*)?(\d+)(?:-[A-Z])?\s*(?:/|,?\s*de\s+)(\d{4}|\d{2})\b", re.I)
SENTIDO = re.compile(r"pela\s+(in)?admissibilidade", re.I)
PLACAR = re.compile(r"Sim\s*[:\-]\s*(\d+)\s*[;,]\s*N[ãa]o\s*[:\-]\s*(\d+)", re.I)
SENADO = re.compile(r"Remessa ao Senado Federal|vai ao Senado Federal|Despacho ao Senado Federal", re.I)
PREJUDICADA = re.compile(r"\s*(?:Declarad[ao]\s+prejudicad|Prejudicad[ao]\s*,?\s*(?:pel[oa]|em\s+face|face|por)\b)", re.I)
# promulgação: além do código 251, o texto do registro (a Câmara passou a copiar a situação do Senado num aviso
# genérico, código 1002/502, sem o 251; antes usou o 1012)
PROMUL_TXT = [re.compile(r"^\s*Transformad[oa]\s+n[ao]\s+Emenda\s+Constitucional", re.I),
              re.compile(r"PROMULGADA\.\s*EMENDA\s+CONSTITUCIONAL", re.I),
              re.compile(r"aut[óo]grafos?\s+(?:promulgados?\s+)?\(?\s*d?[ae]?\s*Emenda\s+Constitucional", re.I)]
EC_NUM = re.compile(r"Emenda\s+Constitucional\s*(?:n[º°.]*\s*)?0*(\d+)(?:\s*(?:/|,?\s*de)\s*(\d{4}|\d{2})\b)?", re.I)
PROMUL_DATA = re.compile(r"Promulgad[ao]\s+em\s+(\d{2})/(\d{2})/(\d{4}|\d{2})\b", re.I)


def _ano4(a):
    a = int(a)
    return a if a > 99 else (1900 + a if a >= 50 else 2000 + a)


def ec_do_texto(txt):
    m = EC_NUM.search(txt)
    if not m:
        return None
    return f"{int(m.group(1))}/{_ano4(m.group(2))}" if m.group(2) else str(int(m.group(1)))


def comissao_de(org):
    """'PEC18207' -> (182, 2007); 'PEC34796_' -> (347, 1996)."""
    m = ORG_PEC.match(org)
    if not m or len(m.group(1)) < 3:
        return None
    d = m.group(1)
    return int(d[:-2]), _ano4(d[-2:])


def pecs_citadas(txt):
    """Números de PEC citados no texto: 'PEC <n>-<letra>/<aa>', 'Proposta de Emenda à Constituição nº <n>, de <aaaa>'."""
    return {(int(n), _ano4(a)) for n, a in NUM_PEC.findall(txt)}


def inadmitida(txt, propria=None):
    """Sentido do parecer da CCJ para esta PEC: True (inadmissibilidade), False (admissibilidade), None (o texto não diz).
    Um parecer pode concluir de um jeito para esta e de outro para as apensadas ("pela admissibilidade da PEC <x>,
    apensada; e pela inadmissibilidade da PEC <y>"): vale a conclusão que cita esta PEC ou diz "desta"; se
    nenhuma cita, a primeira."""
    cl = list(SENTIDO.finditer(txt))
    if not cl:
        return None
    for k, m in enumerate(cl):
        trecho = txt[m.end(): cl[k + 1].start() if k + 1 < len(cl) else len(txt)]
        if re.match(r"\s*(?:dest[ae]|d[ao]\s+presente)\b", trecho, re.I) or (propria and propria in pecs_citadas(re.split(r",\s*apensad", trecho)[0])):
            return bool(m.group(1))
    return bool(cl[0].group(1))


def turnos_aprovados(desp, propria=None):
    """{turno: placar} dos turnos (1, 2) em que o texto do Plenário diz que a própria PEC (ou o substitutivo dela) foi
    aprovada; placar = (sim, não) do trecho dessa aprovação, ou None. Se a frase da aprovação cita o número de outra
    PEC (a principal, registrada na tramitação da apensada, ou a apensada aprovada no lugar desta), não conta."""
    if PREJ_DE_OUTRA.search(desp):
        return {}
    out = {}
    achados = list(APROV_PEC.finditer(desp))
    for k, m in enumerate(achados):
        if re.search(r"\bpel[ao]\s*$", desp[max(0, m.start() - 8): m.start()], re.I):
            continue          # "conclui pela aprovação da Proposta": conclusão de parecer, não votação
        resto = re.split(r";|\.\s+(?=[A-ZÁÉÍÓÚÂÊÔÃÕÇ*])", desp[m.start():], maxsplit=1)[0]
        cit = pecs_citadas(resto)
        if propria and cit and propria not in cit:
            continue
        t = TURNO.search(resto)
        if not t:
            ctx = list(CTX_TURNO.finditer(desp[:m.start()]))
            t = ctx[-1] if ctx else None
        if t:
            v = PLACAR.search(desp[m.start(): achados[k + 1].start() if k + 1 < len(achados) else len(desp)])
            out.setdefault(1 if t.group(1).lower()[0] in "p1" else 2, (int(v.group(1)), int(v.group(2))) if v else None)
    return out


def marcos(tram, ficha=None):
    out, ultimo_parecer_ccjc = [], ""
    vistos = set()
    propria = None
    if ficha and ficha.get("numero") and ficha.get("ano"):
        propria = (int(ficha["numero"]), int(ficha["ano"]))

    def add(et, t, d=None, **extra):
        if et in vistos and et not in ("arquivada", "desarquivada"):
            return
        vistos.add(et)
        out.append({"e": et, "d": d or (t.get("dataHora") or "")[:10], "org": t.get("siglaOrgao"),
                    "t": (t.get("despacho") or t.get("descricaoTramitacao") or "").strip()[:400], **extra})
    for t in sorted(tram, key=lambda t: (t.get("dataHora") or "", t.get("sequencia") or 0)):
        cod, org = str(t.get("codTipoTramitacao")), t.get("siglaOrgao") or ""
        desc, desp = t.get("descricaoTramitacao") or "", t.get("despacho") or ""
        txt = desc + " | " + desp
        if cod == "100" or re.match(r"\s*\**\s*Apresenta[çc][ãa]o\s+(?:e\s+leitura\s+)?d[ae]\s+(?:Proposta|PEC)\b", desp, re.I):
            add("apresentada", t)
        if cod == "129":
            m = re.search(r"Apense-se\s+[àa]\s*\(ao\)\s*PEC[- ](\d+)/(\d{4})", desp)
            add("apensada", t, principal=f"PEC {m.group(1)}/{m.group(2)}" if m else None)
        if ORG_CCJ.match(org) or (org == "PLEN" and CCJ_EM_PLENARIO.search(desp)):
            if cod in ("322", "328") and org != "PLEN":
                ultimo_parecer_ccjc = desp
            ap = APROV_PARECER.search(desp)
            if (cod == "336" and org != "PLEN") or ap:
                # o sentido vem do próprio texto da aprovação (registros antigos) ou, se ele não diz, do último parecer
                s = inadmitida(desp[ap.start():] if ap else "", propria)
                if s is None:
                    s = inadmitida(ultimo_parecer_ccjc, propria)
                add("ccjc_inadmitida" if s else "ccjc_admitida", t)
        de = comissao_de(org)
        if de or ORG_CESP.match(org):
            if de and propria and de != propria and propria not in pecs_citadas(desp):
                # comissão especial de outra PEC (a principal desta, em geral) sem citar esta: não é etapa desta PEC
                add("comissao_de_outra", t, de=f"PEC {de[0]}/{de[1]}")
            else:
                add("comissao_especial", t)
                if cod == "336" or (APROV_PARECER.search(desp) and not REDACAO_2T.search(desp)):
                    add("comissao_especial_aprovada", t)
        if org == "PLEN":
            for n, v in sorted(turnos_aprovados(desp, propria).items()):
                add("plenario_1turno" if n == 1 else "plenario_2turno", t, **({"sim": v[0], "nao": v[1]} if v else {}))
        if (cod == "435" or (org in ("PLEN", "MESA", "SINOPSE") and PREJUDICADA.match(desp)) or
                (org == "PLEN" and cod == "1240" and re.match(r"\s*Mat[ée]ria", desp, re.I))) and not APENSA_A_ESTA.search(desp):
            add("prejudicada", t)
        if SENADO.search(txt) and not (propria and pecs_citadas(desp) and propria not in pecs_citadas(desp)):
            add("enviada_senado", t)
        if cod == "251" or any(p.search(desp) for p in PROMUL_TXT):
            extra = {"ec": ec_do_texto(desp)}
            dm = PROMUL_DATA.search(desp)
            if dm:   # o aviso pode ter sido registrado anos depois: a data do fato é a que o texto dá
                extra["d"] = f"{_ano4(dm.group(3)):04d}-{dm.group(2)}-{dm.group(1)}"
                extra["d_registro"] = (t.get("dataHora") or "")[:10]
            add("promulgada", t, **extra)
        if re.match(r"Desarquivamento", desc) or re.match(r"\s*Desarquivad[ao]\b", desp, re.I):
            add("desarquivada", t)
        elif re.match(r"Arquivamento", desc) or re.match(r"\s*Arquivad[ao]\b", desp, re.I):
            add("arquivada", t)
    if "apresentada" not in vistos and ficha and ficha.get("dataApresentacao"):
        # sem registro de apresentação na tramitação: a data é a da ficha da proposição, e a ficha é a prova
        out.insert(0, {"e": "apresentada", "d": ficha["dataApresentacao"][:10], "org": None, "fonte": "ficha",
                       "t": "Data de apresentação na ficha da proposição (a tramitação não traz o registro da apresentação)."})
    return out


# ---------------------------------------------------------------------------------------------------------------------
# Senado Federal (Dados Abertos do Senado: /dadosabertos/processo?sigla=PEC&ano=, /dadosabertos/processo/{id}).
#
# Ligação Câmara <-> Senado, só por identificador que a fonte oficial publica (nunca pela ementa):
#   outros_numeros   o processo do Senado lista, em "outrosNumeros", o número da mesma PEC na Câmara (sigla PEC, casa
#                    ou ente identificador CD, número e ano)
#   casa_iniciadora  "siglaCasaIniciadora" = CD e "identificacaoProcessoInicial" = "PEC N/AAAA"
#   camara_texto     a tramitação da Câmara diz o número no Senado: "(passou a) tramitar como PEC <n>/<aaaa>, no Senado
#                    Federal"; vale só se o processo do Senado com esse número existir na coleta
# PEC sem nenhum dos três fica sem etapas do Senado, e isso é contado ("senado_lacunas" e conferência C2).
#
# Etapas do Senado (lidas nos "informesLegislativos" de cada autuação, em ordem de data; a primeira que casa vale):
#   senado_apresentada  PEC iniciada no Senado: a data de apresentação do documento ("documento.dataApresentacao")
#   senado_recebida     PEC que veio da Câmara: o primeiro informe do processo no Senado (autuação, leitura)
#   senado_ccj          parecer aprovado na CCJ do Senado: situação APRVPAR, ou o texto "aprovado o Relatório ...
#                       Parecer da CCJ", "a Comissão aprova o Relatório", "Leitura do Parecer nº N ... CCJ" / "LEITURA
#                       PARECER N - CCJ" (registros antigos, sem situação), ou o parecer de Plenário "em substituição à
#                       CCJ" (sessões remotas); "sentido" favorável / contrário quando o texto diz
#   senado_1turno / senado_2turno
#                       aprovação da proposta, do substitutivo ou da matéria com o turno na mesma frase, ou no contexto
#                       ("Discussão encerrada, em primeiro turno", "INCLUSÃO ORDEM DO DIA VOTAÇÃO PRIMEIRO TURNO") do mesmo
#                       informe ou de um informe anterior do mesmo dia; não conta requerimento, redação final,
#                       emenda destacada, subemenda, nem aprovação da Câmara citada num ofício ("aprovada em segundo
#                       turno, pela referida Casa"); placar "Sim 57, Não 13" / "Sim - 53, Não - 24" / "(SIM 47, NÃO 2)"
#   senado_a_camara     remessa à Câmara: situação RMCD, "Remetido Ofício ... Câmara dos Deputados", "REMESSA OF. ...
#                       CAMARA DOS DEPUTADOS", "À Câmara dos Deputados" depois de aprovação
# Cada etapa leva a data do informe, o texto oficial, o colegiado, o processo do Senado ("proc") e o link da matéria
# ("u"). Etapa sem informe que case não aparece como feita.
# ---------------------------------------------------------------------------------------------------------------------
ORDEM_SENADO = ["senado_ccj", "senado_1turno", "senado_2turno"]
ROTULO.update({"senado_apresentada": "Senado: apresentada", "senado_recebida": "Senado: recebida da Câmara",
               "senado_ccj": "CCJ do Senado: parecer aprovado", "senado_1turno": "Senado: aprovada em 1º turno",
               "senado_2turno": "Senado: aprovada em 2º turno", "senado_a_camara": "Senado: remetida à Câmara",
               "senado_parecer_plenario": "Senado: parecer dado no Plenário",
               "senado_sem_parecer": "Senado: seguiu sem parecer de comissão"})
# a ordem da trilha depende da casa onde a PEC começou; "ate" continua sendo só a etapa mais avançada na Câmara. A página
# também põe o Senado antes no registro que a Câmara abre quando a PEC volta do Senado com substitutivo (todas as etapas
# do Senado anteriores à apresentação desse registro)
ORDEM_TRILHA = {"CD": ORDEM[:7] + ORDEM_SENADO + ORDEM[7:],
                "SF": ["senado_apresentada"] + ORDEM_SENADO + ORDEM}
URL_MATERIA = "https://www25.senado.leg.br/web/atividade/materias/-/materia/{}"
URL_PROCESSO = "https://legis.senado.leg.br/dadosabertos/processo/{}"

SF_TURNO = re.compile(r"\b(primeiro|segundo|1[º°o]|2[º°o])\s+turno", re.I)
# contexto do turno: "Discussão encerrada, em primeiro turno", "Votação, em segundo turno", "INCLUSÃO ORDEM DO DIA
# VOTAÇÃO PRIMEIRO TURNO", "apreciação em segundo turno"; não "Substitutivo aprovado em 1º turno"
# (não "processo de votação da proposta em primeiro turno", numa questão de ordem: só a fase da própria pauta)
SF_CTX = re.compile(r"\b(?:discuss[ãa]o|vota[çc][ãa]o|aprecia[çc][ãa]o)(?:\s+(?:encerrada|adiada|d[ao]\s+mat[ée]ria))?"
                    r"(?:\s*,?\s+em\s+conjunto\b[^.;]{0,70}?)?\s*,?\s*"
                    r"(?:em\s+|no\s+|para\s+o\s+)?(primeiro|segundo|1[º°o]|2[º°o])\s+turno", re.I)
_T = r"(?:primeiro|segundo|1[º°o]|2[º°o])\s+turno"
# "Aprovada em primeiro turno", "Aprovada a proposta, em primeiro turno", "VOTAÇÃO APROVADO O SUBSTITUTIVO DA CCJ",
# "Aprovado o Substitutivo – Emenda nº 803-CCJ", "VOTAÇÃO APROVADOS A PROPOSTA E A EMENDA", "Aprovados os art. 1º e
# 3º, em primeiro turno", "Aprovada, em globo, sem prejuízo dos destaques, com o seguinte resultado", "que é aprovada com
# o seguinte resultado"
SF_APROV = re.compile(r"\bAprovad[oa]s?\b(?:\s*,?\s*(?:(?:em|no)\s+" + _T + r"\b|(?:[oa]s?\s+)?(?:Proposta|PEC\b|Substitutivo|Mat[ée]ria|"
                      r"Emenda\s+(?:n[º°.]*\s*)?\d+\s*(?:-\s*(?:CCJ|PLEN|CESP|CE)\s*)?\(Substitutiv[oa]\)|art(?:s|igos?)?\.?\s))|"
                      r"(?=(?:[^.;]|(?<=\bart)\.){0,90}?com\s+o\s+seguinte\s+resultado)|(?=[^.;]{0,60}?\b(?:em|no)\s+" + _T + r"))", re.I)
# o que vem logo depois de "Aprovado" e não é a PEC
SF_OBJ_OUTRO = re.compile(r"\s*,?\s*(?:em\s+globo\s*,?\s*)?(?:[oa]s?\s+)?(?:Requerimentos?|RQS?\b|Emendas?\s+n[º°.]*s?\s*[\d\s,e]+-\s*PLEN\b(?!\s*\(Substitutiv)|Emendas\b|"
                          r"destaques?|express|reda[çc]|Parecer|Relat[óo]rio|calend|prosseguimento|admissibilidade|Subemenda)", re.I)
# "Aprovado" como adjetivo de algo já votado ("na forma do Substitutivo aprovado em 1º turno"), não votação
SF_PARTICIPIO = re.compile(r"(?:Substitutivo|texto|proposta|mat[ée]ria|PEC|reda[çc][ãa]o|j[áa]|foi|sido|ser|vez)\s*,?\s*$", re.I)
# ...mas "Proposta aprovada em 1º turno (Sim: 75; Não: 1)" abrindo a frase é o registro da votação (formato de 2026)
SF_ABRE_FRASE = re.compile(r"(?:^|[.;)]\s*)(?:A\s+)?(?:Proposta|Mat[ée]ria|PEC|Substitutivo)\s*$", re.I)
# aprovação da Câmara citada num informe do Senado ("Ofício ... encaminhando a matéria, aprovada em segundo turno, pela
# referida Casa"): não é votação do Senado
SF_NAO_E_TURNO = re.compile(r"pela\s+referida\s+Casa|pela\s+C[âa]mara|naquela\s+Casa|na\s+C[âa]mara\s+dos\s+Deputados", re.I)
SF_PLACAR = [re.compile(r"\bSim\s*[:=\-–]?\s*(\d+)(?:[^\d]{0,15}?\bN[ãa]o\s*[:=\-–]?\s*(\d+))?", re.I),
             re.compile(r"(\d+)\s+votos\s+SIM\W{0,5}(\d+)\s+votos\s+N[ÃA]O", re.I)]
SF_CCJ_APROV = [re.compile(r"aprovad[oa]\s+o\s+Relat[óo]rio[^.]{0,200}?Parecer\s+da\s+(?:CCJ|Comiss[ãa]o)", re.I),
                re.compile(r"(?:a\s+)?Comiss[ãa]o\s+aprova\s+o\s+(?:Relat[óo]rio|Parecer)", re.I),
                re.compile(r"(?:^|\s-\s|\.\s)\s*(?:É\s+lido\s+o\s+|Leitura\s+d[oa]\s+)Parecer\s+(?:n[º°.]*\s*)?[\d.]+[^.]{0,60}?(?:CCJ|Constitui[çc][ãa]o,?\s+Justi[çc]a)", re.I),
                re.compile(r"^\s*(?:\d{3,4}\s+)?LEITURA\s+(?:DO\s+)?PARECER\s+[\d.]+\s*-\s*(?:CCJ|CESP)\b", re.I)]
SF_CCJ_PLEN = [re.compile(r"Parecer\s+n[º°.]*\s*[\d.]+(?:\s*/\s*\d{4}|,\s*de\s+\d{4})?\s*-\s*PLEN\b[^.]{0,60}?em\s+substitui[çc][ãa]o\s+[àa]\s+(?:CCJ|Comiss[ãa]o)", re.I),
               re.compile(r"proferid[oa][^;]{0,80}?Parecer[^.]{0,80}?em\s+substitui[çc][ãa]o\s+[àa]\s+(?:CCJ|Comiss[ãa]o\s+de\s+Constitui)", re.I)]
# parecer proferido no Plenário sem dizer que substitui a CCJ (sessões remotas e semipresenciais de 2020 a 2022, calendário
# especial): fica registrado, mas não é a etapa da CCJ
SF_PARECER_PLEN = re.compile(r"(?:Proferid[oa]|profere)[^;]{0,80}?Parecer\s+(?:n[º°.]*\s*)?(?:P\.S\s*)?[\d.]+(?:\s*/\s*\d{4}|,\s*de\s+\d{4})?\s*[-–]?\s*PLEN|"
                             r"Leitura\s+do\s+parecer\s+n[º°.]*\s*(?:P\.S\s*)?[\d.]+\s*/\s*\d{4}\s*[-–]\s*PLEN", re.I)
SF_CCJ_REDACAO = re.compile(r"reda[çc][ãa]o\s+(?:final|para\s+o\s+segundo\s+turno|do\s+vencido)|emendas?\b[^.]{0,40}?de\s+Plen[áa]rio|emendas?\s+(?:n[º°.]*s?\s*[\d\s,a-e]+-\s*PLEN\b(?!\s*\(Substitutiv))", re.I)
SF_CCJ_CONTRA = re.compile(r"contr[áa]ri[oa]\s+[àa]\s+(?:Proposta|mat[ée]ria|PEC)|pela\s+rejei[çc][ãa]o\s+da\s+(?:Proposta|mat[ée]ria|PEC)|"
                           r"pela\s+(?:in)?constitucionalidade[^.]{0,40}e\s+rejei", re.I)
SF_CCJ_FAVOR = re.compile(r"favor[áa]vel|pela\s+aprova[çc][ãa]o", re.I)
SF_A_CAMARA = re.compile(r"Remetid[oa]\s+(?:o\s+)?Of[íi]cio[^.]{0,120}C[âa]mara\s+dos\s+Deputados|REMESSA\s+OF\.?[^.]{0,120}CAMARA\s+DOS\s+DEPUTADOS|"
                         r"(?:^|\.\s*)(?:DESPACHO\s+)?[ÀA]\s+C[ÂA]MARA\s+DOS\s+DEPUTADOS|mat[ée]ria\s+(?:vai|retorna)\s+[àa]\s+C[âa]mara", re.I)
CAMARA_CITA_SF = re.compile(r"tramitar\s+como\s+PEC\s*(?:n[º°.]*\s*)?(\d+)()\s*/\s*(\d{4}),?\s+no\s+Senado\s+Federal", re.I)
# o ofício do Senado que trouxe a PEC à Câmara: "Recebido o OF. nº <n>/<aa> do Senado Federal, que encaminha á PEC nº
# <n>/<aaaa>" ou "Recebido o Ofício nº <n>/<aa>, do Senado Federal, que submete à apreciação da Câmara dos Deputados, a
# Proposta de Emenda à Constituição <n>. de <aaaa> (PEC nº <m>, de <aaaa>, nesta Casa)". Vale só o registro do dia da
# apresentação na Câmara ou de antes (um ofício posterior pode trazer outra PEC do Senado)
CAMARA_OFICIO_SF = re.compile(r"Recebid[oa]\s+o\s+Of(?:[íi]cio|\.)[^\n]{0,40}?d[oa]\s+Senado\s+Federal,?\s+que\s+(?:encaminha|submete)[^\n]{0,90}?"
                              r"(?:\bPEC|Proposta\s+de\s+Emenda\s+(?:[àa]\s+Constitui[çc][ãa]o|Constitucional))\s*(?:n[º°.]*\s*)?(\d+)(?:-?([A-Z]))?\s*[.,]?\s*(?:/|de)\s*(\d{4}|\d{2})\b", re.I)
# a mesma coisa sem "do Senado Federal" no texto ("Ofício nº <n>/<aa>, encaminha Proposta de Emenda Constitucional nº
# <n>/<aa>"): vale só se a Câmara registra o Senado Federal como autor da PEC
CAMARA_OFICIO_SEM_CASA = re.compile(r"^\s*(?:Recebid[oa]\s+o\s+)?Of(?:[íi]cio|\.)\s*(?:SF\s*)?n[º°.]*\s*[\d.]+\s*/\s*\d{2,4},?\s+(?:que\s+)?(?:encaminha|submete)[^\n]{0,90}?"
                                    r"(?:\bPEC|Proposta\s+de\s+Emenda\s+(?:[àa]\s+Constitui[çc][ãa]o|Constitucional))\s*(?:n[º°.]*\s*)?(\d+)(?:-?([A-Z]))?\s*[.,]?\s*(?:/|de)\s*(\d{4}|\d{2})\b", re.I)


_ABREV = re.compile(r"\b(?:Sen|Sens|Sr|Srs|Sra|Sras|Srª|Srªs|Dep|Deps|Rel|Pres|n[º°]|art|arts|Of|fls?|Exmo|Prof|Dr|Dra)\.$", re.I)


def _frase(txt):
    """O texto até o fim da frase: ponto ou ponto e vírgula seguido de maiúscula, menos depois de abreviatura ("Sen. X",
    "nº. 5", "Srs. Líderes")."""
    for m in re.finditer(r"[.;]\s+(?=[A-ZÁÀÉÍÓÚÂÊÔÃÕÇ(])", txt):
        if not _ABREV.search(txt[max(0, m.start() - 6): m.start() + 1]):
            return txt[: m.start() + 1]
    return txt


def _turno_n(s):
    return 1 if s.lower()[0] in "p1" else 2


def _limpa(s):
    return re.sub(r"\s+", " ", s or "").strip()


def _placar(trecho):
    for p in SF_PLACAR:
        v = p.search(trecho)
        if v:
            return int(v.group(1)), (int(v.group(2)) if v.group(2) else None)
    return None


def _trecho(txt, pos, n=400):
    """O texto oficial a partir do ponto que a regra leu (o informe pode ter milhares de letras e a aprovação no meio)."""
    if pos <= 40:
        return txt[:n]
    j = txt.rfind(". ", max(0, pos - 160), pos)      # começo da frase, se estiver perto
    ini = j + 2 if j >= 0 else pos
    return "… " + txt[ini: ini + n]


def turnos_senado(txt, ctx=None, com_posicao=False):
    """{turno: (placar, como)} das aprovações da PEC no Plenário do Senado neste informe. placar = (sim, não ou None)
    ou None; como = "frase" (o turno está na frase da aprovação), "informe" (num contexto anterior do mesmo informe:
    "Discussão encerrada, em primeiro turno. ... Aprovado o Substitutivo") ou "anterior" (ctx, o turno do último
    informe que fala de discussão ou votação em turno: "INCLUSÃO ORDEM DO DIA VOTAÇÃO PRIMEIRO TURNO")."""
    out = {}
    achados = list(SF_APROV.finditer(txt))
    for k, m in enumerate(achados):
        fim_palavra = m.start() + re.match(r"Aprovad[oa]s?", txt[m.start():], re.I).end()
        frase = _frase(txt[m.start():])
        antes = txt[max(0, m.start() - 160): m.start()]
        if SF_OBJ_OUTRO.match(txt[fim_palavra: fim_palavra + 60]) or (SF_PARTICIPIO.search(antes[-30:]) and not SF_ABRE_FRASE.search(antes[-30:])):
            continue
        if SF_NAO_E_TURNO.search(frase[:150]) or (re.search(r"Of[íi]cio|\bOF\.", antes[-120:], re.I) and re.search(r"Casa|C[âa]mara", antes[-120:] + frase[:150], re.I)):
            continue
        # o turno da frase vale se vem antes do placar ("Aprovada a Emenda nº 1-CCJ (Substitutivo), com o seguinte
        # resultado: Sim 64 ... À CCJ, para a redação para o segundo turno": o 2º turno é do passo seguinte)
        res = re.search(r"com\s+o\s+seguinte\s+resultado|\(\s*SIM\b|\bSim\s*[:=\-–]?\s*\d", frase, re.I)
        t = SF_TURNO.search(frase[: res.start() if res else 200][:200])
        if t:
            n, como = _turno_n(t.group(1)), "frase"
        else:
            c = list(SF_CTX.finditer(txt[:m.start()]))
            n, como = (_turno_n(c[-1].group(1)), "informe") if c else (ctx, "anterior")
        if n is None:
            continue
        v = _placar(txt[m.start(): achados[k + 1].start() if k + 1 < len(achados) else len(txt)][:400])
        out.setdefault(n, (v, como, m.start()) if com_posicao else (v, como))
    return out


_ccj_pos = [0]


def ccj_senado(txt, situacao, colegiado):
    """Parecer aprovado na CCJ do Senado neste informe: {"sentido": ..., "plenario": True?} ou None (não é)."""
    achou = [m for m in (p.search(txt) for p in SF_CCJ_PLEN + SF_CCJ_APROV) if m]
    plen = any(p.search(txt) for p in SF_CCJ_PLEN)
    if not (situacao == "APRVPAR" or achou):
        return None
    # o trecho do parecer: a frase em que ele aparece (só a situação APRVPAR, sem frase reconhecida: o informe todo)
    a = min((m.start() for m in achou), default=0)
    _ccj_pos[0] = a
    seg = _frase(txt[a:]) if achou else txt
    if colegiado not in (None, "", "CCJ", "PLEN", "CESP") and situacao == "APRVPAR":
        return None          # parecer de outra comissão (não acontece com PEC no Senado, mas não se presume)
    if not plen and situacao != "APRVPAR" and colegiado != "CCJ" and not re.search(r"\bCCJ\b|\bCESP\b|Constitui[çc][ãa]o,?\s+Justi[çc]a", txt, re.I):
        return None          # aprovação de relatório em outra comissão: não se presume que seja a CCJ
    if SF_CCJ_REDACAO.search(seg[:300]) and not re.search(r"(?:favor[áa]vel|pela\s+aprova[çc][ãa]o)\s+(?:[àa]\s+|da\s+)?(?:presente\s+)?(?:Proposta|PEC\b|mat[ée]ria)", seg, re.I):
        return None          # parecer só sobre redação ou emendas de Plenário (o da PEC veio antes)
    out = {}
    if SF_CCJ_CONTRA.search(seg):
        out["sentido"] = "contrario"
    elif SF_CCJ_FAVOR.search(seg):
        out["sentido"] = "favoravel"
    if plen:
        out["plenario"] = True
    if re.search(r"\bCESP\b|Comiss[ãa]o\s+Especial", txt) and not re.search(r"\bCCJ\b", txt):
        out["comissao"] = "CESP"
    return out


def informes_senado(proc):
    """Informes legislativos do processo em ordem de data (estável: a ordem da fonte desempata o mesmo dia)."""
    inf = [i for a in proc.get("autuacoes") or [] for i in a.get("informesLegislativos") or []]
    return sorted(inf, key=lambda i: (i.get("data") or "")[:10])


def marcos_senado(proc):
    """Etapas do Senado de um processo, com prova (texto oficial, data, link)."""
    ident = proc.get("identificacao")
    u = URL_MATERIA.format(proc["codigoMateria"]) if proc.get("codigoMateria") else URL_PROCESSO.format(proc["id"])
    out, vistos = [], set()

    def add(et, d, i=None, pos=0, **extra):
        if et in vistos:
            return
        vistos.add(et)
        t = _trecho(_limpa((i or {}).get("descricao")), pos) if i else extra.pop("t", "")
        out.append({"e": et, "d": d, "casa": "SF", "org": (((i or {}).get("colegiado") or {}).get("sigla") or None) if i else None,
                    "t": t, "proc": ident, "u": u, **extra})
    inf = informes_senado(proc)
    if proc.get("siglaCasaIniciadora") == "SF" and (proc.get("documento") or {}).get("dataApresentacao"):
        add("senado_apresentada", proc["documento"]["dataApresentacao"][:10],
            t=f"Data de apresentação da {ident} no Senado (documento do processo).", fonte="processo")
    elif inf:
        add("senado_recebida", inf[0]["data"][:10], inf[0])
    ctx = None          # (turno, data, texto) do último informe que fala de discussão ou votação em turno
    for i in inf:
        d, txt = (i.get("data") or "")[:10], _limpa(i.get("descricao"))
        sit, col = i.get("siglaSituacaoIniciada"), (i.get("colegiado") or {}).get("sigla")
        _ccj_pos[0] = 0
        c = ccj_senado(txt, sit, col)
        if c is not None:
            add("senado_ccj", d, i, pos=_ccj_pos[0], **c)
        elif SF_PARECER_PLEN.search(txt):
            add("senado_parecer_plenario", d, i, pos=SF_PARECER_PLEN.search(txt).start())
        elif re.search(r"\bsem\s+(?:o\s+)?parecer\s+da\s+comiss", txt, re.I):
            add("senado_sem_parecer", d, i)       # "ENCAMINHADO ... SEM O PARECER DA COMISSÃO TEMPORARIA"
        for n, (v, como, pos) in sorted(turnos_senado(txt, ctx[0] if ctx else None, com_posicao=True).items()):
            extra = {"turno_por": como}
            if v:
                extra["sim"] = v[0]
                if v[1] is not None:
                    extra["nao"] = v[1]
            if como == "anterior":
                extra["contexto"] = {"d": ctx[1], "t": ctx[2][:200]}
            add("senado_1turno" if n == 1 else "senado_2turno", d, i, pos=pos, **extra)
        cs = list(SF_CTX.finditer(txt))
        if cs:
            ctx = (_turno_n(cs[-1].group(1)), d, txt)
        if (sit == "RMCD" or SF_A_CAMARA.search(txt)) and not re.search(r"Of[íi]cio[^.]{0,60}d[ao]\s+(?:Senhor\s+)?(?:Primeiro-Secret[áa]rio|Presidente)\s+da\s+C[âa]mara", txt, re.I):
            if any(m["e"] in ("senado_1turno", "senado_2turno") for m in out) or sit == "RMCD":
                ac = SF_A_CAMARA.search(txt)
                add("senado_a_camara", d, i, pos=ac.start() if ac else 0)
    return out

def num_camara(o):
    """(número, ano) de um item de "outrosNumeros" quando ele é a PEC na Câmara; None se não for."""
    casa = o.get("casaIdentificadora") or o.get("siglaEnteIdentificador")
    if casa != "CD" or o.get("sigla") != "PEC":
        return None
    m = re.fullmatch(r"0*(\d+)", str(o.get("numero") or ""))
    return (int(m.group(1)), int(o["ano"])) if m and o.get("ano") else None


def carregar_senado(pasta):
    """Processos do Senado (cache/processo/<id>.json) e, quando houver, as votações nominais de cada um
    (cache/votacao/<id>.json, de /dadosabertos/votacao?idProcesso=), em "_votacoes"."""
    procs = []
    for p in sorted((Path(pasta) / "cache" / "processo").glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("id"):
            v = Path(pasta) / "cache" / "votacao" / p.name
            if v.exists():
                vv = json.loads(v.read_text(encoding="utf-8"))
                d["_votacoes"] = vv if isinstance(vv, list) else []
            procs.append(d)
    return procs


# Segunda fonte dos turnos: a votação nominal do Plenário (/dadosabertos/votacao?idProcesso=), aprovada ("A"), cuja
# descrição é a da própria PEC ou do substitutivo e diz o turno ("Proposta de Emenda à Constituição nº 3, de 2002. (1º
# turno)", "Votação nominal da Emenda nº 803 (Substitutivo) ..., em primeiro turno"). Não conta votação de emenda
# destacada, de requerimento, nem de emenda que não seja o substitutivo.
VOT_OUTRA = re.compile(r"Requerimento|destac|(?:^|Vota[çc][ãa]o\s+(?:nominal\s+)?)d?a?\s*Reda[çc][ãa]o\s+(?:para|final|do\s+vencido)|^\s*(?:Vota[çc][ãa]o\s+nominal\s+d[ao]s?\s+)?(?:Sub)?Emendas?\s+n[º°.]*\s*\d+(?![^,.;]{0,15}\(Substitutiv)", re.I)
URL_VOTACAO = "https://legis.senado.leg.br/dadosabertos/votacao?idProcesso={}"


def turnos_votacao(proc):
    """{turno: marco} das votações nominais aprovadas da PEC no Plenário do Senado, com o placar contado voto a voto.
    A data da sessão só vale se algum informe do processo for de até 3 dias antes ou depois dela: nas votações antigas a
    fonte traz datas de sessão de quando o registro foi migrado (informes de um ano e votação com data de anos depois)."""
    import datetime as _dt
    dias = {(i.get("data") or "")[:10] for i in informes_senado(proc)}
    def perto(d):
        try:
            x = _dt.date.fromisoformat(d)
        except ValueError:
            return False
        return any((x + _dt.timedelta(days=k)).isoformat() in dias for k in range(-3, 4))
    out = {}
    ident = proc.get("identificacao")
    for v in sorted(proc.get("_votacoes") or [], key=lambda v: (v.get("dataSessao") or "", v.get("sequencialSessao") or 0)):
        desc = _limpa(v.get("descricaoVotacao"))
        t = SF_TURNO.search(desc)
        if v.get("resultadoVotacao") != "A" or not t or VOT_OUTRA.search(desc) or v.get("casaSessao") not in (None, "SF"):
            continue
        if not perto((v.get("dataSessao") or "")[:10]):
            out.setdefault("_sem_informe", []).append(f"{ident}: {desc[:80]} ({v.get('dataSessao')})")
            continue
        n = _turno_n(t.group(1))
        votos = collections.Counter(x.get("siglaVotoParlamentar") for x in v.get("votos") or [])
        sim = v.get("totalVotosSim") if v.get("totalVotosSim") is not None else (votos["Sim"] if votos else None)
        nao = v.get("totalVotosNao") if v.get("totalVotosNao") is not None else (votos["Não"] if votos else None)
        out.setdefault(n, {"e": "senado_1turno" if n == 1 else "senado_2turno", "d": (v.get("dataSessao") or "")[:10], "casa": "SF",
                           "org": "PLEN", "t": f"Votação nominal: {desc}"[:400], "proc": ident, "u": URL_VOTACAO.format(proc["id"]),
                           "fonte": "votacao", **({"sim": sim} if sim is not None else {}), **({"nao": nao} if nao is not None else {})})
    return out


def _inicio(d):
    inf = informes_senado(d)
    return (inf[0].get("data") or "")[:10] if inf else ((d.get("documento") or {}).get("dataApresentacao") or "")[:10]


def ligacoes_senado(procs):
    """{(número, ano) na Câmara: {id do processo no Senado: [vias]}} e {(número, ano) no Senado: processo}."""
    lig, por_num_sf = collections.defaultdict(lambda: collections.defaultdict(list)), {}
    for d in procs:
        m = re.fullmatch(r"0*(\d+)([A-Z]?)", str(d.get("numero") or ""))
        if d.get("sigla") == "PEC" and m and d.get("ano") and "fase" not in (d.get("identificacao") or ""):
            # (número, letra, ano): "PEC 7A/2050" -> (7, "A", 2050); a sem letra é a "PEC 7/2050"
            por_num_sf.setdefault((int(m.group(1)), m.group(2), int(d["ano"])), d)
        for o in d.get("outrosNumeros") or []:
            k = num_camara(o)
            if k and "outros_numeros" not in lig[k][d["id"]]:
                lig[k][d["id"]].append("outros_numeros")
        m = re.fullmatch(r"PEC\s+(\d+)/(\d{4})", d.get("identificacaoProcessoInicial") or "")
        if d.get("siglaCasaIniciadora") == "CD" and m:
            k = (int(m.group(1)), int(m.group(2)))
            if "casa_iniciadora" not in lig[k][d["id"]]:
                lig[k][d["id"]].append("casa_iniciadora")
    return lig, por_num_sf


def origem_fatiamento(d, por_id):
    """O processo de que este foi fatiado (relação oficial FATIAMENTO em "processosRelacionados"): o mais antigo dos
    dois. None se não houver."""
    pais = [por_id[r["idOutroProcesso"]] for r in d.get("processosRelacionados") or []
            if r.get("tipoRelacao") == "FATIAMENTO" and r.get("idOutroProcesso") in por_id]
    pais = [o for o in pais if _inicio(o) and _inicio(o) < _inicio(d)]
    return min(pais, key=_inicio) if pais else None


def etapas_do_processo(d, marcos_proc, por_id, rel, memo=None):
    """Etapas de um processo do Senado: a regra do texto dos informes e, para o turno que o texto não deu, a votação
    nominal; do processo de origem de um fatiamento, a CCJ e os turnos anteriores ao fatiamento (o texto desta PEC foi
    votado ali, junto). Cada processo é lido uma vez só (memo), e a conferência texto x votação (rel) conta uma vez."""
    if memo is not None and d["id"] in memo:
        return memo[d["id"]]
    ms = list(marcos_proc[d["id"]])
    es = {m["e"] for m in ms}
    tv = turnos_votacao(d)
    for x in tv.pop("_sem_informe", []):
        rel.setdefault("_votacao_data_sem_informe", []).append(x)
    for n, m in tv.items():
        if m["e"] not in es:
            ms.append(m); es.add(m["e"]); rel["turnos_so_pela_votacao"] += 1
        else:
            txt = next(x for x in ms if x["e"] == m["e"])
            rel["turnos_texto_e_votacao"] += 1
            if txt["d"] != m["d"]:
                rel.setdefault("_c3_data_diverge", []).append(f"{d.get('identificacao')} {m['e']}: texto {txt['d']}, votação {m['d']}")
            elif txt.get("sim") is not None and m.get("sim") is not None and (txt["sim"] != m["sim"] or (txt.get("nao") is not None and txt.get("nao") != m.get("nao"))):
                rel.setdefault("_c3_placar_diverge", []).append(f"{d.get('identificacao')} {m['e']}: texto {txt.get('sim')}x{txt.get('nao')}, votos contados {m.get('sim')}x{m.get('nao')}")
            else:
                rel["turnos_texto_e_votacao_conferem"] += 1
    o = origem_fatiamento(d, por_id)
    if o:
        corte = _inicio(d)
        for m in etapas_do_processo(o, marcos_proc, por_id, rel, memo)[0]:
            if m["e"] in ORDEM_SENADO and m["e"] not in es and m["d"] <= corte:
                ms.append({**m, "herdada_de": o.get("identificacao")}); es.add(m["e"])
    if memo is not None:
        memo[d["id"]] = (ms, o)
    return ms, o


def ligar_senado(pecs, regs, procs):
    """Acrescenta a cada PEC da Câmara as etapas do Senado dos processos ligados por identificador oficial. Devolve o
    relatório da ligação (contagens e casos sem par)."""
    lig, por_num_sf = ligacoes_senado(procs)
    por_id = {d["id"]: d for d in procs}
    marcos_proc = {d["id"]: marcos_senado(d) for d in procs}
    usados, rel = set(), collections.Counter()
    rel_c3, memo = collections.Counter(), {}
    tram = {str(r["id"]): r["tramitacoes"] for r in regs}
    ec_diverge = []
    for i, p in pecs.items():
        m = re.fullmatch(r"PEC (\d+)/(\d{4})", p["s"])
        k = (int(m.group(1)), int(m.group(2)))
        lp = {pid: list(v) for pid, v in lig.get(k, {}).items()}
        apr = next((mm["d"] for mm in p["marcos"] if mm["e"] == "apresentada"), p.get("apr") or "")
        for t in tram.get(i, []):
            desp = t.get("despacho") or ""
            cit = [(x, "camara_texto") for x in CAMARA_CITA_SF.findall(desp)]
            if (t.get("dataHora") or "")[:10] <= max(apr, p.get("apr") or ""):
                cit += [(x, "camara_oficio") for x in CAMARA_OFICIO_SF.findall(desp)]
                if ((p.get("autor") or {}).get("n") or "").startswith("Senado Federal"):
                    cit += [(x, "camara_oficio") for x in CAMARA_OFICIO_SEM_CASA.findall(desp)]
            for (n, letra, a), via in cit:
                d = por_num_sf.get((int(n), letra.upper(), _ano4(a))) or por_num_sf.get((int(n), "", _ano4(a)))
                if d:
                    lp.setdefault(d["id"], [])
                    if via not in lp[d["id"]]:
                        lp[d["id"]].append(via)
        if not lp:
            continue
        usados |= set(lp)
        ps = sorted((por_id[x] for x in lp), key=lambda d: (_inicio(d), d["id"]))
        sm, pais = [], []
        for d in ps:
            ms_d, o = etapas_do_processo(d, marcos_proc, por_id, rel_c3, memo)
            sm += ms_d
            if o and o["id"] not in lp:
                pais.append((o, d))
        sm.sort(key=lambda mm: mm["d"])
        vistos, ms = set(), []
        for mm in sm:
            if mm["e"] not in vistos:
                vistos.add(mm["e"]); ms.append(mm)
        # os dois turnos têm de ser da mesma passagem pelo Senado: se o 1º (de um processo) saiu depois do 2º (de outro),
        # vale o 1º do mesmo processo do 2º; se esse processo não tem 1º lido, o 1º fica sem registro (e é contado)
        t1 = next((mm for mm in ms if mm["e"] == "senado_1turno"), None)
        t2 = next((mm for mm in ms if mm["e"] == "senado_2turno"), None)
        if t1 and t2 and t1["d"] > t2["d"]:
            alt = next((mm for mm in sm if mm["e"] == "senado_1turno" and mm["proc"] == t2["proc"] and mm["d"] <= t2["d"]), None)
            ms = [mm for mm in ms if mm is not t1] + ([alt] if alt else [])
            rel.setdefault("turnos_fora_de_ordem", []).append(f"{p['s']}: 1º turno {t1['d']} ({t1['proc']}) depois do 2º {t2['d']} ({t2['proc']})")
        p["origem"] = "SF" if any(d.get("siglaCasaIniciadora") == "SF" for d in ps) else "CD"
        info = lambda d, via: {"id": d["id"], "s": d.get("identificacao"), "objetivo": d.get("objetivo"),
                               "casa_iniciadora": d.get("siglaCasaIniciadora"), "via": via,
                               "u": URL_MATERIA.format(d["codigoMateria"]) if d.get("codigoMateria") else URL_PROCESSO.format(d["id"]),
                               "ec": (d.get("normaGerada") or {}).get("numero"), "situacao": d.get("situacaoAtual"),
                               "sigla_situacao": d.get("siglaSituacaoAtual"), "d_situacao": (d.get("dataSituacaoAtual") or "")[:10] or None,
                               "tramitando": d.get("tramitando"),
                               # os números na Câmara que o próprio processo publica (outrosNumeros, processo inicial)
                               "camara": sorted({f"PEC {k[0]}/{k[1]}" for k in map(num_camara, d.get("outrosNumeros") or []) if k} |
                                                ({d["identificacaoProcessoInicial"]} if d.get("siglaCasaIniciadora") == "CD" and
                                                 re.fullmatch(r"PEC \d+/\d{4}", d.get("identificacaoProcessoInicial") or "") else set())),
                               "deliberacao": ({"d": (d["deliberacao"].get("data") or "")[:10], "sigla": d["deliberacao"].get("siglaTipo"),
                                                "txt": d["deliberacao"].get("tipoDeliberacao")} if (d.get("deliberacao") or {}).get("siglaTipo") else None)}
        p["senado"] = {"processos": [info(d, lp[d["id"]]) for d in ps] +
                                    [info(o, [f"fatiamento de {f.get('identificacao')}"]) for o, f in pais]}
        p["marcos"] = sorted(p["marcos"] + ms, key=lambda mm: mm["d"] or "")
        for v in {x for vs in lp.values() for x in vs}:
            rel["pecs_ligadas_via_" + v] += 1
        rel["pecs_ligadas"] += 1
        # conferência da ligação: a Emenda que o Senado diz que o processo gerou é a mesma que a Câmara registra
        ec_cd = next((mm.get("ec") for mm in p["marcos"] if mm["e"] == "promulgada" and mm.get("ec")), None)
        ecs_sf = {str(d["normaGerada"]["numero"]) for d in ps if (d.get("normaGerada") or {}).get("numero")}
        if ec_cd and ecs_sf:
            if ec_cd.split("/")[0] in ecs_sf:
                rel["ec_confere"] += 1
            else:
                ec_diverge.append(f"{p['s']} (id {i}): Câmara EC {ec_cd}, Senado EC {', '.join(sorted(ecs_sf))}")
    # PEC que começou no Senado sem ligação: o autor da Câmara é o Senado Federal
    for p in pecs.values():
        if "origem" not in p:
            a = p.get("autor") or {}
            p["origem"] = "SF" if (a.get("n") or "").startswith("Senado Federal") else "CD"
    # processos do Senado com número da Câmara que a coleta da Câmara não tem
    nomes = {p["s"] for p in pecs.values()}
    orfaos = sorted({f"PEC {k[0]}/{k[1]}" for k in lig if f"PEC {k[0]}/{k[1]}" not in nomes})
    rel["processos_senado"] = len(procs)
    rel["processos_senado_com_votacoes"] = sum(1 for d in procs if "_votacoes" in d)
    rel["processos_senado_ligados"] = len(usados)
    out = dict(rel)
    out["ec_diverge"] = ec_diverge
    out["c3"] = {k: v for k, v in rel_c3.items()}
    return out, orfaos

def conferir_senado(pecs):
    """C2: toda PEC promulgada passou pela CCJ e pelos dois turnos no Senado. Para cada promulgada sem uma dessas
    etapas com data, o motivo tirado dos próprios registros."""
    out, cont = [], collections.Counter()
    for i, p in pecs.items():
        if p["ate"] != "promulgada":
            continue
        es = {m["e"] for m in p["marcos"]}
        falta = [e for e in ORDEM_SENADO if e not in es]
        tem2 = {"senado_1turno", "senado_2turno"} <= es
        cont["promulgadas"] += 1
        cont["com_os_dois_turnos"] += tem2
        cont["com_ccj"] += "senado_ccj" in es
        if not falta:
            continue
        sen = p.get("senado")
        if not sen:
            tipo, exp = "sem_ligacao", "Nenhum processo do Senado cita o número desta PEC na Câmara, e a tramitação da Câmara não cita o número dela no Senado."
        else:
            tipo = "ligada_sem_etapa"
            exp = (f"Ligada a {', '.join(x['s'] for x in sen['processos'])} no Senado, mas nenhum informe legislativo nem votação nominal casa com a regra de "
                   + ", ".join(ROTULO[e] for e in falta) + ".")
            pp = next((m for m in p["marcos"] if m["e"] == "senado_parecer_plenario"), None)
            sp = next((m for m in p["marcos"] if m["e"] == "senado_sem_parecer"), None)
            if falta == ["senado_ccj"] and sp and not pp:
                tipo = "sem_parecer_de_comissao"
                exp = f"O próprio registro do Senado diz que a PEC seguiu sem parecer de comissão ({sp['d']}: \"{sp['t'][:160]}\")."
            elif falta == ["senado_ccj"] and pp:
                tipo = "parecer_em_plenario"
                exp = (f"O parecer foi dado no Plenário do Senado ({pp['d']}: \"{pp['t'][:160]}\"), e não há registro de parecer da CCJ"
                       " nem do Plenário em substituição a ela.")
        cont[tipo] += 1
        out.append({"id": int(i), "pec": p["s"], "falta": falta, "tipo": tipo, "explicacao": exp,
                    "processos": [x["s"] for x in (sen or {}).get("processos", [])]})
    return out, dict(cont)


# ---------------------------------------------------------------------------------------------------------------------
# Estado final: a situação oficial mais recente entre as duas casas.
#   Câmara  ficha.statusProposicao: descricaoSituacao, dataHora (o registro em que a situação foi publicada)
#   Senado  processo: situacaoAtual, siglaSituacaoAtual, dataSituacaoAtual; quando a situação é só administrativa
#           ("TRAMITAÇÃO ENCERRADA", "AUTUAÇÃO FINALIZADA", "COMISSÃO TEMPORÁRIA EXTINTA"), o sentido vem da deliberação
#           do processo (deliberacao.siglaTipo: REJEITADO_*, ARQUIVADO_FIM_LEGISLATURA, PREJUDICADO, RETIRADO_PELO_AUTOR)
# O processo de origem de um fatiamento não entra: a situação dele é a da outra parte do texto. Nem o processo que publica
# outro número na Câmara e não o desta PEC (ligado só pelo ofício da chegada, quando o próprio
# Senado diz que aquela PEC é outra da Câmara).
# Vence a situação de data mais recente; no empate, a que encerra. Se ela encerra, "fim" = {e, casa, txt, d, u, ...}, e
# entre as que encerram depois da última que não encerra vale a decisão (promulgada > rejeitada > prejudicada >
# retirada > devolvida > arquivada; no empate, a mais recente);
# se não encerra (a PEC está numa das casas), não há "fim". Situação sem regra (ex.: "Transformado em nova proposição",
# "Tramitação Finalizada", "Desmembrada") não encerra e é contada em contagens.situacao_sem_regra.
# ---------------------------------------------------------------------------------------------------------------------
FIM_CAMARA = {"Arquivada": "arquivada", "Transformado em Norma Jurídica": "promulgada", "Retirado pelo(a) Autor(a)": "retirada",
              "Devolvida ao(à) Autor(a)": "devolvida"}
FIM_SENADO = {"ARQVD": "arquivada", "ARQV": "arquivada", "ARQV_CD": "arquivada", "PRJDA": "prejudicada", "TNJR": "promulgada",
              "RTPA": "retirada", "RJTDA": "rejeitada", "RJTDA(DT)": "rejeitada"}
SENADO_ADMINISTRATIVA = {"TRMENC", "AUTUAFIN", "COMEXT"}
FIM_DELIBERACAO = {"ARQUIVADO_FIM_LEGISLATURA": "arquivada", "PREJUDICADO": "prejudicada", "RETIRADO_PELO_AUTOR": "retirada",
                   "REJEITADO_COMISSAO_NAO_TERM": "rejeitada", "REJEITADO_PLENARIO": "rejeitada", "REJEITADO_INCONSTICIONALIDADE_CCJ": "rejeitada"}
# situações do Senado que mandam olhar a Câmara ("REMETIDA À CÂMARA DOS DEPUTADOS", "AGUARDANDO DECISÃO DA CÂMARA DOS
# DEPUTADOS"): com a situação da Câmara publicada, vale a dela, mesmo que mais antiga (o Senado pode reescrever a data:
# uma PEC arquivada na Câmara pode seguir "aguardando decisão da Câmara" no Senado por anos)
SENADO_NA_CAMARA = {"RMCD", "AGCD"}
# situações da Câmara que não dizem nem que a PEC anda nem que acabou, e por isso ficam contadas
CAMARA_SEM_REGRA = {"Transformado em nova proposição", "Tramitação Finalizada", "Desmembrada"}


def situacoes_oficiais(p):
    """As situações oficiais publicadas para esta PEC: a da Câmara e a de cada processo do Senado ligado (menos o de
    origem de um fatiamento), cada uma com casa, texto, data, link e o estado final que ela significa (ou None)."""
    out = []
    s = p.get("situacao") or {}
    if s.get("txt"):
        out.append({"casa": "CD", "txt": s["txt"], "d": s.get("d") or None, "org": s.get("org"), "u": p.get("u"),
                    "e": FIM_CAMARA.get(s["txt"].strip())})
    for x in (p.get("senado") or {}).get("processos", []):
        if not x.get("situacao") or any(str(v).startswith("fatiamento de ") for v in x.get("via") or []):
            continue
        if x.get("camara") and p["s"] not in x["camara"]:
            continue
        if x.get("sigla_situacao") in SENADO_NA_CAMARA and s.get("txt"):
            continue
        e = FIM_SENADO.get(x.get("sigla_situacao"))
        dl = x.get("deliberacao") or {}
        if e is None and x.get("sigla_situacao") in SENADO_ADMINISTRATIVA:
            e = FIM_DELIBERACAO.get(dl.get("sigla"))
        out.append({"casa": "SF", "txt": x["situacao"], "d": x.get("d_situacao"), "u": x.get("u"), "proc": x.get("s"), "e": e,
                    # "ARQUIVADO NA CÂMARA DOS DEPUTADOS": o Senado publica, mas o arquivamento foi na Câmara
                    **({"na": "CD"} if x.get("sigla_situacao") == "ARQV_CD" else {}),
                    **({"ec": str(x["ec"])} if e == "promulgada" and x.get("ec") else {}),
                    # a deliberação só explica a situação quando diz a mesma coisa ("Rejeitada pela CCJ por inconstitucionalidade")
                    **({"det": dl["txt"], "d_det": dl.get("d")} if dl.get("txt") and e and FIM_DELIBERACAO.get(dl.get("sigla")) == e else {})})
    return out


# quando as duas casas encerram, a decisão vale mais que o arquivamento que a segue (a Câmara arquiva a PEC que o Senado
# rejeitou)
PRIORIDADE_FIM = ["promulgada", "rejeitada", "prejudicada", "retirada", "devolvida", "arquivada"]


def estado_final(p):
    """O estado final da PEC pela situação oficial mais recente entre as duas casas, ou None se nenhuma a encerrou.
    Se a mais recente encerra, vale a de maior prioridade entre as que encerram depois da última que não encerra."""
    # situação sem data (a ficha às vezes não traz) fica como a mais antiga
    cands = sorted(situacoes_oficiais(p), key=lambda c: (c.get("d") or "", c["e"] is not None))
    if not cands or not cands[-1]["e"]:
        return None
    k = len(cands)
    while k > 0 and cands[k - 1]["e"]:
        k -= 1
    fim = cands[k:]
    return dict(max(fim, key=lambda c: (-PRIORIDADE_FIM.index(c["e"]), c.get("d") or "")))


def main(entrada, saida, senado=None):
    E = Path(entrada)
    regs = []
    # sempre o cache inteiro: coletas por faixas de anos (2019-2026, 1988-2018) somam no mesmo cache
    regs = [{"id": int(p.stem), **json.loads(p.read_text(encoding="utf-8"))} for p in sorted((E / "cache").glob("*.json"))]
    pecs, conf = {}, []
    nome_id = {}
    for r in regs:
        f = r["ficha"]; st = f.get("statusProposicao") or {}
        nome_id[f"PEC {f['numero']}/{f['ano']}"] = r["id"]
        aut = sorted(r["autores"], key=lambda a: a.get("ordemAssinatura") or 999)
        prim = aut[0] if aut else {}
        dep = re.search(r"/deputados/(\d+)", prim.get("uri") or "")
        M = marcos(r["tramitacoes"], f)
        et = {m["e"] for m in M}
        ate = max((ORDEM.index(e) for e in et if e in ORDEM), default=0)
        arq = [m for m in M if m["e"] in ("arquivada", "desarquivada")]
        promul_situacao = st.get("descricaoSituacao") == "Transformado em Norma Jurídica"
        if ("promulgada" in et) != promul_situacao:
            conf.append({"id": r["id"], "pec": f"PEC {f['numero']}/{f['ano']}", "regra": "promulgada" in et, "situacao": st.get("descricaoSituacao")})
        pecs[str(r["id"])] = {
            "s": f"PEC {f['numero']}/{f['ano']}", "em": f.get("ementa"), "apr": (f.get("dataApresentacao") or "")[:10],
            "inteiro": f.get("urlInteiroTeor"), "kw": f.get("keywords"),
            "autor": {"n": prim.get("nome"), "dep": dep.group(1) if dep else None, "tipo": prim.get("tipo")},
            "assinaturas": len(aut),
            "situacao": {"txt": st.get("descricaoSituacao"), "org": st.get("siglaOrgao"), "d": (st.get("dataHora") or "")[:10],
                         "ult": (st.get("despacho") or st.get("descricaoTramitacao") or "")[:300]},
            "marcos": M, "ate": ORDEM[ate], "arquivada": bool(arq and arq[-1]["e"] == "arquivada"),
            "principal": next((m.get("principal") for m in M if m["e"] == "apensada"), None),
            "u": f"https://www.camara.leg.br/proposicoesWeb/fichadetramitacao?idProposicao={r['id']}"}
    for p in pecs.values():   # liga a principal pelo id quando ela foi coletada
        if p["principal"]:
            p["principal_id"] = nome_id.get(p["principal"])
    # A mesma PEC pode ter mais de um registro na Câmara: quando volta do Senado como substitutivo, a Câmara
    # abre outro registro com o mesmo número (quando volta do Senado com substitutivo).
    por_nome = collections.defaultdict(list)
    for i, p in pecs.items():
        por_nome[p["s"]].append(i)
    for nome, ids in por_nome.items():
        if len(ids) > 1:
            for i in ids:
                pecs[i]["outros_registros"] = sorted(x for x in ids if x != i)
    filhos = collections.defaultdict(list)
    for i, p in pecs.items():
        if p.get("principal_id"):
            filhos[str(p["principal_id"])].append(i)
    for i, fs in filhos.items():
        if i in pecs:
            pecs[i]["apensadas"] = sorted(fs, key=lambda x: pecs[x]["apr"])
    # A mesma Emenda pode sair de dois registros com números diferentes: a PEC da Câmara vai ao Senado, volta como
    # PEC do Senado com outro número e é promulgada (a Emenda Constitucional aparece nos dois).
    por_ec = collections.defaultdict(list)
    for i, p in pecs.items():
        ec = next((m.get("ec") for m in p["marcos"] if m["e"] == "promulgada" and m.get("ec")), None)
        if ec:
            por_ec[ec.split("/")[0]].append(i)
    for ids in por_ec.values():
        if len(ids) > 1:
            for i in ids:
                pecs[i]["mesma_emenda"] = sorted(x for x in ids if x != i)
    # C1: cada divergência leva a explicação que os próprios registros dão; "explicacao": None é divergência sem causa
    for c in conf:
        p = pecs[str(c["id"])]
        prom = next((m for m in p["marcos"] if m["e"] == "promulgada"), None)
        outro = next((o for o in p.get("outros_registros", []) if any(m["e"] == "promulgada" for m in pecs[o]["marcos"])), None)
        if c["regra"] and prom:
            c["tipo"] = "situacao_nao_atualizada"
            c["explicacao"] = (f"A Câmara publica a situação \"{c['situacao']}\", mas a própria tramitação registra a promulgação"
                               f" (Emenda Constitucional {prom.get('ec')}): \"{prom['t'][:200]}\"")
        elif not c["regra"] and outro:
            em = next(m for m in pecs[outro]["marcos"] if m["e"] == "promulgada")
            c["tipo"] = "promulgada_em_outro_registro"
            c["explicacao"] = (f"A promulgação (Emenda Constitucional {em.get('ec')}) está no outro registro com o mesmo número,"
                               f" id {outro}: a PEC voltou do Senado e tramitou num registro novo.")
        else:
            c["tipo"], c["explicacao"] = "sem_explicacao", None
    sen = None
    if senado:
        procs = carregar_senado(senado)
        rel, orfaos = ligar_senado(pecs, regs, procs)
        rel["enviadas_ao_senado_sem_ligacao"] = sorted(int(i) for i, p in pecs.items()
                                                       if any(m["e"] == "enviada_senado" for m in p["marcos"]) and not p.get("senado"))
        conf2, c2 = conferir_senado(pecs)
        sen = {"fonte": "legis.senado.leg.br/dadosabertos (processo?sigla=PEC&ano=, processo/{id}: outrosNumeros, informesLegislativos)",
               "ligacao": rel, "sem_par_na_camara": orfaos, "contagens": c2, "conferencia": conf2}
    sem_regra = collections.Counter()
    for p in pecs.values():
        sit = situacoes_oficiais(p)
        if sit:
            p["situacoes"] = sit
        f = estado_final(p)
        if f:
            p["fim"] = f
        else:
            if ((p.get("situacao") or {}).get("txt") or "").strip() in CAMARA_SEM_REGRA:
                sem_regra[p["situacao"]["txt"].strip()] += 1
            # sem fim, mas a situação mais recente é a do Senado ("APROVADA" no Senado depois de "Aguardando
            # Apreciação pelo Senado Federal" na Câmara): a página mostra essa, não a da Câmara
            ult = max(sit, key=lambda c: c.get("d") or "", default=None)
            if ult and ult["casa"] == "SF" and (ult.get("d") or "") > ((p.get("situacao") or {}).get("d") or ""):
                p["agora"] = {k: ult[k] for k in ("casa", "txt", "d", "proc", "u") if ult.get(k)}
    cont = collections.Counter(p["ate"] for p in pecs.values())
    import datetime as _dt
    quando = [p.stat().st_mtime for p in (E / "cache").glob("*.json")]
    iso = lambda s: _dt.datetime.fromtimestamp(s, _dt.timezone.utc).isoformat(timespec="seconds")
    out = {"gerado_em": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
           # quando cada ficha foi baixada da Câmara: a mais antiga e a mais nova do cache usado
           "coleta": {"primeira": iso(min(quando)), "ultima": iso(max(quando))} if quando else None,
           "fonte": "dadosabertos.camara.leg.br (proposições PEC: ficha, autores, tramitações)", "ordem": ORDEM, "rotulos": ROTULO,
           "pecs": pecs, "contagens": {"pecs": len(pecs), "ate": dict(cont), "promulgadas": sum(1 for p in pecs.values() if p["ate"] == "promulgada"),
                                                                    "emendas_distintas": len(por_ec),
                                                                    "estado_final": dict(collections.Counter(f"{p['fim']['e']} ({p['fim']['casa']})" for p in pecs.values() if p.get("fim"))),
                                                                    "situacao_sem_regra": dict(sem_regra)},
           "conferencia": conf, **({"ordem_trilha": ORDEM_TRILHA, "senado": sen} if sen else {})}
    Path(saida).write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(out["contagens"], ensure_ascii=False), "| divergências C1:", len(conf),
          "| sem explicação:", sum(1 for c in conf if c["tipo"] == "sem_explicacao"))
    if sen:
        print("Senado:", json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in sen["ligacao"].items()}, ensure_ascii=False),
              "| C2:", json.dumps(sen["contagens"], ensure_ascii=False), "| processos sem par na Câmara:", len(sen["sem_par_na_camara"]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("entrada", help="pasta da coleta da Câmara (pecs.jsonl ou cache/)")
    ap.add_argument("saida", help="arquivo pecs.json")
    ap.add_argument("senado", nargs="?", help="pasta da coleta do Senado")
    a = ap.parse_args()
    main(a.entrada, a.saida, a.senado)
