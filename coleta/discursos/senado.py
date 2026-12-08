#!/usr/bin/env python3
"""Pronunciamentos dos senadores (dados abertos do Senado), com o texto integral publicado pelo Senado.

Uso: senado.py <dados/cadastros/senado.json> <pasta saída> [--desde 2025-02-01] [--texto] [--por-segundo 1]

Fonte: /dadosabertos/senador/{codigo}/discursos (resumo, indexação, partido e UF na data, sessão, publicação
no Diário do Senado) e, com --texto, o texto integral de cada um, lido da página pública do pronunciamento (robots.txt permite;
Crawl-delay de 10 s respeitado). Coleta incremental: texto já guardado não é pedido de novo. Senadores: os 81 em
exercício e os titulares afastados que aparecem no cadastro (para não perder quem saiu no meio do período).
A autoria é do Senado: o Legis só guarda e indexa.
"""
import argparse, datetime as dt, json, re, sys, time, html
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis import rede  # noqa: E402

LISTA = "https://legis.senado.leg.br/dadosabertos/senador/{c}/discursos?dataInicio={d0}&dataFim={d1}"
# texto integral: a página pública do pronunciamento (o arquivo binário fica em legis.senado.gov.br, que a coleta não alcança)
PAGINA = "https://www25.senado.leg.br/web/atividade/pronunciamentos/-/p/pronunciamento/{id}"


def pegar(url, js=True, tent=4):
    for t in range(tent):
        try:
            b = rede.abrir(url, aceita="application/json" if js else "*/*")
            return json.loads(b) if js else b
        except rede.Bloqueio:          # 401, 403, 429 ou robots: não repete
            raise
        except Exception:  # noqa: BLE001
            if t == tent - 1:
                raise
            time.sleep(10 * (t + 1))


def lista(x):
    return x if isinstance(x, list) else ([x] if x else [])


def texto_limpo(b):
    t = b.decode("utf-8", "replace")
    if "<" in t[:2000]:
        t = re.sub(r"(?is)<(script|style).*?</\1>", " ", t)
        t = re.sub(r"(?s)<[^>]+>", " ", t)
        t = html.unescape(t)
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\n\s*\n+", "\n\n", t)).strip()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("senado"); ap.add_argument("saida")
    ap.add_argument("--desde", default="2025-02-01"); ap.add_argument("--texto", action="store_true")
    ap.add_argument("--por-segundo", type=float, default=1.0)
    a = ap.parse_args(argv)
    S = json.load(open(a.senado, encoding="utf-8"))
    cods = {}
    for m in S["membros"]:
        cods[str(m["id"])] = m["nome"]
        t = m.get("titular") or {}
        if t.get("id"):
            cods.setdefault(str(t["id"]), t.get("nome"))
    O = Path(a.saida); C = O / "cache"; T = O / "texto"; C.mkdir(parents=True, exist_ok=True); T.mkdir(exist_ok=True)
    pausa = 1 / a.por_segundo
    hoje = dt.date.today()
    anos = range(int(a.desde[:4]), hoje.year + 1)
    out, falhas = [], []
    for c, nome in sorted(cods.items()):
        arq = C / f"{c}.json"
        if not arq.exists():
            prs = []
            try:
                for ano in anos:
                    d0 = max(a.desde, f"{ano}-01-01").replace("-", ""); d1 = min(hoje.isoformat(), f"{ano}-12-31").replace("-", "")
                    j = pegar(LISTA.format(c=c, d0=d0, d1=d1)); time.sleep(pausa)
                    P = ((j.get("DiscursosParlamentar") or {}).get("Parlamentar") or {}).get("Pronunciamentos") or {}
                    prs += lista(P.get("Pronunciamento"))
                arq.write_text(json.dumps(prs, ensure_ascii=False), encoding="utf-8")
            except Exception as e:  # noqa: BLE001
                falhas.append({"senador": c, "erro": f"{type(e).__name__}: {e}"[:200]}); continue
        for p in json.loads(arq.read_text(encoding="utf-8")):
            ses = p.get("SessaoPlenaria") or {}
            item = {"sen": c, "n": nome, "id": p.get("CodigoPronunciamento"), "d": p.get("DataPronunciamento"),
                    "tipo": (p.get("TipoUsoPalavra") or {}).get("Descricao"), "p": p.get("SiglaPartidoParlamentarNaData"),
                    "uf": p.get("UfParlamentarNaData"), "casa": p.get("SiglaCasaPronunciamento"), "resumo": p.get("TextoResumo"),
                    "indexacao": p.get("Indexacao"), "u": p.get("UrlTexto"), "ub": p.get("UrlTextoBinario"),
                    "sessao": ses.get("CodigoSessao"), "sessao_tipo": ses.get("SiglaTipoSessao"), "sessao_n": ses.get("NumeroSessao")}
            if a.texto and item["id"]:
                ta = T / f"{item['id']}.txt"
                if not ta.exists():
                    try:
                        pg = pegar(PAGINA.format(id=item["id"]), js=False).decode("utf-8", "replace")
                        m = re.search(r'(?is)<div[^>]*class="[^"]*texto-integral[^"]*"[^>]*>(.*?)</div>\s*</div>', pg)
                        if m:
                            ta.write_text(texto_limpo(m.group(1).encode()), encoding="utf-8")
                        time.sleep(10)   # Crawl-delay do www25.senado.leg.br
                    except Exception as e:  # noqa: BLE001
                        falhas.append({"pronunciamento": item["id"], "erro": f"{type(e).__name__}: {e}"[:200]})
                if ta.exists():
                    item["texto"] = ta.read_text(encoding="utf-8")
            out.append(item)
    with open(O / "discursos-senado.jsonl", "w", encoding="utf-8") as f:
        for x in sorted(out, key=lambda x: (x["d"] or "", x["id"] or "")):
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    (O / "coletados.json").write_text(json.dumps(sorted(c for c in cods if (C / f"{c}.json").exists())), encoding="utf-8")
    (O / "falhas.json").write_text(json.dumps(falhas, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(cods), "senadores;", len(out), "pronunciamentos;", sum(1 for x in out if x.get("texto")), "com texto;", len(falhas), "falhas")


if __name__ == "__main__":
    main()
