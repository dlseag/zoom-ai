# Zoom-AI V2 智能交互架构图

## 系统架构总览

```mermaid
flowchart TB
    subgraph SOURCE["🎧 音频源"]
        direction LR
        ZM["🎙️ Zoom Meeting<br/>(对方的语音)"]
        SA["🔊 系统音频<br/>(BlackHole Loopback)"]
    end

    subgraph INPUT["📥 输入提取层 (Input Layer)"]
        WLK["⭐ WhisperLiveKit<br/>(超低延迟流式转录 + Speaker ID)"]
    end

    subgraph ORCH["🎛️ 编排层 (Orchestrator)"]
        direction LR
        EF["🔇 回声过滤器<br/>EchoFilter<br/>三层防护"]
        WD["🎯 唤醒词检测<br/>WakeDetector"]
        SM["🔄 状态机<br/>StateMachine"]
    end

    subgraph BRAIN["🧠 智能处理层 (Brain)"]
        LLM["🤖 AI 大脑<br/>(Gemini / GPT / Ollama)"]
        CTX["📝 对话上下文管理<br/>ConversationContext"]
    end

    subgraph OUTPUT["📤 输出层 (Output Gen)"]
        direction LR
        TTS["🗣️ Edge TTS<br/>语音合成"]
        TH["👤 TalkingHead 3D<br/>(WebGL / Three.js)"]
    end

    subgraph DELIVERY["📡 推流与输出"]
        direction LR
        OBS_V["📹 OBS 虚拟摄像头<br/>→ Zoom 视频"]
        OBS_A["🔊 BlackHole 2ch<br/>→ Zoom 麦克风"]
    end

    ZM -->|实时音频流| WLK
    SA -->|实时音频流| WLK
    WLK -->|"Text + Speaker ID"| EF
    EF -->|过滤后文本| WD
    WD -->|匹配唤醒| SM
    SM -->|"需要AI回应"| LLM
    CTX ---|上下文| LLM
    LLM -->|"AIResponse<br/>(text + mood + gesture)"| TTS
    TTS -->|"音频 + WebSocket"| TH
    TH -->|OBS Browser Source| OBS_V
    TTS -->|音频输出| OBS_A

    OBS_V -->|视频画面| ZM
    OBS_A -->|语音| ZM

    style SOURCE fill:#FFF9C4,stroke:#F9A825,color:#333
    style INPUT fill:#E1F5FE,stroke:#0288D1,color:#333
    style ORCH fill:#FFF3E0,stroke:#EF6C00,color:#333
    style BRAIN fill:#E8F5E9,stroke:#2E7D32,color:#333
    style OUTPUT fill:#F3E5F5,stroke:#7B1FA2,color:#333
    style DELIVERY fill:#E0F2F1,stroke:#00695C,color:#333
```

## 状态机流转

```mermaid
stateDiagram-v2
    [*] --> IDLE: 系统启动

    IDLE --> LISTENING: 检测到唤醒词
    IDLE --> IDLE: 未唤醒的语音(忽略)

    LISTENING --> THINKING: 静默 2s / 语句结束
    LISTENING --> IDLE: 超时 30s 无有效输入

    THINKING --> SPEAKING: LLM 返回 AIResponse
    THINKING --> IDLE: LLM 错误 / 空回复

    SPEAKING --> IDLE: TTS 播放完毕 + 1.5s 冷却
    SPEAKING --> SPEAKING: 回声过滤(屏蔽自身语音)

    note right of IDLE
        虚拟人: 待机动画
        表情: neutral
    end note

    note right of LISTENING
        虚拟人: 注视说话人
        表情: neutral → 微笑
    end note

    note right of THINKING
        虚拟人: 思考表情
        表情: thinking 🤔
    end note

    note right of SPEAKING
        虚拟人: 唇形同步
        EchoFilter: 激活
    end note
```

## 回声消除三层防护

```mermaid
flowchart LR
    IN["转录文本输入"]

    subgraph L1["第1层: 状态门控"]
        G1{"当前状态<br/>== SPEAKING?"}
    end

    subgraph L2["第2层: 冷却窗口"]
        G2{"距上次说完<br/>< 1.5s?"}
    end

    subgraph L3["第3层: 文本相似度"]
        G3{"与刚才说的话<br/>相似度 > 70%?"}
    end

    PASS["✅ 通过 → 进入编排"]
    DROP["❌ 丢弃 (回声)"]

    IN --> G1
    G1 -->|是| DROP
    G1 -->|否| G2
    G2 -->|是| DROP
    G2 -->|否| G3
    G3 -->|是| DROP
    G3 -->|否| PASS

    style DROP fill:#FFCDD2,stroke:#C62828,color:#333
    style PASS fill:#C8E6C9,stroke:#2E7D32,color:#333
```

## 完整数据流示例

```mermaid
sequenceDiagram
    participant User as 会议参与者
    participant Zoom as Zoom Meeting
    participant WLK as WhisperLiveKit
    participant Orch as Orchestrator
    participant Brain as AI Brain (LLM)
    participant TTS as Edge TTS
    participant TH as TalkingHead 3D
    participant OBS as OBS Studio

    User->>Zoom: "小助手，今天A股跌了多少？"
    Zoom->>WLK: 系统音频流
    WLK->>Orch: {text: "小助手今天A股跌了多少", speaker: "Speaker 0"}

    Note over Orch: EchoFilter: 状态=IDLE, 通过 ✅
    Note over Orch: WakeDetector: "小助手" 命中 ✅
    Note over Orch: StateMachine: IDLE → LISTENING

    Orch->>Orch: 等待 2s 静默...
    Note over Orch: StateMachine: LISTENING → THINKING

    Orch->>TH: setMood("thinking")
    Orch->>Brain: think(context)
    Brain->>Brain: 调用 Gemini API

    Brain->>Orch: {text: "根据今天的行情...", mood: "neutral"}
    Note over Orch: StateMachine: THINKING → SPEAKING
    Note over Orch: EchoFilter: 开始屏蔽

    Orch->>TTS: speak("根据今天的行情...")
    TTS->>TH: base64 audio + WebSocket
    TH->>OBS: 3D虚拟人唇形同步画面
    OBS->>Zoom: 视频(虚拟摄像头) + 音频(BlackHole)
    Zoom->>User: 看到虚拟人说话 + 听到语音

    Note over Orch: TTS播放完毕 + 1.5s冷却
    Note over Orch: StateMachine: SPEAKING → IDLE
    Note over Orch: EchoFilter: 解除屏蔽
```
