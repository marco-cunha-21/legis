"""Testes do gerador de legis-asr-senado, com dado inventado."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import time
from pathlib import Path

import pytest

from tests._deps import exige

# Pula sem pyarrow; no CI, EXIGIR_DEPENDENCIAS inclui pyarrow e a falta vira falha.
pytestmark = exige("pyarrow")
try:
    import pyarrow.parquet as pq
except ImportError:
    pq = None

RAIZ = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("gerar_asr_senado", RAIZ / "scripts" / "datasets" / "gerar_asr_senado.py")
G = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(G)

TEXTO = "texto inventado da nota taquigráfica do trecho de exemplo"


def _pasta(tmp_path: Path, sha=True) -> Path:
    p = tmp_path / "senado"
    (p / "referencia").mkdir(parents=True)
    (p / "sessoes").mkdir()
    (p / "referencia" / "q1.json").write_text(json.dumps({
        "codigo": "1", "sequencia": "3", "inicio": "2026-01-01T10:00:00-03:00", "fim": "2026-01-01T10:04:00-03:00",
        "texto": TEXTO, "sessao_codigo": "77", "sessao_descricao": "Sessão de exemplo", "palavras": "9",
        "link_audio": "https://audio.exemplo.invalid/q1", "fonte": "https://notas.exemplo.invalid/77"}), encoding="utf-8")
    orig = {"url_baixada": "https://audio.exemplo.invalid/q1.mp3", "filesize": 123}
    if sha:
        orig["sha256"] = "cd" * 32
    (p / "sessoes" / "q1.json").write_text(json.dumps({"original": orig}), encoding="utf-8")
    (p / "benchmark.json").write_text(json.dumps({"medido_em": "2026-01-02", "modelo": "exemplo", "quartos": [
        {"quarto": "q1", "semprompt": {"palavras_referencia": 9, "substituicoes": 1, "remocoes": 0, "insercoes": 0,
                                       "nomes_na_referencia": 0, "nomes_acertados": 0, "wer": 0.1111}}]}), encoding="utf-8")
    return p


def test_sem_texto_por_padrao_e_com_sha256_do_texto(tmp_path):
    dest = tmp_path / "out"
    assert G.main([str(_pasta(tmp_path)), str(dest)]) == 0
    t = pq.read_table(dest / "data/quartos.parquet")
    assert "referencia_texto" not in t.column_names
    linha = t.to_pylist()[0]
    assert linha["referencia_sha256"] == hashlib.sha256(TEXTO.encode()).hexdigest()
    assert linha["audio_sha256"] == "cd" * 32 and linha["audio_url"].startswith("https://")
    assert TEXTO.encode() not in b"".join(f.read_bytes() for f in dest.rglob("*") if f.is_file())
    assert not (dest / "data/resultados.parquet").exists()
    assert G.main([str(tmp_path / "senado"), str(tmp_path / "out3"), "--com-resultados"]) == 0
    assert pq.read_table(tmp_path / "out3/data/resultados.parquet").num_rows == 1


def test_texto_so_com_aprovacao(tmp_path):
    with pytest.raises(SystemExit):
        G.main([str(_pasta(tmp_path)), str(tmp_path / "out"), "--com-texto"])
    assert G.main([str(tmp_path / "senado"), str(tmp_path / "out2"), "--com-texto", "--aprovacao", "ensaio"]) == 0
    assert pq.read_table(tmp_path / "out2/data/quartos.parquet").column("referencia_texto").to_pylist() == [TEXTO]


def test_controle_positivo_audio_sem_sha256_recusa(tmp_path):
    assert G.main([str(_pasta(tmp_path, sha=False)), str(tmp_path / "out")]) == 1


def test_saida_e_byte_a_byte_reproduzivel(tmp_path):
    """Duas gerações da mesma entrada dão os mesmos bytes (nada de data do relógio no manifesto que o SHA256SUMS cobre)."""
    pasta = _pasta(tmp_path)
    assert G.main([str(pasta), str(tmp_path / "a")]) == 0
    time.sleep(1.1)                                  # um relógio de segundo inteiro daria outro valor
    assert G.main([str(pasta), str(tmp_path / "b")]) == 0
    arqs = sorted(p.relative_to(tmp_path / "a") for p in (tmp_path / "a").rglob("*") if p.is_file())
    assert arqs
    for rel in arqs:
        assert (tmp_path / "a" / rel).read_bytes() == (tmp_path / "b" / rel).read_bytes(), rel
