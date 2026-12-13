.DEFAULT_GOAL := help

REVIEW_PORT ?= 8910
BACKUP ?=
TARGET ?=

ifeq ($(OS),Windows_NT)
IMAGE_LIBRARY := pwsh -NoProfile -ExecutionPolicy Bypass -File ./image-library.ps1
CORE_CLI := "$(LOCALAPPDATA)/image-library/venv/Scripts/python.exe" wsl/cli.py
REVIEW_WORKERS := --wsl-workers
else
IMAGE_LIBRARY := pwsh.exe -NoProfile -ExecutionPolicy Bypass -File "$$(wslpath -w ./image-library.ps1)"
CORE_CLI := python3 wsl/cli.py
ifneq ($(WSL_DISTRO_NAME),)
CORE_CLI += --windows
REVIEW_WORKERS := --wsl-workers
endif
endif

.PHONY: help help-full _help-detail doctor console review review-stop backup backup-verify albums libraries script-help

#?HEADER image-library 常用命令
#?HEADER
#?FOOTER
#?FOOTER 常用参数：
#?FOOTER   REVIEW_PORT=8910    本地人工复核端口
#?FOOTER
#?FOOTER
#?FOOTER   BACKUP=              备份 ZIP 路径（backup-verify 使用）
#?FOOTER
#?FOOTER 示例：
#?FOOTER   make review
#?FOOTER
#?FOOTER 详细帮助：make help TARGET=review
#?FOOTER 完整映射：make help-full

help: ## 显示常用命令和可覆盖参数
ifeq ($(OS),Windows_NT)
	@pwsh -NoProfile -EncodedCommand WwBDAG8AbgBzAG8AbABlAF0AOgA6AE8AdQB0AHAAdQB0AEUAbgBjAG8AZABpAG4AZwA9AFsAVABlAHgAdAAuAFUAVABGADgARQBuAGMAbwBkAGkAbgBnAF0AOgA6AG4AZQB3ACgAJABmAGEAbABzAGUAKQAKACQAbABpAG4AZQBzAD0ARwBlAHQALQBDAG8AbgB0AGUAbgB0ACAALQBFAG4AYwBvAGQAaQBuAGcAIABVAFQARgA4ACAATQBhAGsAZQBmAGkAbABlAAoAJABsAGkAbgBlAHMAIAB8ACAAVwBoAGUAcgBlAC0ATwBiAGoAZQBjAHQAIAB7ACAAJABfACAALQBtAGEAdABjAGgAIAAnAF4AIwBcAD8ASABFAEEARABFAFIAIAA/ACgALgAqACkAJwAgAH0AIAB8ACAARgBvAHIARQBhAGMAaAAtAE8AYgBqAGUAYwB0ACAAewAgACQATQBhAHQAYwBoAGUAcwBbADEAXQAgAH0ACgAkAGwAaQBuAGUAcwAgAHwAIABXAGgAZQByAGUALQBPAGIAagBlAGMAdAAgAHsAIAAkAF8AIAAtAG0AYQB0AGMAaAAgACcAXgAoAFsAYQAtAHoAQQAtAFoAMAAtADkAXwAtAF0AKwApADoALgAqACMAIwAgACgALgAqACkAJwAgAH0AIAB8ACAARgBvAHIARQBhAGMAaAAtAE8AYgBqAGUAYwB0ACAAewAgACcAIAAgAHsAMAAsAC0AMQA4AH0AIAB7ADEAfQAnACAALQBmACAAJABNAGEAdABjAGgAZQBzAFsAMQBdACwAJABNAGEAdABjAGgAZQBzAFsAMgBdACAAfQAKACQAbABpAG4AZQBzACAAfAAgAFcAaABlAHIAZQAtAE8AYgBqAGUAYwB0ACAAewAgACQAXwAgAC0AbQBhAHQAYwBoACAAJwBeACMAXAA/AEYATwBPAFQARQBSACAAPwAoAC4AKgApACcAIAB9ACAAfAAgAEYAbwByAEUAYQBjAGgALQBPAGIAagBlAGMAdAAgAHsAIAAkAE0AYQB0AGMAaABlAHMAWwAxAF0AIAB9AA==
else
	@awk '/^#\?HEADER ?/ { sub(/^#\?HEADER ?/, ""); print }' $(MAKEFILE_LIST)
	@awk 'BEGIN { FS = ":.*## " } /^[a-zA-Z0-9_-]+:.*## / { printf "  %-18s %s\n", $$1, $$2 }' $(MAKEFILE_LIST)
	@awk '/^#\?FOOTER ?/ { sub(/^#\?FOOTER ?/, ""); print }' $(MAKEFILE_LIST)
endif
ifneq ($(strip $(TARGET)),)
	@$(MAKE) --no-print-directory _help-detail TARGET="$(TARGET)"
endif

help-full: ## 显示所有 Make 目标对应的原始命令和参数
	@for target in doctor console review review-stop backup backup-verify albums libraries script-help; do \
	  $(MAKE) --no-print-directory _help-detail TARGET="$$target"; \
	done

_help-detail:
	@case "$(TARGET)" in \
	  doctor) \
	    printf '%s\n' '' '[doctor]' '  原始命令：image-library.ps1 wsl-doctor' '  参数：无 Make 参数' ;; \
	  review) \
	    printf '%s\n' '' '[review]' '  原始命令：wsl/cli.py start --port $(REVIEW_PORT) --open' '  参数：REVIEW_PORT（默认 8910）' ;; \
	  console) \
	    printf '%s\n' '' '[console]' '  原始命令：image-library.ps1 review-ui -ReviewPort $(REVIEW_PORT) -Open' '  参数：REVIEW_PORT（默认 8910）' '  作用：打开图库、未分析预览、人工复核和任务面板' ;; \
	  review-stop) \
	    printf '%s\n' '' '[review-stop]' '  原始命令：wsl/cli.py stop --port $(REVIEW_PORT)' '  参数：REVIEW_PORT（默认 8910）' ;; \
	  backup) \
	    printf '%s\n' '' '[backup]' '  原始命令：wsl/cli.py backup' '  参数：无 Make 参数' '  作用：打包 SQLite 一致快照、配置、注册表和审计清单为本地 ZIP；不含密码与缓存' ;; \
	  backup-verify) \
	    printf '%s\n' '' '[backup-verify]' '  原始命令：wsl/cli.py backup-verify "$(BACKUP)"' '  参数：BACKUP=备份 ZIP 路径' '  作用：逐文件核对大小和 SHA-256；失败时以错误退出' '  示例：make backup-verify BACKUP=".runtime/backups/image-library-backup-20260926-120000.zip"' ;; \
	  albums) \
	    printf '%s\n' '' '[albums]' '  原始命令：wsl/cli.py album-list' '  参数：无 Make 参数' ;; \
	  libraries) \
	    printf '%s\n' '' '[libraries]' '  原始命令：wsl/cli.py library-list' '  参数：无 Make 参数' ;; \
	  script-help) \
	    printf '%s\n' '' '[script-help]' '  原始命令：image-library.ps1 help' '  作用：显示 PowerShell 入口的完整参数说明' ;; \
	  *) \
	    printf '%s\n' "未知 Make 目标：$(TARGET)" '请先运行 make help 查看目标名称。' >&2; exit 2 ;; \
	esac

doctor: ## 检查 WSL、GPU、Ollama、FFmpeg 和 HEIC 解码器
	$(IMAGE_LIBRARY) wsl-doctor

console: ## 打开本地图库控制台；包含预览、复核和常用任务
	$(IMAGE_LIBRARY) review-ui -ReviewPort $(REVIEW_PORT) -Open

review: ## 用 Windows 启动并打开本地图库控制台
	$(CORE_CLI) start $(REVIEW_WORKERS) --port $(REVIEW_PORT) --open

review-stop: ## 关闭 Windows 复核服务
	$(CORE_CLI) stop --port $(REVIEW_PORT)

backup: ## 打包目录库、配置和审计清单为本地备份 ZIP
	$(CORE_CLI) backup

backup-verify: ## 校验备份 ZIP 的大小与 SHA-256；用 BACKUP 指定文件
	$(CORE_CLI) backup-verify "$(BACKUP)"

albums: ## 列出已注册相册
	$(CORE_CLI) album-list

libraries: ## 列出已注册图片库
	$(CORE_CLI) library-list

script-help: ## 显示 image-library.ps1 的完整命令帮助
	$(IMAGE_LIBRARY) help

test-quick: ## 快速运行移动、回收站、输出和隐私分级测试
	@PYTHONPATH=tests python3 -m unittest test_library_transfers test_review_library_maintenance test_output_and_migration test_sensitivity_fusion test_manual_privacy_levels
