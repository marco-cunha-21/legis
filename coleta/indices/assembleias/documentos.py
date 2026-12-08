"""Ferramentas dos coletores de assembleias que leem atas, diários e páginas de proposição (MA, MS, MT, PA).

Reúne o cliente (coleta/_http.py, ClienteDocumentos, aqui com o nome Cliente), a leitura de PDF e HTML em linhas,
números e datas por extenso das atas e o casamento com o cadastro, que só acontece com nome e partido iguais. Só
biblioteca padrão; para PDF, pdftotext (poppler) ou pypdf. Cada coletor importa tudo daqui com `from ... import *`;
a lista do que sai está em __all__.
"""
from __future__ import annotations

import datetime as dt
import html as _html
import json
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))
from coleta._http import (AGENTE, TOKEN_ROBOTS, Bloqueio, NaoAchado, PrazoEsgotado, Robots,  # noqa: E402
                          ClienteDocumentos as Cliente, abrir_urllib)

ESPERA_MINIMA_S = Cliente.ESPERA_MINIMA_S
CADASTRO_PADRAO = RAIZ / "dados" / "portal" / "estadual.json"

__all__ = ["RAIZ", "AGENTE", "TOKEN_ROBOTS", "ESPERA_MINIMA_S", "CADASTRO_PADRAO", "Bloqueio", "Cliente", "NaoAchado",
           "PrazoEsgotado", "Robots", "abrir_urllib", "norm", "slug", "pid_estadual", "limpar_nome", "TAG",
           "sem_tags", "html_para_linhas", "pdf_texto", "numero_extenso", "data_extenso", "partido_norm",
           "mesmo_partido", "carregar_cadastro", "casar", "gravar_json", "agora_utc", "argumentos_comuns"]


def norm(s):
    """Mesma normalização do portal (a função `norm` do portal): sem acento, minúsculo, só [a-z0-9] e espaço."""
    s = unicodedata.normalize("NFD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def slug(s):
    return norm(s).replace(" ", "-")


def pid_estadual(uf, nome):
    """Id do deputado estadual no portal: `${uf}-${slug(n)}` (o `_id` do portal)."""
    return f"{uf.lower()}-{slug(nome)}"


def limpar_nome(s):
    s = re.sub(r"^\s*(deputad[oa]s?|dep\.?|dr[ao]?\.?\s+deputad[oa])\s+", "", str(s or ""), flags=re.I)
    return re.sub(r"\s+", " ", s).strip(" .,;:-–—")


TAG = re.compile(r"""<(?:[^>"']|"[^"]*"|'[^']*')*>""")      # aspas podem ter '>' (title="Próxima >")


def sem_tags(s):
    return re.sub(r"\s+", " ", _html.unescape(TAG.sub(" ", s))).strip()


def html_para_linhas(html_txt):
    t = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", html_txt)
    t = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h[1-6]|td|th|dd|dt|table|section|article)>", "\n", t)
    t = _html.unescape(TAG.sub(" ", t))
    return [re.sub(r"[ \t ]+", " ", ln).strip() for ln in t.splitlines() if ln.strip()]


def pdf_texto(caminho, layout=True):
    """Texto do PDF: pdftotext (poppler) se houver; senão pypdf; senão erro explicando o que instalar."""
    if shutil.which("pdftotext"):
        args = ["pdftotext", "-enc", "UTF-8"] + (["-layout"] if layout else []) + [str(caminho), "-"]
        r = subprocess.run(args, capture_output=True, timeout=300)
        if r.returncode == 0:
            return r.stdout.decode("utf-8", "replace")
    try:
        import pypdf  # opcional
    except ImportError as e:
        raise RuntimeError("sem leitor de PDF: instale o poppler (pdftotext) ou o pacote pypdf") from e
    return "\n".join((p.extract_text() or "") for p in pypdf.PdfReader(str(caminho)).pages)


# ---------- números e datas por extenso (atas) ----------

_UNID = {"zero": 0, "nenhum": 0, "nenhuma": 0, "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4,
         "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12, "treze": 13,
         "catorze": 14, "quatorze": 14, "quinze": 15, "dezesseis": 16, "dezessete": 17, "dezoito": 18,
         "dezenove": 19, "vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50, "sessenta": 60,
         "setenta": 70, "oitenta": 80, "noventa": 90, "cem": 100, "primeiro": 1}
_MESES = {m: i + 1 for i, m in enumerate(["janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho",
                                           "agosto", "setembro", "outubro", "novembro", "dezembro"])}


def numero_extenso(s):
    """'doze' -> 12, 'vinte e um' -> 21, 'nenhum' -> 0, '15' -> 15; None se não for número."""
    n = norm(s)
    if re.fullmatch(r"\d+", n):
        return int(n)
    total, achou = 0, False
    for p in n.split():
        if p == "e":
            continue
        if p == "mil":
            total = (total or 1) * 1000
            achou = True
            continue
        if p not in _UNID:
            return None
        total += _UNID[p]
        achou = True
    return total if achou else None


def data_extenso(s):
    """'vinte e cinco de março de dois mil e vinte e seis' -> date(2026, 3, 25)."""
    m = re.fullmatch(r"(.+?) de ([a-z]+) de (.+)", norm(s))
    if not m or m.group(2) not in _MESES:
        return None
    dia, ano = numero_extenso(m.group(1)), numero_extenso(m.group(3))
    if dia is None or ano is None:
        return None
    try:
        return dt.date(ano, _MESES[m.group(2)], dia)
    except ValueError:
        return None


# ---------- cadastro e casamento (nunca só pelo nome) ----------

_SIGLA = {"rep": "republicanos", "republicanos": "republicanos", "pode": "podemos", "podemos": "podemos",
          "uniao brasil": "uniao", "uniao": "uniao", "ub": "uniao", "pc do b": "pcdob", "pcdob": "pcdob", "sd": "solidariedade",
          "solidariedade": "solidariedade", "mdb": "mdb", "pmdb": "mdb", "psdb": "psdb", "pt": "pt", "pl": "pl",
          "pp": "pp", "progressistas": "pp", "psd": "psd", "psb": "psb", "pdt": "pdt", "psol": "psol",
          "avante": "avante", "cidadania": "cidadania", "novo": "novo", "agir": "agir", "pv": "pv", "prd": "prd",
          "mobiliza": "mobiliza", "pmb": "pmb", "dc": "dc", "rede": "rede", "pcb": "pcb", "pco": "pco"}


def partido_norm(p):
    n = norm(p)
    return _SIGLA.get(n, n)


def mesmo_partido(a, b):
    """Igual depois de normalizar a sigla; ou uma sigla dentro de uma federação/coligação ('FE UNIÃO PP' ⊃ 'UNIÃO')."""
    na, nb = partido_norm(a), partido_norm(b)
    if not na or not nb or "sem partido" in (na, nb):
        return bool(na) and na == nb
    if na == nb:
        return True
    ta = {_SIGLA.get(t, t) for t in na.split()} - {"fe", "federacao"}
    tb = {_SIGLA.get(t, t) for t in nb.split()} - {"fe", "federacao"}
    menor, maior = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return bool(menor) and menor <= maior and len(menor) == 1


def carregar_cadastro(uf, arquivo=None):
    caminho = Path(arquivo or CADASTRO_PADRAO)
    d = json.loads(caminho.read_text(encoding="utf-8"))
    lista = d.get("deputados_estaduais") or d.get("deputados") or []
    out = []
    for x in lista:
        if x.get("uf") != uf:
            continue
        nome = x.get("nome") or x.get("n")
        out.append({"pid": pid_estadual(uf, nome), "nome": nome, "partido": x.get("partido") or x.get("p"),
                    "u": x.get("u")})
    return out


def casar(nome, partido, cadastro):
    """(pid, candidatos). pid só com nome igual + partido igual (segunda chave). Sem partido na fonte: pid None."""
    alvo = norm(limpar_nome(nome))
    cands = [c for c in cadastro if norm(limpar_nome(c["nome"])) == alvo]
    if len(cands) == 1 and partido and mesmo_partido(partido, cands[0]["partido"]):
        return cands[0]["pid"], cands
    return None, cands


def gravar_json(caminho, obj):
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(caminho.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(caminho)


def agora_utc():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def argumentos_comuns(p, casa):
    p.add_argument("--desde", default="2025-02-01", help="início da janela (AAAA-MM-DD)")
    p.add_argument("--ate", default=dt.date.today().isoformat(), help="fim da janela (AAAA-MM-DD)")
    p.add_argument("--minutos", type=float, default=30.0, help="prazo desta execução; a próxima continua de onde parou")
    p.add_argument("--espera", type=float, default=ESPERA_MINIMA_S, help="intervalo mínimo entre pedidos (s)")
    p.add_argument("--cache", default=str(RAIZ / "dados" / "indices" / "assembleias" / "cache" / casa.split("-")[-1]))
    p.add_argument("--saida", default=str(RAIZ / "dados" / "indices" / f"{casa}.json"))
    p.add_argument("--cadastro", default=str(CADASTRO_PADRAO))
    p.add_argument("--sem-rede", action="store_true", help="só refaz o índice a partir do cache em disco")
    return p
