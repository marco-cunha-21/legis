#!/usr/bin/env python3
"""Censo do que cada câmara com SAPL publica por sessão: ata (PDF), pauta, link de vídeo e de áudio.

Uso: censo.py <vereadores.json> <saida.json> [host ...]   (pasta de cache: ATAS_DIR)

Responde, com número, de onde pode vir "o que foi dito" nas câmaras: quantas sessões desde DESDE têm ata
publicada no próprio SAPL (texto oficial), quantas têm vídeo e onde o vídeo está (YouTube, Facebook, servidor
da própria câmara). Não baixa ata nem vídeo; só lê a lista de sessões.
"""
import argparse
import collections, json, os, re, sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("VOTOS_MUNICIPAIS_DIR", os.environ.get("ATAS_DIR", os.path.join(RAIZ, "dados", "atas-municipais")))
sys.path.insert(0, os.path.join(RAIZ, "coleta", "votos_municipais"))
import sapl_votos  # noqa: E402

DESDE = os.environ.get("DESDE", "2025-01-01")
WORKERS = int(os.environ.get("WORKERS", "60"))


def onde_video(u):
    if not u:
        return None
    h = (urlparse(u if "//" in u else "https://" + u).hostname or "").lower()
    if re.search(r"youtu\.?be", h):
        return "youtube"
    if "facebook" in h or "fb.watch" in h:
        return "facebook"
    if "instagram" in h:
        return "instagram"
    if h.endswith(".leg.br") or h.endswith(".gov.br"):
        return "proprio"
    return "outro:" + h


def coletar(cam):
    H = sapl_votos.Host(cam["host"]); r = {"ibge": str(cam["ibge"]), "host": cam["host"]}
    try:
        ses, p = [], 1
        while p < 40:
            st, b, _ = H.get_json(f"/api/sessao/sessaoplenaria/?data_inicio__gte={DESDE}&page_size=100&page={p}")
            if st != 200 or not isinstance(b, dict):
                break
            ses += b.get("results") or []
            if not (b.get("pagination") or {}).get("next_page"):
                break
            p += 1
        ses = [s for s in ses if (s.get("data_inicio") or "") >= DESDE]
        r["sessoes"] = len(ses)
        r["com_ata"] = sum(1 for s in ses if s.get("upload_ata"))
        r["com_pauta"] = sum(1 for s in ses if s.get("upload_pauta"))
        r["com_audio"] = sum(1 for s in ses if s.get("url_audio"))
        r["video"] = dict(collections.Counter(onde_video(s.get("url_video")) for s in ses if s.get("url_video")))
        r["exemplo_ata"] = next((s["upload_ata"] for s in sorted(ses, key=lambda s: s.get("data_inicio") or "", reverse=True) if s.get("upload_ata")), None)
        r["status"] = "ok"
    except sapl_votos.HostBlocked as e:
        r["status"] = "inacessivel"; r["motivo"] = e.reason
    except Exception as e:  # noqa: BLE001
        r["status"] = "erro"; r["motivo"] = f"{type(e).__name__}: {e}"[:200]
    return r


def main(argv):
    V = json.load(open(argv[0], encoding="utf-8")); sel = set(argv[2:])
    cams = [c for c in V["camaras"] if c.get("host") and (not sel or c["host"] in sel)]
    res = []
    with ThreadPoolExecutor(WORKERS) as pool:
        for f in as_completed([pool.submit(coletar, c) for c in cams]):
            res.append(f.result())
            if len(res) % 100 == 0:
                print(len(res), flush=True)
    ok = [r for r in res if r["status"] == "ok"]
    tot = lambda k: sum(r.get(k, 0) for r in ok)
    vid = collections.Counter()
    for r in ok:
        vid.update(r["video"])
    resumo = {"desde": DESDE, "camaras": len(res), "por_status": dict(collections.Counter(r["status"] for r in res)),
              "sessoes": tot("sessoes"), "com_ata": tot("com_ata"), "com_pauta": tot("com_pauta"), "com_audio": tot("com_audio"),
              "video": dict(vid.most_common(15)), "camaras_com_ata": sum(1 for r in ok if r["com_ata"]),
              "camaras_com_video_proprio": sum(1 for r in ok if r["video"].get("proprio"))}
    json.dump({"resumo": resumo, "camaras": sorted(res, key=lambda r: r["ibge"])}, open(argv[1], "w", encoding="utf-8"), ensure_ascii=False)
    print(json.dumps(resumo, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("vereadores", help="vereadores.json da coleta de vereadores")
    ap.add_argument("saida", help="arquivo JSON do censo")
    ap.add_argument("hosts", nargs="*", help="só estes hosts (padrão: todos)")
    a = ap.parse_args()
    main([a.vereadores, a.saida, *a.hosts])
