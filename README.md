# Sherpa-ONNX 实时语音转写

在浏览器里录音，通过 Sherpa-ONNX 在本机实时转写。一个 Zipformer 流式模型即可识别普通话、英语和中英混说，录音时无需切换语言。

- 说话时显示临时结果，停顿后确认分段，停止录音时处理最后一段。
- 可在每次停顿后用 SenseVoice 重听已完成的片段，修正误识别并补充标点。
- 转写文本可以复制或导出为 UTF-8 TXT。浏览器刷新后会清空未导出的文本。
- 使用本机 CPU 推理。装好依赖和模型后可以离线使用，程序不会保存录音。

## 本地运行

建议使用 Python 3.11 或 3.12，以及最新版 Chrome 或 Edge。先克隆仓库并进入项目目录。

```bash
git clone https://github.com/TATXDD/sherpa-onnx-live-stt.git
cd sherpa-onnx-live-stt
```

### Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe download_model.py
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8765 --ws-max-size 800000
```

### macOS / Linux

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python download_model.py
.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8765 --ws-max-size 800000
```

打开 [http://127.0.0.1:8765](http://127.0.0.1:8765)，点击「开始录音」，允许麦克风权限。可以用「今天的 meeting 改到下午三点」试一下中英混说。

## 安装模型

首次安装会从 GitHub 下载约 437 MiB 的官方模型压缩包，校验后提取推理所需的 4 个文件，安装后约占 57 MiB。推理使用 INT8 编码器和 Joiner，以及 FP32 解码器。[模型文档](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-transducer/zipformer-transducer-models.html#sherpa-onnx-streaming-zipformer-small-bilingual-zh-en-2023-02-16-bilingual-chinese-english)

如果脚本下载失败，可以用浏览器下载官方压缩包，再把它交给安装脚本。下面的 `python` 可换成本地运行步骤里的虚拟环境 Python 路径。[官方模型压缩包](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-zipformer-small-bilingual-zh-en-2023-02-16.tar.bz2)

```text
python download_model.py --archive "/path/to/sherpa-onnx-streaming-zipformer-small-bilingual-zh-en-2023-02-16.tar.bz2"
```

默认安装到项目的 `models/` 下。设置 `SHERPA_MODEL_DIR` 可以指定模型文件目录，安装脚本和服务会共用该设置。模型损坏时可给脚本加上 `--force`，安装完成后重启服务。

## 自动精修

在项目目录额外安装 SenseVoice INT8 模型，下载约 155 MiB。

```powershell
.\.venv\Scripts\python.exe download_model.py --refine
```

macOS 和 Linux 执行 `.venv/bin/python download_model.py --refine`。安装完成后重启服务，刷新网页。「自动精修」会默认勾选，可以在开始录音前取消。

说话时仍显示流式草稿。停顿或点击停止录音后，本机 SenseVoice 会根据该段的音频重新识别，更新同一段文字。复制和导出使用页面当时显示的文本。模型缺失时仍可使用流式转写。

如需指定精修模型目录，设置 `SHERPA_REFINE_MODEL_DIR`。已经手动下载压缩包时，给安装命令加上 `--archive <压缩包路径>`。[官方 SenseVoice 模型](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2)

## 项目结构

| 文件 | 用途 |
| --- | --- |
| `app.py` | FastAPI 页面服务和 WebSocket 流式识别 |
| `model.py` | 模型路径和文件定义 |
| `download_model.py` | 下载、校验和安装官方模型 |
| `refinement.py` | SenseVoice 分段重听和常见技术术语修正 |
| `static/` | 浏览器界面、麦克风采集和 TXT 导出 |

浏览器用 AudioWorklet 采集单声道音频，每约 100 毫秒发送一块 Float32 PCM。Sherpa-ONNX 在本机重采样并增量解码。

## 开源许可证

本仓库的源码采用 MIT 许可证。[LICENSE](LICENSE)

识别引擎和模型由 Sherpa-ONNX 项目提供。安装脚本从上游下载模型权重。[Sherpa-ONNX](https://github.com/k2-fsa/sherpa-onnx)
