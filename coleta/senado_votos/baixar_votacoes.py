"""Votações do Plenário do Senado mês a mês, de 2019-02 até END (argumento, padrão hoje), com cache em disco.

Os meses que tocam os últimos RELER_DIAS dias (padrão 35: o mês corrente e o anterior; variável SENADO_RELER_DIAS) são
baixados de novo a cada execução, mesmo com cópia no cache: o Senado completa o registro de uma votação depois da
sessão (um registro gravado à noite com senador "NCom" pode ser corrigido depois para outro código). Os meses mais antigos vêm do cache.
"""
import argparse, calendar, datetime, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rede import get_json, BASE

RELER_DIAS = int(os.environ.get("SENADO_RELER_DIAS", "35"))

B = "https://legis.senado.leg.br/dadosabertos/votacao"


def main():
    START = datetime.date(2019, 2, 1)
    _ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    _ap.add_argument("fim", nargs="?", help="último dia, AAAA-MM-DD (padrão: hoje)")
    _fim = _ap.parse_args().fim
    END = datetime.date.fromisoformat(_fim) if _fim else datetime.date.today()
    status = {}
    reler_desde = END - datetime.timedelta(days=RELER_DIAS)
    y, m = START.year, START.month
    while (y, m) <= (END.year, END.month):
        a = datetime.date(y, m, 1)
        b = datetime.date(y, m, calendar.monthrange(y, m)[1])
        b = min(b, END)
        url = f"{B}?dataInicio={a}&dataFim={b}"
        reler = b >= reler_desde
        s, d = get_json(url, max_age=0 if reler else None)
        status[f"{y}-{m:02d}"] = {"url": url, "status": s, "n": (len(d) if isinstance(d, list) else None), "relido": reler}
        print(y, m, s, status[f"{y}-{m:02d}"]["n"], flush=True)
        m += 1
        if m == 13:
            y, m = y + 1, 1
    json.dump(status, open(os.path.join(BASE, "bulk_status.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
