# 本地与云端共用识别流程

本地应用和 GitHub Actions 共用内容处理规则。MLX 与 CPU 适配器分别负责模型执行，任务调度和存储由各自运行环境管理。

## 共用调用链

1. 使用 `create_media_client` 创建带受限恢复能力的媒体客户端。
2. 使用 `configure_audio_downloader` 配置 AAC、反相声道检查和会话恢复。
3. 使用现有 VAD 生成约两分钟的检查点块，并冻结音频指纹、边界和术语快照。
4. CPU、MLX 串行和 MLX 双路入口通过 `recognize_with_context` 执行相同的质量规则。内部推理片段由 `split_inference_audio` 统一产生，长度至多30秒，切点靠近低能量位置。
5. 子块拼接前检查提示词回显，记录采样边界与指纹。检测到回显后，在剩余时间内执行一次完整原块的无提示补救。仍然异常时进入已有的有界整块重试、短片段重试和缺口记录。
6. Mac、网页单次运行和云端每日任务都交给 `finalize_recognition` 处理识别覆盖率、豆包补救和未确认请求，再由 `LectureRunner` 整理作业证据、生成摘要、配图和理论审核。云端仍负责验证 FLAC 指纹和保存加密检查点。

## 一处维护的规则

| 内容 | 实现位置 |
|---|---|
| 回显片段识别 | `src/ai/qwen_quality.py` |
| 术语整理、输出预算、无提示补救和子块检查 | `src/ai/recognition_policy.py` |
| VAD 外层块与内部推理切分 | `src/ai/qwen_segmentation.py` |
| 有界重试、检查点块输出 | `src/ai/qwen_transcriber.py` |
| MLX 模型与双路解码适配 | `scripts/local_history/backends.py` |
| 历史术语证据及日期隔离 | `src/ai/automatic_glossary.py` |
| 媒体恢复配置 | `src/api/media_client.py` |
| 音频获取配置与完整性验证 | `src/runtime/audio_preparation.py` |
| PCM 切块、按行持久化和续跑 | `src/pipeline/pcm_recognition.py` |
| 汇总材料和补救判定 | `src/pipeline/prepared_lecture.py` |
| 课次处理结果 | `src/pipeline/lecture_result.py` |
| 课件与作业图恢复 | `src/pipeline/summary_figures.py` |
| 阶段、进度、冻结任务与后端注册 | `src/engine/` |

普通识别与无提示补救使用相同的每推理片段2048 token上限。CPU 保留实际生成 token 审计，MLX 保留运行库的截断检查。补救共享本块剩余时间，并受原有累计时限和调用次数限制。

日常云端、手动云端和历史预览新任务默认启用自动术语，与本地应用一致。显式关闭选项仍有效。术语快照优先放入有证据的历史确认术语，再用基础术语填充，最多30项，排除当前课次、未来课次和已删除课次。候选术语的来源核验由 `AutomaticGlossary` 统一负责。

直连和 WebVPN 共用[媒体获取、认证与续传](#媒体获取认证与续传)规则。

平台课件图与作业图写入现有 `frames_only` 检查点，跨任务后可继续使用。合并缓存按图像指纹、作业线索及时间去重，优先保留作业证据。已有选图请求和完成结果继续使用原来的恢复规则。

音频和计划通过完整性检查后，正式分片汇总允许保留严格小于 15 秒的未识别区间。区间按原时间轴合并，摘要标注缺口。达到 15 秒时停止汇总。[覆盖判定](../src/pipeline/recognition_coverage.py)

## 中间产物复用与依赖失效

摘要、配图、审核与发布在候选库的 `summary_review:<课次>`、`summary_figures:<课次>` 与 `qwen_pipeline:<课次>` 中记录各自的输入身份（`artifact_identities`）：摘要身份由转录指纹与摘要模型/提示词配置组成，配图身份由摘要身份与视觉选图配置组成，审核身份由摘要身份、配图身份与审核配置组成，发布身份由审核身份与发布范围组成。再次处理同一课次时：

- 仅审核配置变化：只重置并重跑审核，保留已生成摘要与配图；失败的审核或未完成请求不会因换模型而自动重放。
- 仅视觉/配图配置变化：保留转录与摘要草稿，重新选图并重跑受影响的审核；失败或已保留的选图请求不会自动重放。
- 摘要配置变化：从已有转录重新生成摘要、配图和审核，不重新下载或执行 ASR。图状态绑定旧摘要时按新摘要重新选择并保留已获取帧，未解决的保留调用仍拒绝重放。
- 仅 ASR 输入变化：生成新的转录身份，摘要及其下游随之失效。

macOS 项目工作区和 Windows 的待审核本机课程可在「笔记 → 重新处理」选择起始阶段。需要保留原识别检查点和候选库，成功后仍需人工审核。仅理论核验也可能修订正文。

「同步 → 批量审核」默认不勾选。确认时逐份检查本机版本和审核状态，跳过已变化的课次。审核不会触发推送或邮件，发布仍需单独确认。

用 `python -m scripts.local_history_refresh --run-dir <目录> reprocess --lecture-id <课次> --stage summary|figures|review` 或 `scripts.local_history.reprocess.reprocess` 指定起始阶段。`review` 沿用原摘要和配图，`figures` 沿用原摘要草稿并重新审核。即使当前模型设置变化，也不会重跑或改写上游模型身份。

重处理前在加密检查点预留请求。上次结果未确认时禁止自动重放，需先核对服务端记录。确认需要再次调用时，给同一课次和阶段的命令附加 `--confirm-retry <重试编号>`。编号仅对该次未决请求有效，重新调用可能产生费用。候选库在私有临时目录中处理，纯加密工作区仅写回密文。候选库、笔记、审批和进度一起提交，写入异常时回滚。进程强制退出后，下次获取任务写锁时先清除残留的临时 SQLite 副本并恢复未提交的文件。

## 入口与兼容

- 本地 CLI 使用 `scripts.local_history_refresh`，本地应用通过活动源码目录调用它。
- 云端日常入口为 `check.yml`，进入 `parallel_pilot.yml` 和 production 各阶段。
- 网页单次运行由 `single_run.yml` 进入 `main.py`。单个 CPU Runner 冻结识别块计划，复用 Mac 的识别覆盖率和补救判定，再交给 `LectureRunner`。课程选择、精确日期重跑确认和投递由原工作流处理。
- 单次运行将计划、已识别块和补救记录写入该课次的 SQLite 检查点。拿到相同音频时可验证并继续未完成块，完成识别后可直接复用已校验的材料。跨 Actions 运行的恢复以该检查点已随数据库成功保存为前提。遇到已保留但结果未知的补救调用时，等待人工核对。
- 旧冻结任务继续引用其原源码与原计划。新版本启用时创建独立源码目录。
- 旧结果行和检查点格式仍可读取。新增的子块记录是附加审计字段。
- 缺少显式审核范围的历史材料继续按原账本判定，已记录的模型请求沿用原恢复记录。
- 发布和邮件仍由入口的交付配置控制。

## Windows 客户端接入

Windows 客户端调用 Mac 使用的本机课堂流程，通过 PyTorch CUDA 后端执行模型，使用相同的音频校验、断点、缺口补救和笔记生成规则。恢复已保存块前会核对模型和音频指纹。Windows CI 配置使用离屏 Qt 和模拟识别后端，真实 NVIDIA 硬件和课程准确率仍需实测。[Windows 安装与运行](../windows_app/README.md)

## 验证

完整回归通过 `scripts/ci_local.sh` 执行。`test_recognition_policy` 覆盖三个识别入口的一致决策、完整输入补救、子块边界与超时处理。其余测试覆盖实际 CPU 生成审计、MLX 双路补救、日期隔离术语、媒体恢复和跨任务图片恢复。

真实整堂识别的文字质量还需结合课程音频、板书与人工审阅判断。自动化测试验证控制流和数据一致性。


## 核心引擎与流水线模块

公共引擎契约位于 `src/engine/`（`src/` 不依赖 `scripts/`），平台入口仅保留进程、凭据与界面差异：

| 模块 | 职责 |
|---|---|
| `src/engine/stages.py` | 识别阶段、可中断阶段、队列重叠阶段及产物依赖图 |
| `src/engine/manifest.py` | 冻结任务与参数、检查点迁移、无密钥模型提供方身份（轮换密钥不触发重摘） |
| `src/engine/progress.py` | 统一阶段与获取进度文件 |
| `src/engine/backends.py` | 模型后端注册表（Apple Silicon MLX、Windows CUDA、云端共享 CPU Worker） |
| `src/engine/artifacts.py` | 转录、摘要、配图、审核与发布的内容身份及阶段依赖失效判定 |
| `src/engine/queue.py` | 并行容量、下一堂启动条件与恢复参数 |
| `src/runtime/files.py` / `campus_access.py` | 原子写入、私有目录、指纹及无凭据直连 / WebVPN 路由探测 |
| `src/ai/qwen_*.py` & `src/pipeline/` | Qwen 模型配置、VAD 分块与边界去重、保守质量筛选、`CheckpointDatabase` 与预算调度 |

## 媒体获取、认证与续传

- **音频获取（`AUDIO_ACQUISITION=aac_auto` 默认）**：优先按字节范围流式拉取 AAC 音轨并直接管道送入 FFmpeg 解码为 16 kHz 单声道 PCM（单批最多 64 个范围、256 KiB AAC 载荷、4,096 个音频包；PCM 终点与音轨索引容差不超过 1 ms），无需落盘完整音视频，抽取课件和板书仍使用原视频时间戳（见 `src/runtime/aac_audio.py`、`aac_ranges.py`）。遇到多音轨、fragmented MP4 等 `FALLBACK_CODES` 时自动回退到本机签名 MP4 范围中转。
- **签名 MP4 范围中转（`AUDIO_ACQUISITION=mp4`）**：仅监听本机，从媒体头开始按最多 8 MiB 封闭字节范围读取并校验强 ETag / Last-Modified（单堂进程内缓存最多 16 MiB、128 条范围），按顺序交给 FFmpeg 保留时间轴间隙（见 `src/runtime/media_protocol.py`、`media_transport.py`）。
- **登录与媒体恢复**：初次登录先匿名探测门户及受信任 SSO 路径，每轮最多 3 次 Session 尝试，仅在提交凭据前的暂时故障阶段等待 30s / 60s 重试；媒体读取超时 60s，每次恢复上限 180s，单次下载连续无进展最多恢复 3 次、累计上限 8 次（见 `src/api/auth_recovery.py`、`media_client.py`）。

## 课程术语库与作业复核

- **自动术语库（`AutomaticGlossary`）**：本地及云端新任务默认开启（`automatic_terms=false` 关闭）。分三层：**基础库**（云端解密 `prompts/course_glossary.enc`，本地读取 `.local-history-refresh/course_glossary.json` 或 `COURSE_GLOSSARY_PATH`，可用 `python -m scripts.encrypt_course_glossary` 更新密文）、**候选库**（摘要同次请求最多返回 15 个非补充/非疑点段落术语，Python 校验引用哈希）、**确认库**（须同时获可见 PPT/OCR 与豆包支持，或至少两堂不同日期课次的外部引证支持；仅 Qwen 重复不晋升）。准备阶段调用 `freeze(course_title, sub_id)` 仅冻结本课更早日期的已确认记录（最多 30 个），同堂运行期间不改变提示词表。
- **作业与课务复核**：检测到作业/课务线索时结合 Qwen ForcedAligner、豆包疑难短片复核（整课共享 900 秒 / 40 段，`volc.seedasr.auc`）以及 `deepseek-flash` 多帧视觉 / OCR 回退确认题号与依据，区分明确依据与待核引用，避免误删有效作业提示。

## 笔记生成、配图与理论审核

- **配图（`SUMMARY_FIGURES=false` 关闭）**：有时间轴时摘要阶段同次提出最多 4 个配图时段（或按图示线索/均匀采样），优先复用已有课件或作业截图，再为视觉模型提供最多 12 张候选图筛选章节配图与简短图注。正文通过 `#icourse-figure-<JPEG SHA256>` 引用，加密存储于 `summary_figures:<sub_id>`（单图上限 768 KiB，见 `src/pipeline/summary_figures.py`）。
- **理论审核与修订**：配图完成后核对概念、公式、适用条件与推导；发现明确问题时基于原稿、问题清单和课堂材料执行一次修订并保留配图与识别缺口标注，生成绑定摘要指纹的 `summary_review:<sub_id>` 记录（状态 `passed` / `revised` / `unavailable`，见 `src/pipeline/summary_review.py`）。
