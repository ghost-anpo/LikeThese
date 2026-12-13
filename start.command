#!/usr/bin/env bash
set -euo pipefail
repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$repo/tools/python.sh"
unset IMAGE_LIBRARY_LOCAL_DATA
if [[ -f "$repo/local-data.txt" ]]; then
    data_root="$(dirname "$repo")/data"
    export IMAGE_LIBRARY_LOCAL_DATA="$data_root"
fi
case "${1:-}" in
    stop|status) exec "$python" "$repo/wsl/cli.py" "$@" ;;
    plugin)
        if [[ ! -x "$data_root/venv-core/bin/python" ]]; then
            echo '请先运行 bash start.command 完成基础安装，再管理插件。' >&2
            exit 1
        fi
        exec "$data_root/venv-core/bin/python" "$repo/wsl/cli.py" "$@" ;;
    *) exec "$python" "$repo/wsl/cli.py" start --prepare --open "$@" ;;
esac
