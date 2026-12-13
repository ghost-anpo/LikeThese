#!/usr/bin/env bash
candidates=(python3)
data_root="$HOME/.local/share/image-library"
if [[ "$(uname -s)" == Darwin ]]; then
    data_root="$HOME/Library/Application Support/image-library"
    candidates=(/opt/homebrew/bin/python3.{13,12,11} /usr/local/bin/python3.{13,12,11} python3)
fi
python=""
for candidate in "${candidates[@]}"; do
    if command -v "$candidate" >/dev/null && "$candidate" -c 'import sys; raise SystemExit(sys.version_info < (3, 11))'; then
        python="$candidate"
        break
    fi
done
if [[ -z "$python" ]]; then
    printf '%s\n' '请先安装 Python 3.11 或更高版本。' >&2
    exit 1
fi
