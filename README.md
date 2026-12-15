# iCourseNotes

> 自动整理复旦 iCourse 课堂回放的笔记工具：在本机或云端把课堂录音转成文字，结合课件截图和板书，生成带公式、配图和重点校对的结构化笔记。支持 **macOS（Apple Silicon）**、**Windows（NVIDIA 显卡）** 和 **网页端（GitHub Pages + Actions）**。

> [!IMPORTANT]
> 请只用来整理你自己选修、且有权访问的课程内容，不要在树洞、班级群或社交平台传播录播、课件或整理后的笔记。详情见[上游来源与传播说明](docs/upstream-permission.md)。

## 界面预览

### 网页端加密阅读器

不用在 GitHub 上明文公开笔记——笔记以密文形式放在 `data` 分支里，打开你的 GitHub Pages 页面后，输入自己的数据库密钥即可在浏览器本地解密阅读、搜索知识点、导出或清理单节课数据。

![课程与笔记网页查看器](docs/frontend.png)

### macOS 与 Windows 桌面端

如果平时习惯直接在电脑上看回放、跑识别，Mac 和 Windows 客户端把「检查新回放 → 本机语音识别 → 审核笔记 → 同步推送」做成了一套完整界面，支持硬件占用监控和批量导出带书签目录的 PDF。

| macOS 笔记阅读器 | macOS 识别与硬件监控 |
| :---: | :---: |
| ![macOS 桌面端笔记阅读器](docs/macos-notes-preview.png) | ![macOS 桌面端识别与监控](docs/macos-recognize-preview.png) |

![Windows 桌面端深色模式预览](docs/windows-dark-preview.png)

### 跨设备批注

看笔记的时候，划选段落或点一下公式就能加上高亮、`★ 重点`、`★★ 核心`、`待复习`、`已掌握` 和手写想法，也可以把同一门课里前后相关的概念串起来跳转；按一下 `M` 键就能暂时隐藏批注，还原干净阅读界面。所有批注都会用当前仓库的 `DB_ENCRYPTION_KEY` 加密存储，点击「同步笔记与批注」即可在 Mac、Windows 和网页端之间双向合并，导出 PDF 时也能一并带上。

![跨设备批注与复习清单示例（Mock 界面）](docs/annotations-preview.png)

## 平时用起来顺手在哪

- **三端一致的阅读与检索体验**：macOS、Windows 和网页端共用同一套阅读器排版（`frontend/reader/`），公式离线渲染不卡顿，配图支持点击放大看原图；支持跨学期搜索课程与概念名，选中段落还能直接点「查找相关内容」翻找以前学过的相关片段。
- **语音识别尽量放本机，省时间也省 API 费用**：Mac 用 MLX、Windows 用 CUDA 在本机运行 Qwen3-ASR-1.7B，尽量只用流式音频解码而不把整段大视频落盘；实在听不清的专业词或疑难短片，才会按需送去豆包语音（每节课限额 900 秒 / 40 段）或联网/视觉模型复核。
- **写歪了不用从头重来**：如果觉得某节课的摘要太简略、配图没选准，或者想换个大模型重新检查公式推导，在客户端里直接点「重新生成摘要」「重新配图」「重新理论核验」就行，会自动复用之前已经跑好的语音转录，不用再等半小时。
- **多课批量审核，推送前防撞车**：本机刚跑完的笔记会先停在“待审核”列表，支持多门课一起勾选确认后推送；本机开跑时会自动向云端登记一个 48 小时的占用标记，云端每日任务看到后就会跳过同一节课；万一两边都跑了，推送前也会并排亮出字数、配图和模型信息，由你决定留云端还是覆盖。
- **端到端加密缓存**：所有课次笔记与批注默认走 AES-256-GCM 加密存放；网页端用浏览器自带的 IndexedDB 只缓存加密后的分片，退出登录即清理本地解密状态。

## 怎么开始用

### Mac 用户（Apple Silicon）

1. 去 Releases 下载安装包，或按 [macOS 应用说明](macos-app/README.md) 用 `macos-app/build.sh` 从源码自己打包。
2. 首次打开会带你配好复旦校园账号（切换校园内外网会自动识别直连或 WebVPN）、大模型接口（DeepSeek、任意 OpenAI/Anthropic 兼容接口，或本机 Antigravity），以及下载约 4.08 GB 的 Qwen3-ASR 模型。
3. 既可以只在本机建一个「个人工作区」自己看，也可以关联自己的 GitHub 仓库做多端同步和批注合并。

### Windows 用户（x64 + NVIDIA 显卡）

1. 下载 `iCourseNotes-Setup.exe` 安装，或参照 [Windows 客户端说明](windows_app/README.md) 执行 `.\windows_app\install.ps1` 和 `.\windows_app\launch.ps1`。
2. 跑语音识别需要提前装好 NVIDIA 驱动和命令行里的 `FFmpeg`；如果还要跟 GitHub 同步，再准备 `Git` 和 `GitHub CLI` 即可（仅用来看笔记不需要显卡）。
3. 账号、二次验证密钥和 API Key 都会用 Windows DPAPI 加密存在本机。

### 想用 GitHub 自动每日更新 + 网页看笔记

1. Fork 本仓库，开启 GitHub Actions 和 GitHub Pages（把 `frontend/` 设为站点目录）。
2. 在仓库的 `Settings → Secrets and variables → Actions` 里填好校园账号、模型密钥和你自己生成的 `DB_ENCRYPTION_KEY`，详细步骤看[个人部署指南](PERSONAL_DEPLOYMENT.md)。
3. 建议先用 `iCourse Parallel Pilot` 单独试跑一门课确认效果和账单，没问题再交给 `iCourse Check` 每天北京时间 18:00 自动查漏补缺。

## 常用配置参考

### 主要 Secrets / 配置项

| 名称 | 是否必须 | 用途说明 |
| --- | :---: | --- |
| `STUID` / `UISPSW` | 是 | 复旦学号与 UIS 密码（只存在仓库私密 Secrets 或本机钥匙串/DPAPI 里） |
| `COURSE_IDS` | 是 | 想订阅的 iCourse 课程数字 ID，多门课用英文逗号隔开 |
| `DB_ENCRYPTION_KEY` | 是 | 给笔记和批注加密的密钥，可用 `openssl rand -hex 32` 随机生成，**不要和 UIS 密码一样** |
| `DEEPSEEK_API_KEY` | 是* | 用于整理笔记和检查公式（*桌面端也可以在设置里换成其他兼容接口） |
| `DOUBAO_ASR_API_KEY` | 否 | 可选的豆包语音 2.0 密钥（`volc.seedasr.auc`），专门用来补救听不清的疑难片段 |
| `TAVILY_API_KEY` | 否 | 可选联网查专业名词（每节课最多查 2 次，不会上传整段课堂内容） |
| `SMTP_EMAIL` / `SMTP_PASSWORD` / `RECEIVER_EMAILS` | 否 | 笔记邮件推送和连续失败提醒（QQ 邮箱需要用 SMTP 授权码） |

### 按课表筛选与调课

| 配置项 | 写法举例 | 怎么生效 |
| --- | --- | --- |
| `COURSE_SESSION_EXCLUSIONS` | `12345=周一第6-10节` | **最优先排除**：这个时段的录播一律不处理（哪怕调课也不绕过） |
| `COURSE_SESSION_RULES` | `12345=周一第1-2节\|周三第6-8节` | 只看指定周几和节次；多条用 `\|` 隔开，想全要就写 `全部`；没列在里面的课默认全处理 |
| `COURSE_SESSION_OVERRIDE_DATES` | `2026-09-20,2026-10-01` | 遇到调休补课把实际日期填进来即可放行（同样受排除规则约束） |

> [!NOTE]
> 如果你的复旦 UIS 开了双因素动态码（TOTP），可以在桌面端设置里填一次绑定时的 Base32 密钥自动验证，或者登录弹窗时直接手输 6 位验证码。云端某节课连续失败 3 次会自动暂停并发邮件通知，不会一直死磕重试。

## 延伸阅读

| 文档 | 内容 |
| --- | --- |
| [macOS 应用文档](macos-app/README.md) | 首次设置、个人/项目工作区切换、模型按任务分配、更新签名与本地构建 |
| [Windows 客户端文档](windows_app/README.md) | 安装包与源码运行、CUDA 要求、兼容 API 与 GPU 实时监控 |
| [个人部署指南](PERSONAL_DEPLOYMENT.md) | GitHub Secrets、Pages 部署、每日调度、单课验证与停用清理 |
| [共用识别流程](docs/recognition-pipeline.md) | 公共识别引擎结构、流式音频、术语自动积累、配图选择与理论审核机制 |
| [本机安装与命令行](docs/local-history-refresh.md) | Apple Silicon CLI 环境、`local-history.command` 与本地对照预览 |
| [云端处理链与并发调度](docs/parallel-course-pilot.md) | Actions 多机协作队列（1+14 并发）、中断恢复与分段发布 |
| [上游来源与传播说明](docs/upstream-permission.md) | 项目由来与使用边界 |

## 致谢与许可

- **上游项目**：基于 [LeafCreeper/Fudan_iCourse_Subscriber](https://github.com/LeafCreeper/Fudan_iCourse_Subscriber) 持续维护，完整保留原作者及贡献者的署名与 Git 提交历史 · [来源与传播说明](docs/upstream-permission.md)。
- **开源许可**：代码基于 [MIT 许可证](LICENSE) 开源；引用的第三方前端静态资源（见 `frontend/reader/vendor/`）沿用各自原许可。
