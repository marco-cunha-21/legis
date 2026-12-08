#!/usr/bin/env python3
"""Índices extras do Senado Federal por senador (legislatura 57, desde 01/02/2023).

Não cobre presença em plenário, relatorias, autorias nem votos (isso é de coleta/indices/senado.py).

Blocos (um arquivo cada em --saida):
  comissoes-cargos.json   comissões (titular/suplente) com datas; cargos (presidente, vice, relator de comissão mista,
                          Mesa do Senado e do Congresso) com datas; lideranças com datas; Mesa atual.
  presenca-comissoes.json presença em reuniões de comissão lida da ata oficial (a API não publica lista estruturada;
                          a ata publicada pela Secretaria-Geral da Mesa traz "com a presença dos Senadores ...",
                          "não-membros" e "Deixam de comparecer ..."). Denominador = reuniões realizadas, com ata
                          publicada, lida e conciliada, de colegiado do qual a API o dá como titular na data, em que a
                          ata o põe como presente ou ausente (ou diz "deixam de comparecer os demais Senadores").
                          Suplência fica em contagem à parte.
  carreira.json           mandatos e exercícios, filiações, histórico acadêmico, profissões, licenças na janela.
  ceaps.json              cota para o exercício da atividade parlamentar (CEAPS), por ano e tipo de despesa, do CSV
                          oficial em www.senado.leg.br/transparencia/LAI/verba (o mesmo que o portal de dados abertos
                          serve por adm.senado.gov.br, que a máquina de coleta não alcança). Sem fornecedor nem CPF/CNPJ.
  viagens.json            missões oficiais: (a) licenças de "Missão política ou cultural de interesse parlamentar"
                          da API, com datas; (b) passagens e seguros emitidos pelo Senado fora da CEAPS, do relatório
                          anual consolidado (CSV em www12.senado.leg.br; 2023, 2024 e 2025; o ano corrente só sai na
                          página de cada senador em www25, que não é lida aqui).
  produtividade.json      das proposições de autoria (inclui coautoria) apresentadas na janela, quantas viraram
                          norma, quantas tramitam, quantas foram arquivadas/prejudicadas/retiradas/rejeitadas,
                          com a mesma conta para as de primeiro autor.

Fontes: API de dados abertos do Senado (https://legis.senado.leg.br/dadosabertos/...), atas de comissão
(https://legis.senado.leg.br/sdleg-getter/documento/download/...), CSV da CEAPS e do controle de passagens.

Uso:
  python3 coleta/indices/senado_extra.py coletar --minutos 120 [--blocos perfil,agenda,ceaps,passagens,processos,atas]
  python3 coleta/indices/senado_extra.py montar

Ritmo: um pedido por vez; no máximo um a cada 2 s em legis.senado.leg.br (o robots.txt dali responde 403, que pela
RFC 9309 é "sem regras"; o ritmo é o mesmo cuidado de coleta/discursos/senado.py) e um a cada 2 s em www12 e www.
Nada em www25 (o coletor de discursos usa esse host). Cache em disco: rodar de novo continua de onde parou.
"""
from __future__ import annotations

import os
import argparse
import csv
import datetime as dt
import io
import json
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis import rede  # noqa: E402
from legis.causa_pessoal import causa_publica, licenca_publica  # noqa: E402

UA = rede.agente()
API = "https://legis.senado.leg.br/dadosabertos"
LEGISLATURA = "57"
DESDE = "2023-02-01"



def texto_ata(b: bytes) -> str:
    """Texto de uma ata em PDF: pdftotext (poppler) quando existe, senão pypdf; espaços colapsados.
    Era chamada e não existia até 12/11/2026: toda ata nova em PDF caía no except genérico e o
    índice de presença em comissão parava de crescer sem aviso. Sem nenhuma das duas ferramentas, levanta erro
    explícito (vai para o registro da coleta com a causa), em vez de devolver texto vazio."""
    import shutil
    if shutil.which("pdftotext"):
        with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
            f.write(b); f.flush()
            r = subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, timeout=120)
        if r.returncode == 0:
            return " ".join(r.stdout.decode("utf-8", "replace").split())
    try:
        import pypdf  # noqa: PLC0415
    except ImportError as e:
        raise RuntimeError("sem pdftotext nem pypdf para ler a ata em PDF") from e
    leitor = pypdf.PdfReader(io.BytesIO(b))
    return " ".join(" ".join((pg.extract_text() or "") for pg in leitor.pages).split())

def anos_ceaps(hoje_=None):
    """Anos de CEAPS a ler: do ano em que a janela começa até o ano corrente (derivado da data, nunca fixo)."""
    return tuple(range(int(DESDE[:4]), (hoje_ or dt.date.today()).year + 1))


def ceaps_renovar(ano, existe, hoje_=None):
    """Baixa de novo o CSV do ano corrente e do anterior (lançamentos tardios: a cota de dezembro sai em janeiro e
    fevereiro); anos mais velhos só se faltarem no cache. Mesma regra de coleta/fontes_federais/senado_adm.py."""
    return (not existe) or ano >= (hoje_ or dt.date.today()).year - 1


ANOS = anos_ceaps()   # na importação; coletar e montar chamam anos_ceaps() de novo

SP = Path(os.environ.get("LEGIS_TRABALHO", "tmp/trabalho"))
CACHE = SP / "indices" / "cache-senado-extra"
SAIDA = SP / "indices" / "senado-extra"
RAIZ = Path(__file__).resolve().parents[2]
CAMARA_CADASTRO = RAIZ / "dados" / "cadastros" / "camara.json"

INTERVALO = {"legis.senado.leg.br": 2.0, "www12.senado.leg.br": 2.0, "www.senado.leg.br": 2.0}
PROIBIDOS = {"www25.senado.leg.br"}

CEAPS_URL = "https://www.senado.leg.br/transparencia/LAI/verba/despesa_ceaps_{ano}.csv"
# Relatório anual de controle de passagens e seguros (links da página
# https://www12.senado.leg.br/transparencia/sen/asqualog/asqualog/passagens-senadores/controle-de-passagens-e-seguros-senadores)
PASSAGENS_PAGINA = ("https://www12.senado.leg.br/transparencia/sen/asqualog/asqualog/passagens-senadores/"
                    "controle-de-passagens-e-seguros-senadores")
PASSAGENS_URL = {
    2023: "https://www12.senado.leg.br/transparencia/resolveuid/b62e328a2e16457bb63b12b3007ac03a",
    2024: "https://www12.senado.leg.br/transparencia/resolveuid/21f7d1af9db64bcea7836a5ade06048e",
    2025: ("https://www12.senado.leg.br/transparencia/sen/asqualog/passagens-senadores/csv/senadores-2025.csv/"
           "@@download/file/Senadores%202025.csv"),
}
PERFIL_SERVICOS = ("comissoes", "cargos", "filiacoes", "historicoAcademico", "profissao", "licencas")

# Grafias do CSV oficial que não são o nome parlamentar da API. Conferidas à mão contra NomeCompletoParlamentar e UF
# de /senador/lista/legislatura/57 em 12/11/2026; cada uma sai marcada "casamento": "alias" no índice.
class _DadosJson:
    """Lido de dados/ só no primeiro uso (importar o módulo não toca o disco)."""
    def __init__(self, rel, conv=None):
        self._rel, self._conv, self._v = rel, conv, None

    def _carregar(self):
        if self._v is None:
            import json as _j
            from pathlib import Path as _P
            v = _j.loads((_P(__file__).resolve().parents[2] / self._rel).read_text(encoding="utf-8"))
            self._v = self._conv(v) if self._conv else v
        return self._v

    def __getattr__(self, k):
        return getattr(self._carregar(), k)

    def __iter__(self):
        return iter(self._carregar())

    def __contains__(self, k):
        return k in self._carregar()

    def __getitem__(self, k):
        return self._carregar()[k]

    def __len__(self):
        return len(self._carregar())


ALIASES = _DadosJson("dados/cidades/senado-aliases-ceaps.json", lambda d: {k: tuple(v) for k, v in d.items()})

TIPOS_NORMATIVOS = {"PL", "PLP", "PEC", "PDL", "PRS", "PLS", "PLN", "PDN", "PRN", "PLC", "PDS", "PLV"}


class Bloqueado(Exception):
    pass


def agora():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def hoje():
    return dt.date.today().isoformat()


def lista(x):
    return x if isinstance(x, list) else ([x] if x else [])


def norm(s):
    """Nome para comparação: sem acento, minúsculo, espaços simples, sem pontuação de borda."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = s.replace("’", "'").replace("`", "'")
    s = re.sub(r"[\s ]+", " ", s)
    return s.strip(" .;:,")


def sobrepoe(ini, fim, d0=DESDE, d1=None):
    d1 = d1 or hoje()
    ini = (ini or "0000")[:10]
    fim = (fim or "9999")[:10]
    return ini <= d1 and fim >= d0


# ---------------------------------------------------------------- rede

class Cliente:
    def __init__(self, cache=CACHE, abrir=None, dormir=time.sleep, relogio=time.monotonic):
        self.cache = Path(cache)
        self.abrir = abrir or urllib.request.urlopen
        self.dormir, self.relogio = dormir, relogio
        self.ultimo = {}
        self.pedidos = 0

    def _esperar(self, host):
        iv = INTERVALO.get(host, 2.0)
        t = self.ultimo.get(host)
        if t is not None:
            falta = iv - (self.relogio() - t)
            if falta > 0:
                self.dormir(falta)
        self.ultimo[host] = self.relogio()

    def baixar(self, url, accept="application/json", tent=4, timeout=120):
        host = urllib.parse.urlparse(url).hostname
        if host in PROIBIDOS:
            raise RuntimeError(f"host fora do escopo deste coletor: {host}")
        erro = None
        for t in range(tent):
            self._esperar(host)
            rede.conferir(url)
            self.pedidos += 1
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
                with self.abrir(req, timeout=timeout) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code in (401, 403, 429):
                    raise Bloqueado(f"BLOQUEADO: HTTP {e.code} em {url} às {agora()}") from e
                if e.code == 404:
                    raise
                erro = e
            except Exception as e:  # noqa: BLE001  (timeout, conexão)
                erro = e
                if "Tunnel connection failed" in str(e) or "CONNECT tunnel failed" in str(e):
                    raise Bloqueado(f"sem rota até o host a partir da rede de coleta (túnel HTTP recusado): {url} às {agora()}") from e
            self.dormir(10 * (t + 1))
        raise erro

    def json(self, caminho, nome=None):
        """GET na API com cache em disco (cache/api/<nome>.json)."""
        url = caminho if caminho.startswith("http") else API + caminho
        nome = nome or re.sub(r"[^A-Za-z0-9_.=-]+", "_", caminho.strip("/"))[:180]
        arq = self.cache / "api" / f"{nome}.json"
        if arq.exists():
            return json.loads(arq.read_text(encoding="utf-8"))
        d = json.loads(self.baixar(url))
        arq.parent.mkdir(parents=True, exist_ok=True)
        tmp = arq.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(arq)
        return d


# ---------------------------------------------------------------- população

def senadores_legislatura(d):
    """Lista /senador/lista/legislatura/57 -> {codigo: {nome, nome_completo_omitido, uf}}."""
    out = {}
    for p in lista(((d.get("ListaParlamentarLegislatura") or {}).get("Parlamentares") or {}).get("Parlamentar")):
        ip = p.get("IdentificacaoParlamentar") or {}
        ufs = [m.get("UfParlamentar") for m in lista((p.get("Mandatos") or {}).get("Mandato"))]
        out[str(ip.get("CodigoParlamentar"))] = {"nome": ip.get("NomeParlamentar"), "uf": next((u for u in ufs if u), None)}
    return out


def mandato_fantasma(m) -> bool:
    """Registro de /senador/{c}/mandatos sem CodigoMandato, sem DescricaoParticipacao e sem nenhum exercício. Caso
    visto: um senador vem com um registro assim ao lado do mandato real de suplente, e outro tem um que copia o próprio
    mandato. Não é mandato: não entra."""
    return not m.get("CodigoMandato") and not m.get("DescricaoParticipacao") and not lista((m.get("Exercicios") or {}).get("Exercicio"))


def mandatos(d):
    out = []
    for m in lista((((d.get("MandatoParlamentar") or {}).get("Parlamentar") or {}).get("Mandatos") or {}).get("Mandato")):
        if mandato_fantasma(m):
            continue
        legs = [x for x in (m.get("PrimeiraLegislaturaDoMandato"), m.get("SegundaLegislaturaDoMandato")) if x]
        ex = [{"inicio": e.get("DataInicio"), "fim": e.get("DataFim"),
               "causa_fim": causa_publica(e.get("DescricaoCausaAfastamento") or e.get("SiglaCausaAfastamento"))}
              for e in lista((m.get("Exercicios") or {}).get("Exercicio"))]
        out.append({"codigo_mandato": m.get("CodigoMandato"), "uf": m.get("UfParlamentar"),
                    "participacao": m.get("DescricaoParticipacao"),
                    "legislaturas": [x.get("NumeroLegislatura") for x in legs],
                    "inicio": min((x.get("DataInicio") for x in legs), default=None),
                    "fim": max((x.get("DataFim") for x in legs), default=None),
                    "titular": ((m.get("Titular") or {}).get("CodigoParlamentar")),
                    "exercicios": ex})
    return out


def exerceu_na_janela(ms):
    return any(sobrepoe(e["inicio"], e["fim"]) for m in ms if LEGISLATURA in m["legislaturas"] for e in m["exercicios"])


def dias_exercicio(ms, d0=DESDE, d1=None):
    d1 = d1 or hoje()
    dias = set()
    for m in ms:
        for e in m["exercicios"]:
            a = max(e["inicio"] or d0, d0)
            b = min(e["fim"] or d1, d1)
            x = dt.date.fromisoformat(a[:10])
            y = dt.date.fromisoformat(b[:10])
            while x <= y:
                dias.add(x.isoformat())
                x += dt.timedelta(days=1)
    return dias


# ---------------------------------------------------------------- bloco 1: comissões e cargos

def membros_comissoes(d):
    p = ((d.get("MembroComissaoParlamentar") or {}).get("Parlamentar") or {})
    out = []
    for c in lista((p.get("MembroComissoes") or {}).get("Comissao")):
        ic = c.get("IdentificacaoComissao") or {}
        out.append({"codigo": str(ic.get("CodigoComissao")), "sigla": ic.get("SiglaComissao"), "nome": ic.get("NomeComissao"),
                    "casa": ic.get("SiglaCasaComissao"), "participacao": c.get("DescricaoParticipacao"),
                    "inicio": c.get("DataInicio"), "fim": c.get("DataFim")})
    return out


def cargos(d):
    p = ((d.get("CargoParlamentar") or {}).get("Parlamentar") or {})
    out = []
    for c in lista((p.get("Cargos") or {}).get("Cargo")):
        ic = c.get("IdentificacaoComissao") or {}
        out.append({"codigo": str(ic.get("CodigoComissao")), "sigla": ic.get("SiglaComissao"), "nome": ic.get("NomeComissao"),
                    "casa": ic.get("SiglaCasaComissao"), "cargo": c.get("DescricaoCargo"),
                    "inicio": c.get("DataInicio"), "fim": c.get("DataFim")})
    return out


def classe_cargo(c):
    s = norm(c["cargo"])
    mesa = c["sigla"] in ("CDIR", "Mesa") or "mesa diretora" in norm(c["nome"]) or "comissao diretora" in norm(c["nome"])
    if mesa:
        return "mesa"
    if s == "presidente":
        return "presidente"
    if "vice-presidente" in s or "vice presidente" in s:
        return "vice"
    if s.startswith("relator"):
        return "relator"
    return "outro"


def liderancas(d):
    """/composicao/lideranca?codigoParlamentar=X (substituto do /senador/{c}/liderancas, descontinuado)."""
    out = []
    for x in lista(d):
        if x.get("casa") not in ("SF", "CN"):
            continue
        out.append({"tipo": x.get("descricaoTipoLideranca"), "unidade": x.get("descricaoTipoUnidadeLideranca"),
                    "casa": x.get("casa"), "partido": x.get("siglaPartido"), "bloco": x.get("siglaBloco") or x.get("nomeBloco"),
                    "ordem_vice": x.get("numeroOrdemViceLider"), "inicio": x.get("dataDesignacao"), "fim": x.get("dataTermino")})
    return out


def mesa_atual(d):
    out = []
    for col in lista(((d.get("MesaSenado") or {}).get("Colegiados") or {}).get("Colegiado")):
        for c in lista((col.get("Cargos") or {}).get("Cargo")):
            out.append({"colegiado": col.get("SiglaColegiado"), "cargo": " / ".join(lista(c.get("Cargo"))),
                        "codigo": str(c.get("Http")), "nome": re.sub(r"^Senador[a]? ", "", c.get("NomeParlamentar") or "")})
    return out


# ---------------------------------------------------------------- bloco 3: carreira

def filiacoes(d):
    p = ((d.get("FiliacaoParlamentar") or {}).get("Parlamentar") or {})
    return [{"partido": (f.get("Partido") or {}).get("SiglaPartido"), "inicio": f.get("DataFiliacao"), "fim": f.get("DataDesfiliacao")}
            for f in lista((p.get("Filiacoes") or {}).get("Filiacao"))]


def historico(d):
    p = ((d.get("HistoricoAcademicoParlamentar") or {}).get("Parlamentar") or {})
    return [{"curso": c.get("NomeCurso"), "grau": c.get("GrauInstrucao"), "instituicao": c.get("Estabelecimento")}
            for c in lista((p.get("HistoricoAcademico") or {}).get("Curso"))]


def profissoes(d):
    p = ((d.get("HistoricoAcademicoParlamentar") or d.get("ProfissaoParlamentar") or {}).get("Parlamentar") or {})
    return [{"profissao": x.get("NomeProfissao"), "principal": x.get("IndicadorAtividadePrincipal") == "Sim"}
            for x in lista((p.get("Profissoes") or {}).get("Profissao"))]


def licencas(d):
    """Licenças e missões publicadas. Licença de saúde, de família ou particular sai só como "Licença", sem a sigla
    do tipo (legis/causa_pessoal.licenca_publica, docs/privacidade.md); missão fica como o Senado publica."""
    p = ((d.get("LicencaParlamentar") or {}).get("Parlamentar") or {})
    out = []
    for x in lista((p.get("Licencas") or {}).get("Licenca")):
        tipo, sigla = licenca_publica(x.get("DescricaoTipoAfastamento"), x.get("SiglaTipoAfastamento"))
        out.append({"codigo": x.get("Codigo"), "inicio": x.get("DataInicio"), "fim": x.get("DataFim"),
                    "tipo": tipo, "sigla": sigla})
    return out


def dias(ini, fim, d0=DESDE, d1=None):
    d1 = d1 or hoje()
    a = max((ini or d0)[:10], d0)
    b = min((fim or d1)[:10], d1)
    if a > b:
        return 0
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days + 1


def eh_missao(lic):
    return "missao" in norm(lic.get("tipo"))


# ---------------------------------------------------------------- bloco 2: presença em comissão (ata)

CARGO = r"(?:Senador(?:es|as|a)?|Parlamentar(?:es)?|Deputad[oa]s?(?: Federa(?:l|is))?)"
R_PRES = re.compile(r"com a presen[çc]a d[oa]s? " + CARGO + r" ", re.I)
R_REUNE = re.compile(r"re[úu]ne(?:m)?-\s?se ", re.I)
R_MARCA_NM = re.compile(r",?\s*n[ãa]o-?\s?membros?\b", re.I)
# início da lista de não-membros: ", e ainda dos Senadores", "e, ainda, dos Senadores", "e ainda os Senadores", "e dos Senadores"
R_INICIO_NM = re.compile(r"[,;]?\s*(?:e,?\s*)?(?:ainda,?\s*)?(?:d)?[oa]s?\s+" + CARGO + r"\s+", re.I)
# "e ainda dos Senadores não membros A, B" / "e ainda do Senador não membro da Comissão A"
R_NM_ANTES = re.compile(r"[,;]?\s*e,?\s*(?:ainda,?\s*)?d[oa]s?\s+" + CARGO + r"\s+n[ãa]o-?\s?membros?(?:\s+d[ae]s?\s+Comiss(?:[ãa]o|[õo]es))?\s+", re.I)
R_NAO_MEMBRO2 = re.compile(r"\.\s*N[ãa]o-?\s?membros?:\s*", re.I)   # variante "<nome>. Não membro: Fulano."
R_DEIXA = re.compile(r"Deixa(?:m)?,?(?:\s+ainda,?)?\s+de\s+comparecer\s+(?:[oa]s?\s+)?(demais\s+)?(?:" + CARGO + r"|membros)", re.I)
R_FIM_ABERTURA = re.compile(r"Havendo n[úu]mero|Passa-se [àa]|A [Pp]resid[êe]ncia submete|declara-se aberta|[ée] aberta a reuni", re.I)
R_PRESID = re.compile(r"sob a?s? Presid[êe]ncias? d[oa]s? (Senador(?:es|as|a)?|Deputad[oa]s?|Parlamentar(?:es)?) (.+?),?\s+re[úu]ne(?:m)?-\s?se", re.I)
R_JUST_ULT = re.compile(r",?\s*tendo (?:este|esta) [úu]ltim[oa] justificad[oa] (?:sua|a) aus[êe]ncia", re.I)
R_JUST_TODOS = re.compile(r",?\s*(?:conforme|nos termos d[oa]|em virtude d[eao]|por motivo d[eao]|por estar|em miss[ãa]o|"
                          r"justificad|com aus[êe]ncia justificada|de licen[çc]a|em licen[çc]a)", re.I)
R_JUST_FRASE = re.compile(r"justific\w*\s+(?:a\s+)?aus[êe]ncia\s+(.+)", re.I)
ABREV = {"dr", "dra", "jr", "sr", "sra", "prof", "profa", "gal", "gen", "cel", "cap", "maj", "ten", "sgt", "pr", "sto", "sta", "st"}


def ate_fim_da_frase(t):
    """Corta no primeiro ponto final que não é de abreviatura ("<nome>", "<nome>.")."""
    for m in re.finditer(r"\.(?:\s|$)", t):
        ant = re.search(r"(\w+)$", t[: m.start()])
        if ant and ant.group(1).lower() in ABREV:
            continue
        return t[: m.start()]
    return t


def separar_nomes(trecho):
    """'A, B, C e D' -> ['A', 'B', 'C', 'D e ...'] (o ' e ' final é resolvido no casamento)."""
    trecho = re.sub(r"\([^)]*\)", " ", trecho or "").strip(" ,.;")
    if not trecho:
        return []
    partes = [p.strip(" ,.;") for p in re.split(r",\s*", trecho)]
    return [p for p in partes if p]


def ler_paragrafo(t):
    """Extrai da abertura da ata os nomes dos presentes (membros), não-membros, ausentes, justificados e presidência.

    Formas aceitas (atas da SGM): "... reúne-se a Comissão X com a presença dos Senadores A, B e C, e ainda dos
    Senadores D, não-membros da comissão. Deixam de comparecer os Senadores e e F." (com as variantes "e, ainda,",
    "e ainda os", "e dos", "Não membro:"), e a forma sem lista de presentes ("... reúne-se a Comissão X. Deixam de
    comparecer os Senadores ..."). Devolve None quando a ata não traz nenhuma das duas. 'suspeito' = algum trecho
    que deveria ser nome não parece nome (a reunião é descartada na apuração)."""
    m = R_PRES.search(t)
    if m:
        ini, fim_cab = m.start(), m.end()
    else:
        r = R_REUNE.search(t)
        if not r:
            return None
        ini, fim_cab = r.start(), r.end()
    resto = t[fim_cab:fim_cab + 12000]
    fa = R_FIM_ABERTURA.search(resto)
    if not fa or fa.start() > 8000:
        return None
    abertura = resto[: fa.start()]
    dxs = list(R_DEIXA.finditer(abertura))
    corpo = abertura[: dxs[0].start()] if dxs else abertura
    if not m:
        corte = re.search(r"\.\s", abertura)
        if not dxs or not corte or dxs[0].start() > corte.end() + 2:
            return None   # a frase de abertura não é seguida da lista de ausentes
        corpo = ""
    presentes, nao_membros = corpo, ""
    mk = R_MARCA_NM.search(corpo)
    n2 = R_NAO_MEMBRO2.search(corpo)
    n3 = R_NM_ANTES.search(corpo)
    if n3:
        presentes, nao_membros = corpo[: n3.start()], corpo[n3.end():]
    elif n2:
        presentes, nao_membros = corpo[: n2.start()], corpo[n2.end():]
    elif mk:
        antes = corpo[: mk.start()]
        inis = list(R_INICIO_NM.finditer(antes))
        if not inis:
            return {"suspeito": True}
        presentes, nao_membros = antes[: inis[-1].start()], antes[inis[-1].end():]
    else:
        if True:
            # "e, ainda, dos Deputados ..." sem "não-membros": participantes de outra casa; corta aí
            i2 = list(R_INICIO_NM.finditer(corpo))
            if i2 and not re.match(r",?\s*e,?\s*(?:ainda,?\s*)?(?:d)?[oa]s?\s+Senador", i2[-1].group(0), re.I):
                presentes = corpo[: i2[-1].start()]
    presentes = ate_fim_da_frase(presentes)
    ausentes, justificados, demais = [], [], False
    for dx in dxs:
        frase = ate_fim_da_frase(abertura[dx.end():])
        if dx.group(1):
            demais = True
            continue
        j1 = R_JUST_ULT.search(frase)
        jt = R_JUST_TODOS.search(frase)
        nomes = separar_nomes(frase[: (j1 or jt).start()] if (j1 or jt) else frase)
        ausentes += nomes
        if j1 and nomes:
            justificados.append(re.split(r" e ", nomes[-1])[-1])
        elif jt and nomes:
            justificados += nomes
    for fj in R_JUST_FRASE.finditer(abertura):
        justificados += separar_nomes(ate_fim_da_frase(fj.group(1)))
    pr = R_PRESID.search(t[:fim_cab])
    presid = []
    if pr and not pr.group(1).lower().startswith("deputad"):
        # "<nome> e do Senador <nome>, presidente eventual": fica só o que começa com maiúscula
        presid = [x for x in separar_nomes(pr.group(2)) if x[:1].isupper()]
    out = {"presentes": separar_nomes(presentes), "nao_membros": separar_nomes(nao_membros), "ausentes": ausentes,
           "demais": demais, "tem_deixam": bool(dxs), "justificados": justificados, "presidencia": presid,
           "sem_lista_de_presentes": not m}
    todos = out["presentes"] + out["nao_membros"] + out["ausentes"] + out["presidencia"]
    out["suspeito"] = any(re.search(r"(?i)membro|comiss|reuni|deputad|\d", x) or
                          any(len(p_.split()) > 7 for p_ in re.split(r" e ", x)) for x in todos)
    return out


class Casador:
    """Casa nome parlamentar da ata com o código do senador: igualdade exata do nome normalizado, dentro da lista
    fechada dos senadores da legislatura (segunda chave: a casa e a legislatura). Nome que dois senadores dividem
    é vetado (não casa). Nome que é de deputado conhecido é reconhecido como não-senador."""

    PREFIXO = re.compile(r"^(?:e\s+)?(?:d[oa]s?\s+)?(?:Senhor(?:es|as|a)?\s+)?(?:Senador(?:a|es|as)?|Deputad[oa]s?(?: Federal)?)\s+", re.I)

    def __init__(self, senadores, deputados=()):
        idx = defaultdict(set)
        for c, s in senadores.items():
            if s.get("nome"):
                idx[norm(s["nome"])].add(c)
        self.idx = {k: next(iter(v)) for k, v in idx.items() if len(v) == 1}
        self.vetados = {k for k, v in idx.items() if len(v) > 1}
        self.deputados = {norm(n) for n in deputados} - set(self.idx)

    def _um(self, nome):
        n = norm(self.PREFIXO.sub("", nome.strip()))
        for cand in (n, re.sub(r"(\w)- (\w)", r"\1\2", n), re.sub(r"(\w)-(\w)", r"\1\2", n)):
            if cand in self.idx:
                return ("sen", self.idx[cand])
            if cand in self.deputados:
                return ("dep", cand)
        return None

    def casar(self, nomes):
        """-> (códigos de senador, deputados reconhecidos, não casados)."""
        sen, dep, sobra = [], [], []
        for nome in nomes:
            r = self._um(nome)
            if r is None:
                partes = re.split(r" e ", nome)
                if len(partes) > 1:
                    # "A e B" no fim da lista: cada parte casa sozinha ou vai para a sobra
                    for p_ in partes:
                        x = self._um(p_)
                        if x is None:
                            sobra.append(p_)
                        else:
                            (sen if x[0] == "sen" else dep).append(x[1])
                    continue
                sobra.append(nome)
            else:
                (sen if r[0] == "sen" else dep).append(r[1])
        return sen, dep, sobra


def classificar_reuniao(par, casador):
    """Parágrafo da ata -> {'P','N','A','J','C': {cod}, 'demais': bool, 'sobra': [...]}. J = nomeados como ausência
    justificada (vale para ausente explícito ou, no caso 'demais', para o titular ausente)."""
    if par.get("suspeito") and "presentes" not in par:
        return {"P": set(), "N": set(), "A": set(), "J": set(), "C": set(), "demais": False, "sobra": [], "suspeito": True}
    P, _, s1 = casador.casar(par["presentes"])
    PR, _, s0 = casador.casar(par["presidencia"])
    N, _, s2 = casador.casar(par["nao_membros"])
    A, _, s3 = casador.casar(par["ausentes"])
    J, _, _ = casador.casar(par["justificados"])
    Pt, At = set(P) | set(PR), set(A)
    C = Pt & At   # a mesma ata o dá como presente e como ausente: conflito, fora do denominador
    return {"P": Pt - C, "N": set(N) - Pt - At, "A": At - C, "J": set(J) - Pt, "C": C, "demais": par["demais"],
            "sobra": s0 + s1 + s2 + s3, "suspeito": par.get("suspeito", False)}


def papel_na_data(membros, codigos_colegiado, data):
    """Membros (do /senador/{c}/comissoes) -> 'titular' | 'suplente' | None na data, em qualquer dos colegiados."""
    papel = None
    for m in membros:
        if m["codigo"] not in codigos_colegiado:
            continue
        if (m["inicio"] or "0000") <= data and (m["fim"] or "9999") >= data:
            p = norm(m["participacao"])
            if p.startswith("titular"):
                return "titular"
            if p.startswith("suplente"):
                papel = "suplente"
    return papel


def apurar_presenca(reunioes, classif, membros_por_sen, populacao, em_exercicio=None):
    """reunioes: [{codigo, data, colegiados:[cod], siglas:[...], ata_url}]; classif: {codigo: classificar_reuniao(...)}.

    Índice principal (reunioes/presente/ausente/justificada) = reuniões de colegiado do qual a API o dá como
    TITULAR na data: presente se a ata o põe entre os presentes ou na presidência; ausente se está em "Deixam de
    comparecer" ou, quando a ata diz "os demais", se não está entre presentes nem não-membros. Titular não mencionado
    numa ata com lista explícita de ausentes não entra (contado em titular_nao_mencionado). Como suplente e sem
    vínculo na API, só contagens à parte (o suplente não tem dever de comparecer). Nunca entra reunião cuja ata não
    foi lida, não tem o parágrafo, foi mal lida, ou tem nome não casado num caso 'demais'.

    em_exercicio(codigo, data) -> bool: quem não estava em exercício no dia da reunião não entra
    em nenhuma conta do índice, nem como suplente; vai para fora_do_exercicio (reuniões em que a ata o cita ou diz "os
    demais" e ele era titular pela API). Motivo: uma ata pode listar entre os ausentes quem já tinha saído do exercício,
    e a tabela mostraria uma falta que não existe. Sem a função, nada muda."""
    def novo():
        return {"reunioes": 0, "presente": 0, "ausente": 0, "justificada": 0, "titular_nao_mencionado": 0,
                "como_suplente": {"presente": 0, "ausente_listado": 0},
                "sem_vinculo_na_api": {"presente": 0, "ausente_listado": 0},
                "presente_como_nao_membro": 0, "nao_membro_pela_ata_mas_titular_pela_api": 0, "conflito_na_ata": 0,
                "fora_do_exercicio": {"reunioes": 0, "presente": 0, "ausente_listado": 0},
                "por_colegiado": Counter(), "ausente_por_colegiado": Counter(), "prova": None}
    pessoas = {c: novo() for c in populacao}
    for r in reunioes:
        k = classif.get(r["codigo"])
        if not k or k.get("excluida"):
            continue
        cols = set(r["colegiados"])
        sig = r["siglas"][0] if r["siglas"] else "?"
        for c in populacao:
            pp = pessoas[c]
            papel = papel_na_data(membros_por_sen.get(c, []), cols, r["data"])
            if em_exercicio is not None and not em_exercicio(c, r["data"]):
                fe = pp["fora_do_exercicio"]
                citado = c in k["P"] or c in k["A"] or c in k["N"] or c in k.get("C", ())
                if citado or (papel == "titular" and k["demais"]):
                    fe["reunioes"] += 1
                    fe["presente"] += c in k["P"] or c in k["N"]
                    fe["ausente_listado"] += c in k["A"]
                continue
            if c in k.get("C", ()):
                pp["conflito_na_ata"] += 1
                continue
            if c in k["N"]:
                pp["presente_como_nao_membro"] += 1
                if papel == "titular":
                    pp["nao_membro_pela_ata_mas_titular_pela_api"] += 1
                continue
            if papel == "titular":
                if c in k["P"]:
                    pp["presente"] += 1
                elif c in k["A"] or k["demais"]:
                    pp["ausente"] += 1
                    pp["ausente_por_colegiado"][sig] += 1
                    if c in k["J"]:
                        pp["justificada"] += 1
                else:
                    pp["titular_nao_mencionado"] += 1
                    continue
                pp["reunioes"] += 1
                pp["por_colegiado"][sig] += 1
                pp["prova"] = pp["prova"] or r["ata_url"]
            else:
                b = pp["como_suplente"] if papel == "suplente" else pp["sem_vinculo_na_api"]
                if c in k["P"]:
                    b["presente"] += 1
                elif c in k["A"]:
                    b["ausente_listado"] += 1
    for pp in pessoas.values():
        pp["por_colegiado"] = dict(pp["por_colegiado"].most_common())
        pp["ausente_por_colegiado"] = dict(pp["ausente_por_colegiado"].most_common())
    return pessoas


def reunioes_da_agenda(d):
    out = []
    for r in lista(((d.get("AgendaReuniao") or {}).get("reunioes") or {}).get("reuniao")):
        cols = lista(r.get("colegiados")) or [r.get("colegiadoCriador") or {}]
        out.append({"codigo": str(r.get("codigo")), "data": (r.get("dataInicio") or "")[:10], "situacao": r.get("situacao"),
                    "realizada": r.get("realizada") == "true", "tipo": (r.get("tipo") or {}).get("descricao"),
                    "colegiados": [str(c.get("codigo")) for c in cols if c.get("codigo")],
                    "siglas": [c.get("sigla") for c in cols if c.get("sigla")],
                    "casas": sorted({c.get("siglaCasa") for c in cols if c.get("siglaCasa")}),
                    "ata_url": r.get("urlUltimaAtaPublicada"), "secreta": r.get("secreta") == "true"})
    return out


# ---------------------------------------------------------------- bloco 4: CEAPS

def decodificar(b):
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("cp1252", "replace")


class ValorIlegivel(ValueError):
    """Valor monetário num formato que valor_br não reconhece. Nunca vira 0,0: quem chama registra e tira da soma."""


# 1.234,56 | 1234,56 | ,9 | 1.234 (ponto seguido de grupos de 3 dígitos = milhar) | 10000 | -590,69
R_VALOR_BR = re.compile(r"-?(?:\d{1,3}(?:\.\d{3})+|\d*)(?:,\d{1,2})?")
R_VALOR_PONTO = re.compile(r"-?\d+\.\d{1,2}")   # 1234.56 (ponto decimal, sem milhar)


def valor_br(s):
    """Texto de valor em reais -> float. Formatos aceitos: os de R_VALOR_BR e R_VALOR_PONTO, com ou sem "R$"; "-"
    sozinho é o zero da planilha. Qualquer outra coisa (vazio, espaço como milhar, parênteses, duas cifras na mesma
    célula) levanta ValorIlegivel em vez de virar 0,0."""
    t = (s or "").replace("R$", "").strip()
    if t == "-":
        return 0.0
    if re.search(r"\d", t):
        if R_VALOR_BR.fullmatch(t):
            return float(t.replace(".", "").replace(",", "."))
        if R_VALOR_PONTO.fullmatch(t):
            return float(t)
    raise ValorIlegivel(repr(s))


def ler_ceaps(b, ano, desde=DESDE, erros=None):
    """CSV da CEAPS -> {nome_senador: {total, documentos, meses:set, por_tipo, valores_ilegiveis}} (só competência
    >= desde). Linha com valor ilegível fica fora da soma e de documentos/meses, contada em valores_ilegiveis do
    senador e anotada em `erros` (lista, se dada) com ano, mês, senador e o texto bruto.

    CNPJ_CPF e FORNECEDOR não são lidos (podem ser CPF de pessoa física)."""
    linhas = decodificar(b).splitlines()
    i = next(n for n, l in enumerate(linhas) if l.startswith('"ANO"'))
    out = {}
    for row in csv.DictReader(io.StringIO("\n".join(linhas[i:])), delimiter=";"):
        try:
            a, m = int(row["ANO"]), int(row["MES"])
        except (TypeError, ValueError):
            continue
        if f"{a:04d}-{m:02d}" < desde[:7] or a != ano:
            continue
        nome = (row.get("SENADOR") or "").strip()
        x = out.setdefault(nome, {"total": 0.0, "documentos": 0, "meses": set(), "por_tipo": Counter(),
                                  "valores_ilegiveis": 0})
        try:
            v = valor_br(row.get("VALOR_REEMBOLSADO"))
        except ValorIlegivel:
            x["valores_ilegiveis"] += 1
            if erros is not None:
                erros.append({"ano": a, "mes": m, "senador": nome, "valor_bruto": row.get("VALOR_REEMBOLSADO"),
                              "cod_documento": row.get("COD_DOCUMENTO")})
            continue
        x["total"] += v
        x["documentos"] += 1
        x["meses"].add(m)
        tipo = (row.get("TIPO_DESPESA") or "").strip()
        x["por_tipo"][tipo] += v
        pm = x.setdefault("por_mes", {}).setdefault(m, {"total": 0.0, "documentos": 0, "por_tipo": Counter()})
        pm["total"] += v
        pm["documentos"] += 1
        pm["por_tipo"][tipo] += v
    return out


def ceaps_atualizacao(b):
    """Primeira linha do CSV: '"ULTIMA ATUALIZACAO";"12/11/2026 02:01"' -> '12/11/2026 02:01' (ou None)."""
    m = re.match(r'\s*"?ULTIMA ATUALIZACAO"?;"?([^"\r\n]+)', decodificar(b[:200]))
    return m.group(1).strip() if m else None


# ---------------------------------------------------------------- bloco 5: passagens

def ler_passagens(b):
    """CSV do controle anual de passagens -> lista de {passageiro, status, resumo, motivo, servico, trechos, data, custo}."""
    rows = list(csv.reader(io.StringIO(decodificar(b)), delimiter=";"))
    h = next((n for n, r in enumerate(rows) if r and r[0].strip() == "Motivo"), None)
    if h is None:
        return []
    cab = [c.replace("\n", " ").strip() for c in rows[h]]

    def col(nome):
        return next((i for i, c in enumerate(cab) if norm(c).startswith(norm(nome))), None)

    ip, ist, ires, iserv, itr = col("Passageiro"), col("Status do Passageiro"), col("Resumo do Motivo"), col("Tipo de Servi"), col("Trechos")
    idata = col("Data da Viagem")
    icusto, itotal = col("Custo Efetivo SF"), col("Total")
    out = []
    for r in rows[h + 1:]:
        if len(r) <= (ip or 0) or not r[ip].strip():
            continue

        def val(i):
            if i is None or i >= len(r):
                return None
            # a planilha põe "R$" numa célula e o número na seguinte ("R$" seguido de vazio ou "-" = zero)
            if r[i].strip() == "R$" and i + 1 < len(r):
                return valor_br(r[i + 1]) if r[i + 1].strip() not in ("", "-") else 0.0
            if re.search(r"\d", r[i]):
                return valor_br(r[i])
            if i + 1 < len(r) and re.search(r"\d", r[i + 1]):
                return valor_br(r[i + 1])
            return None

        ilegivel = None
        try:
            custo = val(icusto)
            fonte_custo = "custo_efetivo_sf"
            if custo is None:
                custo, fonte_custo = val(itotal), "total"
        except ValorIlegivel as e:
            # o valor existe mas não é legível (ex.: duas cifras na mesma célula): fora da soma, contado; não se
            # troca pelo "Total", que é outra coluna
            custo, fonte_custo, ilegivel = None, "ilegivel", str(e)
        out.append({"passageiro": r[ip].strip(), "status": (r[ist].strip() if ist is not None and ist < len(r) else None),
                    "resumo": r[ires].strip() if ires is not None and ires < len(r) else None,
                    "motivo": " ".join(r[0].split())[:200], "servico": r[iserv].strip() if iserv is not None and iserv < len(r) else None,
                    "trechos": r[itr].strip() if itr is not None and itr < len(r) else None,
                    "data": r[idata].strip() if idata is not None and idata < len(r) else None,
                    "custo": (custo or 0.0) if fonte_custo != "ilegivel" else None, "fonte_custo": fonte_custo,
                    "valor_ilegivel": ilegivel})
    return out


# ---------------------------------------------------------------- bloco 6: produtividade

def sigla_tipo(identificacao):
    return (identificacao or "").split(" ")[0]


def desfecho(p):
    """Processo (/processo) -> um rótulo de desfecho, nesta ordem de precedência."""
    sit = norm(p.get("situacaoAtual"))
    if p.get("normaGerada") or "transformada em norma" in sit:
        return "virou_norma"
    if "remetida a camara" in sit:
        return "aprovada_no_senado_remetida_a_camara"
    if p.get("tramitando") == "Sim":
        return "tramitando"
    if "arquivad" in sit:
        return "arquivada"
    if "prejudicad" in sit:
        return "prejudicada"
    if "retirad" in sit:
        return "retirada_pelo_autor"
    if "rejeitad" in sit:
        return "rejeitada"
    if sit == "vetada":
        return "vetada_totalmente"
    if "tramitacao encerrada" in sit:
        return "tramitacao_encerrada"
    return "outra_encerrada"


def primeiro_autor(p, nome, uf):
    """O primeiro nome do campo 'autoria' é o senador? Casamento por nome parlamentar E UF (segunda chave)."""
    a = (p.get("autoria") or "").split(",")[0]
    m = re.match(r"\s*Senador(?:a)?\s+(.+?)\s*\(([^()]+?)/([A-Z]{2})\)", a)   # sigla com barra: "(S/Partido/RJ)"
    return bool(m and norm(m.group(1)) == norm(nome) and m.group(3) == uf)


def materia_base(identificacao):
    """'PEC 66/2023 (fase 2)' e 'PL 6012/2023 (Substitutivo-CD)' -> a matéria-mãe 'PEC 66/2023', 'PL 6012/2023'.
    A fase 2 (retorno da Câmara) e o substitutivo/emenda da Câmara são o mesmo processo legislativo."""
    return re.sub(r"\s*\([^()]*\)\s*$", "", (identificacao or "").strip())


def agrupar_materias(procs):
    """Processos normativos -> lista de grupos (listas de processos), um por matéria: unidos quando têm a mesma
    matéria-mãe (materia_base) ou a mesma norma gerada. Cada norma jurídica conta uma vez só."""
    pai = list(range(len(procs)))

    def raiz(i):
        while pai[i] != i:
            pai[i] = pai[pai[i]]
            i = pai[i]
        return i

    vistos = {}
    for i, p in enumerate(procs):
        chaves = [("m", materia_base(p.get("identificacao")))]
        if p.get("normaGerada"):
            chaves.append(("n", norm(p["normaGerada"])))
        for ch in chaves:
            if ch in vistos:
                pai[raiz(i)] = raiz(vistos[ch])
            else:
                vistos[ch] = i
    grupos = defaultdict(list)
    for i, p in enumerate(procs):
        grupos[raiz(i)].append(p)
    return [grupos[k] for k in sorted(grupos)]


def desfecho_materia(g):
    """Desfecho de uma matéria com mais de um processo: virou_norma se alguma peça gerou norma; senão o da peça mais
    recente (a fase 2 ou o substitutivo da Câmara dizem onde a matéria está: 'PL 4715/2023' segue 'remetida à
    Câmara', mas o substitutivo dela voltou e tramita; 'PL 3455/2023 (Substitutivo-CD)' foi vetado totalmente)."""
    ds = [desfecho(p) for p in g]
    if "virou_norma" in ds:
        return "virou_norma"
    return desfecho(max(g, key=lambda p: (p.get("dataApresentacao") or "", p.get("id") or 0)))


def _representante(g):
    """O processo que nomeia a matéria: o da própria matéria-mãe (sem sufixo), senão o de menor id."""
    return min(g, key=lambda p: (p.get("identificacao") != materia_base(p.get("identificacao")), p.get("id") or 0))


def resumir_processos(procs, nome, uf, desde=DESDE):
    """Contagem por matéria, não por processo: a fase 2 e o substitutivo da Câmara entram no grupo da matéria-mãe, e
    processos com a mesma norma gerada são um só (sem isso, uma PEC e a fase 2 dela contavam duas vezes
    a mesma Emenda). O desfecho da matéria vem de desfecho_materia. Primeiro autor = de alguma
    das peças da matéria ele é o primeiro nome da autoria (a fase 2 tem autoria 'Câmara dos Deputados')."""
    sel = [p for p in procs if (p.get("dataApresentacao") or "") >= desde]
    normativos = [p for p in sel if sigla_tipo(p.get("identificacao")) in TIPOS_NORMATIVOS]
    grupos = agrupar_materias(normativos)

    def conta(ps, gs):
        des = {id(g): desfecho_materia(g) for g in gs}
        d = Counter(des.values())
        n_proc = sum(len(g) for g in gs)
        normas = []
        for g in gs:
            if des[id(g)] != "virou_norma":
                continue
            r = _representante(g)
            normas.append({"id": r.get("id"), "identificacao": materia_base(r.get("identificacao")),
                           "norma": next((p.get("normaGerada") for p in [r] + g if p.get("normaGerada")), None),
                           "processos": sorted(p.get("id") for p in g)})
        outras = [p for p in ps if sigla_tipo(p.get("identificacao")) not in TIPOS_NORMATIVOS]
        return {"normativas": len(gs), "processos_normativos": n_proc, "agrupados_na_mesma_materia": n_proc - len(gs),
                "desfecho": dict(d.most_common()),
                "por_tipo": dict(Counter(sigla_tipo(_representante(g).get("identificacao")) for g in gs).most_common()),
                "outras": len(outras),
                "outras_por_tipo": dict(Counter(sigla_tipo(p.get("identificacao")) for p in outras).most_common()),
                "normas": normas}

    pa = [p for p in sel if primeiro_autor(p, nome, uf)]
    gpa = [g for g in grupos if any(primeiro_autor(p, nome, uf) for p in g)]
    return {"todas": conta(sel, grupos), "primeiro_autor": conta(pa, gpa), "ids": [p.get("id") for p in sel]}


# ---------------------------------------------------------------- coleta

def janelas_30(d0=DESDE, d1=None):
    d1 = dt.date.fromisoformat(d1 or hoje())
    x = dt.date.fromisoformat(d0)
    while x <= d1:
        y = min(x + dt.timedelta(days=29), d1)
        yield x, y
        x = y + dt.timedelta(days=1)


def coletar(cli, blocos, minutos, log=print, hoje_=None):
    fim = time.monotonic() + minutos * 60
    reg = CACHE / "coleta.jsonl"
    reg.parent.mkdir(parents=True, exist_ok=True)

    def anota(**k):
        with open(reg, "a", encoding="utf-8") as f:
            f.write(json.dumps({"em": agora(), **k}, ensure_ascii=False) + "\n")

    def tempo():
        return time.monotonic() < fim

    leg = cli.json(f"/senador/lista/legislatura/{LEGISLATURA}", "lista_legislatura_57")
    sens = senadores_legislatura(leg)
    cli.json("/composicao/mesaSF", "mesaSF")
    pop = []
    if "perfil" in blocos or "processos" in blocos:
        for c in sorted(sens):
            if not tempo():
                break
            try:
                ms = mandatos(cli.json(f"/senador/{c}/mandatos", f"senador_{c}_mandatos"))
            except Exception as e:  # noqa: BLE001
                anota(senador=c, servico="mandatos", erro=str(e)[:200])
                continue
            if exerceu_na_janela(ms):
                pop.append(c)
        log(f"população: {len(pop)} de {len(sens)} senadores da legislatura {LEGISLATURA} exerceram na janela")
    if "perfil" in blocos:
        for c in pop:
            for s in PERFIL_SERVICOS:
                if not tempo():
                    break
                try:
                    cli.json(f"/senador/{c}/{s}", f"senador_{c}_{s}")
                except Bloqueado:
                    raise
                except Exception as e:  # noqa: BLE001
                    anota(senador=c, servico=s, erro=str(e)[:200])
            try:
                cli.json(f"/composicao/lideranca?codigoParlamentar={c}", f"lideranca_{c}")
            except Bloqueado:
                raise
            except Exception as e:  # noqa: BLE001
                anota(senador=c, servico="lideranca", erro=str(e)[:200])
        log(f"perfil: {cli.pedidos} pedidos até aqui")
    if "processos" in blocos:
        for c in pop:
            if not tempo():
                break
            arq = CACHE / "processos" / f"{c}.json"
            if arq.exists():
                continue
            try:
                d = json.loads(cli.baixar(f"{API}/processo?codigoParlamentarAutor={c}&dataInicioApresentacao={DESDE}"))
            except Bloqueado:
                raise
            except Exception as e:  # noqa: BLE001
                anota(senador=c, servico="processo", erro=str(e)[:200])
                continue
            keep = ("id", "identificacao", "autoria", "dataApresentacao", "tramitando", "situacaoAtual", "normaGerada",
                    "siglaTipoDeliberacao", "dataDeliberacao", "tipoDocumento", "casaIdentificadora")
            arq.parent.mkdir(parents=True, exist_ok=True)
            arq.write_text(json.dumps([{k: p.get(k) for k in keep} for p in lista(d)], ensure_ascii=False), encoding="utf-8")
        log(f"processos: {cli.pedidos} pedidos até aqui")
    if "ceaps" in blocos:
        for ano in anos_ceaps(hoje_):
            arq = CACHE / "ceaps" / f"despesa_ceaps_{ano}.csv"
            if not ceaps_renovar(ano, arq.exists(), hoje_):
                continue
            try:
                b = cli.baixar(CEAPS_URL.format(ano=ano), accept="text/csv,*/*")
            except Bloqueado as e:
                anota(bloco="ceaps", erro=str(e))
                log(str(e))
                break
            except urllib.error.HTTPError as e:
                # 404 no começo do ano: o CSV do ano novo ainda não foi publicado; o cache anterior (se houver) fica
                anota(bloco="ceaps", ano=ano, erro=f"HTTP {e.code}" + (" (ainda não publicado)" if e.code == 404 else ""))
                log(f"CEAPS {ano}: HTTP {e.code}")
                continue
            except Exception as e:  # noqa: BLE001  (timeout, conexão): o cache anterior fica
                anota(bloco="ceaps", ano=ano, erro=str(e)[:200])
                continue
            arq.parent.mkdir(parents=True, exist_ok=True)
            tmp = arq.with_suffix(".tmp")
            tmp.write_bytes(b)
            tmp.replace(arq)
    if "passagens" in blocos:
        for ano, u in PASSAGENS_URL.items():
            arq = CACHE / "passagens" / f"passagens_{ano}.csv"
            if arq.exists():
                continue
            try:
                b = cli.baixar(u, accept="text/csv,*/*")
            except Bloqueado as e:
                anota(bloco="passagens", erro=str(e))
                log(str(e))
                break
            arq.parent.mkdir(parents=True, exist_ok=True)
            arq.write_bytes(b)
    if "agenda" in blocos:
        for x, y in janelas_30():
            if not tempo():
                break
            arq = CACHE / "agenda" / f"{x:%Y%m%d}-{y:%Y%m%d}.json"
            atual = y >= dt.date.today() - dt.timedelta(days=45)
            if arq.exists() and not atual:
                continue
            try:
                d = json.loads(cli.baixar(f"{API}/comissao/agenda/{x:%Y%m%d}/{y:%Y%m%d}"))
            except Bloqueado:
                raise
            except Exception as e:  # noqa: BLE001
                anota(bloco="agenda", janela=f"{x}/{y}", erro=str(e)[:200])
                continue
            arq.parent.mkdir(parents=True, exist_ok=True)
            arq.write_text(json.dumps(reunioes_da_agenda(d), ensure_ascii=False), encoding="utf-8")
        log(f"agenda: {cli.pedidos} pedidos até aqui")
    if "atas" in blocos:
        rs = todas_reunioes()
        alvo = [r for r in rs if r["realizada"] and r["ata_url"]]
        feitas, recusas_seguidas = 0, 0
        for r in alvo:
            if not tempo():
                break
            arq = CACHE / "atas" / f"{r['codigo']}.json"
            if arq.exists():
                continue
            try:
                b = cli.baixar(r["ata_url"], accept="application/pdf,*/*", timeout=180)
                t = texto_ata(b) if b[:4] == b"%PDF" else " ".join(decodificar(b).split())
                reg_ = {"url": r["ata_url"], "bytes": len(b), "pdf": b[:4] == b"%PDF", "texto": t[:15000]}
                recusas_seguidas = 0
            except Bloqueado as e:
                # 403 num documento só (o host segue servindo as outras atas): registra, não tenta de novo, segue.
                # Três recusas seguidas = bloqueio do host: para.
                recusas_seguidas += 1
                anota(bloco="atas", reuniao=r["codigo"], recusa=str(e))
                if recusas_seguidas >= 3 or "sem rota até o host" in str(e):
                    raise
                arq.parent.mkdir(parents=True, exist_ok=True)
                arq.write_text(json.dumps({"url": r["ata_url"], "recusado": str(e)}, ensure_ascii=False), encoding="utf-8")
                continue
            except Exception as e:  # noqa: BLE001
                anota(bloco="atas", reuniao=r["codigo"], erro=str(e)[:200])
                continue
            arq.parent.mkdir(parents=True, exist_ok=True)
            arq.write_text(json.dumps(reg_, ensure_ascii=False), encoding="utf-8")
            feitas += 1
        tem = sum(1 for r in alvo if (CACHE / "atas" / f"{r['codigo']}.json").exists())
        log(f"atas: {feitas} novas nesta execução; {tem} de {len(alvo)} reuniões realizadas com ata no cache; "
            f"faltam {len(alvo) - tem}")


def todas_reunioes():
    vistos = {}
    for arq in sorted((CACHE / "agenda").glob("*.json")):
        for r in json.loads(arq.read_text(encoding="utf-8")):
            if DESDE <= r["data"] <= hoje():
                vistos[r["codigo"]] = r
    return sorted(vistos.values(), key=lambda r: (r["data"], r["codigo"]))


# ---------------------------------------------------------------- montagem

def ler_cache(nome):
    arq = CACHE / "api" / f"{nome}.json"
    return json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else None


def gravar(nome, doc):
    SAIDA.mkdir(parents=True, exist_ok=True)
    arq = SAIDA / nome
    tmp = arq.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(arq)
    return arq


def meta(fonte, regra, **extra):
    return {"fonte": fonte, "regra": regra, "gerado_em": agora(), "janela": {"desde": DESDE, "ate": hoje()},
            "legislatura": LEGISLATURA, **extra}


def deputados_conhecidos():
    try:
        return [m["nome"] for m in json.loads(CAMARA_CADASTRO.read_text(encoding="utf-8"))["membros"]]
    except Exception:  # noqa: BLE001
        return []


def casar_nome(nome, nomes):
    """Nome de CSV oficial -> (código, 'exato' | 'alias') ou (None, None). Exato = igual ao nome parlamentar
    normalizado e único na legislatura; alias = tabela ALIASES, conferida à mão."""
    n = norm(nome)
    cs = nomes.get(n, set())
    if len(cs) == 1:
        return next(iter(cs)), "exato"
    if n in ALIASES:
        return ALIASES[n][0], "alias"
    return None, None


def motivo_sem_ligacao(nome, nomes):
    """Por que casar_nome não ligou: 'nome_ambiguo' (dois senadores da legislatura com o mesmo nome parlamentar) ou
    'nome_sem_cadastro'."""
    return "nome_ambiguo" if len(nomes.get(norm(nome), ())) > 1 else "nome_sem_cadastro"


SEGUNDA_CHAVE = ("Segunda chave da ligação por nome: a fonte não publica UF, partido nem código do senador; o código "
                 "casado pelo nome só é aceito se a API dá a ele um mandato (titular ou suplente) que cobre o período "
                 "da linha. Sem isso, a linha não liga e vai para 'nao_ligados' com o motivo.")


class SegundaChave:
    """Segunda chave da ligação por nome (a ligação nunca é só pelo nome). A CEAPS, o controle de passagens e as atas de
    comissão não publicam UF, partido nem código do senador (conferido nos cabeçalhos dos CSV de 2023 a 2026 e em
    2.848 atas): a segunda chave possível é o vínculo publicado pela API para o código casado. Exige-se que o
    período da linha (mês de competência, data da viagem, ou o ano do relatório quando a linha não tem data; data da
    reunião) caia num mandato do senador como titular ou suplente (/senador/{codigo}/mandatos). Fora do mandato, ou
    sem mandatos lidos, a linha não liga e vai para o relatório de não ligados.

    O exercício (dias em que de fato ocupava a cadeira) não serve de chave: linhas certas da pessoa certa caem fora
    dele (despesa lançada no mês seguinte ao retorno do titular, estorno). Ele é só sinalizado: fora_do_exercicio."""

    def __init__(self, ms_por):
        self.mandatos = {c: [(str(m.get("inicio") or "0000")[:10], str(m.get("fim") or "9999")[:10]) for m in ms]
                         for c, ms in ms_por.items()}
        self.exercicio = {c: sorted((str(e.get("inicio") or "0000")[:10], str(e.get("fim") or "9999")[:10])
                                    for m in ms for e in m["exercicios"]) for c, ms in ms_por.items()}

    @staticmethod
    def _toca(periodos, a, b):
        return any(i <= b and f >= a for i, f in periodos)

    @staticmethod
    def periodo(data=None, mes=None, ano=None):
        if data:
            return data[:10], data[:10]
        if mes:
            y, m = int(mes[:4]), int(mes[5:7])
            fim = (dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)).isoformat()
            return f"{y:04d}-{m:02d}-01", fim
        return f"{int(ano):04d}-01-01", f"{int(ano):04d}-12-31"

    def motivo(self, c, **quando):
        """None = a segunda chave confere; senão o motivo da recusa."""
        if c not in self.mandatos:
            return "mandatos_nao_lidos"
        a, b = self.periodo(**quando)
        return None if self._toca(self.mandatos[c], a, b) else "fora_do_mandato"

    def em_exercicio(self, c, **quando):
        a, b = self.periodo(**quando)
        return self._toca(self.exercicio.get(c, ()), a, b)


def ligar(nome, nomes, chave2, **quando):
    """Nome de fonte oficial -> (código, como, motivo). Liga só com o nome único na legislatura (ou alias conferido)
    E a segunda chave (SegundaChave.motivo). Sem ligação: código None e o motivo."""
    c, como = casar_nome(nome, nomes)
    if c is None:
        return None, None, motivo_sem_ligacao(nome, nomes)
    m = chave2.motivo(c, **quando)
    return (None, como, m) if m else (c, como, None)


def aplicar_segunda_chave(k, data, chave2, nomes_de):
    """Reunião classificada -> tira de P/N/A/J/C o código cujo mandato não cobre a data da reunião; o nome vai para a
    sobra (com isso, num 'deixam de comparecer os demais', a reunião sai da apuração, como qualquer nome não casado).
    Devolve quantas ligações foram recusadas."""
    recusados = set()
    for g in ("P", "N", "A", "J", "C"):
        for c in list(k.get(g, ())):
            if chave2.motivo(c, data=data):
                recusados.add(c)
    for g in ("P", "N", "A", "J", "C"):
        if g in k:
            k[g] = set(k[g]) - recusados
    k["sobra"] = list(k.get("sobra", [])) + [f"{nomes_de.get(c, c)} (fora do mandato em {data})" for c in sorted(recusados)]
    return len(recusados)


def data_br_iso(s):
    m = re.match(r"\s*(\d{2})/(\d{2})/(\d{4})", s or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None


def montar(log=print):
    sens = senadores_legislatura(ler_cache("lista_legislatura_57"))
    pop, ms_por = [], {}
    for c in sorted(sens):
        d = ler_cache(f"senador_{c}_mandatos")
        if d is None:
            continue
        ms_por[c] = mandatos(d)
        if exerceu_na_janela(ms_por[c]):
            pop.append(c)
    log(f"população: {len(pop)} senadores com exercício na janela (de {len(sens)} da legislatura; "
        f"{len(ms_por)} com mandatos lidos)")
    chave2 = SegundaChave(ms_por)
    nomes_de = {c: s["nome"] for c, s in sens.items()}
    perfil_url = API + "/senador/{c}/{s}"
    escritos = []

    # ---- 1. comissões e cargos
    membros_por, P1 = {}, {}
    faltou = Counter()
    for c in pop:
        dm, dc, dl = ler_cache(f"senador_{c}_comissoes"), ler_cache(f"senador_{c}_cargos"), ler_cache(f"lideranca_{c}")
        if dm is None or dc is None:
            faltou["comissoes_ou_cargos"] += 1
            continue
        mem = membros_comissoes(dm)
        membros_por[c] = mem
        mj = [m for m in mem if sobrepoe(m["inicio"], m["fim"])]
        cj = [x for x in cargos(dc) if sobrepoe(x["inicio"], x["fim"])]
        lj = [x for x in liderancas(dl) if sobrepoe(x["inicio"], x["fim"])] if dl is not None else None
        part = Counter(norm(m["participacao"]).split(" ")[0] for m in mj)
        cl = Counter(classe_cargo(x) for x in cj)
        P1[c] = {
            "nome": sens[c]["nome"],
            "comissoes": {"titular": part.get("titular", 0), "suplente": part.get("suplente", 0),
                          "titular_atual": sum(1 for m in mj if not m["fim"] and norm(m["participacao"]).startswith("titular")),
                          "lista": sorted(mj, key=lambda m: (m["inicio"] or "", m["sigla"] or ""))},
            "cargos": {"presidente": cl.get("presidente", 0), "vice": cl.get("vice", 0), "relator": cl.get("relator", 0),
                       "mesa": [x for x in cj if classe_cargo(x) == "mesa"], "outro": cl.get("outro", 0),
                       "lista": sorted(cj, key=lambda x: (x["inicio"] or "", x["sigla"] or ""))},
            "liderancas": ({"lista": sorted(lj, key=lambda x: x["inicio"] or "")} if lj is not None else None),
            "prova": {"comissoes": perfil_url.format(c=c, s="comissoes"), "cargos": perfil_url.format(c=c, s="cargos"),
                      "liderancas": f"{API}/composicao/lideranca?codigoParlamentar={c}"},
        }
    mesa = mesa_atual(ler_cache("mesaSF") or {})
    escritos.append(gravar("comissoes-cargos.json", {
        "meta": meta({"comissoes": API + "/senador/{codigo}/comissoes", "cargos": API + "/senador/{codigo}/cargos",
                      "liderancas": API + "/composicao/lideranca?codigoParlamentar={codigo}",
                      "mesa_atual": API + "/composicao/mesaSF"},
                     "Entra o vínculo (membro, cargo ou liderança) cujo período toca a janela; titular/suplente como a API "
                     "diz; 'mesa' = cargo na Comissão Diretora do Senado (CDIR) ou na Mesa do Congresso; liderança só SF/CN "
                     "(o mesmo serviço traz cargos de quando a pessoa foi deputada, que ficam fora).",
                     denominador="vínculos publicados pela API para cada senador; sem razão (não há total esperado)",
                     n_senadores=len(P1), faltou=dict(faltou)),
        "mesa_atual": mesa, "pessoas": P1}))

    # ---- 2. presença em comissão
    reunioes = todas_reunioes()
    if reunioes:
        casador = Casador(sens, deputados_conhecidos())
        classif, cont = {}, Counter()
        sobras = Counter()
        fora_ex, fora_ex_nomes = Counter(), Counter()
        realizadas = [r for r in reunioes if r["realizada"]]
        for r in realizadas:
            if not r["ata_url"]:
                cont["realizada_sem_ata_publicada"] += 1
                continue
            arq = CACHE / "atas" / f"{r['codigo']}.json"
            if not arq.exists():
                cont["ata_nao_lida_ainda"] += 1
                continue
            a = json.loads(arq.read_text(encoding="utf-8"))
            if a.get("recusado"):
                cont["ata_recusada_http_403"] += 1
                continue
            par = ler_paragrafo(a["texto"])
            if par is None:
                cont["ata_sem_paragrafo_de_presenca"] += 1
                continue
            if par.get("suspeito"):
                # um trecho que deveria ser nome não parece nome: a leitura do parágrafo não é confiável
                cont["ata_paragrafo_mal_lido"] += 1
                continue
            k = classificar_reuniao(par, casador)
            cont["ligacao_recusada_fora_do_mandato"] += aplicar_segunda_chave(k, r["data"], chave2, nomes_de)
            if not (k["P"] or k["A"]):
                cont["ata_sem_senador_reconhecido"] += 1
                continue
            if k["sobra"] and k["demais"]:
                # num 'deixam de comparecer os demais', um nome não casado poderia virar falta indevida
                k["excluida"] = True
                cont["ata_demais_com_nome_nao_casado"] += 1
                sobras.update(k["sobra"])
                classif[r["codigo"]] = k
                continue
            sobras.update(k["sobra"])
            cont["ata_lida_e_conciliada"] += 1
            for g, rot in (("P", "presente"), ("A", "ausente"), ("N", "nao_membro")):
                for c in k[g]:
                    if not chave2.em_exercicio(c, data=r["data"]):
                        fora_ex[rot] += 1
                        fora_ex_nomes[f"{nomes_de[c]} ({rot})"] += 1
            cont["forma_demais" if k["demais"] else ("forma_lista_de_ausentes" if par["tem_deixam"] else "forma_sem_ausentes")] += 1
            classif[r["codigo"]] = k
        motivos_atas = Counter()
        for nome_, n_ in sobras.items():
            n0 = norm(Casador.PREFIXO.sub("", nome_.strip()))
            motivos_atas["fora_do_mandato" if "(fora do mandato em" in nome_ else
                         ("nome_ambiguo" if n0 in casador.vetados else "nome_sem_cadastro")] += n_
        pes = apurar_presenca(realizadas, classif, membros_por, [c for c in pop if c in membros_por],
                              em_exercicio=lambda c, d: chave2.em_exercicio(c, data=d))
        for c, pp in pes.items():
            pp["nome"] = sens[c]["nome"]
        escritos.append(gravar("presenca-comissoes.json", {
            "meta": meta({"agenda": API + "/comissao/agenda/{AAAAMMDD}/{AAAAMMDD}",
                          "ata": "urlUltimaAtaPublicada de cada reunião (legis.senado.leg.br/sdleg-getter)",
                          "membros": API + "/senador/{codigo}/comissoes"},
                         "Reunião = realizada, de qualquer colegiado da agenda (SF e CN), com ata publicada. Lê-se o "
                         "parágrafo de abertura da ata: 'com a presença dos Senadores ...' (presente), 'sob a Presidência "
                         "do Senador ...' (presente), 'e ainda dos Senadores ..., não-membros' (fora do denominador), "
                         "'Deixam de comparecer os Senadores ...' (ausente). Justificada só quando a ata diz: 'tendo este último "
                         "justificado' (o último nome), 'conforme REQ ...', 'em missão', 'de licença' na frase de ausência, "
                         "ou uma frase 'justificou ausência do(s) Senador(es) ...'. "
                         "Se a ata diz 'deixam de comparecer os demais Senadores', é ausente o titular (pela API, na data) "
                         "que não está entre os presentes. Nome casa com código só por igualdade exata do nome parlamentar "
                         "na lista dos senadores da legislatura 57 e se a API dá a ele um mandato (titular ou suplente) "
                         "que cobre a data da reunião; nome compartilhado é vetado.",
                         denominador="reunioes = reuniões (com ata lida e conciliada) de colegiado em que a API o dá "
                                     "como titular na data, com o senador em exercício nesse dia (/senador/{codigo}/mandatos), e em que a ata o põe como presente ou ausente (ou diz 'os "
                                     "demais'); suplência e vínculo ausente da API ficam em contagens à parte; atas não "
                                     "lidas, sem parágrafo, mal lidas ou 'demais' com nome não casado ficam fora e "
                                     "contadas em 'contagem'",
                         reunioes_na_agenda=len(reunioes), reunioes_realizadas=len(realizadas), contagem=dict(cont),
                         nomes_nao_casados_mais_comuns=dict(sobras.most_common(40)),
                         segunda_chave=SEGUNDA_CHAVE + " Na ata: a data da reunião.",
                         nao_ligados_por_motivo=dict(motivos_atas),
                         ligados_fora_do_exercicio={"regra": "ligação aceita (mandato cobre a data), mas a API não dá "
                                                             "exercício nesse dia; o nome fica ligado na ata, mas a "
                                                             "pessoa não entra no índice dessa reunião (conta em "
                                                             "fora_do_exercicio de cada um)",
                                                    "por_papel_na_ata": dict(fora_ex),
                                                    "nomes": dict(fora_ex_nomes.most_common())},
                         aviso="leitura de texto da ata (não é lista estruturada): conferir 'prova' antes de citar"),
            "pessoas": pes}))

    # ---- 3. carreira
    P3, faltou = {}, Counter()
    for c in pop:
        df, dh, dp, dl = (ler_cache(f"senador_{c}_{s}") for s in ("filiacoes", "historicoAcademico", "profissao", "licencas"))
        if df is None or dl is None:
            faltou["filiacoes_ou_licencas"] += 1
            continue
        lic = [x for x in licencas(dl) if sobrepoe(x["inicio"], x["fim"])]
        fil = filiacoes(df)
        fj = [f for f in fil if sobrepoe(f["inicio"], f["fim"])]
        dex = len(dias_exercicio(ms_por[c]))
        P3[c] = {
            "nome": sens[c]["nome"],
            "mandatos": ms_por[c],
            "dias_em_exercicio_na_janela": dex,
            "filiacoes": fil, "partidos_na_janela": [f["partido"] for f in sorted(fj, key=lambda f: f["inicio"] or "")],
            "trocou_de_partido_na_janela": len({f["partido"] for f in fj}) > 1,
            "historico_academico": historico(dh) if dh is not None else None,
            "profissoes": profissoes(dp) if dp is not None else None,
            "licencas": {"total": len(lic), "dias": sum(dias(x["inicio"], x["fim"]) for x in lic),
                         "por_tipo": dict(Counter(x["tipo"] for x in lic).most_common()),
                         "dias_por_tipo": dict(sorted(((t, sum(dias(x["inicio"], x["fim"]) for x in lic if x["tipo"] == t))
                                                       for t in {x["tipo"] for x in lic}), key=lambda kv: -kv[1])),
                         "lista": sorted(lic, key=lambda x: x["inicio"] or "")},
            "prova": {s: perfil_url.format(c=c, s=s) for s in ("mandatos", "filiacoes", "historicoAcademico", "profissao", "licencas")},
        }
    escritos.append(gravar("carreira.json", {
        "meta": meta({s: API + "/senador/{codigo}/" + s for s in ("mandatos", "filiacoes", "historicoAcademico", "profissao", "licencas")},
                     "Mandatos e filiações: todos os que a API publica (carreira inteira no Senado). Licenças: só as que "
                     "tocam a janela; dias contados dentro da janela, de início a fim inclusive. Histórico acadêmico e "
                     "profissão: como declarados ao Senado; lista vazia = a API não traz nada para ele (não quer dizer "
                     "que não tenha).",
                     denominador="dias_em_exercicio_na_janela (exercícios publicados em /mandatos) é a base para as licenças",
                     n_senadores=len(P3), faltou=dict(faltou)),
        "pessoas": P3}))

    # ---- 4. CEAPS
    nomes = {}
    for c, s in sens.items():
        nomes.setdefault(norm(s["nome"]), set()).add(c)
    P4, sem, provas, lidos = {}, Counter(), {}, []
    esperados = anos_ceaps()
    ilegiveis, atualizacao = [], {}
    nao_lig, nao_lig_motivo, fora_ex4 = {}, Counter(), []
    for ano in esperados:
        arq = CACHE / "ceaps" / f"despesa_ceaps_{ano}.csv"
        if not arq.exists():
            continue
        lidos.append(ano)
        provas[ano] = CEAPS_URL.format(ano=ano)
        b = arq.read_bytes()
        atualizacao[str(ano)] = ceaps_atualizacao(b)
        err = []
        for nome, x in ler_ceaps(b, ano, erros=err).items():
            # a segunda chave é por mês de competência: o mês que não cai num mandato do código casado não liga
            aceitos, c_ok, como_ok = {}, None, None
            for m, xm in sorted((x.get("por_mes") or {}).items()):
                c, como, motivo = ligar(nome, nomes, chave2, mes=f"{ano:04d}-{m:02d}")
                if c is None or c not in sens:
                    motivo = motivo or "fora_da_legislatura"
                    k_ = f"{nome} ({ano})"
                    z = nao_lig.setdefault(k_, {"motivo": motivo, "linhas": 0, "total_reais": 0.0, "meses": []})
                    z["linhas"] += xm["documentos"]
                    z["total_reais"] = round(z["total_reais"] + xm["total"], 2)
                    z["meses"].append(m)
                    nao_lig_motivo[motivo] += xm["documentos"]
                    if motivo in ("nome_sem_cadastro", "nome_ambiguo"):
                        sem[k_] += round(xm["total"], 2)
                    continue
                aceitos[m], c_ok, como_ok = xm, c, como
                if not chave2.em_exercicio(c, mes=f"{ano:04d}-{m:02d}"):
                    fora_ex4.append({"codigo": c, "nome": sens[c]["nome"], "mes": f"{ano:04d}-{m:02d}",
                                     "documentos": xm["documentos"], "total_reais": round(xm["total"], 2)})
            ileg_n = x.get("valores_ilegiveis", 0)
            if not aceitos:
                continue
            c = c_ok
            tot = sum(xm["total"] for xm in aceitos.values())
            docs = sum(xm["documentos"] for xm in aceitos.values())
            tipos = Counter()
            for xm in aceitos.values():
                tipos.update(xm["por_tipo"])
            pp = P4.setdefault(c, {"nome": sens[c]["nome"], "por_ano": {}, "total": 0.0, "documentos": 0,
                                   "casamento": set()})
            pp["casamento"].add(f"{como_ok}:{nome}" if como_ok == "alias" else como_ok)
            pp["por_ano"][str(ano)] = {"total": round(tot, 2), "documentos": docs,
                                       "meses_com_despesa": len(aceitos),
                                       "por_tipo": {k: round(v, 2) for k, v in tipos.most_common()},
                                       "valores_ilegiveis": ileg_n,
                                       "prova": provas[ano]}
            pp["total"] = round(pp["total"] + tot, 2)
            pp["documentos"] += docs
        ilegiveis += err
    for pp in P4.values():
        pp["casamento"] = sorted(pp["casamento"])
    if ilegiveis:
        log(f"CEAPS: {len(ilegiveis)} linha(s) com valor ilegível, fora da soma (ver meta.valores_ilegiveis)")
    if lidos:
        escritos.append(gravar("ceaps.json", {
            "meta": meta({str(a): provas[a] for a in lidos},
                         "Soma de VALOR_REEMBOLSADO por senador e ano de competência (ANO/MES do CSV), desde 02/2023. "
                         "O CSV identifica o senador só pelo nome parlamentar em maiúsculas: casa por igualdade exata com "
                         "o nome parlamentar da lista da legislatura 57 (nome repetido = não casa) e, como segunda chave, "
                         "um mandato do senador (titular ou suplente, pela API) que cobre o mês de competência. Valor "
                         "ilegível não vira zero: a linha fica fora da soma e é contada. Fornecedor e CPF/CNPJ "
                         "não são lidos.",
                         denominador="meses_com_despesa é o mês de competência com ao menos um lançamento no CSV; meses de exercício vêm de carreira.json. meses_com_despesa pode ser MAIOR que os meses de exercício (lançamento em mês sem exercício na API, ver ligados_fora_do_exercicio): o lançamento fica somado e sinalizado, não é erro; documentos = linhas do CSV",
                         anos_lidos=lidos, anos_esperados=list(esperados),
                         anos_faltando=[a for a in esperados if a not in lidos],
                         ultima_atualizacao_na_fonte=atualizacao,
                         renovacao="o CSV do ano corrente e o do anterior são baixados de novo a cada coleta "
                                   "(lançamentos tardios); os mais velhos, só se faltarem",
                         valores_ilegiveis={"n": len(ilegiveis), "regra": "valor que não é número em reais "
                                            "reconhecível: a linha fica fora da soma, de documentos e de meses, e é "
                                            "contada aqui e em por_ano.valores_ilegiveis", "linhas": ilegiveis[:200]},
                         segunda_chave=SEGUNDA_CHAVE + " Na CEAPS: o mês de competência (ANO/MES).",
                         nao_ligados={"linhas": sum(nao_lig_motivo.values()), "por_motivo": dict(nao_lig_motivo),
                                      "nomes": dict(sorted(nao_lig.items(), key=lambda kv: -kv[1]["total_reais"]))},
                         ligados_fora_do_exercicio={"regra": "ligação aceita (mandato cobre o mês), mas a API não dá "
                                                             "exercício em nenhum dia do mês; somado e sinalizado",
                                                    "linhas": sum(x["documentos"] for x in fora_ex4),
                                                    "lista": fora_ex4},
                         aliases={k: v[1] for k, v in ALIASES.items()},
                         exerceram_sem_nenhuma_linha_no_csv=[
                             {"codigo": c, "nome": sens[c]["nome"], "dias_em_exercicio_na_janela": len(dias_exercicio(ms_por[c]))}
                             for c in pop if c not in P4],
                         sem_cadastro={"n": len(sem), "total_reais": round(sum(sem.values()), 2),
                                                         "nomes": dict(sem.most_common())},
                         nao_alcancavel_na_coleta="adm.senado.gov.br (web service oficial da CEAPS); o CSV do mesmo dado foi lido em www.senado.leg.br"),
            "pessoas": P4}))

    # ---- 5. viagens
    P5 = {}
    for c in pop:
        dl = ler_cache(f"senador_{c}_licencas")
        if dl is None:
            continue
        mis = [x for x in licencas(dl) if sobrepoe(x["inicio"], x["fim"]) and eh_missao(x)]
        P5[c] = {"nome": sens[c]["nome"],
                 "missoes_licenca": {"total": len(mis), "dias": sum(dias(x["inicio"], x["fim"]) for x in mis),
                                     "por_ano": dict(sorted(Counter((x["inicio"] or "")[:4] for x in mis).items())),
                                     "lista": [{"inicio": x["inicio"], "fim": x["fim"], "tipo": x["tipo"]} for x in
                                               sorted(mis, key=lambda x: x["inicio"] or "")],
                                     "prova": perfil_url.format(c=c, s="licencas")},
                 "passagens_oficiais": {}}
    pas_lidos, pas_sem, pas_cont = [], Counter(), Counter()
    pas_motivo, pas_fora_ex, pas_ileg = Counter(), Counter(), []
    for ano in sorted(PASSAGENS_URL):
        arq = CACHE / "passagens" / f"passagens_{ano}.csv"
        if not arq.exists():
            continue
        pas_lidos.append(ano)
        for r in ler_passagens(arq.read_bytes()):
            pas_cont["linhas"] += 1
            di = data_br_iso(r["data"])
            if di and di < DESDE:
                pas_cont["antes_da_janela"] += 1
                continue
            if not di and ano == int(DESDE[:4]):
                # linha sem data da viagem (remarcação, reembolso) no relatório do ano em que a janela começa:
                # pode ser de janeiro, fora da janela; não é atribuída
                pas_cont[f"sem_data_no_relatorio_{ano}_nao_atribuida"] += 1
                continue
            if r["status"] and not norm(r["status"]).startswith("senador"):
                pas_cont["passageiro_nao_senador"] += 1
                continue
            quando = {"data": di} if di else {"ano": ano}
            c, como, motivo = ligar(r["passageiro"], nomes, chave2, **quando)
            if c is None or c not in sens:
                # nome só sai quando a própria linha diz que o passageiro é senador (sem status, pode ser servidor)
                motivo = motivo or "fora_da_legislatura"
                pas_motivo[motivo] += 1
                rot = f"{r['passageiro']} ({ano})" if r["status"] else f"(linha sem status de passageiro, {ano})"
                pas_sem[rot if motivo in ("nome_sem_cadastro", "nome_ambiguo") else f"{rot}: {motivo}"] += 1
                continue
            if not chave2.em_exercicio(c, **quando):
                pas_fora_ex[f"{sens[c]['nome']} ({ano})"] += 1
            if como == "alias":
                pas_cont["casadas_por_alias"] += 1
            pp = P5.setdefault(c, {"nome": sens[c]["nome"], "missoes_licenca": None, "passagens_oficiais": {}})
            y = pp["passagens_oficiais"].setdefault(str(ano), {"bilhetes_e_seguros": 0, "custo_reais": 0.0, "internacional": 0,
                                                               "nacional": 0, "seguro": 0, "custo_ilegivel": 0,
                                                               "motivos": Counter(), "prova": PASSAGENS_URL[ano]})
            y["bilhetes_e_seguros"] += 1
            if r["custo"] is None:
                # valor ilegível na planilha: o bilhete conta, o custo fica fora da soma e é contado
                y["custo_ilegivel"] += 1
                pas_cont["custo_ilegivel"] += 1
                pas_ileg.append({"codigo": c, "ano": ano, "data": r["data"], "valor_bruto": r.get("valor_ilegivel")})
            else:
                y["custo_reais"] = round(y["custo_reais"] + r["custo"], 2)
            sv = norm(r["servico"])
            y["seguro" if "seguro" in sv else ("internacional" if "internac" in sv else "nacional")] += 1
            y["motivos"][r["motivo"][:160]] += 1
            pas_cont["casadas"] += 1
    for pp in P5.values():
        for y in pp["passagens_oficiais"].values():
            y["motivos"] = dict(y["motivos"].most_common())
    escritos.append(gravar("viagens.json", {
        "meta": meta({"missoes_licenca": API + "/senador/{codigo}/licencas",
                      "passagens_oficiais": {str(a): PASSAGENS_URL[a] for a in pas_lidos}, "pagina": PASSAGENS_PAGINA},
                     "missoes_licenca: licenças do tipo 'Missão ...' (art. 40 do RISF) que tocam a janela, com dias dentro "
                     "dela. passagens_oficiais: linhas (com data da viagem desde 01/02/2023; sem data, só nos "
                     "relatórios de 2024 em diante) do relatório anual de controle de passagens e seguros (fora da "
                     "CEAPS) cujo passageiro é senador (coluna de status, quando existe), cujo nome casa exatamente com "
                     "o nome parlamentar e cujo mandato (API) cobre a data da viagem; custo = 'Custo Efetivo SF' (ou "
                     "'Total' quando a linha não traz o efetivo); custo ilegível fica fora da soma e é contado.",
                     denominador="missões: dias de exercício (carreira.json); passagens: linhas do CSV oficial",
                     anos_passagens_lidos=pas_lidos, aliases={k: v[1] for k, v in ALIASES.items()}, contagem_passagens=dict(pas_cont),
                     passagens_sem_cadastro=dict(pas_sem.most_common()),
                     segunda_chave=SEGUNDA_CHAVE + " Nas passagens: a data da viagem (sem data, o ano do relatório).",
                     passagens_nao_ligadas_por_motivo=dict(pas_motivo),
                     passagens_ligadas_fora_do_exercicio={"regra": "ligação aceita (mandato cobre a data), mas a API não "
                                                                   "dá exercício nesse dia; somado e sinalizado",
                                                          "linhas": sum(pas_fora_ex.values()), "nomes": dict(pas_fora_ex)},
                     custo_ilegivel={"n": len(pas_ileg), "regra": "célula de custo com valor que não é número em "
                                     "reais reconhecível: o bilhete conta em bilhetes_e_seguros, o custo fica fora de "
                                     "custo_reais e é contado em custo_ilegivel", "linhas": pas_ileg},
                     nao_publicado=["passagens do ano corrente: só na página do senador em www25.senado.leg.br (não lida aqui)",
                                    "diárias: não há arquivo por senador num host que a máquina de coleta alcance"]),
        "pessoas": P5}))

    # ---- 6. produtividade
    P6, faltou = {}, 0
    for c in pop:
        arq = CACHE / "processos" / f"{c}.json"
        if not arq.exists():
            faltou += 1
            continue
        uf = next((m["uf"] for m in ms_por[c] if LEGISLATURA in m["legislaturas"]), sens[c]["uf"])
        x = resumir_processos(json.loads(arq.read_text(encoding="utf-8")), sens[c]["nome"], uf)
        x["nome"] = sens[c]["nome"]
        x["prova"] = f"{API}/processo?codigoParlamentarAutor={c}&dataInicioApresentacao={DESDE}"
        P6[c] = x
    escritos.append(gravar("produtividade.json", {
        "meta": meta(API + "/processo?codigoParlamentarAutor={codigo}&dataInicioApresentacao=2023-02-01",
                     "Processos apresentados desde 01/02/2023 em que o senador é autor ou coautor (filtro da API). "
                     "'normativas' = PL, PLP, PEC, PDL, PRS e afins (os que podem virar norma); requerimentos, indicações "
                     "etc. em 'outras'. Conta-se por matéria, não por processo: a fase 2 (retorno da Câmara) e o "
                     "substitutivo ou emenda da Câmara ('PL 1/2023 (Substitutivo-CD)') são a mesma matéria, e processos "
                     "com a mesma norma gerada também; cada norma conta uma vez (processos_normativos e "
                     "agrupados_na_mesma_materia mostram a conta). O desfecho da matéria é virou_norma se alguma peça "
                     "gerou norma; senão, o da peça mais recente. Desfecho de cada peça, nesta ordem: virou_norma (normaGerada ou 'transformada em norma'); "
                     "aprovada_no_senado_remetida_a_camara; tramitando (tramitando=Sim); arquivada; prejudicada; "
                     "retirada_pelo_autor; rejeitada; vetada_totalmente; tramitacao_encerrada; outra_encerrada. primeiro_autor = o primeiro "
                     "nome do campo 'autoria' de algum processo da matéria é ele (nome parlamentar e UF).",
                     denominador="normativas (matérias, todas ou de primeiro autor) é o denominador de cada desfecho",
                     n_senadores=len(P6), faltou=faltou),
        "pessoas": P6}))
    for e in escritos:
        log(f"gravado {e}")
    return escritos


def main(argv=None):
    global CACHE, SAIDA
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("acao", choices=["coletar", "montar", "tudo"])
    ap.add_argument("--blocos", default="perfil,processos,ceaps,passagens,agenda,atas")
    ap.add_argument("--minutos", type=float, default=60)
    ap.add_argument("--cache", default=str(CACHE))
    ap.add_argument("--saida", default=str(SAIDA))
    a = ap.parse_args(argv)
    CACHE, SAIDA = Path(a.cache), Path(a.saida)
    if a.acao in ("coletar", "tudo"):
        cli = Cliente(CACHE)
        try:
            coletar(cli, set(a.blocos.split(",")), a.minutos)
        except Bloqueado as e:
            print(e, file=sys.stderr)
            with open(CACHE / "coleta.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"em": agora(), "bloqueio": str(e)}, ensure_ascii=False) + "\n")
        print(f"pedidos nesta execução: {cli.pedidos}")
    if a.acao in ("montar", "tudo"):
        montar()


if __name__ == "__main__":
    main()
