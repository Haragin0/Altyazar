from __future__ import annotations

import pytest

from otoaltyazi import config
from otoaltyazi.cli import apply_overrides, build_parser
from otoaltyazi.translate.nllb import folder_for, size_of


def _settings_after(*argv: str) -> config.Settings:
    settings = config.Settings()
    apply_overrides(settings, build_parser().parse_args(list(argv)))
    return settings


def test_defaults_chosen_by_measurement():
    s = config.Settings()
    assert (s.whisper_model, s.whisper_batched, s.snap_to_speech) == ("large-v3", True, True)
    assert s.nllb_model == "nllb-200-distilled-1.3B"
    assert s.deepl_model == "prefer_quality_optimized" and s.use_media_info
    assert s.level_quiet_speech
    assert build_parser().parse_args(["bench", "--no-level"]).no_level


def test_old_default_turbo_migrates_once():
    assert config.Settings.from_dict({"whisper_model": "large-v3-turbo"}).whisper_model == "large-v3"
    # Yeni sürümde kaydedilmiş ayar (whisper_batched var) kullanıcının bilinçli seçimidir.
    chosen = config.Settings.from_dict({"whisper_model": "large-v3-turbo", "whisper_batched": True})
    assert chosen.whisper_model == "large-v3-turbo"
    assert config.Settings.from_dict({"whisper_model": "medium"}).whisper_model == "medium"


def test_batched_and_sequential_flags():
    assert _settings_after("transcribe", "v.mp4", "--sequential").whisper_batched is False
    assert _settings_after("transcribe", "v.mp4", "--batched").whisper_batched is True
    assert _settings_after("transcribe", "v.mp4").whisper_batched is True  # varsayılan değişmez
    with pytest.raises(SystemExit):
        build_parser().parse_args(["transcribe", "v.mp4", "--batched", "--sequential"])


def test_nllb_model_flag_validated():
    assert _settings_after("translate", "--project", "p.json", "--nllb-model", "nllb-200-3.3B").nllb_model \
        == "nllb-200-3.3B"
    with pytest.raises(ValueError, match="Bilinmeyen NLLB"):
        _settings_after("translate", "--project", "p.json", "--nllb-model", "nllb-9B")
    assert folder_for("3.3B") == "nllb-200-3.3B" and folder_for("1.3B") == "nllb-200-distilled-1.3B"
    assert size_of("nllb-200-distilled-600M") == "600M"


def test_transcribe_keep_from_and_bench_options():
    args = build_parser().parse_args(["transcribe", "v.mp4", "--keep-from", "eski.altyazi.json"])
    assert args.keep_from == "eski.altyazi.json"
    bench = build_parser().parse_args(["bench", "--items", "fleurs-tr", "--no-translate", "--cache", "--no-snap",
                                       "--label", "deneme", "--whisper", "large-v3-turbo"])
    assert (bench.items, bench.no_translate, bench.cache, bench.no_snap, bench.label) == (
        "fleurs-tr", True, True, True, "deneme")
    settings = _settings_after("bench", "--sequential", "--nllb-model", "nllb-200-3.3B")
    assert (settings.whisper_batched, settings.nllb_model) == (False, "nllb-200-3.3B")
