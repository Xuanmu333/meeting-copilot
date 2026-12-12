# 碳基到硅基 · 会议实时转写与会议纪要

会议录音、实时转写和说话人分离在本机完成。会后默认使用本地模型精修。可在「设置 → 语音与转写 → 会后精修」选择 GPT Transcribe。启用后，处理新录音、导入音频及重新转写时，应用会将本地识别到的发言片段发送给 OpenAI，按 API 用量计费。云端失败时保留本地文字稿。转写密钥可在设置页输入（仅本次运行有效），也可通过 `OPENAI_API_KEY` 环境变量提供。

会议纪要、实时追问和知识库归纳共用「设置 → AI 模型」。选择通义千问、DeepSeek、OpenAI、Claude 或 Gemini，填写该服务商提供的模型名称和 API Key，测试连接并保存即可。公司部署的模型使用「自定义 / 公司网关」填写接口地址与模型 ID。

**会中评审**　在「设置 → AI 模型」配置对话模型，开始会议时勾选「实时转写」和「AI 实时要点与评审追问」。首段转写出现后，助手会将近期文字发给该模型。有新发言时约每 45 秒更新一次，也可以手动刷新。右侧上方给出通用追问，下方按主题追问。助手从发言中识别主题，也可在会前或会中输入方向并点击「应用」。

> 项目代号：**碳基到硅基**（carbon-to-silicon）——把会议室里的声音，变成可检索、可追问的结构化信息。

- **语音识别**：在「设置 → 语音与转写」选择实时引擎。新配置默认千问 Qwen3-ASR-0.6B，本地按停顿分段出字幕，也可选 SenseVoice、Whisper 或 Paraformer。英文会议可选 Whisper 和 English。会后本地转写可独立选择。
- **说话人分离**：pyannote-segmentation-3-0 + ERES2Net 声纹，离线、不需要 HuggingFace token
- **会议纪要**：调用兼容 OpenAI 的 LLM 网关，一次调用产出结构化 JSON（概述 / 议题 / 行动项 / 决议 / 风险 / 参会人）
- **界面**：本地 HTTP 服务 + Chrome / Edge `--app` 独立窗口（无地址栏、无标签页），同时支持 **Windows** 与 **macOS**

---

## 一、快速开始

### macOS / Linux

```bash
# 1. 创建虚拟环境并安装依赖
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 2. 下载本地语音模型（首次运行）
.venv/bin/python setup_models.py

# 3. 启动界面（自动从 config.example.json 生成 config.json）
./run_app.sh
```

在 Mac 上第一次试录时，在「实时转写」页选择本机麦克风。没有回环设备时，系统声音一栏会显示「仅录麦克风」。点「开始转写」，按 macOS 提示允许麦克风访问，说一句话，再点「结束转写」。处理完成后可在会议记录中回放录音、核对文字稿。录音和转写可以在没有 LLM 密钥的情况下使用。

### Windows

安装 64 位 Python 3.12，在项目目录打开 PowerShell，执行以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe setup_models.py
.\.venv\Scripts\python.exe setup_models.py --check
.\run_app.bat
```

在项目目录运行以下命令，可用模型自带的中文样音测试 Windows 批处理入口，并核对生成的 JSON 和 Markdown 文字稿。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_transcription.py -v
```

首次验证可在「实时转写」页选择麦克风，系统声音选「不录系统声音」，点「开始转写」并说一句话，再点「结束转写」。若要同时录入远端会议，从系统声音列表选择正在播放会议的扬声器或耳机回环设备。要单独验证识别引擎，也可以用「导入本地音频」选取 `models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/test_wavs/zh.wav`，处理完毕后查看原文转写。

程序会：

1. 首次启动自动从 `config.example.json` 生成 `config.json`
2. 在 `127.0.0.1:8765` 起本地服务（端口被占用时自动往后找空闲端口）
3. 用 Chrome / Edge 的应用模式打开独立窗口，并按屏幕缩放居中显示
4. 找不到 Chrome / Edge 时退回系统默认浏览器

关闭窗口，或点界面右上角的「退出程序」，服务就会结束。

### 命令行参数

```bash
# 指定端口 / 窗口尺寸
python app.py --port 8765 --width 1560 --height 980

# 只起服务不弹窗口（调试用）
python app.py --no-window --port 8765
```

---

## 二、界面说明

| 页面 | 能做什么 |
|---|---|
| **实时转写** | 开始/暂停/结束录音，支持麦克风静音、实时字幕条、立即刷新实时洞察、标记重点；实时显示逐句转写 + 说话人标签；结束后按设置自动精修（重识别 + 说话人分离 + 生成纪要） |
| **会议记录 → 查看纪要** | 顶部可快速切换会议；三个标签页：会议纪要（概述/议题/行动项表/决议/风险）、原文转写（可搜索、点击跳转录音播放）、摘要幻灯片（支持导出独立 HTML 幻灯片）；支持编辑、重新生成、复制纪要、导出（Markdown / HTML 幻灯片 / 纯文本 / JSON）、上传/下载会议附件、生成汇报邮件与「问这次会议」 |
| **会议记录** | 列出所有会议，搜索、按时间/时长/名称排序；支持导入音频、回收站恢复与清空；点开详情可改名、重命名/合并说话人、重新转写、点击转写跳转回放录音、打开文件夹、移入回收站 |
| **知识库** | 跨会议全文检索（命中带会议名、时间、发言人、时间戳）；支持多轮追问 AI 汇总历史会议回答问题 |
| **待跟进** | 新建跟进事项，按状态查看、补充结论和结案 |
| **设置** | AI 模型、语音与转写、显示与输出、数据与应用。说话人和识别性能归在语音与转写内 |

多个窗口可以同时开着：任何窗口都会持续轮询 `/api/state`，在 A 窗口开的会，B 窗口立刻能看到。

---

配置 AI 对话模型后，实时助手根据本场发言生成通用追问，并自动识别议题，也可以手动指定主题。知识库开启「自动归纳并建立索引」后，会中追问会参考相关历史方法及原文依据。

在「知识库 → 上传文档」可多选 UTF-8 Markdown 或 TXT 文件，每份最多 2 MB。也可通过本机接口 `POST /api/wiki/materials/upload?filename=<URL 编码的文件名>` 上传，Content-Type 为 `application/octet-stream`，请求体为文件原始字节。成功返回资料 ID，可以在「查看原始资料」核对原文。

### 本地会议 Wiki

在「知识库 → 后台归纳与来源范围」选择纳入的历史会议和整理模式，然后点击「应用」。新完成的文字稿会自动纳入。后台约每 30 秒检查一次，新增或修订会议会更新相关知识页。知识库保存在当前录音目录的 `.meeting-wiki/` 内，Markdown 页面位于 `pages/`。每个录音目录有自己的知识库与会议范围。

- **仅在本地建立索引**使用最终文字稿和时间戳生成会议来源页，支持在知识库搜索后点击原话跳转。本模式下会中评审只使用本场发言；主动使用「向知识库提问」会把相关文字发给已配置的对话模型。
- **自动归纳并建立索引**通过「设置 → AI 模型」中的模型提炼提问方法、问题与解决、人物思路。多场会议出现同一主题时，系统会将有来源的状态变化、联系和证据缺口写回主题页，并供会中追问使用。选用远程模型时，选中的文字材料会发送到该网关。要完全在本机归纳，可配置本机 Ollama 的对话模型及网关 `http://127.0.0.1:11434/v1`。BGE-M3 用于检索，归纳需要可生成文本的模型。
- 在 PATH 中找到 GBrain CLI 时，应用建立独立的本地 PGLite 索引。如果首次建库时本机 Ollama 已提供 `bge-m3`，就启用向量与关键词混合召回。候选原话由本地 rerank 服务（如已配置在 8081 端口）或 BGE-M3 相似度重新排序。缺少 GBrain 时可直接使用本地文字检索。查看「知识库」内状态可了解当前引擎。

## 三、设备选择（重要）

程序同时录两轨：

- **系统轨（sys）**：远端声音。Windows 通过回环设备（WASAPI loopback / 立体声混音）采集；macOS 默认不提供系统回环，如需采集远端声音可安装虚拟声卡（如 BlackHole 2ch，程序会自动识别进回环列表），或仅选麦克风单轨录制。
- **麦克风轨（mic）**：你自己说话。两轨均可单独选择「不录此轨」。

在「实时转写」页展开「录音设备」可以看到本机可选项：

- 系统声音回环：`Realtek HD Audio 2nd output (Realtek(R) Audio)`（默认）、`扬声器 (Realtek(R) Audio)`、`G27q-20 (HD Audio Driver for Display Audio)`
- 麦克风：`麦克风 (Realtek(R) Audio)`（默认）、`麦克风阵列 (适用于数字麦克风的英特尔® 智音技术)`

> **USB-C 耳机麦克风没出现在设备列表里**，对着耳机说话录不到音。需要在 *Windows → 设置 → 系统 → 声音 → 输入* 里把耳机选为默认输入，或改用有线耳机。列表里没有就说明系统层面没识别到它。

界面提供「测试」按钮：播放一段测试语音，同时看电平条有没有反应，可以先验证麦克风再开正式会议。

---

## 四、产物说明

每场会议一个目录，目录名是 ASCII（中文标题存在 `session.json` 里，避免各种工具处理中文路径出问题）：

```
recordings/20261210-163348_PDC_TPM/
├── sys.wav            # 系统声音（远端）
├── mic.wav            # 麦克风（本地）
├── session.json       # 会议元信息：标题、时间、说话人名册、任务状态
├── realtime.jsonl     # 实时转写逐行流水
├── transcript.md      # 精修后的文字稿（带说话人）
├── transcript.json    # 文字稿结构化版本
├── summary.json       # 结构化纪要（概述/议题/行动项/决议/风险/参会人）
└── summary.md         # 纪要 Markdown
```

---

## 五、配置

改 `D:\录音\config.json`（也可以直接在界面的「设置」页改，保存后下一场会议生效）。常用项：

```jsonc
{
  "asr":  { "backend": "sensevoice", "max_chunk_seconds": 8 },
  "hotwords": "",                       // 行业黑话 / 产品名 / 人名，识别和总结都会用
  "llm":  { "base_url": "...", "model": "...", "proxy": "http://<公司代理>:3128" }
}
```

- `asr.backend`：`sensevoice`（中文默认）/ `paraformer` / `whisper`（英文多语种更强）
- 选用 Whisper 时，先在项目虚拟环境中运行 `python -m pip install faster-whisper`，再运行 `python setup_models.py` 准备该引擎的模型。
- 识别模型切到 ≤8 秒片段是有意为之：SenseVoice 这类非自回归模型处理长音频会明显退化（实测整段 18 秒只输出最后一句），程序会先按静音切成话轮再识别
- `llm.proxy`：公司网络要求使用代理时填写。

---

## 六、命令行模式（原有用法保留）

```powershell
# 录一段音（双轨）
& 'C:\Python314\python.exe' 'D:\录音\voice_record.py' --duration 60 --name my_meeting

# 转写 + 说话人 + 总结
& 'C:\Python314\python.exe' 'D:\录音\transcribe.py' 'recordings/my_meeting'

# 只检查模型是否就绪
& 'C:\Python314\python.exe' 'D:\录音\setup_models.py' --check
```

---

## 七、常见问题

**界面显示"系统声音一直没有信号"** —— 回环设备选错了，或远端本来就没声音。换一个回环设备重新试。

**录音有回声/自己声音被录两遍** —— 本来就是双轨：远端走回环、本地走麦克风。导出时注意选对轨。

**纪要里字段缺失 / JSON 解析失败** —— 已做三级降级：补结尾括号 → 让模型自己修 → Markdown 兜底。若仍异常，点「重新生成」。

**LLM 报"无效的令牌"** —— 代理没生效。检查 `llm.proxy` 或系统 `HTTP_PROXY`。

**双击后没弹出窗口** —— 通常是上次运行残留的 Edge 进程挡住了。程序会弹窗提示，关掉所有 Edge 窗口再双击一次即可；已经开着窗口时再双击只会把窗口提到前台，不会开第二个。

**看不到历史会议** —— 数据都在 `recordings/` 下；「删除会议」是移到 `recordings/.trash`，没有真正删。

**想重来一次** —— 删掉 `recordings/` 下的会议目录即可（`recordings/.trash` 是回收站，可以一起清）。

---

## 八、目录结构

```
D:\录音\
├── app.py              # 入口：起服务 + 开独立窗口
├── server.py           # 本地 HTTP 服务 + JSON API（只监听 127.0.0.1）
├── session_manager.py  # 录音状态机、实时转写、说话人名册、标记、电平告警
├── insights.py         # LLM：结构化纪要 / 实时要点 / 汇报邮件 / 会议问答
├── voice_record.py     # 双轨录音引擎
├── transcribe.py       # 转写 + 说话人分离 + 总结管线
├── common.py           # 配置、日志、公共工具
├── setup_models.py     # 模型下载与检查
├── web/                # 前端（index.html / app.css / app.js）
├── models/             # ONNX 模型
├── recordings/         # 会议产物
└── logs/app.log        # 运行日志
```
