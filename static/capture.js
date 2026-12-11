class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.chunk = new Float32Array(Math.round(sampleRate / 10));
    this.used = 0;
    this.recording = true;
    this.port.onmessage = ({ data }) => {
      if (data === "flush") {
        this.recording = false;
        this.emit();
        this.port.postMessage({ type: "flushed" });
      }
    };
  }

  emit() {
    if (this.used === 0) return;

    // DataView 显式指定小端字节序，与 WebSocket 协议一致。
    const buffer = new ArrayBuffer(this.used * 4);
    const view = new DataView(buffer);
    let power = 0;
    for (let index = 0; index < this.used; index += 1) {
      const value = this.chunk[index];
      view.setFloat32(index * 4, value, true);
      power += value * value;
    }
    const level = Math.sqrt(power / this.used);
    this.port.postMessage({ type: "audio", buffer, level }, [buffer]);
    this.used = 0;
  }

  process(inputs) {
    const channel = inputs[0]?.[0];
    if (!this.recording || !channel) return true;

    for (const sample of channel) {
      this.chunk[this.used] = sample;
      this.used += 1;
      if (this.used === this.chunk.length) this.emit();
    }
    return true;
  }
}

registerProcessor("pcm-capture", PcmCapture);
