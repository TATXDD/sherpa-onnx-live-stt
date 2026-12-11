import asyncio
import json
import logging
from contextlib import asynccontextmanager, suppress

import numpy as np
import sherpa_onnx
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from model import MODEL_FILES, ROOT, model_directory, model_installed
from refinement import load_refiner, refine_segment

logger = logging.getLogger(__name__)
STATIC = ROOT / "static"
SERVER_SAMPLE_RATE = 16_000


class Transcription:
    def __init__(self, recognizer: sherpa_onnx.OnlineRecognizer, sample_rate: int, refine: bool):
        self.recognizer = recognizer
        self.stream = recognizer.create_stream()
        self.sample_rate = sample_rate
        self.partial = ""
        self.audio = bytearray() if refine else None
        self.segment_start = 0

    def decode(self) -> str:
        while self.recognizer.is_ready(self.stream):
            self.recognizer.decode_stream(self.stream)
        return self.recognizer.get_result(self.stream).strip()

    def accept(self, audio: bytes) -> tuple[dict[str, str] | None, bytes]:
        samples = np.frombuffer(audio, dtype="<f4")
        if not np.isfinite(samples).all():
            raise ValueError("音频包含无效采样值。")
        if self.audio is not None:
            self.audio.extend(audio)
        self.stream.accept_waveform(self.sample_rate, np.clip(samples, -1, 1))
        text = self.decode()
        if self.recognizer.is_endpoint(self.stream):
            self.recognizer.reset(self.stream)
            self.partial = ""
            segment = self.take_segment_audio(keep=bool(text))
            if text:
                return {"type": "final", "text": text}, segment
        elif text != self.partial:
            self.partial = text
            return {"type": "partial", "text": text}, b""
        return None, b""

    def take_segment_audio(self, *, keep: bool = True, finished: bool = False) -> bytes:
        if self.audio is None:
            return b""
        if finished:
            length = len(self.audio)
        else:
            # reset() 的新起点之后还有尚未解码的样本，留给下一段。
            end_sample = round(self.recognizer.start_time(self.stream) * self.sample_rate)
            length = min(len(self.audio), max(0, end_sample - self.segment_start) * 4)
        audio = bytes(memoryview(self.audio)[:length]) if keep else b""
        del self.audio[:length]
        self.segment_start += length // 4
        return audio

    def finish(self) -> tuple[str, bytes]:
        # 尾部静音让模型解码录音结束时尚未填满的音频块。
        padding = np.zeros(round(self.sample_rate * 0.7), dtype=np.float32)
        self.stream.accept_waveform(self.sample_rate, padding)
        self.stream.input_finished()
        text = self.decode()
        return text, self.take_segment_audio(keep=bool(text), finished=True)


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
    app.state.refiner = None
    app.state.refine_lock = asyncio.Lock()
    try:
        app.state.recognizer = await run_in_threadpool(load_recognizer)
    except FileNotFoundError as exc:
        app.state.model_error = str(exc)
        logger.warning("%s", exc)
    except Exception:
        logger.exception("加载模型失败")
        app.state.model_error = "模型加载失败。请重新安装模型并重启服务。"
    if app.state.recognizer is not None:
        try:
            app.state.refiner = await run_in_threadpool(load_refiner)
        except Exception:
            logger.exception("加载精修模型失败")
    yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/status")
async def status():
    return {
        "ready": app.state.recognizer is not None,
        "message": app.state.model_error,
        "refine_ready": app.state.refiner is not None,
    }


def parse_start(frame: str) -> tuple[int, bool]:
    request = json.loads(frame)
    if isinstance(request, dict) and request.get("type") == "start":
        rate = request.get("sample_rate")
        if type(rate) is int and 8_000 <= rate <= 192_000:
            return rate, request.get("refine") is True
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

    worker = None
    send_lock = asyncio.Lock()

    async def send(message: dict):
        async with send_lock:
            await socket.send_json(message)

    try:
        try:
            first = await asyncio.wait_for(socket.receive(), timeout=10)
            if first["type"] == "websocket.disconnect":
                return
            frame = first.get("text")
            if frame is None or len(frame) > 128:
                raise ValueError
            sample_rate, refine = parse_start(frame)
        except (ValueError, TimeoutError):
            raise ValueError("请先发送有效的录音采样率。") from None

        refiner = app.state.refiner if refine else None
        session = Transcription(recognizer, sample_rate, refiner is not None)
        decode_lock = app.state.decode_lock
        pending: asyncio.Queue[tuple[int, str, bytes]] = asyncio.Queue(maxsize=4)
        segment_id = 0

        async def refine_pending():
            while True:
                identifier, original, audio = await pending.get()
                try:
                    try:
                        async with app.state.refine_lock:
                            result = await run_in_threadpool(
                                refine_segment, refiner, sample_rate, audio, original
                            )
                    except Exception:
                        logger.exception("精修分段失败")
                        result = original
                    await send({"type": "refined", "id": identifier, "text": result})
                except WebSocketDisconnect:
                    return
                finally:
                    pending.task_done()

        async def send_final(text: str, audio: bytes):
            nonlocal segment_id
            message = {"type": "final", "text": text}
            if audio and not pending.full():
                segment_id += 1
                await send({**message, "id": segment_id})
                pending.put_nowait((segment_id, text, audio))
            else:
                await send(message)

        if refiner is not None:
            worker = asyncio.create_task(refine_pending())
        if refine:
            await send({"type": "ready", "refine": refiner is not None})
        else:
            await send({"type": "ready"})
        while True:
            frame = await socket.receive()
            if frame["type"] == "websocket.disconnect":
                return
            audio = frame.get("bytes")
            if audio is not None:
                if len(audio) < 4 or len(audio) % 4 or len(audio) > sample_rate * 4:
                    raise ValueError("音频块必须是最多一秒的单声道 Float32 PCM。")
                async with decode_lock:
                    message, segment = await run_in_threadpool(session.accept, audio)
                if message and message["type"] == "final":
                    await send_final(message["text"], segment)
                elif message is not None:
                    await send(message)
            elif frame.get("text") == "stop":
                async with decode_lock:
                    final, segment = await run_in_threadpool(session.finish)
                if final:
                    await send_final(final, segment)
                if worker is not None:
                    try:
                        await asyncio.wait_for(pending.join(), timeout=4)
                    except TimeoutError:
                        pass
                    worker.cancel()
                    with suppress(asyncio.CancelledError):
                        await worker
                await send({"type": "done"})
                await socket.close()
                return
            else:
                raise ValueError("无法识别录音指令。")
    except WebSocketDisconnect:
        pass
    except ValueError as exc:
        await send({"type": "error", "message": str(exc)})
        await socket.close(code=1003)
    except Exception:
        logger.exception("流式识别失败")
        await send({"type": "error", "message": "识别中断，请重新开始录音。"})
        await socket.close(code=1011)
    finally:
        if worker is not None:
            worker.cancel()
            with suppress(asyncio.CancelledError, WebSocketDisconnect):
                await worker
