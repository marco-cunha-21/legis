"""Separa o que é fonte do que é derivado no armazenamento de áudio.

O original é o stream que a fonte serviu, byte a byte, sem reencode, com sha256
registrado. O wav 16 kHz mono é derivado, fica em `tmp/` e pode ser apagado:
`garantir_wav()` o regenera.

O motivo é arquivo, não espaço: vídeo de câmara municipal some (canal
reorganizado, vídeo tornado privado, sessão removida), e este arquivo pode
virar a única cópia pública de algumas sessões. Um derivado reencodado não
serve de cópia de arquivo.

    dados/<cidade>/
      originais/<video_id>.<ext>   fonte, imutável, com sha256 registrado
      tmp/<video_id>.wav           derivado, descartável
      sessoes/<video_id>.json      metadados, status e info.json do yt-dlp
      referencia/                  transcrição humana
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RAIZ_DADOS = Path("dados")

# O que o Whisper quer. Mudar isto invalida comparação de WER entre rodadas.
WAV_TAXA = 16000
WAV_CANAIS = 1
WAV_CODEC = "pcm_s16le"

# Acompanhantes que o yt-dlp deixa junto do áudio. Nunca são o original.
SUFIXOS_ACOMPANHANTES = (
    ".info.json", ".json", ".part", ".ytdl", ".description",
    ".jpg", ".png", ".webp", ".vtt", ".srt", ".parcial",
)


class ErroArmazenamento(Exception):
    pass


def agora_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_arquivo(caminho: Path, bloco: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        while pedaco := f.read(bloco):
            h.update(pedaco)
    return h.hexdigest()


def _exigir(programa: str) -> str:
    caminho = shutil.which(programa)
    if not caminho:
        raise ErroArmazenamento(
            f"{programa} não encontrado no PATH (brew install {programa})"
        )
    return caminho


def _rodar(cmd: list[str]) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise ErroArmazenamento(
            f"comando falhou: {' '.join(cmd[:4])}...\n{r.stderr[-2000:]}"
        )
    return r.stdout


class Armazem:
    """Disposição em disco de uma cidade. Nada aqui conhece cidade específica."""

    def __init__(self, cidade: str, raiz: Path | str = RAIZ_DADOS):
        self.cidade = cidade
        self.raiz = Path(raiz) / cidade

    # -- diretórios ---------------------------------------------------------

    @property
    def dir_originais(self) -> Path:
        return self.raiz / "originais"

    @property
    def dir_tmp(self) -> Path:
        return self.raiz / "tmp"

    @property
    def dir_sessoes(self) -> Path:
        return self.raiz / "sessoes"

    @property
    def dir_referencia(self) -> Path:
        return self.raiz / "referencia"

    @property
    def dir_transcricoes(self) -> Path:
        return self.raiz / "transcricoes"

    def preparar(self) -> None:
        for d in (self.dir_originais, self.dir_tmp, self.dir_sessoes,
                  self.dir_referencia, self.dir_transcricoes):
            d.mkdir(parents=True, exist_ok=True)

    # -- sessões ------------------------------------------------------------

    def caminho_sessao(self, sessao_id: str) -> Path:
        return self.dir_sessoes / f"{sessao_id}.json"

    def carregar_sessao(self, sessao_id: str) -> dict[str, Any]:
        p = self.caminho_sessao(sessao_id)
        if not p.exists():
            raise ErroArmazenamento(f"sessão desconhecida: {sessao_id}")
        return json.loads(p.read_text(encoding="utf-8"))

    def salvar_sessao(self, sessao: dict[str, Any]) -> Path:
        self.preparar()
        p = self.caminho_sessao(sessao["video_id"])
        # escrita atômica: um Ctrl-C no meio não deixa json truncado, que é
        # como um pipeline idempotente vira um pipeline que reprocessa tudo.
        tmp = p.with_suffix(".json.parcial")
        tmp.write_text(json.dumps(sessao, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(p)
        return p

    def existe_sessao(self, sessao_id: str) -> bool:
        return self.caminho_sessao(sessao_id).exists()

    def listar_sessoes(self) -> list[str]:
        if not self.dir_sessoes.exists():
            return []
        return sorted(p.stem for p in self.dir_sessoes.glob("*.json"))

    # -- original -----------------------------------------------------------

    def caminho_original(self, sessao_id: str) -> Path | None:
        """O arquivo de áudio como veio do YouTube, seja qual for a extensão.

        O yt-dlp deixa acompanhantes no mesmo diretório (`.info.json`,
        `.part`, `.ytdl`). Casar com eles faz o sha256 do "original" ser o
        hash de um json de metadado: erro silencioso e venenoso, porque o
        arquivo existe, a verificação passa, e só a transcrição descobre.
        """
        if not self.dir_originais.exists():
            return None
        achados = [
            p for p in sorted(self.dir_originais.glob(f"{sessao_id}.*"))
            if p.is_file() and not any(
                p.name.endswith(s) for s in SUFIXOS_ACOMPANHANTES
            )
        ]
        return achados[0] if achados else None

    def verificar_integridade(self, sessao_id: str) -> bool:
        """Recomputa o sha256 e compara com o registrado no download.

        Falso aqui significa uma de três coisas, todas graves: bit podre no
        disco, download interrompido, ou arquivo trocado. Nenhuma delas deve
        ser descoberta no meio de uma transcrição.
        """
        sessao = self.carregar_sessao(sessao_id)
        registrado = (sessao.get("original") or {}).get("sha256")
        if not registrado:
            raise ErroArmazenamento(
                f"{sessao_id}: sem sha256 registrado — nada a verificar"
            )
        caminho = self.caminho_original(sessao_id)
        if caminho is None or not caminho.exists():
            return False
        return sha256_arquivo(caminho) == registrado

    # -- derivado -----------------------------------------------------------

    def caminho_wav_temp(self, sessao_id: str) -> Path:
        return self.dir_tmp / f"{sessao_id}.wav"

    def garantir_wav(self, sessao_id: str, forcar: bool = False) -> Path:
        """Devolve o wav 16 kHz mono, convertendo do original se preciso.

        Determinístico: mesmo original, mesmo wav. É isso que permite apagar
        `tmp/` sem pensar duas vezes.
        """
        destino = self.caminho_wav_temp(sessao_id)
        if destino.exists() and not forcar:
            return destino
        origem = self.caminho_original(sessao_id)
        if origem is None:
            raise ErroArmazenamento(
                f"{sessao_id}: original ausente; rode a ingestão antes"
            )
        self.preparar()
        parcial = destino.with_suffix(".wav.parcial")
        _rodar([
            _exigir("ffmpeg"), "-nostdin", "-y", "-i", str(origem),
            "-vn", "-ac", str(WAV_CANAIS), "-ar", str(WAV_TAXA),
            "-c:a", WAV_CODEC, "-f", "wav",
            # sem metadado de data no cabeçalho: senão o wav muda a cada
            # conversão e deixa de ser comparável entre rodadas.
            "-map_metadata", "-1", "-fflags", "+bitexact",
            str(parcial),
        ])
        parcial.replace(destino)
        return destino

    def extrair_trecho_wav(
        self, sessao_id: str, inicio_s: float, duracao_s: float
    ) -> Path:
        """Recorte wav de um trecho. Usado pra medir sem transcrever 3 horas."""
        origem = self.caminho_original(sessao_id)
        if origem is None:
            raise ErroArmazenamento(f"{sessao_id}: original ausente")
        self.preparar()
        destino = self.dir_tmp / f"{sessao_id}_{int(inicio_s)}_{int(duracao_s)}.wav"
        if destino.exists():
            return destino
        parcial = destino.with_suffix(".wav.parcial")
        _rodar([
            _exigir("ffmpeg"), "-nostdin", "-y",
            "-ss", str(inicio_s), "-t", str(duracao_s), "-i", str(origem),
            "-vn", "-ac", str(WAV_CANAIS), "-ar", str(WAV_TAXA),
            "-c:a", WAV_CODEC, "-f", "wav",
            "-map_metadata", "-1", "-fflags", "+bitexact",
            str(parcial),
        ])
        parcial.replace(destino)
        return destino

    def limpar_tmp(self) -> int:
        """Apaga derivados. Seguro por construção: tudo aqui é regenerável."""
        if not self.dir_tmp.exists():
            return 0
        n = 0
        for p in self.dir_tmp.iterdir():
            if p.is_file():
                p.unlink()
                n += 1
        return n

    def duracao_audio(self, caminho: Path) -> float:
        saida = _rodar([
            _exigir("ffprobe"), "-v", "error", "-show_entries",
            "format=duration", "-of", "default=noprint_wrappers=1:nokey=1",
            str(caminho),
        ])
        return float(saida.strip())
