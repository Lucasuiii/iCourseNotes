# iCourseNotes

把 iCourse 课堂录播整理成结构化中文课程笔记：每堂课自动生成带 LaTeX 公式、课堂板书/课件原图与作业提醒的复习笔记，支持**云端自动巡检 + Apple Silicon Mac / NVIDIA Windows 本地识别 + 网页加密阅读**，也可直接调用本机 **Antigravity (`agy`)** 应用免 LLM API 密钥成稿。

> 请遵守传播说明，仅用于本人有权访问的课程与个人学习，避免在树洞、班级群、大群或社交媒体等渠道发布、传播或推广。

[打开网页阅读器](https://lucasuiii.github.io/iCourseNotes/) · [下载 macOS 应用](https://github.com/Lucasuiii/iCourseNotes/releases/latest) · [macOS 使用说明](macos-app/README.md) · [下载 Windows 应用](https://github.com/Lucasuiii/iCourseNotes/releases/tag/windows-app-v1.0.0) · [Windows 客户端](windows_app/README.md) · [个人部署指南](PERSONAL_DEPLOYMENT.md)

---

## 核心特性

- **一堂课一份复习级笔记**：按课堂讲授脉络整理定义、定理、推导与例题，公式使用 LaTeX 排版；在对应段落嵌入带录播时间戳的课堂原图与板书。
- **作业与课务核对**：把作业题号、页码、截止时间与调课提醒置顶呈现；板书识别与前后口述交叉核对，存在歧义时自动标为「待核对」，不臆造结论。
- **质量守门与审核修订**：识别阶段支持静音过滤、提示词回显检测与识别缺口审计；可结合云端模型完成理论审核与有界修订。
- **三端随处阅读与导出**：网页端浏览器本地解密即开即用；macOS / Windows 桌面端离线缓存、阅读位置记忆、一键导出 Markdown 与带章节书签的 A4 批量 PDF。
- **云端 × 本地无缝协同**：云端与双端本地识别共享同一份加密 `data` 分支，支持本机 Antigravity (`agy`) 与云端 API 两条成稿路径自由切换。

---

## 前端界面一览

### 1. 网页端加密阅读器（GitHub Pages）

零后端静态部署。打开网页后输入 `DB_ENCRYPTION_KEY`（或由浏览器密码库自动填充），所有加密分片在**浏览器本地解密**，支持按学期/课程筛选、全文检索、目录导航、KaTeX 公式、原图灯箱查看，以及单篇 Markdown（含图包 ZIP）/ PDF 打印导出：

![课程与笔记网页查看器](docs/frontend.png)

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
| **macOS 客户端**（[详情](macos-app/README.md)） | Apple Silicon **MLX (`bf16`)** 双块并发解码 | **识别**：实时全机 GPU/功耗/内存/温度曲线、阶段步进条、断点暂停与续跑<br>**笔记**：多画布与 6 套强调色联动阅读器、可折叠课程目录、按「学期 → 课程 → 课次」生成带书签的合并 PDF<br>**同步**：与云端并排比对覆盖或保留云端、一键复制 Claude / Antigravity MCP JSON 配置 |
| **Windows 客户端**（[详情](windows_app/README.md)） | NVIDIA **PyTorch CUDA** | **识别**：两秒级 NVIDIA GPU 活跃度/显存/功耗遥测、块边界安全暂停/断点续跑、本地音视频导入转写<br>**笔记与同步**：复用同一离线阅读引擎、DPAPI 本机密钥加密保存、审核后并排校验安全推送 |

此外，工具栏左侧的**「待处理」**通知中心会统一汇总待审核/待推送笔记、识别或推送异常以及云端每日巡检提醒，点击即可直达对应课次或 Actions 运行页。

---

## 云端与本地协同：识别调度 × 成稿路线双轨并行

系统围绕同一个加密 `data` 分支构建，**「识别算力在哪跑（云端调度 vs 本机加速）」**与**「用什么模型成稿（免 API vs 商业 API）」**均可自由组合、并行协同：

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
        Choice -->|商业 API| API["DeepSeek / Gemini 成稿与理论审核"]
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
| **调度与发布节奏** | 按 VAD 原块时长与历史速度估算 Worker 数；单堂全部块完成后立即独立进 `LectureRunner` 总结、审核并推库，整批收尾时按课程批量发信 | 识别完成停在**待审核**，先在离线阅读器审阅再批量勾选推送；过程可随时在块边界安全暂停、保留检查点续跑 |
| **容错与检查点** | AES-GCM 加密 Git CAS 派发日志与检查点保留 **7 天**，中途失败重跑父工作流即可只补未完成块，不丢失已识别分片 | 加密检查点本地持久保存，断电或暂停后直接从已完成块续跑；也可直接导入本机音视频离线转写 |

> 技术细节可参阅 [正式处理链](docs/parallel-course-pilot.md)、[Runner 调度与共享 ASR 队列](docs/global-runner-pool.md)。

### 2. 成稿路线：免 API 模式 vs 商业 API 模式

| 维度 | 路线 A：免 API 模式（本机 Antigravity `agy`） | 路线 B：商业 API 模式（DeepSeek / Gemini / ModelScope） |
| --- | --- | --- |
| **LLM 密钥要求** | **无需任何外部 LLM API Key**（依赖本机已登录的 `agy` CLI） | 需配置至少一组模型密钥（如 `DEEPSEEK_API_KEY`、`GEMINI_API_KEY`、`DASHSCOPE_API_KEY`） |
| **适用运行环境** | 本机桌面端识别完成后直接本地调用（无需把课堂数据交给云端 API 计费） | 本机桌面端与 GitHub Actions 云端每日调度均可使用 |
| **成稿与安全隔离** | 在空白临时目录以 `--sandbox` 启动 `agy`（禁用写文件/终端/MCP，环境变量白名单隔离凭据），不传入校园账号与数据库密钥 | 调用云端 API 成稿，并支持 DeepSeek 多帧作业看图与课堂智能选图 |
| **理论审核 / 豆包 / 发信** | 主打零密钥门槛、快速成稿与本地审核推送 | 支持 DeepSeek **一轮理论审核 + 有界修订**、可选豆包 ASR 疑点补救与每日邮件 PDF 投递 |

> macOS 可在「设置 → AI 服务」配置 DeepSeek、OpenAI 兼容和 Anthropic 兼容接口，按任务分配模型，或使用本机 Antigravity。详见 [macOS 使用说明](macos-app/README.md)。

### 3. 云地双向协同保护

- **48 小时占坑防重（`local_claim`）**：本地桌面端一启动队列，就会向远端 `data` 登记 48 小时有效的本机认领标记；云端每日调度扫描到同一课次时自动跳过，避免云端 Runner 与本机重复计算。
- **并排对比防误覆盖**：若因定时差导致云端与本机都生成了同一堂课，推送前对话框会拉取最新 `data` 并**并排展示两份笔记的字数、配图数、成稿模型与邮件回执**——由你选择「保留云端」或「用本机覆盖云端」（保留整库加密备份与原稿 `replaced-cloud-summary.md`，且不重复发送邮件）。

---

## 快速开始：按需求选择使用方式

几种方式共用同一加密 `data` 分支，可单独启用或随时并行：

| 使用方式 | 适用场景 | 最低前置准备 |
| --- | --- | --- |
| **只阅读（网页 / 客户端）** | 已有维护好的加密笔记库 | 数据库密钥 `DB_ENCRYPTION_KEY` |
| **本地桌面端 · 免 API 模式** | 本机转录 + 调用本机 `agy` 无密钥成稿 | macOS (Apple Silicon)、已登录 `agy` CLI、校园账号 |
| **本地桌面端 · API 模式** | 本机高速转录 + 完整作业视觉/配图/理论审核 | macOS / Windows (NVIDIA GPU)、校园账号、模型 API Key（推荐 `DEEPSEEK_API_KEY`） |
| **云端全自动每日任务（API）** | 无需开机，每天 18:00 自动出稿并发邮件 PDF | GitHub 仓库、校园账号、至少一组模型 API Key |

### 方式一：本地桌面端（支持免 API 与 API 方案自由切换）

1. **macOS 用户**使用内置环境构建时可直接按 [首次使用](macos-app/README.md#首次使用) 登录、选课、配置 AI 并下载语音模型。如从 [Releases](https://github.com/Lucasuiii/iCourseNotes/releases/latest) 下载的是旧版或精简包，请按 [本机安装与运行](docs/local-history-refresh.md) 与 [macOS 应用文档](macos-app/README.md) 配好共享 Python/MLX 环境与 `Qwen3-ASR-1.7B` 权重。在「识别」页勾选课次后可直接选择：
   - **Gemini（本机 `agy` · 免 API）**：确保本机已安装并登录 Antigravity（`~/.local/bin/agy`），即可零商业 API Key 自动成稿；
   - **DeepSeek API**：按配置密钥走完整配图、作业看图与理论审核流程。
2. **Windows 用户**：从安装包 `iCourseNotes-Setup.exe` 启动，或在仓库根目录运行 `.\windows_app\install.ps1` 与 `.\windows_app\launch.ps1`，配置校园账号与模型 API Key 即可启动 CUDA 本地识别，详见 [Windows 客户端说明](windows_app/README.md)。
3. **只阅读网页**：打开[笔记网页](https://lucasuiii.github.io/iCourseNotes/)，输入 `DB_ENCRYPTION_KEY` 即可浏览器本地解密阅读或导出。

### 方式二：GitHub Actions 云端每日任务

1. 按 [个人部署说明](PERSONAL_DEPLOYMENT.md) 启用 Actions 权限并填写 **Settings → Secrets and variables → Actions**（见下表）。
2. 先试跑验证：在 **Actions → iCourse Parallel Pilot → Run workflow** 中填写单个 `validation_course_id`，保持 `publish_results=false`、`send_email=false`，核对日期、识别、作业与配图结果。
3. 确认无误后开启 **iCourse Check**（每天 **18:00 UTC+8** 自动扫描新回放并发布/发信，已有笔记直接复用不重复计算）。[正式处理链](docs/parallel-course-pilot.md)

---

## 课次筛选、异常处理与配置参考

### 课程节次精准过滤

| Secret | 示例 | 说明 |
| --- | --- | --- |
| `COURSE_SESSION_RULES` | `12345=周一第1-2节\|周三第6-8节` | 白名单：只处理指定节次 |
| `COURSE_SESSION_EXCLUSIONS` | `12345=周一第6-10节` | 固定排除：与规则重叠时排除 |
| `COURSE_SESSION_OVERRIDE_DATES` | `2026-09-20,2026-10-01` | 调课放行日期（排除规则仍生效） |

### 常见断点与异常处理

- **本机识别中途暂停/中断**：已保存块的转写、音频指纹与检查点持久化在加密本地存储中，点「继续」直接从断点续跑，不重跑已完成块。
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

> 可用 `SUMMARY_PROVIDER_ORDER`（如 `gemini,deepseek,modelscope`）、`GEMINI_SUMMARY_MODELS` 与 `*_BASE_URL` 覆盖默认服务商顺序及端点，详见 [src/runtime/config.py](src/runtime/config.py)。

#### 邮件投递（可选）
| 变量名 | 用途 |
| --- | --- |
| `SMTP_EMAIL` / `SMTP_PASSWORD` | 发件邮箱与 SMTP 授权码 |
| `RECEIVER_EMAILS` | 收件邮箱列表（逗号、分号或换行分隔） |

</details>

---

## 工作原理与文档索引

两端共享同一套核心处理规则（源码集中在 `src/`）：`aac_auto` 范围音频验证 → Silero VAD 静音切分与约两分钟检查点块 → Qwen3-ASR 1.7B 识别与回显补救 → 课件 OCR / 作业多帧核对 / 课堂原图精选 → 成稿与理论审核 → 分片加密存入 `data` 分支。

```bash
# 运行本地核心测试（不依赖 GPU / 校园网络）
python -m unittest discover -s tests
```

<details>
<summary>完整技术文档导航（点击展开）</summary>

| 文档 | 内容 |
| --- | --- |
| [macOS 应用](macos-app/README.md) | 三个页面、本机 Antigravity (`agy`) 成稿、待处理与推送冲突 |
| [Windows 客户端](windows_app/README.md) | CUDA 识别、安装包、GPU 遥测与 DPAPI 配置 |
| [本机安装与命令行](docs/local-history-refresh.md) | Apple Silicon 环境、`local-history.command` 预览、续跑与发布 |
| [个人部署](PERSONAL_DEPLOYMENT.md) | Secrets、Actions 权限、清理与停用 |
| [共用识别流程](docs/recognition-pipeline.md) | 两端调用链、质量规则与资源恢复 |
| [处理链代码结构](docs/pipeline-architecture.md) | 核心模块与运行入口 |
| [正式处理链](docs/parallel-course-pilot.md) | 规划、识别、汇总与发布 |
| [Runner 调度与共享 ASR 队列](docs/global-runner-pool.md) | 动态领块、协调分支与恢复 |
| [作业与课务复核](docs/homework-review.md) | 多帧图像、题号依据与摘要保留 |
| [课程术语库](docs/automatic-course-glossary.md) | 候选、确认、日期隔离与冻结 |
| [笔记生成、配图与理论审核](docs/summary-figures.md) | 时间轴取图、图片存储和审核修订 |
| [Qwen 隔离基准与分片试验](docs/qwen-sharded-pilot.md) | 手动对照工作流与结果复用 |
| [媒体获取、认证与续传](docs/signed-media-transport.md) | 完整音频获取与源标识验证 |
| [历史更新](docs/historical-refresh.md) | 历史课程重跑与审批覆盖 |

</details>

## 上游来源与许可证

- **上游项目**：本项目基于上游开源仓库独立维护，保留原作者及贡献者的来源署名与 Git 历史。[上游仓库](https://github.com/LeafCreeper/Fudan_iCourse_Subscriber) · [来源与传播说明](docs/upstream-permission.md)
- **开源许可**：项目代码采用 MIT 许可证，随附第三方组件沿用各自许可。[MIT LICENSE](LICENSE)
