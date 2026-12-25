# iCourseNotes Windows 客户端

> 本目录包含共享 Python 后端与保留作为回退方案的 PySide6 桌面客户端。新版 Tauri 2 + React 客户端位于 [`../windows-tauri/`](../windows-tauri/)（默认安装至 `%LOCALAPPDATA%\iCourseNotes Desktop`，与旧版安装目录 `Programs\iCourseNotes` 及共享用户数据目录 `%LOCALAPPDATA%\iCourseNotes` 隔离，CUDA 依赖按需安装）。

在同步页选择「同步笔记与批注」，将使用当前仓库的数据库密钥双向合并加密批注。本机缓存仍使用设备本地密钥。[跨设备批注说明](../README.md#跨设备批注)

Windows 客户端使用 NVIDIA CUDA 本地执行 Qwen3-ASR。识别需要 Windows x64、NVIDIA 显卡及兼容驱动，音视频解码需要 PATH 中的 FFmpeg。同步需要 Git，检查新回放还需要能通过 GitHub CLI 读取 Actions 的账号。没有可用 CUDA 时，笔记阅读仍可使用。

## 工作台

顶部「笔记」与「工作台」在同一窗口切换。工作台左侧进入识别、同步、课程资料、AI 服务、校园账号与订阅、摘要风格和本机诊断。切换配置页会保留草稿，保存后生效。账号与工作区可在独立窗口新建或打开本机账号，分别保存配置、摘要风格、队列、资料和笔记。原账号的路径不变，GitHub CLI、模型 CLI 仍使用 Windows 用户的登录。校园动态口令可导入已有密钥，也可重新输入学号、密码，按学校提示完成绑定。重新绑定可能替换旧验证器。

课程资料按学期选择课程，拖入或添加 PDF。文件留在原处，移动或修改后请重新添加。Ctrl 或 Shift 多选课次，输入页码（如 2–5, 9，最多 24 页）或留空发送文字索引找页。扫描件请手动选页并关闭纯文字模式。识别新课时，先检查回放，再在资料页选择同一门课和文件，返回识别页勾选「识别后润色」。请确认所选服务可以接收摘要和资料，调用可能产生费用。补充版本仅用于本机阅读与导出，审核和发布使用原文。原文或配图标识变化时旧补充自动失效。

在阅读器「导出」中可直接保存本讲，也可按学期和课程选择多讲，勾选批注、讲义补充、配图或课堂转录。合并 PDF 按列表顺序生成课次书签，任一课次失败时保留原目标文件。

## AI 服务

除兼容 API 外，可添加 Antigravity、Claude Code 或 Codex。先安装、登录并将可执行文件加入 PATH，Claude Code 和 Codex 使用原生 EXE。可为同一服务建立多个命名配置，分别选择模型和推理强度。讲义润色按任务指定服务，未指定时沿用默认服务。全局 Antigravity 开关保留原有识别优先级。

## 兼容 API

在设置的「模型服务」中添加服务，填写名称、协议、Base URL、API Key、模型 ID 和最大输出 Token。OpenAI 兼容服务使用 Chat Completions，地址通常以 /v1 结尾。Anthropic 兼容服务使用 Messages，自动补 /v1。请勿附加请求路径。远程地址要求 HTTPS，本机可用 localhost 的 HTTP 服务。获取模型列表失败时可手填模型 ID。

指定默认服务后，可按摘要、复核、修订、配图和转录校对分别覆盖服务或模型。配图需要视觉模型。启用 Antigravity 时优先使用本机。兼容 API 凭据保存在本机加密设置中，更换地址或协议需重新填写密钥。仅使用可信服务，课程内容将发送到所选接口。

## 本学期选课

识别页点击「本学期选课」时自动读取个人课表。勾选课程并检查回放，再选择课次启动。此次选择不写入订阅。在「设置 → 校园账号」中可分别勾选云端和本地，保留学期外的 ID。「保存设置」只改本地。默认沿用笔记库订阅，应用选课后本地仅检查独立清单，清空可停用默认检查。「更新云端订阅」需确认仓库及全部 ID，并通过 GitHub CLI 覆盖该仓库的 Actions 密钥 COURSE_IDS。清空云端清单并确认更新后，暂停云端自动识别，保留已有笔记。GitHub 不支持读回原值，界面仅显示本机上次提交的清单。

## 离线界面预览

装好 Qt 依赖后，在仓库根目录运行 `python -m windows_app.packaging.preview`，加 `--check` 可自动检查公式渲染。预览使用示例账号、课程和临时工作区，设置仅供查看。正式客户端的笔记侧栏按日期和主题显示课次。配置笔记同步后，侧栏通过 GitHub CLI 获取当前账号和头像，离线时仍能从右下方齿轮打开设置。

## Windows 安装包

打包后的安装包由 `iCourseNotes-Setup.exe` 和同目录下所有 `iCourseNotes-Setup-*.bin` 文件组成，必须放在同一目录。双击安装程序，按提示安装后可从开始菜单启动，不需要安装 Python 或运行 PowerShell。安装包含 Python、Qt、CUDA 版 PyTorch 和客户端代码；体积较大。不包含 NVIDIA 驱动、Qwen 模型、Git、GitHub CLI 或 FFmpeg，使用相应功能前仍需另行准备。安装程序当前没有代码签名，Windows 可能显示未知发布者提示。工作目录默认位于 `%LOCALAPPDATA%\iCourseNotes`；卸载程序不会清除其中的笔记和设置。

开发者可在 Windows x64、Python 3.12 和 Inno Setup 6 环境中执行：

```powershell
.\windows_app\packaging\build.ps1 -OutputDirectory "$env:TEMP\icourse-installer" -InnoCompiler "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
```

构建会下载 Python 包，输出目录须没有 `build` 子目录。构建脚本将隔离环境的依赖打入安装包，并检查 CUDA 版 PyTorch 的导入。模型可在「识别设置 → 本机环境」下载或选择本机目录。

## 源码安装和首次运行

在 PowerShell 中进入本仓库根目录，运行：

```powershell
.\windows_app\install.ps1
.\windows_app\launch.ps1 -Doctor
.\windows_app\launch.ps1
```

安装脚本创建仓库内 `.venv-windows`，安装 PyTorch 2.11.0 CUDA 构建、客户端及 Qwen 依赖，并检查驱动能否实际使用 CUDA。默认使用 PyTorch 的 cu128 包索引。要选择与驱动及 PyTorch 2.11.0 匹配的其他官方索引，可先参照 [PyTorch 安装页面](https://pytorch.org/get-started/locally/) 确认，再将该索引地址传入：

```powershell
.\windows_app\install.ps1 -CudaIndex '<已确认的 PyTorch CUDA 索引地址>'
```

如果 Python 启动器 `py -3.12` 不可用，可用 `-Python` 指定 Python 3.12 可执行文件。安装过程需要网络；脚本只有在手动运行时才会下载。安装失败时先修复错误再重试；已有虚拟环境会复用。

在应用配置中选择本地 Qwen 模型目录，或提前将固定版本放入 Hugging Face 缓存。下面的命令显式下载固定版本到缓存，下载量较大：

```powershell
.\.venv-windows\Scripts\python.exe -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='Qwen/Qwen3-ASR-1.7B', revision='7278e1e70fe206f11671096ffdd38061171dd6e5')"
```

留空模型路径时，程序查找缓存中的上述固定版本。点击「下载本机识别模型」可主动下载。VAD 默认使用随软件提供的 `assets/models/silero_vad.onnx`，也可选择已有 ONNX 文件。首次运行会自动创建工作区，并引导关联笔记库的数据库密钥。校园课次还需配置校园账号和摘要服务，邮件和豆包补救按需配置。

首次设置和「笔记侧栏 → 设置」共用工作区、校园账号、模型服务和本机环境四页。「关联已有项目」可导入旧项目的 `.env.local`、`.env` 或项目内的私密运行配置。只填充尚未配置的字段，凭据保存在当前 Windows 用户的 DPAPI 设置里。原笔记库的密钥须与现有加密数据一致。

复旦 UIS 要求验证器时，在「校园账号 → 二次验证密钥（TOTP）」填写绑定验证器时的 Base32 密钥。应用按需生成动态口令。遇到 UIS 拒绝时先检查绑定密钥和 Windows 系统时间。[复旦 UIS 登录](https://id.fudan.edu.cn)

`-Doctor` 输出 JSON：`configured`、`gpu`、`missing`、`model_path`、`vad_path`、`doubao_enabled`；配置不完整时也可查看具体缺项。默认工作目录是 `%LOCALAPPDATA%\iCourseNotes`。高级用户可直接通过 `.\.venv-windows\Scripts\python.exe -m windows_app --workspace PATH` 指定其他目录，或附加 `--doctor` 进行诊断。

## 客户端行为

- 「笔记」复用 Mac 的离线阅读器，支持公式、目录、图片，搜索摘要和转录，恢复阅读位置及按学期、课程、课次批量导出 Markdown/PDF。设置用当前 Windows 用户的 DPAPI 保护，本机笔记缓存和识别检查点加密保存。
- 「识别」支持检查课堂回放、加入队列、在块边界暂停和继续。第一堂完成音频获取后，第二堂可开始准备，GPU 锁每次只允许一个模型加载。开跑后尝试向云端记录 48 小时的本机占用，供每日流程跳过。课堂任务使用共享 AAC、课件和摘要处理。导入本机音视频会生成本地转录笔记。
- 当前课次显示阶段、耗时、已保存识别块和已知的百分比。识别剩余时间从本轮新完成的块估算。下载、生成摘要等缺少确定总量的阶段显示实际状态。
- 识别进行时，识别页约每两秒更新 NVIDIA GPU 占用、显卡功耗、显存、温度，以及系统内存和 CPU 占用。趋势支持 5 分钟、15 分钟和 1 小时。显卡数据为整张卡的用量，包含其他应用。驱动未提供的值显示为「—」。[NVIDIA 遥测说明](https://docs.nvidia.com/deploy/nvidia-smi/)
- 「同步」支持拉取、逐堂并排核对、只检查和批量推送。覆盖前要确认显示的云端版本，推送时重新核对指纹。邮件默认关闭，明确选择后才发送，并保存本机发送记录和云端回执。「待处理」集中显示审核、识别、推送和云端每日检查问题。

## 验证范围

PR、`main` 及 Windows 预览分支的推送会在 Windows runner 上运行客户端与 UIS 测试。推送 `windows-app-v*` 版本标签，或在 GitHub Actions 手动运行「Windows client」工作流时，还会构建安装包，在临时目录安装并运行 Qt 阅读与 PDF 导出测试，再上传安装包。在具备 NVIDIA GPU 的机器上，仍需实际下载模型并跑一堂可访问的课程，验证驱动、模型和识别全流程。
