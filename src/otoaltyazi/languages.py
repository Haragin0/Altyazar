"""Dil tablosu: Türkçe adlar ve Whisper / NLLB / DeepL / ISO 639-2 kodları."""

from __future__ import annotations

from dataclasses import dataclass

# Yakılmış altyazıda yazı sistemine göre kullanılacak Windows fontları.
SCRIPT_FONTS = {
    "latn": "Arial",
    "cyrl": "Arial",
    "grek": "Arial",
    "hebr": "Arial",
    "arab": "Segoe UI",
    "hans": "Microsoft YaHei",
    "hant": "Microsoft JhengHei",
    "jpan": "Yu Gothic",
    "kore": "Malgun Gothic",
    "thai": "Leelawadee UI",
    "laoo": "Leelawadee UI",
    "khmr": "Leelawadee UI",
    "deva": "Nirmala UI",
    "beng": "Nirmala UI",
    "guru": "Nirmala UI",
    "taml": "Nirmala UI",
    "telu": "Nirmala UI",
    "sinh": "Nirmala UI",
    "geor": "Segoe UI",
    "armn": "Segoe UI",
    "ethi": "Ebrima",
    "mymr": "Myanmar Text",
}


@dataclass(frozen=True)
class Language:
    code: str  # uygulama içi kod (ISO 639-1; gerekirse bölgeyle: zh-TW)
    name: str  # Türkçe ad
    whisper: str | None  # Whisper dil kodu (None: konuşma tanıma desteklemiyor)
    nllb: str | None  # NLLB-200 / FLORES-200 kodu
    deepl: str | None  # DeepL hedef dil kodu
    deepl_source: str | None  # DeepL kaynak dil kodu
    iso3: str  # ISO 639-2/T (MP4 dil etiketi)
    iso3b: str  # ISO 639-2/B (MKV dil etiketi)
    script: str = "latn"
    no_space: bool = False  # kelimeler boşlukla ayrılmıyor (Çince, Japonca, Tayca...)
    rtl: bool = False

    @property
    def font(self) -> str:
        return SCRIPT_FONTS.get(self.script, "Arial")


def _l(code, name, whisper, nllb, deepl, deepl_src, iso3, iso3b=None, script="latn", **kw):
    return Language(code, name, whisper, nllb, deepl, deepl_src, iso3, iso3b or iso3, script, **kw)


LANGUAGES: tuple[Language, ...] = (
    _l("tr", "Türkçe", "tr", "tur_Latn", "TR", "TR", "tur"),
    _l("en", "İngilizce", "en", "eng_Latn", "EN-US", "EN", "eng"),
    _l("de", "Almanca", "de", "deu_Latn", "DE", "DE", "deu", "ger"),
    _l("fr", "Fransızca", "fr", "fra_Latn", "FR", "FR", "fra", "fre"),
    _l("es", "İspanyolca", "es", "spa_Latn", "ES", "ES", "spa"),
    _l("it", "İtalyanca", "it", "ita_Latn", "IT", "IT", "ita"),
    _l("pt", "Portekizce", "pt", "por_Latn", "PT-BR", "PT", "por"),
    _l("nl", "Felemenkçe", "nl", "nld_Latn", "NL", "NL", "nld", "dut"),
    _l("ru", "Rusça", "ru", "rus_Cyrl", "RU", "RU", "rus", script="cyrl"),
    _l("uk", "Ukraynaca", "uk", "ukr_Cyrl", "UK", "UK", "ukr", script="cyrl"),
    _l("pl", "Lehçe", "pl", "pol_Latn", "PL", "PL", "pol"),
    _l("cs", "Çekçe", "cs", "ces_Latn", "CS", "CS", "ces", "cze"),
    _l("sk", "Slovakça", "sk", "slk_Latn", "SK", "SK", "slk", "slo"),
    _l("sl", "Slovence", "sl", "slv_Latn", "SL", "SL", "slv"),
    _l("hu", "Macarca", "hu", "hun_Latn", "HU", "HU", "hun"),
    _l("ro", "Rumence", "ro", "ron_Latn", "RO", "RO", "ron", "rum"),
    _l("bg", "Bulgarca", "bg", "bul_Cyrl", "BG", "BG", "bul", script="cyrl"),
    _l("el", "Yunanca", "el", "ell_Grek", "EL", "EL", "ell", "gre", script="grek"),
    _l("sv", "İsveççe", "sv", "swe_Latn", "SV", "SV", "swe"),
    _l("da", "Danca", "da", "dan_Latn", "DA", "DA", "dan"),
    _l("no", "Norveççe", "no", "nob_Latn", "NB", "NB", "nor"),
    _l("fi", "Fince", "fi", "fin_Latn", "FI", "FI", "fin"),
    _l("et", "Estonca", "et", "est_Latn", "ET", "ET", "est"),
    _l("lv", "Letonca", "lv", "lvs_Latn", "LV", "LV", "lav"),
    _l("lt", "Litvanca", "lt", "lit_Latn", "LT", "LT", "lit"),
    _l("id", "Endonezce", "id", "ind_Latn", "ID", "ID", "ind"),
    _l("vi", "Vietnamca", "vi", "vie_Latn", "VI", "VI", "vie"),
    _l("ar", "Arapça", "ar", "arb_Arab", "AR", "AR", "ara", script="arab", rtl=True),
    _l("he", "İbranice", "he", "heb_Hebr", "HE", "HE", "heb", script="hebr", rtl=True),
    _l("zh", "Çince (Basitleştirilmiş)", "zh", "zho_Hans", "ZH-HANS", "ZH", "zho", "chi",
       script="hans", no_space=True),
    _l("zh-TW", "Çince (Geleneksel)", None, "zho_Hant", "ZH-HANT", "ZH", "zho", "chi",
       script="hant", no_space=True),
    _l("ja", "Japonca", "ja", "jpn_Jpan", "JA", "JA", "jpn", script="jpan", no_space=True),
    _l("ko", "Korece", "ko", "kor_Hang", "KO", "KO", "kor", script="kore"),
    _l("th", "Tayca", "th", "tha_Thai", "TH", "TH", "tha", script="thai", no_space=True),
    # DeepL'in desteklemediği diller (yalnızca NLLB ile çevrilir)
    _l("az", "Azerbaycan Türkçesi", "az", "azj_Latn", None, None, "aze"),
    _l("fa", "Farsça", "fa", "pes_Arab", None, None, "fas", "per", script="arab", rtl=True),
    _l("ur", "Urduca", "ur", "urd_Arab", None, None, "urd", script="arab", rtl=True),
    _l("ps", "Peştuca", "ps", "pbt_Arab", None, None, "pus", script="arab", rtl=True),
    _l("hi", "Hintçe", "hi", "hin_Deva", None, None, "hin", script="deva"),
    _l("bn", "Bengalce", "bn", "ben_Beng", None, None, "ben", script="beng"),
    _l("pa", "Pencapça", "pa", "pan_Guru", None, None, "pan", script="guru"),
    _l("ta", "Tamilce", "ta", "tam_Taml", None, None, "tam", script="taml"),
    _l("te", "Telugu dili", "te", "tel_Telu", None, None, "tel", script="telu"),
    _l("ne", "Nepalce", "ne", "npi_Deva", None, None, "nep", script="deva"),
    _l("si", "Seylanca", "si", "sin_Sinh", None, None, "sin", script="sinh"),
    _l("ms", "Malayca", "ms", "zsm_Latn", None, None, "msa", "may"),
    _l("tl", "Tagalogca", "tl", "tgl_Latn", None, None, "tgl"),
    _l("kk", "Kazakça", "kk", "kaz_Cyrl", None, None, "kaz", script="cyrl"),
    _l("uz", "Özbekçe", "uz", "uzn_Latn", None, None, "uzb"),
    _l("tk", "Türkmence", "tk", "tuk_Latn", None, None, "tuk"),
    _l("tt", "Tatarca", "tt", "tat_Cyrl", None, None, "tat", script="cyrl"),
    _l("ky", "Kırgızca", None, "kir_Cyrl", None, None, "kir", script="cyrl"),
    _l("ug", "Uygurca", None, "uig_Arab", None, None, "uig", script="arab", rtl=True),
    _l("tg", "Tacikçe", "tg", "tgk_Cyrl", None, None, "tgk", script="cyrl"),
    _l("mn", "Moğolca", "mn", "khk_Cyrl", None, None, "mon", script="cyrl"),
    _l("ka", "Gürcüce", "ka", "kat_Geor", None, None, "kat", "geo", script="geor"),
    _l("hy", "Ermenice", "hy", "hye_Armn", None, None, "hye", "arm", script="armn"),
    _l("ku", "Kürtçe (Kurmancî)", None, "kmr_Latn", None, None, "kur"),
    _l("sq", "Arnavutça", "sq", "als_Latn", None, None, "sqi", "alb"),
    _l("sr", "Sırpça", "sr", "srp_Cyrl", None, None, "srp", script="cyrl"),
    _l("hr", "Hırvatça", "hr", "hrv_Latn", None, None, "hrv"),
    _l("bs", "Boşnakça", "bs", "bos_Latn", None, None, "bos"),
    _l("mk", "Makedonca", "mk", "mkd_Cyrl", None, None, "mkd", "mac", script="cyrl"),
    _l("be", "Belarusça", "be", "bel_Cyrl", None, None, "bel", script="cyrl"),
    _l("ca", "Katalanca", "ca", "cat_Latn", None, None, "cat"),
    _l("eu", "Baskça", "eu", "eus_Latn", None, None, "eus", "baq"),
    _l("gl", "Galiçyaca", "gl", "glg_Latn", None, None, "glg"),
    _l("cy", "Galce", "cy", "cym_Latn", None, None, "cym", "wel"),
    _l("is", "İzlandaca", "is", "isl_Latn", None, None, "isl", "ice"),
    _l("af", "Afrikaanca", "af", "afr_Latn", None, None, "afr"),
    _l("sw", "Svahili", "sw", "swh_Latn", None, None, "swa"),
    _l("am", "Amharca", "am", "amh_Ethi", None, None, "amh", script="ethi"),
    _l("so", "Somalice", "so", "som_Latn", None, None, "som"),
    _l("ha", "Hausaca", "ha", "hau_Latn", None, None, "hau"),
    _l("yo", "Yorubaca", "yo", "yor_Latn", None, None, "yor"),
    _l("km", "Kmerce", "km", "khm_Khmr", None, None, "khm", script="khmr", no_space=True),
    _l("lo", "Laoca", "lo", "lao_Laoo", None, None, "lao", script="laoo", no_space=True),
    _l("my", "Birmanca", "my", "mya_Mymr", None, None, "mya", "bur", script="mymr", no_space=True),
)

_BY_CODE = {lang.code.lower(): lang for lang in LANGUAGES}
_BY_WHISPER: dict[str, Language] = {}
for _lang in LANGUAGES:
    if _lang.whisper and _lang.whisper not in _BY_WHISPER:
        _BY_WHISPER[_lang.whisper] = _lang


def get(code: str | None) -> Language | None:
    """Uygulama kodu ya da Whisper koduyla dil bulur (büyük/küçük harf duyarsız)."""
    if not code:
        return None
    key = code.strip().lower()
    return _BY_CODE.get(key) or _BY_WHISPER.get(key)


def get_or_fallback(code: str) -> Language:
    """Tabloda olmayan (ör. Whisper'ın tanıdığı nadir) diller için asgari bir kayıt üretir."""
    lang = get(code)
    if lang:
        return lang
    return Language(code, code, code, None, None, None, "und", "und")


def name_of(code: str | None) -> str:
    lang = get(code)
    return lang.name if lang else (code or "?")


def is_no_space(code: str | None) -> bool:
    lang = get(code)
    return bool(lang and lang.no_space)


def source_languages() -> list[Language]:
    """Konuşma tanımada seçilebilecek diller."""
    return [lang for lang in LANGUAGES if lang.whisper]


def target_languages(engine: str | None = None) -> list[Language]:
    """Çeviri hedefi olabilecek diller; motor verilirse ona göre süzülür."""
    if engine == "deepl":
        return [lang for lang in LANGUAGES if lang.deepl]
    if engine == "nllb":
        return [lang for lang in LANGUAGES if lang.nllb]
    return [lang for lang in LANGUAGES if lang.nllb or lang.deepl]


def same_language(a: str | None, b: str | None) -> bool:
    la, lb = get(a), get(b)
    if la is None or lb is None:
        return (a or "").lower() == (b or "").lower()
    return la.code == lb.code
