# Qwen 隔离基准与分片试验

日常订阅使用[正式处理链](parallel-course-pilot.md)。以下手动工作流供对照：结果以加密产物保存，使用独立试验输入，无正式数据库写入和邮件投递。

## 单 Runner 基准

在 Actions 选择 [Qwen ASR CPU Benchmark](../.github/workflows/qwen_asr_benchmark.yml)。

- 用 `runtime_sample=true`、`public_sample=true` 测官方公开音频。此模式不登录校园。
- 用 `runtime_sample=true`、`full_lecture=true` 测已授权的整堂录播，时长上限为三小时。单课程使用 `QWEN_ASR_TEST_REQUEST`，双课程使用 `QWEN_ASR_TEST_REQUESTS`。两课程模式需设置 `latest_lecture=true`，`course_slots=pair` 并发执行，或用 `0`、`1` 单独重试。
- `quality_sample` 和 `generate_summary` 分别控制隔离复核和摘要。参数及默认值以工作流为准。正式识别规则见[共用识别流程](recognition-pipeline.md)。

## 跨 Runner 分片

在 Actions 选择 [Qwen Single-Lecture Sharded Pilot](../.github/workflows/qwen_sharded_pilot.yml)。`baselines` 接收 JSON 列表，每项包含基准的 `run_id` 和 `artifact`。使用基准实际生成的 `qwen-asr-encrypted-result` 或带课程槽位后缀的名称。

- 默认 `prepare_mode=baseline` 从完成的基准冻结课次、VAD 块与术语。仍在运行的双槽位私密基准可用 `private_latest` 先准备，但汇总时仍须核对最终基准。
- 默认 `shard_mode=2`，`auto` 在 VAD 音频超过 60 分钟时尝试三路。最多五门课，试验与订阅工作流共用批次并发组。每课在自己的 ASR 完成后独立汇总。
- 用 `reuse_sharded_run_id` 复用已完成试验的 ASR 再对照复核额度。基准列表和顺序须一致。`review_profile` 支持 `production` 与 `pilot15`。允许部分比较时须显式选中 `allow_partial_comparison`。

比较时核对课次、时长、模型、术语和 VAD 时间轴。分别统计实际识别、作业墙钟与 Runner 使用时间。文字相似度和调度耗时提供不同信息，课堂识别质量仍需听审。
