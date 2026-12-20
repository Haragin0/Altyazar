"""Çevrimiçi çeviri: DeepL API (resmi 'deepl' paketi)."""

from __future__ import annotations

import hashlib
import logging
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from .. import languages
from ..glossary import clean_entries, entries_hash
from .base import FractionFn, TranslationError

log = logging.getLogger(__name__)

FORMALITY = {"more": "prefer_more", "less": "prefer_less"}
MODEL_TYPES = ("prefer_quality_optimized", "quality_optimized", "latency_optimized")
GLOSSARY_PREFIX = "otoaltyazi"
MAX_INSTRUCTIONS = 10  # DeepL'in sınırı
CONTEXT_CHARS = 4000


def _short_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def parse_instructions(text: str) -> list[str]:
    """Ayarlardaki çok satırlı talimat metni → DeepL'in istediği liste (satır başına bir talimat)."""
    lines = [" ".join(line.split()) for line in (text or "").splitlines()]
    return [line for line in lines if line][:MAX_INSTRUCTIONS]


class DeepLTranslator:
    """Ardışık birimleri <u i="n"> etiketleriyle tek istekte gönderir.

    Böylece DeepL çevredeki cümleleri de görerek çevirir; dönüşte etiketler doğrulanır,
    tutmazsa birimler tek tek çevrilir. İsteğe bağlı olarak:
    - model_type: yeni nesil (daha kaliteli) modeller; dil desteklemiyorsa DeepL klasiğe döner,
    - custom_instructions: "kısa ve doğal konuş" gibi talimatlar (yalnızca yeni nesil modeller),
    - context: video başlığı/açıklaması (çevrilmez, ücretlendirilmez),
    - glossary: proje sözlüğü (DeepL'de içerik özetinden adlandırılır, aynısı tekrar kullanılır).
    DeepL model türünü ya da talimatları reddederse bunlar olmadan devam edilir.
    """

    name = "deepl"

    def __init__(
        self,
        auth_key: str,
        formality: str = "default",
        *,
        model_type: str | None = "prefer_quality_optimized",
        instructions: list[str] | None = None,
        block_chars: int = 6000,
        block_units: int = 40,
    ):
        if not auth_key:
            raise TranslationError("DeepL API anahtarı ayarlanmamış. Ayarlar → DeepL bölümünden ekleyin.")
        import deepl

        self._deepl = deepl
        self._client = deepl.DeepLClient(auth_key, send_platform_info=False)
        self._formality = FORMALITY.get(formality)
        self._model_type = model_type if model_type in MODEL_TYPES else None
        self._instructions = [" ".join(i.split()) for i in instructions or [] if i.strip()][:MAX_INSTRUCTIONS]
        self._extras_ok = True  # DeepL model türünü ve talimatları kabul ediyor mu
        self._block_chars = block_chars
        self._block_units = block_units
        self._targets: dict[str, object] | None = None
        self._sources: set[str] | None = None
        self._context = ""
        self._glossaries: dict[str, dict[str, str]] = {}  # hedef dil → girdiler
        self._glossary_objects: dict[str, object] = {}  # DeepL sözlük adı → GlossaryInfo (ya da None)
        self._reported_model = False

    # --- Seçenekler ---

    @property
    def model_id(self) -> str:
        """Önbellek için: çeviriyi değiştiren motor seçenekleri."""
        extras = self._extras_ok
        parts = ["deepl", self._model_type if extras and self._model_type else "klasik"]
        if self._formality:
            parts.append(self._formality)
        if extras and self._instructions:
            parts.append("t" + _short_hash("\n".join(self._instructions)))
        return "|".join(parts)

    def configure(self, context: str = "", glossary: dict[str, dict[str, str]] | None = None) -> None:
        """Projeye özgü seçenekler: çeviri bağlamı ve hedef dile göre sözlük."""
        self._context = (context or "").strip()[:CONTEXT_CHARS]
        self._glossaries = {}
        for lang, entries in (glossary or {}).items():
            info = languages.get(lang)
            cleaned = clean_entries(entries or {})
            if cleaned:
                self._glossaries[info.code if info else lang] = cleaned

    def _entries_for(self, tgt: str) -> dict[str, str]:
        info = languages.get(tgt)
        return self._glossaries.get(info.code if info else tgt, {})

    def cache_key(self, src: str, tgt: str) -> str:
        key = self.model_id
        if self._context:
            key += "|b" + _short_hash(self._context)
        entries = self._entries_for(tgt)
        if entries:
            key += "|s" + entries_hash(entries)[:12]
        return key

    # --- Hata çevirisi ---

    def _call(self, fn, *args, **kwargs):
        deepl = self._deepl
        try:
            return fn(*args, **kwargs)
        except deepl.AuthorizationException as exc:
            raise TranslationError("DeepL anahtarı geçersiz ya da yetkisiz. Ayarlar'dan anahtarı kontrol edin.") from exc
        except deepl.QuotaExceededException as exc:
            raise TranslationError("DeepL kotası doldu. Gelecek ayı bekleyin ya da NLLB motorunu kullanın.") from exc
        except deepl.TooManyRequestsException as exc:
            raise TranslationError("DeepL çok fazla istek aldı; biraz sonra tekrar deneyin.") from exc
        except deepl.ConnectionException as exc:
            raise TranslationError("DeepL'e bağlanılamadı. İnternet bağlantınızı kontrol edin.") from exc
        except deepl.DeepLException as exc:
            raise TranslationError(f"DeepL hatası: {exc}") from exc

    # --- Dil kodları ---

    def _load_languages(self) -> None:
        if self._targets is None:
            self._targets = {lang.code.upper(): lang for lang in self._call(self._client.get_target_languages)}
            self._sources = {lang.code.upper() for lang in self._call(self._client.get_source_languages)}

    def target_code(self, lang: str) -> str:
        info = languages.get(lang)
        code = info.deepl if info else None
        if not code:
            raise TranslationError(
                f"DeepL '{languages.name_of(lang)}' dilini desteklemiyor. Çevrimdışı (NLLB) motorunu seçin."
            )
        self._load_languages()
        assert self._targets is not None
        if code.upper() in self._targets:
            return code
        base = code.split("-")[0].upper()
        if base in self._targets:
            return base
        raise TranslationError(
            f"DeepL '{languages.name_of(lang)}' dilini desteklemiyor. Çevrimdışı (NLLB) motorunu seçin."
        )

    def source_code(self, lang: str) -> str | None:
        info = languages.get(lang)
        code = info.deepl_source if info else None
        self._load_languages()
        if code and self._sources and code.upper() in self._sources:
            return code
        return None  # DeepL kaynak dili kendisi tanısın

    def usage(self) -> tuple[int, int] | None:
        usage = self._call(self._client.get_usage)
        detail = usage.character
        if detail is None:
            return None
        return int(detail.count), int(detail.limit)

    # --- Sözlük ---

    def _glossary(self, source_code: str | None, target_code: str, entries: dict[str, str]):
        """Bu girdilerle bir DeepL sözlüğü; yoksa oluşturur. Kullanılamıyorsa None (sözlüksüz çevrilir)."""
        if not source_code:
            log.warning("Kaynak dil DeepL'de tanımlı değil; sözlük kullanılamıyor.")
            return None
        src, tgt = source_code.split("-")[0].upper(), target_code.split("-")[0].upper()
        prefix = f"{GLOSSARY_PREFIX} {src}-{tgt} "
        name = prefix + entries_hash(entries)[:12]
        if name in self._glossary_objects:
            return self._glossary_objects[name]
        glossary = None
        try:
            existing = self._call(self._client.list_glossaries)
            glossary = next((g for g in existing if g.name == name), None)
            if glossary is None:
                pairs = self._call(self._client.get_glossary_languages)
                supported = any(str(p.source_lang).upper() == src and str(p.target_lang).upper() == tgt
                                for p in pairs)
                if not supported:
                    log.warning("DeepL %s→%s yönünde sözlük desteklemiyor; sözlüksüz çevriliyor.", src, tgt)
                else:
                    for old in existing:  # aynı dil yönündeki eski sözlüklerimiz birikmesin
                        if old.name.startswith(prefix):
                            try:
                                self._client.delete_glossary(old)
                            except self._deepl.DeepLException as exc:
                                log.debug("Eski sözlük silinemedi: %s", exc)
                    glossary = self._call(self._client.create_glossary, name, src, tgt, entries)
                    log.info("DeepL sözlüğü oluşturuldu: %s→%s, %d terim.", src, tgt, len(entries))
        except TranslationError as exc:
            log.warning("DeepL sözlüğü hazırlanamadı, sözlüksüz çevriliyor: %s", exc)
            glossary = None
        self._glossary_objects[name] = glossary
        return glossary

    # --- Çeviri ---

    def _check_quota(self, needed: int) -> None:
        try:
            info = self.usage()
        except TranslationError:
            return  # kota okunamadı; çeviri sırasında hata zaten bildirilir
        if info and info[1] and info[0] + needed > info[1]:
            remaining = max(0, info[1] - info[0])
            raise TranslationError(
                f"DeepL kotası yetersiz: bu çeviri yaklaşık {needed:,} karakter gerektiriyor, "
                f"kalan {remaining:,} karakter.".replace(",", ".")
            )

    def _blocks(self, texts: list[str]) -> list[list[int]]:
        blocks: list[list[int]] = []
        cur: list[int] = []
        size = 0
        for i, text in enumerate(texts):
            if cur and (size + len(text) > self._block_chars or len(cur) >= self._block_units):
                blocks.append(cur)
                cur, size = [], 0
            cur.append(i)
            size += len(text) + 20
        if cur:
            blocks.append(cur)
        return blocks

    def translate(self, texts: list[str], src: str, tgt: str, progress: FractionFn | None = None) -> list[str]:
        kwargs: dict = {"target_lang": self.target_code(tgt), "source_lang": self.source_code(src)}
        if self._formality:
            assert self._targets is not None
            target = self._targets.get(kwargs["target_lang"].upper())
            if target is not None and getattr(target, "supports_formality", False):
                kwargs["formality"] = self._formality
        if self._context:
            kwargs["context"] = self._context
        entries = self._entries_for(tgt)
        if entries:
            glossary = self._glossary(kwargs["source_lang"], kwargs["target_lang"], entries)
            if glossary is not None:
                kwargs["glossary"] = glossary
        self._check_quota(sum(len(t) for t in texts))

        out = [""] * len(texts)
        done = 0
        for block in self._blocks(texts):
            for i, result in zip(block, self._translate_block([texts[i] for i in block], kwargs)):
                out[i] = result
            done += len(block)
            if progress:
                progress(done / len(texts))
        return out

    def _send(self, text, **kwargs):
        """translate_text; DeepL model türünü ya da talimatları reddederse onlarsız bir kez daha dener."""
        deepl = self._deepl
        extras: dict = {}
        if self._extras_ok:
            if self._model_type:
                extras["model_type"] = self._model_type
            if self._instructions:
                extras["custom_instructions"] = self._instructions
        try:
            result = self._client.translate_text(text, **kwargs, **extras)
        except (deepl.AuthorizationException, deepl.QuotaExceededException,
                deepl.TooManyRequestsException, deepl.ConnectionException):
            raise
        except deepl.DeepLException as exc:
            if not extras:
                raise
            names = {"model_type": "yeni nesil model", "custom_instructions": "ek talimatlar"}
            log.warning("DeepL şu seçenekleri kabul etmedi: %s (%s). Bunlar olmadan devam ediliyor.",
                        ", ".join(names[k] for k in extras), exc)
            self._extras_ok = False
            result = self._client.translate_text(text, **kwargs)
        if not self._reported_model:
            first = result[0] if isinstance(result, list) and result else result
            used = getattr(first, "model_type_used", None)
            if used:
                log.info("DeepL modeli: %s", used)
            self._reported_model = True
        return result

    def _translate_block(self, items: list[str], kwargs: dict) -> list[str]:
        xml = " ".join(f'<u i="{n}">{escape(t)}</u>' for n, t in enumerate(items))
        result = self._call(
            self._send,
            xml,
            tag_handling="xml",
            outline_detection=False,
            split_sentences="nonewlines",
            **kwargs,
        )
        parsed = parse_tagged(result.text, len(items))
        if parsed is not None:
            return parsed
        log.warning("DeepL etiketleri korumadı; %d birim tek tek çevriliyor.", len(items))
        results = self._call(self._send, items, **kwargs)
        return [r.text for r in results]


def parse_tagged(text: str, count: int) -> list[str] | None:
    """'<u i="0">…</u> <u i="1">…</u>' yanıtını ayrıştırır; sayı tutmazsa None."""
    try:
        root = ET.fromstring(f"<r>{text}</r>")
    except ET.ParseError:
        return None
    found: dict[int, str] = {}
    for el in root.iter("u"):
        idx = el.get("i", "")
        if not idx.isdigit() or int(idx) in found:
            return None
        found[int(idx)] = " ".join("".join(el.itertext()).split())
    if sorted(found) != list(range(count)):
        return None
    return [found[i] for i in range(count)]
