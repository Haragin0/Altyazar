"""Uygulama ayarları, klasör yolları ve gizli anahtar yönetimi."""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import APP_DISPLAY_NAME, APP_NAME

log = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_RUNNING_FROM_SOURCE = (PROJECT_ROOT / "pyproject.toml").is_file()


def _app_root() -> Path:
    """Yardımcı betiklerin (scripts/) ve paketle gelen ffmpeg'in bulunduğu kök klasör.

    Kaynaktan çalışırken proje klasörüdür. Kurulum paketinde Python, <kök>\\python\\ altına gömülüdür.
    """
    if _RUNNING_FROM_SOURCE:
        return PROJECT_ROOT
    return Path(sys.prefix).resolve().parent


APP_ROOT = _app_root()


def is_installed() -> bool:
    """Kurulum paketinden mi (gömülü Python) çalışıyoruz?"""
    return not _RUNNING_FROM_SOURCE and (APP_ROOT / "scripts").is_dir()


def script_path(name: str) -> Path:
    return APP_ROOT / "scripts" / name


def script_command(name: str) -> str:
    """Bir hazırlık betiğini elle çalıştırmak için kullanıcıya gösterilecek komut."""
    if _RUNNING_FROM_SOURCE:
        return f".venv\\Scripts\\python scripts\\{name}"
    python = Path(sys.prefix) / "python.exe"
    return f'"{python}" "{script_path(name)}"'

OUTPUT_KINDS = ("srt", "vtt", "ass", "soft", "hard")
ENGINES = ("nllb", "deepl", "llm")
DEVICES = ("auto", "cuda", "cpu")
# Türkçe için ince ayarlı Whisper large-v3 (Bitig, Apache-2.0, ~3,1 GB); ayrıntı transcribe.TURKISH_MODEL'de.
TURKISH_WHISPER = "turkish-sa-asr/bitig-large-v1.0-ct2"
DEEPL_MODELS = ("prefer_quality_optimized", "latency_optimized")


def _base_dir(env_var: str, fallback: Path, sub: str) -> Path:
    override = os.environ.get("OTOALTYAZI_HOME")  # testler ve taşınabilir kullanım için
    if override:
        path = Path(override) / sub
    else:
        base = os.environ.get(env_var)
        path = (Path(base) if base else fallback) / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_dir() -> Path:
    """Ayar dosyasının klasörü (%APPDATA%\\OtoVideoAltyazi)."""
    return _base_dir("APPDATA", Path.home() / "AppData" / "Roaming", "config")


def local_dir() -> Path:
    """Yerel veri klasörü (%LOCALAPPDATA%\\OtoVideoAltyazi): loglar ve önbellekler."""
    return _base_dir("LOCALAPPDATA", Path.home() / "AppData" / "Local", "local")


def cache_dir() -> Path:
    path = local_dir() / "cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def log_dir() -> Path:
    path = local_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_models_dir() -> Path:
    return PROJECT_ROOT / "models" if _RUNNING_FROM_SOURCE else local_dir() / "models"


def default_output_dir() -> Path:
    """Kullanıcı çıktıları için kaynak videodan bağımsız, yazılabilir varsayılan klasör."""
    return Path.home() / "Documents" / APP_DISPLAY_NAME


def default_download_dir() -> Path:
    if _RUNNING_FROM_SOURCE:
        return PROJECT_ROOT / "indirilenler"
    return Path.home() / "Videos" / APP_NAME


@dataclass
class Settings:
    # Transkripsiyon
    # Ölçüm setinde large-v3 + toplu çözümleme, turbo + sıralı ile aynı hızda ve Türkçede %22 daha az hatalı.
    whisper_model: str = "large-v3"
    # Dile özel konuşma tanıma modeli (ör. {"tr": TURKISH_WHISPER}); video o
    # dildeyse ana modelin yerine kullanılır (whisper_models.LANGUAGE_MODELS).
    language_models: dict[str, str] = field(default_factory=dict)
    whisper_batched: bool = True  # toplu çözümleme (yalnızca GPU'da, turbo hariç): birkaç kat daha hızlı
    whisper_batch_size: int = 8
    whisper_chunk_length: int = 30  # toplu çözümlemede bir parçanın en uzun süresi (sn)
    diarize: bool = False  # transkriptten sonra konuşmacıları ayır (işlemcide, ~36 MB model)
    num_speakers: int = 0  # 0: konuşmacı sayısını kendiliğinden bul
    speaker_style: str = "dash"  # altyazıda konuşmacı değişimi: none | dash | name
    repair_gaps: bool = True  # toplu çözümlemenin atladığı konuşmayı yeniden çöz
    repair_loud: bool = True  # VAD'ın konuşma saymadığı yüksek sesli bölgeleri (bağırma) yeniden çöz
    snap_to_speech: bool = True  # kelime zamanlarını VAD'nin bulduğu konuşma bölgelerine çek
    level_quiet_speech: bool = True  # kısık konuşma bölgelerini çözümlemeden önce yükselt
    phrase_breaks: bool = True  # boşluksuz dillerde yalnızca ifade sınırından böl (BudouX)
    device: str = "auto"  # auto | cuda | cpu
    # Satır düzeyindeki işler (alternatif çeviri, aralığı yeniden çözme) için model kalıcı işçide
    # bellekte tutulur; boşta 10 dk kalınca ya da ağır bir iş başlayınca bırakılır.
    warm_worker: bool = True
    autosave_minutes: int = 2  # kaydedilmemiş değişikliklerin kurtarma kopyası aralığı (0: kapalı)
    autosave_project: bool = False  # kurtarma kopyası yerine projenin kendisini kaydet
    # Altyazı giriş ve çıkışlarını sahne geçişlerine hizala (transkriptle aynı anda aranır).
    snap_to_shots: bool = True
    classify_suspects: bool = True  # olası atlanmış konuşmaları ses sınıflandırıcıyla puanla
    source_lang: str = "auto"
    hotwords: str = ""
    use_media_info: bool = True  # linkten inen videonun başlık/etiketleri terim ipucu ve çeviri bağlamı olur
    # Linkten indirirken videonun kendi dilindeki insan yapımı altyazıyı da al ve transkript yerine kullan.
    use_existing_subs: bool = True
    # Çeviri
    target_langs: list[str] = field(default_factory=lambda: ["tr"])
    engine: str = "nllb"  # nllb | deepl | llm
    nllb_model: str = "nllb-200-distilled-1.3B"
    llm_model: str = "Hy-MT3-7B-Q4_K_M.gguf"  # models\llm\ içindeki GGUF dosyası (yerel dil modeli)
    deepl_formality: str = "default"  # default | more | less
    deepl_model: str = "prefer_quality_optimized"  # prefer_quality_optimized | latency_optimized
    deepl_instructions: str = ""  # yeni nesil DeepL modeline ek talimatlar (satır başına bir tane)
    # Çıktılar
    outputs: list[str] = field(default_factory=lambda: ["srt"])
    include_source_subs: bool = True
    bilingual: bool = False  # hedef dil altyazılarını orijinalle birlikte (çift dilli) yaz
    hard_langs: list[str] = field(default_factory=list)  # boşsa ilk hedef dil
    soft_container: str = "auto"  # auto | mkv
    output_dir: str = field(default_factory=lambda: str(default_output_dir()))
    # Yakma stili
    burn_font_scale: float = 1.0
    burn_position: str = "bottom"  # bottom | raised | top
    burn_color: str = "white"  # white | yellow
    burn_box: bool = False
    burn_highlight: bool = False  # yakılmış altyazıda konuşulan kelimeyi vurgula
    template: str = ""  # en son uygulanan şablonun anahtarı (profiles.py); kuralları aynı olanları ayırt eder
    # Altyazı bölme kuralları
    max_line_chars: int = 42
    max_lines: int = 2
    max_cue_duration: float = 6.0
    min_cue_duration: float = 1.0
    max_cps: float = 20.0
    # İndirme
    home_auto_run: bool = False  # eski sürümlerden kalan; ana ekranda artık Başlat düğmesi var (okunmaz)
    theme: str = "dark"  # dark (Stüdyo koyu) | light | system
    download_dir: str = ""
    download_quality: str = "1080"  # best | 1080 | 720 | 480
    # Yollar
    models_dir: str = ""
    ffmpeg_path: str = ""

    def resolved_models_dir(self) -> Path:
        return Path(self.models_dir) if self.models_dir else default_models_dir()

    def resolved_output_dir(self) -> Path:
        return Path(self.output_dir).expanduser() if self.output_dir else default_output_dir()

    def resolved_download_dir(self) -> Path:
        return Path(self.download_dir) if self.download_dir else default_download_dir()

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Settings:
        defaults = cls()
        kwargs = {}
        if "whisper_batched" not in data and data.get("whisper_model") == "large-v3-turbo":
            # 0.1 sürümünün varsayılanıydı; ölçümle seçilen yeni varsayılana bir kez geçilir.
            data = dict(data, whisper_model=defaults.whisper_model)
            log.info("Whisper modeli eski varsayılandan %s modeline geçirildi.", defaults.whisper_model)
        for f in fields(cls):
            if f.name not in data:
                continue
            value = data[f.name]
            default = getattr(defaults, f.name)
            if isinstance(default, bool):
                ok = isinstance(value, bool)
            elif isinstance(default, float):
                ok = isinstance(value, (int, float)) and not isinstance(value, bool)
                value = float(value) if ok else value
            elif isinstance(default, int):
                ok = isinstance(value, int) and not isinstance(value, bool)
            elif isinstance(default, list):
                ok = isinstance(value, list) and all(isinstance(v, str) for v in value)
            elif isinstance(default, dict):
                ok = isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str)
                                                     for k, v in value.items())
            else:
                ok = isinstance(value, str)
            if ok:
                if f.name == "output_dir" and not value.strip():
                    value = str(default_output_dir())
                kwargs[f.name] = value
            else:
                log.warning("Ayar yok sayıldı (geçersiz tür): %s=%r", f.name, value)
        return cls(**kwargs)


def settings_path() -> Path:
    return config_dir() / "settings.json"


def llm_ready(settings: Settings) -> bool:
    """Yerel dil modeli (llama-server + seçili GGUF) hazır mı?"""
    from .translate.llm import model_ready

    try:
        return model_ready(settings.resolved_models_dir(), settings.llm_model)
    except OSError:
        return False


def prefer_llm(settings: Settings, data: dict | None) -> Settings:
    """Yerel dil modeli hazırsa varsayılan motor odur; hazır değilse NLLB kalır.

    Ayar dosyası yoksa ya da motor bu sürümden önce kaydedildiyse ('llm_model' alanı yok) ve NLLB ise
    bir kez yerel dil modeline geçilir. Kullanıcının sonradan seçtiği motor korunur.
    """
    untouched = data is None or "engine" not in data or ("llm_model" not in data and data.get("engine") == "nllb")
    if untouched and settings.engine == "nllb" and llm_ready(settings):
        settings.engine = "llm"
        if data is not None:
            log.info("Yerel dil modeli hazır; çeviri motoru NLLB'den yerel dil modeline geçirildi.")
    return settings


def migrate_language_models(settings: Settings) -> Settings:
    """Eski sürümlerde Bitig ana model olarak seçilirdi (her dilde çalışırdı); artık yalnızca Türkçe
    videolarda devreye giren dile özel modeldir, ana model genel large-v3'e döner. Sunulmayan dillerin
    dile özel modelleri ayarlardan çıkarılır."""
    if settings.whisper_model == TURKISH_WHISPER:
        settings.whisper_model = "large-v3"
        settings.language_models = {**(settings.language_models or {}), "tr": TURKISH_WHISPER}
    # Artık sunulmayan dile özel modeller (ör. eski Japonca ve Çince seçenekleri) bırakılır.
    from .whisper_models import LANGUAGE_MODELS

    offered = {m.language for m in LANGUAGE_MODELS}
    settings.language_models = {k: v for k, v in (settings.language_models or {}).items() if k in offered}
    return settings


def load_settings(path: Path | None = None) -> Settings:
    path = path or settings_path()
    if not path.is_file():
        return prefer_llm(Settings(), None)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("ayar dosyası bir nesne değil")
        return prefer_llm(migrate_language_models(Settings.from_dict(data)), data)
    except (OSError, ValueError) as exc:
        log.warning("Ayarlar okunamadı (%s); varsayılanlar kullanılıyor.", exc)
        return Settings()


def save_settings(settings: Settings, path: Path | None = None) -> None:
    path = path or settings_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


# --- Gizli anahtar (DeepL) ---------------------------------------------------

_KEYRING_SERVICE = APP_NAME
_KEYRING_DEEPL = "deepl"


def get_deepl_key() -> str | None:
    """Önce DEEPL_AUTH_KEY ortam değişkenine, sonra Windows Kimlik Bilgisi Yöneticisi'ne bakar."""
    env = os.environ.get("DEEPL_AUTH_KEY", "").strip()
    if env:
        return env
    try:
        import keyring

        value = keyring.get_password(_KEYRING_SERVICE, _KEYRING_DEEPL)
        return value.strip() if value else None
    except Exception as exc:  # keyring arka ucu yoksa
        log.warning("Kimlik bilgisi deposu okunamadı: %s", exc)
        return None


def set_deepl_key(key: str | None) -> None:
    import keyring

    if key and key.strip():
        keyring.set_password(_KEYRING_SERVICE, _KEYRING_DEEPL, key.strip())
    else:
        try:
            keyring.delete_password(_KEYRING_SERVICE, _KEYRING_DEEPL)
        except keyring.errors.PasswordDeleteError:
            pass
