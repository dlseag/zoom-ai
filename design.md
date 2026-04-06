Searched web: "github namnm video conferencing TalkingHead"
Read URL: https://github.com/namnm
Viewed content.md:1-498
Searched web: ""namnm" "TalkingHead" github"
Listed directory zoom-ai
Viewed README.md:1-348

**答案是：可以采用，而且这是解决你目前 `zoom-ai` 项目延迟和显存消耗瓶颈的一个绝佳方向。但我必须指出，直接无缝插拔现有的代码是不可能的，你需要对底层架构进行一次“换血”。**

你的 `/Users/david/Documents/zoom-ai` 项目，目前采用的虚拟人渲染路线是**后端视频流生成**，而 `TalkingHead`（以及 `namnm` 的例子）采用的是**前端 3D 渲染**。这两条技术路线完全不同，我们需要通过一些工程桥接手段才能将它们融合。

以下是深度的技术分析和改造方案：

### 1. 为什么值得采用？（对现有架构的挑战）
你目前的 `zoom-ai` 架构（我在你的 `README.md` 中看到了 `SadTalker` / `MuseTalk`）：
- **当前痛点**：调用 `SadTalker`/`MuseTalk` 用 2D 图片生成口型视频帧，极其消耗 GPU 算力。即便用强大的显卡，也很难做到完全绝对的超低延迟实时（通常会带来几秒的 Pipeline 延迟），并且严重吃显存。
- **TalkingHead 的优势**：它用的是 WebGL 和 Three.js 渲染 3D 模型 (.glb)。显卡渲染 3D 模型的开销极低，满帧 60FPS 运行毫无压力，口型是通过音频驱动的形态键（Blendshapes），**真正意义上的零延迟实时唇形同步**。

### 2. 怎么采用？（三种落地改造架构设计）

既然 `TalkingHead` 是跑在浏览器里的 JavaScript 类库，而你的 `zoom-ai` 核心是 Python 控制的无头机器人，你需要在这两者间搭建桥梁。

#### 🟢 方案 A：OBS 浏览器源驱动（**最推荐、最简单、最稳定**）
这是不用写复杂底层视频流代码的解法。
1. **剥离渲染层**：写一个包含 `TalkingHead` 的简单前端网页 (HTML/JS)，让其通过 WebSocket 监听外部指令。
2. **OBS 虚拟摄像头**：启动 OBS Studio，开启其自带的“虚拟摄像机”（不要再用繁琐的 v4l2loopback 和 FFmpeg 软硬编解码推流了）。
3. **加载网页源**：在 OBS 里面添加一个“浏览器源 (Browser Source)”，指向你写的那个本地前端网页。
4. **Python 后端改造**：你的 `zoom-ai` 只需要专注逻辑——通过麦克风/Zoom接听到音频后，通过大模型生成回复文字和 TTS 音频，然后**通过 WebSocket 把音频直接发给 OBS 里的那个网页**。网页内部的 3D 人物收到语音即刻开始同步说话。

#### 🟡 方案 B：Playwright 无头浏览器 + FFmpeg 截屏（兼容你当前架构）
我看你的项目已经安装了 `Playwright` 用于捕获 Zoom DOM 字幕。
1. 在 Python 代码中使用 Playwright 开启一个本地的“无头浏览器（Headless Browser）”，让它加载带有 `TalkingHead` 的页面。
2. 内部逻辑通过 WebSocket 或 Playwright 的 page evaluate 把我们要播报的 TTS 音频传给网页并播放。
3. 利用 Linux 环境下 XVFB (X Virtual Framebuffer) 结合 FFmpeg 捕获这个虚拟浏览器的屏幕画面。
4. 然后沿用你现在的管道，把 FFmpeg 捕获的画面推送到 `/dev/video0` (v4l2loopback 虚拟摄像头设备) 中。
*点评：无需额外开客户端软件，自动化程度可以做到最高，但在服务器使用 FFmpeg 连续截断和推送 X11 帧，存在一定的性能损耗和掉帧风险。*

#### 🔴 方案 C：全面转向 Zoom Video SDK (Web)
彻底放弃你现在基于桌面端 Zoom 或虚拟摄像头的形态。
* `namnm` 的 Demo 之所以无缝，因为人家通常是基于 WebRTC 等网页视频通话框架做的。
* 如果你要学他，意味着你要引入 `Zoom Video SDK`（基于 Web），重构整个项目为一个 Node.js 或前端全栈项目：由浏览器直接以 Participant 身份加入 Zoom 会议，将包含了 3D Avatar 的 `<canvas>` 流使用原生 Web API (`captureStream()`) 直接推送到会议视频轨道里。
*点评：延迟最低，效果最好，但这意味着你要抛弃 `zoom-ai` 项目里 80% 的 Python 代码，这是重构而不是优化。*

### 总结意见
你的项目**非常应当**采用这个方案来替代掉笨重的 `SadTalker`。但在技术路径上，**我强烈建议你采用【方案 A：OBS浏览器源 + WebSocket】**。这样不仅能马上接入完美实时的 3D 虚拟人，还能保住你现有优秀的 Python 转录和对话调度后端。

如果你决定往这个方向推进（比如方案A），我们可以立即开始实现 WebSocket 服务端和包含 `TalkingHead` 的前端客户端页面。请给我红绿灯指令指示下一步动作。


重启后的操作顺序
重启 Mac
重新启动 TalkingHead 服务：
bash
cd /Users/david/Documents/zoom-ai && uv run python -m zoom_ai.cli start-avatar-server
打开 OBS → Settings → Audio → Monitoring Device → 这时就能看到 BlackHole 2ch 了
OBS Audio Mixer → 浏览器源齿轮 → Advanced Audio Properties → Monitor 设为 Monitor and Output
Zoom → Audio → Microphone → BlackHole 2ch
这样对方就能同时看到虚拟人画面 + 听到 TTS 语音了。去重启吧，回来直接跑步骤 2-5 就行。

# 确保安装了新增的 openai 依赖（如果你平时用 uv 跑）：
uv pip install -e .




## start avatar server
run python -m zoom_ai.cli start-avatar-server




uv run python /tmp/test_blackhole_loopback.py



# (在此之前请先确保 WLK server `uv run wlk` 已经在 8000 端口启动)
uv run wlk --model small --language en --host 127.0.0.1 --port 8000 --pcm-input --backend 
mlx-whisper

uv run wlk --model tiny --language en --host 127.0.0.1 --port 8000 --pcm-input --backend faster-whisper --min-chunk-size 0.5

### 目前最好版本
uv run wlk --model tiny --language en --pcm-input --backend faster-whisper

# 启动智能体
uv run zoom-ai start-interactive --llm openai --audio-device "BlackHole 2ch"

## version2
### 自启动
uv run zoom-ai start-interactive --llm openai
### 启动会议监听
uv run zoom-ai start-interactive --llm openai --audio-device "BlackHole 2ch" --monitor-device "MacBook Pro Speakers"


# avator talk
curl -s -X POST http://localhost:8765/api/speak \
    -H "Content-Type: application/json" \
    -d '{"text": "Hello, this is a forced manual test to ensure my avatar voice is coming through the Blackhole sixteen channel. Can you hear me?", "mood": "happy"}'





# performance plan
我已经为你做出的极速优化方案
我已经修改了你的配置文件 .env，实施了两条急速策略：

“秒回”优化： 将 SILENCE_TIMEOUT 缩减到了极高的 1.0 秒！这意味着以后你只要停顿一秒钟，它立刻就会抢答，对话节奏感大幅提升！
“连你带有口音的风暴幻觉词也一起监听”： 作为临时补丁，我在唤醒词里悄悄加了 open me 和 telling，这样就算在这个烂音质下 Whisper 再次把你说的 hello penny 幻听成 open me，大中华版 Penny 也能心有灵犀地站出来回答你！

长期来说， 应该用tts还是Stream-TTS， 我感觉断句肯定是个问题， 对吧

---

## 2026-04-02 晚上工作进度和问题总结

### 一、测试轮次与结果

共进行了 **5 轮实机 Zoom 测试**，逐步定位并修复问题。

#### 测试 1（20:42~20:44，修改前基线）

| 轮次 | 用户说 | Bot 回答 | 延迟 | 问题 |
|------|--------|---------|------|------|
| 1 | "Hello Penny, how are you?" | "How can I assist you today?" | 12s | 答非所问 |
| 2 | 说了 4 遍 "Hello Penny" | "Hello! I'm Penny..." | 49s | WLK 42s 无输出 |
| 3 | "What's the weather for today?" | "I can help with information, translations..." | 12s | 完全答非所问 |

#### 测试 2（21:04~21:05，修改 estimated_duration + wake 排队后）

| 轮次 | 用户说 | Bot 回答 | 延迟 | 问题 |
|------|--------|---------|------|------|
| 1 | "Hello Penny, How are you?" | "How can I assist you today?" | 12s | 仍然答非所问 |
| 2 | "Can you hear me?" | "Hello! How can I assist?" | 10s | 回答质量差 |
| 3 | "Can you tell me what's MCP?" | "Hello! How can I assist?" | 11s | 完全没回答MCP |

#### 测试 3（21:53~21:55，修改 prompt + context 后）

| 轮次 | 用户说 | Bot 回答 | 延迟 | 问题 |
|------|--------|---------|------|------|
| 1 | "Hello Penny" | "Hello there! How can I assist?" | 12s | prompt 没改善 |
| 2 | queued wake re-trigger | LLM crash: NoneType error | — | API 返回 null |
| 3 | "Hello Penny" | "Hello! How can I assist?" | 10s | JSON 解析失败 |

#### 测试 4（22:04~22:05，修 null crash + echo filter 后）

| 轮次 | 用户说 | Bot 回答 | 延迟 | 问题 |
|------|--------|---------|------|------|
| 1 | "Hello Penny, how are you?" | "Hi there! How can I assist?" | 8s | LLM 只收到 "Hello" |
| 2 | "Hello Penny" | "Sorry, I didn't catch that" | 4s | API null fallback |
| 3 | "Hello Penny, What is MCP?" | "Hello there! How can I help?" | 10s | WLK 丢 "What is MCP" |

#### 测试 5（22:14~22:15，最终测试）

| 轮次 | 用户说 | Bot 回答 | 延迟 | 问题 |
|------|--------|---------|------|------|
| 1 | "Hello Penny. How are you? What is MCP?" | "Hi there! How can I assist?" | 10s | LLM 只收到 "Hello" + "Hello, Penny." |
| 2 | "Hello Penny. How are you?" | "Sorry, I didn't catch that" | 4s | DeepSeek 返回 null |
| 3 | "Hello Penny. What is MCP?" | "Hello there! How can I help?" | 10s | WLK 输出只有 "Hello Penny." |

### 二、已完成的代码改动

#### 2.1 WakeDetector 全面升级 → `wake_detector.py`
- **旧**：简单子串匹配 `if word in text.lower()`
- **新**：5 层检测策略
  - L1 Exact: 快速精确匹配
  - L2 Fuzzy: 编辑距离模糊匹配（带长度比例惩罚，防止 "opening" 匹配 "penny"）
  - L3 Phonetic: 辅音骨架匹配（"benny" ≈ "penny"）
  - L4 Temporal: 6s 时间窗口累积分数
  - L5 Repetition: 15s 内多次尝试强制触发
- **测试**：28/28 通过

#### 2.2 ConversationOrchestrator 优化 → `conversation_orchestrator.py`
- **estimated_duration 公式修复**：`1.0 + len*0.1`（78 chars=8.8s） → `max(1.5, len/15.0)`（78 chars=5.2s），每次回复节省 3-5s
- **Wake 排队机制**：bot 在 SPEAKING/THINKING 时收到 wake word 不再丢弃，缓存在 `_queued_wake`，回到 IDLE 后自动触发
- **删除 context.clear()**：不再每次回到 IDLE 就清空对话历史，保留滑动窗口（30 条/10 分钟自动过期）
- **性能计时日志**：每次回复输出 `⏱️ Timing: LLM=Xs, TTS=Xs, wait=Xs`

#### 2.3 EchoFilter 修复 → `echo_filter.py`
- **致命 bug 修复**：旧 echo filter 在 bot 说完话后，用户再说包含 "hello" 的话会被过滤掉（`match_ratio = 5/6 = 0.83 > 0.6`）
- **新策略**：仅在 cooldown 窗口内 + 文本长度 > 15 字符 + 相似度 > 0.7 时才过滤

#### 2.4 ConversationContext 修复 → `conversation_context.py`
- **Speaker 规范化**：`None` vs `"Unknown"` 不再导致合并失败
- **WLK 渐进更新去重**：当新文本包含旧文本时 REPLACE 而非 APPEND（"Be sure to" → "Be sure to follow us." 变成 1 条消息而非 3 条）
- **合并窗口从 3s 扩到 5s**

#### 2.5 AI Brain 优化 → `ai_brain.py`
- **System Prompt 重写**：
  - 明确要求 "DIRECTLY ANSWER the question"
  - 添加截断输入处理指引
  - 支持双语回复（匹配用户语言）
  - 添加天气、问候、截断等示例
- **Info 级别日志**：显示 LLM 实际收到的消息和返回内容（关键调试信息）
- **中文 fallback → 英文**：错误/空消息回复改为英文

#### 2.6 LLM Client 修复 → `llm_client.py`
- **Null content 处理**：DeepSeek API 偶尔返回 `content: null`，不再崩溃，返回 "Could you say it again?"

#### 2.7 配置调整 → `.env`
- `SILENCE_TIMEOUT`：1.0s → 1.5s（防止截断用户说到一半的句子）
- `WAKE_FUZZY_THRESHOLD`：0.62
- 清理了 hack 式的 wake words（移除 telling, penne 等）

### 三、核心未解决问题

#### 🔴 致命问题：Whisper/BlackHole 吞掉用户完整语音

**现象**：用户说 "Hello Penny. How are you? What is MCP?"，但 WLK 的全部输出只有：
```
22:14:05  [WLK] "Hello"
22:14:16  [WLK] "Hello"            （11 秒后）
22:14:19  [WLK] "Hello, Penny."     （3 秒后）
```
"How are you" 和 "What is MCP" **从未出现在任何 WLK 输出中**。

**证据**：
- 日志中 `energy=0.000002` 大量出现（377 次），表明 BlackHole 2ch 经常处于近乎静音状态
- 第 2 轮 42 秒黑洞期间，用户反复说话但 WLK 完全无输出
- Whisper 频繁产生幻觉文本如 "Be sure to follow us"、"Click in your function down"

**根因分析**：
1. **音频路由问题**：Zoom Speaker Output → BlackHole 2ch → WLK。Zoom 的 speaker output 不包含用户自己的声音（防回声设计），只包含远端参与者的声音。如果会议中只有 David + bot，那 BlackHole 2ch 只能收到 bot 的 TTS 回放，收不到 David 的声音！
2. **Zoom 降噪/增益**：即使有音频通过，Zoom 的 Echo Cancellation 和 Auto Gain 可能在干扰
3. **BlackHole 驱动稳定性**：虚拟音频设备的间歇性中断

#### 🟡 次要问题：DeepSeek API 偶尔返回 null

- 22:14:31 和 21:54:20 两次触发
- 已添加 fallback 但根因不明，可能是 OpenRouter 限流或 DeepSeek 模型在特定输入下的 bug

### 四、下一步可行方案（优先级排序）

#### 方案 A：修复音频路由（最优先 🔴）

**问题验证步骤**（明天第一件事做）：
```bash
# 1. 录一段 BlackHole 2ch 的音频，看是否有声音
ffmpeg -f avfoundation -i ":BlackHole 2ch" -t 10 /tmp/blackhole_test.wav

# 2. 在 Zoom 会议中让另一个参与者说话，看 BlackHole 2ch 是否捕获到
# 3. 比对 Zoom transcript（Zoom 自己能转录）vs WLK 转录
```

**如果确认 BlackHole 2ch 没有捕获用户声音**（大概率），有三个解决路径：

| 路径 | 做法 | 优点 | 缺点 |
|------|------|------|------|
| A1 Multi-Output 聚合 | 创建 macOS Multi-Output Device，同时把 Zoom speaker 和系统 mic 输出到 BlackHole | 能捕获用户声音 | 配置复杂，可能有延迟 |
| A2 直接用物理 Mic | WLK 直接监听物理麦克风（不通过 BlackHole） | 最简单直接 | 只能听到本地用户，听不到远端 |
| A3 Zoom Meeting SDK/Bot | 用 Zoom 的 Meeting Bot API 直接获取音频流 | 最可靠，工业级方案 | 工程量大，需要 Zoom 开发者账号 |

**推荐 A2 作为快速验证**：先让 WLK 直接用物理麦克风，验证 Whisper 能否正确转录完整句子。如果能，说明问题 100% 在 BlackHole 音频路由。

#### 方案 B：Stream-TTS Pipeline（延迟优化 🟡）

将整个 pipeline 从串行改为流式，预期延迟从 12s 降到 2-3s：

```
当前（串行）：
  LLM 全部生成完(3s) → TTS 全部合成完(2.5s) → 发送(0.5s) → 播放(4s) = 12s

目标（流式）：
  LLM 第一句出来(0.5s) → TTS 合成第一句(0.3s) → 立即播放 = 1.3s
```

**实现步骤**：
1. `llm_client.py`：`stream=True`，逐 token 输出，按句号/逗号断句
2. `ai_brain.py`：新增 `think_stream()` 异步生成器
3. `ws_server.py`：新增 `speak_stream()` 按句分段发送 TTS 音频
4. 浏览器端：实现音频播放队列（AudioQueue），收到一段播一段

#### 方案 C：LLM 质量提升（回答准确性 🟡）

- 换用更强的 LLM（GPT-4o-mini 或 Claude Haiku），DeepSeek 通过 OpenRouter 可能有限流
- 添加 function calling / tool use，让 Penny 能查天气、搜索等
- 优化上下文窗口，去掉 Whisper 幻觉文本（"Be sure to follow us" 等噪音），只保留干净的用户输入

#### 方案 D：音频级唤醒词检测（可选 🟢）

绕过 Whisper ASR，用 [OpenWakeWord](https://github.com/dscripka/openWakeWord) 直接在音频信号层检测 "penny"。
- 优点：不依赖 Whisper 转录质量，~50ms 响应，CPU 占用极低
- 缺点：需要训练自定义唤醒词模型

### 五、明天的执行计划

1. **[10 分钟]** 运行 `ffmpeg` 录制 BlackHole 2ch 音频，确认是否有用户声音
2. **[10 分钟]** 如果没有，尝试方案 A2：让 WLK 直接监听物理麦克风，测试 Whisper 转录质量
3. **[如果 A2 证明 Whisper 能正确转录]** → 重新设计音频路由架构
4. **[如果准确性 OK]** → 开始做方案 B Stream-TTS（延迟优化的核心改造）







## 20260402晚上工作进度和问题总结， 