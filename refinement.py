import re

import numpy as np
import sherpa_onnx

from model import REFINE_MODEL_FILES, model_installed, refine_model_directory

# 只在描述编程动作时修正中文音译，保留「潘森」作为人名或角色名的用法。
PYTHON_IN_CODE = re.compile(r"(用\s*)(?:潘森|派森|拍森)\s*(?=写|编写|编程|开发)")
TECH_TERMS = re.compile(r"\b(?:py+thon|github|onnx|sherpa-onnx)\b", re.IGNORECASE | re.ASCII)
TECH_SPELLINGS = {"github": "GitHub", "onnx": "ONNX", "sherpa-onnx": "Sherpa-ONNX"}
KANA_OR_HANGUL = re.compile(r"[\u3041-\u3096\u30a1-\u30fa\u31f0-\u31ff\uac00-\ud7a3]")


def load_refiner() -> sherpa_onnx.OfflineRecognizer | None:
    directory = refine_model_directory()
    if not model_installed(directory, REFINE_MODEL_FILES):
        return None
    return sherpa_onnx.OfflineRecognizer.from_sense_voice(
        **{name: str(directory / filename) for name, filename in REFINE_MODEL_FILES.items()},
        language="auto",
        use_itn=True,
        num_threads=2,
    )


def refine_segment(
    recognizer: sherpa_onnx.OfflineRecognizer, sample_rate: int, audio: bytes, original: str
) -> str:
    stream = recognizer.create_stream()
    samples = np.clip(np.frombuffer(audio, dtype="<f4"), -1, 1)
    stream.accept_waveform(sample_rate, samples)
    recognizer.decode_stream(stream)
    text = stream.result.text.strip()

    original_length = sum(character.isalnum() for character in original)
    revised_length = sum(character.isalnum() for character in text)
    # 保留首次识别的内容，避免明显漏词或中英混说时被误判为日语、韩语。
    if (
        not revised_length
        or (original_length >= 10 and revised_length < original_length * 0.55)
        or KANA_OR_HANGUL.search(text)
    ):
        text = original
    text = PYTHON_IN_CODE.sub(r"\1Python", text)
    return TECH_TERMS.sub(lambda match: TECH_SPELLINGS.get(match.group().lower(), "Python"), text)
