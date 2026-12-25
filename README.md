# Meeting Copilot · 会议实时转写与会议纪要

会议录音、实时转写和说话人分离在本机完成。会后默认使用本地模型精修。可在「设置 → 语音与转写 → 会后精修」选择 GPT Transcribe。启用后，处理新录音、导入音频及重新转写时，应用会将本地识别到的发言片段发送给 OpenAI，按 API 用量计费。云端失败时保留本地文字稿。转写密钥可在设置页输入（仅本次运行有效），也可通过 `OPENAI_API_KEY` 环境变量提供。

会议纪要、实时追问和知识库归纳共用「设置 → AI 模型」。选择通义千问、DeepSeek、OpenAI、Claude 或 Gemini，填写该服务商提供的模型名称和 API Key，测试连接并保存即可。公司部署的模型使用「自定义 / 公司网关」填写接口地址与模型 ID。

**会中评审**　在 Home 开启 Live transcription 和 AI copilot。左侧按说话人显示实时转写。中间显示通用追问和主题追问，支持自动识别主题和手动指定方向。首段发言出现后，助手会将近期文字发给配置的对话模型。有新发言时约每 45 秒更新一次，也可以手动刷新。会中 Bookmark 只标记时间点。说话人管理、会议要点和行动项在会后打开 Meetings 查看。

**会中知识问答**　右侧的 Q 根据最近发言归纳。系统从项目范围内检索证据，核对版本、阶段和温度等条件，A 只展示可回查的原文。资料冲突时列出分歧，证据不足时提示未找到。启用 Auto-summarize 且已配置模型时，系统还会把问题、最近几句发言和候选原文发给所选模型复核。模型只能选择原文编号，校验失败时不展示答案。Local index 仅在本机筛选原文。

在 **Knowledge → Sources & indexing → Included sources and projects** 为历史会议和文档填写统一的项目代号并点 **Apply changes**。也可留空，系统会尝试根据标题和原文识别。会中可在右栏 **Project** 输入相同代号并点 **Lock**，点 **Auto** 恢复自动识别。锁定仅对本场右栏生效。已明确项目时不会回退到全库。库中已有项目但讨论归属不明时会提示选项目。会议和资料都无项目线索时，只能按问题和条件匹配未标注的资料。

有新发言时右栏通常间隔 15 秒检查一次，等待正在生成的问题并在新归纳到达时更新。也可点 **Refresh** 手动检索。同一项目的相同问题会更新原条目，其他问答依次追加。问答仅保存在当前页面，刷新网页、结束会议或切换知识库范围会清空列表。

**连续开会**　录音保存后，点击 **Start another meeting** 即可开始下一场。上一场的说话人分离在独立进程中运行，文字稿精修和纪要也会在后台继续。可在 **Meetings** 查看各场进度。默认分离模型会报告当前音轨已处理的语音窗口数和总窗口数。请保持应用运行，退出会中断未完成的任务。

- **语音识别**：在「设置 → 语音与转写」选择实时引擎。新配置默认千问 Qwen3-ASR-0.6B，本地按停顿分段出字幕，也可选 SenseVoice、Whisper 或 Paraformer。英文会议可选 Whisper 和 English。会后本地转写可独立选择。
- **说话人分离**：pyannote-segmentation-3-0 + ERES2Net 声纹，离线、不需要 HuggingFace token
- **会议纪要**：长会议分批生成概述、议题、行动项、决议、风险和参会人观点。上下文超限时缩小批次，失败后保留转写和已完成的批次，可重新生成纪要继续处理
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

安装 64 位 Python 3.12，在项目目录打开 PowerShell。以下命令会按现有配置安装模型，并额外准备会后精修用的 Qwen3-ASR 1.7B。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe setup_models.py --large
.\.venv\Scripts\python.exe setup_models.py --large --check
.\run_app.bat
```

下载不会更改引擎选择。在 **Settings → Speech & transcription → Recognition** 中，将 **Live engine** 设为 **Qwen3-ASR 0.6B**，将 **Post-meeting engine** 设为 **Qwen3-ASR 1.7B**，然后保存。若只需本地处理语音，保留 **Cloud refinement → Local models only**。

录音和导入 16 位 PCM WAV 无需 FFmpeg。导入 MP3、M4A 或 OGG 前，请将 FFmpeg 的 `bin` 目录加入 `PATH`，重新打开 PowerShell，运行 `ffmpeg -version` 确认能找到程序，然后重新启动 Meeting Copilot。

以下命令分别验证 Windows 批处理入口和 SenseVoice 中文样音转写。验证 1.7B 时，请按下方说明导入样音。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_windows_launch.py -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_transcription.py -v
```

首次验证可在 **Home** 选择麦克风，将 **System audio** 设为 **Don’t record system audio**，点 **Start recording** 并说一句话，看到实时字幕后点 **End meeting**。要同时录入远端会议，选择正在播放会议的扬声器或耳机回环设备。也可以点 **Import audio** 导入 `models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/test_wavs/zh.wav`，处理完成后在 **Meetings** 中检查文字稿是否包含“早上”和“下午”。

程序会：

1. 首次启动自动从 `config.example.json` 生成 `config.json`
2. 在 `127.0.0.1:8765` 起本地服务（端口被占用时自动往后找空闲端口）
3. 用 Chrome / Edge 的应用模式打开独立窗口，并按屏幕缩放居中显示
4. 找不到 Chrome / Edge 时退回系统默认浏览器

窗口已打开时，再次运行启动脚本会切回原窗口。退出时请点左下角的 **Quit** 并关闭窗口，仅关闭浏览器窗口可能让服务继续运行。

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
| **实时转写** | 开始/暂停/结束录音，支持麦克风静音、实时字幕条、刷新追问和知识库提示、标记重点；实时显示逐句转写 + 说话人标签；结束后按设置自动精修（重识别 + 说话人分离 + 生成纪要） |
| **会议记录 → 查看纪要** | 查看概述、议题、行动项、决议、风险和摘要幻灯片，识别或合并说话人，搜索原文并跳转录音。支持编辑、重新生成、复制纪要、上传和下载附件、生成汇报邮件与会后问答。点击 Export 直接下载 Markdown 纪要 |
| **会议记录** | 列出所有会议，搜索、按时间/时长/名称排序；支持导入音频、回收站恢复与清空；点开详情可改名、重命名/合并说话人、重新转写、点击转写跳转回放录音、打开文件夹、移入回收站 |
| **知识库** | 跨会议全文检索（命中带会议名、时间、发言人、时间戳）；支持多轮追问 AI 汇总历史会议回答问题 |
| **设置** | AI 模型、语音与转写、显示与输出、数据与应用。说话人和识别性能归在语音与转写内 |

多个窗口可以同时开着：任何窗口都会持续轮询 `/api/state`，在 A 窗口开的会，B 窗口立刻能看到。

---

配置 AI 对话模型后，实时助手根据本场发言生成通用追问，并自动识别议题，也可以手动指定主题。知识库开启「自动归纳并建立索引」后，会中追问会参考相关历史方法及原文依据。

在 Home 或 Meetings 点击 **Import audio**，可导入 16 位 PCM WAV、MP3、M4A 或 OGG。网页按块上传，原文件上限 4 GiB，非 WAV 格式需 FFmpeg。勾选自动转写后按设置生成纪要。转写完成后，已开启的知识库会自动纳入文字稿。长音频的说话人分析仍需要整轨内存。

在「知识库 → 上传文档」可多选 UTF-8 Markdown 或 TXT 文件，每份最多 2 MB。也可通过本机接口 `POST /api/wiki/materials/upload?filename=<URL 编码的文件名>` 上传，Content-Type 为 `application/octet-stream`，请求体为文件原始字节。成功返回资料 ID，可以在「查看原始资料」核对原文。

### 本地会议 Wiki

在 **Knowledge → Sources & indexing** 选择整理模式与来源，点 **Apply changes**。最终文字稿保存后会立即通知后台，会议纪要生成失败也能归纳。启动时和运行期间约每 30 秒还会检查遗漏的资料。知识库保存在当前录音目录的 `.meeting-wiki/` 内，Markdown 页面位于 `pages/`。每个录音目录有自己的知识库与会议范围。

左侧栏显示排队、索引、AI 归纳、写入和重试状态。完成后可查看三类知识的数量。处理过的资料可能没有足够证据生成条目，尤其人物思路需要先在 **Meetings → Speakers** 确认说话人。归纳会更新知识页，模型权重保持不变。仅修改项目标签会重新分组并按需更新跨会议归纳，已完成的单份资料无需重新提炼。使用 **Quit** 退出时若任务未完成会要求确认。强行结束进程会打断任务，重启后可从已保存的文字稿补做，未完成的单份资料可能重新处理。

- **仅在本地建立索引**使用最终文字稿和时间戳生成会议来源页，支持在知识库搜索后点击原话跳转。本模式下会中 AI 追问只使用本场发言，右栏独立检索本地资料；主动使用「向知识库提问」会把相关文字发给已配置的对话模型。
- **自动归纳并建立索引**通过「设置 → AI 模型」中的模型提炼提问方法、问题与解决、人物思路。多场会议出现同一主题时，系统会将有来源的状态变化、联系和证据缺口写回主题页，并供会中追问使用。选用远程模型时，选中的文字材料会发送到该网关。要完全在本机归纳，可配置本机 Ollama 的对话模型及网关 `http://127.0.0.1:11434/v1`。BGE-M3 用于检索，归纳需要可生成文本的模型。
- 在 PATH 中找到 GBrain CLI 时，应用建立独立的本地 PGLite 索引。如果首次建库时本机 Ollama 已提供 `bge-m3`，就启用向量与关键词混合召回。候选原话由本地 rerank 服务（如已配置在 8081 端口）或 BGE-M3 相似度重新排序。缺少 GBrain 时可直接使用本地文字检索。查看「知识库」内状态可了解当前引擎。

## 三、设备选择（重要）

程序同时录两轨：

- **系统轨（sys）**：远端声音。Windows 通过回环设备（WASAPI loopback / 立体声混音）采集；macOS 默认不提供系统回环，如需采集远端声音可安装虚拟声卡（如 BlackHole 2ch，程序会自动识别进回环列表），或仅选麦克风单轨录制。
- **麦克风轨（mic）**：如果多人共用一个麦克风，在 Settings 的 Speaker identification 中开启 **Separate voices on the microphone**。实时阶段证据不足时显示 Unconfirmed speaker。跨会议识别姓名需另行开启身份库并征得当事人同意。两轨均可单独选择「不录此轨」。
- **跨会议识别** 在 **Meetings → 会议 A → Speakers → Identify or merge** 试听至少 5 秒清晰的单人发言。征得本人同意后填写姓名，勾选 **Recognize this person in future meetings**，点击 **Save voiceprint**。只改姓名对本场生效。首次保存会启用本机身份库，可在 **Settings → Speakers** 关闭匹配或删除声纹。下一场会议的实时转写和会后处理都会尝试匹配，证据不足时保留原标签。声纹保存在本机用户目录下的 `.meeting-copilot/voices.sqlite3`，匹配到的姓名可能随文字稿发给配置的 AI。已有会议可通过 **Re-transcribe audio** 重新识别。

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

在 **Settings → Speech & transcription** 管理本机词表。

- **Hot words → Import CSV** 支持 UTF-8（含 BOM）和 GB18030，文件上限 1 MB。可每格填一个词，或在多列文件中把目标列表头设为 `热词` 或 `hotword`。系统跳过空值，去重后合并到现有列表。核对后点 **Save changes**，下次开始识别时生效。热词会作为 Qwen、Whisper 的提示，开启 AI 术语纠错时也会发给配置的模型。
- **Replace** 在实时转写或 **Meetings → Transcript** 中选中错词，点击 Replace，核对匹配次数后输入正确写法。默认记住规则，以后实时转写、会后精修和导入音频都在本地自动替换。取消勾选只改本场。匹配区分大小写，范围为单个转写片段。已生成的纪要保留原样，需要更新时可重新生成。
- **Auto-replace** 可查看和移除规则。输入相同的原词与新的正确写法即可更新规则。保存后不会批量改写其他历史会议。

也可以直接修改本地 `config.json`，例如

```jsonc
{
  "asr":  { "backend": "sensevoice", "max_chunk_seconds": 8 },
  "hotwords": ["PDC", "固件版本"],
  "replacements": {"温渡": "温度"},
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
├── insights.py         # LLM：结构化纪要 / 实时追问 / 汇报邮件 / 会议问答
├── voice_record.py     # 双轨录音引擎
├── transcribe.py       # 转写 + 说话人分离 + 总结管线
├── common.py           # 配置、日志、公共工具
├── setup_models.py     # 模型下载与检查
├── web/                # 前端（index.html / app.css / app.js）
├── models/             # ONNX 模型
├── recordings/         # 会议产物
└── logs/app.log        # 运行日志
```

## 九、许可证（License）

Meeting Copilot 的自有代码采用 [MIT 许可证](LICENSE)。Copyright (c) 2026 Xuanmu333。

允许商用、修改和再分发。分发软件副本或其重要部分时，请保留版权声明和许可声明。

**第三方模型及权重不在本项目的 MIT 授权范围内。** 使用、修改、部署或再分发语音识别、说话人分离、声纹、检索及其他模型时，必须遵守对应模型和权重各自的许可证。商用前请核对所用版本的商用限制、署名及许可声明要求。第三方依赖适用各自的许可证，调用云端模型还须遵守服务商的使用条款。
