# 个人部署说明（保留的 GitHub Actions 配置）

本文介绍个人仓库的 GitHub Actions 配置。运行前请确认平台允许的用途和运行方式，
并阅读[上游来源与传播说明](docs/upstream-permission.md)。仓库及 `data` 分支中的
加密文件公开可访问。请将凭证存入对应运行环境的私密配置。

## 部署前边界

- 仅处理本人有权访问的课程资料。
- GitHub Pages 前端仅在当前标签页的 `sessionStorage` 中保存 PAT 和
  `DB_ENCRYPTION_KEY`，关闭标签页后失效；不要在公共电脑上使用。
- 前端 PAT 只授予当前仓库的 Actions/Secrets 读写和 Contents 只读权限。
- 查看本公开仓库的笔记只需输入原数据库密钥，不需要 PAT。也可选择只包含一行密钥的 `.key` 或 `.txt` 文件；文件在本机读取，不上传，不要选择包含其他凭证的 `.env` 文件。
- 密钥输入支持密码管理器填充；是否保存及生物识别确认由浏览器/系统管理，网页不把密钥持久写入 localStorage。此功能不等于网页直接使用 Touch ID 解密。
- 保存订阅、删除数据、导出邮件或启动任务仍需在设置中填写 PAT。私有仓库或匿名 API 读取限流时，可在可选授权中填写令牌；仅输入数据库密钥不会获得 GitHub 管理权限。
- 不公开或转发录播、转录、PPT OCR 与课程摘要。
- 上游更新不会自动进入本独立仓库；合并前应人工审查网络请求和 workflow 变更。

## 需要配置的 Secrets

进入自己的仓库：`Settings -> Secrets and variables -> Actions`，添加：

| Secret | 内容 |
|---|---|
| `STUID` | 复旦学号 |
| `UISPSW` | UIS 密码 |
| `COURSE_IDS` | 每日订阅课程 ID，多个用英文逗号分隔 |
| `COURSE_SESSION_RULES` | 可选；每行一门课程的课次白名单，例如 `12345=周一第1-2节\|周三第6-8节` |
| `COURSE_SESSION_EXCLUSIONS` | 可选；固定排除时段，例如 `12345=周一第6-10节`；优先于白名单、日期例外和定向重跑 |
| `COURSE_SESSION_OVERRIDE_DATES` | 可选；调课/补课日期例外，逗号分隔，例如 `2026-09-20,2026-10-01` |
| `DEEPSEEK_API_KEY` | DeepSeek API Key；首次只配置这一个模型服务即可 |
| `DOUBAO_ASR_API_KEY` | 可选；豆包语音新版控制台的 API Key。仅复核 Qwen 疑难短片段，整课共享 900 秒／40 段；按服务规则消耗额度或计费。 |
| `TAVILY_API_KEY` | 可选。仅当笔记标出可公开核查的术语缺口时使用；每节课最多 2 次基础搜索，不上传整段课堂材料。未配置时不联网检索。 |
| `SMTP_EMAIL` | QQ 发件邮箱 |
| `SMTP_PASSWORD` | QQ 邮箱 SMTP 授权码，不是邮箱登录密码 |
| `RECEIVER_EMAILS` | 接收摘要的邮箱；多个地址用英文逗号、分号或换行分隔 |
| `RECEIVER_EMAIL` | 兼容旧部署；未设置 `RECEIVER_EMAILS` 时使用的单个邮箱 |
| `DB_ENCRYPTION_KEY` | 独立随机数据库密钥，不能与 UIS 密码相同 |

在本地终端生成数据库密钥：

```bash
openssl rand -hex 32
```

只把输出粘贴到 `DB_ENCRYPTION_KEY` Secret。不要把输出发给别人，也不要写入
`.env` 后提交。丢失该密钥将无法解密已有数据库；更换它之前应先做好迁移。

启用云端识别还需在[豆包语音控制台](https://console.volcengine.com/speech/new/)
开通“录音文件识别模型 2.0 标准版”（资源 ID `volc.seedasr.auc`），创建新版
API Key，并将它仅填入 `DOUBAO_ASR_API_KEY` Secret。体验中心的试用额度不等于
API 已开通或 API 账单一定免费；首次运行后请在控制台核对用量与费用。

`COURSE_SESSION_RULES` 支持每行一个课程。没有出现在该 Secret 中的课程会处理全部
可播放课次；出现的课程只处理列出的星期和节次。多条规则使用 `|` 分隔，也可填写
`课程ID=全部`。格式错误时任务会在登录和调用模型前停止，且公开日志不会打印规则
内容。

若临时调课落在白名单之外，可把实际上课日期加入
`COURSE_SESSION_OVERRIDE_DATES`。该日期会对所有已配置课程放行；课程处理成功后保留
这个日期也不会重复生成摘要。日期例外不绕过 `COURSE_SESSION_EXCLUSIONS`。

每日任务统一使用 Qwen3-ASR-1.7B 在 Runner 本地识别。Silero VAD 跳过长时间无讲话区间，
保留原时间戳后切为约两分钟块，默认共享队列识别；自动术语默认关闭。
豆包仅接收选中的疑难短音频，整课共享 900 秒／40 段，不上传整个录播或登录签名 URL。
未配置豆包或复核失败时保留本地转写；官方字幕仅作辅助。
正式分片链在识别前校验媒体获取、解码错误及实际时长，不能把显著截断的输入当作整课成功。
每门课程单独发送邮件，正文为 HTML，附件默认 PDF，PDF 生成失败时回退 `.md`。
流程及恢复细节见 [正式处理链](docs/parallel-course-pilot.md)。

[iCourse Check](.github/workflows/check.yml) 启用后每天北京时间 18:00（UTC+8）运行。
需要额外检查时，可在 Actions 中手动启动。
已处理课次会由数据库自动跳过；GitHub cron 可能因队列繁忙而延迟，不能作为精确到
分钟的定时器。

同一课次连续失败三次后会暂停自动重试，并向 `RECEIVER_EMAILS` 发送一次私人失败
摘要；摘要只包含课程、课次、失败阶段和次数，不包含异常原文、签名 URL 或凭证。
提醒发送失败时不会标记为已通知，下次任务会继续尝试发送。需要重新处理时，打开
`Actions -> Single Run -> Run workflow`，勾选
`Retry all paused failed lectures`。这是布尔开关，不需要在公开的 workflow 参数里
填写课程或课次 ID。

## 首次试跑

1. 在 `COURSE_IDS` 中暂时只填一门课程，并至少配置一个摘要模型。
2. 打开 `Actions -> iCourse Parallel Pilot -> Run workflow`，选择 `main`。
3. 填写已订阅课程的 `validation_course_id`，保持 `validation_lecture_rank=1`，
   验证最新实际可播放课次。课程 ID 是公开输入，登录信息只填 Secrets。
4. 保持 `publish_results=false`、`send_email=false`；检查选定日期、所有块完成、
   非空转录和摘要、复核额度及模型平台用量。此运行不写正式库、不发邮件。
5. 确认后运行 `iCourse Check` 或等待定时任务，再核对正式邮件与账单；
   无异常后加入其他课程。

未填写单课验证参数时，默认会处理订阅课程中符合筛选条件、尚未处理的已有录播，
不是只处理最新一堂。假期或调休没有实际录播的课次正常跳过；失败课次按上述规则
最多自动尝试三次。GitHub 的 cron 不保证准点执行。

`main` 的本地 ASR 不需要额外语音 API；豆包仅复核疑难片段，整课最多 10 分钟、
20 段，不要求用满。正式链的准备音频与识别检查点加密保留 7 天用于恢复，不能把
Runner 退出理解为所有音频已立即删除。
课程标题、转录/OCR 文本和摘要提示会发送给你配置的模型服务商；生成的摘要会发送
给邮箱服务商。请按课程资料的使用规则和对应服务商的隐私条款决定是否使用。

## 可选：导出或删除数据

在前端课程页可按课次导出或删除。导出、删除和单次运行各自携带一个随机请求 ID 和
使用 `DB_ENCRYPTION_KEY` 加密的课次选择。Actions 验证仓库、工作流、请求 ID 和执行选项，
并要求请求在 24 小时内生成。执行前，工作流用 `GITHUB_TOKEN` 原子创建一条 Git ref 作为认领
记录。重复派发或重跑已认领的请求会被拒绝。若认领后中断，先检查原运行的结果，再决定是否
从前端提交新请求。记录只含随机 ID 和用于清理的日期分组，过期记录随新请求清理。

部署新版 Pages 前先更新工作流。切换请求格式或轮换数据库密钥后，旧版前端生成的请求需用
新版页面重新提交。

删除会清除摘要、转录和 PPT OCR，并保留一个不含课程内容的永久忽略标记，因此后续
每日任务不会重新生成或补发该课次。

如在 `src/runtime/config.py` 添加模型供应商，需在相应工作流的识别或摘要步骤显式映射
该供应商使用的 API Key 和可选地址。

## 更新 Python 依赖

安装入口继续使用根目录的 `requirements-*.txt`。公共依赖在
`requirements/common.in`，平台或用途声明在相应的 `.in` 文件。共享约束包含
Linux、Windows 和 Apple Silicon 的直接及传递版本，新建环境使用 Python 3.12。Windows CUDA 与云端 CPU
仍从各自的 PyTorch 索引取对应的构建。

修改依赖声明后，从仓库根目录重新解析并提交约束文件：

```bash
uv pip compile --universal --python-version 3.12 --no-annotate \
  requirements/runtime.in requirements/tauri-runtime.in requirements/qwen.in \
  requirements/qwen-model.in requirements/local-mlx.in requirements/ci.in \
  -o requirements/constraints.txt
```

## 更新前端和读取加密数据

使用 Node 24，在仓库根目录运行 `npm ci --ignore-scripts`。修改前端资源后运行
`npm run build:frontend`，将生成的 `frontend/css/tailwind.css` 和
`frontend/sw-assets.js` 一同提交。清单只收录静态应用文件。升级 SQL.js 时同时替换
`frontend/js/vendor/` 下的 JS 与 WASM，并核对 HTML 和 `frontend/js/db.js` 中的 SRI。

使用 HTTPS 部署整个 `frontend/` 目录，保留相对路径。开发时可在仓库根目录执行
`python3 -m http.server 8080 --bind 127.0.0.1 --directory frontend`，访问
`http://localhost:8080/` 并在解锁页选择仓库。不要用文件管理器直接打开 HTML。
GitHub Pages 仍由 Deploy Frontend 工作流手动发布。新版本下载完成后，关闭同一站点的所有窗口再打开即可切换，避免编辑批注时自动刷新。

在线解锁始终读取并验证云端索引。离线模式仅使用上次完整的 v5 副本，不对 GitHub 发起写入。
本机清单与批注副本按仓库、分支和数据类型认证，使用前重新验证每个分片的密文摘要和认证标签。
站点数据可能被浏览器清除，离线副本不代替备份。撤销令牌或轮换密钥不会从设备上远程删除旧副本。

新写入的分片使用随机盐和 nonce 的 AES-256-GCM。发布端以所读取的数据提交为基线，
在验证旧密文后复用相同的分片；分片索引认证每个分片的密文摘要。浏览器在同一页面会话内
复用跨发布保持不变的分片。首次从 CBC 切换或轮换密钥时使用新密文。

切换前让旧工作流结束，避免重跑指向旧提交的发布任务。更新网页、Windows 客户端以及
macOS 应用和配套 Python 后端，再运行首次 GCM 发布。发布后检查 `data/icourse-index.enc`
的版本标识为 `ICSGCM01`，并从各实际读取端同步验证。新版读取端继续支持历史 CBC 备份，
历史密文的完整性取决于存档来源。

## 停用

先在仓库 `Actions` 中禁用 workflows，再撤销模型 API Key 和 SMTP 授权码。若
出现 UIS 异地登录或异常认证重试，应立即停用 workflow 并更改 UIS 密码。
