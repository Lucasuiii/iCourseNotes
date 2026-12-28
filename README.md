# iCourseNotes

将复旦 iCourse 课堂录播整理为结构化中文复习笔记：自动生成带 **LaTeX 公式**、**课堂板书/课件原图**与**作业提醒**的课程讲义，支持 **Apple Silicon Mac / NVIDIA Windows 本地加速识别**、**GitHub Actions 云端自动巡检**与**网页端本地解密阅读**，亦可直接调用本机 **Antigravity (`agy`) / Claude Code / Codex** 免 LLM API 密钥成稿。

基于 [LeafCreeper/Fudan_iCourse_Subscriber](https://github.com/LeafCreeper/Fudan_iCourse_Subscriber) 独立维护。请阅读[上游来源与传播说明](docs/upstream-permission.md)和[GPL-3.0-only 许可证](LICENSE)。

> **课程资料使用声明**：仅处理本人有权访问的课程，用于个人学习与复习。严禁下载、留存、传播课程视频或课件，严禁大规模传播课程资料。请遵守 iCourse 用户协议及学校规定。

[打开网页阅读器](https://lucasuiii.github.io/iCourseNotes/) · [下载 macOS 版 (v2.3.0)](https://github.com/Lucasuiii/iCourseNotes/releases/tag/macos-app-v2.3.0) · [下载 Windows 版 (v2.1.0)](https://github.com/Lucasuiii/iCourseNotes/releases/tag/windows-app-v2.1.0) · [macOS 说明](macos-app/README.md) · [Windows 说明](windows_app/README.md) · [个人部署指南](PERSONAL_DEPLOYMENT.md)

---

## 核心特性

- **复习级结构化笔记**：按讲授脉络梳理定义、定理、推导与例题，公式采用 LaTeX 排版，并在对应段落嵌入带录播时间戳的课堂原图与板书。
- **作业与课务核对**：置顶提取作业题号、页码、截止时间与调课提醒；板书识别与口述上下文交叉校验，存疑处自动标为「待核对」，不臆造结论。
- **三端无缝阅读与批注**：网页端（含 PWA 离线模式）、macOS、Windows 共用同一套阅读器排版，支持全文与概念关联检索、段内批注高亮、三端加密同步，以及一键导出 Markdown（含图包）和带章节书签的合并 PDF。
- **课程资料与讲义润色**：支持导入或引用课程 PDF / Markdown / TXT 资料，结合 AI 自动匹配或手动指定讲义页码，对已有摘要进行原页级补充润色。
- **本地高速识别 & 多路线成稿**：Apple Silicon 使用 MLX (`bf16`)、Windows 使用 PyTorch CUDA 加速转写；支持本机 `agy` / `claude` / `codex` 免 API 密钥成稿，也支持 DeepSeek / OpenAI 兼容 / Anthropic 兼容接口按任务分配模型。
- **云端协同**：支持 GitHub Actions 每日 `18:00 (UTC+8)` 自动巡检与邮件 PDF 投递；本机工作区与云端共享加密 `data` 分支，自带占位防重与并排冲突比对。

---

## 效果预览

### 1. 网页端加密阅读器（GitHub Pages）

零后端纯静态部署。输入 `DB_ENCRYPTION_KEY`（或由浏览器密码库自动填充）后，所有加密分片均在**浏览器本地解密**，支持按学期/课程筛选、全文检索（`⌘K` / `Ctrl+K`）、目录导航、原图灯箱查看与多格式导出。

![课程与笔记网页查看器](docs/frontend.png)

#### 跨设备批注与知识关联

![跨设备批注示例（Mock 界面）](docs/annotations-preview.png)

- **随看随记**：划选正文或双击公式即可添加高亮、`★ 重点`、`★★ 核心`、`待复习`、`已掌握`与个人批注，支持同课程关联笔记跳转；按 `M` 键可随时隐藏标记专心阅读。
- **三端双向同步**：数据以 `ICSGCM01` 加密存储在 `data` 分支的 `annotations/annotations.enc`（macOS 个人工作区仅保存在本机），按记录 ID 合并，时间较新优先、同时间戳删除优先。网页端在设置中填入具备 Contents 读写权限的 GitHub PAT 即可同步，关闭标签页前记得点击「加密并同步批注」。
- **附带批注导出**：导出 Markdown、单讲 PDF 或合并打印时，可勾选将个人批注附在每讲末尾，或从「批注汇总」按课程与状态筛选导出。

### 2. 新版桌面客户端（macOS v2.3.0 / Windows v2.1.0）

新版桌面端采用统一的「**笔记 | 工作台**」双视图与侧边栏导航，集成识别队列、同步、课程资料、AI 服务、课程订阅、摘要风格与设置页面：

| Windows 识别工作台（RTX 遥测与断点续跑） | macOS 工作台设置（个人 / 项目工作区切换） |
| --- | --- |
| ![新版 Windows 桌面端识别工作台](docs/windows-recognize-preview.png) | ![新版 macOS 工作台设置界面](docs/macos-settings-preview.png) |

**随读提问**　选中笔记中的文字或公式，点「提问」。回答会显示在原文旁边，展开用时一栏可以查看查阅过的笔记、工具调用和模型提供的推理摘要。选中回答中的一段话，还能继续追问。下图使用合成笔记和示例对话。

![Windows 随读提问，左侧为课程列表，中间为最大流最小割定理的笔记，右侧为带原文引用的回答](docs/windows-side-question-preview.png)

**课程资料**　在工作台添加本地 PDF，选好课次和页码后生成讲义补充版。原始笔记保留不变。

![Windows 课程资料页面，可添加参考 PDF、选择课次并设置讲义润色方式](docs/windows-materials-preview.png)

| 端侧 | 本地加速引擎 | 核心能力与定位 |
| --- | --- | --- |
| **macOS 客户端**<br>([详细文档](macos-app/README.md)) | Apple Silicon **MLX (`bf16`)**<br>默认八路解码，可切换双路 | 内置 Python / MLX / FFmpeg 开箱即用；提供全机 GPU / 功耗 / 温度实时监控、块边界暂停续跑、多主题阅读器、带书签合并 PDF、云端并排比对及一键生成 MCP 配置 |
| **Windows 客户端**<br>([详细文档](windows_app/README.md)) | NVIDIA **PyTorch CUDA**<br>阅读与同步无需独显 | Tauri 2 + React 架构，识别环境在应用内按需安装；支持 2 秒级 NVIDIA GPU 遥测、本地音视频导入转写、DPAPI 本机密钥加密保存，以及审核后并排校验安全推送 |

> 两端均支持**「本学期选课」**（读取个人课表，单次查新不改订阅）、**云端/本地订阅分离**，并在工具栏**「待处理」**中统一汇总待审核/待推送笔记、异常告警与云端巡检提醒。

---

## 快速开始

根据你的使用需求选择对应方案，所有方式共用同一套加密笔记格式，日后可随时从纯本机无缝切换至云地协同：

| 使用方式 | 适用场景 | 最少需要准备 |
| --- | --- | --- |
| **方案一：桌面端（个人工作区）** | 不搭 GitHub 仓库，开箱即用本机识别与阅读 | 校园账号 + `agy`/`claude`/`codex` 或模型 API Key + `Qwen3-ASR-1.7B` |
| **方案二：云端每日自动巡检** | 无需开机，每天 18:00 自动出稿并发邮件 PDF | GitHub 仓库 + `DB_ENCRYPTION_KEY` + 校园账号 + API Key |
| **方案三：网页端 / PWA 阅读** | 已有加密笔记库，随时随地跨设备阅读与批注 | `DB_ENCRYPTION_KEY`（同步批注或管理订阅需 GitHub PAT） |

---

### 方案一：桌面客户端 Setup（macOS / Windows 并行指南）

未关联远程仓库时，桌面端默认进入**个人工作区**（笔记加密保存在本机）。两平台对照如下：

| 对比项 | macOS 客户端（v2.3.0） | Windows 客户端（v2.1.0） |
| --- | --- | --- |
| **系统与架构** | Apple Silicon（macOS 14+） | Windows x64（阅读与同步无需独显；本地识别需 NVIDIA 显卡） |
| **安装包获取** | [macOS Release](https://github.com/Lucasuiii/iCourseNotes/releases/tag/macos-app-v2.3.0)（`.dmg` / `.zip`） | [Windows Release](https://github.com/Lucasuiii/iCourseNotes/releases/tag/windows-app-v2.1.0)（`-setup.exe`） |
| **运行依赖** | **开箱内置** Python、MLX (`bf16`) 与 FFmpeg | 安装包内置 Python；CUDA、FFmpeg 与模型在**工作台「本地识别与诊断」页**按需准备 |
| **凭据加密** | macOS 钥匙串（Keychain） | Windows DPAPI（支持多本机账号独立工作区） |
| **版本升级** | 应用内支持 Ed25519 签名验证自动更新 | 从 1.x 升级前请先退出旧版并保留 `%LOCALAPPDATA%\iCourseNotes`，新版默认装于 `%LOCALAPPDATA%\iCourseNotes Desktop` |

#### 第 1 步：安装并首次打开
- **macOS**：打开 DMG 将 `iCourseNotes.app` 拖入「应用程序」（ZIP 版先解压再拖入）。应用使用临时签名（未公证），首次打开如遇系统拦截，请在「系统设置 → 隐私与安全性」中点击「仍要打开」。
- **Windows**：2.0.0 用户需手动下载安装包，2.0.1 起可在「版本与功能」中检查更新。双击 `-setup.exe` 安装（请核对官方发布页 `SHA-256`）。升级用户请先在旧版确认数据无误后再卸载 1.x，切勿两版同时打开同一工作区。

#### 第 2 步：配置校园账号与选课
进入「工作台 → 校园账号」（macOS 在「工作台 → 设置 → 校园账号」）填写学号与 UIS 密码（仅加密保存在本机钥匙串 / Windows DPAPI）。若开启了二次验证，登录时可直接输入 6 位动态码，或在下方填入绑定时的 **Base32 密钥**（也可通过右上角向导自动绑定）。随后在「课程订阅」中从个人课表勾选课程；日常临时查新可使用识别页的**「本学期选课」**（不改长期订阅）。

![Windows 校园账号与动态口令绑定界面](docs/windows-account-preview.png)

#### 第 3 步：配置 AI 服务（免 API CLI 与兼容 API 自由组合）
进入「工作台 → AI 服务」，可直接使用本机已登录的免密钥 CLI：**Antigravity (`agy`)**、**Claude Code (`claude`)** 或 **Codex (`codex`)**；也可点击「添加服务」配置 **DeepSeek 官方**（推荐）、**OpenAI 兼容**或 **Anthropic 兼容**接口，并**按任务分配模型**（课程摘要、理论复核、笔记修订、读图配图、转录疑点复核、讲义润色；读图与原页润色需选用视觉模型）。

| Windows AI 服务界面 | macOS AI 服务界面 |
| --- | --- |
| ![Windows AI 服务界面](docs/windows-ai-services-preview.png) | ![macOS AI 服务界面](docs/macos-ai-services-preview.png) |

#### 第 4 步：准备本地语音模型并开始识别
- **Windows**：进入「工作台 → 本地识别与诊断」，先选择「国内镜像」（清华 PyPI + hf-mirror）或「官方源」，点击「一键安装 CUDA 依赖」，并确认 **FFmpeg** 与 **Qwen3-ASR-1.7B** 语音模型显示「已就绪」（支持断点续传或浏览已有权重目录）。完成后切到「工作台 → 识别」即可检查新回放、导入本地音视频并查看实时 RTX GPU 遥测。
- **macOS**：在首次引导页或「识别」页点击下载约 **4.08 GB** 的 `Qwen3-ASR-1.7B`（支持断点续传或指定本机已有同版模型目录），在「就绪检查」通过后即可在「工作台 → 识别」开跑。

![Windows 本地识别与环境准备界面](docs/windows-local-env-preview.png)

> **已有加密项目？** 在「工作台 → 设置 / 账号与工作区」切换到**项目工作区**，关联已有仓库（`owner/repo`）并填写一致的 `DB_ENCRYPTION_KEY`（或点击「导入项目凭据」），即可与网页端和云端任务无缝协同。详细说明请参阅 [macOS 使用文档](macos-app/README.md) 与 [Windows 使用文档](windows_app/README.md)。

---

### 方案二：GitHub Actions 云端每日任务

如需每天 **18:00 (UTC+8)** 自动巡检、出稿并发送邮件 PDF（完整安全边界见 [个人部署指南](PERSONAL_DEPLOYMENT.md)）：

1. **Fork 仓库并生成密钥**：点击右上角 **Fork**，随后在本地终端生成 64 位随机加密密钥（**切勿与 UIS 密码相同**，丢失将无法解密已有笔记）：
   ```bash
   openssl rand -hex 32
   ```
2. **配置 GitHub Secrets**：进入自己仓库的 **Settings → Secrets and variables → Actions**，添加以下核心变量：

   | Secret 名称 | 必填 | 说明 |
   | :--- | :---: | :--- |
   | `STUID` / `UISPSW` | **✓** | 复旦学号与 UIS 统一身份认证密码 |
   | `DB_ENCRYPTION_KEY` | **✓** | 第 1 步生成的 64 位随机密钥 |
   | `COURSE_IDS` | **✓** | 目标课程主页 URL 中的数字 ID，英文逗号分隔（如 `35472,30251`） |
   | `DEEPSEEK_API_KEY` | ⬜ | 推荐配置（`sk-xxx`）；或改配 `GEMINI_API_KEY` / `DASHSCOPE_API_KEY` |
   | `UIS_OTP_SECRET` | ⬜ | 开启 UIS 二次验证时必填（账号安全页面绑定动态口令时的 Base32 密钥） |
   | `SMTP_EMAIL` / `SMTP_PASSWORD` / `RECEIVER_EMAILS` | ⬜ | 可选，用于发送每日摘要 PDF（QQ 邮箱需填 16 位 SMTP 授权码） |

3. **单课试跑与开启巡检**：先在 **Actions → iCourse Parallel Pilot → Run workflow** 填入单个 `validation_course_id`（保持 `publish_results=false`、`send_email=false`）核对效果；确认无误后开启 **iCourse Check** 每日定时工作流（已有笔记自动跳过，不重复消耗算力）。

---

### 方案三：仅使用网页端阅读（支持 PWA 离线）

直接访问[网页阅读器](https://lucasuiii.github.io/iCourseNotes/)，输入 `DB_ENCRYPTION_KEY`（或选择仅含一行密钥的 `.key` / `.txt` 文件）即可解密阅读；如需同步批注、管理订阅、删课或触发云端任务，在设置中填入具备对应权限的 GitHub PAT 即可。

<details>
<summary>PWA 安装、离线只读与版本更新说明（点击展开）</summary>

- **安装为桌面/手机 App**：iPhone / iPad 在 Safari 分享菜单选择「添加到主屏幕」（如有提示请开启「作为网页 App 打开」）；电脑端可通过浏览器地址栏安装入口添加。首次安装后请联网解锁一次，并在「设置 → 安装与离线阅读」确认本地副本时间。
- **离线只读与缓存安全**：启用缓存后，已验证的分片、离线清单与已同步批注会在 IndexedDB 中加密保存，断网时可在解锁页选择「使用本机副本」。密钥和 PAT 仅保存在当前页面会话内存中；本机仅记录最近 64 个课次的阅读位置（不含标题与正文）。**公用设备请在首次解锁前取消缓存**。
- **自动检查更新**：默认优先解锁本机副本并在后台核对云端版本（前台每 15 分钟或切回前台满 5 分钟检查一次），有新版本时在课程页点击「刷新笔记」或「立即更新」即可。

</details>

---

## 架构与云地协同

在**项目工作区**中，系统围绕同一个加密 `data` 分支运转，将**「算力调度（云端并行 vs 本机加速）」**与**「成稿路线（免 API vs 多协议 API）」**解耦，可按需自由组合：

```mermaid
flowchart LR
    Data["加密 data 分支（课程库 · 分片 · local_claim）"]

    subgraph CloudTrack["算力方案 A：云端多 Runner 并行调度（每日 18:00 UTC+8）"]
        Planner["规划队列（最多 256 课次，跳过已完成/local_claim）"] --> Pool["1 控制器 + 最多 14 子 Runner（最多 5 堂并行，单堂最多 6 路动态领 2 分钟块）"]
        Pool --> PublishC["单堂完成即独立汇总、审核与推送（整批收尾按课发 PDF 邮件）"]
    end

    subgraph LocalTrack["算力方案 B：本机桌面端加速（macOS MLX / Windows CUDA）"]
        Claim["1. 写入 48h local_claim 防重 · 本机流水线识别"] --> Choice{"2. 选择成稿路线"}
        Choice -->|免 API| Agy["本机 Antigravity / Claude / Codex 沙盒成稿"]
        Choice -->|兼容 API| API["DeepSeek / OpenAI / Anthropic 接口按任务路由"]
        Agy --> ReviewL["3. 离线阅读审核 → 并排比对后安全推送"]
        API --> ReviewL
    end

    Data <-->|跳过占位 / 检查点| Planner
    PublishC -->|加密分片| Data
    ReviewL -->|原子合并推送| Data
    Data -->|网页 / 客户端解密| Reader["浏览器与桌面端离线阅读"]
```

### 双轨机制与协同保护

- **识别调度双轨**：云端默认采用 `shard_mode=shared` 共享调度池（1 控制器 + 最多 14 子 Runner，动态领取约 2 分钟加密 FLAC 块，派发日志与检查点保留 7 天）；桌面端则利用本机 MLX / CUDA 硬件加速，支持多堂排队重叠预取音频/课件、块边界安全暂停，以及本地音视频离线导入。
- **成稿路线双轨**：本机 CLI 模式在空白临时目录以沙盒方式启动（禁用写文件与扩展工具，隔离校园账号与数据库密钥），零 API 成本成稿；API 模式则支持按任务路由多协议模型，并支持多帧作业核对、课堂智能选图、一轮理论审核与有界修订。
- **48 小时占位防重（`local_claim`）**：本机启动识别队列时向远端登记 48 小时认领标记，云端每日调度遇到同一课次自动跳过，避免重复算力消耗。
- **并排对比防误覆盖**：若云端与本机同时生成了同一堂课，推送前会拉取最新 `data` 并**并排展示两份笔记的字数、配图数、成稿模型与邮件回执**，由你决定保留云端或用本机覆盖（覆盖时保留整库加密备份与原稿 `replaced-cloud-summary.md`，且不重复发信）。

---

## 进阶配置与异常处理

### 课次筛选规则

| Secret / 变量 | 示例 | 说明 |
| :--- | :--- | :--- |
| `COURSE_SESSION_RULES` | `12345=周一第1-2节\|周三第6-8节` | 白名单：仅处理指定节次 |
| `COURSE_SESSION_EXCLUSIONS` | `12345=周一第6-10节` | 固定排除：与白名单重叠时优先排除 |
| `COURSE_SESSION_OVERRIDE_DATES` | `2026-09-20,2026-10-01` | 调课放行日期（排除规则仍生效） |

### 断点恢复与常见处理

- **本机识别中断**：已完成的转写块、音频指纹与检查点均加密持久化在本地，点击「继续」直接从断点续跑；桌面端还支持复用已完成 ASR 单独重跑「摘要」「配图」或「理论审核」。
- **云端任务异常**：可在桌面端「待处理」或 GitHub Actions Artifacts（加密保留 7 天）中排查阶段错误，重跑工作流即可只补未完成块。
- **删除并永久忽略**：在网页端对单堂课执行「删除并永久忽略」后，将清理内容并写入忽略标记，后续扫描自动跳过。

<details>
<summary>完整 Secrets / 环境变量配置清单（点击展开）</summary>

#### 账号、课程与加密
| 变量名 | 用途 |
| :--- | :--- |
| `STUID` | 校园学号 |
| `UISPSW` | UIS 登录密码 |
| `UIS_OTP_SECRET` | 动态口令 Base32 TOTP 种子（可选） |
| `COURSE_IDS` | 订阅课程 ID，英文逗号分隔 |
| `DB_ENCRYPTION_KEY` | 笔记库及加密配置共用密钥（建议至少 32 位） |

#### 模型服务（本机 CLI 模式可不填以下 LLM Key）
| 变量名 | 用途 |
| :--- | :--- |
| `DEEPSEEK_API_KEY` | DeepSeek 文字摘要、作业看图、选图与理论审核 |
| `GEMINI_API_KEY` | Gemini 文字摘要模型 |
| `DASHSCOPE_API_KEY` | ModelScope 文字模型（沿用旧变量名） |
| `DOUBAO_ASR_API_KEY` | 可选，配合 `DOUBAO_ASR_ENABLED=true` 复核疑难短片段 |
| `TAVILY_API_KEY` | 可选，检索公开知识疑点 |

> 可通过 `SUMMARY_PROVIDER_ORDER`（如 `gemini,deepseek,modelscope`）、`GEMINI_SUMMARY_MODELS` 与 `*_BASE_URL` 覆盖默认服务商顺序与端点，详见 [src/runtime/config.py](src/runtime/config.py)。

#### 邮件投递（可选）
| 变量名 | 用途 |
| :--- | :--- |
| `SMTP_EMAIL` / `SMTP_PASSWORD` | 发件邮箱与 SMTP 授权码 |
| `RECEIVER_EMAILS` | 收件邮箱列表（逗号、分号或换行分隔） |

</details>

---

## 本地测试与文档索引

核心处理链路（`aac_auto` 范围音频验证 → Silero VAD 切分 → Qwen3-ASR 1.7B 识别与回显补救 → 课件 OCR / 作业核对 / 智能配图 → 成稿与理论审核 → 分片加密存储）位于 `src/`，运行本地核心测试（不依赖 GPU 或校园网络）：

```bash
python -m unittest discover -s tests
```

<details>
<summary>完整技术文档导航（点击展开）</summary>

| 文档 | 内容 |
| --- | --- |
| [macOS 应用](macos-app/README.md) | 首次引导、个人/项目工作区、AI 路由、签名更新与界面说明 |
| [Windows 客户端](windows_app/README.md) | CUDA 识别、安装包、兼容 API、GPU 遥测与 DPAPI 配置 |
| [本机安装与命令行](docs/local-history-refresh.md) | Apple Silicon 环境、`local-history.command` 预览、续跑与发布 |
| [个人部署](PERSONAL_DEPLOYMENT.md) | Secrets、Actions 权限、清理与停用 |
| [共用识别流程与引擎架构](docs/recognition-pipeline.md) | `src/engine/` 公共引擎、流式获取、自动术语库、理论审核与阶段重跑 |
| [正式处理链与共享调度池](docs/parallel-course-pilot.md) | 规划、1+14 共享 Runner 队列调度、断点恢复与分段发布 |

</details>

## 上游来源与许可证

iCourseNotes 整体采用 [GNU 通用公共许可证第 3 版](LICENSE)（仅限第 3 版，`GPL-3.0-only`）。分发程序或其衍生作品时，请保留版权和许可声明。分发二进制版本时，请按许可证第 6 条提供对应源代码。

此前按 MIT 许可发布的代码仍可依照[原 MIT 声明](LICENSES/MIT.txt)使用。第三方组件沿用各自的许可。软件许可不涵盖课程录播、课件、笔记或用户数据。
