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

直连和 WebVPN 共用[媒体恢复与认证规则](signed-media-transport.md)。

平台课件图与作业图写入现有 `frames_only` 检查点，跨任务后可继续使用。合并缓存按图像指纹、作业线索及时间去重，优先保留作业证据。已有选图请求和完成结果继续使用原来的恢复规则。

音频和计划通过完整性检查后，正式分片汇总允许保留严格小于 15 秒的未识别区间。区间按原时间轴合并，摘要标注缺口。达到 15 秒时停止汇总。[覆盖判定](../src/pipeline/recognition_coverage.py)

## 中间产物复用与依赖失效

摘要、配图、审核与发布在候选库的 `summary_review:<课次>`、`summary_figures:<课次>` 与 `qwen_pipeline:<课次>` 中记录各自的输入身份（`artifact_identities`）：摘要身份由转录指纹与摘要模型/提示词配置组成，配图身份由摘要身份与视觉选图配置组成，审核身份由摘要身份、配图身份与审核配置组成，发布身份由审核身份与发布范围组成。再次处理同一课次时：

- 仅审核配置变化：只重置并重跑审核，保留已生成摘要与配图；失败的审核或未完成请求不会因换模型而自动重放。
- 仅视觉/配图配置变化：保留转录与摘要草稿，重新选图并重跑受影响的审核；失败或已保留的选图请求不会自动重放。
- 摘要配置变化：从已有转录重新生成摘要、配图和审核，不重新下载或执行 ASR。图状态绑定旧摘要时按新摘要重新选择并保留已获取帧，未解决的保留调用仍拒绝重放。
- 仅 ASR 输入变化：生成新的转录身份，摘要及其下游随之失效。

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
