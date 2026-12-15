# 正式处理链代码结构

正式处理链的核心规则在 `src`，命令行及 Actions 的编排入口在 `scripts`。

## 公共识别引擎

Mac、Windows 与云端共用 `src/engine` 中的任务契约，平台入口只保留进程、凭据与界面差异：

| 模块 | 职责 |
| --- | --- |
| `src/engine/stages.py` | 识别阶段、可中断阶段、队列重叠阶段及产物依赖图。 |
| `src/engine/manifest.py` | 冻结任务与参数、检查点迁移、无密钥的模型提供方身份。 |
| `src/engine/progress.py` | 统一阶段与获取进度文件；桌面端按同一规则读取。 |
| `src/engine/backends.py` | 模型后端注册表；本地 MLX、Windows CUDA 与共享 ASR Worker 的 CPU 后端通过它创建。 |
| `src/engine/artifacts.py` | 转录、摘要、配图、审核、发布的内容身份与依赖失效。 |
| `src/engine/queue.py` | 并行容量、下一堂启动条件和恢复参数。 |
| `src/runtime/files.py` | 原子写入、私有目录与内容指纹。 |
| `src/runtime/campus_access.py` | 无凭据校园探测与直连/WebVPN 选择。 |

`scripts/local_history/runtime.py` 与 `src/pipeline/lecture_runner.py` 是两端与云端共用的执行链。Windows 控制器读取同一份阶段进度、复用队列启动规则与任务冻结逻辑；Mac 应用模板和桥接不再保存自己的阶段集合。模型提供方身份只记录协议、地址、模型和输出限制，不包含密钥；轮换密钥不会触发重新摘要。

## 核心与运行入口

`src` 不再导入 `scripts`。公共算法独立于 Actions 传输和命令行入口：

| 模块 | 职责 |
| --- | --- |
| `src/ai/qwen_model.py` | 已冻结的识别模型、revision 和采样率 |
| `src/ai/qwen_segmentation.py` | VAD 分块和边界文本去重 |
| `src/ai/qwen_quality.py` | 保守质量筛选、生成上限与复核定位 |
| `src/ai/qwen_audio_alignment.py` | 独立 CPU 对齐阶段，模型延迟加载 |
| `src/pipeline/qwen_plan.py` | 不可变原块计划、指纹和严格结果校验 |
| `src/pipeline/runner_budget.py` | 全局与单堂名额、工作量估算 |

原 `scripts/qwen_sharding.py`、`qwen_segmentation.py`、`qwen_quality.py`、`qwen_audio_alignment.py` 是兼容导入路径，指向同一个核心实现，避免旧调用者和检查工具失效。新核心代码直接导入 `src` 路径。

## 正式阶段

`python -m scripts.production_qwen <mode>` 命令保持不变。入口只转交给 `scripts.production.runtime`；原导入路径也保持可用。

| 文件 | 职责 |
| --- | --- |
| `runtime.py` | CLI、错误脱敏、加密/产物传输公共服务及旧 API 适配 |
| `planning.py` | 正式枚举与冻结、受限验证选择 |
| `preparation.py` | 输入恢复、课件和完整音频准备、失败检查点 |
| `recognition.py` | 识别入口、跨 Worker 原结果读取与恢复 |
| `finalization.py` | 缺口兜底、复核及正常 LectureRunner 汇总 |
| `publishing.py` | 单堂增量发布、批次收尾和邮件回执 |
| `recovery.py` | 历史耗时估算、汇总尝试与额度检查点门禁 |

每个阶段接收明确的 `runtime` 服务参数；不同阶段通过这些服务调用，不把函数复制进共享全局空间。传输仍在运行适配层，核心模块不依赖 CLI。30 个阶段函数从原文件提取，除上下文绑定外保留原始语句、调用顺序和注释。

## 显式检查点

`src/data/checkpoint_database.py` 的 `CheckpointDatabase` 对指定状态变更采用显式覆盖：先执行 SQLite 提交，再触发该实例的回调。检查点错误会传回调用方；不回滚已提交的 SQLite 状态，也不影响其他实例。

转录、摘要、处理状态和错误更新会触发课堂检查点；邮件与失败通知的批量成功标记触发回执检查点。普通 metadata 写入不触发回调，避免递归。

邮件发送使用显式 `database_factory` 注入，原默认路径继续使用普通 Database。运行期间不修改 Database 类方法，也不通过 `__getattribute__` 拦截方法。SMTP 已接收但回执未保存时仍可能重复投递，恢复时须核对原投递结果。

## Actions 共享配置

- `qwen-cpu-model`：集中固定 CPU torch、qwen-asr 及可选识别依赖的安装。
- `qwen-asr-runtime`：动态与固定 Worker 共用基础依赖、CPU 安装和原缓存。已完成输入的 `SHARD_ID=-1` 继续跳过模型安装。
- `qwen-pilot-runtime`：准备和汇总的完整环境，按需调用 CPU 安装。
- 子任务先验证预约身份，再安装推理依赖并提供凭据。汇总阶段显示名称仍是 `Finalize through LectureRunner with saved quota`，恢复门禁依赖这个名称。


操作细节见[正式处理链](parallel-course-pilot.md)和[Runner 调度与共享 ASR 队列](global-runner-pool.md)。
