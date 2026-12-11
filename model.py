import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODEL_NAME = "sherpa-onnx-streaming-zipformer-small-bilingual-zh-en-2023-02-16"
MODEL_FILES = {
    "tokens": "tokens.txt",
    "encoder": "encoder-epoch-99-avg-1.int8.onnx",
    "decoder": "decoder-epoch-99-avg-1.onnx",
    "joiner": "joiner-epoch-99-avg-1.int8.onnx",
}


def model_directory() -> Path:
    override = os.environ.get("SHERPA_MODEL_DIR")
    return Path(override).expanduser().resolve() if override else ROOT / "models" / MODEL_NAME


def model_installed(directory: Path) -> bool:
    def present(filename: str) -> bool:
        path = directory / filename
        return path.is_file() and path.stat().st_size > 0

    return all(present(filename) for filename in MODEL_FILES.values())
