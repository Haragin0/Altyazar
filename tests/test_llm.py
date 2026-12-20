"""Yerel dil modeli motoru: istem, sıkı ayrıştırma ve yedek yollar (sahte sunucuyla)."""

from __future__ import annotations

import json
import re
import threading

import pytest

from otoaltyazi import config
from otoaltyazi.translate import make_translator, translate_project
from otoaltyazi.translate.base import CachedTranslator, TranslationCache, TranslationError
from otoaltyazi.translate.llm import (
    LlmTranslator,
    blocks_of,
    build_block_prompt,
    build_single_prompt,
    glossary_lines,
    parse_block,
    parse_single,
    plausible,
)

_LINE = re.compile(r"^\[(\d+)\] (.*)$")


def fake_translate(text: str) -> str:
    return "TR:" + text


class FakeServer:
    """llama-server yerine: istemdeki numaralı satırları 'çevirir'. mode ile hatalı yanıtlar üretir."""

    def __init__(self, mode: str = "ok"):
        self.mode = mode
        self.prompts: list[str] = []
        self.extras: list[dict] = []
        self.closed = False
        self._lock = threading.Lock()

    def chat(self, prompt: str, *, max_tokens: int, extra: dict | None = None) -> tuple[str, str]:
        with self._lock:
            self.prompts.append(prompt)
            self.extras.append(extra or {})
        if "Lines to translate:" in prompt:
            section = prompt.split("Lines to translate:\n", 1)[1].split("\n\n", 1)[0]
            items = [_LINE.match(line).group(2) for line in section.splitlines()]
            if self.mode == "merge":  # iki satırı birleştirip bir satır eksik döndürür
                items = [items[0] + " " + items[1], *items[2:]]
            if self.mode == "length":
                return "[1] yarım", "length"
            lines = [f"[{i}] {fake_translate(t)}" for i, t in enumerate(items, 1)]
            if self.mode == "think":
                lines = ["<think>düşünüyorum</think>", *lines]
            return "\n".join(lines), "stop"
        text = prompt.rsplit("\n\n", 1)[1]
        return f'"{fake_translate(text)}"', "stop"

    def close(self) -> None:
        self.closed = True


def make(mode: str = "ok", model: str = "Hy-MT3-7B-Q4_K_M.gguf") -> tuple[LlmTranslator, FakeServer]:
    server = FakeServer(mode)
    return LlmTranslator("yok", model, server=server, parallel=2), server


# --- İstem -------------------------------------------------------------------------------


def test_block_prompt_numbers_lines_and_adds_neighbors():
    prompt = build_block_prompt(["Hello there.", "How are you?"], "en", "tr",
                                before=["Earlier line."], after=["Next line."])
    assert "from English into Turkish" in prompt
    assert "[1] Hello there.\n[2] How are you?" in prompt
    assert "exactly 2 lines" in prompt
    assert prompt.index("Earlier line.") < prompt.index("[1] Hello") < prompt.index("Next line.")


def test_prompt_includes_context_and_only_relevant_glossary():
    lines = glossary_lines({"cluster": "küme", "pod": "pod", "YouTube": "YouTube"},
                           ["The clusters are ready."], "en")
    assert lines == ["cluster translates to küme"]
    prompt = build_single_prompt("The clusters are ready.", "en", "tr", glossary=lines,
                                 context="Kubernetes eğitimi")
    assert "[Background Information]\nKubernetes eğitimi" in prompt
    assert "cluster translates to küme" in prompt
    assert prompt.endswith("\n\nThe clusters are ready.")


# --- Ayrıştırma ---------------------------------------------------------------------------


def test_parse_block_strict():
    items = ["Hello there.", "How are you?"]
    assert parse_block("[1] Merhaba.\n\n[2] Nasılsın?\n", items) == ["Merhaba.", "Nasılsın?"]
    assert parse_block("<think>x</think>\n[1] Merhaba.\n[2] Nasılsın?", items) == ["Merhaba.", "Nasılsın?"]
    assert parse_block("[1] Merhaba. Nasılsın?", items) is None  # eksik satır
    assert parse_block("[2] Nasılsın?\n[1] Merhaba.", items) is None  # sıra bozuk
    assert parse_block("[1] Merhaba.\n[2] Nasılsın?\n[3] Fazla", items) is None
    assert parse_block("İşte çeviri:\n[1] Merhaba.\n[2] Nasılsın?", items) is None  # açıklama
    assert parse_block("[1] Merhaba.\n[2] ", items) is None  # boş satır


def test_plausible_catches_merged_and_truncated_lines():
    assert plausible("How are you?", "Nasılsın?")
    assert not plausible("Hi.", "x" * 80)  # komşu satırlar bu satıra yığılmış
    assert not plausible("This is a fairly long sentence that should not vanish.", "Bu.")
    assert not plausible("Hello.", "")


def test_parse_single_strips_quotes_and_whitespace():
    assert parse_single('  "Merhaba\n dünya"  ') == "Merhaba dünya"
    assert parse_single("<think>…</think>Merhaba") == "Merhaba"


def test_blocks_of_limits():
    assert blocks_of(["a"] * 10, max_units=4) == [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9]]
    assert blocks_of(["x" * 50, "y" * 50, "z"], max_chars=60) == [[0], [1, 2]]


# --- Çevirmen --------------------------------------------------------------------------------


def test_translate_in_blocks_keeps_order_and_skips_empty():
    translator, server = make()
    texts = [f"Sentence number {i}." for i in range(20)]
    texts[5] = "  "
    out = translator.translate(texts, "en", "tr")
    assert out[5] == ""
    assert all(out[i] == "TR:" + texts[i] for i in range(20) if i != 5)
    assert translator.stats["fallback_blocks"] == 0
    assert len(server.prompts) == 3  # 19 birim, en çok 8'lik bloklar


def test_block_misalignment_falls_back_to_single_units():
    translator, server = make("merge")
    texts = ["One two three.", "Four five six.", "Seven eight nine."]
    out = translator.translate(texts, "en", "tr")
    assert out == ["TR:" + t for t in texts]
    assert translator.stats["fallback_blocks"] == 1
    singles = [p for p in server.prompts if "Lines to translate:" not in p]
    assert len(singles) == 3
    assert "One two three." in singles[1] and "<<the text to translate>>" in singles[1]  # komşular bağlam


def test_truncated_block_falls_back():
    translator, _ = make("length")
    out = translator.translate(["Alpha beta.", "Gamma delta."], "en", "tr")
    assert out == ["TR:Alpha beta.", "TR:Gamma delta."]
    assert translator.stats["fallback_blocks"] == 1


def test_thinking_tags_are_removed_and_qwen_disables_thinking():
    translator, server = make("think", model="Qwen3.5-9B-Q4_K_M.gguf")
    assert translator.translate(["Alpha beta.", "Gamma delta."], "en", "tr") == ["TR:Alpha beta.", "TR:Gamma delta."]
    assert server.extras[0] == {"chat_template_kwargs": {"enable_thinking": False}}


def test_configure_glossary_and_cache_key():
    translator, server = make()
    base = translator.cache_key("en", "tr")
    assert base.startswith("Hy-MT3-7B-Q4_K_M|p")
    translator.configure(context="Video başlığı", glossary={"tr": {"cluster": "küme"}})
    keyed = translator.cache_key("en", "tr")
    assert keyed != base and "|b" in keyed and "|s" in keyed
    assert translator.cache_key("en", "de") != keyed  # Almancada sözlük yok
    translator.translate(["The cluster is up.", "All good."], "en", "tr")
    assert "cluster translates to küme" in server.prompts[0]
    assert "Video başlığı" in server.prompts[0]


def test_translate_project_distributes_over_cues(sample_project, tmp_path):
    translator, server = make()
    cached = CachedTranslator(translator, TranslationCache(tmp_path / "c.sqlite"))
    translate_project(sample_project, "tr", cached)
    track = sample_project.translations["tr"]
    assert all(t.startswith("TR:") for t in (track.texts[0], track.texts[2], track.texts[3]))
    assert track.engine == "llm"
    calls = len(server.prompts)
    translate_project(sample_project, "tr", cached, force=True)  # ikinci kez önbellekten
    assert len(server.prompts) == calls
    cached.close()
    assert server.closed


def test_missing_model_gives_hint(tmp_path):
    settings = config.Settings(engine="llm", models_dir=str(tmp_path))
    with pytest.raises(TranslationError, match="llm_hazirla"):
        make_translator(settings, cached=False)


# --- Varsayılan motor -----------------------------------------------------------------------------


def _prepare_fake_llm(models_dir) -> None:
    (models_dir / "llama.cpp").mkdir(parents=True)
    (models_dir / "llama.cpp" / "llama-server.exe").write_bytes(b"")
    (models_dir / "llm").mkdir()
    (models_dir / "llm" / config.Settings().llm_model).write_bytes(b"")


def test_default_engine_is_llm_only_when_ready(tmp_path):
    models = tmp_path / "modeller"
    path = tmp_path / "ayar.json"
    config.save_settings(config.Settings(models_dir=str(models)), path)
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["llm_model"]  # bu sürümden önce kaydedilmiş ayar dosyası
    path.write_text(json.dumps(data), encoding="utf-8")
    assert config.load_settings(path).engine == "nllb"  # model hazır değil
    _prepare_fake_llm(models)
    assert config.load_settings(path).engine == "llm"  # bir kerelik geçiş


def test_explicit_engine_choice_is_kept(tmp_path):
    models = tmp_path / "modeller"
    _prepare_fake_llm(models)
    path = tmp_path / "ayar.json"
    config.save_settings(config.Settings(models_dir=str(models), engine="nllb"), path)  # yeni sürümde seçilmiş
    assert config.load_settings(path).engine == "nllb"
    config.save_settings(config.Settings(models_dir=str(models), engine="deepl"), path)
    assert config.load_settings(path).engine == "deepl"
    assert config.prefer_llm(config.Settings(models_dir=str(models)), None).engine == "llm"  # ayar dosyası yok


class _SamplingServer(FakeServer):
    """Tohuma göre çeviri: aynı tohum aynı sonucu verir; bazı tohumlar yinelenen sonuç üretir."""

    def __init__(self, outputs: dict[int, str], delay: float = 0.0):
        super().__init__()
        self.outputs = outputs
        self.delay = delay
        self.active = 0
        self.peak = 0

    def chat(self, prompt, *, max_tokens, extra=None):
        import time

        seed = (extra or {}).get("seed", 0) if (extra or {}).get("temperature") else 0
        with self._lock:
            self.extras.append(extra or {})
            self.active += 1
            self.peak = max(self.peak, self.active)
        time.sleep(self.delay)
        with self._lock:
            self.active -= 1
        return f'"{self.outputs.get(seed, "aynı")}"', "stop"


def test_alternatives_run_in_parallel_and_keep_seed_order():
    server = _SamplingServer({0: "birinci", 1: "birinci", 2: "ikinci", 3: "üçüncü", 4: "dördüncü"}, delay=0.05)
    translator = LlmTranslator("yok", "Hy-MT3-7B-Q4_K_M.gguf", server=server, parallel=4)
    options = translator.alternatives("Hello there friend.", "en", "tr", count=3)
    assert options == ["birinci", "ikinci", "üçüncü"]  # k sırası; 1. tohum yineleme olarak elendi
    assert server.peak > 1  # denemeler aynı anda gitti
    assert len(server.extras) == 4  # tek tur yetti


def test_alternatives_single_option_asks_once_then_retries():
    server = _SamplingServer({0: "tek"})
    translator = LlmTranslator("yok", "Hy-MT3-7B-Q4_K_M.gguf", server=server, parallel=4)
    assert translator.alternatives("Hello there friend.", "en", "tr", count=1) == ["tek"]
    assert len(server.extras) == 1  # Yeniden çevir: yalnızca deterministik istek

    # Yinelemeler yeni tur ister: 0–2 tohumları aynı sonucu verir, 3. tohum farklı.
    server = _SamplingServer({0: "bir", 1: "bir", 2: "bir", 3: "iki"})
    translator = LlmTranslator("yok", "Hy-MT3-7B-Q4_K_M.gguf", server=server, parallel=2)
    assert translator.alternatives("Hello there friend.", "en", "tr", count=2) == ["bir", "iki"]
    seeds = [e.get("seed", 0) for e in server.extras]
    assert sorted(seeds[:2]) == [0, 1] and seeds[2:] == [2, 3]  # turlar: (0, 1) birlikte, sonra 2, sonra 3
