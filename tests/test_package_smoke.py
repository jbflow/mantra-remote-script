import hashlib
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_SCRIPT = REPO_ROOT / "scripts" / "package_remote_script.py"
EXCLUDED_SEGMENTS = {"tests", "scripts", "docs", "dist", "__pycache__", ".pytest_cache", ".github"}


@pytest.fixture(scope="module")
def package_zip(tmp_path_factory):
    """The zip CI built (MANTRA_PACKAGE_ZIP), or a fresh build of the working tree."""
    built = os.environ.get("MANTRA_PACKAGE_ZIP")
    if built:
        return Path(built)
    out_dir = tmp_path_factory.mktemp("dist")
    subprocess.run([sys.executable, str(PACKAGE_SCRIPT), "--out-dir", str(out_dir)], check=True, cwd=REPO_ROOT)
    return next(out_dir.glob("*.zip"))


def repo_version():
    match = re.search(r"__version__\s*=\s*'([^']+)'", (REPO_ROOT / "version.py").read_text(encoding="utf-8"))
    return match.group(1)


def test_archive_contains_only_runtime_files(package_zip):
    with zipfile.ZipFile(package_zip) as archive:
        names = archive.namelist()
    assert {"Mantra/__init__.py", "Mantra/Mantra.py", "Mantra/handlers/__init__.py"} <= set(names)
    for name in names:
        parts = name.split("/")
        assert parts[0] == "Mantra", name
        assert name.endswith(".py") or (parts[1] == "vendor" and parts[-1] in {"COPYING", "LICENSE.txt"}), name
        assert not set(parts) & EXCLUDED_SEGMENTS, name

    sha_file = package_zip.with_name(package_zip.name + ".sha256")
    expected_digest, expected_name = sha_file.read_text(encoding="utf-8").split()
    assert expected_name == package_zip.name
    assert hashlib.sha256(package_zip.read_bytes()).hexdigest() == expected_digest


def test_package_bytes_do_not_depend_on_working_copy_line_endings(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("package_remote_script", PACKAGE_SCRIPT)
    packager = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(packager)

    source_root = tmp_path / "source"
    source_root.mkdir()
    (source_root / "version.py").write_bytes(b"__version__ = '0.0.0'\n")
    (source_root / "Mantra.py").write_bytes(b"x = 1\r\ny = 2\r\n")

    zip_path, _ = packager.build_package(tmp_path / "dist", root=source_root)

    with zipfile.ZipFile(zip_path) as archive:
        assert archive.read("Mantra/Mantra.py") == b"x = 1\ny = 2\n"


def test_unpacked_package_imports_with_liveapi_mock(package_zip, tmp_path):
    install_root = tmp_path / "install"
    with zipfile.ZipFile(package_zip) as archive:
        archive.extractall(install_root)

    # _Framework and ableton.v2 ship only inside Live; LiveAPI-mock provides just Live. Stub them so
    # the package's own import graph is exercised; the Live API comes from LiveAPI-mock as usual.
    check = (
        "import sys, types\n"
        "def stub(name, **attrs):\n"
        "    module = types.ModuleType(name)\n"
        "    module.__dict__.update(attrs)\n"
        "    sys.modules[name] = module\n"
        "class ControlSurface(object):\n"
        "    pass\n"
        "stub('ableton')\n"
        "stub('ableton.v2')\n"
        "stub('ableton.v2.control_surface')\n"
        "stub('ableton.v2.control_surface.capabilities', SUGGESTED_PORT_NAMES_KEY='suggested_port_names')\n"
        "stub('_Framework')\n"
        "stub('_Framework.ControlSurface', ControlSurface=ControlSurface)\n"
        "import Mantra\n"
        "from Mantra.version import __version__\n"
        "assert callable(Mantra.create_instance)\n"
        "print('RESULT', __version__, Mantra.__file__)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", check],
        cwd=install_root,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    line = next(line for line in result.stdout.splitlines() if line.startswith("RESULT "))
    _, version, module_file = line.split(" ", 2)
    assert version == repo_version()
    assert Path(module_file).resolve().is_relative_to(install_root.resolve())
