#!/usr/bin/env python3
"""Coleta as PECs da Câmara dos Deputados: ficha, autores, tramitação completa e PECs relacionadas (apensadas).

Uso: coletar.py <saida> [--anos 2019-2026] [--por-segundo 2]

Fonte: dadosabertos.camara.leg.br/api/v2 (proposicoes?siglaTipo=PEC&ano=, /proposicoes/{id}, /autores,
/tramitacoes, /relacionadas). Também entram as PECs mais antigas que aparecem como principal de alguma PEC
coletada (a 6x1, por exemplo, anda apensada a uma PEC de 2019), para que o caminho de quem está apensada
possa ser seguido até a principal.

Saída: <saida>/cache/<id>.json com {ficha, autores, tramitacoes, relacionadas} e <saida>/pecs.jsonl.
"""
import argparse, json, re, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from legis.rede import Bloqueio, abrir  # noqa: E402

API = "https://dadosabertos.camara.leg.br/api/v2"


class Cliente:
    def __init__(self, por_segundo):
        self.pausa = 1 / por_segundo

    def get(self, path):
        url = path if path.startswith("http") else API + path
        for t in range(4):
            try:
                j = json.loads(abrir(url))
                time.sleep(self.pausa)
                return j
            except Bloqueio:          # 401, 403, 429 ou robots: não repete
                raise
            except Exception:  # noqa: BLE001
                if t == 3:
                    raise
                time.sleep(10 * (t + 1))

    def todas(self, path):
        out, url = [], API + path
        while url:
            j = self.get(url)
            out += j.get("dados") or []
            url = next((l["href"] for l in j.get("links") or [] if l.get("rel") == "next"), None)
        return out


def coletar_uma(cli, pid, C, max_dias):
    arq = C / f"{pid}.json"
    if arq.exists() and time.time() - arq.stat().st_mtime < max_dias * 86400:
        return json.loads(arq.read_text(encoding="utf-8"))
    d = {"ficha": cli.get(f"/proposicoes/{pid}")["dados"],
         "autores": cli.get(f"/proposicoes/{pid}/autores")["dados"],
         "tramitacoes": cli.get(f"/proposicoes/{pid}/tramitacoes")["dados"],
         "relacionadas": cli.get(f"/proposicoes/{pid}/relacionadas")["dados"]}
    arq.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return d


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("saida"); ap.add_argument("--anos", default="2019-2026"); ap.add_argument("--por-segundo", type=float, default=2)
    ap.add_argument("--max-dias-cache", type=float, default=6)
    a = ap.parse_args(argv)
    O = Path(a.saida); C = O / "cache"; C.mkdir(parents=True, exist_ok=True)
    cli = Cliente(a.por_segundo)
    a0, a1 = map(int, a.anos.split("-"))
    ids = []
    for ano in range(a0, a1 + 1):
        ids += [p["id"] for p in cli.todas(f"/proposicoes?siglaTipo=PEC&ano={ano}&itens=100&ordem=ASC&ordenarPor=id")]
    print(len(ids), "PECs listadas", flush=True)
    feitos, fila, falhas, vistos_num = set(), list(ids), [], set()
    while fila:
        pid = fila.pop(0)
        if pid in feitos:
            continue
        feitos.add(pid)
        try:
            d = coletar_uma(cli, pid, C, a.max_dias_cache)
        except Exception as e:  # noqa: BLE001
            falhas.append({"id": pid, "erro": f"{type(e).__name__}: {e}"[:200]}); continue
        # segue a principal de quem está apensada (PEC de qualquer ano): "Apense-se à(ao) PEC-221/2019"
        for t in d["tramitacoes"]:
            for num, ano in re.findall(r"Apense-se\s+[àa]\s*\(ao\)\s*PEC[- ](\d+)/(\d{4})", t.get("despacho") or ""):
                if (num, ano) in vistos_num:
                    continue
                vistos_num.add((num, ano))
                try:
                    for p in cli.get(f"/proposicoes?siglaTipo=PEC&numero={num}&ano={ano}")["dados"]:
                        if p["id"] not in feitos and p["id"] not in fila:
                            fila.append(p["id"])
                except Exception as e:  # noqa: BLE001
                    falhas.append({"principal": f"PEC {num}/{ano}", "erro": str(e)[:200]})
        if len(feitos) % 100 == 0:
            print(len(feitos), "coletadas", flush=True)
    with open(O / "pecs.jsonl", "w", encoding="utf-8") as f:
        for pid in sorted(feitos):
            arq = C / f"{pid}.json"
            if arq.exists():
                f.write(json.dumps({"id": pid, **json.loads(arq.read_text(encoding="utf-8"))}, ensure_ascii=False) + "\n")
    (O / "falhas.json").write_text(json.dumps(falhas, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(feitos), "PECs;", len(falhas), "falhas")


if __name__ == "__main__":
    main()
