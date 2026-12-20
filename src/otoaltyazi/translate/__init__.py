"""Çeviri motorları (NLLB çevrimdışı, DeepL çevrimiçi) ve ortak altyapı."""

from __future__ import annotations

from .. import config
from .base import (
    CachedTranslator,
    TranslationCache,
    TranslationError,
    Translator,
    distribute,
    group_units,
    translate_project,
)

ENGINE_NAMES = {"nllb": "Çevrimdışı (NLLB-200)", "deepl": "DeepL API", "llm": "Yerel dil modeli"}


def make_translator(settings: config.Settings, cached: bool = True) -> Translator:
    """Ayarlardaki motoru oluşturur; cached=True iken önbellek katmanıyla sarar."""
    if settings.engine == "deepl":
        from .deepl_engine import DeepLTranslator, parse_instructions

        inner = DeepLTranslator(
            config.get_deepl_key() or "",
            settings.deepl_formality,
            model_type=settings.deepl_model,
            instructions=parse_instructions(settings.deepl_instructions),
        )
    elif settings.engine == "nllb":
        from .nllb import NllbTranslator

        inner = NllbTranslator(settings.resolved_models_dir() / settings.nllb_model, settings.device)
    elif settings.engine == "llm":
        from .llm import LlmTranslator

        inner = LlmTranslator(settings.resolved_models_dir(), settings.llm_model, settings.device)
    else:
        raise TranslationError(f"Bilinmeyen çeviri motoru: {settings.engine}")
    if not cached:
        return inner
    cache = TranslationCache(config.cache_dir() / "ceviriler.sqlite")
    return CachedTranslator(inner, cache)


__all__ = [
    "ENGINE_NAMES",
    "CachedTranslator",
    "TranslationCache",
    "TranslationError",
    "Translator",
    "distribute",
    "group_units",
    "make_translator",
    "translate_project",
]
