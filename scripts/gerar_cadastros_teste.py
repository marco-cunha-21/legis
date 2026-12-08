"""Gera do zero os cadastros fictícios de teste (tests/cadastros/<casa>.yaml), com semente fixa.

Nenhuma entrada vem de cadastro real, nem cifrada: o script recebe só a semente e as listas escritas à mão abaixo
(sílabas, títulos, sufixos, partículas, cargos, regras de anúncio genéricas) e sorteia, para cada casa inventada:

- quantas pessoas (8 a 40) e, para cada uma, prenome, sobrenomes, partícula, sufixo de parentesco, título, apelido,
  variações de grafia, partido, nome civil e se a grafia é difícil;
- os cargos da Mesa e as datas, dentro da legislatura;
- nas casas com procedência obrigatória, as fontes e alguns conflitos de nome de urna (TSE contra SAPL);
- as entidades citáveis (prefeito da cidade inventada, ex-vereadores) e, numa casa, topônimos inventados;
- no Senado de exemplo, o código de cada pessoa, da sequência fixa 990880, 990881...

Para os testes terem o que exercitar, cada casa garante pelo menos um caso de cada forma (duas pessoas com o mesmo
prenome, nome de uma palavra só, nome com partícula, com sufixo, com título abreviável, com grafia difícil), mas quem
cai em cada forma, e quantas vezes, é sorteado. Os testes perguntam ao cadastro gerado; não supõem nome nenhum.

Uso: python scripts/gerar_cadastros_teste.py [PASTA]   (padrão: tests/cadastros)
tests/test_cadastros_teste.py roda o gerador numa pasta temporária e compara com os arquivos do repositório.
"""
from __future__ import annotations

import datetime as dt
import random
import re
import sys
import unicodedata
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[1]
CONSOANTES = "bcdfglmnprstvz"
VOGAIS = "aeiou"
FINAIS = ("ix", "ux", "ox", "az", "ez", "uz")              # final de nome que nome brasileiro quase nunca tem
ACENTOS = {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú"}
TITULOS = [("Coronel", "Cel."), ("Doutora", "Dra."), ("Doutor", "Dr."), ("Major", "Maj."), ("Professor", "Prof."),
           ("Professora", "Profa."), ("Sargento", "Sgt."), ("Cabo", "Cb."), ("Pastor", "Pr."), ("Delegado", "Del.")]
SUFIXOS = [("Jr", "Júnior"), ("Filho", None), ("Neto", None)]
PARTICULAS = ("da", "de", "do", "dos")
PARTIDOS = ["PARTIDO A", "PARTIDO B", "PARTIDO C", "PARTIDO D", "PARTIDO E", "PARTIDO F"]
CARGOS_MESA = ["Presidente da Mesa Diretora", "1º Vice-Presidente da Mesa Diretora", "2º Vice-Presidente da Mesa Diretora",
               "1º Secretário da Mesa Diretora", "2º Secretário da Mesa Diretora", "3º Secretário da Mesa Diretora"]
CODIGO_INICIAL = 990880

ANUNCIO_VEREADOR = [
    r"com a palavra,?\s+(?:o\s+|a\s+)?(?:nobre\s+)?vereador(?:a)?",
    r"(?:concedo|concedeu|concedida|passo|repasso) a palavra (?:ao|à|a) (?:nobre )?vereador(?:a)?",
    r"tem a palavra (?:o|a) (?:nobre )?vereador(?:a)?",
    r"(?:convido|chamo) (?:o|a) vereador(?:a)? (.{0,40}?) (?:para|pra) (?:fazer uso d)?a tribuna",
    r"(?:convido|solicito|solicitou)\s+(?:ao|à|a)\s+(?:nobre\s+)?vereador(?:a)?",
    r"inscrito(?:a)? (?:o|a) vereador(?:a)?",
]
FIM_VEREADOR = ["devolvo a palavra", r"obrigad[oa],? (?:senhor|sr\.?) presidente", "era o que (?:eu )?tinha a dizer",
                "encerro (?:a )?minha fala"]
ANUNCIO_SENADOR = [
    r"pass(?:o|ar|amos|ando)\s+a\s+palavra(?:\s*,[^,]{1,60},)?\s+(?:a|ao|à|para\s+o|para\s+a|pro|pra)\s+"
    r"(?:(?:nobre|querid[oa]|nossa|nosso|grande|ilustre|eminente)\s+)*senador(?:a)?(?:\s+l[ií]der)?",
    r"conced(?:o|er|eu)\s+a\s+palavra(?:\s*,[^,]{1,60},)?\s+(?:a|ao|à|para\s+o|para\s+a)\s+"
    r"(?:(?:nobre|querid[oa]|nossa|nosso|grande|ilustre|eminente)\s+)*senador(?:a)?(?:\s+l[ií]der)?",
    r"com\s+a\s+palavra,?\s+(?:o|a)\s+(?:(?:nobre|querid[oa]|nossa|nosso|grande|ilustre|eminente)\s+)*senador(?:a)?",
    r"tem\s+a\s+palavra,?\s+(?:o|a)\s+(?:(?:nobre|querid[oa])\s+)*senador(?:a)?",
    r"pr[oó]xim[oa]\s+orador(?:a)?\s+inscrit[oa](?:\s+[ée])?,?\s+(?:o\s+|a\s+)?senador(?:a)?",
]
CONTINUACAO_SENADOR = [r"^\W*(?:v\.?\s*ex[aª]s?\.?|vossa\s+excel[eê]ncia)\s+(?:disp[õo]e|tem)\b.{0,40}\bminutos?\b",
                       r"^\W*(?:pelo\s+tempo\s+de\s+|por\s+)\w+\s+minutos?\W*$"]
FIM_SENADOR = [r"muito obrigad[oa],? (?:sr\.?|senhor) presidente", "era o que eu tinha a dizer"]

# Casa em que a presidência concede a palavra dizendo só "vereador <nome>", sem verbo.
ANUNCIO_SO_O_NOME = r"^\s*vereador(?:a)?\s+([^,.!?]{2,40})"

# Casas inventadas. "mesa": a casa tem cargos da Mesa; "procedencia": exige fonte em todo campo.
CASAS = {
    "vila-exemplo": dict(cidade="Vila Exemplo", tipo="vereador", mesa=True, procedencia=False, toponimos=False),
    "porto-exemplo": dict(cidade="Porto Exemplo", tipo="vereador", mesa=True, procedencia=False, toponimos=True,
                          so_o_nome=True),
    "colina-exemplo": dict(cidade="Colina Exemplo", tipo="vereador", mesa=False, procedencia=True, toponimos=False),
    "campo-exemplo": dict(cidade="Campo Exemplo", tipo="vereador", mesa=False, procedencia=True, toponimos=False,
                          so_o_nome=True),
    "senado-exemplo": dict(cidade="Senado Exemplo", tipo="senador", mesa=False, procedencia=True, toponimos=False),
}


def slug(s: str) -> str:
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn").lower()
    return "-".join(re.findall(r"[a-z0-9]+", s))


def sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


class Sorteio:
    def __init__(self, semente: str):
        self.r = random.Random(semente)
        self.usadas: set[str] = set()

    def palavra(self, acento: bool | None = None) -> str:
        while True:
            s = "".join(self.r.choice(CONSOANTES) + self.r.choice(VOGAIS) for _ in range(self.r.choice((1, 2))))
            s += self.r.choice(FINAIS)
            if acento if acento is not None else self.r.random() < 0.3:
                i = next(i for i, c in enumerate(s) if c in VOGAIS)
                s = s[:i] + ACENTOS[s[i]] + s[i + 1:]
            s = s.capitalize()
            if slug(s) not in self.usadas:
                self.usadas.add(slug(s))
                return s


def _pessoa(so: Sorteio, forma: str, prenome: str | None = None) -> dict:
    r = so.r
    pre = prenome or so.palavra()
    sobrenomes = [so.palavra() for _ in range(r.choice((1, 2)))]
    if forma == "uma_palavra":
        nome, civil = pre, f"{pre} {' '.join(sobrenomes)}"
    elif forma == "particula":
        nome = f"{pre} {r.choice(PARTICULAS)} {sobrenomes[0]}"
        civil = f"{nome} {so.palavra()}"
    elif forma == "sufixo":
        suf, extenso = r.choice(SUFIXOS)
        nome = f"{pre} {sobrenomes[0]} {suf}"
        civil = f"{pre} {' '.join(sobrenomes)} {extenso or suf}"
    else:
        nome, civil = f"{pre} {sobrenomes[0]}", f"{pre} {' '.join(sobrenomes)}"
    p = {"base": nome, "nome_civil": civil, "forma": forma, "variacoes": []}
    if " Jr" in nome:
        p["variacoes"].append(nome.replace(" Jr", " Júnior"))
    if sem_acento(nome) != nome and r.random() < 0.6:
        p["variacoes"].append(sem_acento(nome))              # a grafia sem acento, como o ASR costuma escrever
    if forma != "uma_palavra" and r.random() < 0.4:
        p["variacoes"].append(sobrenomes[0])                  # chamado só pelo sobrenome
    if r.random() < 0.15:
        p["variacoes"].append(so.palavra(acento=False))       # apelido de plenário
    return p


def gerar_casa(chave: str) -> dict:
    cfg = CASAS[chave]
    so = Sorteio(f"legis-cadastro-teste-{chave}")
    r = so.r
    n = r.randint(20, 40) if cfg["tipo"] == "senador" else r.randint(8, 40)
    formas = ["uma_palavra", "particula", "sufixo", "titulo", "comum"]        # uma de cada, garantida
    formas += [r.choice(["comum", "comum", "comum", "particula", "sufixo", "uma_palavra"]) for _ in range(n - 6)]
    pessoas = [_pessoa(so, f) for f in formas]
    pessoas.append(_pessoa(so, "comum", prenome=pessoas[-1]["base"].split()[0]))   # o par com o mesmo prenome
    r.shuffle(pessoas)

    com_titulo = [i for i, p in enumerate(pessoas) if p["forma"] == "titulo"]
    outros = [i for i in range(len(pessoas)) if i not in com_titulo]
    com_titulo += r.sample(outros, r.randint(0, max(1, len(pessoas) // 8)))
    leg_ini, leg_fim = dt.date(2025, 1, 1), dt.date(2028, 12, 31)
    mesa = r.sample(range(len(pessoas)), min(len(CARGOS_MESA), len(pessoas))) if cfg["mesa"] else []
    dificil = set(r.sample(range(len(pessoas)), r.randint(1, 3)))
    conflitos = set(r.sample(range(len(pessoas)), r.randint(1, 3))) if cfg["procedencia"] else set()

    vereadores = []
    for i, p in enumerate(pessoas):
        t, a = r.choice(TITULOS) if i in com_titulo else (None, None)
        nome = f"{t} {p['base']}" if t else p["base"]
        v = {"id": slug(p["base"]), "nome_parlamentar": nome, "nome_civil": p["nome_civil"], "partido": r.choice(PARTIDOS)}
        vs = ([p["base"], f"{a} {p['base']}"] if t else []) + p["variacoes"]
        vs = [x for k, x in enumerate(vs) if x != nome and x not in vs[:k]]
        if vs:
            v["variacoes"] = vs
        if i in dificil:
            v["grafia_dificil"] = True
        if i in mesa:
            ini = leg_ini + dt.timedelta(days=r.randrange(60))
            c = {"cargo": CARGOS_MESA[mesa.index(i)], "inicio": ini}
            if r.random() < 0.5:
                c["fim"] = ini + dt.timedelta(days=r.randrange(500, 730))
            v["cargos"] = [c]
        if cfg["procedencia"]:
            v["mandato"] = {"inicio": leg_ini, "fim": leg_fim}
            cod = CODIGO_INICIAL + len(vereadores)
            fonte = "senado" if cfg["tipo"] == "senador" else "manual"
            det = f"CodigoParlamentar {cod}" if cfg["tipo"] == "senador" else "sorteado por scripts/gerar_cadastros_teste.py"
            if i in conflitos:
                outro = f"{so.palavra()} {so.palavra()}"
                v.setdefault("variacoes", []).append(outro)
                v["conflito"] = ["nome_parlamentar"]
                v["revisao_humana"] = [f"nome de urna diverge: TSE '{outro}', SAPL '{nome}'. As duas estão indexadas."]
            f = {campo: [{"fonte": fonte, "valor": "; ".join(v[campo]) if campo == "variacoes" else str(v[campo]),
                          "detalhe": det}]
                 for campo in ("nome_parlamentar", "nome_civil", "partido", "variacoes") if campo in v}
            f["mandato"] = [{"fonte": "manual", "valor": f"{leg_ini}..{leg_fim}", "detalhe": det}]
            if i in conflitos:
                f["nome_parlamentar"].append({"fonte": "tse", "valor": outro, "detalhe": "NM_URNA_CANDIDATO, inventado"})
            v["fontes"] = f
        vereadores.append(v)

    out = {"cidade": cfg["cidade"], "uf": "ZZ"}
    if cfg["procedencia"]:
        out["procedencia_obrigatoria"] = True
    out.update({"canal_youtube": "", "fuso": "America/Sao_Paulo",
                "legislatura": {"numero": r.randint(10, 30), "inicio": leg_ini, "fim": leg_fim}})
    out["ritual"] = ({"anuncio": ANUNCIO_SENADOR, "continuacao": CONTINUACAO_SENADOR, "fim": FIM_SENADOR}
                     if cfg["tipo"] == "senador"
                     else {"anuncio": ANUNCIO_VEREADOR + ([ANUNCIO_SO_O_NOME] if cfg.get("so_o_nome") else []),
                           "fim": FIM_VEREADOR})
    out["vereadores"] = vereadores
    if cfg["tipo"] == "vereador":
        nm = f"{so.palavra()} {so.palavra()}"
        ent = [{"id": slug(nm), "nome": nm, "tipo": "executivo", "cargo": f"Prefeito de {cfg['cidade']}",
                "periodo": {"inicio": leg_ini}}]
        for _ in range(r.randint(2, 6)):
            nm = f"{so.palavra()} {so.palavra()}"
            ent.append({"id": slug(nm), "nome": nm, "tipo": "vereador_anterior",
                        "legislaturas": [out["legislatura"]["numero"] - 1]})
        out["entidades"] = ent
    if cfg["toponimos"]:
        pre = vereadores[0]["id"].split("-")[0].capitalize()   # rua com o prenome de uma pessoa do cadastro
        pre = next(w for w in vereadores[0]["nome_parlamentar"].split() if slug(w) == slug(pre))
        rua, dist, esc = f"{pre} {so.palavra()} {so.palavra()}", so.palavra(), so.palavra()
        out["toponimos"] = [
            {"id": "dist-" + slug(dist), "nome": dist, "tipo": "distrito", "fonte": "referencia_humana",
             "variacoes": [f"{dist[:2]} {dist[2:].capitalize()}"]},
            {"id": "log-" + slug(rua), "nome": rua, "tipo": "logradouro", "fonte": "referencia_humana"},
            {"id": "equ-" + slug(esc), "nome": f"Escola {esc}", "tipo": "equipamento", "fonte": "referencia_humana"},
        ]
    out["vocabulario_extra"] = [{"termo": "Comurex", "colide_com": "com urex"},
                                {"termo": "Sedemix", "colide_com": "se demix"}, {"termo": "CCJR", "colide_com": "cê cê jota erre"},
                                {"termo": "Seplanux"}]
    return out


CABECALHO = ("# Cadastro fictício de teste, gerado por scripts/gerar_cadastros_teste.py com semente fixa. Casa, pessoas,\n"
             "# nomes, títulos, cargos, datas, partidos, códigos, conflitos e topônimos são sorteados de listas escritas\n"
             "# à mão no próprio script; nada vem de cadastro real.\n")


def gerar(pasta: Path) -> list[Path]:
    pasta.mkdir(parents=True, exist_ok=True)
    out = []
    for c in CASAS:
        p = pasta / f"{c}.yaml"
        p.write_text(CABECALHO + yaml.safe_dump(gerar_casa(c), allow_unicode=True, sort_keys=False, width=120),
                     encoding="utf-8")
        out.append(p)
    return out


if __name__ == "__main__":
    for p in gerar(Path(sys.argv[1]) if len(sys.argv) > 1 else RAIZ / "tests" / "cadastros"):
        print(p)
