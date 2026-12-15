# iCourseNotes

> 自动获取复旦 iCourse 课堂回放、课件与作业画面线索，通过本地语音识别与多模型协同生成结构化课程笔记、配图与理论复核，支持 **macOS（Apple Silicon MLX）**、**Windows（x64 CUDA）** 与 **GitHub Pages + Actions** 三端协同与端到端加密同步。

> [!IMPORTANT]
> 本项目仅限本人学习与整理有权访问的课程资料，请遵守[上游来源与传播说明](docs/upstream-permission.md)，勿在公开渠道扩散校内录播、课件或整理内容。

## 效果展示

### 网页端加密阅读器

浏览器端本地读取并解密 `data` 分支中的课程分片，支持离线排版数学公式、缩放配图、关键词与概念关联检索以及单课加密导出 / 删除。

![课程与笔记网页查看器](docs/frontend.png)

### macOS 与 Windows 桌面端

两端共享同一套离线阅读器（`frontend/reader/`）与公共识别引擎（`src/engine/`），内置本地课表检索、语音识别进度与硬件监控、待审核管理及冲突比对推送。

| macOS 笔记阅读器 | macOS 识别与监控 |
| :---: | :---: |
| ![macOS 桌面端笔记阅读器](docs/macos-notes-preview.png) | ![macOS 桌面端识别与监控](docs/macos-recognize-preview.png) |

![Windows 桌面端深色模式预览](docs/windows-dark-preview.png)

## 核心能力

### 共享阅读器与知识检索

- **三端统一阅读器（`frontend/reader/`）**：macOS SwiftUI、Windows Qt 与 GitHub Pages 网页端共用统一排版样式，支持 KaTeX 离线公式渲染、章节目录、配图点击放大、阅读位置记忆与折叠整理转录 / 本机识别原文。
- **概念名称搜索与跨段关联**：支持跨学期搜索课程与知识点，支持段内查找相关内容与本地语义关联检索；检索结果与引用链接支持行内公式预览，且退出登录时自动清理已解密的阅读状态与会话缓存。
- **批量导出**：桌面端支持按学期、课程或全部课次批量导出 Markdown 与带书签目录的 A4 PDF。

### 跨设备批注

- **私有批注与复习标记**：阅读器支持文本段落划词高亮、批注卡片、待复习（Review Mark）标记与同课程知识点引用跳转，并支持导出时附带批注内容。
- **本地加密缓存与双向合并**：批注与笔记正文独立加密缓存于各端本地工作区；桌面端在「同步笔记与批注」时基于当前仓库的 `DB_ENCRYPTION_KEY` 与 `data` 分支执行双向合并，自动Pull不上传本地修改，更换同步仓库时按仓库隔离本地状态。

### 统一识别引擎与阶段重跑

- **统一调度契约（`src/engine/`）**：macOS（Apple Silicon MLX）、Windows（NVIDIA CUDA）与 GitHub Actions 共享 CPU Worker 共用同一套阶段状态机、产物身份图（`artifacts.py`）与无密钥模型配置指纹（轮换 API Key 不触发重摘）。
- **流式媒体获取与校园路由自适应**：优先通过 `aac_auto` 按字节范围流式拉取 AAC 音轨直接送入 FFmpeg 解码（无需落盘完整音视频），不支持时自动回退至本机签名 MP4 范围中转；校园接入支持无凭据直连与 WebVPN 自动探测及故障切换。
- **多源证据与自动术语库（`AutomaticGlossary`）**：本地默认由 Qwen3-ASR-1.7B + Silero VAD 完成转写，可选豆包 ASR 对疑难短片段定点复核（整课共享上限 900 秒 / 40 段），结合课件 OCR、作业多帧视觉识别与联网术语核查，并按“基础库 → 候选库 → 确认库”跨课次增量沉淀专业术语。
- **配图与理论审核**：在时间轴区间智能匹配课件截图或视频画面作为章节配图；成稿后执行理论审核，针对概念、公式与推导问题保留原稿并触发一次修订。
- **阶段重跑与复用**：支持按需重跑「重新生成摘要」「重新配图」「重新理论核验」，自动复用已验证的 ASR 转录产物；重跑前核对付费服务预算，写入中断时自动回滚不完整状态。

### 审核、冲突防护与端到端加密

- **版本绑定单堂与批量审核**：桌面端新识别结果默认停留在待审核状态；支持单堂审核确认及多课程「批量审核…」，每次审核绑定当前内容的加密指纹，内容重跑或变更后自动失效，防止未阅修订被误推。
- **云端并发保护与局部覆盖**：桌面端启动本机识别时会向云端登记 48 小时有效的 `local_claim`，云端每日流程自动跳过，避免重复计费；推送前比对远端最新版本，云端已有笔记时并排展示字数、配图与模型信息供选择保留或覆盖，且仅以 AES-256-GCM（`ICSGCM01`）更新受影响分片。
- **网页密文缓存与快速同步**：网页端通过 IndexedDB（`cipher-cache.js`）缓存已验证的加密分片减少重复下载；同步流程内置 Git 裸仓库复用与状态缓存清理。

## 快速开始

根据使用场景选择以下任一方式：

### 1. macOS 桌面应用（Apple Silicon）

1. 前往 GitHub Releases 下载安装包（或按 [macOS 应用说明](macos-app/README.md) 从源码执行 `macos-app/build.sh` 构建）。
2. 首次启动按引导填写复旦校园账号、AI 模型服务（支持 DeepSeek、OpenAI / Anthropic 兼容接口或本机 Antigravity）并下载 Qwen3-ASR 模型（约 4.08 GB）。
3. 可按个人工作区独立使用，或关联已有 GitHub 同步仓库以协同审核、推送与双向合并批注。

### 2. Windows 桌面客户端（NVIDIA CUDA）

1. 在 Windows x64 环境运行安装包 `iCourseNotes-Setup.exe`，或参照 [Windows 客户端说明](windows_app/README.md) 使用 `.\windows_app\install.ps1` 与 `.\windows_app\launch.ps1` 从源码启动。
2. 确保已安装兼容 NVIDIA 驱动与 PATH 中的 `FFmpeg`；如需云端同步还需安装 `Git` 与 `GitHub CLI`。
3. 首次启动将通过 DPAPI 安全保存校园账号、TOTP 密钥及模型配置，在「识别」页即可检查回放并队列识别。

### 3. 云端自动化与 GitHub Pages 网页阅读器

1. Fork 本仓库并启用 GitHub Actions 与 GitHub Pages（将 `frontend/` 部署为站点）。
2. 在仓库 `Settings → Secrets and variables → Actions` 配置校园账号、模型密钥及独立生成的随机 `DB_ENCRYPTION_KEY`，详见 [个人部署指南](PERSONAL_DEPLOYMENT.md)。
3. 先通过 `iCourse Parallel Pilot` 验证单门课程，确认转录、摘要、配图及邮件通知正常后再启用每日定时任务 `iCourse Check`（默认北京时间每日 18:00 运行）。

## 配置参考

### 常用 Secrets 与环境变量

| 配置项 | 必填 | 说明 |
| --- | :---: | --- |
| `STUID` / `UISPSW` | 是 | 复旦学号与 UIS 登录密码（仅存入私密 Secrets 或本机钥匙串/DPAPI） |
| `COURSE_IDS` | 是 | 订阅课程的 iCourse 数字 ID，多个使用英文逗号分隔 |
| `DB_ENCRYPTION_KEY` | 是 | 数据库与跨端批注主密钥，建议使用 `openssl rand -hex 32` 生成，**不可与 UIS 密码相同** |
| `DEEPSEEK_API_KEY` | 是* | DeepSeek 摘要与复核密钥（*桌面端亦可改配兼容 OpenAI / Anthropic 接口或本机模型） |
| `DOUBAO_ASR_API_KEY` | 否 | 豆包语音 2.0 标准版密钥（`volc.seedasr.auc`），仅用于 Qwen 疑难短片段复核 |
| `TAVILY_API_KEY` | 否 | 可选联网术语检索（每节课上限 2 次基础查询，不上传课堂正文） |
| `SMTP_EMAIL` / `SMTP_PASSWORD` / `RECEIVER_EMAILS` | 否 | 邮箱推送与失败摘要通知（QQ 邮箱需使用 SMTP 授权码） |

### 课次筛选与调课规则

| 变量名 | 格式示例 | 规则优先级与行为 |
| --- | --- | --- |
| `COURSE_SESSION_EXCLUSIONS` | `12345=周一第6-10节` | **最高优先级**：固定排除对应时段，优先级高于白名单与调课例外 |
| `COURSE_SESSION_RULES` | `12345=周一第1-2节\|周三第6-8节` | 按课程设置白名单（多条以 `\|` 分隔，或填 `全部`）；未列出的课程处理全部可播课次 |
| `COURSE_SESSION_OVERRIDE_DATES` | `2026-09-20,2026-10-01` | 调课 / 补课日期白名单，对所有已配置课程放行，但不绕过固定排除时段 |

> [!NOTE]
> 如复旦 UIS 启用了双因素验证器，可在桌面端设置填写绑定验证器时的 Base32 密钥（TOTP），或在登录弹窗中手动输入动态口令。同一云端课次连续失败 3 次后会自动暂停重试并邮件提醒。

## 技术文档

| 文档 | 说明 |
| --- | --- |
| [macOS 应用文档](macos-app/README.md) | 首次引导、工作区隔离、AI 服务路由、更新签名验证与构建打包 |
| [Windows 客户端文档](windows_app/README.md) | 安装包与源码运行、CUDA 驱动要求、兼容 API 与 GPU 遥测监控 |
| [个人部署指南](PERSONAL_DEPLOYMENT.md) | GitHub Actions Secrets、每日调度、单课验证、前端导出/删除与停用规范 |
| [共用识别流程与引擎架构](docs/recognition-pipeline.md) | `src/engine/` 模块职责、AAC/MP4 流式获取、自动术语库、配图、理论审核与阶段重跑 |
| [本机安装与命令行工具](docs/local-history-refresh.md) | Apple Silicon CLI 环境、`local-history.command` 使用及离线预览 |
| [云端正式处理链与调度池](docs/parallel-course-pilot.md) | 共享 Runner 队列（1+14 并发调度）、协调分支、检查点恢复与分段发布 |
| [上游来源与传播说明](docs/upstream-permission.md) | 项目来源声明与合规使用边界 |

## 上游来源与许可证

- **上游项目**：基于 [LeafCreeper/Fudan_iCourse_Subscriber](https://github.com/LeafCreeper/Fudan_iCourse_Subscriber) 独立演进维护，保留原作者及贡献者的署名与 Git 历史 · [来源与传播说明](docs/upstream-permission.md)。
- **开源许可**：项目代码遵循 [MIT 许可证](LICENSE)，随附第三方组件（包括 `frontend/reader/vendor/` 离线静态库等）沿用各自原始许可。
