"""Offline native Florence-2 object and scene tags."""

from functools import lru_cache
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Lock

import catalog
import input_provenance

TASK = "florence-tagger"
ANALYSIS_KIND = "florence_tags"
MODEL_ID = "florence-community/Florence-2-large"
REVISION = "native-od-caption-v1"
MODEL_DIR = Path.home() / ".local/share/image-library/models/florence-2-large"
INFERENCE_LOCK = Lock()
OBJECTS = {
    "person": "人物", "man": "男性", "woman": "女性", "child": "儿童", "dog": "狗", "cat": "猫",
    "bird": "鸟", "horse": "马", "bicycle": "自行车", "motorcycle": "摩托车", "car": "汽车",
    "truck": "卡车", "bus": "公交车", "train": "火车", "airplane": "飞机", "boat": "船",
    "tree": "树", "flower": "花", "plant": "植物", "bench": "长椅", "chair": "椅子", "table": "桌子",
    "sofa": "沙发", "bed": "床", "bottle": "瓶子", "cup": "杯子", "bowl": "碗", "plate": "盘子",
    "bag": "包", "backpack": "背包", "umbrella": "雨伞", "book": "书", "phone": "手机",
    "cell phone": "手机", "keyboard": "键盘", "laptop": "笔记本电脑", "computer": "电脑",
    "television": "电视", "building": "建筑", "sign": "标牌", "food": "食物", "cake": "蛋糕",
    "mountain": "山", "sky": "天空", "water": "水", "window": "窗户", "door": "门",
}
SCENES = {
    "beach": "海滩", "forest": "森林", "ocean": "海洋", "lake": "湖泊", "river": "河流",
    "street": "街道", "road": "道路", "city": "城市", "park": "公园", "garden": "花园",
    "kitchen": "厨房", "bedroom": "卧室", "bathroom": "浴室", "living room": "客厅",
    "restaurant": "餐厅", "office": "办公室", "classroom": "教室", "outdoors": "户外", "indoors": "室内",
    "mountain": "山地", "snow": "雪景", "sunset": "日落", "night": "夜景",
}


def make_tags(labels, caption):
    """Keep stable English labels and translate common terms locally."""
    result = []
    seen = set()
    for label in labels:
        if not isinstance(label, str):
            continue
        english = " ".join(label.casefold().strip(" .,:").split())
        if not english or len(english) > 80 or english in seen:
            continue
        seen.add(english)
        result.append({"en": english, "zh": OBJECTS.get(english, ""), "kind": "object"})
        if len(result) == 32:
            break
    for english, chinese in SCENES.items():
        if english not in seen and re.search(r"(?<![a-z])" + re.escape(english) + r"s?(?![a-z])", caption.casefold()):
            result.append({"en": english, "zh": chinese, "kind": "scene"})
            seen.add(english)
    return {"tags": result, "caption": caption.strip()[:360]}


def model_directory():
    home_cache = os.getenv("HF_HOME") or str(Path.home() / ".cache/huggingface")
    hub = Path(os.getenv("HF_HUB_CACHE") or Path(home_cache) / "hub")
    snapshots = hub / "models--florence-community--Florence-2-large" / "snapshots"
    explicit = os.getenv("IMAGE_LIBRARY_FLORENCE_MODEL")
    candidates = [Path(explicit).expanduser()] if explicit else [MODEL_DIR, *sorted(snapshots.glob("*"), reverse=True)]
    for path in candidates:
        if all((path / file).is_file() for file in ("config.json", "tokenizer.json", "processor_config.json")) and (
            (path / "model.safetensors").is_file()
            or ((path / "model.safetensors.index.json").is_file() and any(path.glob("model-*.safetensors")))
        ):
            return path
    return None


def python_executable():
    venvs = Path.home() / ".local/share/image-library/venvs"
    preferred = os.getenv("IMAGE_LIBRARY_FLORENCE_PYTHON")
    candidates = ((Path(preferred).expanduser(),) if preferred else
                  (venvs / "florence/bin/python", venvs / "blue-eye/bin/python", Path(sys.executable)))
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return sys.executable


@lru_cache(maxsize=4)
def runtime_available(python):
    try:
        probe = subprocess.run(
            [python, "-c", "import torch; from transformers import Florence2ForConditionalGeneration, AutoProcessor"],
            capture_output=True, timeout=20, check=False,
        )
        return probe.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def preflight():
    issues = []
    if model_directory() is None:
        issues.append(f"本地离线权重 {MODEL_ID}")
    if not runtime_available(python_executable()):
        issues.append("支持原生 Florence-2 的 Transformers / PyTorch")
    return issues


class FlorenceEncoder:
    def __init__(self):
        import torch
        from transformers import AutoProcessor, Florence2ForConditionalGeneration

        path = model_directory()
        if path is None:
            raise FileNotFoundError(f"Missing offline weights for {MODEL_ID}")
        self.torch = torch
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.dtype = (torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
                      ) if self.device == "cuda" else torch.float32
        self.processor = AutoProcessor.from_pretrained(path, local_files_only=True, trust_remote_code=False)
        self.model = Florence2ForConditionalGeneration.from_pretrained(
            path, local_files_only=True, dtype=self.dtype,
        ).eval().to(self.device)

    def predict(self, image, task, max_tokens):
        inputs = self.processor(text=task, images=image, return_tensors="pt").to(self.device, self.dtype)
        generated = self.model.generate(**inputs, max_new_tokens=max_tokens, num_beams=1, do_sample=False)
        text = self.processor.batch_decode(generated, skip_special_tokens=False)[0]
        output = self.processor.post_process_generation(text, task=task, image_size=image.size)
        height, width = inputs["pixel_values"].shape[-2:]
        return output.get(task), (width, height)

    def analyze(self, image):
        with image.convert("RGB") as rgb, INFERENCE_LOCK, self.torch.inference_mode():
            objects, size = self.predict(rgb, "<OD>", 256)
            scene, _ = self.predict(rgb, "<CAPTION>", 48)
        tags = make_tags((objects or {}).get("labels", []), scene if isinstance(scene, str) else "")
        return input_provenance.AnalysisOutput({**tags, "provider": self.device}, size)


@lru_cache(maxsize=1)
def encoder():
    return FlorenceEncoder()


def analyze(image):
    return encoder().analyze(image)


def pending(db, source_id, classification="all", source_tier=None, processed_width=None):
    rows = db.execute(f"""
        SELECT a.sha256, sa.result_json
        FROM assets a LEFT JOIN specialized_analysis sa
          ON sa.source_id=a.source_id AND sa.sha256=a.sha256 AND sa.analysis_kind=?
         AND sa.model_id=? AND sa.model_revision=? AND sa.preprocessing_version=1 AND sa.status='succeeded'
        WHERE a.source_id=? AND a.state='active' AND a.media_kind='image'
          AND a.sha256 IS NOT NULL AND {catalog.classification_scope_condition(classification, "a")}
        GROUP BY a.sha256 ORDER BY MAX(a.mtime_ns) DESC, a.sha256
        """, (ANALYSIS_KIND, MODEL_ID, REVISION, source_id))
    return [sha for sha, result in rows if not result or input_provenance.needs_upgrade(result, source_tier, processed_width)]


def save(db, source_id, sha, result):
    db.execute("""
        INSERT INTO specialized_analysis (
            source_id, sha256, model_id, model_revision, preprocessing_version, provider, status,
            analyzed_at, analysis_kind, result_schema_version, result_json
        ) VALUES (?, ?, ?, ?, 1, ?, 'succeeded', ?, ?, 1, ?)
        ON CONFLICT(source_id, sha256, model_id, model_revision, preprocessing_version)
        DO UPDATE SET result_json=excluded.result_json, analyzed_at=excluded.analyzed_at,
                      provider=excluded.provider, status=excluded.status
        """, (source_id, sha, MODEL_ID, REVISION, result["provider"], catalog.utc_now(),
              ANALYSIS_KIND, json.dumps(result, ensure_ascii=False)))


def detail(db, source_id, sha):
    row = db.execute("""SELECT result_json FROM specialized_analysis WHERE source_id=? AND sha256=?
        AND analysis_kind=? AND model_id=? AND model_revision=? AND status='succeeded'
        ORDER BY analyzed_at DESC LIMIT 1""", (source_id, sha, ANALYSIS_KIND, MODEL_ID, REVISION)).fetchone()
    return json.loads(row[0]) if row else None


def command(manager, spec, parameters, limit):
    from ai_tool_runner import default_command

    args = default_command(manager, spec, parameters, limit)
    args[0] = python_executable()
    return args


def tool_spec(spec):
    return spec(id=TASK, group="添加照片与搜索", label="现实物体标签 · Florence-2-Large",
                note="离线识别画面中的物体与场景，支持断点续跑与中英文关键词检索。",
                default_classification="all", allow_full=True, module=ANALYSIS_KIND, analyze=analyze,
                setup=lambda db: None, save=save, pending=pending, preflight=preflight, detail=detail,
                max_side=1280, command=command, prepare=encoder)


if __name__ == "__main__":
    from ai_tool_runner import main

    raise SystemExit(main(TASK))
