"""Dile özel Whisper modelleri ve faster-whisper'a hazır biçimde bulunmayan modellerin indirilmesi.

LANGUAGE_MODELS, belirli bir dildeki videolarda ana modelin yerine kullanılan modellerdir (ayarlarda
"Dile özel modeller"). MODELS, Hugging Face'ten dosya dosya, sabit sürüm ve sha256 doğrulamasıyla
indirilen yerel modellerin kaydıdır (şu an boş; faster-whisper'ın kendi indirdiği modeller burada olmaz).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import config

log = logging.getLogger(__name__)



@dataclass(frozen=True)
class Remote:
    repo: str
    revision: str
    filename: str
    sha256: str


@dataclass(frozen=True)
class LocalModel:
    name: str
    folder: str  # <modeller>/whisper altında
    size: str
    files: tuple[Remote, ...]
    alignment_heads: tuple[tuple[int, int], ...] = ()
    chunk_length: int = 30  # toplu çözümlemede en uzun parça
    license: str = ""
    prompts: bool = True  # ipucu (hotwords/istem) verilebilir mi


MODELS: dict[str, LocalModel] = {}


@dataclass(frozen=True)
class LanguageModel:
    """Belirli bir dildeki videolarda ana modelin yerine kullanılabilecek, o dile özel ince ayarlı model."""

    language: str  # Whisper dil kodu
    model: str
    title: str
    subtitle: str
    size: str
    tooltip: str
    needs_gpu: bool = True  # işlemcide çok yavaşsa


# Ayarlarda ve kurulum sihirbazında birer anahtar olarak listelenir. Yeni bir dil eklemek için buraya bir
# satır yeterlidir (model faster-whisper'a hazır değilse MODELS'e de eklenir); ölçmeden eklemeyin.
LANGUAGE_MODELS: tuple[LanguageModel, ...] = (
    LanguageModel(
        "tr", config.TURKISH_WHISPER, "Türkçe videolarda Bitig", "Türkçede ~%23 daha az kelime hatası · ~3,1 GB",
        "~3,1 GB",
        "Türkçe için ince ayarlı large-v3 (Bitig, Apache-2.0). Türkçe ölçüm setinde kelime hatası\n"
        "%5,3 → %4,1. Video Türkçeyse kendiliğinden kullanılır; başka dillerde ana model çalışır.\n"
        "Dil 'Otomatik algıla' ise önce dil bulunur. İlk Türkçe videoda indirilir."),
)


def language_model(language: str) -> LanguageModel | None:
    return next((m for m in LANGUAGE_MODELS if m.language == language), None)


_READY = ".hazir"  # doğrulanmış dosyaların özetini tutar; her açılışta GB'lık dosyalar yeniden özetlenmesin


def is_local(name: str) -> bool:
    return name in MODELS


def allows_prompt(name: str) -> bool:
    model = MODELS.get(name)
    return model is None or model.prompts


def chunk_length(name: str, requested: int) -> int:
    """Modelin kaldırabildiği en uzun parça (ör. kısa repliklerle eğitilmiş modellerde 8 sn)."""
    model = MODELS.get(name)
    return min(requested, model.chunk_length) if model else requested


def model_dir(name: str, models_dir: Path) -> Path:
    return models_dir / "whisper" / MODELS[name].folder


def _stamp(model: LocalModel) -> str:
    heads = ",".join(f"{a}:{b}" for a, b in model.alignment_heads)
    return "|".join(f"{f.filename}={f.sha256}" for f in model.files) + f"|heads={heads}"


def is_ready(name: str, models_dir: Path) -> bool:
    folder = model_dir(name, models_dir)
    marker = folder / _READY
    try:
        return marker.read_text(encoding="utf-8") == _stamp(MODELS[name]) and all(
            (folder / f.filename).is_file() for f in MODELS[name].files)
    except OSError:
        return False


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def _fetch(remote: Remote, target: Path) -> None:
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from huggingface_hub import hf_hub_download

    tmp = target.parent / ".indiriliyor"
    tmp.mkdir(parents=True, exist_ok=True)
    path = Path(hf_hub_download(remote.repo, remote.filename, revision=remote.revision, local_dir=str(tmp)))
    digest = _sha256(path)
    if digest != remote.sha256:
        path.unlink(missing_ok=True)
        raise RuntimeError(f"{remote.filename} doğrulanamadı (sha256 {digest[:12]}…, beklenen {remote.sha256[:12]}…)")
    os.replace(path, target)


def ensure(name: str, models_dir: Path, progress: Callable[[str], None] | None = None) -> Path:
    """Modeli indirir, doğrular ve düzeltir; faster-whisper'a verilecek klasörü döndürür."""
    model = MODELS[name]
    folder = model_dir(name, models_dir)
    if is_ready(name, models_dir):
        return folder
    folder.mkdir(parents=True, exist_ok=True)
    for remote in model.files:
        target = folder / remote.filename
        if remote.filename == "config.json":
            target = folder / "config.kaynak.json"
        if target.is_file() and _sha256(target) == remote.sha256:
            continue
        if progress:
            progress(f"{name} indiriliyor: {remote.filename}" + (f" ({model.size})" if remote.filename == "model.bin" else ""))
        log.info("%s indiriliyor: %s@%s", remote.filename, remote.repo, remote.revision[:8])
        _fetch(remote, target)
    shutil.rmtree(folder / ".indiriliyor", ignore_errors=True)
    data = json.loads((folder / "config.kaynak.json").read_text(encoding="utf-8"))
    if model.alignment_heads:
        data["alignment_heads"] = [list(h) for h in model.alignment_heads]
    (folder / "config.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    (folder / _READY).write_text(_stamp(model), encoding="utf-8")
    return folder


def resolve(name: str, models_dir: Path, progress: Callable[[str], None] | None = None) -> str:
    """faster-whisper'a verilecek ad ya da klasör (yerel modeller gerekirse indirilir)."""
    return str(ensure(name, models_dir, progress)) if is_local(name) else name


def model_for_language(settings: config.Settings, language: str | None) -> str:
    """Dile özel model seçildiyse o, yoksa ana model."""
    if language:
        chosen = (settings.language_models or {}).get(language)
        if chosen:
            return chosen
    return settings.whisper_model
