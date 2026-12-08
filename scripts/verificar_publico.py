#!/usr/bin/env python3
"""Varre o repositório atrás do que não pode ser publicado.

Uso:
    python scripts/verificar_publico.py [--raiz .] [--padroes ARQUIVO]

Procura em todo arquivo versionado (e nos não versionados que o .gitignore
não exclui), inclusive dentro de .gz, do XML de .xlsx e de Parquet (com pyarrow; sem ele,
cada Parquet vira achado):

- arquivo de log, pid, trava, plist, chave ou bundle;
- dado fora de dados/amostra/ e dados/cidades/, e arquivo acima de 1 MB (o achado
  sai pelo tamanho, antes de abrir: o conteúdo de arquivo acima do limite não é varrido);
- caminho absoluto de usuário (/Users/..., /home/<nome>/..., C:\\Users\\...);
- e-mail fora dos domínios de exemplo;
- CPF formatado com dígito verificador válido fora da lista de exemplo;
- telefone e data de nascimento, fora dos arquivos que testam a própria limpeza;
- token de serviço (GitHub, Hugging Face, OpenAI, AWS, Slack, JWT);
- identificador de revisão no formato ABC-01 ou ABC2-01;
- "art. 43, I" (licença de saúde no Senado) e "art. 97, § 3" (ausência na
  ALEP), e formas próximas, fora de fixture (tests/fixtures/) que se declara
  "Fixture sintética" nas primeiras linhas;
- código de licença do Senado que diz o motivo do afastamento (LS, LG, LTS,
  LP, LAP, LAF, LSP, LPA, L2) ligado a um código de parlamentar real, em JSON,
  JSON Lines, CSV e Parquet. Fixture usa
  código inventado, de 990000 a 999999.

`--padroes` acrescenta regras de um arquivo de texto, uma por linha, no
formato `expressão<TAB>exemplo que tem de disparar`. Cada exemplo é testado
antes da varredura; regra cujo exemplo não dispara é erro de configuração.

Sai com 0 sem achados, 1 com achados e 2 com erro de configuração.
"""
from __future__ import annotations

import argparse
import csv
import fnmatch
import gzip
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]

NOMES_PROIBIDOS = ["*.log", "*.pid", "*.lock", "*.plist", ".env", ".env.*", "*.pem", "*.key", "*.bundle"]
DADOS_PERMITIDOS = ["dados/README.md", "dados/DICIONARIO.md", "dados/LICENSE", "dados/manifesto.json",
                    "dados/amostra/*", "dados/cidades/*.yaml", "dados/cidades/*.json"]   # cadastros das casas: nomes reais só em dados/
LIMITE_BYTES = 1_000_000

# Valores de exemplo que os testes da limpeza usam de propósito.
CPF_EXEMPLO = {"000.000.000-00", "123.456.789-01", "123.456.789-09", "529.982.247-24", "529.982.247-25"}
DOMINIOS_EXEMPLO = {"exemplo.invalid", "exemplo.com.br", "example.com", "example.org", "ex.com", "b.com.br",
                    "users.noreply.github.com"}
EMAILS_EXEMPLO = {"dep.x@camara.leg.br"}

# O (?<!...) só deixa a busca começar no início de uma sequência: sem ele, uma linha longa sem "@" é relida a partir de
# cada caractere e o tempo cresce com o quadrado do tamanho. Os e-mails achados são os mesmos.
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
CPF = re.compile(r"(?<![\d.])(\d{3})\.(\d{3})\.(\d{3})-(\d{2})(?![\d])")
# Telefone: número com DDD entre parênteses, ou depois de uma palavra de contato. Data de nascimento: "nascido em 3 de
# maio de 1970", "nascida em 03/05/1970", "data de nascimento: ...". Os arquivos que testam a própria limpeza de dado
# pessoal usam exemplos de propósito e ficam de fora (CASOS_DE_LIMPEZA).
TELEFONE = re.compile(r"\(\d{2}\)\s?9?\s?\d{4}[-\s]?\d{4}\b|(?i:\b(?:fone|telefone|tel\.?|celular|zap|whats(?:app)?|contato)\b)"
                      r"[^\n\d]{0,20}\(?\d{2}\)?\s?9?\s?\d{4}[-\s]?\d{4}\b")
NASCIMENTO = re.compile(r"(?i)\bnascid[oa]s?\s+(?:em|no\s+dia|aos)\s+\d{1,2}\s*[º°]?\s*(?:/|de\s+[a-zç]+\s+de\s+\d{4})|"
                        r"\bdata\s+de\s+nascimento\s*:?\s*\d")
CASOS_DE_LIMPEZA = {"tests/test_limpar_pessoais.py", "tests/test_pessoais_js.py", "tests/fixtures/pessoais/casos.json",
                    "scripts/gerar_fixtures.py", "portal/gerador/limpar_pessoais.py", "portal/api/src/pessoais.js",
                    "tests/legis_api_pessoais.test.mjs"}
# Números de exemplo plantados nos controles positivos das outras limpezas.
TELEFONES_EXEMPLO = ("99876-5432", "99999-1234", "98765-4321")

REGRAS: list[tuple[str, re.Pattern]] = [
    ("caminho absoluto de usuário", re.compile(r"/Users/[A-Za-z][\w.-]*/|/home/(?!runner/)[a-z][\w-]*/|"
                                              r"[A-Z]:\\Users\\")),
    ("token de serviço", re.compile(r"\bghp_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}|\bhf_[A-Za-z0-9]{30,}|"
                                    r"\bsk-[A-Za-z0-9]{20,}|\bAKIA[0-9A-Z]{16}\b|\bxox[bpas]-[A-Za-z0-9-]{10,}|"
                                    r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.")),
    ("identificador de revisão", re.compile(r"(?<![\w-])[A-Z]{2,5}\d?-\d{2}(?![\w.])")),
    # Licença de saúde do Regimento do Senado (art. 43, I) e justificativa de ausência da ALEP (art. 97, § 3º): só
    # em fixture que se declara sintética nas primeiras linhas ("Fixture sintética").
    ("licença ou ausência do regimento", re.compile(
        r"(?i)\bart(?:igo)?\.?\s*43\s*(?:,|-|–|—)?\s*(?:inc(?:iso)?\.?\s*)?I\b(?!I)|"
        r"\binc(?:iso)?\.?\s*I\b[^.\n]{0,40}\bart(?:igo)?\.?\s*43\b|"
        r"\bart(?:igo)?\.?\s*97\s*,?\s*(?:§|par[áa]grafo)\s*3|"
        r"licen[çc]a\s+(?:para\s+)?tratamento\s+de\s+sa[úu]de\s+d[oa]\s+(?:Senador|Senadora|Deputad[oa]|Vereador|Vereadora)\b")),
]
MARCA_SINTETICA = "Fixture sintética"
# Identificadores no formato ABC-01 que são nome de coisa, não de revisão.
IDENTIFICADORES_LEGITIMOS = {"UTF-16", "UTF-32", "ISO-88", "SHA-25", "SHA-51", "RFC-91", "CID-10", "ABNT-10"}
# Este arquivo e o teste dele citam os padrões que procuram.
VERIFICADORES = {"scripts/verificar_publico.py", "tests/test_verificar_publico.py"}


# Licença por motivo pessoal (saúde, gestante, particular) ligada a parlamentar: nunca sai com código real.
# Siglas da tabela oficial de comparecimento do Senado que dizem o motivo pessoal da licença (saúde, gestante,
# paternidade ou adoção, doença na família, saúde-particular, particular) e a de licença de saúde até 120 dias.
CODIGOS_LICENCA = {"LS", "LG", "LTS", "LP", "LAP", "LAF", "LSP", "LPA", "L2"}
CODIGO_INVENTADO = range(990000, 1000000)
CHAVE_PARLAMENTAR = re.compile(r"(?i)^(codigo_?parlamentar|codigoparlamentar|codigo_?senador|id_?parlamentar|senador_codigo|senador|codigo_?deputado|parlamentar_id)$")


def licencas_de_parlamentar_real(dado) -> list[str]:
    """Objetos JSON com código de licença pessoal e código de parlamentar fora da faixa inventada."""
    out = []

    def real(v) -> bool:
        try:
            return int(str(v).strip()) not in CODIGO_INVENTADO
        except ValueError:
            return True

    def andar(x):
        if isinstance(x, dict):
            licenca = [v for v in x.values() if isinstance(v, str) and v.strip() in CODIGOS_LICENCA]
            codigos = [v for k, v in x.items() if CHAVE_PARLAMENTAR.match(str(k)) and isinstance(v, (int, str))]
            if licenca and any(real(c) for c in codigos):
                out.append(f"{licenca[0]} para o parlamentar {codigos[0]}")
            for k, v in x.items():
                if re.fullmatch(r"(?i)senadores|parlamentares|deputados", str(k)) and isinstance(v, dict):
                    # {código: {"votos": [[votação, sigla], ...]}}: a chave é o código do parlamentar
                    for cod, reg in v.items():
                        votos = reg.get("votos") if isinstance(reg, dict) else None
                        for par in votos or []:
                            if (isinstance(par, list) and len(par) == 2 and isinstance(par[1], str)
                                    and par[1].strip() in CODIGOS_LICENCA and real(cod)):
                                out.append(f"{par[1]} para o parlamentar {cod}")
                andar(v)
        elif isinstance(x, list):
            for v in x:
                andar(v)
    andar(dado)
    return out


COLUNA_DE_ID = re.compile(r"(?i)cod|(^|_)id($|_)|parlamentar|senador|deputad|vereador")


def licencas_em_csv(texto: str) -> list[str]:
    """CSV com sigla de licença pessoal e código de parlamentar fora da faixa inventada, com ou sem cabeçalho e com
    qualquer nome de coluna: com cabeçalho, contam as colunas cujo nome parece de código ou id; sem cabeçalho (primeira
    linha com número), conta todo número inteiro da linha."""
    amostra = texto[:4096]
    delim = ";" if amostra.count(";") > amostra.count(",") else ("\t" if amostra.count("\t") > amostra.count(",") else ",")
    try:
        linhas = [[c.strip() for c in r] for r in csv.reader(texto.splitlines(), delimiter=delim) if r]
    except csv.Error:
        return []
    if not linhas:
        return []
    cab = None if any(re.fullmatch(r"\d+", c) for c in linhas[0]) else linhas[0]
    cols = None if cab is None else [i for i, c in enumerate(cab) if COLUNA_DE_ID.search(c)]
    out = []
    for r in (linhas if cab is None else linhas[1:]):
        lic = [c for c in r if c in CODIGOS_LICENCA]
        if not lic:
            continue
        cand = [r[i] for i in (cols if cols is not None else range(len(r))) if i < len(r)]
        reais = [c for c in cand if re.fullmatch(r"\d+", c) and int(c) not in CODIGO_INVENTADO]
        if reais:
            out.append(f"{lic[0]} para o parlamentar {reais[0]}")
    return out


def cpf_valido(digitos: str) -> bool:
    if len(digitos) != 11 or len(set(digitos)) == 1:
        return False
    for n in (9, 10):
        soma = sum(int(digitos[i]) * (n + 1 - i) for i in range(n))
        dv = (soma * 10) % 11 % 10
        if dv != int(digitos[n]):
            return False
    return True


class ParquetIlegivel(Exception):
    """Há Parquet e não há pyarrow para ler: vira achado, nunca zero silencioso."""


def texto_de_parquet(p: Path) -> str:
    """Cada linha do Parquet como JSON, uma por linha, com todas as colunas."""
    try:
        import pyarrow.parquet as pq
    except ImportError as e:
        raise ParquetIlegivel(str(e)) from e
    linhas = pq.read_table(p).to_pylist()
    return "\n".join(json.dumps(x, ensure_ascii=False, default=str) for x in linhas)


def texto_de(p: Path) -> str | None:
    """Texto do arquivo, abrindo .gz, o XML de .xlsx e o Parquet; None para binário."""
    if p.suffix == ".parquet":
        return texto_de_parquet(p)
    dados = p.read_bytes()
    if p.suffix == ".gz":
        try:
            dados = gzip.decompress(dados)
        except OSError:
            return None
    elif p.suffix in (".xlsx", ".docx", ".ods"):
        try:
            with zipfile.ZipFile(p) as z:
                dados = b"\n".join(z.read(n) for n in z.namelist() if n.endswith(".xml"))
        except zipfile.BadZipFile:
            return None
    try:
        return dados.decode("utf-8")
    except UnicodeDecodeError:
        return None


def arquivos(raiz: Path) -> list[str]:
    try:
        r = subprocess.run(["git", "-C", str(raiz), "ls-files", "-co", "--exclude-standard", "-z"],
                           check=True, capture_output=True)
        nomes = [n for n in r.stdout.decode().split("\0") if n]
    except (subprocess.CalledProcessError, FileNotFoundError):
        nomes = [p.relative_to(raiz).as_posix() for p in raiz.rglob("*")
                 if p.is_file() and ".git" not in p.relative_to(raiz).parts]
    return [n for n in nomes if (raiz / n).is_file() and "__pycache__" not in n]


def ler_padroes(caminho: Path) -> list[tuple[str, re.Pattern]]:
    """Regras extras: `expressão<TAB>exemplo`. O exemplo tem de disparar."""
    regras = []
    for n, linha in enumerate(caminho.read_text(encoding="utf-8").splitlines(), 1):
        if not linha.strip() or linha.startswith("#"):
            continue
        expr, _, exemplo = linha.partition("\t")
        r = re.compile(expr)
        if not exemplo or not r.search(exemplo):
            raise ValueError(f"{caminho}:{n}: o exemplo não dispara a regra")
        regras.append((f"padrão extra {n} ({expr[:40]})", r))
    return regras


def registros_de(rel: str, texto: str):
    """O conteúdo estruturado de JSON, JSON Lines, CSV e Parquet (já em JSON Lines), para a regra de licença."""
    nome = rel[:-3] if rel.endswith(".gz") else rel
    try:
        if nome.endswith(".json"):
            return json.loads(texto)
        if nome.endswith((".jsonl", ".parquet")):
            return [json.loads(l) for l in texto.splitlines() if l.strip()]
        if nome.endswith(".csv"):
            amostra = texto[:4096]
            delim = ";" if amostra.count(";") > amostra.count(",") else ","
            return list(csv.DictReader(texto.splitlines(), delimiter=delim))
    except (ValueError, csv.Error):
        return None
    return None


def achados_no_texto(rel: str, texto: str, regras) -> list[str]:
    out = []
    for m in EMAIL.finditer(texto):
        e = m.group(0)
        if e not in EMAILS_EXEMPLO and e.split("@", 1)[1].lower() not in DOMINIOS_EXEMPLO:
            out.append(f"{rel}: e-mail")
    for m in CPF.finditer(texto):
        if m.group(0) not in CPF_EXEMPLO and cpf_valido("".join(m.groups())):
            out.append(f"{rel}: CPF com dígito válido")
    if rel not in CASOS_DE_LIMPEZA:
        if any(not m.group(0).endswith(TELEFONES_EXEMPLO) for m in TELEFONE.finditer(texto)):
            out.append(f"{rel}: telefone")
        if NASCIMENTO.search(texto):
            out.append(f"{rel}: data de nascimento")
    dado = registros_de(rel, texto)
    if dado is not None:
        out += [f"{rel}: licença pessoal ligada a parlamentar real ({x})" for x in licencas_de_parlamentar_real(dado)]
    nome = rel[:-3] if rel.endswith(".gz") else rel
    if nome.endswith((".csv", ".tsv")) and not (dado and licencas_de_parlamentar_real(dado)):
        out += [f"{rel}: licença pessoal ligada a parlamentar real ({x})" for x in licencas_em_csv(texto)]
    for nome, r in regras:
        for m in r.finditer(texto):
            if nome == "identificador de revisão" and m.group(0)[:6] in IDENTIFICADORES_LEGITIMOS:
                continue
            if nome == "licença ou ausência do regimento" and rel.startswith("tests/fixtures/") \
                    and MARCA_SINTETICA in texto[:600]:
                continue
            linha = texto.count("\n", 0, m.start()) + 1
            out.append(f"{rel}:{linha}: {nome}")
    return out


def verificar(raiz: Path, extras: list | None = None) -> list[str]:
    regras = REGRAS + (extras or [])
    achados = []
    for rel in arquivos(raiz):
        p = raiz / rel
        if any(fnmatch.fnmatchcase(p.name, g) for g in NOMES_PROIBIDOS):
            achados.append(f"{rel}: tipo de arquivo que não se publica")
        if rel.startswith("dados/") and not any(fnmatch.fnmatchcase(rel, g) for g in DADOS_PERMITIDOS):
            achados.append(f"{rel}: dado fora de dados/amostra/")
        if p.stat().st_size > LIMITE_BYTES:
            # O corte vem antes de ler: arquivo grande já é achado, e casar as regras num texto desse tamanho pode
            # não terminar.
            achados.append(f"{rel}: acima de {LIMITE_BYTES} bytes, conteúdo não varrido")
            continue
        if rel in VERIFICADORES:
            continue
        try:
            texto = texto_de(p)
        except ParquetIlegivel:
            achados.append(f"{rel}: Parquet não lido (instale pyarrow)")
            continue
        if texto is not None:
            achados += achados_no_texto(rel, texto, regras)
    return achados


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--raiz", type=Path, default=RAIZ)
    ap.add_argument("--padroes", type=Path, help="arquivo com regras extras")
    a = ap.parse_args(argv)
    try:
        extras = ler_padroes(a.padroes) if a.padroes else []
    except (OSError, ValueError, re.error) as e:
        print(f"erro de configuração: {e}", file=sys.stderr)
        return 2
    achados = verificar(a.raiz, extras)
    for x in achados:
        print(x)
    print(f"{len(achados)} achado(s), {len(REGRAS) + len(extras) + 4} regras de texto")
    return 1 if achados else 0


if __name__ == "__main__":
    sys.exit(main())
