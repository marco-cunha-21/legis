#!/usr/bin/env python3
"""Reconta o censo de atas, vídeo e áudio direto das respostas do SAPL guardadas no cache, sem pedido novo.

Uso: recontar.py <pasta cache do censo> [--desde 2025-01-01] [--ate 2026-11-11]

Sessão = registro SessaoPlenaria com data_inicio na janela; deduplicação por (endereço, id). Ata e pauta = arquivo
no próprio SAPL. Vídeo e áudio = link, classificado pelo endereço (não baixa nem confere o link).
"""
import argparse, collections, glob, json, os, re
from urllib.parse import urlparse


def host(u):
    try:
        return (urlparse(u if "//" in u else "https://" + u).hostname or "").lower()
    except ValueError:
        return "?"


def tipo_audio(u):
    hh, p = host(u), u.lower()
    if any(x in hh for x in ("youtu", "facebook", "fb.watch", "instagram", "spotify")):
        return "plataforma"
    if any(x in hh for x in ("drive.google", "jumpshare", "od.lk")):
        return "nuvem_terceiros"
    if "/media/sapl/public/sessaoplenaria/" in p and "/anexo/" in p:
        return "anexo_sapl"
    if re.search(r"\.(mp3|aac|m4a|ogg|wav|opus)(\?|$)|\?e=\.mp3", p):
        return "arquivo_site_camara"
    return "pagina_site_camara"


def tipo_video(u):
    hh = host(u)
    if "youtu" in hh:
        return "youtube"
    if "facebook" in hh or "fb.watch" in hh:
        return "facebook"
    if hh.endswith((".leg.br", ".gov.br")):
        return "proprio"
    return "outro"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cache"); ap.add_argument("--desde", default="2025-01-01"); ap.add_argument("--ate", default="2026-11-11")
    a = ap.parse_args(argv)
    ses = {}
    for h in os.listdir(a.cache):
        for f in glob.glob(os.path.join(a.cache, h, "*.json")):
            try:
                r = json.load(open(f, encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if "sessaoplenaria" not in r.get("url", "") or r.get("status") != 200:
                continue
            b = r.get("body")
            for s in (b.get("results") if isinstance(b, dict) else b if isinstance(b, list) else []) or []:
                if isinstance(s, dict) and "id" in s:
                    ses[(h, s["id"])] = s
    dentro = [(h, s) for (h, _), s in ses.items() if a.desde <= (s.get("data_inicio") or "") <= a.ate]
    cont = lambda pred: (sum(1 for h, s in dentro if pred(s)), len({h for h, s in dentro if pred(s)}))
    v = collections.Counter(); vc = collections.defaultdict(set); au = collections.Counter(); ac = collections.defaultdict(set)
    for h, s in dentro:
        if s.get("url_video"):
            k = tipo_video(s["url_video"].strip()); v[k] += 1; vc[k].add(h)
        if s.get("url_audio"):
            k = tipo_audio(s["url_audio"].strip()); au[k] += 1; ac[k].add(h)
    out = {"janela": [a.desde, a.ate], "registros_unicos": len(ses), "sessoes": len(dentro), "camaras_com_sessao": len({h for h, _ in dentro}),
           "futuras_fora": sum(1 for s in ses.values() if (s.get("data_inicio") or "") > a.ate),
           "anteriores_fora": sum(1 for s in ses.values() if (s.get("data_inicio") or "") < a.desde),
           "com_ata": cont(lambda s: s.get("upload_ata")), "com_pauta": cont(lambda s: s.get("upload_pauta")),
           "com_video": cont(lambda s: s.get("url_video")), "com_audio": cont(lambda s: s.get("url_audio")),
           "video": {k: [n, len(vc[k])] for k, n in v.most_common()}, "audio": {k: [n, len(ac[k])] for k, n in au.most_common()}}
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
