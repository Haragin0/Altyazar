"""Boşluksuz dillerde (Japonca, Çince, Tayca) ifade sınırları ve satır başı/sonu kuralları (kinsoku).

Whisper bu dillerde metni çoğu kez tek karakterlik parçalar halinde verir; parçaların her arasından
bölmek サ|テラ, 思|いやり gibi kelime ortası kırılmalara yol açar. İfade (bunsetsu) sınırları BudouX ile
bulunur (Google, Apache-2.0; küçük, saf Python modelleri). BudouX yoksa ya da dil desteklenmiyorsa
eski davranışa (her yerden bölünebilir) dönülür.

Japonca konuşma tanıma çıktısında çoğu zaman 。 bulunmaz; cümle sonu, ifade sınırındaki duraklama ve
cümle sonu biçimlerinden (よ, ね, です, ました…) çıkarılır.
"""

from __future__ import annotations

import functools
import logging
import re

from . import languages
from .models import Word

log = logging.getLogger(__name__)

# BudouX modeli: dilin yazı sistemine göre
_BUDOUX_BY_SCRIPT = {"jpan": "ja", "hans": "zh-hans", "hant": "zh-hant", "thai": "th"}

# Satır bu karakterlerle başlamaz (küçük kana, uzatma, kapanış ve cümle içi noktalama).
NO_LINE_START = set("ぁぃぅぇぉっゃゅょゎゕゖァィゥェォッャュョヮヵヶㇰㇱㇲㇳㇴㇵㇶㇷㇸㇹㇺㇻㇼㇽㇾㇿー"
                    "ゝゞヽヾ々〻・、。，．,.！？!?…‥：；:;」』）)］]｝}〉》】〕”’〟％%")
# Satır bu karakterlerle bitmez (açılış parantezi ve tırnağı).
NO_LINE_END = set("「『（(［[｛{〈《【〔“‘〝")

# Cümle sonunu düşündüren Japonca sonlar (duraklamayla birlikte kullanılır).
_JA_FINAL = re.compile(
    r"(よ|ね|な|ぞ|ぜ|さ|わ|か|の|だ|た|です|ます|でした|ました|ません|ない|だろう?|でしょう?|じゃん|っす|"
    r"かな|かしら|もん|もの|って|ってば|けど|から|のに|ろ|れ|え|ぇ|ー|っ|ん)$"
)
PAUSE_BREAK = 0.3  # bu kadar duraklama (sn) kelime içinde olmaz; ifade sınırı sayılır


def budoux_model(lang: str | None) -> str | None:
    info = languages.get(lang) if lang else None
    if info is None or not info.no_space:
        return None
    return _BUDOUX_BY_SCRIPT.get(info.script or "")


@functools.lru_cache(maxsize=None)
def _parser(model: str):
    try:
        import budoux
    except ImportError:
        log.info("budoux yüklü değil; boşluksuz dillerde ifade sınırları kullanılamıyor")
        return None
    loaders = {
        "ja": budoux.load_default_japanese_parser,
        "zh-hans": budoux.load_default_simplified_chinese_parser,
        "zh-hant": budoux.load_default_traditional_chinese_parser,
        "th": getattr(budoux, "load_default_thai_parser", None),
    }
    loader = loaders.get(model)
    return loader() if loader else None


def available(lang: str | None) -> bool:
    model = budoux_model(lang)
    return model is not None and _parser(model) is not None


def split_phrases(text: str, lang: str | None) -> list[str]:
    """Metni ifadelere böler; desteklenmiyorsa karakterlere (eski davranış)."""
    model = budoux_model(lang)
    parser = _parser(model) if model else None
    if parser is None or not text:
        return list(text)
    phrases: list[str] = []
    for chunk in re.split(r"(\s+)", text):  # boşluklar her zaman sınırdır
        if not chunk:
            continue
        if chunk.isspace():
            if phrases:
                phrases[-1] += chunk
            continue
        phrases += parser.parse(chunk)
    return _apply_kinsoku(phrases)


def _apply_kinsoku(phrases: list[str]) -> list[str]:
    """Satır başına gelemeyen karakterle başlayan ifadeyi öncekine, açılışla biteni sonrakine yapıştırır."""
    out: list[str] = []
    for ph in phrases:
        if out and (ph[0] in NO_LINE_START or out[-1].rstrip()[-1:] in NO_LINE_END):
            out[-1] += ph
        else:
            out.append(ph)
    return out


def break_offsets(text: str, lang: str | None) -> set[int] | None:
    """Metnin bölünebileceği karakter konumları (0 < k < len); None: her yerden bölünebilir."""
    if not available(lang):
        return None
    offsets, pos = set(), 0
    for ph in split_phrases(text, lang)[:-1]:
        pos += len(ph)
        offsets.add(pos)
    return offsets


def kinsoku_ok(text: str, k: int) -> bool:
    """text[:k] | text[k:] kırılması satır başı/sonu kurallarına uyuyor mu."""
    if k <= 0 or k >= len(text):
        return True
    return text[k] not in NO_LINE_START and text[k - 1] not in NO_LINE_END


def word_breaks(words: list[Word], lang: str | None) -> list[bool]:
    """breaks[k]: k. parçadan önce (words[:k] | words[k:]) bölmek uygun mu. breaks[0] her zaman True.

    İfade sınırına düşen parça başları uygundur; boşlukla, noktalamadan ya da belirgin bir duraklamadan
    (PAUSE_BREAK) sonra başlayan parçalar da. Metin duraklamalardan bölünerek çözümlenir: BudouX
    noktalamasız metinde iki cümleyi (…ことだよでも…) tek ifade sayabiliyor.
    """
    n = len(words)
    if n == 0:
        return []
    result = [True] * n
    if not available(lang):
        return result
    text = "".join(w.text for w in words)
    pauses = {k for k in range(1, n) if words[k].start - words[k - 1].end >= PAUSE_BREAK}
    offsets: set[int] = set()
    pos = chunk_start = 0
    starts = []
    for k, w in enumerate(words):
        starts.append(pos)
        if k in pauses:
            offsets |= {chunk_start + o for o in break_offsets(text[chunk_start:pos], lang) or ()}
            offsets.add(pos)
            chunk_start = pos
        pos += len(w.text)
    offsets |= {chunk_start + o for o in break_offsets(text[chunk_start:], lang) or ()}
    for k in range(1, n):
        prev, pos = words[k - 1].text, starts[k]
        natural = (words[k].text[:1].isspace() or prev[-1:].isspace() or prev[-1:] in "、。，．！？!?…‥")
        result[k] = (natural or pos in offsets) and kinsoku_ok(text, pos)
    return result


def _script(ch: str) -> str:
    if "\u3041" <= ch <= "\u309f":
        return "hira"
    if "\u30a1" <= ch <= "\u30fa" or "\uff66" <= ch <= "\uff9f":
        return "kata"
    if "\u4e00" <= ch <= "\u9fff" or ch in "々〆":
        return "kanji"
    return "other"


def _script_changes(text: str) -> set[int]:
    """Hiragana, katakana ve kanji arasındaki geçiş konumları (uzatma ve küçük kana geçiş sayılmaz)."""
    changes = set()
    for k in range(1, len(text)):
        a, b = _script(text[k - 1]), _script(text[k])
        # kanji → hiragana çoğu kez aynı kelimedir (思い, 見て: okurigana); geçiş sayılmaz
        if a != b and "other" not in (a, b) and (a, b) != ("kanji", "hira") and text[k] not in NO_LINE_START:
            changes.add(k)
    return changes


def retime_orphans(words: list[Word], lang: str | None, max_orphan: int = 2) -> list[Word]:
    """Duraklamadan önceye düşmüş ifade başlarını duraklamanın sonrasına taşır.

    Whisper'ın kelime zamanlaması, duraklamadan sonra gelen ifadenin ilk (tek karakterlik) parçasını
    çoğu kez önceki konuşmaya yapıştırır: "違うなユ … リウス". Duraklama böylece kelimenin içine düşer ve
    altyazı ユ|リウス diye bölünür. Duraklama bir ifade sınırında değilse ama 1–2 parça öncesinde bir
    ifade başlıyorsa, o parçalar duraklamanın sonuna, sonraki parçanın hemen önüne alınır. Kelimenin
    içinde gerçekten duraklanmışsa da ("思 … いやり") baş parça kelimenin geri kalanıyla birleşir.
    Değişen parçalar kopyalanır; girdi listesi değişmez.
    """
    n = len(words)
    if n < 3 or not available(lang):
        return words
    text = "".join(w.text for w in words)
    # Aday ifade başları: BudouX sınırları ve yazı sistemi değişimleri (BudouX "エキドナひとまず"yı
    # tek ifade sayabiliyor; katakana → hiragana geçişi orada da bir kelime başıdır).
    offsets = (break_offsets(text, lang) or set()) | _script_changes(text)
    starts, pos = [], 0
    for w in words:
        starts.append(pos + len(w.text) - len(w.text.lstrip()))  # " 期" parçasının başı 期'dir
        pos += len(w.text)
    out = list(words)
    for k in range(2, n):
        gap = out[k].start - out[k - 1].end
        if gap < PAUSE_BREAK or starts[k] in offsets:
            continue
        for j in range(k - 1, max(0, k - max_orphan) - 1, -1):
            if starts[j] in offsets:
                shift = out[k].start - out[k - 1].end
                for m in range(j, k):
                    w = out[m]
                    out[m] = Word(w.start + shift, w.end + shift, w.text, w.prob)
                break
    return out


def likely_sentence_end(text: str, gap: float, *, final_gap: float = 0.45, plain_gap: float = 1.0) -> bool:
    """Noktalaması olmayan Japonca metinde, ardından gelen duraklamaya göre cümle bitti mi."""
    t = text.rstrip()
    if not t:
        return False
    if gap >= plain_gap:
        return True
    return gap >= final_gap and bool(_JA_FINAL.search(t))


def infers_sentences(lang: str | None) -> bool:
    """Cümle sonu çıkarımı yapılan diller (noktalamasız konuşma tanıma çıktısı veren boşluksuz diller)."""
    return budoux_model(lang) == "ja"
