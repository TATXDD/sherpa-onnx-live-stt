const elements = Object.fromEntries(
  [
    "model-status", "model-label", "record-status", "record-label", "record-button",
    "button-label", "audio-sources", "duration", "levels", "hint", "retry-button", "transcript",
    "empty", "segments", "draft", "partial", "feedback", "copy-button",
    "export-button", "clear-button", "refine-checkbox", "refine-toggle", "refine-label",
  ].map((id) => [id, document.getElementById(id)]),
);

const labels = {
  checking: "正在检查",
  unavailable: "暂不可用",
  idle: "待录音",
  starting: "正在连接",
  recording: "录音中",
  stopping: "正在结束",
};
const bars = Array.from(elements.levels.children);
const segments = [];
let phase = "checking";
let session = null;
let refineReady = false;

function usesSystemAudio() {
  return elements["audio-sources"].querySelector("input:checked").value === "system";
}

function sourceHint() {
  return usesSystemAudio()
    ? "选择要听记的标签页或屏幕，并勾选共享音频。"
    : "点击开始，允许浏览器访问麦克风。";
}

function renderPhase(next, message) {
  phase = next;
  const recording = phase === "recording";
  const systemAudio = usesSystemAudio();
  const activity = systemAudio ? "听记" : "录音";
  elements["record-status"].dataset.phase = phase;
  elements["record-label"].textContent = systemAudio && phase === "idle" ? "待听记"
    : systemAudio && recording ? "听记中" : labels[phase];
  elements["audio-sources"].disabled = phase !== "idle";
  elements["record-button"].disabled = phase !== "idle" && !recording;
  elements["record-button"].dataset.active = String(recording);
  elements["button-label"].textContent = (recording ? "停止" : "开始") + activity;
  elements["retry-button"].hidden = phase !== "unavailable";
  elements.hint.textContent = message;
  elements.levels.classList.toggle("is-active", recording);
  updateTranscriptActions();
}

async function checkModel() {
  renderPhase("checking", "正在连接本机识别服务。");
  elements["model-status"].dataset.ready = "false";
  elements["model-label"].textContent = "检查模型";
  try {
    const response = await fetch("/api/status", { cache: "no-store" });
    if (!response.ok) throw new Error();
    const { ready, message, refine_ready } = await response.json();
    if (!refineReady) elements["refine-checkbox"].checked = Boolean(refine_ready);
    refineReady = Boolean(refine_ready);
    elements["refine-label"].textContent = refineReady ? "自动精修" : "精修未安装";
    elements["refine-toggle"].title = refineReady
      ? "停顿后在本机重新识别该段音频"
      : "运行 python download_model.py --refine，再重启服务";
    if (!refineReady) elements["refine-checkbox"].checked = false;
    elements["model-status"].dataset.ready = String(ready);
    elements["model-label"].textContent = ready ? "模型就绪" : "模型不可用";
    if (ready) {
      renderPhase("idle", sourceHint());
    } else {
      renderPhase("unavailable", message);
    }
  } catch {
    refineReady = false;
    elements["refine-checkbox"].checked = false;
    elements["model-label"].textContent = "服务未连接";
    renderPhase("unavailable", "无法连接本机服务，请确认 Python 服务正在运行。");
  }
}

function updateTranscriptActions() {
  const hasText = segments.length > 0;
  elements["copy-button"].disabled = !hasText;
  elements["export-button"].disabled = !hasText;
  elements["clear-button"].disabled = !hasText || session !== null;
  elements["refine-checkbox"].disabled = !refineReady || phase !== "idle";
}

function updateTranscript(partial, final = "") {
  const transcript = elements.transcript;
  const follow = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 36;
  let paragraph;
  if (final) {
    paragraph = document.createElement("p");
    paragraph.textContent = final;
    elements.segments.append(paragraph);
    segments.push(paragraph);
  }
  elements.partial.textContent = partial;
  elements.draft.hidden = !partial;
  elements.empty.hidden = Boolean(partial) || segments.length > 0;
  updateTranscriptActions();
  if (follow) transcript.scrollTop = transcript.scrollHeight;
  return paragraph;
}

function drawLevel(level = 0) {
  const volume = Math.min(1, level * 5);
  const time = performance.now() / 135;
  bars.forEach((bar, index) => {
    const center = 1 - Math.abs(2 * index / (bars.length - 1) - 1);
    const variation = 0.6 + 0.4 * Math.sin(time + index * 0.69);
    bar.style.height = `${4 + 49 * volume * center * variation}px`;
  });
}

function updateDuration(current) {
  const seconds = Math.floor((performance.now() - current.startedAt) / 1000);
  const minutes = String(Math.floor(seconds / 60)).padStart(2, "0");
  elements.duration.textContent = `${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}

function releaseAudio(current) {
  current.source?.disconnect();
  current.node?.disconnect();
  current.node?.port.close();
  current.media?.getTracks().forEach((track) => track.stop());
  if (current.context && current.context.state !== "closed") {
    current.context.close().catch(() => {});
  }
  current.source = null;
  current.node = null;
  current.media = null;
  current.context = null;
}

function closeSession(current, message) {
  if (session !== current) return;
  session = null;
  clearTimeout(current.deadline);
  clearInterval(current.timer);
  releaseAudio(current);
  for (const paragraph of current.refinements.values()) {
    delete paragraph.dataset.refining;
  }
  current.refinements.clear();
  const socket = current.socket;
  if (socket && socket.readyState < WebSocket.CLOSING) socket.close();
  if (message) {
    // 连接中断时保留最近收到的文字，并提示它来自临时结果。
    updateTranscript("", elements.partial.textContent);
  } else {
    updateTranscript("");
  }
  drawLevel();
  renderPhase("idle", message || current.completionMessage || "转写已结束，可以开始下一段。");
}

function handleAudio(current, data) {
  if (session !== current || current.socket.readyState !== WebSocket.OPEN) return;
  if (data.type === "flushed") {
    current.socket.send("stop");
    releaseAudio(current);
    return;
  }
  if (current.socket.bufferedAmount > 1_000_000) {
    closeSession(current, "音频发送积压，已停止录音。可能保留了尚未确认的文字。");
    return;
  }
  current.socket.send(data.buffer);
  if (phase === "recording") drawLevel(data.level);
}

function connect(current) {
  const url = new URL("/ws", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  current.socket = new WebSocket(url);
  current.deadline = setTimeout(() => closeSession(current, "连接超时，请确认本机服务正在运行。"), 10_000);
  current.socket.onopen = () => {
    if (session !== current) return;
    current.socket.send(JSON.stringify({
      type: "start",
      sample_rate: current.context.sampleRate,
      refine: current.refine,
    }));
  };
  current.socket.onmessage = ({ data }) => {
    if (session !== current) return;
    const message = JSON.parse(data);
    if (message.type === "ready") {
      current.refine = Boolean(message.refine);
      clearTimeout(current.deadline);
      current.source.connect(current.node).connect(current.context.destination);
      current.startedAt = performance.now();
      updateDuration(current);
      current.timer = setInterval(() => updateDuration(current), 250);
      renderPhase("recording", current.refine ? "正在转写，停顿后自动精修。" : "正在转写，停顿后确认当前一段。");
    } else if (message.type === "partial") {
      updateTranscript(message.text);
    } else if (message.type === "final") {
      const paragraph = updateTranscript("", message.text);
      if (paragraph && message.id !== undefined) {
        paragraph.dataset.refining = "";
        current.refinements.set(message.id, paragraph);
      }
    } else if (message.type === "refined") {
      const paragraph = current.refinements.get(message.id);
      if (paragraph) {
        if (paragraph.textContent !== message.text) paragraph.textContent = message.text;
        delete paragraph.dataset.refining;
        current.refinements.delete(message.id);
      }
    } else if (message.type === "done") {
      closeSession(current);
    } else if (message.type === "error") {
      const note = elements.partial.textContent ? " 已保留最近的临时结果。" : "";
      closeSession(current, message.message + note);
    }
  };
  current.socket.onclose = () => {
    const note = elements.partial.textContent ? "已保留最近的临时结果。" : "";
    closeSession(current, "识别连接已断开。" + note + "请重新开始录音。");
  };
}

function captureError(error, systemAudio) {
  if (systemAudio) {
    if (error.name === "NotAllowedError" || error.name === "AbortError") {
      return "音频共享未开启。请重新点击开始听记，并勾选共享音频。";
    }
    return "无法读取电脑音频。请在桌面版 Chrome 或 Edge 重新选择共享来源。";
  }
  if (error.name === "NotAllowedError") return "麦克风权限未开启。请在浏览器地址栏里允许访问。";
  if (error.name === "NotFoundError") return "未检测到麦克风。请连接设备后重试。";
  if (error.name === "NotReadableError") return "无法读取麦克风。请检查设备是否被其他应用占用。";
  return "无法启动麦克风。请检查设备或使用最新版 Chrome、Edge。";
}

async function start() {
  const systemAudio = usesSystemAudio();
  const mediaDevices = navigator.mediaDevices;
  const canCapture = systemAudio ? mediaDevices?.getDisplayMedia : mediaDevices?.getUserMedia;
  if (!canCapture || !globalThis.AudioWorkletNode) {
    renderPhase("idle", "请用桌面版 Chrome 或 Edge 打开 localhost 或 127.0.0.1 后重试。");
    return;
  }
  const current = { refine: elements["refine-checkbox"].checked, refinements: new Map() };
  session = current;
  elements.duration.textContent = "00:00";
  elements.feedback.textContent = "";
  renderPhase("starting", systemAudio ? "请在浏览器弹窗中勾选共享音频。" : "正在获取麦克风权限。");
  try {
    current.context = new AudioContext();
    // 浏览器要求在点击事件的用户激活期间打开共享选择器。
    current.media = await (systemAudio
      ? mediaDevices.getDisplayMedia({ video: true, audio: true, systemAudio: "include" })
      : mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      }));
    const track = current.media.getAudioTracks()[0];
    if (!track) {
      closeSession(current, systemAudio
        ? "当前共享没有音轨。请重试并勾选共享音频，或选择正在播放声音的浏览器标签页。"
        : "未获取到麦克风音轨。请检查输入设备后重试。");
      return;
    }
    const tracks = current.media.getTracks();
    const ended = () => {
      if (session !== current) return;
      const message = systemAudio ? "音频共享已结束。" : "麦克风已断开。";
      if (phase === "recording") stop(message);
      else if (phase === "starting") closeSession(current, message);
    };
    for (const mediaTrack of tracks) mediaTrack.addEventListener("ended", ended);
    if (tracks.some((mediaTrack) => mediaTrack.readyState === "ended")) {
      ended();
      return;
    }
    await current.context.resume();
    if (session !== current) return;
    await current.context.audioWorklet.addModule("/static/capture.js");
    if (session !== current) return;
    // 共享流包含浏览器要求的视频轨道，转写只把音频轨道接入工作节点。
    current.source = current.context.createMediaStreamSource(new MediaStream([track]));
    current.node = new AudioWorkletNode(current.context, "pcm-capture", {
      channelCount: 1,
      channelCountMode: "explicit",
    });
    current.node.port.onmessage = ({ data }) => handleAudio(current, data);
    current.node.onprocessorerror = () => closeSession(current, "音频采集意外中断。请重新开始录音。");
    connect(current);
  } catch (error) {
    closeSession(current, captureError(error, systemAudio));
  }
}

function stop(completionMessage) {
  const current = session;
  current.completionMessage = completionMessage;
  renderPhase("stopping", "正在确认最后一段文字。");
  updateDuration(current);
  clearInterval(current.timer);
  drawLevel();
  current.node.port.postMessage("flush");
  current.deadline = setTimeout(() => {
    const note = elements.partial.textContent ? " 已保留最近的临时结果。" : "";
    closeSession(current, "等待识别结果超时。" + note);
  }, 10_000);
}

function transcriptText() {
  return segments.map((paragraph) => paragraph.textContent).join("\n");
}

elements["record-button"].addEventListener("click", () => {
  if (phase === "idle") void start();
  if (phase === "recording") stop();
});
elements["audio-sources"].addEventListener("change", () => renderPhase("idle", sourceHint()));
elements["retry-button"].addEventListener("click", checkModel);
elements["copy-button"].addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(transcriptText());
    elements.feedback.textContent = "已复制转写文本";
  } catch {
    elements.feedback.textContent = "无法访问剪贴板，可选择文本手动复制。";
  }
});
elements["export-button"].addEventListener("click", () => {
  const file = new Blob([transcriptText() + "\n"], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = url;
  link.download = "transcript.txt";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  elements.feedback.textContent = "已请求下载 TXT";
});
elements["clear-button"].addEventListener("click", () => {
  segments.length = 0;
  elements.segments.replaceChildren();
  elements.feedback.textContent = "已清空转写文本";
  updateTranscript("");
});

void checkModel();
