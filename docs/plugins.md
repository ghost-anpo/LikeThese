# 模型插件

每个插件有一份 `plugin.toml` 和一个工人。内置清单在仓库的 `plugins/<id>/`。把自己安装的插件放在本机数据目录的 `plugins/<id>/`，同 ID 的本机清单会覆盖内置清单。

| 环境 | 数据目录 |
| --- | --- |
| Linux 和 WSL | `~/.local/share/image-library` |
| macOS | `~/Library/Application Support/image-library` |
| Windows 原生核心 | `%LOCALAPPDATA%\image-library` |

先启动一次图库，准备好基础环境。用「设置 → 分析插件」选择当前插件。在项目目录的 PowerShell 里也可以运行 `.\start.cmd plugin list` 或 `.\start.cmd plugin use rating wd-tagger`。macOS 和 Linux 将 `.\start.cmd` 换成 `bash start.command`。选择会保存到数据目录里的 `plugins.json`。首次使用时默认选装好的推荐插件，安全分级默认用装好的 Blue-Eye 和 WD Tagger。切换分级模型后，旧结果仍留在库里。

## 清单

可以从 [WD Tagger 清单](../plugins/wd-tagger/plugin.toml)复制一份，再按工人实际用的环境和结果修改。

| 字段 | 用途 |
| --- | --- |
| `id`、`name`、`version`、`description` | 插件 ID、显示名、清单版本、一句说明 |
| `capability`、`recommended` | 下表的能力 ID、是否在发布推荐集 |
| `model.repo`、`model.revision` | 权重仓库和工人使用的修订号，没有就留空 |
| `model.license`、`model.license_url`、`model.gated` | 许可、许可链接、下载前是否需要在模型页同意许可 |
| `model.download_mb`、`model.vram_mb` | 下载量、显存用量，未知填 0 |
| `runtime.venv`、`runtime.gpu` | 数据目录下 `venvs/` 内的环境名（空表示系统 Python）、是否使用显卡 |
| `install.python` | 最低 Python 版本，写成 `>=3.11` |
| `install.requirements.linux`、`install.requirements.macos` | 各平台用 pip 安装的直接依赖 |
| `[[install.models]]` | 每组填写 Hugging Face 的 `repo`、`revision` 和 `files`。`files` 为空时下载整个仓库。 |
| `install.models.local_dir` | 模型文件的目标目录，相对于数据目录 |
| `install.models.url` | 上游只发布单个文件时，填写官方文件地址及一个 `files` 文件名 |
| `install.access_repo` | 需要单独同意许可的 Hugging Face 仓库，省略时检查 `model.repo` |
| `tasks.ids` | 工人的任务 ID，第一项用来查安装状态 |
| `results.analysis_kind`、`results.model_id` | 工人交回的结果类型和模型 ID |
| `rating.field`、`rating.mild`、`rating.private` | 分级插件的结果字段、轻微标签、私密标签。先读 `rating` 列，空时读 `result_json` 里对应字段 |
| `rating.score_field`、`rating.score_mild`、`rating.score_private` | 按分数分级时填写，达到两个门槛分别算轻微和私密 |

| 能力 ID | 设置里的名称 |
| --- | --- |
| `rating` | 安全分级 |
| `image_embedding` | 按内容找图 |
| `ocr` | 文字识别 |
| `text_embedding` | 按文字意思找图 |
| `faces` | 人脸 |
| `aesthetic` | 美感 |
| `color` | 按颜色找图 |

## 安装和运行

先启动一次图库，在源码目录打开终端。将 `<id>` 换成清单中的插件 ID，例如 `clipstral`。先预览安装命令，确认后去掉 `--dry-run` 再运行。

| 系统 | 预览安装命令 |
| --- | --- |
| Windows（需要 WSL Ubuntu） | `.\start.cmd plugin install <id> --dry-run` |
| macOS、Linux | `bash start.command plugin install <id> --dry-run` |

Windows 上要使用已安装的识别插件，请先运行 `.\start.cmd stop`，再运行 `.\start.cmd --wsl-workers`。Linux 和 macOS 可以加 `--data-root` 指定数据目录，启动时用同一目录。需要许可时先在模型页同意。安装器会准备登录工具，如提示登录，请在对应终端（Windows 用 WSL Ubuntu）执行提示中的完整命令，再重新安装。安装完成后等约 20 秒再刷新「图库状况」，在「设置 → 分析插件」确认选择。运行工人时设 `HF_HUB_OFFLINE=1`。

工人用 [worker_handoff.py](../wsl/worker_handoff.py) 的批文件协议。清单登记插件及结果，任务页启动已有登记的任务。自备工人可以由该文件里的命令行入口交接。

1. **领图**。核心提供只读目录库快照和工作目录。工人按图库和处理范围领取图片路径与 SHA-256，读取图片或现有缓存。
2. **交结果**。在工作目录用 `ResultBatches` 写 SQLite 批文件。写完一批就提交并发布为 `batch-*.done`，由核心合并。结果用清单里的类型和模型 ID，工人只写自己的批文件。
3. **停止**。收到停止请求后结束取图和处理，丢掉未发布的批次。已经发布的批次仍会合并，下次按已保存的结果续跑。
