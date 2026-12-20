"""Hazır iş profilleri: altyazı kuralları, çıktılar ve yakma stili tek seçimle ayarlanır.

Profil yalnızca biçimle ilgili ayarları değiştirir; dil, model ve çeviri motoru seçimine dokunmaz.
Kullanıcının kendi şablonları ayar klasöründeki ``sablonlar.json`` dosyasında durur.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import config

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Profile:
    key: str
    name: str
    description: str
    values: dict = field(default_factory=dict)
    short: str = ""  # ana ekrandaki kart için tek satırlık özet
    shape: str = "yatay"  # önizlemedeki video biçimi (SHAPES)
    custom: bool = False  # kullanıcının kendi şablonu

    @property
    def title(self) -> str:
        """Karttaki kısa ad: hazır şablonlarda parantez içi atılır."""
        return self.name if self.custom else self.name.split(" (")[0]


PROFILES: list[Profile] = [
    Profile(
        "youtube", "YouTube / yatay video",
        "Satır başına 42 karakter, en çok 2 satır, 20 krk/sn okuma hızı. Videonun yanına .srt yazılır; "
        "YouTube'a altyazı olarak yüklenebilir.",
        {"max_line_chars": 42, "max_lines": 2, "max_cps": 20.0, "max_cue_duration": 6.0,
         "min_cue_duration": 1.0, "outputs": ["srt"], "burn_position": "bottom", "burn_font_scale": 1.0,
         "burn_box": False, "burn_highlight": False},
        short="42 karakter, 2 satır, 20 krk/sn",
    ),
    Profile(
        "yayin", "Yayın kalitesi (Netflix tarzı)",
        "Akış platformlarındaki sıkı kurallara yakın: 42 karakter, 2 satır, en çok 7 sn, en az 5/6 sn "
        "ve daha rahat okunan 17 krk/sn. Okuma hızını aşan satırlar daha çok işaretlenir.",
        {"max_line_chars": 42, "max_lines": 2, "max_cps": 17.0, "max_cue_duration": 7.0,
         "min_cue_duration": 0.83, "outputs": ["srt"], "burn_position": "bottom", "burn_font_scale": 1.0,
         "burn_box": False, "burn_highlight": False},
        short="Netflix tarzı sıkı kurallar",
        shape="sinema",
    ),
    Profile(
        "dikey", "Dikey video (Shorts, Reels, TikTok)",
        "Kısa satırlar (24 karakter) ve kısa süreler (en çok 3,5 sn). Altyazı videoya yakılır, "
        "alttaki açıklama ile düğmelerin üstüne yerleştirilir ve konuşulan kelime vurgulanır.",
        {"max_line_chars": 24, "max_lines": 2, "max_cps": 20.0, "max_cue_duration": 3.5,
         "min_cue_duration": 0.7, "outputs": ["srt", "hard"], "burn_position": "raised",
         "burn_font_scale": 1.0, "burn_box": False, "burn_highlight": True},
        short="Shorts, Reels, TikTok · kısa satırlar",
        shape="dikey",
    ),
]

BY_KEY = {p.key: p for p in PROFILES}


# Önizleme biçimleri: anahtar → (ad, açıklama)
SHAPES = {
    "yatay": ("Yatay", "16:9"),
    "dikey": ("Dikey", "9:16"),
    "sinema": ("Sinema", "2,39:1"),
}
_SHAPE_SOURCE = {"yatay": "youtube", "dikey": "dikey", "sinema": "yayin"}

MAX_NAME = 40
# Kullanıcı şablonunun taşıdığı ayarlar ve bozuk ya da eksik değerde kullanılan varsayılanlar
CUSTOM_DEFAULTS = {**BY_KEY["youtube"].values, "burn_color": "white"}
LIMITS = {"max_line_chars": (20, 80), "max_lines": (1, 3), "max_cps": (10.0, 40.0), "max_cue_duration": (2.0, 15.0),
          "min_cue_duration": (0.3, 3.0), "burn_font_scale": (0.5, 2.0)}
_CHOICES = {"burn_position": ("bottom", "raised", "top"), "burn_color": ("white", "yellow")}
_OUTPUTS = {"srt": ".srt", "vtt": ".vtt", "ass": ".ass", "soft": "videoya gömülü", "hard": "videoya yakılmış"}


def clean_values(values: dict) -> dict:
    """Şablon değerlerini türüne ve sınırlarına göre düzeltir; eksikler varsayılanla tamamlanır."""
    out = {}
    for name, default in CUSTOM_DEFAULTS.items():
        value = values.get(name, default)
        if name in LIMITS:
            low, high = LIMITS[name]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
                value = default
            value = min(max(value, low), high)
            value = int(value) if isinstance(default, int) else round(float(value), 2)
        elif name in _CHOICES:
            value = value if value in _CHOICES[name] else default
        elif name == "outputs":
            chosen = value if isinstance(value, (list, tuple)) else ()
            value = [o for o in _OUTPUTS if o in chosen] or list(default)
        else:
            value = value if isinstance(value, bool) else default
        out[name] = value
    return out


def _num(value: float) -> str:
    return f"{value:g}".replace(".", ",")


def describe(values: dict) -> str:
    """Şablonun kurallarını bir iki cümleyle anlatır."""
    text = (f"Satır başına {values['max_line_chars']} karakter, en çok {values['max_lines']} satır, "
            f"{_num(values['max_cps'])} krk/sn. Her altyazı {_num(values['min_cue_duration'])}–"
            f"{_num(values['max_cue_duration'])} sn görünür. "
            f"Çıktı: {', '.join(_OUTPUTS[o] for o in values['outputs'])}.")
    return text


def recommended(shape: str) -> dict:
    """Video biçimi için hazır şablonun kuralları (yeni şablonun başlangıcı)."""
    return clean_values(BY_KEY[_SHAPE_SOURCE.get(shape, "youtube")].values)


def custom_path() -> Path:
    return config.config_dir() / "sablonlar.json"


def _custom(key: str, name: str, shape: str, values: dict) -> Profile:
    values = clean_values(values)
    short = (f"{values['max_line_chars']} karakter, {values['max_lines']} satır, {_num(values['max_cps'])} krk/sn")
    return Profile(key, name, describe(values), values, short, shape if shape in SHAPES else "yatay", True)


def _read_custom() -> list[Profile]:
    """Dosya yoksa boş liste; okunamıyorsa OSError ya da ValueError."""
    path = custom_path()
    if not path.is_file():
        return []
    items = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(items, list):
        raise ValueError("liste bekleniyordu")
    out: dict[str, Profile] = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("values"), dict):
            continue
        key, name = str(item.get("key") or ""), " ".join(str(item.get("name") or "").split())[:MAX_NAME]
        if key and name and key not in BY_KEY:
            out[key] = _custom(key, name, str(item.get("shape") or ""), item["values"])
    return list(out.values())


def load_custom() -> list[Profile]:
    """Kullanıcının şablonları, eklenme sırasıyla; dosya bozuksa boş liste."""
    try:
        return _read_custom()
    except (OSError, ValueError) as exc:
        log.warning("Şablonlar okunamadı: %s", exc)
        return []


def _for_change() -> list[Profile]:
    """Değiştirmeden önce okur. Bozuk dosyanın üstüne yazılıp içindekiler kaybolmasın diye kenara ayrılır."""
    try:
        return _read_custom()
    except ValueError:
        path = custom_path()
        os.replace(path, path.with_name(f"sablonlar-bozuk-{uuid.uuid4().hex[:6]}.json"))
        return []


def _write_custom(items: list[Profile]) -> None:
    path = custom_path()
    data = [{"key": p.key, "name": p.name, "shape": p.shape, "values": p.values} for p in items]
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def save_custom(name: str, shape: str, values: dict, key: str = "") -> Profile:
    """Yeni şablon ekler ya da ``key`` verilen şablonu yerinde değiştirir. Yazılamazsa OSError."""
    items = _for_change()
    profile = _custom(key or f"ozel-{uuid.uuid4().hex[:8]}", name, shape, values)
    if any(p.key == profile.key for p in items):
        items = [profile if p.key == profile.key else p for p in items]
    else:
        items.append(profile)
    _write_custom(items)
    return profile


def delete_custom(key: str) -> None:
    _write_custom([p for p in _for_change() if p.key != key])


def all_profiles() -> list[Profile]:
    return PROFILES + load_custom()


def name_taken(name: str, except_key: str = "") -> bool:
    wanted = name.casefold()
    return any(wanted in (p.name.casefold(), p.title.casefold()) for p in all_profiles() if p.key != except_key)


def find(text: str) -> Profile | None:
    """Anahtar ya da (büyük/küçük harf ayrımı olmadan) şablon adıyla arar; komut satırı için."""
    wanted = " ".join(text.split()).casefold()
    return next((p for p in all_profiles() if wanted in (p.key, p.name.casefold())), None)


def get(key: str) -> Profile | None:
    return BY_KEY.get(key) or next((p for p in load_custom() if p.key == key), None)


def apply_profile(settings: config.Settings, key: str) -> config.Settings:
    """Profilin değerlerini ayarlara yazar (yerinde) ve ayarları döndürür."""
    profile = get(key)
    if profile is None:
        raise ValueError(f"Bilinmeyen profil: {key}")
    if not profile.custom and settings.template and settings.template not in BY_KEY:
        # Hazır profiller renge dokunmaz; kullanıcı şablonundan kalan renk hazır profile taşınmasın
        settings.burn_color = "white"
    settings.template = key
    for name, value in profile.values.items():
        setattr(settings, name, list(value) if isinstance(value, list) else value)
    return settings


def _same(a, b) -> bool:
    if isinstance(a, list) or isinstance(b, list):
        return set(a or []) == set(b or [])
    if isinstance(a, float) or isinstance(b, float):
        return abs(float(a) - float(b)) < 1e-6
    return a == b


def matching_profile(settings: config.Settings, ignore: tuple[str, ...] = ()) -> str:
    """Ayarlar bir profille birebir aynıysa onun anahtarı, değilse boş metin (özel ayarlar).

    ``ignore`` içindeki ayarlar karşılaştırılmaz (ana ekranda çıktı türü ayrı seçilir). Değerleri aynı olan
    birden çok profil varsa en son uygulanan seçilir.
    """
    for profile in sorted(all_profiles(), key=lambda p: p.key != settings.template):
        if all(_same(getattr(settings, name), value) for name, value in profile.values.items()
               if name not in ignore):
            return profile.key
    return ""
