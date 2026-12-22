from pathlib import Path

from otoaltyazi import config

def test_default_output_is_user_documents_and_empty_legacy_value_migrates(tmp_path, monkeypatch):
    monkeypatch.setattr(config.Path, "home", lambda: tmp_path)
    expected = tmp_path / "Documents" / "Altyazar"
    assert config.Settings().resolved_output_dir() == expected
    assert config.Settings.from_dict({"output_dir": ""}).resolved_output_dir() == expected


def test_pipeline_output_does_not_follow_readonly_source_folder(tmp_path):
    from otoaltyazi.pipeline import output_dir_for, default_project_path

    source = tmp_path / "protected" / "video.mp4"
    settings = config.Settings(output_dir="")
    expected = config.default_output_dir()
    assert output_dir_for(source, settings) == expected
    assert default_project_path(source, settings) == expected / "video.altyazi.json"
