"""Cliente dos dados abertos do Senado para a coleta de votações, com cache em disco e ritmo fixo.

- no máximo 1 pedido por segundo no processo inteiro; 1 a cada 10,5 s em www25.senado.leg.br (Crawl-delay 10);
- erro 5xx ou de rede: nova tentativa com espera dobrada; 403 ou 429 levantam Blocked e a coleta para;
- toda resposta fica no cache, pela URL, e só é pedida de novo quando quem chama passa max_age (segundos) e a cópia
  é mais velha que isso (max_age=0: sempre de novo). baixar_votacoes.py usa isso para reler os meses recentes, porque
  o Senado completa o registro da votação depois da sessão (um código de ausência pode ser corrigido depois);
- TLS verificado, com o conjunto de certificados do sistema.
"""
import hashlib, json, os, sys, time, urllib.request, urllib.error

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(BASE, "cache")
LOG = os.path.join(BASE, "fetch_log.jsonl")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from legis import rede as _rede  # noqa: E402

UA = _rede.agente()
_last = [0.0]


class Blocked(Exception):
    pass


def _path(url):
    h = hashlib.sha256(url.encode()).hexdigest()[:32]
    return os.path.join(CACHE, h[:2], h + ".body"), os.path.join(CACHE, h[:2], h + ".meta.json")


def get(url, accept="application/json", max_tries=6, max_age=None):
    body_p, meta_p = _path(url)
    if os.path.exists(meta_p):
        meta = json.load(open(meta_p))
        if max_age is None or time.time() - meta.get("fetched", 0) <= max_age:
            return meta["status"], open(body_p, "rb").read()
    os.makedirs(os.path.dirname(body_p), exist_ok=True)
    delay = 2.0
    for attempt in range(max_tries):
        gap = 10.5 if "www25.senado.leg.br" in url else 1.05  # www25 robots.txt Crawl-delay: 10
        wait = gap - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        _rede.conferir(url)
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
        status, body, err = None, b"", None
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                status, body = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, body = e.code, e.read()
        except Exception as e:  # network
            err = repr(e)
        with open(LOG, "a") as f:
            f.write(json.dumps({"t": time.time(), "url": url, "status": status, "err": err, "n": len(body)}) + "\n")
        if status in (401, 403, 429):
            raise Blocked(f"HTTP {status} em {url}: coleta parada, sem nova tentativa")
        if status is not None and status < 500:
            # grava ao lado e troca: uma releitura interrompida não deixa o cache pela metade
            open(body_p + ".tmp", "wb").write(body)
            os.replace(body_p + ".tmp", body_p)
            json.dump({"url": url, "status": status, "fetched": time.time()}, open(meta_p + ".tmp", "w"))
            os.replace(meta_p + ".tmp", meta_p)
            return status, body
        time.sleep(delay)
        delay *= 2
    return status or -1, body


def get_json(url, max_age=None):
    s, b = get(url, max_age=max_age)
    if s != 200:
        return s, None
    try:
        return s, json.loads(b)
    except Exception:
        return s, None


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Busca uma URL pelo cache e pelo ritmo deste cliente e imprime o corpo.")
    ap.add_argument("url")
    ap.add_argument("accept", nargs="?", default="application/json")
    a = ap.parse_args()
    s, b = get(a.url, accept=a.accept)
    print(s, len(b), file=sys.stderr)
    sys.stdout.write(b.decode("utf-8", "replace"))
