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
REFINE_MODEL_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
REFINE_MODEL_FILES = {"model": "model.int8.onnx", "tokens": "tokens.txt"}


def model_directory() -> Path:
    override = os.environ.get("SHERPA_MODEL_DIR")
    return Path(override).expanduser().resolve() if override else ROOT / "models" / MODEL_NAME


def refine_model_directory() -> Path:
    override = os.environ.get("SHERPA_REFINE_MODEL_DIR")
    return Path(override).expanduser().resolve() if override else ROOT / "models" / REFINE_MODEL_NAME


def model_installed(directory: Path, files: dict[str, str] = MODEL_FILES) -> bool:
    def present(filename: str) -> bool:
        path = directory / filename
        return path.is_file() and path.stat().st_size > 0

    return all(present(filename) for filename in files.values())
