"""Gera as páginas das câmaras com SAPL; só o que passou na conferência vira fato.

Gera HTML estático por câmara a partir do acervo SAPL e da conferência bruta.
Não publica: escreve num diretório, e publicar é decisão humana.

Regras que o HTML obedece, todas com teste:

1. Só `conferido` aparece como fato. Votação `inconsistente` ou
   `nao_conferivel` não sai: sai a contagem delas, com o motivo, porque
   esconder que algo foi barrado também seria desonesto.
2. Nome só por chave estrangeira. O nome de quem votou vem de
   `Parlamentar.nome_parlamentar` pelo id que o próprio voto carrega. Nenhum
   nome é inferido, casado ou adivinhado aqui.
3. Voto secreto nunca aparece individualmente, nem conferido, só o total.
4. A evidência acompanha a afirmação. Cada decisão leva o link do registro
   na API da câmara de onde saiu.
5. Vídeo por embed oficial. `youtube-nocookie.com/embed/<id>`: o uso que
   a plataforma permite. Nada é baixado. O link para o momento da votação
   (`?start=`) só aparece quando o horário do painel é confiável.
6. Todo texto vindo da câmara é escapado.
"""
from __future__ import annotations

import html
import re
import urllib.parse
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from legis.conferencia_sapl import Fato, conferir
from legis.sapl_ingestao import Acervo

_YT_ID = re.compile(r"(?:v=|youtu\.be/|/embed/|/live/)([A-Za-z0-9_-]{11})")

ROTULO_VOTO = {"sim": "Sim", "nao": "Não", "abstencao": "Abstenção",
               "nao_votou": "Não votou"}


def embed_youtube(url: str | None) -> str | None:
    """URL de vídeo do YouTube -> URL de embed (domínio sem cookie)."""
    if not url:
        return None
    h = urllib.parse.urlparse(url if "//" in url else "//" + url).netloc.lower()
    if not h.endswith(("youtube.com", "youtu.be")):
        return None
    m = _YT_ID.search(url)
    return f"https://www.youtube-nocookie.com/embed/{m.group(1)}" if m else None


# --- O momento da votação no vídeo, sem baixar nada -----------------------
#
# O painel eletrônico do SAPL grava `data_hora` de cada votação (João Pessoa,
# Rio das Ostras e Toritama, medidos em 22/10/2026, gravam ao vivo, com
# segundos de diferença entre itens). A sessão traz `data_inicio`/`hora_inicio`
# e, muitas vezes, o link do YouTube que a própria câmara cadastrou. Daí sai o
# deslocamento aproximado, e o embed oficial aceita `?start=`.
#
# Aproximado de verdade: a transmissão pode começar antes ou depois da
# `hora_inicio`. Por isso recua uma margem e a página diz "aproximado".
# E nem sempre vale: Conselheiro Lafaiete lança as votações no dia seguinte,
# todas no mesmo segundo: aí o horário é do lançamento, não do voto, e o
# deslocamento seria mentira. A guarda de lançamento em lote existe por isso.
MARGEM_ANTES_S = 120
# desligado por padrão (auditoria independente de 22/10/2026): no código do
# SAPL `data_hora` é auto_now: hora da última gravação do registro, não do
# voto; uma correção posterior a move. E `hora_inicio` é digitado à mão, não o
# início da transmissão. Sem calibrar contra vídeos reais, o link pode errar
# por minutos e dizer "o momento da votação" seria afirmação sem prova.
# Ligar só depois de calibração (ex.: actualStartTime da Data API + amostra
# conferida à mão). Rota sem heurística: `Orador.url_discurso`, quando a
# própria câmara preenche.
MOSTRAR_MOMENTO = False
DURACAO_MAXIMA_S = 8 * 3600
MINIMO_PARA_JULGAR_LOTE = 3


def _instante(iso: Any) -> datetime | None:
    if not isinstance(iso, str) or not iso:
        return None
    # Fração de segundo descartada: o SAPL manda 6 dígitos, mas Python < 3.11
    # recusa frações de outro tamanho, e o segundo inteiro basta aqui.
    try:
        d = datetime.fromisoformat(re.sub(r"\.\d+", "", iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else None


def lancado_em_lote(horarios: list[Any]) -> bool:
    """Votações lançadas depois, de uma vez: o horário é do lançamento.

    Critério: com 3+ votações datadas, metade ou mais caem no mesmo segundo
    de outra. Votação ao vivo leva de segundos a minutos entre itens.
    """
    ds = [d for d in (_instante(h) for h in horarios) if d]
    if len(ds) < MINIMO_PARA_JULGAR_LOTE:
        return False
    segundos = Counter(d.replace(microsecond=0) for d in ds)
    repetidos = sum(c for c in segundos.values() if c > 1)
    return repetidos * 2 >= len(ds)


def momento_no_video(sessao: dict[str, Any], data_hora_voto: Any,
                     horarios_da_sessao: list[Any]) -> int | None:
    """Segundos desde o início da sessão até pouco antes do voto, ou None.

    None sempre que a conta não for confiável: sem horário, fuso ausente,
    fora da janela da sessão, ou votações lançadas em lote.
    """
    voto = _instante(data_hora_voto)
    dia, hora = sessao.get("data_inicio"), sessao.get("hora_inicio")
    if not voto or not isinstance(dia, str) or not isinstance(hora, str):
        return None
    if lancado_em_lote(horarios_da_sessao):
        return None
    try:
        inicio = datetime.fromisoformat(f"{dia}T{hora[:5]}").replace(tzinfo=voto.tzinfo)
    except ValueError:
        return None
    desloc = (voto - inicio).total_seconds()
    if not 0 <= desloc <= DURACAO_MAXIMA_S:
        return None
    return int(max(0, desloc - MARGEM_ANTES_S))


def _data_br(iso: Any) -> str:
    """'2026-10-21' -> '21/10/2026'; o que não for data ISO passa como veio."""
    t = str(iso or "")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t):
        return f"{t[8:10]}/{t[5:7]}/{t[:4]}"
    return t


def _e(x: Any) -> str:
    return html.escape(str(x if x is not None else ""), quote=True)


def _descricao(registro: dict[str, Any], ordem: dict[str, Any]) -> str:
    """O `__str__` que o próprio SAPL monta para o registro de votação."""
    return (registro.get("__str__") or ordem.get("__str__")
            or f"Matéria {ordem.get('materia')}")


_STR_SAPL = re.compile(
    r"^(?:.*?:\s*\d+\s*-\s*)?(?P<materia>.+?)\s+em\s+\d+[ªa]?\s.*?Vota[çc][ãa]o:\s*(?P<resultado>.+?)\s*$",
    re.S)


def titulo_e_resultado(desc: str) -> tuple[str, str | None]:
    """'Ordem: Ordem do Dia/Expediente: 1 - Projeto de Lei nº 38 de 2026 em 42ª
    Ordinária ... - Votação: Aprovado' -> ('Projeto de Lei nº 38 de 2026', 'Aprovado').
    O que não casar com o formato do SAPL volta inteiro, sem resultado."""
    m = _STR_SAPL.match(desc or "")
    if not m:
        return desc, None
    res = m.group("resultado").strip().rstrip(".")
    # o SAPL de algumas câmaras grava "APROVAD0" (zero no lugar do O)
    res = re.sub(r"(?i)aprovad0", "Aprovado", res)
    return m.group("materia").strip(" -"), res or None


def montar(acervo: Acervo, nome_camara: str, so_com_conferida: bool = False) -> dict[str, str]:
    """Devolve {caminho_relativo: html}. Não escreve nada."""
    r = conferir(acervo)
    fatos: list[Fato] = r["fatos"]
    parl = {i: d["registro"] for i, d in acervo.registros("parlamentares").items()}
    sessoes = {i: d["registro"] for i, d in acervo.registros("sessoes").items()}
    regs = {i: d for i, d in acervo.registros("registros_votacao").items()}
    ordens = {i: d["registro"] for i, d in acervo.registros("ordem_dia").items()}
    ementas = {i: (d["registro"].get("ementa") or "").strip()
               for i, d in acervo.registros("materias").items()}

    def nome(pid: Any) -> str:
        p = parl.get(pid) or {}
        return p.get("nome_parlamentar") or p.get("nome_completo") or f"parlamentar {pid}"

    por_sessao: dict[int, list[Fato]] = defaultdict(list)
    for f in fatos:
        if f.tipo == "votacao" and f.sessao is not None:
            por_sessao[f.sessao].append(f)

    paginas: dict[str, str] = {}
    linhas_indice = []
    for sid in sorted(por_sessao, key=lambda s: str((sessoes.get(s) or {}).get("data_inicio") or ""),
                      reverse=True):
        sess = sessoes.get(sid) or {}
        fs = por_sessao[sid]
        ok = [f for f in fs if f.estado == "conferido"]
        if so_com_conferida and not ok:
            continue
        barrados = Counter(m.split(":")[0] for f in fs if f.estado != "conferido"
                           for m in (f.motivos or ["sem motivo registrado"]))
        corpo = [f"<h1>{_e(nome_camara)} — sessão de {_e(_data_br(sess.get('data_inicio')))}</h1>"]
        emb = embed_youtube(sess.get("url_video"))
        if emb:
            corpo.append(f'<iframe src="{_e(emb)}" title="Vídeo da sessão" '
                         'loading="lazy" allowfullscreen></iframe>')
        elif sess.get("url_video"):
            corpo.append(f'<p><a href="{_e(sess.get("url_video"))}">Vídeo da sessão</a></p>')
        horarios = [(regs.get(f.detalhe.get("registro_votacao")) or {}).get("registro", {})
                    .get("data_hora") for f in fs]
        vistos_na_sessao: set[tuple] = set()
        for f in ok:
            reg = regs.get(f.detalhe.get("registro_votacao")) or {}
            ordem = ordens.get(f.detalhe.get("ordem_dia")) or {}
            desc = _descricao(reg.get("registro", {}), ordem)
            titulo, resultado = titulo_e_resultado(desc)
            # A mesma votação registrada duas vezes (painel + lançamento manual)
            # aparece uma vez só.
            chave = (titulo, resultado, f.detalhe.get("nivel"),
                     tuple(sorted((f.detalhe.get("totais") or {}).items())),
                     tuple(sorted((v["parlamentar"], v["voto"]) for v in f.detalhe.get("votos", []))))
            if chave in vistos_na_sessao:
                continue
            vistos_na_sessao.add(chave)
            corpo.append(f"<section><h2>{_e(titulo)}</h2>")
            ementa = ementas.get(f.detalhe.get("materia"))
            if ementa:
                corpo.append(f'<p class="ementa">{_e(ementa)}</p>')
            if resultado:
                corpo.append(f'<p class="resultado"><strong>{_e(resultado)}</strong></p>')
            seg = momento_no_video(sess, reg.get("registro", {}).get("data_hora"), horarios)
            if MOSTRAR_MOMENTO and emb and seg is not None:
                corpo.append(f'<p class="momento"><a href="{_e(emb)}?start={seg}">Ver o momento '
                             f"aproximado desta votação no vídeo</a> (calculado pelo horário que "
                             f"a câmara registrou no painel)</p>")
            nivel = f.detalhe.get("nivel")
            t = f.detalhe.get("totais") or {}
            if nivel == "voto_individual":
                grupos: dict[str, list[str]] = defaultdict(list)
                for v in f.detalhe.get("votos", []):
                    grupos[v["voto"]].append(nome(v["parlamentar"]))
                for chave in ("sim", "nao", "abstencao", "nao_votou"):
                    if grupos.get(chave):
                        corpo.append(f"<p><strong>{ROTULO_VOTO[chave]}</strong> "
                                     f"({len(grupos[chave])}): "
                                     + ", ".join(_e(n) for n in sorted(grupos[chave])) + "</p>")
            elif nivel == "apenas_total":
                corpo.append(f"<p>Votação secreta. Sim: {_e(t.get('sim'))}, "
                             f"Não: {_e(t.get('nao'))}, Abstenções: {_e(t.get('abstencao'))}.</p>")
            else:
                corpo.append(f"<p>Votação simbólica. Resultado: {_e(ordem.get('resultado'))}</p>")
            if reg.get("fonte"):
                corpo.append(f'<p class="fonte"><a href="{_e(reg["fonte"])}">registro na '
                             "API da câmara</a></p>")
            corpo.append("</section>")
        if barrados:
            n = sum(1 for f in fs if f.estado != "conferido")
            corpo.append(f'<aside class="barrados"><p>{n} votação(ões) desta sessão não '
                         "passaram na conferência automática e não são exibidas como fato. "
                         "Motivos: " + "; ".join(f"{_e(m)} ({c})" for m, c in barrados.most_common())
                         + "</p></aside>")
        arq = f"sessao-{sid}.html"
        paginas[arq] = "\n".join(corpo)
        linhas_indice.append(f'<li><a href="{arq}">{_e(_data_br(sess.get("data_inicio")))}</a> — '
                             f"{len(ok)} decisão(ões) conferida(s)</li>")
    paginas["index.html"] = (f"<h1>{_e(nome_camara)}</h1><ul>" + "".join(linhas_indice)
                             + "</ul>")
    return paginas
