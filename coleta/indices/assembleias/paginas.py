"""Ferramentas dos coletores de assembleias que leem páginas HTML de um host só (BA, CE, GO, MG, RJ, RS, SC, SP).

Reúne o cliente (coleta/_http.py, Cliente), a leitura de texto das páginas, o casamento de nome com o cadastro e o
formato de saída dos índices. Só biblioteca padrão. Cada coletor importa tudo daqui com `from ... import *`; a lista
do que sai está em __all__.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html as _html
import json
import re
import sys
import unicodedata
import urllib.parse
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))
from coleta._http import (AGENTE, Bloqueio, Cliente, ErroFonte, Prazo, PrazoEsgotado,  # noqa: E402
                          ProibidoPorRobots, abrir_padrao, agora_iso as agora)

DESDE_PADRAO = "2023-02-01"      # início da legislatura estadual 2023-2027

__all__ = ["RAIZ", "AGENTE", "DESDE_PADRAO", "Bloqueio", "Cliente", "ErroFonte", "Prazo", "PrazoEsgotado",
           "ProibidoPorRobots", "abrir_padrao", "agora", "decodificar", "texto", "data_br", "normalizar_nome",
           "linhas_tabela", "id_cadastro", "carregar_cadastro", "propor_mapa", "carregar_mapa", "somar", "distribuir",
           "montar_indice", "gravar_json", "argumentos", "pagina_seguinte", "no_prazo"]


# -- texto
def decodificar(b):
    """Bytes de uma página -> str pelo charset declarado (meta ou XML); sem declaração, UTF-8 e, se falhar, cp1252."""
    m = re.search(rb'charset=["\']?([A-Za-z0-9_-]+)', b[:4000]) or re.search(rb'encoding=["\']([A-Za-z0-9_-]+)', b[:200])
    if m:
        try:
            return b.decode(m.group(1).decode("ascii"), "replace")
        except LookupError:
            pass
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("cp1252", "replace")


def texto(s):
    """HTML -> texto de uma linha (tags fora, entidades resolvidas). Não corrige nada do texto oficial."""
    if s is None:
        return ""
    s = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", s)
    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def data_br(s):
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", s or "")
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
    except ValueError:
        return None


def normalizar_nome(s):
    """Chave de comparação de nome: sem acento, maiúsculas, sem 'Deputado(a)', sem pontuação."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).upper()
    s = re.sub(r"^\s*(DEPUTAD[OA]S?|DEP\.)\s+", "", s)
    s = re.sub(r"[^A-Z0-9]+", " ", s)
    return " ".join(s.split())


def linhas_tabela(html_):
    """Cada <tr> como lista de células em texto."""
    out = []
    for tr in re.findall(r"(?is)<tr\b.*?</tr>", html_):
        cel = re.findall(r"(?is)<t[dh]\b[^>]*>(.*?)</t[dh]>", tr)
        out.append([texto(c) for c in cel])
    return out


# -- cadastro e casamento
def id_cadastro(dep):
    """Id do deputado no estadual.json: o campo `id` se existir; senão o último trecho do link oficial `u`
    (PerfilDeputado/990599 -> '990599'; /deputado/fulano-exemplo/ -> 'fulano-exemplo'). Sem `u`, não há id."""
    if dep.get("id"):
        return str(dep["id"])
    u = dep.get("u")
    if not u:
        return None
    caminho = [x for x in urllib.parse.urlsplit(u).path.split("/") if x]
    return caminho[-1] if caminho else None


def carregar_cadastro(uf, caminho=None):
    caminho = Path(caminho) if caminho else RAIZ / "dados" / "portal" / "estadual.json"
    if not caminho.exists():
        return []
    e = json.loads(caminho.read_text(encoding="utf-8"))
    return [d for d in e.get("deputados_estaduais", []) if d.get("uf") == uf]


def propor_mapa(nomes_fonte, cadastro):
    """Proposta de casamento nome da fonte -> id do cadastro, SÓ para conferência humana.

    Casa quando o nome normalizado é idêntico e único nos dois lados. Não é aplicada sozinha: a regra do Legis
    proíbe casar só por nome; quem confere a proposta é a segunda chave. Ambíguo ou ausente fica None."""
    por_nome = {}
    for d in cadastro:
        por_nome.setdefault(normalizar_nome(d["nome"]), []).append(d)
    fonte = {}
    for n in nomes_fonte:
        fonte.setdefault(normalizar_nome(n), []).append(n)
    out = {}
    for n in sorted(set(nomes_fonte)):
        k = normalizar_nome(n)
        c = por_nome.get(k, [])
        unico = len(c) == 1 and len(set(fonte[k])) == 1
        out[n] = {"id": id_cadastro(c[0]) if unico else None, "nome_cadastro": c[0]["nome"] if unico else None,
                  "motivo": "nome idêntico e único" if unico else ("ambíguo" if len(c) > 1 else "sem par no cadastro")}
    return out


def carregar_mapa(caminho):
    """Mapa conferido por uma pessoa: {"nome na fonte": "id do cadastro"}. Só ele casa nome com id."""
    if not caminho:
        return {}
    m = json.loads(Path(caminho).read_text(encoding="utf-8"))
    return {normalizar_nome(k): str(v) for k, v in m.items() if v}


def somar(alvo, novo):
    """Soma contagens (int), une listas e dicionários; usado para juntar blocos do mesmo deputado."""
    for k, v in novo.items():
        if isinstance(v, bool) or not isinstance(v, (int, list, dict)):
            alvo.setdefault(k, v)
        elif isinstance(v, int):
            alvo[k] = alvo.get(k, 0) + v
        elif isinstance(v, list):
            alvo[k] = list(alvo.get(k, [])) + [x for x in v if x not in alvo.get(k, [])]
        else:
            somar(alvo.setdefault(k, {}), v)
    return alvo


def distribuir(por_nome, mapa):
    """Blocos por nome da fonte -> (pessoas por id, sem_cadastro por nome). Só o mapa conferido casa."""
    pessoas, sem = {}, {}
    for nome, blocos in sorted(por_nome.items()):
        i = mapa.get(normalizar_nome(nome))
        somar(pessoas.setdefault(i, {}) if i else sem.setdefault(nome, {}), blocos)
    return pessoas, sem


# -- saída no formato dos índices de pessoa (presença, autoria, relatoria, votos)
def montar_indice(casa, nome_casa, desde, ate, fontes, regras, nao_publicado, pessoas, sem_cadastro=None,
                  extras=None):
    out = {"casa": casa, "nome_casa": nome_casa, "gerado_em": agora(), "janela": {"desde": desde, "ate": ate},
           "fontes": fontes, "regras": regras, "nao_publicado": sorted(nao_publicado), "pessoas": pessoas}
    if sem_cadastro:
        out["sem_cadastro"] = sem_cadastro
    out.update(extras or {})
    return out


def gravar_json(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def argumentos(descricao, indices):
    ap = argparse.ArgumentParser(description=descricao)
    ap.add_argument("--minutos", type=float, default=30, help="prazo total; ao esgotar grava o que tem e sai (0 = sem prazo útil)")
    ap.add_argument("--desde", default=DESDE_PADRAO)
    ap.add_argument("--ate", default=dt.date.today().isoformat())
    ap.add_argument("--so", default=",".join(indices), help="índices a coletar, separados por vírgula: " + ",".join(indices))
    ap.add_argument("--mapa", help="JSON conferido por pessoa: nome na fonte -> id do cadastro")
    ap.add_argument("--cadastro", help="estadual.json (padrão: dados/portal/estadual.json)")
    ap.add_argument("--saida", help="arquivo do índice (padrão: dados/indices/<casa>.json)")
    ap.add_argument("--cache", help="pasta do cache (padrão: dados/indices/assembleias/cache/<uf>)")
    return ap


def pagina_seguinte(cli, url, n, accept="text/html", fresco=False):
    """Página n (> primeira) de uma lista: HTTP 404/410 depois da primeira quer dizer fim da lista, não erro.
    Bloqueio, robots e prazo continuam subindo."""
    try:
        return decodificar(cli.get(url, accept, fresco=fresco))
    except Bloqueio:
        raise
    except ErroFonte as e:
        if n > 1 and re.search(r"HTTP (404|410)\b", str(e)):
            return ""
        raise


def no_prazo(rel, nome, f, *a, **k):
    """Roda uma etapa; bloqueio, robots e prazo viram registro no relatório em vez de exceção."""
    try:
        return f(*a, **k)
    except PrazoEsgotado as e:
        rel.setdefault("incompleto", {})[nome] = str(e)
    except ProibidoPorRobots as e:
        rel.setdefault("bloqueios", {})[nome] = f"BLOQUEADO (robots.txt) em {agora()}: {e}"
    except Bloqueio as e:
        rel.setdefault("bloqueios", {})[nome] = f"BLOQUEADO em {agora()}: {e}"
    except ErroFonte as e:
        rel.setdefault("erros", {})[nome] = str(e)[:400]
    return None
