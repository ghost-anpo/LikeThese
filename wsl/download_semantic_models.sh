#!/usr/bin/env bash
set -euo pipefail

home_dir="${HOME:?HOME is required}"
hf_cli="$home_dir/.local/share/image-library/venvs/huggingface/bin/hf"
model_root="$home_dir/.local/share/image-library/models"

if [[ ! -x "$hf_cli" ]]; then
  printf '%s\n' "huggingface CLI not found: $hf_cli" >&2
  printf '%s\n' "Create the existing image-library huggingface venv before retrying." >&2
  exit 1
fi

download_model() {
  local repository="$1"
  local revision="$2"
  local destination="$3"
  printf 'Downloading %s@%s\n' "$repository" "$revision"
  "$hf_cli" download "$repository" --revision "$revision" --local-dir "$destination"
}

download_model \
  "Qwen/Qwen3Guard-Gen-4B" \
  "6ec42827da0c1ff11e7a49dc269d2e810d27e108" \
  "$model_root/qwen3guard-gen-4b/6ec42827da0c1ff11e7a49dc269d2e810d27e108"

download_model \
  "Qwen/Qwen3-4B-Instruct-2507" \
  "cdbee75f17c01a7cc42f958dc650907174af0554" \
  "$model_root/qwen3-4b-instruct-2507/cdbee75f17c01a7cc42f958dc650907174af0554"

printf '%s\n' "Semantic models downloaded with pinned revisions."
