# Сборщик автономных архивов Windows, macOS и Linux.
# Он скачивает проверяемый дистрибутив Python, добавляет зависимости целевой платформы и копирует Aurea с примерами.

"""Build downloadable Aurea bundles with verified, relocatable Python runtimes."""

import argparse
import hashlib
import plistlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from urllib.request import urlopen

# Фиксированные версия и релиз CPython позволяют пересобрать архив с тем же интерпретатором.
PROJECT = Path(__file__).resolve().parents[1]
PYTHON_RELEASE = "20261124"
PYTHON_VERSION = "3.12.16"
RUNTIME_ORIGIN = f"https://github.com/astral-sh/python-build-standalone/releases/download/{PYTHON_RELEASE}"
# Контрольные суммы взяты из файла SHA256SUMS указанного релиза.
TARGETS = {
    "Windows-x64": (
        "x86_64-pc-windows-msvc", "win_amd64",
        "96694b50dcfde13d56e40346ddaa552a9cd650290e9b933cecf83c1d82226960",
    ),
    "Windows-arm64": (
        "aarch64-pc-windows-msvc", "win_arm64",
        "005f88ec67b0821df5e90406b561c7698a9fba8387c1e5298a862b6639ad65b9",
    ),
    "macOS-Intel": (
        "x86_64-apple-darwin", "macosx_12_0_x86_64",
        "6d7ef4efa1adf65f312e6e865040ce03ef8a4bd7e1b45415193295c9ffc0dbdd",
    ),
    "macOS-Apple-Silicon": (
        "aarch64-apple-darwin", "macosx_11_0_arm64",
        "9d6d9d0d85feda3f9cb4eb3e048f0fed21ed280feda087927eaa4fbc7124826f",
    ),
    "Linux-x64": (
        "x86_64-unknown-linux-gnu", "manylinux2014_x86_64",
        "7e1adaea26c959d13aa1120be1ae62a1ea1bb52adcb382679fffe9217e22adff",
    ),
    "Linux-arm64": (
        "aarch64-unknown-linux-gnu", "manylinux2014_aarch64",
        "518e24b37e356775d82d5609cd9d48e27e211381a39ae416381ba696bf76c25c",
    ),
}
# Эти короткие сценарии записываются внутрь платформенных архивов и вызывают Python из папки runtime.
WINDOWS_LAUNCHER = (
    "@echo off\n"
    'start "Aurea" "%~dp0runtime\\pythonw.exe" -E -s -B "%~dp0launcher.py"\n'
)
UNIX_LAUNCHER = """#!/bin/sh
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
exec "$root/runtime/bin/python3" -E -s -B "$root/launcher.py"
"""
MAC_LAUNCHER = """#!/bin/sh
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")/../Resources" && pwd -P)
exec "$root/runtime/bin/python3" -E -s -B "$root/launcher.py"
"""


# Уже скачанный архив повторно используется после проверки. Новая загрузка сначала хранится во временном файле.
def download_runtime(target, expected_hash, cache):
    name = f"cpython-{PYTHON_VERSION}+{PYTHON_RELEASE}-{target}-install_only_stripped.tar.gz"
    archive = cache / name
    if not archive.exists():
        # Публикуем архив в кеше только после сверки контрольной суммы.
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as temporary:
            temporary_path = Path(temporary.name)
            try:
                with urlopen(f"{RUNTIME_ORIGIN}/{name}", timeout=45) as response:
                    shutil.copyfileobj(response, temporary)
            except BaseException:
                temporary.close()
                temporary_path.unlink(missing_ok=True)
                raise
        try:
            verify_sha256(temporary_path, expected_hash)
            temporary_path.replace(archive)
        finally:
            temporary_path.unlink(missing_ok=True)
    else:
        verify_sha256(archive, expected_hash)
    return archive


# Останавливаем сборку, если контрольная сумма архива отличается от опубликованной.
def verify_sha256(path, expected):
    with path.open("rb") as source:
        actual = hashlib.file_digest(source, "sha256").hexdigest()
    if actual != expected:
        raise SystemExit(f"Checksum mismatch: {path}")


# pip выбирает бинарные пакеты под целевую ОС и CPython 3.12, даже если сборка выполняется на другой системе.
def install_packages(runtime, platform, windows):
    site_packages = runtime / ("Lib/site-packages" if windows else "lib/python3.12/site-packages")
    command = [
        sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-compile",
        "--only-binary=:all:", "--platform", platform, "--python-version", "3.12",
        "--implementation", "cp", "--abi", "cp312", "--target", str(site_packages),
        "-r", str(PROJECT / "requirements.txt"),
    ]
    if windows:
        command.append("colorama==0.4.6")
    subprocess.run(command, cwd=PROJECT, check=True)


# Переносим исходники, шаблоны, локальные ресурсы и учебные файлы в готовый пакет.
def copy_application(destination):
    shutil.copy2(PROJECT / "launcher.py", destination)
    shutil.copytree(PROJECT / "aurea", destination / "aurea", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(PROJECT / "examples", destination / "examples")
    (destination / "Открыть.txt").write_text(
        "Откройте Aurea двойным щелчком. Сайт откроется в браузере по умолчанию.\n"
        "Учебные файлы находятся в examples и загружаются через раздел «Данные».\n"
        "Там же можно завершить локальный сервер кнопкой «Закрыть Aurea».\n",
        encoding="utf-8",
    )


# Finder использует Info.plist для запуска файла в Contents/MacOS. Исходники и Python попадают в Resources.
def macos_layout(bundle):
    content = bundle / "Contents"
    executable = content / "MacOS" / "Aurea"
    executable.parent.mkdir(parents=True)
    executable.write_text(MAC_LAUNCHER, encoding="utf-8")
    executable.chmod(0o755)
    (content / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleName": "Aurea",
        "CFBundleDisplayName": "Aurea",
        "CFBundleIdentifier": "io.github.equalyy.aurea",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.1.1",
        "CFBundleVersion": "1.1.1",
        "CFBundleExecutable": "Aurea",
        "LSUIElement": True,
    }))
    return content / "Resources"


# Для Windows формируем ZIP. TAR.GZ сохраняет исполняемые права и ссылки файлов macOS и Linux.
def write_archive(bundle, destination, windows):
    if windows:
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as archive:
            for path in sorted(bundle.rglob("*")):
                archive.write(path, path.relative_to(bundle.parent))
    else:
        with tarfile.open(destination, "w:gz", compresslevel=5) as archive:
            archive.add(bundle, arcname=bundle.name)


# Для одной платформы подготавливаем структуру во временном каталоге, затем записываем финальный архив.
def build(target, cache, output):
    runtime_target, platform, checksum = TARGETS[target]
    windows = target.startswith("Windows")
    macos = target.startswith("macOS")
    archive = download_runtime(runtime_target, checksum, cache)
    suffix = "zip" if windows else "tar.gz"
    destination = output / f"Aurea-{target}.{suffix}"
    with tempfile.TemporaryDirectory(prefix="aurea-package-") as directory:
        work = Path(directory)
        bundle = work / ("Aurea.app" if macos else "Aurea")
        files = macos_layout(bundle) if macos else bundle
        files.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive, "r:gz") as runtime_archive:
            runtime_archive.extractall(work, filter="data")
        runtime = work / "python"
        install_packages(runtime, platform, windows)
        runtime.rename(files / "runtime")
        copy_application(files)
        if windows:
            (files / "Aurea.cmd").write_bytes(WINDOWS_LAUNCHER.replace("\n", "\r\n").encode("ascii"))
        elif not macos:
            executable = files / "Aurea"
            executable.write_text(UNIX_LAUNCHER, encoding="utf-8")
            executable.chmod(0o755)
        write_archive(bundle, destination, windows)
    print(f"Built {destination}", flush=True)


# Ключи командной строки выбирают платформы, место выдачи и кеш скачанного Python.
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("targets", nargs="*", choices=tuple(TARGETS))
    parser.add_argument("--output", type=Path, default=PROJECT / "dist")
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aurea-runtime-") as temporary:
        cache = (args.cache or Path(temporary)).resolve()
        cache.mkdir(parents=True, exist_ok=True)
        for target in args.targets or TARGETS:
            build(target, cache, output)


if __name__ == "__main__":
    main()
