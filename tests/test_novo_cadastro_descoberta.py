"""localizar() usa a descoberta nacional do SAPL quando o censo não cobre."""
import json

import pytest

from legis.novo_cadastro import ErroGeracao, localizar


def _descoberta(tmp_path, regs):
    p = tmp_path / "descoberta.jsonl"
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in regs), encoding="utf-8")
    return p


def test_acha_pela_descoberta_sem_rede(tmp_path):
    p = _descoberta(tmp_path, [
        {"ibge": "4322400", "municipio": "Uruguaiana", "uf": "RS",
         "host": "sapl.uruguaiana.rs.leg.br", "presente": True},
    ])
    r = localizar("Uruguaiana", "RS", None, raiz_censo=tmp_path / "nada",
                  raiz_descoberta=p)
    assert r["ibge"] == "4322400" and r["uf"] == "RS"
    assert r["sapl"] == "sapl.uruguaiana.rs.leg.br"
    assert r["dominio"] == "uruguaiana.rs.leg.br"
    assert r["origem"] == "descoberta-sapl"


def test_sem_sapl_nao_inventa_host(tmp_path):
    p = _descoberta(tmp_path, [
        {"ibge": "3550308", "municipio": "São Paulo", "uf": "SP",
         "host": "sapl.saopaulo.sp.leg.br", "presente": None},
    ])
    r = localizar("Sao Paulo", "SP", None, raiz_censo=tmp_path / "nada",
                  raiz_descoberta=p)
    assert r["sapl"] is None


def test_mesmo_nome_em_duas_ufs_sem_uf_nao_escolhe(tmp_path):
    # controle positivo do veto: com UF acha, sem UF recusa
    regs = [{"ibge": "1", "municipio": "Bonito", "uf": "MS", "host": "sapl.bonito.ms.leg.br", "presente": True},
            {"ibge": "2", "municipio": "Bonito", "uf": "PE", "host": "sapl.bonito.pe.leg.br", "presente": True}]
    p = _descoberta(tmp_path, regs)
    assert localizar("Bonito", "PE", None, raiz_censo=tmp_path / "x", raiz_descoberta=p)["ibge"] == "2"
    with pytest.raises(ErroGeracao):
        localizar("Bonito", None, None, raiz_censo=tmp_path / "x", raiz_descoberta=p)
