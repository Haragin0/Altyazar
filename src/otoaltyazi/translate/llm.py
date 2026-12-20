"""Çevrimdışı çeviri: yerel büyük dil modeli (GGUF), llama.cpp'nin llama-server programıyla.

Model ayrı bir süreçte, yalnızca 127.0.0.1'den erişilebilen bir sunucu olarak çalışır; uygulama
kapanınca ya da işçi süreci öldürülünce (Windows iş nesnesi) sunucu da kapanır.

Çeviri, ardışık birimlerden oluşan bloklarla yapılır: model satırları birbirinin bağlamı olarak görür
ve "[1] …", "[2] …" biçiminde numaralı satırlar döndürür. Yanıt sıkı biçimde ayrıştırılır; sayı,
sıra ya da uzunluk tutmazsa blok, komşu birimler bağlam olarak verilip birim birim yeniden çevrilir.
Proje sözlüğü ve (açıksa) video başlığı/açıklaması isteme eklenir. Çözümleme deterministiktir
(sıcaklık 0, sabit tohum).
"""

from __future__ import annotations

import atexit
import hashlib
import json
import logging
import os
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .. import config, gpu, languages
from ..glossary import clean_entries, contains_term, entries_hash
from .base import FractionFn, TranslationError

log = logging.getLogger(__name__)

# llama.cpp'nin resmi Windows CUDA derlemesi (scripts/llm_hazirla.py indirir ve özetini doğrular).
LLAMA_BUILD = "b13129"
LLAMA_ZIP = f"llama-{LLAMA_BUILD}-bin-win-cuda-12.4-x64.zip"
LLAMA_SHA256 = "344a852a83e41abe3fac329829cabab2e61c4117bcf5501246e105e80a326cdf"

# İstem ya da ayrıştırma değişince artırılır; önbellekteki eski çeviriler yeniden kullanılmaz.
PROMPT_VERSION = 1


@dataclass(frozen=True)
class LlmModel:
    repo: str
    filename: str
    size: str
    license: str
    family: str  # isteğe eklenecek modele özgü seçenekler için
    note: str


LLM_MODELS: dict[str, LlmModel] = {
    "Hy-MT3-7B-Q4_K_M.gguf": LlmModel(
        "tencent/Hy-MT3-7B-GGUF", "Hy-MT3-7B-Q4_K_M.gguf", "5,2 GB", "Apache-2.0", "hymt",
        "Tencent Hy-MT3, çeviriye özel (102 dil)",
    ),
    "Qwen3.5-9B-Q4_K_M.gguf": LlmModel(
        "unsloth/Qwen3.5-9B-GGUF", "Qwen3.5-9B-Q4_K_M.gguf", "5,7 GB", "Apache-2.0", "qwen",
        "Alibaba Qwen3.5, genel amaçlı (201 dil)",
    ),
}
DEFAULT_MODEL = "Hy-MT3-7B-Q4_K_M.gguf"

PREPARE_HINT = (
    "Yerel dil modeli hazır değil. Araçlar → 'Yerel dil modelini hazırla' menüsünü kullanın ya da "
    "şu komutu çalıştırın: " + config.script_command("llm_hazirla.py")
)

CONTEXT_CHARS = 1200  # istemdeki video bilgisi
BLOCK_UNITS = 8
BLOCK_CHARS = 900
NEIGHBORS_BEFORE = 2
NEIGHBORS_AFTER = 1
SLOT_CTX = 2048  # istek başına bağlam: 8 birimlik blok istemi + yanıtı rahatça sığar

# İstemde dil adları İngilizce verilir; modeller en iyi bunu anlar.
ENGLISH_NAMES = {
    "tr": "Turkish", "en": "English", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian",
    "pt": "Portuguese", "nl": "Dutch", "ru": "Russian", "uk": "Ukrainian", "pl": "Polish", "cs": "Czech",
    "sk": "Slovak", "sl": "Slovenian", "hu": "Hungarian", "ro": "Romanian", "bg": "Bulgarian", "el": "Greek",
    "sv": "Swedish", "da": "Danish", "no": "Norwegian", "fi": "Finnish", "et": "Estonian", "lv": "Latvian",
    "lt": "Lithuanian", "id": "Indonesian", "vi": "Vietnamese", "ar": "Arabic", "he": "Hebrew",
    "zh": "Simplified Chinese", "zh-TW": "Traditional Chinese", "ja": "Japanese", "ko": "Korean",
    "th": "Thai", "az": "Azerbaijani", "fa": "Persian", "ur": "Urdu", "ps": "Pashto", "hi": "Hindi",
    "bn": "Bengali", "pa": "Punjabi", "ta": "Tamil", "te": "Telugu", "ne": "Nepali", "si": "Sinhala",
    "ms": "Malay", "tl": "Tagalog", "kk": "Kazakh", "uz": "Uzbek", "tk": "Turkmen", "tt": "Tatar",
    "ky": "Kyrgyz", "ug": "Uyghur", "tg": "Tajik", "mn": "Mongolian", "ka": "Georgian", "hy": "Armenian",
    "ku": "Kurdish", "sq": "Albanian", "sr": "Serbian", "hr": "Croatian", "bs": "Bosnian", "mk": "Macedonian",
    "be": "Belarusian", "ca": "Catalan", "eu": "Basque", "gl": "Galician", "cy": "Welsh", "is": "Icelandic",
    "af": "Afrikaans", "sw": "Swahili", "am": "Amharic", "so": "Somali", "ha": "Hausa", "yo": "Yoruba",
    "km": "Khmer", "lo": "Lao", "my": "Burmese",
}


def english_name(code: str) -> str:
    info = languages.get(code)
    key = info.code if info else code
    return ENGLISH_NAMES.get(key, f"the language with code '{key}'")


def _short_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


# --- Dosyalar --------------------------------------------------------------------------


def server_dir(models_dir: Path) -> Path:
    return Path(models_dir) / "llama.cpp"


def server_exe(models_dir: Path) -> Path | None:
    exe = server_dir(models_dir) / ("llama-server.exe" if os.name == "nt" else "llama-server")
    return exe if exe.is_file() else None


def model_path(models_dir: Path, name: str) -> Path:
    return Path(models_dir) / "llm" / name


def model_ready(models_dir: Path, name: str) -> bool:
    return server_exe(models_dir) is not None and model_path(models_dir, name).is_file()


# --- İstem ve ayrıştırma --------------------------------------------------------------------


def glossary_lines(entries: dict[str, str], texts: list[str], src: str) -> list[str]:
    """Yalnızca bu metinlerde geçen sözlük terimleri (istem kısa ve odaklı kalsın)."""
    return [
        f"{source} translates to {target}"
        for source, target in entries.items()
        if any(contains_term(t, source, src) for t in texts)
    ]


def _header(src: str, tgt: str, glossary: list[str], context: str) -> list[str]:
    parts: list[str] = []
    if context:
        parts += ["[Background Information]", context, ""]
    if glossary:
        parts += ["Reference the following translations:", *glossary, ""]
    return parts


def build_block_prompt(
    items: list[str], src: str, tgt: str, *, before: list[str] = (), after: list[str] = (),
    glossary: list[str] = (), context: str = "",
) -> str:
    """Numaralı satırlardan oluşan blok istemi: '[1] …' biçiminde aynı sayıda satır beklenir."""
    n = len(items)
    parts = _header(src, tgt, list(glossary), context)
    parts += [
        f"Translate the numbered subtitle lines below from {english_name(src)} into {english_name(tgt)}.",
        "They are consecutive parts of one spoken transcript; use the surrounding lines as context.",
        f"Output exactly {n} lines numbered [1] to [{n}], each holding the translation of the source line "
        "with the same number. Do not merge, split, skip or reorder lines and add no explanation.",
    ]
    if before:
        parts += ["", "Preceding lines (context only, do not translate):", *before]
    parts += ["", "Lines to translate:", *(f"[{i}] {text}" for i, text in enumerate(items, 1))]
    if after:
        parts += ["", "Following lines (context only, do not translate):", *after]
    return "\n".join(parts)


def build_single_prompt(
    text: str, src: str, tgt: str, *, before: list[str] = (), after: list[str] = (),
    glossary: list[str] = (), context: str = "",
) -> str:
    parts = _header(src, tgt, list(glossary), context)
    if before or after:
        parts += ["Surrounding transcript lines (context only, do not translate):",
                  *before, "<<the text to translate>>", *after, ""]
    parts += [
        f"Translate the following text from {english_name(src)} into {english_name(tgt)}. "
        "Note that you should only output the translated result without any additional explanation:",
        "",
        text,
    ]
    return "\n".join(parts)


def build_shorten_prompt(
    source: str, current: str, src: str, tgt: str, limit: int, *, before: list[str] = (),
    after: list[str] = (), glossary: list[str] = (), context: str = "",
) -> str:
    """Okuma hızını aşan çeviriyi kısaltma istemi: kaynak ve bugünkü çeviri verilir, sınır karakter olarak."""
    parts = _header(src, tgt, list(glossary), context)
    if before or after:
        parts += ["Surrounding transcript lines (context only):", *before, "<<the subtitle below>>", *after, ""]
    parts += [
        f"You are condensing a {english_name(tgt)} subtitle so viewers can read it in time.",
        f"Original speech ({english_name(src)}): {source}",
        f"Current {english_name(tgt)} subtitle ({len(current)} characters): {current}",
        "",
        f"Rewrite the {english_name(tgt)} subtitle in at most {limit} characters. Keep the meaning, names and "
        f"tone; drop filler words, repetitions and details that are not needed. Write natural {english_name(tgt)}. "
        "Output only the new subtitle.",
    ]
    return "\n".join(parts)


_THINK = re.compile(r"<think>.*?</think>", re.S)
_NUMBERED = re.compile(r"^\s*\[(\d+)\]\s?(.*)$")


def clean_output(text: str) -> str:
    return _THINK.sub("", text or "").strip()


def plausible(source: str, translation: str) -> bool:
    """Uzunluk akla yatkın mı? Birleştirilmiş ya da yarım kalmış satırları yakalar."""
    s, t = len(source.strip()), len(translation.strip())
    if t == 0:
        return s == 0
    return t <= 3 * s + 40 and (s < 30 or t >= 0.25 * s)


def parse_block(output: str, items: list[str]) -> list[str] | None:
    """'[1] …' satırlarını sıkı biçimde ayrıştırır; sayı, sıra ya da uzunluk tutmazsa None."""
    found: list[str] = []
    for line in clean_output(output).splitlines():
        if not line.strip():
            continue
        m = _NUMBERED.match(line)
        if m is None or int(m.group(1)) != len(found) + 1:
            return None
        found.append(" ".join(m.group(2).split()))
    if len(found) != len(items):
        return None
    if not all(plausible(s, t) for s, t in zip(items, found)):
        return None
    return found


def parse_single(output: str) -> str:
    text = " ".join(clean_output(output).split())
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'«“":
        text = text[1:-1].strip()
    return text


def blocks_of(texts: list[str], max_units: int = BLOCK_UNITS, max_chars: int = BLOCK_CHARS) -> list[list[int]]:
    blocks: list[list[int]] = []
    cur: list[int] = []
    size = 0
    for i, text in enumerate(texts):
        if cur and (len(cur) >= max_units or size + len(text) > max_chars):
            blocks.append(cur)
            cur, size = [], 0
        cur.append(i)
        size += len(text)
    if cur:
        blocks.append(cur)
    return blocks


# --- Sunucu ---------------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _kill_with_parent(proc: subprocess.Popen):
    """Windows iş nesnesi: bu süreç (ör. işçi) öldürülünce sunucu da kapanır. Tutamaç döndürür."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class Io(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("Io", Io), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = Extended()
    info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = kernel32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
    ok = ok and kernel32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(int(proc._handle)))
    if not ok:
        log.debug("Sunucu iş nesnesine eklenemedi: %s", ctypes.get_last_error())
    return job


class LlamaServer:
    """llama-server sürecini başlatır, hazır olmasını bekler ve sohbet isteklerini iletir."""

    def __init__(self, exe: Path, model: Path, *, parallel: int = 4, ctx: int = SLOT_CTX,
                 cpu: bool = False, timeout: float = 300.0):
        gpu.setup_cuda_dll_paths()  # cudart/cuBLAS klasörleri PATH'e eklenir; alt süreç miras alır
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.log_path = config.log_dir() / "llama-server.log"
        cmd = [
            str(exe), "-m", str(model), "--host", "127.0.0.1", "--port", str(self.port),
            "-c", str(ctx * parallel), "-np", str(parallel), "--jinja", "--no-webui", "--reasoning", "off",
        ]
        if cpu:
            cmd += ["-ngl", "0", "--device", "none"]
        log.info("Yerel dil modeli başlatılıyor: %s", subprocess.list2cmdline(cmd))
        self._log_file = open(self.log_path, "w", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen(
            cmd, stdout=self._log_file, stderr=subprocess.STDOUT, cwd=str(exe.parent),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._job = _kill_with_parent(self.proc)
        atexit.register(self.close)
        self._wait_ready(timeout)

    def _log_tail(self, lines: int = 6) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return " | ".join(line.strip() for line in text.strip().splitlines()[-lines:])

    def _wait_ready(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                tail = self._log_tail()
                self.close()
                raise TranslationError(f"Yerel dil modeli başlatılamadı: {tail or 'süreç kapandı'}")
            try:
                with urllib.request.urlopen(self.base + "/health", timeout=2) as resp:
                    if resp.status == 200:
                        return
            except (urllib.error.URLError, OSError):
                pass
            time.sleep(0.5)
        self.close()
        raise TranslationError("Yerel dil modeli zamanında hazır olmadı.")

    def chat(self, prompt: str, *, max_tokens: int, extra: dict | None = None) -> tuple[str, str]:
        """(yanıt metni, bitiş nedeni). Deterministik: sıcaklık 0, top_k 1, sabit tohum."""
        body = {
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.0, "top_k": 1, "top_p": 1.0, "seed": 0,
            "repeat_penalty": 1.05, "max_tokens": max_tokens, "stream": False,
            **(extra or {}),
        }
        req = urllib.request.Request(
            self.base + "/v1/chat/completions", data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=600) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError) as exc:
            if self.proc.poll() is not None:
                raise TranslationError(f"Yerel dil modeli kapandı: {self._log_tail()}") from exc
            raise TranslationError(f"Yerel dil modeline ulaşılamadı: {exc}") from exc
        choice = data["choices"][0]
        return choice["message"].get("content") or "", choice.get("finish_reason") or ""

    def close(self) -> None:
        proc = getattr(self, "proc", None)
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        log_file = getattr(self, "_log_file", None)
        if log_file is not None and not log_file.closed:
            log_file.close()


# --- Çevirmen ----------------------------------------------------------------------------------


class LlmTranslator:
    name = "llm"

    def __init__(self, models_dir: str | Path, model_name: str = DEFAULT_MODEL, device: str = "auto", *,
                 parallel: int = 4, server: LlamaServer | None = None):
        models_dir = Path(models_dir)
        self.model_name = model_name
        info = LLM_MODELS.get(model_name)
        self.family = info.family if info else ("qwen" if "qwen" in model_name.lower() else "")
        self.parallel = max(1, parallel)
        self.block_units = BLOCK_UNITS  # 1: her birim ayrı istekte (komşular yine bağlam olarak verilir)
        self.block_chars = BLOCK_CHARS
        self._context = ""
        self._glossaries: dict[str, dict[str, str]] = {}
        self.stats = {"blocks": 0, "fallback_blocks": 0, "units": 0}
        if server is None:
            exe = server_exe(models_dir)
            path = model_path(models_dir, model_name)
            if exe is None or not path.is_file():
                raise TranslationError(PREPARE_HINT)
            cpu = device == "cpu" or gpu.cuda_device_count() == 0
            server = LlamaServer(exe, path, parallel=self.parallel, cpu=cpu)
        self._server = server

    # --- Seçenekler (DeepL ile aynı arayüz) ---

    @property
    def model_id(self) -> str:
        return f"{Path(self.model_name).stem}|p{PROMPT_VERSION}"

    def configure(self, context: str = "", glossary: dict[str, dict[str, str]] | None = None) -> None:
        self._context = " ".join((context or "").split())[:CONTEXT_CHARS]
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

    def close(self) -> None:
        self._server.close()

    # --- Çeviri ---

    def _extra(self) -> dict:
        if self.family == "qwen":  # düşünme modunu kapat: hızlı ve doğrudan çeviri
            return {"chat_template_kwargs": {"enable_thinking": False}}
        return {}

    def _single(self, texts: list[str], i: int, src: str, tgt: str, glossary: dict[str, str]) -> str:
        before = [t for t in texts[max(0, i - NEIGHBORS_BEFORE):i] if t]
        after = [t for t in texts[i + 1:i + 1 + NEIGHBORS_AFTER] if t]
        prompt = build_single_prompt(
            texts[i], src, tgt, before=before, after=after,
            glossary=glossary_lines(glossary, [texts[i]], src), context=self._context,
        )
        out, reason = self._server.chat(prompt, max_tokens=64 + 2 * len(texts[i]), extra=self._extra())
        result = parse_single(out)
        if reason == "length" or not plausible(texts[i], result):
            log.warning("Yerel model şüpheli çeviri döndürdü (%s): %r → %r", reason, texts[i][:60], result[:80])
        return result

    def _block(self, texts: list[str], block: list[int], src: str, tgt: str) -> list[str]:
        glossary = self._entries_for(tgt)
        items = [texts[i] for i in block]
        if len(block) == 1:
            return [self._single(texts, block[0], src, tgt, glossary)]
        first, last = block[0], block[-1]
        prompt = build_block_prompt(
            items, src, tgt,
            before=[t for t in texts[max(0, first - NEIGHBORS_BEFORE):first] if t],
            after=[t for t in texts[last + 1:last + 1 + NEIGHBORS_AFTER] if t],
            glossary=glossary_lines(glossary, items, src), context=self._context,
        )
        out, reason = self._server.chat(prompt, max_tokens=64 + 2 * sum(len(t) + 6 for t in items),
                                        extra=self._extra())
        parsed = parse_block(out, items) if reason != "length" else None
        self.stats["blocks"] += 1
        if parsed is not None:
            return parsed
        self.stats["fallback_blocks"] += 1
        log.info("Blok yanıtı satırlarla eşleşmedi (%s); %d birim tek tek çevriliyor.",
                 reason or "biçim", len(block))
        return [self._single(texts, i, src, tgt, glossary) for i in block]

    def alternatives(self, text: str, src: str, tgt: str, count: int = 3, before=(), after=()) -> list[str]:
        """Bir birim için farklı çeviriler: ilki deterministik, diğerleri farklı tohumlarla örneklenir."""
        text = " ".join(text.split())
        glossary = self._entries_for(tgt)
        prompt = build_single_prompt(
            text, src, tgt, before=[t for t in before if t], after=[t for t in after if t],
            glossary=glossary_lines(glossary, [text], src), context=self._context,
        )

        def ask(k: int) -> str:
            extra = dict(self._extra())
            if k:  # ilki deterministik; diğerleri k tohumuyla örneklenir
                extra.update(temperature=0.8, top_k=40, top_p=0.95, seed=k)
            out, _reason = self._server.chat(prompt, max_tokens=64 + 2 * len(text), extra=extra)
            return out

        # Aynı çıkanlar elenir; en çok iki kat deneme. Denemeler sunucunun paralel yuvalarına
        # turlar hâlinde dağıtılır, sonuçlar yine k sırasıyla değerlendirilir (seçim sıralı
        # denemeyle aynı). Bir turda eksik sayısının yarısı kadar fazla deneme yapılır.
        attempts = max(1, count * 2)
        options: list[str] = []
        k = 0
        with ThreadPoolExecutor(max_workers=min(self.parallel, attempts)) as pool:
            while k < attempts and len(options) < count:
                need = count - len(options)
                batch = range(k, min(attempts, k + self.parallel, k + need + need // 2))
                for out in pool.map(ask, batch):
                    result = parse_single(out)
                    if result and plausible(text, result) and result not in options:
                        options.append(result)
                    if len(options) >= count:
                        break
                k = batch.stop
        return options

    def shorten(self, source: str, current: str, src: str, tgt: str, limit: int, count: int = 3,
                before=(), after=()) -> list[str]:
        """Çevirinin kısaltılmış biçimleri: ilki deterministik, diğerleri örneklenir; aynı çıkanlar elenir."""
        source, current = " ".join(source.split()), " ".join(current.split())
        prompt = build_shorten_prompt(
            source, current, src, tgt, limit, before=[t for t in before if t], after=[t for t in after if t],
            glossary=glossary_lines(self._entries_for(tgt), [source], src), context=self._context,
        )

        def ask(k: int) -> str:
            extra = dict(self._extra())
            if k:
                extra.update(temperature=0.8, top_k=40, top_p=0.95, seed=k)
            out, _reason = self._server.chat(prompt, max_tokens=64 + 2 * len(current), extra=extra)
            return parse_single(out)

        with ThreadPoolExecutor(max_workers=max(1, min(self.parallel, count))) as pool:
            results = list(pool.map(ask, range(max(1, count))))
        return list(dict.fromkeys(r for r in results if r))

    def translate(self, texts: list[str], src: str, tgt: str, progress: FractionFn | None = None) -> list[str]:
        out = [""] * len(texts)
        todo = [i for i, t in enumerate(texts) if t.strip()]
        if not todo:
            if progress:
                progress(1.0)
            return out
        clean = [" ".join(t.split()) for t in texts]
        blocks = [[todo[j] for j in b]
                  for b in blocks_of([clean[i] for i in todo], self.block_units, self.block_chars)]
        # Bloklar komşu birimleri (önceki/sonraki) bağlam olarak tüm listeden alır.
        done = 0
        lock = threading.Lock()

        def work(block: list[int]) -> None:
            nonlocal done
            results = self._block(clean, block, src, tgt)
            with lock:
                for i, r in zip(block, results):
                    out[i] = r
                done += len(block)
                if progress:
                    progress(done / len(todo))

        with ThreadPoolExecutor(max_workers=self.parallel) as pool:
            for future in [pool.submit(work, b) for b in blocks]:
                future.result()
        self.stats["units"] += len(todo)
        return out
