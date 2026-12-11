import asyncio
import json
import logging
from contextlib import asynccontextmanager

import numpy as np
import sherpa_onnx
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from model import MODEL_FILES, ROOT, model_directory, model_installed

logger = logging.getLogger(__name__)
STATIC = ROOT / "static"
SERVER_SAMPLE_RATE = 16_000


class Transcription:
    def __init__(self, recognizer: sherpa_onnx.OnlineRecognizer, sample_rate: int):
        self.recognizer = recognizer
        self.stream = recognizer.create_stream()
        self.sample_rate = sample_rate
        self.partial = ""

    def decode(self) -> str:
        while self.recognizer.is_ready(self.stream):
            self.recognizer.decode_stream(self.stream)
        return self.recognizer.get_result(self.stream).strip()

    def accept(self, audio: bytes) -> dict[str, str] | None:
        samples = np.frombuffer(audio, dtype="<f4")
        if not np.isfinite(samples).all():
            raise ValueError("音频包含无效采样值。")
        self.stream.accept_waveform(self.sample_rate, np.clip(samples, -1, 1))
        text = self.decode()
        if self.recognizer.is_endpoint(self.stream):
            self.recognizer.reset(self.stream)
            self.partial = ""
            if text:
                return {"type": "final", "text": text}
        elif text != self.partial:
            self.partial = text
            return {"type": "partial", "text": text}
        return None

    def finish(self) -> str:
        # 尾部静音让模型解码录音结束时尚未填满的音频块。
        padding = np.zeros(round(self.sample_rate * 0.7), dtype=np.float32)
        self.stream.accept_waveform(self.sample_rate, padding)
        self.stream.input_finished()
        return self.decode()


def load_recognizer() -> sherpa_onnx.OnlineRecognizer:
    directory = model_directory()
    if not model_installed(directory):
        raise FileNotFoundError("请先运行 python download_model.py，再重启服务。")
    return sherpa_onnx.OnlineRecognizer.from_transducer(
        **{name: str(directory / filename) for name, filename in MODEL_FILES.items()},
        sample_rate=SERVER_SAMPLE_RATE,
        num_threads=2,
        provider="cpu",
        enable_endpoint_detection=True,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.recognizer = None
    app.state.model_error = ""
    app.state.decode_lock = asyncio.Lock()
    try:
        app.state.recognizer = await run_in_threadpool(load_recognizer)
    except FileNotFoundError as exc:
        app.state.model_error = str(exc)
        logger.warning("%s", exc)
    except Exception:
        logger.exception("加载模型失败")
        app.state.model_error = "模型加载失败。请重新安装模型并重启服务。"
    yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/status")
async def status():
    return {"ready": app.state.recognizer is not None, "message": app.state.model_error}


def parse_sample_rate(frame: str) -> int:
    request = json.loads(frame)
    if isinstance(request, dict) and request.get("type") == "start":
        rate = request.get("sample_rate")
        if type(rate) is int and 8_000 <= rate <= 192_000:
            return rate
    raise ValueError("录音采样率无效。")


@app.websocket("/ws")
async def transcribe(socket: WebSocket):
    origin = socket.headers.get("origin")
    scheme = "https" if socket.url.scheme == "wss" else "http"
    if origin != f"{scheme}://{socket.url.netloc}":
        await socket.close(code=1008)
        return

    await socket.accept()
    recognizer = app.state.recognizer
    if recognizer is None:
        await socket.send_json({"type": "error", "message": app.state.model_error})
        await socket.close(code=1013)
        return

    try:
        try:
            first = await asyncio.wait_for(socket.receive(), timeout=10)
            if first["type"] == "websocket.disconnect":
                return
            frame = first.get("text")
            if frame is None or len(frame) > 128:
                raise ValueError
            sample_rate = parse_sample_rate(frame)
        except (ValueError, TimeoutError):
            raise ValueError("请先发送有效的录音采样率。") from None

        session = Transcription(recognizer, sample_rate)
        decode_lock = app.state.decode_lock
        await socket.send_json({"type": "ready"})
        while True:
            frame = await socket.receive()
            if frame["type"] == "websocket.disconnect":
                return
            audio = frame.get("bytes")
            if audio is not None:
                if len(audio) < 4 or len(audio) % 4 or len(audio) > sample_rate * 4:
                    raise ValueError("音频块必须是最多一秒的单声道 Float32 PCM。")
                async with decode_lock:
                    message = await run_in_threadpool(session.accept, audio)
                if message is not None:
                    await socket.send_json(message)
            elif frame.get("text") == "stop":
                async with decode_lock:
                    final = await run_in_threadpool(session.finish)
                if final:
                    await socket.send_json({"type": "final", "text": final})
                await socket.send_json({"type": "done"})
                await socket.close()
                return
            else:
                raise ValueError("无法识别录音指令。")
    except WebSocketDisconnect:
        pass
    except ValueError as exc:
        await socket.send_json({"type": "error", "message": str(exc)})
        await socket.close(code=1003)
    except Exception:
        logger.exception("流式识别失败")
        await socket.send_json({"type": "error", "message": "识别中断，请重新开始录音。"})
        await socket.close(code=1011)
