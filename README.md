# iCourseNotes

把 iCourse 课堂录播整理成结构化中文课程笔记：每堂课自动生成带 LaTeX 公式、课堂板书/课件原图与作业提醒的复习笔记，支持 **Apple Silicon Mac / NVIDIA Windows 本地识别 + GitHub Actions 云端自动巡检 + 网页加密阅读**，也可直接调用本机 **Antigravity (`agy`)** 免 LLM API 密钥成稿。

> 请遵守传播说明，仅用于本人有权访问的课程与个人学习，避免在树洞、班级群、大群或社交媒体等渠道发布、传播或推广。

[打开网页阅读器](https://lucasuiii.github.io/iCourseNotes/) · [下载 macOS 应用 (v2.2.0)](https://github.com/Lucasuiii/iCourseNotes/releases/tag/macos-app-v2.2.0) · [macOS 使用说明](macos-app/README.md) · [下载 Windows 应用 (v1.2.0)](https://github.com/Lucasuiii/iCourseNotes/releases/tag/windows-app-v1.2.0) · [Windows 客户端](windows_app/README.md) · [个人部署指南](PERSONAL_DEPLOYMENT.md)

---

## 效果展示

### 1. 网页端加密阅读器（GitHub Pages）

零后端静态部署。打开网页后输入 `DB_ENCRYPTION_KEY`（或由浏览器密码库自动填充），所有加密分片在**浏览器本地解密**，支持按学期/课程筛选、全文检索、目录导航、KaTeX 公式、原图灯箱查看，以及单篇 Markdown（含图包 ZIP）/ PDF 打印导出：

![课程与笔记网页查看器](docs/frontend.png)

#### 跨设备批注

![跨设备批注示例（Mock 界面）](docs/annotations-preview.png)

- **随看随记与概念串联**：在笔记中划选段落或公式即可添加高亮、`★ 重点`、`★★ 核心`、`待复习`、`已掌握` 与个人笔记，支持同课程关联笔记跳转，按 `M` 键可随时隐藏标记专心阅读。
- **三端双向同步**：macOS 项目工作区和 Windows 在「同步」中点击「同步笔记与批注」，拉取课程并双向合并标记。macOS 个人工作区继续仅保存在本机。
- **网页端批注**：网页解锁后可在摘要中查看高亮、公式理解和「批注汇总」。在设置中为当前仓库填写具备 Contents 读写权限的 GitHub PAT 后，可划词或双击公式批注。点击「加密并同步批注」后再关闭标签页。未同步的编辑仅存在当前页面内存中。
- **附带批注导出**：导出时勾选「本机导出包含个人批注」，可下载 Markdown、独立 PDF 或合并打印。个人标记附在每讲末尾。网页汇总支持按课程和状态筛选后导出。
- **加密存储与合并规则**：三端使用同一仓库和 `DB_ENCRYPTION_KEY`，云端文件位于 `data` 分支的 `annotations/annotations.enc`（采用 `ICSGCM01` 加密）。按标记 ID 合并，时间较新的记录优先，同一时间删除优先；请勿把密钥或 PAT 写入网页源码。


### 2. 桌面客户端（macOS 原生 SwiftUI / Windows PySide6）

| macOS 阅读器（暖纸 · 公式与课堂原图） | macOS 识别页（免 API 方案与实时硬件监控） |
| --- | --- |
| ![macOS 桌面端笔记阅读器](docs/macos-notes-preview.png) | ![macOS 桌面端识别与监控](docs/macos-recognize-preview.png) |

<details>
<summary>Windows 桌面端深色模式预览（青纸 · 极光靛多主题）</summary>

![Windows 桌面端深色模式预览](docs/windows-dark-preview.png)

</details>

| 端侧 | 本地加速引擎 | 核心页面与特色功能 |
| --- | --- | --- |
| **macOS 客户端**（[详情](macos-app/README.md)） | Apple Silicon **MLX (`bf16`)** 默认八路解码，可切换双路 | **开箱即用**：内置 Python / MLX / FFmpeg，首次启动引导登录、选课、配 AI 与断点续传下载语音模型，支持签名自动更新<br>**识别**：实时全机 GPU / 功耗 / 内存 / 温度曲线、阶段步进条、块边界暂停与续跑<br>**笔记**：经典导航与可折叠课程目录、多主题阅读器、按「学期 → 课程 → 课次」生成带书签的合并 PDF<br>**同步**：与云端并排比对覆盖或保留云端、一键复制 Claude / Antigravity MCP JSON 配置 |
| **Windows 客户端**（[详情](windows_app/README.md)） | NVIDIA **PyTorch CUDA** | **双端并行**：除原有 PySide6 客户端（保留作为回退）外，新增基于 Tauri 2 + React 的新版客户端（`windows-tauri/`，按需安装 CUDA 依赖，默认安装至 `%LOCALAPPDATA%\iCourseNotes Desktop`，与旧版及用户数据目录隔离）<br>**识别**：两秒级 NVIDIA GPU 活跃度 / 显存 / 功耗遥测、块边界安全暂停 / 断点续跑、本地音视频导入转写<br>**笔记与同步**：与 macOS 对齐的离线阅读器、DPAPI 本机密钥加密保存、审核后并排校验安全推送 |

此外，两端均支持**「本学期选课」**（读取个人课表，单次检查不改订阅）与**云端/本地课程订阅分离**（更新云端 `COURSE_IDS` 需二次确认），工具栏的**「待处理」**通知中心会统一汇总待审核/待推送笔记、识别或推送异常以及云端每日巡检提醒。

---

## 初始化与配置

根据你的使用方式，按下面对应步骤准备即可。几种方式共用同一套笔记格式，后续也可随时从纯本机切换到云地同步：

| 使用方式 | 适用场景 | 最少需要准备什么 |
| --- | --- | --- |
| **只阅读（网页 / 客户端）** | 已有维护好的加密笔记库 | `DB_ENCRYPTION_KEY` |
| **本地桌面端 · 个人工作区** | 不搭 GitHub 仓库，开箱即用本机识别与阅读 | 校园账号 + AI 服务（本机 `agy` 或 API Key）+ `Qwen3-ASR-1.7B` 模型 |
| **本地桌面端 · 项目工作区** | 本机高速识别，并与网页端 / 云端共享加密笔记库 | 同上 + 已 Fork/配置的 GitHub 仓库与 `DB_ENCRYPTION_KEY` |
| **云端全自动每日任务** | 无需开机，每天 18:00 自动出稿并发邮件 PDF | GitHub 仓库 + `DB_ENCRYPTION_KEY` + 校园账号 + 模型 API Key |

---

### 方案一：本地桌面端（个人工作区开箱即用）

没有现成同步项目时，桌面端默认进入**个人工作区**（笔记加密保存在本机，无需配置 GitHub 仓库或 `DB_ENCRYPTION_KEY`）。安装后按首次引导依次完成 4 步即可：

#### 第 1 步：安装并打开客户端
- **macOS (Apple Silicon, macOS 14+)**：下载 [macOS Releases](https://github.com/Lucasuiii/iCourseNotes/releases/tag/macos-app-v2.2.0) 的 DMG 或 ZIP，将 `iCourseNotes.app` 拖入「应用程序」打开（内置 Python、MLX 与 FFmpeg）。详见 [macOS 使用说明](macos-app/README.md)。
- **Windows (x64 + NVIDIA GPU)**：下载 [Windows Releases](https://github.com/Lucasuiii/iCourseNotes/releases/tag/windows-app-v1.2.0) 的 `iCourseNotes-Setup.exe` 及同目录下所有 `iCourseNotes-Setup-*.bin` 并运行安装（内置 Python、Qt 与 CUDA 版 PyTorch），或运行源码脚本 `.\windows_app\install.ps1`。使用识别功能前需自行准备 **NVIDIA 显卡驱动**与加入 `PATH` 的 **FFmpeg**（如需 GitHub 同步再备好 **Git** 与 **GitHub CLI**）。详见 [Windows 客户端说明](windows_app/README.md)。

#### 第 2 步：登录校园账号并选课
- 填写学号与 UIS 密码（仅加密保存在本机钥匙串 / Windows DPAPI）。
- **二次验证（TOTP）**：若 UIS 要求动态口令，登录时可直接输入弹出的 **6 位动态码**；如需自动验证，可在「自动验证 / 二次验证密钥」填入绑定时的 **Base32 密钥**。
- **选择课程**：登录后自动读取个人课表，按学期搜索勾选即可；也可手填课程数字 ID（英文逗号分隔，获取方式见下方第 3 步）。日常临时查新可使用识别页的**「本学期选课」**（单次检查不改订阅）。

#### 第 3 步：配置 AI 成稿服务（二选一，或按任务混用）
- **免 API 方案**：本机安装并登录 Antigravity (`agy`)，识别页即可直接免 LLM Key 成稿。
- **API 方案**：在「AI 服务 / 模型服务」中添加 **DeepSeek 官方**（推荐）、**OpenAI 兼容**（`/chat/completions`）或 **Anthropic 兼容**（`/v1/messages`）接口，支持**按任务分配服务与模型**（摘要、理论复核、笔记修订、读图配图、转录疑点复核）。其中读图与配图需选择支持视觉输入的模型。

#### 第 4 步：准备本地语音模型并开跑
- **macOS**：在引导页点击下载约 **4.08 GB** 的 `Qwen3-ASR-1.7B` 模型（支持断点续传，或选择本机已有同版模型目录），在「就绪检查」确认通过后即可检查新回放并开始识别。
- **Windows**：软件自带 `silero_vad.onnx`，在设置中点击下载或选择本地 `Qwen3-ASR-1.7B` 模型目录即可开启 CUDA 识别。

> **已有加密项目？** 在设置中关联已有仓库（`owner/repo`）或导入旧项目的 `.env` / 私密运行配置，填写一致的 `DB_ENCRYPTION_KEY` 即可无缝切入**项目工作区**。

---

### 方案二：GitHub Actions 云端每日任务（含详细凭据获取）

如需不靠本地开机、每天 **18:00 (UTC+8)** 自动巡检出稿并发送邮件 PDF（同时支持网页端加密阅读），请按以下步骤初始化（完整安全边界见 [个人部署说明](PERSONAL_DEPLOYMENT.md)）：

#### 第 1 步：Fork 仓库并生成数据库密钥
1. 点击仓库右上角 **Fork**，将项目复制到自己的 GitHub 账号下。
2. 在本地终端生成独立随机密钥 `DB_ENCRYPTION_KEY`（**不要与 UIS 密码相同**，丢失将无法解密已有笔记）：
   ```bash
   openssl rand -hex 32
   ```

#### 第 2 步：配置 GitHub Secrets
进入自己仓库的 **Settings → Secrets and variables → Actions → New repository secret**，添加以下变量：

| Secret 名称 | 必填 | 说明与示例 |
| :--- | :---: | :--- |
| `STUID` | **✓** | 你的复旦学号（例如：`22307110000`） |
| `UISPSW` | **✓** | 你的 UIS 统一身份认证密码 |
| `DB_ENCRYPTION_KEY` | **✓** | 第 1 步生成的 64 位随机密钥 |
| `COURSE_IDS` | **✓** | 要监控的课程 ID，英文逗号分隔（例如：`35472,30251`） |
| `DEEPSEEK_API_KEY` | ⬜ | DeepSeek API Key（**推荐**，`sk-xxx`；至少配一组模型 Key） |
| `GEMINI_API_KEY` | ⬜ | Gemini API Key（`AIza...`） |
| `DASHSCOPE_API_KEY` | ⬜ | ModelScope 平台 API Key（沿用旧变量名） |
| `UIS_OTP_SECRET` | ⬜ | UIS 动态口令 Base32 密钥（开启了二次验证时云端无人值守必填） |
| `DOUBAO_ASR_API_KEY` | ⬜ | 可选，豆包语音新版控制台 API Key（仅复核疑难短片段） |
| `TAVILY_API_KEY` | ⬜ | 可选，用于检索公开术语疑点 |
| `SMTP_EMAIL` | ⬜ | 可选，发件 QQ 邮箱（例如：`123456@qq.com`） |
| `SMTP_PASSWORD` | ⬜ | 可选，QQ 邮箱 **16 位 SMTP 授权码**（非登录密码） |
| `RECEIVER_EMAILS` | ⬜ | 可选，接收摘要 PDF 的邮箱（多个用逗号、分号或换行分隔） |

#### 第 3 步：获取关键配置项（课程 ID / 动态口令 / SMTP 授权码）
- **获取课程 ID（`COURSE_IDS`）**：登录复旦 iCourse 网页版，进入目标课程主页，浏览器地址栏 URL 中的数字即为课程 ID（多门用英文逗号 `,` 分隔）。
- **获取 `UIS_OTP_SECRET`（二次验证）**：进入复旦 UIS 个人中心的账号安全页面，在「动态口令」绑定时获取 **Base32 格式的绑定密钥**，填入该 Secret。
- **获取 QQ 邮箱 SMTP 授权码（如需邮件投递）**：登录网页版 QQ 邮箱 → **设置** → **账户与安全** → 开启「POP3/IMAP/SMTP」中的 **SMTP 服务**，按提示生成 **16 位字母授权码** 填入 `SMTP_PASSWORD`。

#### 第 4 步：单课试跑并开启每日巡检
1. 先在 **Actions → iCourse Parallel Pilot → Run workflow** 中填写单个 `validation_course_id`，保持 `publish_results=false`、`send_email=false`，核对日期、识别、作业与配图结果。
2. 确认无误后开启 **iCourse Check**（每天 **18:00 UTC+8** 自动扫描新回放并发布/发信，已有笔记直接跳过不重复计算）。

---

### 方案三：仅使用网页端阅读

打开[笔记网页](https://lucasuiii.github.io/iCourseNotes/)，输入 `DB_ENCRYPTION_KEY`（或选择仅含一行密钥的 `.key` / `.txt` 文件）即可在浏览器本地解密阅读与导出。编辑同步批注、保存订阅、删课或触发任务时，在设置中填入有相应权限的 GitHub PAT。

**安装与阅读**　网页和安装后的 PWA 使用同一套界面。iPhone、iPad 在 Safari 分享菜单中选择「添加到主屏幕」，如有提示则开启「作为网页 App 打开」。电脑可使用浏览器提供的安装入口。首次安装后请在独立窗口联网解锁一次，并在「设置 → 安装与离线阅读」确认副本时间。

- 首页和阅读侧栏默认按学期从新到旧分组，可筛选单个学期，可从「继续阅读」回到上次的课次。宽屏可展开课程侧栏，手机在「更多」中切换课程。转录、PPT 和批注工具也在「更多」中。订阅入口位于「设置 → 管理课程订阅」。
- 按 ⌘K / Ctrl+K 搜索，或在阅读页打开搜索。选择命中结果定位到正文、转录或 PPT，用「返回阅读位置」跳回原段落。按 M 可临时隐藏批注。
- **应用更新**　新版下载完成后点「立即更新」重载当前窗口。选「稍后」后可在「设置 → 安装与离线阅读」更新。请先同步批注，其他窗口不会自动重载。
- **更新检查**　默认优先解锁已验证的本机副本，并在后台核对云端笔记版本。前台每 15 分钟检查一次，回到前台时若距上次成功检查已满 5 分钟也会检查。有变化时回到课程页点「刷新笔记」获取新版。主动选择离线只读时暂停检查。
- **离线只读**　启用缓存后，已验证的 v5 分片和离线清单在 IndexedDB 中加密保存。成功同步的批注和共享标题另存为加密副本。断网时可在解锁页选择「使用本机副本」并输入密钥。副本可能落后于云端，联网后点击「联网刷新」。旧版数据库、首次未完成同步或系统回收缓存时需重新联网。
- 应用资源可离线加载。密钥和 PAT 仅保存在当前页面会话中。阅读进度在本机记录最近 64 个课次的编号和数值位置，不含标题或正文。关闭缓存可清除本机副本和进度。公用设备请在首次解锁前取消缓存。退出前请同步未提交的批注。

---

## 核心特性

- **一堂课一份复习级笔记**：按课堂讲授脉络整理定义、定理、推导与例题，公式使用 LaTeX 排版；在对应段落嵌入带录播时间戳的课堂原图与板书。
- **作业与课务核对**：把作业题号、页码、截止时间与调课提醒置顶呈现；板书识别与前后口述交叉核对，存在歧义时自动标为「待核对」，不臆造结论。
- **质量守门与审核修订**：识别阶段支持静音过滤、提示词回显检测与识别缺口审计；可结合大模型完成一轮理论审核与有界修订。
- **三端随处阅读与知识检索**：网页端浏览器本地解密即开即用；macOS / Windows 与网页端共用阅读器排版（`frontend/reader/`），支持概念名称检索与段内「查找相关内容」语义关联（含行内公式预览）、阅读位置记忆，以及一键导出 Markdown 和带章节书签的 A4 批量 PDF。
- **阶段重跑与多课批量审核**：桌面端支持复用已完成 ASR 单独重跑「摘要」「配图」或「理论审核」，审核与批量审核绑定内容指纹以防误推；校园登录支持直连与 WebVPN 自动探测恢复。
- **独立使用或云地协同**：桌面端支持「个人工作区」开箱即用，也支持关联加密 `data` 分支与云端每日任务无缝协同；AI 成稿可在兼容 API 与本机 `agy` 间自由切换。

---

## 云端与本地协同：识别调度 × 成稿路线双轨并行

在项目工作区中，系统围绕同一个加密 `data` 分支构建，**「识别算力在哪跑（云端调度 vs 本机加速）」**与**「用什么模型成稿（免 API vs 兼容 API）」**可自由组合、并行协同：

```mermaid
flowchart LR
    Data["加密 data 分支（课程库 · 分片 · local_claim）"]

    subgraph CloudTrack["算力方案 A：云端多 Runner 并行调度（每日 18:00 UTC+8）"]
        Planner["规划队列（最多 256 课次，跳过已完成/local_claim）"] --> Pool["1 控制器 + 最多 14 子 Runner（最多 5 堂并行，单堂最多 6 路动态领 2 分钟块）"]
        Pool --> PublishC["单堂完成即独立汇总、审核与推送（整批收尾按课发 PDF 邮件）"]
    end

    subgraph LocalTrack["算力方案 B：本机桌面端加速（macOS MLX / Windows CUDA）"]
        Claim["1. 写入 48h local_claim 防重 · 本机流水线识别"] --> Choice{"2. 选择成稿路线"}
        Choice -->|免 API| Agy["本机 Antigravity (agy) 沙盒成稿"]
        Choice -->|兼容 API| API["DeepSeek / OpenAI / Anthropic 接口按任务路由"]
        Agy --> ReviewL["3. 离线阅读审核 → 并排比对后安全推送"]
        API --> ReviewL
    end

    Data <-->|跳过占位 / 检查点| Planner
    PublishC -->|加密分片| Data
    ReviewL -->|原子合并推送| Data
    Data -->|网页 / 客户端解密| Reader["浏览器与桌面端离线阅读"]
```

### 1. 识别调度：云端并行调度 vs 本机硬件加速

| 维度 | 方案 A：云端全局调度识别（GitHub Actions） | 方案 B：本机桌面端加速（macOS / Windows） |
| --- | --- | --- |
| **算力与并发模型** | 每日 `18:00 (UTC+8)` 自动触发；默认 `shard_mode=shared` **全局 Runner 调度池**：**1 台控制器 + 最多 14 台子 Runner**（全链路最多 15 台），同时推进最多 **5 堂活跃课次**、单堂 ASR 最多 **6 台动态领块**（约 2 分钟无损加密 FLAC 块） | Apple Silicon（**MLX `bf16`** 双块并发）或 NVIDIA（**PyTorch CUDA**）；多堂排队时最多两堂重叠（上一堂识别时下一堂提前获取音频/课件），GPU 锁保证单模型稳定执行 |
| **调度与发布节奏** | 按 VAD 原块时长与历史速度估算 Worker 数；单堂全部块完成后立即独立进 `LectureRunner` 总结、审核并推库，整批收尾时按课程批量发信 | 识别完成停在**待审核**，先在离线阅读器审阅再批量勾选推送（个人模式直接写入本地加密库）；过程可随时在块边界安全暂停、保留检查点续跑 |
| **容错与检查点** | AES-GCM 加密 Git CAS 派发日志与检查点保留 **7 天**，中途失败重跑父工作流即可只补未完成块，不丢失已识别分片 | 加密检查点本地持久保存，断电或暂停后直接从已完成块续跑；也可直接导入本机音视频离线转写 |

> 技术细节可参阅 [正式处理链与共享调度池](docs/parallel-course-pilot.md)。

### 2. 成稿路线：免 API 模式 vs 多协议 API 路由

| 维度 | 路线 A：免 API 模式（本机 Antigravity `agy`） | 路线 B：API 模式（DeepSeek / OpenAI 兼容 / Anthropic 兼容） |
| --- | --- | --- |
| **密钥与协议** | **无需任何外部 LLM API Key**（依赖本机已登录的 `agy` CLI） | 支持 **DeepSeek 官方**、**OpenAI 兼容**（`/chat/completions`）与 **Anthropic 兼容**（`/v1/messages`）接口 |
| **模型路由能力** | 本机桌面端识别完成后直接本地调用，零密钥门槛快速成稿 | 支持**按任务分配服务与模型**（摘要、理论复核、笔记修订、读图与配图、转录疑点复核可分别指定），并支持云端 Actions 每日调度 |
| **成稿与安全隔离** | 在空白临时目录以 `--sandbox` 启动 `agy`（禁用写文件/终端/MCP，环境变量白名单隔离凭据），不传入校园账号与数据库密钥 | 支持多帧作业看图、课堂智能选图、**一轮理论审核 + 有界修订**、可选豆包 ASR 疑点补救与每日邮件 PDF 投递 |

### 3. 云地双向协同保护

- **48 小时占坑防重（`local_claim`）**：项目工作区启动队列时，会向远端 `data` 登记 48 小时有效的本机认领标记；云端每日调度扫描到同一课次时自动跳过，避免云端 Runner 与本机重复计算。
- **并排对比防误覆盖**：若因定时差导致云端与本机都生成了同一堂课，推送前对话框会拉取最新 `data` 并**并排展示两份笔记的字数、配图数、成稿模型与邮件回执**——由你选择「保留云端」或「用本机覆盖云端」（保留整库加密备份与原稿 `replaced-cloud-summary.md`，且不重复发送邮件）。

---

## 课次筛选、异常处理与配置参考

### 课程节次精准过滤

| Secret | 示例 | 说明 |
| --- | --- | --- |
| `COURSE_SESSION_RULES` | `12345=周一第1-2节\|周三第6-8节` | 白名单：只处理指定节次 |
| `COURSE_SESSION_EXCLUSIONS` | `12345=周一第6-10节` | 固定排除：与规则重叠时排除 |
| `COURSE_SESSION_OVERRIDE_DATES` | `2026-09-20,2026-10-01` | 调课放行日期（排除规则仍生效） |

### 常见断点与异常处理

- **本机识别中途暂停/中断**：已保存块的转写、音频指纹与检查点持久化在加密本地存储中，点「继续」直接从断点续跑，不重跑已完成块；单个失败课次也可在队列中单独重试。
- **云端任务告警**：桌面端「待处理」与加密 Actions Artifacts（保留 7 天）可定位具体阶段；若仅在摘要阶段失败，可复用已完成转录直接重试成稿。
- **删除与永久忽略**：网页端对单堂课执行「删除并永久忽略」后，将清理对应内容并写入永久忽略标记，后续不再扫描。

<details>
<summary>完整 Secrets / 环境变量配置清单（点击展开）</summary>

#### 账号、课程与加密
| 变量名 | 用途 |
| --- | --- |
| `STUID` | 校园学号 |
| `UISPSW` | UIS 登录密码 |
| `UIS_OTP_SECRET` | 绑定的动态口令 Base32 TOTP 种子（可选） |
| `COURSE_IDS` | 订阅课程 ID，英文逗号分隔 |
| `DB_ENCRYPTION_KEY` | 笔记库及仓库加密配置共用密钥（至少 32 位建议） |

#### 模型服务（本机 `agy` 模式可不填以下云端 LLM Key）
| 变量名 | 用途 |
| --- | --- |
| `DEEPSEEK_API_KEY` | DeepSeek 文字摘要、作业看图、选图与理论审核 |
| `GEMINI_API_KEY` | Gemini 文字摘要模型 |
| `DASHSCOPE_API_KEY` | ModelScope 文字模型（沿用旧变量名） |
| `DOUBAO_ASR_API_KEY` | 可选，配合 `DOUBAO_ASR_ENABLED=true` 补救疑似识别缺口 |
| `TAVILY_API_KEY` | 可选，检索公开知识疑点 |

> 可用 `SUMMARY_PROVIDER_ORDER`（如 `gemini,deepseek,modelscope`）、`GEMINI_SUMMARY_MODELS` 与 `*_BASE_URL` 覆盖默认服务商顺序及端点，详见 [src/runtime/config.py](src/runtime/config.py)；桌面端可在设置中直接配置多协议服务并按任务分配模型。

#### 邮件投递（可选）
| 变量名 | 用途 |
| --- | --- |
| `SMTP_EMAIL` / `SMTP_PASSWORD` | 发件邮箱与 SMTP 授权码 |
| `RECEIVER_EMAILS` | 收件邮箱列表（逗号、分号或换行分隔） |

</details>

---

## 工作原理与文档索引

两端共享同一套核心处理规则（源码集中在 `src/`）：`aac_auto` 范围音频验证 → Silero VAD 静音切分与约两分钟检查点块 → Qwen3-ASR 1.7B 识别与回显补救 → 课件 OCR / 作业多帧核对 / 课堂原图精选 → 成稿与理论审核 → 分片加密存入 `data` 分支（或本地个人加密库）。

```bash
# 运行本地核心测试（不依赖 GPU / 校园网络）
python -m unittest discover -s tests
```

<details>
<summary>完整技术文档导航（点击展开）</summary>

| 文档 | 内容 |
| --- | --- |
| [macOS 应用](macos-app/README.md) | 首次使用引导、个人/项目工作区、AI 路由、签名更新与三个页面 |
| [Windows 客户端](windows_app/README.md) | CUDA 识别、安装包、兼容 API、GPU 遥测与 DPAPI 配置 |
| [本机安装与命令行](docs/local-history-refresh.md) | Apple Silicon 环境、`local-history.command` 预览、续跑与发布 |
| [个人部署](PERSONAL_DEPLOYMENT.md) | Secrets、Actions 权限、清理与停用 |
| [共用识别流程与引擎架构](docs/recognition-pipeline.md) | `src/engine/` 公共引擎、AAC/MP4 流式获取、自动术语库、配图、理论审核与阶段重跑 |
| [正式处理链与共享调度池](docs/parallel-course-pilot.md) | 规划、1+14 共享 Runner 队列调度、断点恢复与分段发布 |

</details>

## 上游来源与许可证

- **上游项目**：本项目基于上游开源仓库独立维护，保留原作者及贡献者的来源署名与 Git 历史。[上游仓库](https://github.com/LeafCreeper/Fudan_iCourse_Subscriber) · [来源与传播说明](docs/upstream-permission.md)
- **开源许可**：项目代码采用 MIT 许可证，随附第三方组件沿用各自许可。[MIT LICENSE](LICENSE)
