import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import Request, urlopen

from model import (
    MODEL_FILES,
    MODEL_NAME,
    REFINE_MODEL_FILES,
    REFINE_MODEL_NAME,
    model_directory,
    model_installed,
    refine_model_directory,
)

ARCHIVE_SHA256 = "2b7c63322b32e5e0f2526043a1103366119ca58dd615cd7105a37c01db9553d7"
REFINE_ARCHIVE_SHA256 = "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e"
RELEASE_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"


def download_archive(url: str, destination: Path, size_mib: int) -> None:
    print(f"正在从 GitHub 下载约 {size_mib} MiB 的官方模型……", flush=True)
    powershell = shutil.which("powershell.exe") if sys.platform == "win32" else None
    if powershell:
        # 使用 Windows 的网络设置下载 GitHub Release 资产。
        command = (
            '$ErrorActionPreference = "Stop"; $ProgressPreference = "SilentlyContinue"; '
            "Invoke-WebRequest -UseBasicParsing -TimeoutSec 300 "
            "-Uri $env:SHERPA_DOWNLOAD_URL -OutFile $env:SHERPA_DOWNLOAD_PATH"
        )
        result = subprocess.run(
            [powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
            env={
                **os.environ,
                "SHERPA_DOWNLOAD_URL": url,
                "SHERPA_DOWNLOAD_PATH": str(destination),
            },
            check=False,
        )
        if result.returncode == 0:
            return
        print("正在改用 Python 下载……", flush=True)

    request = Request(url, headers={"User-Agent": "sherpa-onnx-live-stt"})
    with urlopen(request, timeout=45) as response, destination.open("wb") as output:
        total = response.length
        downloaded = 0
        next_progress = 10
        while chunk := response.read(1024 * 1024):
            output.write(chunk)
            downloaded += len(chunk)
            if total:
                progress = downloaded * 100 // total
                if progress >= next_progress:
                    print(f"已下载 {progress}%", flush=True)
                    next_progress = (progress // 10 + 1) * 10


def extract_model(archive: Path, staging: Path, name: str, files: dict[str, str], sha256: str) -> None:
    with archive.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != sha256:
        raise ValueError("压缩包校验失败，请重新下载官方模型。")

    expected = {f"{name}/{filename}": filename for filename in files.values()}
    with tarfile.open(archive, mode="r|bz2") as bundle:
        for member in bundle:
            filename = expected.get(member.name.removeprefix("./"))
            if filename is None or not member.isfile():
                continue
            source = bundle.extractfile(member)
            if source is None:
                raise ValueError(f"无法读取模型文件 {member.name}")
            with source, (staging / filename).open("wb") as output:
                shutil.copyfileobj(source, output)
    if not model_installed(staging, files):
        raise ValueError("压缩包缺少所需的模型文件")


def main() -> int:
    parser = argparse.ArgumentParser(description="安装 Sherpa-ONNX 流式或精修模型")
    parser.add_argument("--refine", action="store_true", help="安装用于自动精修的 SenseVoice 模型")
    parser.add_argument("--archive", type=Path, help="使用已下载的官方 .tar.bz2 压缩包")
    parser.add_argument("--force", action="store_true", help="重新安装模型文件")
    args = parser.parse_args()
    if args.refine:
        name, files, sha256 = REFINE_MODEL_NAME, REFINE_MODEL_FILES, REFINE_ARCHIVE_SHA256
        directory, size_mib = refine_model_directory(), 155
    else:
        name, files, sha256 = MODEL_NAME, MODEL_FILES, ARCHIVE_SHA256
        directory, size_mib = model_directory(), 437
    archive_name = f"{name}.tar.bz2"
    url = RELEASE_URL + archive_name

    try:
        if model_installed(directory, files) and not args.force:
            print(f"模型已安装在 {directory}")
            return 0

        directory.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".sherpa-", dir=directory.parent) as temp:
            staging = Path(temp)
            archive = args.archive
            if archive is None:
                archive = staging / archive_name
                download_archive(url, archive, size_mib)
            print("正在提取推理所需的模型文件……", flush=True)
            extract_model(archive, staging, name, files, sha256)
            directory.mkdir(exist_ok=True)
            for filename in files.values():
                (staging / filename).replace(directory / filename)
    except (OSError, ValueError, tarfile.TarError) as exc:
        print(f"模型安装失败。{exc}", file=sys.stderr)
        if isinstance(exc, URLError) or args.archive is None:
            option = " --refine" if args.refine else ""
            print(f"可手动下载 {url}", file=sys.stderr)
            print(f"然后运行 python download_model.py{option} --archive <压缩包路径>", file=sys.stderr)
        return 1

    print(f"模型已安装在 {directory}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
