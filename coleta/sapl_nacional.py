#!/usr/bin/env python3
"""Descobre, sincroniza e confere o registro legislativo de todas as câmaras municipais com SAPL do Brasil.

    descobrir    dos 5.571 municípios (dados/censo/universo.json), quais têm SAPL em sapl.<slug>.<uf>.leg.br. DNS
                 primeiro (barato); para quem resolve, robots.txt e uma chamada de API com esquema conferido.
                 Retomável: só sonda quem ainda não foi sondado.
    sincronizar  copia o registro (legis/sapl_ingestao.py) das câmaras achadas, recente primeiro, com orçamento por
                 câmara e por noite.
    conferir     roda a conferência bruta (legis/conferencia_sapl.py) em cada acervo e escreve o resumo nacional.

Rede: intervalo mínimo de 60 s entre pedidos ao mesmo host (`ClienteSapl`), robots.txt obedecido antes de qualquer
pedido, User-Agent que identifica o projeto. Como os SAPL podem estar hospedados nos mesmos servidores do Interlegis,
a concorrência também é limitada por IP: trinta câmaras num IP só não recebem trinta conexões juntas.

O limite por IP é 12 (era 4 até 22/10/2026). A primeira sincronização mostrou 897 de 913 SAPL em dois IPs do
Interlegis. Com 4 por IP, uma noite de 35 min alcançava cerca de 4 câmaras, e as primeiras 800 levariam meses. Com
12 câmaras a 1 pedido por minuto cada, o servidor recebe 12 pedidos por minuto (0,2 por segundo), e cada host
continua recebendo no máximo 1 pedido por minuto, como o robots.txt de cada um pede. Subir além disso depende de
combinar com o Interlegis.

DNS que não resolve diz que o SAPL não está em sapl.<slug>.<uf>.leg.br, não que a câmara não tem SAPL: ele pode
estar noutro endereço. Os 59 SAPL do censo seguem todos o padrão, o que valida a precisão da regra, não o recall.

Saídas versionadas (pequenas): dados/sapl-nacional/descoberta.jsonl e dados/sapl-nacional/resumo.json. O acervo
bruto (grande) fica fora do git. Nada é publicado.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import socket
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from legis.sapl import ClienteSapl, ErroSapl, ProibidoPorRobots  # noqa: E402

DIR = RAIZ / "dados" / "sapl-nacional"
DESCOBERTA = DIR / "descoberta.jsonl"
ACERVO = DIR / "acervo"
RESUMO = DIR / "resumo.json"
VITALIDADE = DIR / "vitalidade.jsonl"


def _agora():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def host_de(m: dict) -> str:
    return f"sapl.{m['slug']}.{m['uf'].lower()}.leg.br"


def ler_descoberta() -> dict[str, dict]:
    out: dict[str, dict] = {}
    if DESCOBERTA.exists():
        for l in DESCOBERTA.read_text(encoding="utf-8").splitlines():
            if l.strip():
                d = json.loads(l)
                out[d["ibge"]] = d          # a última linha vence
    return out


_trava_arquivo = threading.Lock()


def _anexar_descoberta(d: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    with _trava_arquivo, DESCOBERTA.open("a", encoding="utf-8") as f:
        f.write(json.dumps(d, ensure_ascii=False) + "\n")


def _resolver(host: str) -> list[str]:
    try:
        return sorted({a[4][0] for a in socket.getaddrinfo(host, 443)})
    except OSError:
        return []


def sondar(m: dict, cliente_de=ClienteSapl) -> dict:
    host = host_de(m)
    base = {"ibge": m["ibge"], "municipio": m["municipio"], "uf": m["uf"],
            "populacao": m.get("populacao"), "host": host, "quando": _agora()}
    ips = _resolver(host)
    if not ips:
        return {**base, "dns": False, "ips": [], "presente": None,
                "motivo": "nao_achado_no_padrao"}
    try:
        cli = cliente_de(f"https://{host}")
        d = cli.get("api/parlamentares/parlamentar/", page_size=1)
    except ProibidoPorRobots as e:
        return {**base, "dns": True, "ips": ips, "presente": None,
                "motivo": "robots_proibe", "detalhe": str(e)[:160]}
    except ErroSapl as e:
        return {**base, "dns": True, "ips": ips, "presente": None,
                "motivo": "nao_consegui_olhar", "detalhe": str(e)[:160]}
    ok = isinstance(d, dict) and "results" in d and "pagination" in d
    return {**base, "dns": True, "ips": ips, "presente": ok,
            "motivo": "api_schema_ok" if ok else "schema_invalido",
            "parlamentares_no_sapl": (d.get("pagination") or {}).get("total_entries")
            if ok else None}


def descobrir(limite: int, trabalhadores: int, minutos: float) -> dict:
    universo = json.loads((RAIZ / "dados" / "censo" / "universo.json").read_text())
    feitos = ler_descoberta()
    # Re-sonda o que deu erro de rede (não o que não está no padrão).
    pendentes = [m for m in universo
                 if m["ibge"] not in feitos
                 or feitos[m["ibge"]].get("motivo") == "nao_consegui_olhar"]
    pendentes.sort(key=lambda m: -(m.get("populacao") or 0))  # impacto primeiro
    pendentes = pendentes[:limite]
    prazo = time.monotonic() + minutos * 60
    cont: Counter = Counter()
    with ThreadPoolExecutor(trabalhadores) as ex:
        futuros = {}
        for m in pendentes:
            futuros[ex.submit(sondar, m)] = m
        for f in as_completed(futuros):
            r = f.result()
            _anexar_descoberta(r)
            cont[r["motivo"]] += 1
            if time.monotonic() > prazo:
                for g in futuros:
                    g.cancel()
                cont["interrompido_por_prazo"] += 1
                break
    total = ler_descoberta()
    return {"sondados_nesta_volta": sum(v for k, v in cont.items()
                                        if k != "interrompido_por_prazo"),
            "por_motivo": dict(cont), "universo": len(universo),
            "ja_sondados": len(total),
            "com_sapl": sum(1 for d in total.values() if d.get("presente") is True)}


# --- vitalidade: o SAPL está em uso, ou só instalado? ----------------------
#
# "807 câmaras com vereadores cadastrados" (conferência de 22/10/2026) mede
# cadastro, não registro legislativo: Pitanga tem SAPL com vereadores e nenhuma
# votação; Erechim parou em 2021. A medida que importa é "registrou votação nos
# últimos 90 dias", e ela custa uma requisição por câmara (a votação de maior
# id), não a sincronização inteira.
#
# `data_hora` no SAPL é auto_now: hora da última gravação do registro, não do
# voto. Para vitalidade isso basta (alguém gravou votação ali recentemente);
# para "quando votaram", não.
JANELA_VIVO_DIAS = 90
REMEDIR_APOS_DIAS = 7


def ler_vitalidade() -> dict[str, dict]:
    out: dict[str, dict] = {}
    if VITALIDADE.exists():
        for l in VITALIDADE.read_text(encoding="utf-8").splitlines():
            if l.strip():
                d = json.loads(l)
                out[d["ibge"]] = d
    return out


def medir_vitalidade(d: dict, cliente_de=ClienteSapl,
                     hoje: dt.date | None = None) -> dict:
    hoje = hoje or dt.datetime.now(dt.timezone.utc).date()
    base = {"ibge": d["ibge"], "municipio": d.get("municipio"), "uf": d.get("uf"),
            "populacao": d.get("populacao"), "quando": _agora()}
    try:
        cli = cliente_de(f"https://{d['host']}")
        r = cli.get("api/sessao/registrovotacao/", o="-id", page_size=1)
    except ProibidoPorRobots:
        return {**base, "medido": False, "motivo": "robots_proibe"}
    except ErroSapl as e:
        return {**base, "medido": False, "motivo": "erro", "detalhe": str(e)[:160]}
    if not isinstance(r, dict) or "results" not in r:
        return {**base, "medido": False, "motivo": "formato_inesperado"}
    pag = r.get("pagination") or {}
    total = pag.get("total_entries", r.get("count"))
    res = r.get("results") or []
    ultima = str((res[0] if res else {}).get("data_hora") or "")[:10] or None
    try:
        dias = (hoje - dt.date.fromisoformat(ultima)).days if ultima else None
    except ValueError:
        dias = None
    return {**base, "medido": True, "votacoes": total, "ultima_gravacao": ultima,
            "dias_desde": dias,
            "vivo_90d": dias is not None and 0 <= dias <= JANELA_VIVO_DIAS}


def vitalidade(minutos: float, trabalhadores: int, por_ip: int,
               cliente_de=ClienteSapl, hoje: dt.date | None = None) -> dict:
    hoje = hoje or dt.datetime.now(dt.timezone.utc).date()
    feitos = ler_vitalidade()

    def recente(i: str) -> bool:
        q = (feitos.get(i) or {}).get("quando")
        if not q or not (feitos.get(i) or {}).get("medido"):
            return False
        return (hoje - dt.date.fromisoformat(q[:10])).days < REMEDIR_APOS_DIAS
    alvos = [d for d in ler_descoberta().values()
             if d.get("presente") is True and (d.get("parlamentares_no_sapl") or 0) > 0
             and not recente(d["ibge"])]
    alvos.sort(key=lambda d: -(d.get("populacao") or 0))
    travas: dict[str, threading.Semaphore] = defaultdict(lambda: threading.Semaphore(por_ip))
    prazo = time.monotonic() + minutos * 60
    medidos = 0

    def um(d):
        if time.monotonic() > prazo:
            return None
        with travas[(d.get("ips") or ["?"])[0]]:
            if time.monotonic() > prazo:
                return None
            return medir_vitalidade(d, cliente_de, hoje)

    with ThreadPoolExecutor(trabalhadores) as ex:
        for r in ex.map(um, alvos):
            if r is not None:
                DIR.mkdir(parents=True, exist_ok=True)
                with _trava_arquivo, VITALIDADE.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
                medidos += 1
    tudo = [v for v in ler_vitalidade().values() if v.get("medido")]
    return {"medidos_nesta_volta": medidos, "pendentes": len(alvos) - medidos,
            "medidos_total": len(tudo),
            "vivos_90d": sum(1 for v in tudo if v.get("vivo_90d")),
            "com_alguma_votacao": sum(1 for v in tudo if (v.get("votacoes") or 0) > 0),
            "sem_nenhuma_votacao": sum(1 for v in tudo if (v.get("votacoes") or 0) == 0)}


def sincronizar(camaras: int, orcamento: int, trabalhadores: int, por_ip: int,
                minutos: float, cliente_de=ClienteSapl) -> dict:
    from legis.sapl_ingestao import Acervo, sincronizar_camara
    achadas = [d for d in ler_descoberta().values() if d.get("presente") is True]

    vita = ler_vitalidade()

    def prioridade(d):
        # primeiro a câmara já começada, depois a que votou nos últimos 90 dias:
        # sincronizar SAPL abandonado gasta a noite em dado que ninguém vai ler (24/10/2026);
        # 3º população.
        est = ACERVO / d["ibge"] / "estado.json"
        comecada = est.exists()
        viva = bool((vita.get(d["ibge"]) or {}).get("vivo_90d"))
        return (not comecada, not viva, -(d.get("populacao") or 0))
    alvos = sorted(achadas, key=prioridade)[:camaras]
    travas_ip: dict[str, threading.Semaphore] = defaultdict(lambda: threading.Semaphore(por_ip))
    prazo = time.monotonic() + minutos * 60
    rel: dict[str, dict] = {}

    def um(d):
        if time.monotonic() > prazo:
            return d["ibge"], {"pulado": "prazo da noite"}
        ip = (d.get("ips") or ["?"])[0]
        with travas_ip[ip]:
            if time.monotonic() > prazo:
                return d["ibge"], {"pulado": "prazo da noite"}
            cli = cliente_de(f"https://{d['host']}")
            # O prazo vale dentro da câmara também: a primeira sincronização
            # (22/10/2026) passou mais de 11 min do prazo porque uma câmara iniciada no último
            # minuto ainda tinha 40 requisições a 1/min pela frente.
            intervalo = float(getattr(cli, "intervalo_s", 60) or 60)
            cabe = int((prazo - time.monotonic()) // intervalo)
            if cabe < 1:
                return d["ibge"], {"pulado": "prazo da noite"}
            try:
                return d["ibge"], sincronizar_camara(cli, Acervo(ACERVO / d["ibge"]),
                                                     min(orcamento, cabe))
            except ErroSapl as e:
                return d["ibge"], {"erro": str(e)[:200]}

    with ThreadPoolExecutor(trabalhadores) as ex:
        for ibge, r in ex.map(um, alvos):
            rel[ibge] = r
    return {"camaras": len(alvos),
            "requisicoes": sum(r.get("requisicoes", 0) for r in rel.values()),
            "com_erro": sum(1 for r in rel.values() if "erro" in r or r.get("erros")),
            "puladas_por_prazo": sum(1 for r in rel.values() if "pulado" in r),
            # Com só a contagem, os 3 erros da primeira sincronização não
            # puderam ser investigados: vai junto uma amostra.
            "erros_amostra": [{"ibge": i, "erro": (r.get("erro") or r.get("erros"))}
                              for i, r in rel.items()
                              if r.get("erro") or r.get("erros")][:10]}


def _hospedagem(url: str) -> str:
    """Para onde aponta o link de mídia de uma sessão."""
    import urllib.parse
    if not url:
        return "sem_link"
    h = urllib.parse.urlparse(url if "//" in url else "//" + url).netloc.lower()
    h = h[4:] if h.startswith("www.") else h
    if h.endswith(("youtube.com", "youtu.be")):
        return "youtube"
    if h.endswith(("facebook.com", "fb.watch", "fb.com")):
        return "facebook"
    if h.endswith(("instagram.com",)):
        return "instagram"
    if h.endswith(".leg.br") or h.endswith(".gov.br"):
        return "proprio_dominio_publico"   # servidor da própria câmara
    return "outro"


def midia_das_sessoes(acervo) -> dict:
    """Conta, por sessão, onde o vídeo e o áudio estão hospedados.

    É a medida de quanto do "o que foi DITO" é alcançável de forma legítima:
    mídia no servidor da própria câmara é registro público que o órgão serve;
    no YouTube ou Facebook, baixar viola os termos da plataforma.
    """
    c_video: Counter = Counter()
    c_audio: Counter = Counter()
    for d in acervo.registros("sessoes").values():
        r = d["registro"]
        c_video[_hospedagem(r.get("url_video") or "")] += 1
        c_audio[_hospedagem(r.get("url_audio") or "")] += 1
    return {"video": dict(c_video), "audio": dict(c_audio)}


def conferir_tudo() -> dict:
    from legis.conferencia_sapl import conferir
    from legis.sapl_ingestao import Acervo
    if not ACERVO.exists():
        return {"camaras": 0}
    geral: dict[str, Counter] = defaultdict(Counter)
    motivos: Counter = Counter()
    midia_video: Counter = Counter()
    midia_audio: Counter = Counter()
    camaras_com_midia_propria = 0
    por_camara = {}
    for d in sorted(ACERVO.iterdir()):
        if not (d / "estado.json").exists():
            continue
        r = conferir(Acervo(d))
        m = midia_das_sessoes(Acervo(d))
        midia_video.update(m["video"])
        midia_audio.update(m["audio"])
        if m["video"].get("proprio_dominio_publico") or m["audio"].get("proprio_dominio_publico"):
            camaras_com_midia_propria += 1
        saida = d / "conferencia.json"
        saida.write_text(json.dumps({"quando": _agora(), "resumo": r["resumo"],
                                     "motivos": r["motivos"],
                                     "fatos": [asdict(f) for f in r["fatos"]]},
                                    ensure_ascii=False, default=str), encoding="utf-8")
        por_camara[d.name] = r["resumo"]
        for tipo, c in r["resumo"].items():
            geral[tipo].update(c)
        motivos.update(r["motivos"])
    return {"camaras": len(por_camara),
            "fatos": {k: dict(v) for k, v in geral.items()},
            "motivos_mais_comuns": dict(motivos.most_common(10)),
            "midia_por_sessao": {"video": dict(midia_video), "audio": dict(midia_audio)},
            "camaras_com_midia_no_proprio_servidor": camaras_com_midia_propria,
            "por_camara": por_camara}


def gerar_paginas() -> dict:
    """HTML estático por câmara, SÓ com fato conferido. Não publica."""
    from legis.pagina_sapl import montar
    from legis.sapl_ingestao import Acervo
    destino = DIR / "paginas"
    nomes = {d["ibge"]: f'{d.get("municipio", d["ibge"])} ({d.get("uf", "")})'
             for d in ler_descoberta().values()}
    n_cam = n_pag = 0
    if not ACERVO.exists():
        return {"camaras": 0, "paginas": 0}
    for d in sorted(ACERVO.iterdir()):
        if not (d / "estado.json").exists():
            continue
        pags = montar(Acervo(d), f"Câmara Municipal de {nomes.get(d.name, d.name)}")
        alvo = destino / d.name
        alvo.mkdir(parents=True, exist_ok=True)
        for arq, html in pags.items():
            (alvo / arq).write_text(html, encoding="utf-8")
        n_cam += 1
        n_pag += len(pags)
    try:
        onde = str(destino.relative_to(RAIZ))
    except ValueError:
        onde = str(destino)
    return {"camaras": n_cam, "paginas": n_pag, "destino": onde, "publicado": False}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a1 = sub.add_parser("descobrir")
    a1.add_argument("--limite", type=int, default=6000)
    a1.add_argument("--trabalhadores", type=int, default=32)
    a1.add_argument("--minutos", type=float, default=40)
    a2 = sub.add_parser("sincronizar")
    a2.add_argument("--camaras", type=int, default=64)
    a2.add_argument("--orcamento", type=int, default=40)
    a2.add_argument("--trabalhadores", type=int, default=32)
    a2.add_argument("--por-ip", type=int, default=12)
    a2.add_argument("--minutos", type=float, default=60)
    a3 = sub.add_parser("vitalidade")
    a3.add_argument("--trabalhadores", type=int, default=32)
    a3.add_argument("--por-ip", type=int, default=12)
    a3.add_argument("--minutos", type=float, default=20)
    sub.add_parser("conferir")
    sub.add_parser("paginas")
    a4 = sub.add_parser("site")
    a4.add_argument("--artefato", action="store_true",
                    help="prévia para artefato: sem esqueleto na capa, vídeo como link")
    a4.add_argument("--max-congresso", type=int,
                    help="quantas votações do Congresso ganham página (prévia)")
    a5 = sub.add_parser("portal", help="o site novo (todas as Casas) em dados/sapl-nacional/paginas/portal")
    a5.add_argument("--artefato", action="store_true")
    a5.add_argument("--max-por-casa", type=int)
    a5.add_argument("--max-municipios", type=int)
    a5.add_argument("--destino")
    a = ap.parse_args(argv)

    t0 = time.monotonic()
    if a.cmd == "descobrir":
        r = descobrir(a.limite, a.trabalhadores, a.minutos)
    elif a.cmd == "sincronizar":
        r = sincronizar(a.camaras, a.orcamento, a.trabalhadores, a.por_ip, a.minutos)
    elif a.cmd == "vitalidade":
        r = vitalidade(a.minutos, a.trabalhadores, a.por_ip)
    elif a.cmd == "paginas":
        r = gerar_paginas()
    elif a.cmd == "site":
        from legis.sitio_nacional import construir
        destino = DIR / "paginas" / "site"
        r = {**construir(destino, ACERVO, ler_descoberta(), ler_vitalidade(), artefato=a.artefato,
                         congresso_dir=RAIZ / "dados" / "congresso" / "camara",
                         max_paginas_congresso=a.max_congresso,
                         senado_dir=RAIZ / "dados" / "congresso" / "senado"),
             "destino": str(destino.relative_to(RAIZ)) if destino.is_relative_to(RAIZ) else str(destino)}
    elif a.cmd == "portal":
        def _ler_json(arq):
            return json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else None
        from legis.portal.construir import construir as construir_portal
        destino = Path(a.destino) if a.destino else DIR / "paginas" / "portal"
        r = {**construir_portal(destino, RAIZ / "dados" / "congresso" / "camara",
                                RAIZ / "dados" / "congresso" / "senado", ACERVO, ler_descoberta(),
                                ler_vitalidade(), artefato=a.artefato, max_por_casa=a.max_por_casa,
                                max_municipios=a.max_municipios,
                                assembleias_dir=RAIZ / "dados" / "assembleias",
                                camara_hist_dir=RAIZ / "dados" / "congresso" / "camara-historico",
                                benchmark=_ler_json(RAIZ / "dados" / "senado" / "benchmark.json"),
                                correcoes=_ler_json(RAIZ / "dados" / "portal" / "correcoes.json")),
             "destino": str(destino)}
    else:
        r = conferir_tudo()
    r = {"quando": _agora(), "modo": a.cmd, "segundos": round(time.monotonic() - t0), **r}
    DIR.mkdir(parents=True, exist_ok=True)
    resumo = json.loads(RESUMO.read_text()) if RESUMO.exists() else {}
    resumo[a.cmd] = {k: v for k, v in r.items() if k != "por_camara"}
    if a.cmd == "conferir":
        resumo["conferir_por_camara"] = r.get("por_camara", {})
    RESUMO.write_text(json.dumps(resumo, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in r.items() if k != "por_camara"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
