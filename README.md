# Zoom AI - 极速实时虚拟人会议助理

Zoom AI 是一个专为全双工实时交互设计的虚拟人增强会议助理。摆脱了传统的 HTTP 轮询和高延迟云端链路，通过本地虚拟摄像头、系统级音频路由黑科技与最顶级的流式 AI 基础设施组合，实现了“秒回级”的自然语音交互体验。它无需依赖繁重的 Zoom SDK，直接以与会嘉宾的身份无缝加入任何在线会议。

## 🎯 核心特性与架构选型

为了实现极致的低延迟和自然对话流（响应时间缩减至 1 秒左右），我们在各个核心节点均选用了能提供最低延迟的技术栈：

- **STT (语音转文字) - [Deepgram]**
  - **为何选择**：利用其原生的极速 WebSocket 流式听写能力，替代了原始的 Whisper 批处理或 WhisperLiveKit。配合内部自带的毫秒级 Endpointing（VAD），它能最快察觉到用户的停顿并完成语义截断。
- **LLM (大语言模型) - [Groq]**
  - **为何选择**：配备 LPU (Language Processing Unit) 芯片的 Groq 提供了业内最惊人的 Token 生成速度（Llama-3.1-8b-instant）。配合极致的系统 Prompt 与短文本截断，能做到在用户话音刚落的瞬间就开始输出。
- **TTS (文字转语音) - [Piper / Edge]**
  - **为何选择**：主推本地部署的 [Piper TTS](https://github.com/rhasspy/piper)，基于 ONNX 纯本地推理，零网络通信延迟。
- **Avatar (虚拟人驱动) - [TalkingHead]**
  - **为何选择**：摒弃笨重的 SadTalker/离线渲染方案，采用了 WebGL 驱动的轻量级 3D 互动建模（TalkingHead）。通过本地 WebSocket 服务实时推送口型指令，实现超清流畅的唇形同步与表情微动。
- **虚拟设备与路由层**
  - **视频注入**：Linux 下的 `v4l2loopback` 或 macOS/Windows 下的虚拟摄像头机制（如 OBS Virtual Camera），直接作为物理摄像头被 Zoom 读取。
  - **音频窃听与注入**：借助 **BlackHole**（macOS）或虚拟声卡，实现应用级别的音频捕获（听清参会者）与定向注入（AI 发言直接传给麦克风），彻底脱离 Zoom 官方 API 的封闭限制。

---

## 🚀 安装步骤

1. **安装环境管理工具 `uv`**
   [uv](https://github.com/astral-sh/uv) 是一个极速的 Python 依赖项和虚拟环境管理器：
   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```
   *macOS/Linux 也推荐顺手安装好系统音频拦截依赖：macOS 下需安装 `BlackHole 2ch` 虚拟声卡。*

2. **克隆项目并安装依赖**
   ```bash
   git clone https://github.com/your-username/zoom-ai.git
   cd zoom-ai
   uv sync
   ```

3. **配置环境变量 (.env)**
   复制环境变量模板并填入你的 API 密钥：
   ```bash
   cp .env.example .env
   ```
   **必须配置的关键配置项如下**：
   ```env
   # LLM 配置 (基于 Groq)
   LLM_PROVIDER=openai
   OPENAI_BASE_URL=https://api.groq.com/openai/v1
   OPENAI_API_KEY=gsk_your_groq_api_key_here
   OPENAI_MODEL=llama-3.1-8b-instant
   
   # STT 配置 (基于 Deepgram)
   DEEPGRAM_API_KEY=your_deepgram_api_key_here
   
   # TTS 配置 (使用 Piper)
   TTS_PROVIDER=piper
   TTS_VOICE=zh-CN-XiaoxiaoNeural # 如果用 Edge 需要
   ```

4. **安装与初始化 Piper TTS（如果选用本地 TTS）**
   如果 `TTS_PROVIDER` 选择了 `piper`，需要确保项目中已经下载了对应的 ONNX 模型文件（通常存放在 `assets/models/` 目录下）：
   ```bash
   # 比如下载一个高质量的女声模型
   mkdir -p assets/models
   wget -O assets/models/en_US-hfc_female-medium.onnx https://github.com/rhasspy/piper/releases/download/...
   ```

5. **配置音频输出 (macOS 用户环境为例)**
   打开系统“音频 MIDI 设置”（Audio MIDI Setup），确保 Zoom 的扬声器输出已经桥接至 `BlackHole 2ch` 并在脚本中将其指定为 AI 的录音源，从而避免传统的多重回声和漏音。

---

## ⚡ 运行方式

### 启动全双工交互模式 (推荐)
一键启动虚拟人后端、语音识别、模型推断以及虚拟摄像头直播流。
```bash
uv run python -m zoom_ai.cli start-interactive
```

系统启动后，你将会看到如下链路被激活：
1. 建立 TalkingHead 本地服务（加载虚拟人 WebGL 窗口）。
2. 在后台静默捕获虚拟系统声卡音频。
3. Deepgram 的 WebSocket 流开启监听。
4. 在 Zoom 中将摄像头选为 "ZoomAI Camera" 或者直接截取生成的虚拟人页面。

当用户说出唤醒词并停顿后（`SILENCE_TIMEOUT`），系统将会在 ~1 秒内通过 Groq 秒生文稿并依靠 Piper 发出声音驱动唇形。

---

## 🛠 开发与测试命令速查

- **测试虚拟摄像头输出**
  ```bash
  uv run python -m zoom_ai.cli test-camera
  ```
- **测试 TTS 合成模块**
  ```bash
  uv run python -m zoom_ai.cli test-tts --text "这是一条测试语音"
  ```
- **测试单独的对话管线**
  ```bash
  uv run python -m zoom_ai.test_audio 5 # 录音 5 秒测试是否有声音输入
  ```

## 📝 License
MIT License
