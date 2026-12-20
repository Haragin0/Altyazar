"""Çevrimdışı çeviri: Meta NLLB-200 modeli, CTranslate2 ile (GPU'da int8_float16)."""

from __future__ import annotations

import logging
from pathlib import Path

from .. import config, gpu, languages
from .base import FractionFn, TranslationError, split_sentences

log = logging.getLogger(__name__)

NLLB_MODELS = {
    "nllb-200-distilled-1.3B": "facebook/nllb-200-distilled-1.3B",
    "nllb-200-3.3B": "facebook/nllb-200-3.3B",
    "nllb-200-distilled-600M": "facebook/nllb-200-distilled-600M",
}


def folder_for(size: str) -> str:
    """Dönüştürme betiğinin boyut adından ('1.3B', '3.3B', '600M') model klasörünün adını verir."""
    return next(name for name in NLLB_MODELS if name.endswith("-" + size))


def size_of(folder: str) -> str:
    """Model klasörü adından boyut adı: 'nllb-200-3.3B' → '3.3B'."""
    return folder.rsplit("-", 1)[-1]

PREPARE_HINT = (
    "NLLB çeviri modeli hazır değil. Araçlar → 'NLLB çeviri modelini hazırla' menüsünü kullanın ya da "
    "şu komutu çalıştırın: " + config.script_command("nllb_donustur.py")
)


def model_ready(model_dir: Path) -> bool:
    return (model_dir / "model.bin").is_file() and (model_dir / "tokenizer.json").is_file()


def nllb_code(lang: str) -> str:
    info = languages.get(lang)
    if not info or not info.nllb:
        raise TranslationError(f"NLLB bu dili desteklemiyor: {languages.name_of(lang)}")
    return info.nllb


class NllbTranslator:
    name = "nllb"

    def __init__(self, model_dir: str | Path, device: str = "auto", beam_size: int = 4, batch_size: int = 24):
        model_dir = Path(model_dir)
        if not model_ready(model_dir):
            raise TranslationError(PREPARE_HINT)
        gpu.setup_cuda_dll_paths()
        import ctranslate2
        from tokenizers import Tokenizer

        dev, _ = gpu.pick_device(device)
        try:
            self._translator = ctranslate2.Translator(
                str(model_dir), device=dev, compute_type="int8_float16" if dev == "cuda" else "int8"
            )
        except Exception as exc:
            if dev != "cuda":
                raise
            log.warning("NLLB GPU'da yüklenemedi (%s); CPU'ya geçiliyor.", exc)
            dev = "cpu"
            self._translator = ctranslate2.Translator(str(model_dir), device="cpu", compute_type="int8")
        self.device = dev
        self._tok = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self.model_id = model_dir.name
        self.beam_size = beam_size
        self.batch_size = batch_size

    def _encode(self, sentence: str, src_code: str) -> list[str]:
        tokens = self._tok.encode(sentence, add_special_tokens=False).tokens
        return [src_code, *tokens[:400], "</s>"]

    def _decode(self, tokens: list[str], tgt_code: str) -> str:
        if tokens and tokens[0] == tgt_code:
            tokens = tokens[1:]
        ids = [self._tok.token_to_id(t) for t in tokens]
        return self._tok.decode([i for i in ids if i is not None], skip_special_tokens=True).strip()

    def alternatives(self, text: str, src: str, tgt: str, count: int = 3, before=(), after=()) -> list[str]:
        """Bir birim için farklı çeviriler (ışın aramasının en iyi adayları); ilki en olası olanı.

        Işın adayları çoğu zaman yalnızca noktalamada ayrışır; bu yüzden fazladan aday istenir ve
        harfleri aynı olanlar elenir. Birden çok cümlede k. seçenek, her cümlenin k. adayından oluşur.
        """
        src_code, tgt_code = nllb_code(src), nllb_code(tgt)
        sentences = split_sentences(text, languages.is_no_space(src)) or [text]
        wanted = max(count * 3, count)
        batch = [self._encode(s, src_code) for s in sentences]
        results = self._translator.translate_batch(
            batch, target_prefix=[[tgt_code]] * len(batch), beam_size=max(self.beam_size, wanted),
            num_hypotheses=wanted, max_decoding_length=min(512, int(max(len(x) for x in batch) * 2.5) + 10),
            repetition_penalty=1.1,
        )
        per_sentence = []
        for result in results:
            hyps, seen = [], set()
            for tokens in result.hypotheses:
                out = self._decode(tokens, tgt_code)
                key = "".join(ch for ch in out.casefold() if ch.isalnum())
                if out and key not in seen:
                    seen.add(key)
                    hyps.append(out)
            per_sentence.append(hyps or [""])
        joiner = "" if languages.is_no_space(tgt) else " "
        options: list[str] = []
        for k in range(max(len(h) for h in per_sentence)):
            option = joiner.join(h[min(k, len(h) - 1)] for h in per_sentence).strip()
            if option and option not in options:
                options.append(option)
            if len(options) >= count:
                break
        return options

    def translate(self, texts: list[str], src: str, tgt: str, progress: FractionFn | None = None) -> list[str]:
        src_code, tgt_code = nllb_code(src), nllb_code(tgt)
        src_no_space = languages.is_no_space(src)
        sentences: list[str] = []
        owners: list[int] = []
        for idx, text in enumerate(texts):
            for sentence in split_sentences(text, src_no_space):
                sentences.append(sentence)
                owners.append(idx)

        outputs = [""] * len(sentences)
        # Benzer uzunluktaki cümleleri birlikte işlemek GPU'yu daha verimli kullanır.
        order = sorted(range(len(sentences)), key=lambda i: len(sentences[i]))
        done = 0
        for b in range(0, len(order), self.batch_size):
            ids = order[b : b + self.batch_size]
            batch = [self._encode(sentences[i], src_code) for i in ids]
            longest = max(len(x) for x in batch)
            results = self._translator.translate_batch(
                batch,
                target_prefix=[[tgt_code]] * len(batch),
                beam_size=self.beam_size,
                max_decoding_length=min(512, int(longest * 2.5) + 10),
                repetition_penalty=1.1,
            )
            for i, result in zip(ids, results):
                outputs[i] = self._decode(result.hypotheses[0], tgt_code)
            done += len(ids)
            if progress:
                progress(done / len(order))

        joiner = "" if languages.is_no_space(tgt) else " "
        grouped: list[list[str]] = [[] for _ in texts]
        for i, out in enumerate(outputs):
            if out:
                grouped[owners[i]].append(out)
        if progress and not sentences:
            progress(1.0)
        return [joiner.join(parts) for parts in grouped]
