"""Hazır altyazılar: dosyadan okuma, dil tahmini, indirirken alma, transkript yerine kullanma, pencere."""

from __future__ import annotations

from pathlib import Path

import pytest

from otoaltyazi import cli, config, download, importsub, pipeline
from otoaltyazi.models import Cue, Project

SRT = """1
00:00:01,000 --> 00:00:02,500
Merhaba,
dünya.

2
00:00:03,000 --> 00:00:04,000
İkinci satır.

3
00:00:05,000 --> 00:00:05,000
Süresiz satır alınmaz.
"""

ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,60,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,3,0,2,10,10,10,1
Style: Sign,Arial,60,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,3,0,8,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:04.00,0:00:05.00,Default,,0,0,0,,{\\i1}こんにちは{\\i0}\\N世界
Dialogue: 1,0:00:04.00,0:00:05.00,Default,,0,0,0,,{\\i1}こんにちは{\\i0}\\N世界
Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,おはよう
Dialogue: 0,0:00:01.00,0:00:03.00,Sign,,0,0,0,,{\\pos(100,100)}駅
Comment: 0,0:00:02.00,0:00:03.00,Default,,0,0,0,,not
Dialogue: 0,0:00:06.00,0:00:07.00,Default,,0,0,0,,Çeviri: Biri
"""


def test_reads_srt_and_joins_lines(tmp_path):
    path = tmp_path / "video.srt"
    path.write_text(SRT, encoding="utf-8")
    cues = importsub.read_cues(path, "tr")
    assert [(c.start, c.end, c.text) for c in cues] == [(1.0, 2.5, "Merhaba, dünya."), (3.0, 4.0, "İkinci satır.")]
    assert all(not c.words for c in cues)


def test_reads_ass_without_signs_duplicates_and_comments(tmp_path):
    path = tmp_path / "bolum.ass"
    path.write_text(ASS, encoding="utf-8")
    cues = importsub.read_cues(path, "ja")
    assert [c.text for c in cues] == ["おはよう", "こんにちは世界"]  # Japoncada satırlar boşluksuz birleşir
    assert importsub.guess_language(path, cues) == "ja"


@pytest.mark.parametrize("encoding", ["cp1254", "utf-16", "utf-8-sig"])
def test_reads_other_encodings(tmp_path, encoding):
    path = tmp_path / "eski.srt"
    path.write_bytes(SRT.encode(encoding))
    cues = importsub.read_cues(path)
    assert cues[1].text == "İkinci satır."
    assert importsub.guess_language(path, cues * 3) == "tr"


def test_language_from_name_and_codes():
    assert importsub.language_from_name("Video [abc].en-US.vtt") == "en"
    assert importsub.language_from_name("bolum.ja.srt") == "ja"
    assert importsub.language_from_name("bolum.srt") is None
    assert importsub.normalize_language("zh-Hans") == "zh"
    assert importsub.normalize_language("xx") is None
    latin = [Cue(0, 1, "Hello there, how are you doing today?")] * 5
    assert importsub.guess_language("a.srt", latin) is None  # Latin harfli dil ayırt edilemez


def test_bad_files(tmp_path):
    with pytest.raises(importsub.SubtitleImportError):
        importsub.read_cues(tmp_path / "x.txt")
    empty = tmp_path / "bos.srt"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(importsub.SubtitleImportError, match="konuşma satırı"):
        importsub.project_from_subtitles(tmp_path / "yok.mp4", empty, "en")


def test_project_keeps_glossary_and_info(tmp_path):
    sub = tmp_path / "v.srt"
    sub.write_text(SRT, encoding="utf-8")
    previous = Project(glossary={"en": {"Rem": "Rem"}}, source_url="https://x/y")
    project = importsub.project_from_subtitles(tmp_path / "v.mp4", sub, "tr", previous)
    assert project.language == "tr" and len(project.cues) == 2
    assert project.glossary == {"en": {"Rem": "Rem"}} and project.source_url == "https://x/y"
    assert project.duration == 4.0  # medya okunamadı: son satırın sonu
    assert project.whisper_model == "altyazı: v.srt"


# --- İndirirken alma ---------------------------------------------------------------------------


def test_pick_subtitle():
    subs = {"live_chat": [], "en-GB": [], "en": [], "ja": [], "tr": []}
    assert download.pick_subtitle(subs, "en") == "en"
    assert download.pick_subtitle({"en-US": [], "en-GB": []}, "en") == "en-GB"
    assert download.pick_subtitle(subs, "ja") == "ja"
    assert download.pick_subtitle(subs, "de") is None
    assert download.pick_subtitle(subs, None) is None
    assert download.pick_subtitle({"zh-Hans": []}, "zh") == "zh-Hans"


class FakeYDL:
    """yt-dlp yerine: bilgiyi verir, istenen altyazıyı ve videoyu 'indirir'."""

    instances: list = []
    info: dict = {}

    def __init__(self, params):
        self.params = dict(params)
        self.processed = None
        FakeYDL.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=True):
        assert not download  # altyazı istenince önce yalnızca bilgi alınır
        return dict(FakeYDL.info)

    def sanitize_info(self, info):
        return info

    def process_ie_result(self, info, download=True):
        out = Path(self.params["outtmpl"].replace("%(title).80B [%(id)s].%(ext)s", "Video [abc].mp4"))
        out.write_bytes(b"video")
        info = dict(info, requested_downloads=[{"filepath": str(out)}])
        if self.params.get("writesubtitles"):
            key = self.params["subtitleslangs"][0].replace("\\", "")
            sub = out.with_name(f"Video [abc].{key}.vtt")
            sub.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello there.\n", encoding="utf-8")
            info["requested_subtitles"] = {key: {"filepath": str(sub)}}
        self.processed = info
        return info


@pytest.fixture
def fake_ydl(monkeypatch):
    import yt_dlp

    FakeYDL.instances = []
    FakeYDL.info = {"id": "abc", "title": "Video", "language": "en", "webpage_url": "https://example.com/v",
                    "subtitles": {"en-US": [{"ext": "vtt"}], "de": [{"ext": "vtt"}], "live_chat": []},
                    "automatic_captions": {"en": [{"ext": "vtt"}]}}
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    return FakeYDL


def test_download_fetches_human_subtitle_in_video_language(tmp_path, fake_ydl):
    path = download.download("https://example.com/v", tmp_path, subtitle_lang="auto")
    ydl = fake_ydl.instances[-1]
    assert ydl.params["writesubtitles"] and ydl.params["subtitleslangs"] == ["en\\-US"]
    assert not ydl.params.get("writeautomaticsub")
    info = download.load_media_info(path)
    assert info["subtitle"] == {"lang": "en", "file": "Video [abc].en-US.vtt", "key": "en-US"}
    found = download.existing_subtitle(path, info)
    assert found == (path.with_name("Video [abc].en-US.vtt"), "en")
    assert download.existing_subtitle(path, info, "ja") is None  # seçilen kaynak dil başka


def test_download_without_matching_subtitle(tmp_path, fake_ydl):
    fake_ydl.info["language"] = "ja"
    path = download.download("https://example.com/v", tmp_path, subtitle_lang="auto")
    assert not fake_ydl.instances[-1].params.get("writesubtitles")
    assert "subtitle" not in download.load_media_info(path)


# --- Transkript yerine kullanma ----------------------------------------------------------------


def _media_with_subtitle(tmp_path) -> Path:
    media = tmp_path / "Video [abc].mp4"
    media.write_bytes(b"video")
    sub = tmp_path / "Video [abc].en.vtt"
    sub.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello there.\n\n"
                   "00:00:03.000 --> 00:00:04.000\nGeneral Kenobi.\n", encoding="utf-8")
    download.save_media_info(media, {"title": "Video", "url": "https://example.com/v",
                                     "subtitle": {"lang": "en", "file": sub.name, "key": "en"}})
    return media


def test_transcribe_uses_existing_subtitle(tmp_path, monkeypatch):
    media = _media_with_subtitle(tmp_path)

    def no_asr(*a, **k):
        raise AssertionError("konuşma tanıma çalışmamalı")

    monkeypatch.setattr(pipeline, "_transcribe", no_asr)
    messages = []
    project = pipeline.transcribe_media(media, config.Settings(), lambda s, f, m: messages.append(m))
    assert [c.text for c in project.cues] == ["Hello there.", "General Kenobi."]
    assert project.language == "en" and project.source_url == "https://example.com/v"
    assert "hazır İngilizce altyazısı kullanıldı" in messages[-1]


@pytest.mark.parametrize("settings", [config.Settings(use_existing_subs=False), config.Settings(source_lang="ja")])
def test_transcribes_when_subtitle_not_wanted(tmp_path, monkeypatch, settings):
    media = _media_with_subtitle(tmp_path)

    class Ran(Exception):
        pass

    def asr(*a, **k):
        raise Ran

    monkeypatch.setattr(pipeline, "_pick_model", lambda m, s, lang, p: ("model", lang))
    monkeypatch.setattr(pipeline, "_transcribe", asr)
    settings.snap_to_shots = False
    with pytest.raises(Ran):
        pipeline.transcribe_media(media, settings)


def test_download_media_passes_language(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(download, "download", lambda url, out, **kw: seen.update(kw) or tmp_path / "x.mp4")
    pipeline.download_media("https://e/v", config.Settings(download_dir=str(tmp_path)))
    assert seen["subtitle_lang"] == "auto"
    pipeline.download_media("https://e/v", config.Settings(download_dir=str(tmp_path), source_lang="ja"))
    assert seen["subtitle_lang"] == "ja"
    pipeline.download_media("https://e/v", config.Settings(download_dir=str(tmp_path), use_existing_subs=False))
    assert seen["subtitle_lang"] is None


def test_cli_import_subs(tmp_path, capsys):
    media = tmp_path / "v.mp4"
    media.write_bytes(b"video")
    sub = tmp_path / "v.srt"
    sub.write_text(SRT, encoding="utf-8")
    out = tmp_path / "v.altyazi.json"
    assert cli.main(["import-subs", str(sub), "--media", str(media), "--project", str(out), "--lang", "tr"]) == 0
    assert "2 satır (Türkçe)" in capsys.readouterr().out
    assert [c.text for c in Project.load(out).cues] == ["Merhaba, dünya.", "İkinci satır."]
    english = tmp_path / "en.srt"
    english.write_text(SRT.replace("İkinci satır", "Second line").replace("dünya", "world"), encoding="utf-8")
    assert cli.main(["import-subs", str(english), "--media", str(media), "--project", str(out)]) != 0
    assert "--lang" in capsys.readouterr().err
    args = cli.build_parser().parse_args(["run", "https://e/v", "--no-existing-subs"])
    assert args.no_existing_subs


# --- Pencere ------------------------------------------------------------------------------------


@pytest.fixture
def window(qtbot, monkeypatch):
    from otoaltyazi.ui.main_window import MainWindow

    monkeypatch.setattr(MainWindow, "_confirm_discard", lambda self: True)
    w = MainWindow()
    qtbot.addWidget(w)
    return w


def test_window_imports_into_new_project(window, tmp_path, monkeypatch):
    media = tmp_path / "v.mp4"
    media.write_bytes(b"video")
    sub = tmp_path / "v.srt"
    sub.write_text(SRT, encoding="utf-8")
    window.set_media(str(media), offer_project=False)
    asked = []
    monkeypatch.setattr(window, "_ask_subtitle_language", lambda name, n, guess: asked.append(guess) or "tr")
    assert window.import_subtitles(sub)
    assert asked == [None]  # adında dil yok, Latin harfli ama Türkçe harf az: tahmin yok
    assert window.project is not None and window.dirty
    assert window.cue_model.rowCount() == 2 and window.project.language == "tr"
    assert window.project_path == pipeline.default_project_path(str(media), window.settings)


def test_window_import_same_language_is_undoable(window, tmp_path, monkeypatch):
    media = tmp_path / "v.mp4"
    media.write_bytes(b"video")
    project = Project(media_path=str(media), language="tr", cues=[Cue(0, 1, "Eski satır")])
    project.ensure_track("en").texts[0] = "Old line"
    path = tmp_path / "v.altyazi.json"
    project.save(path)
    window.load_project(path, ask=False)
    sub = tmp_path / "v.tr.srt"
    sub.write_text(SRT, encoding="utf-8")
    monkeypatch.setattr(window, "_ask_subtitle_language", lambda name, n, guess: guess)
    assert window.import_subtitles(sub)
    assert [c.text for c in window.project.cues] == ["Merhaba, dünya.", "İkinci satır."]
    assert window.project.translations == {}
    window.undo()
    assert [c.text for c in window.project.cues] == ["Eski satır"]
    assert window.project.translations["en"].texts == ["Old line"]


def test_window_rejects_drop_without_video(window, tmp_path, monkeypatch):
    from PySide6.QtCore import QMimeData, QUrl

    from otoaltyazi.ui import main_window

    shown = []
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a: shown.append(a[2]))
    sub = tmp_path / "v.srt"
    sub.write_text(SRT, encoding="utf-8")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(sub))])
    window._handle_mime(mime)
    assert window.project is None and "önce ait olduğu videoyu açın" in shown[0]


def test_bot_check_gets_a_clear_hint(tmp_path, monkeypatch):
    import yt_dlp

    class Blocked(FakeYDL):
        def extract_info(self, url, download=True):
            raise yt_dlp.utils.DownloadError("ERROR: [youtube] x: Sign in to confirm you’re not a bot. Use --cookies")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", Blocked)
    with pytest.raises(download.DownloadError, match="bot sandı") as err:
        download.download("https://youtu.be/x", tmp_path, subtitle_lang="auto")
    assert "Deno" not in str(err.value)


def test_web_subtitles_lose_html_entities(tmp_path):
    path = tmp_path / "v.en.vtt"
    path.write_text("WEBVTT\nKind: captions\n\n00:00:01.000 --> 00:00:02.000\n"
                    "The AI&nbsp;\nis here &amp; <i>now</i>&nbsp;&nbsp;\n", encoding="utf-8")
    assert [c.text for c in importsub.read_cues(path)] == ["The AI is here & now"]


def test_missing_page_hint_is_about_the_link(tmp_path, monkeypatch):
    import yt_dlp

    class Broken(FakeYDL):
        def extract_info(self, url, download=True):
            raise yt_dlp.utils.DownloadError("ERROR: [generic] Unable to download webpage: HTTP Error 404: Not Found")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", Broken)
    with pytest.raises(download.DownloadError, match="linki ve videonun hâlâ yayında") as found:
        download.download("https://example.com/v", tmp_path)
    assert "güncelle" not in str(found.value)
