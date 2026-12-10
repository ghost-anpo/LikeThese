#!/usr/bin/env bash
set -euo pipefail

data_root="${HOME}/.local/share/image-library"
python="${data_root}/venvs/photo-safety/bin/python"
hf="${data_root}/venvs/huggingface/bin/hf"
model_revision="84d4aee3a0265c4e0df1f714f0572011d1bf2ec3"
code_revision="7cb804a8609e9f4b1a50b7f31436d2df40bb9481"
tokenizer_revision="86b5e0934494bd15c9632b12f734a8a67f723594"
checkpoint_sha256="497c178836ba66698ca226c7895317e6e800034be986452dbd2593298d50e87d"
model_dir="${data_root}/models/recognize-anything-plus/${model_revision}"

if [[ ! -x "${python}" ]]; then
  printf '%s\n' 'RAM++ 复用现有 photo-safety CUDA/PyTorch 环境；请先运行 make safety-install。' >&2
  exit 1
fi
if [[ ! -x "${hf}" ]]; then
  printf '%s\n' '缺少本地 Hugging Face 下载环境；请先运行 make semantic-models-download。' >&2
  exit 1
fi

"${python}" -m pip install --disable-pip-version-check --no-input 'fairscale==0.4.13'
"${python}" -m pip install --disable-pip-version-check --no-input --no-deps \
  "git+https://github.com/xinyu1205/recognize-anything.git@${code_revision}"

# RAM 在初始化时按这个固定标识读取 BERT tokenizer。这里只下载 tokenizer 文件，
# 推理阶段通过 HF_HUB_OFFLINE/TRANSFORMERS_OFFLINE 禁止任何联网回退。
"${hf}" download bert-base-uncased \
  config.json tokenizer.json tokenizer_config.json vocab.txt \
  --revision "${tokenizer_revision}"

mkdir -p "${model_dir}"
"${hf}" download xinyu1205/recognize-anything-plus-model \
  ram_plus_swin_large_14m.pth \
  --revision "${model_revision}" --local-dir "${model_dir}"

actual_sha256="$(sha256sum "${model_dir}/ram_plus_swin_large_14m.pth" | awk '{print $1}')"
if [[ "${actual_sha256}" != "${checkpoint_sha256}" ]]; then
  printf 'RAM++ checkpoint SHA-256 mismatch: %s\n' "${actual_sha256}" >&2
  exit 1
fi

printf 'RAM++ installed: %s\n' "${model_dir}"
printf '  code revision: %s\n' "${code_revision}"
printf '  checkpoint SHA-256: %s\n' "${checkpoint_sha256}"
