"""Junta as votações de todos os meses baixados (bulk_status.json), lidas do cache de rede.py."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rede import get_json
def load_all():
    st = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bulk_status.json")))
    out = []
    for k, v in st.items():
        s, d = get_json(v["url"])  # served from cache
        out.extend(d or [])
    return out, st
