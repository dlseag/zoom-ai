# OBS + TalkingHead 3D 虚拟人配置指南

## 概述

本指南说明如何将 Zoom AI 的 TalkingHead 3D 虚拟人通过 OBS Studio 输出到 Zoom 会议中。

**架构流程:**
```
Python 后端 (TTS) → WebSocket → 浏览器 TalkingHead → OBS 浏览器源 → OBS 虚拟摄像头 → Zoom
```

---

## 前置安装

### 1. 安装 OBS Studio

```bash
brew install --cask obs
```

或从 [obsproject.com](https://obsproject.com/download) 下载。

### 2. 安装 BlackHole (虚拟麦克风 - 让 Zoom 对方听到 TTS 语音)

```bash
brew install blackhole-2ch
```

或从 [existential.audio/blackhole](https://existential.audio/blackhole/) 下载。

### 3. 配置 macOS 聚合音频设备 (可选但推荐)

这样你可以同时从扬声器和虚拟设备输出音频：

1. 打开 **Audio MIDI Setup** (音频 MIDI 设置)
2. 点击左下角 **+** → **Create Aggregate Device** (创建聚合设备)
3. 勾选你的扬声器 + BlackHole 2ch
4. 命名为 "Zoom AI Output"

---

## Step 1: 启动 TalkingHead 服务

```bash
# 启动 WebSocket + HTTP 服务
uv run python -m zoom_ai.cli start-avatar-server --port 8765

# 或者先用测试模式验证
uv run python -m zoom_ai.cli test-talking-head --text "你好世界"
```

服务启动后会显示：
```
[TalkingHead] Server started at http://0.0.0.0:8765
[TalkingHead] OBS Browser Source URL: http://localhost:8765
```

---

## Step 2: OBS 配置

### 2.1 添加浏览器源

1. 打开 OBS Studio
2. **Sources (来源)** 面板 → 点击 **+** → 选择 **Browser (浏览器)**
3. 命名为 "TalkingHead Avatar"
4. 配置：
   - **URL**: `http://localhost:8765`
   - **Width**: `1280`
   - **Height**: `720`
   - **FPS**: `30`
   - ✅ **Control audio via OBS** (通过 OBS 控制音频)
   - ✅ **Refresh browser when scene becomes active**

### 2.2 URL 参数定制

可以在 URL 末尾添加参数定制虚拟人：

| 参数 | 说明 | 可选值 | 默认值 |
|------|------|--------|--------|
| `bg` | 背景模式 | `green`, `dark`, `transparent` | `green` |
| `view` | 摄像机视角 | `full`, `mid`, `upper`, `head` | `upper` |
| `body` | 身体类型 | `M`, `F` | `M` |
| `status` | 状态指示 | `show`, `hide` | `show` |
| `subtitles` | 字幕 | `show`, `hide` | `show` |

**示例:**
```
http://localhost:8765?bg=dark&view=upper&status=hide
```

### 2.3 可选：色度键抠绿幕

如果使用绿幕背景 (`bg=green`)：

1. 右键点击浏览器源 → **Filters (滤镜)**
2. 点击 **+** → **Chroma Key (色度键)**
3. 选择 **Green**
4. 调整 **Similarity** 和 **Smoothness** 至满意

### 2.4 音频路由 (让 Zoom 对方听到 TTS 语音)

1. 在 OBS **Audio Mixer (音频混合器)** 中找到 "TalkingHead Avatar" 浏览器源的音频
2. 点击齿轮 → **Advanced Audio Properties (高级音频属性)**
3. 将浏览器源的 **Monitor** 设为 **Monitor and Output**
4. 在 OBS → **Settings (设置)** → **Audio (音频)**:
   - **Monitoring Device**: 选择 **BlackHole 2ch**

### 2.5 启动虚拟摄像头

1. OBS 主界面 → 点击 **Start Virtual Camera (启动虚拟相机)**

---

## Step 3: Zoom 配置

### 3.1 选择虚拟摄像头

1. Zoom → **Settings (设置)** → **Video (视频)**
2. **Camera**: 选择 **OBS Virtual Camera**

### 3.2 选择虚拟麦克风 (音频路由)

1. Zoom → **Settings (设置)** → **Audio (音频)**
2. **Microphone**: 选择 **BlackHole 2ch**
3. 这样 TTS 生成的语音会通过 OBS → BlackHole → Zoom 传递给对方

### 3.3 同时自己也能听到

如果使用了聚合音频设备：
- macOS **System Preferences → Sound → Output**: 选择 "Zoom AI Output" 聚合设备

---

## 常见问题

### Q: 浏览器源显示黑屏？
- 确认 TalkingHead 服务已启动 (`http://localhost:8765` 可访问)
- 在 OBS 中右键浏览器源 → **Refresh**
- 检查 OBS 浏览器属性中 URL 是否正确

### Q: 虚拟人模型加载很慢？
- 首次加载 GLB 模型 (~37MB) 需要几秒，后续会使用缓存
- 确认本地服务正常运行

### Q: Zoom 中看不到虚拟摄像头？
- 确认 OBS 已启动虚拟相机
- macOS 可能需要授权 OBS 摄像头权限：System Preferences → Security & Privacy → Camera

### Q: 对方听不到 TTS 声音？
- 确认 BlackHole 已安装
- 确认 OBS Audio Monitoring Device 设置为 BlackHole
- 确认 Zoom Microphone 设置为 BlackHole
- 测试：在 Zoom 音频设置中说话，看音量条是否有反应

---

## 完整流程示例

```bash
# 终端 1: 启动 TalkingHead 服务
uv run python -m zoom_ai.cli start-avatar-server

# 终端 2: 测试发送语音（可选）
# Python 交互：
python3 -c "
import asyncio
from zoom_ai.talking_head import TalkingHeadServer

async def main():
    server = TalkingHeadServer()
    await server.start()
    # 等待 OBS 浏览器连接
    await asyncio.sleep(5)
    # 发送测试语音
    await server.speak('你好，这是一个测试')
    await asyncio.sleep(10)
    await server.stop()

asyncio.run(main())
"
```

然后在 OBS 中：
1. 添加浏览器源 → `http://localhost:8765`
2. 启动虚拟相机
3. 在 Zoom 中选择 OBS Virtual Camera
