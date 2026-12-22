import importlib.util
from pathlib import Path

import pytest

PACKAGE_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "package_remote_script.py"


@pytest.fixture(scope="module")
def packager():
    spec = importlib.util.spec_from_file_location("package_remote_script", PACKAGE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("version,channel", [
    ("0.5.0-beta", "dev"),
    ("0.5.0-beta.2", "dev"),
    ("1.0.0-alpha.1", "dev"),
    ("0.5.0", "main"),
    ("10.12.7", "main"),
])
def test_valid_version_for_channel(packager, version, channel):
    expected = channel == "dev"
    assert packager.release_is_prerelease(version, channel) is expected


@pytest.mark.parametrize("version,channel", [
    ("0.5.0", "dev"),
    ("0.5.0-beta", "main"),
    ("0.5.0-beta.2", "main"),
    ("0.5.0-alpha.1", "main"),
    ("v0.5.0", "main"),
    ("0.5", "dev"),
    ("01.0.0", "main"),
    ("0.5.0-beta..2", "dev"),
    ("0.5.0+build.7", "main"),
    ("0.5.0-beta", "release"),
])
def test_invalid_version_for_channel_is_rejected(packager, version, channel):
    with pytest.raises(ValueError):
        packager.release_is_prerelease(version, channel)


def test_cli_exits_non_zero_with_message_for_wrong_channel(packager, monkeypatch, capsys):
    monkeypatch.setattr(packager, "read_version", lambda root=None: "0.5.0")
    assert packager.main(["--check-channel", "dev"]) == 1
    assert "Release channel check failed" in capsys.readouterr().err


def test_cli_prints_prerelease_flag_for_valid_channel(packager, monkeypatch, capsys):
    monkeypatch.setattr(packager, "read_version", lambda root=None: "0.5.0-beta")
    assert packager.main(["--check-channel", "dev"]) == 0
    assert capsys.readouterr().out == "true\n"
