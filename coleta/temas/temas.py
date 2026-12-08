#!/usr/bin/env python3
"""Tema estimado por regra de palavras (pré-registro em docs/verificacoes.md).

Uso como biblioteca: temas(ementa) -> lista de ids.
Avaliação: coleta/temas/avaliar.py
"""
from __future__ import annotations

import re
import unicodedata

MAPA_OFICIAL = {
    "Saúde": "saude", "Educação": "educacao",
    "Defesa e Segurança": "seguranca", "Direito Penal e Processual Penal": "seguranca",
    "Viação, Transporte e Mobilidade": "transporte",
    "Meio Ambiente e Desenvolvimento Sustentável": "ambiente", "Energia, Recursos Hídricos e Minerais": "ambiente",
    "Previdência e Assistência Social": "assistencia", "Direitos Humanos e Minorias": "assistencia",
    "Finanças Públicas e Orçamento": "economia", "Economia": "economia", "Trabalho e Emprego": "economia",
    "Indústria, Comércio e Serviços": "economia", "Agricultura, Pecuária, Pesca e Extrativismo": "economia",
    "Direito e Defesa do Consumidor": "economia",
    "Cidades e Desenvolvimento Urbano": "cidade", "Estrutura Fundiária": "cidade",
    "Arte, Cultura e Religião": "cultura", "Esporte e Lazer": "cultura", "Turismo": "cultura",
    "Homenagens e Datas Comemorativas": "homenagens",
    "Administração Pública": "administracao", "Política, Partidos e Eleições": "administracao",
    "Processo Legislativo e Atuação Parlamentar": "administracao",
}
NOMES = {"saude": "Saúde", "educacao": "Educação", "seguranca": "Segurança",
         "transporte": "Transporte e mobilidade", "ambiente": "Meio ambiente",
         "assistencia": "Assistência social e direitos", "economia": "Economia, trabalho e orçamento",
         "cidade": "Cidade, obras e moradia", "cultura": "Cultura, esporte e turismo",
         "homenagens": "Homenagens e datas", "administracao": "Administração e política"}

# Raízes de palavra (casam no início da palavra). Escritas olhando só o desenvolvimento.
PALAVRAS = {
    "saude": ["saude", "sus ", "hospital", "medico", "medica ", "medicos", "medicament", "medicina", "enferm", "vacina", "doenca", "paciente", "farmac",
              "odontolog", "sanitari", "epidemi", "cancer", "oncolog", "ubs", "upa ", "obstetr", "gestante",
              "saude mental", "dengue", "diabet", "terapi", "fisioterap", "nutric",
              "ambulancia", "clinic"],
    "educacao": ["educacao", "educacional", "escola", "escolar", "ensino", "aluno", "estudant", "professor", "universi",
                 "creche", "alfabetiza", "pedagog", "bolsa de estudo", "matricula", "curricul", "letiv",
                 "magisterio", "fundeb", "merenda"],
    "seguranca": ["seguranca publica", "policia", "policial", "crime", "criminal", "penal", "pena ", "penas ",
                  "prisao", "presidi", "homicid", "feminicid", "trafico", "arma", "guarda municipal",
                  "guarda civil", "furto", "roubo", "estupro", "codigo penal", "delito", "seguranca nas escolas",
                  "videomonitora", "militar", "bombeiro", "defesa civil", "forcas armadas"],
    "transporte": ["transito ", "transporte", "rodovi", "estrada", "veiculos automotores", "motorist", "onibus", "trafego",
                   "mobilidade", "ciclovia", "bicicleta", "pedestre", "aeroport", "ferrovi", "aviacao",
                   "cnh", "carteira nacional de habilitacao", "pavimenta", "uber", "taxi", "estacionamento", "semaforo"],
    "ambiente": ["meio ambiente", "ambiental", "ambientais", "sustentab", "florest", "desmat", "poluic", "reciclag", "residuos", "lixo",
                 "agua", "hidric", "saneamento", "esgoto", "climatic", "mudanca do clima", "mudancas do clima", "energia", "solar", "mineri",
                 "animal", "animais", "fauna", "flora", "arboriza", "nascente", "queimada", "combustiv",
                 "petroleo", "gas natural", "biodivers"],
    "assistencia": ["assistencia social", "previdencia", "aposentad", "pensao", "beneficio", "idoso", "idosa",
                    "crianca", "adolescente", "mulher", "mulheres", "pessoa com deficiencia", "pessoas com deficiencia",
                    "direitos humanos", "racismo", "racial", "indigena", "quilombol", "lgbt", "vulnerab",
                    "bolsa familia", "cras", "creas", "acessibilidade", "inclusao", "igualdade",
                    "discrimina", "morador de rua", "situacao de rua", "familia"],
    "economia": ["tribut", "imposto", "fiscal ", "fiscais", "orcament", "credito", "financ", "receita", "despesa",
                 "trabalh", "emprego", "salari", "empresa", "comerci", "industri", "consumidor", "agricult",
                 "agro", "rural", "produtor", "pecuar", "pesca", "economi", "iptu", "iss ", "icms", "taxa",
                 "microempre", "cooperativ", "ldo", "loa", "plano plurianual", "ppa", "suplementar", "contas"],
    "cidade": ["urban", "loteament", "moradia", "habitac", "imovel", "imoveis", "zoneamento", "plano diretor",
               "perimetro urbano", "obras publicas", "obra publica", "pavimentac", "iluminacao", "praca", "parque", "logradouro",
               "regularizacao fundiaria", "fundiari", "terreno", "edifica", "construc", "condominio", "cemiterio"],
    "cultura": ["cultura ", "cultural", "artist", "artes ", "musica", "musical", "teatro", "cinema", "patrimonio",
                "esport", "atleta", "futebol", "lazer", "turism", "festival", "carnaval", "religi", "igreja",
                "biblioteca", "museu", "folclor", "capoeira", "olimpi"],
    "homenagens": ["denomina", "titulo de cidadao", "cidadao honorario", "cidadania honoraria", "homenage",
                   "dia estadual", "dia municipal", "dia nacional", "semana municipal", "semana nacional",
                   "mes ", "inscreve o nome", "livro dos herois", "comenda", "medalha", "data comemorativa",
                   "calendario oficial", "utilidade publica", "honra ao merito", "voto de aplauso", "mocao de",
                   "capital nacional", "confere o titulo", "confere ao municipio"],
    "administracao": ["servidor", "servidores", "cargo", "cargos", "concurso publico", "licitac", "administracao publica",
                      "estrutura administrativa", "secretaria municipal", "eleic", "eleitoral", "partido",
                      "regimento interno", "mesa diretora", "comissao", "contratacao temporaria", "plano de carreira", "agentes publicos", "orgaos publicos",
                      "orgaos e entidades", "empresas publicas", "empresa publica", "autarquia", "improbidade",
                      "processo administrativo", "atos administrativos", "agente publico", "gestao publica", "gratificac", "estatuto do servidor"],
}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return " " + re.sub(r"\s+", " ", "".join(c for c in s if not unicodedata.combining(c))) + " "


_RX = {t: re.compile(r"(?<![a-z0-9])(?:" + "|".join(re.escape(p) for p in ps) + ")") for t, ps in PALAVRAS.items()}


def _texto(n: str, t: str) -> str:
    for e in EXCLUIR.get(t, ()):
        n = n.replace(e, " ")
    return n


# Ementa de outorga de rádio e TV: o nome da entidade ("Associação Cultural...")
# não diz o tema da matéria. Fica sem tema.
NEGATIVOS = re.compile(r"radiodifus")

# Expressões que contêm a palavra do tema sem ser do tema; apagadas só para aquele tema.
EXCLUIR = {"transporte": ["transito em julgado", "voto em transito", "mobilidade reduzida"]}


def temas(ementa: str) -> list[str]:
    n = norm(ementa)
    if NEGATIVOS.search(n):
        return []
    return [t for t, rx in _RX.items() if rx.search(_texto(n, t))]


def por_que(ementa: str) -> dict[str, list[str]]:
    n = norm(ementa)
    if NEGATIVOS.search(n):
        return {}
    return {t: sorted(set(m.group(0) for m in rx.finditer(_texto(n, t)))) for t, rx in _RX.items() if rx.search(_texto(n, t))}
