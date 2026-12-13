"""Tree of few-shot templates over existing CLIPstral and OCR indexes."""

import base64
from bisect import bisect_right
from collections import Counter, OrderedDict
from contextlib import closing
from dataclasses import dataclass, field
from hashlib import sha256
import json
import logging
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
import unicodedata

import numpy as np

import catalog
import clipstral_index
import multimodel_insights

_LOG = logging.getLogger(__name__)
_DIGEST = re.compile(r"[a-f0-9]{64}")
DEFAULT_SCORE_FLOOR = 0.4
_RIDGE = 0.25
PRUNE_LIMITS = (0.01, 0.03, 0.05)
CLUE_BONUS = 0.12
CLUE_SUPPORT = 3
NAME_PREFIX = "文件名:"
# Words capture tools put in every file name; they say how a picture was taken, not what it shows.
CAPTURE_WORDS = frozenset({"screenshot", "screenshots", "スクリーンショット", "屏幕截图", "截图", "截屏",
                           "img", "vid", "dsc", "pxl", "mmexport", "wx", "camera", "photo", "image",
                           "snipaste", "微信图片", "capture", "record"})
_TITLE = re.compile(r"^(.+?)\s+\d{4}[_-]\d{1,2}[_-]\d{1,2}")
_PRUNE_CANDIDATES = 20
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")


def ocr_terms(text):
    terms = set()
    for token in _WORD.findall(unicodedata.normalize("NFKC", text).casefold()):
        for run in _CJK.findall(token):
            terms.update(run[i:i + size] for size in (2, 3, 4)
                         for i in range(len(run) - size + 1))
        terms.update(part for part in _CJK.split(token) if 2 <= len(part) <= 36)
    return terms


def name_terms(path):
    """Words in a file name (not its folders), plus its whole title; digits and the extension are dropped."""
    name = path.rsplit("/", 1)[-1]
    words = ocr_terms(name.rsplit(".", 1)[0] if "." in name else name)
    title = name_title(name)
    if title and len(title) <= 36:
        words.add(unicodedata.normalize("NFKC", title).casefold())
    return {word for word in words if word not in CAPTURE_WORDS and not any(
        word in capture for capture in CAPTURE_WORDS if len(word) > 1)}


def name_title(path):
    """The title a capture tool put in front of the date, e.g. "鸣潮" in "鸣潮 2025_07_03 22_16_31.png"."""
    match = _TITLE.match(path.rsplit("/", 1)[-1])
    title = match.group(1).strip() if match else None
    return None if not title or unicodedata.normalize("NFKC", title).casefold() in CAPTURE_WORDS else title


def find_clues(documents, positives, negatives, frequency, document_count, choices, prefix=""):
    """Words that tell this template's examples apart, judged by how reliably they point one way.

    A word counts when it shows up in at least CLUE_SUPPORT labelled pictures, is rare in the
    library, and at least four in five of the labelled pictures carrying it agree. Its absence
    never counts against a picture, so a watermark only some positives carry still works.
    Only the template's own negatives count here: sibling positives already shape the picture
    model, and their file names say more about the capture tool than about this template.
    """
    up = Counter(word for sha in positives for word in documents.get(sha, ()))
    down = Counter(word for sha in negatives for word in documents.get(sha, ()))
    found = {}
    for word in up.keys() | down.keys():
        hits, misses = up[word], down[word]
        if hits + misses < CLUE_SUPPORT or 20 * frequency[word] >= document_count:
            continue
        precision = (hits + 1) / (hits + misses + 2)
        if 0.2 < precision < 0.8:
            continue
        found[word] = (2 * precision - 1) * min(1.0, (hits + misses) / 6), hits, misses
    # A shorter piece of a longer clue with the same evidence adds nothing.
    kept = {word: value for word, value in found.items()
            if not any(other != word and word in other and found[other][1:] == value[1:] for other in found)}
    ranked = sorted(kept.items(), key=lambda item: (item[1][0] < 0, -abs(item[1][0]), item[0]))[:12]
    clues = []
    for word, (weight, hits, misses) in ranked:
        state = choices.get(prefix + word, True)
        clues.append(dict(text=word, key=prefix + word, kind="name" if prefix else "text",
                          weight=round(weight, 3), positives=hits, negatives=misses,
                          state="always" if state == "always" else "auto" if state else "off"))
    return clues


def clue_effect(documents, shas, clues):
    """Per picture: the score change from its clues, and +1 / -1 where an always-clue decides it."""
    bonus = np.zeros(len(shas), np.float32)
    decided = np.zeros(len(shas), np.int8)
    active = {clue["text"]: clue for clue in clues if clue["state"] != "off"}
    if not active:
        return bonus, decided
    for row, sha in enumerate(shas):
        present = documents.get(sha, set()) & active.keys()
        if not present:
            continue
        weights = [active[word]["weight"] for word in present]
        bonus[row] = CLUE_BONUS * (max((w for w in weights if w > 0), default=0) +
                                   min((w for w in weights if w < 0), default=0))
        sure = [active[word]["weight"] for word in present if active[word]["state"] == "always"]
        if sure:
            decided[row] = 1 if max(sure) > 0 else -1
    return bonus, decided


def extract_anchors(documents, positives, frequency=None, document_count=None):
    if not positives or not documents:
        return []
    frequency = frequency if frequency is not None else Counter(word for words in documents.values() for word in words)
    document_count = len(documents) if document_count is None else document_count
    coverage = Counter(word for sha in positives for word in documents.get(sha, ()))
    return sorted(
        (word for word, hits in coverage.items() if 5 * hits >= 3 * len(positives)
         and 20 * frequency[word] < document_count),
        key=lambda word: (-coverage[word], frequency[word], -len(word), word),
    )[:18]


def ridge_scores(matrix, positive_rows, negative_rows):
    """Fit a regularized linear model in the small sample space."""
    if not positive_rows:
        return np.zeros(len(matrix), dtype=np.float32)
    return _score_samples(matrix, matrix[positive_rows + negative_rows], len(positive_rows))


def _score_samples(matrix, sample, positive_count):
    target = np.full(len(sample), -1.0, dtype=np.float32)
    target[:positive_count] = 1.0
    weights = np.einsum("ij,i->j", sample, np.linalg.solve(_gram(sample), target))
    margins = np.einsum("ij,j->i", matrix, weights)
    return _visual_scores(margins, matrix, sample[:positive_count])


def _limit_extrapolation(scores, nearest):
    # A discriminative fit can separate two almost identical sets of examples
    # by assigning large margins to unrelated pictures. Limit only the visual
    # vote. At cosine 0.60 allow 60%, at 0.80 allow the full range.
    return np.minimum(scores, np.clip(2 * nearest - 0.6, 0.5, 1))


def _visual_scores(margins, matrix, positives):
    scores = np.clip(0.3 + 0.65 * margins, 0, 1)
    if not len(positives):
        return scores
    # Only project plausible matches, with bounded scratch space for large libraries.
    indices = np.flatnonzero(scores > 0.5)
    for start in range(0, len(indices), 512):
        batch = indices[start:start + 512]
        nearest = (matrix[batch] @ positives.T).max(axis=1)
        scores[batch] = _limit_extrapolation(scores[batch], nearest)
    return scores


def _gram(sample):
    gram = np.einsum("id,jd->ij", sample, sample)
    gram.flat[::len(sample) + 1] += _RIDGE
    return gram


@dataclass
class Corpus:
    matrix: np.ndarray
    shas: tuple
    rows: dict
    ratios: np.ndarray
    terms: dict
    frequency: Counter
    paths: dict
    names: dict = field(default_factory=dict)
    name_frequency: Counter = field(default_factory=Counter)
    scopes: dict = field(default_factory=dict)

    def scope(self, name):
        if not name:
            return slice(None), self.frequency, len(self.terms)
        if name not in self.scopes:
            prefix = name + "/"
            allowed = {sha for sha, paths in self.paths.items() if any(path.startswith(prefix) for path in paths)}
            documents = [terms for sha, terms in self.terms.items() if sha in allowed]
            rows = np.fromiter((sha in allowed for sha in self.shas), bool, len(self.shas))
            self.scopes[name] = rows, Counter(word for terms in documents for word in terms), len(documents)
        return self.scopes[name]


@dataclass
class Ranking:
    items: tuple
    cutoffs: tuple
    anchors: list

    def above(self, floor):
        return self.items[:bisect_right(self.cutoffs, -float(np.float32(floor)))]


@dataclass(frozen=True)
class VisibilityRow:
    active: bool
    risk: int
    ocr: bool
    nsfw: bool

    def fits(self, space):
        if space == "safe":
            return self.risk == 0
        if space == "mild":
            return self.risk <= 1
        if space == "private":
            return self.risk == 2
        if space == "sfw":
            return not self.nsfw
        if space == "nsfw":
            return self.nsfw
        return True


@dataclass
class Visibility:
    rows: dict
    stamp: tuple
    members: dict = field(default_factory=dict)

    def allowed(self, space):
        if space not in self.members:
            self.members[space] = {sha for sha, row in self.rows.items() if row.active and row.fits(space)}
        return self.members[space]

    def patch(self, hashes, rows, manual):
        for sha in hashes:
            row = rows.get(sha)
            if row is None:
                self.rows.pop(sha, None)
            else:
                self.rows[sha] = row
            for space, allowed in self.members.items():
                if row is not None and row.active and row.fits(space):
                    allowed.add(sha)
                else:
                    allowed.discard(sha)
        self.stamp = (*self.stamp[:2], manual, self.stamp[3])


def threshold_value(value):
    try:
        value = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError("匹配阈值必须在 0–1 之间") from error
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("匹配阈值必须在 0–1 之间")
    return value


def _sample_terms(db, source_id, hashes, ocr_index_path):
    documents = {}
    selected = json.dumps(sorted(hashes))
    for sha, line in db.execute("""
        SELECT o.sha256,o.full_text FROM json_each(?) selected
        CROSS JOIN main.asset_ocr_text o ON o.source_id=? AND o.sha256=selected.value
    """, (selected, source_id)):
        documents[sha] = ocr_terms(line)
    if ocr_index_path and ocr_index_path.is_file():
        with closing(sqlite3.connect(ocr_index_path.resolve().as_uri() + "?mode=ro", uri=True)) as ocr:
            if ocr.execute("SELECT 1 FROM sqlite_schema WHERE name='ocr_chunks'").fetchone():
                for sha, line in ocr.execute("""
                    SELECT o.sha256,o.text FROM json_each(?) selected
                    CROSS JOIN ocr_chunks o ON o.source_id=? AND o.sha256=selected.value
                """, (selected, source_id)):
                    documents.setdefault(sha, set()).update(ocr_terms(line))
    return documents

def _normalized_vector(dim, vector):
    if dim <= 0 or len(vector) != 2 * dim:
        return None
    values = np.frombuffer(vector, dtype="<f2").astype(np.float32)
    norm = np.linalg.norm(values)
    return values / norm if np.isfinite(norm) and norm else None


def _aspect_prior(dimensions):
    ratios = [math.log(width / height) for width, height in dimensions
              if width and height and width > 0 and height > 0]
    return dict(center=float(np.median(ratios)), spread=max(0.16, float(np.std(ratios)))) if ratios else {}


def _sample_records(db, source_id, hashes, ocr_index_path, *, active_only=False):
    if not hashes:
        return {}
    terms = _sample_terms(db, source_id, hashes, ocr_index_path)
    active = "AND a.state='active'" if active_only else ""
    records = {}
    for sha, model, dim, vector, width, height, relative in db.execute(f"""
        SELECT e.sha256, e.model_id, e.dim, e.vector_f16, m.width, m.height,
               (SELECT a.relative_path FROM assets a
                WHERE a.source_id=e.source_id AND a.sha256=e.sha256 {active}
                ORDER BY a.state='active' DESC, a.relative_path LIMIT 1)
        FROM json_each(?) selected
        JOIN main.asset_embeddings e ON e.source_id=? AND e.sha256=selected.value AND e.model_id=?
        LEFT JOIN main.asset_metadata m ON m.source_id=e.source_id AND m.sha256=e.sha256
    """, (json.dumps(sorted(hashes)), source_id, clipstral_index.MODEL_ID)):
        if (relative is not None or not active_only) and _normalized_vector(dim, vector) is not None:
            records[sha] = (model, dim, vector, json.dumps(sorted(terms.get(sha, ())), ensure_ascii=False),
                            width, height, relative)
    return records


def _insert_samples(db, template_id, labels, source_id, records):
    now = catalog.utc_now()
    db.executemany("""
        INSERT INTO pattern_template_samples(template_id, sha256, label, origin_source_id,
            model_id, dim, vector_f16, ocr_terms_json, width, height, origin_relative_path, pinned_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
    """, [(template_id, sha, labels[sha], source_id, *record, now) for sha, record in records.items()])


def migrate_samples(db, ocr_index_path):
    for template_id, source_id, positive, negative in db.execute("""
        SELECT id, source_id, positive_shas_json, negative_shas_json FROM pattern_templates ORDER BY id
    """).fetchall():
        labels = {sha: label for label, encoded in (("positive", positive), ("negative", negative))
                  for sha in json.loads(encoded)}
        records = _sample_records(db, source_id, labels, ocr_index_path)
        _insert_samples(db, template_id, labels, source_id, records)
        for sha in sorted(labels.keys() - records.keys()):
            _LOG.warning("模板 %s 的样例缺少图片分析数据（%s，%s）", template_id, labels[sha], sha)


def _template(row, models, removal=None):
    positive = json.loads(row["positive_shas_json"])
    negative = json.loads(row["negative_shas_json"])
    missing = [dict(sha256=sha, label=label)
               for label, hashes in (("positive", positive), ("negative", negative))
               for sha in hashes if sha not in models]
    return dict(id=row["id"], parentId=row["parent_id"], name=row["name"], updatedAt=row["updated_at"],
                positiveShas=positive, negativeShas=negative,
                missingSamples=missing,
                staleSamples=sum(model != clipstral_index.MODEL_ID for model in models.values()),
                destination=json.loads(row["transfer_destination_json"]) if row["transfer_destination_json"] else None,
                lastPrune=None if removal is None else dict(
                    id=removal["id"], count=removal["sample_count"], createdAt=removal["created_at"]),
                anchorChoices=json.loads(row["ocr_anchors_json"]),
                aspectPrior=json.loads(row["aspect_prior_json"]), threshold=row["threshold"])


class PatternTree:
    """One view of album membership shared by ranking, discovery and sample pruning."""

    def __init__(self, templates):
        self.templates = {item["id"]: item for item in templates}
        self.children = {}
        for item in self.templates.values():
            self.children.setdefault(item["parentId"], []).append(item["id"])

    def trained_nodes(self, root):
        if root not in self.templates:
            raise ValueError("当前图库里没有这个相册")
        leaves = []
        pending = [root]
        while pending:
            current = pending.pop()
            if current in self.children:
                pending.extend(self.children[current])
            if self.templates[current]["positiveShas"]:
                leaves.append(current)
        return leaves

    def siblings(self, leaf):
        parent = self.templates[leaf]["parentId"]
        if parent is None:
            return []
        return [other for other in self.children[parent] if other != leaf and other not in self.children]

    def negative_sources(self, leaf):
        # A broad parent concept can overlap every sibling. Never use it as a counterexample.
        if leaf in self.children or not self.templates[leaf]["borrowEnabled"]:
            return []
        return self.siblings(leaf)


def _leaf_rows(current, siblings, pins, template):
    """Samples of one leaf: its own positives and negatives, plus sibling positives as negatives."""
    selected = pins.get(current, {})
    positives = [sha for sha in template["positiveShas"] if sha in selected]
    negatives = {sha: selected[sha] for sha in template["negativeShas"] if sha in selected}
    for sibling in siblings:
        for sha, pin in pins.get(sibling, {}).items():
            if pin["label"] == "positive" and sha not in positives:
                negatives.setdefault(sha, pin)
    return selected, positives, negatives


def _score_leaf(corpus, scope, selected, positives, negatives, template):
    rows = [selected[sha] for sha in positives] + [negatives[sha] for sha in sorted(negatives)]
    included, frequency, doc_count = corpus.scope(scope)
    pinned = {pin["sha256"]: pin for pin in rows}
    texts = {sha: corpus.terms.get(sha) or set(json.loads(pin["ocr_terms_json"])) for sha, pin in pinned.items()}
    names = {sha: corpus.names.get(sha) or name_terms(pin["origin_relative_path"] or "") for sha, pin in pinned.items()}
    choices = template["anchorChoices"]
    own = [sha for sha in template["negativeShas"] if sha in pinned]
    clues = (find_clues(texts, positives, own, frequency, doc_count, choices) +
             find_clues(names, positives, own, corpus.name_frequency, len(corpus.shas), choices, NAME_PREFIX))
    sample = np.stack([_normalized_vector(pin["dim"], pin["vector_f16"]) for pin in rows])
    scores = _score_samples(corpus.matrix, sample, len(positives))
    text_bonus, text_sure = clue_effect(corpus.terms, corpus.shas, [c for c in clues if c["kind"] == "text"])
    name_bonus, name_sure = clue_effect(corpus.names, corpus.shas, [c for c in clues if c["kind"] == "name"])
    aspect = _aspect_prior((selected[sha]["width"], selected[sha]["height"]) for sha in positives)
    shape = np.ones(len(corpus.shas), np.float32)
    if aspect:
        delta = (corpus.ratios - aspect["center"]) / aspect["spread"]
        shape = np.nan_to_num(0.9 + 0.1 * np.exp(-0.5 * delta ** 2), nan=1)
    plain = np.clip(scores * shape, 0, 1)
    scores = np.clip((scores + text_bonus + name_bonus) * shape, 0, 1)
    sure = np.where(text_sure != 0, text_sure, name_sure)
    scores[sure > 0] = np.maximum(scores[sure > 0], 0.99)
    scores[sure < 0] = 0
    threshold = np.float32(template["threshold"])
    counted = included if scope else np.ones(len(corpus.shas), bool)
    effect = dict(clues=clues,
                  lifted=int(np.count_nonzero(counted & (scores >= threshold) & (plain < threshold))),
                  dropped=int(np.count_nonzero(counted & (scores < threshold) & (plain >= threshold))))
    scores[[corpus.rows[sha] for sha in positives if sha in corpus.rows]] = 1
    scores[[corpus.rows[sha] for sha in negatives if sha in corpus.rows]] = -1
    if scope:
        scores[~included] = -1
    return scores, effect


class _RidgeModel:
    """One leaf's ridge fit, restricted to the rows that can matter, with cheap sample removal.

    Removing a sample drops one row and column from the inverse Gram matrix
    (a rank-one downdate), so each trial costs O(n^2) instead of a new solve.
    """

    def __init__(self, leaf, siblings, pins, template):
        selected, positives, negatives = _leaf_rows(leaf, siblings, pins, template)
        self.shas = positives + sorted(negatives)
        pinned = [selected[sha] for sha in positives] + [negatives[sha] for sha in sorted(negatives)]
        self.vectors = np.stack([_normalized_vector(pin["dim"], pin["vector_f16"]) for pin in pinned]).astype(np.float64)
        self.target = np.array([1.0] * len(positives) + [-1.0] * len(negatives))
        self.positives = set(positives)
        self.negatives = set(negatives)
        self.threshold = np.float32(template["threshold"])
        self.active = list(range(len(self.shas)))
        self.index = {sha: number for number, sha in enumerate(self.shas)}

    def raw_scores(self, matrix):
        alpha = np.linalg.solve(_gram(self.vectors), self.target)
        return _visual_scores(matrix @ (self.vectors.T @ alpha), matrix, self.vectors[:len(self.positives)])

    def prepare(self, matrix, positions):
        self.positions = positions
        self.projection = matrix.astype(np.float64) @ self.vectors.T
        self.inverse = np.linalg.inv(_gram(self.vectors))
        self.alpha = self.inverse @ self.target
        self.scores = self._scores(self.active, self.alpha)
        self.positive_rows = self._rows(self.positives)
        self.negative_rows = self._rows(self.negatives)
        self.base = self.scores
        self.free = ~(self.positive_rows | self.negative_rows)
        self.matched = self._matched(self.scores, self.positive_rows, self.negative_rows)

    def _rows(self, hashes):
        rows = np.zeros(len(self.projection), bool)
        rows[[self.positions[sha] for sha in hashes if sha in self.positions]] = True
        return rows

    def _scores(self, active, alpha):
        projection = self.projection[:, active]
        scores = np.clip(0.3 + 0.65 * (projection @ alpha), 0, 1)
        # Active indices retain the original positives-first order during pruning.
        count = np.count_nonzero(self.target[active] > 0)
        return _limit_extrapolation(scores, projection[:, :count].max(axis=1)) if count else scores

    def _matched(self, scores, positive_rows, negative_rows):
        return ((scores >= self.threshold) | positive_rows) & ~negative_rows

    def redundant(self, limit):
        """Positives the others predict best when each is left out (closed-form leave-one-out)."""
        predicted = self.target[self.active] - self.alpha / np.diag(self.inverse)
        order = sorted((value, self.shas[number]) for value, number in zip(predicted, self.active)
                       if self.shas[number] in self.positives)
        return [sha for _, sha in reversed(order[-limit:])]

    def without(self, sha):
        position = self.active.index(self.index[sha])
        keep = np.arange(len(self.active)) != position
        column = self.inverse[keep, position]
        inverse = self.inverse[np.ix_(keep, keep)] - np.outer(column, column) / self.inverse[position, position]
        active = [number for number, kept in zip(self.active, keep) if kept]
        alpha = inverse @ self.target[active]
        positive_rows, negative_rows = self.positive_rows.copy(), self.negative_rows.copy()
        if sha in self.positions:
            (positive_rows if sha in self.positives else negative_rows)[self.positions[sha]] = False
        return active, inverse, alpha, self._scores(active, alpha), positive_rows, negative_rows

    def compare(self, scores, positive_rows, negative_rows):
        changed = int(np.count_nonzero(self._matched(scores, positive_rows, negative_rows) != self.matched))
        moved = float(np.max(np.abs(scores - self.base)[self.free], initial=0.0))
        return changed, moved

    def apply(self, sha, state):
        self.active, self.inverse, self.alpha, self.scores, self.positive_rows, self.negative_rows = state
        self.positives.discard(sha)
        self.negatives.discard(sha)

    def drift(self):
        return float(np.max(np.abs(self.scores - self.base)[self.free], initial=0.0))


class PatternTemplates:
    def __init__(self, ocr_index_path):
        self.ocr_index_path = ocr_index_path
        self.lock = threading.RLock()
        self.cache = OrderedDict()
        self.scores = OrderedDict()
        self.rankings = OrderedDict()
        self.visibility = OrderedDict()
        self.visibility_refreshing = set()
        self.visibility_build_locks = {}
        self.visibility_lock = threading.RLock()
        self.refreshing = set()
        self.build_locks = {}
        self.scoring_lock = threading.RLock()
        self.terms_path = Path(ocr_index_path).with_name("pattern-ocr-terms.json") if ocr_index_path else None
        self.sidecar_terms = None
        self.terms_version = 0
        self.filled = set()

    @staticmethod
    def diagnose(db, source_id, template_id):
        """Leave one visible example out at a time. Never use its pinned result as evidence."""
        rows = db.execute(f"""
            SELECT p.sha256, p.label, p.dim, p.vector_f16
            FROM pattern_template_samples p JOIN pattern_templates t ON t.id=p.template_id
            WHERE t.id=? AND t.source_id=? AND p.model_id=?
              AND EXISTS (SELECT 1 FROM assets a WHERE a.source_id=t.source_id
                  AND a.sha256=p.sha256 AND a.state='active'
                  AND ({multimodel_insights.visual_risk_sql('a', require_rating=True)})=0
                  AND NOT ({multimodel_insights.ocr_privacy_sql('a')}))
            ORDER BY p.label DESC, p.sha256 LIMIT 501
        """, (template_id, source_id, clipstral_index.MODEL_ID)).fetchall()
        if len(rows) > 500:
            return dict(message="例图超过 500 张，请先缩小图库范围。")
        samples = [(sha, label, _normalized_vector(dim, data)) for sha, label, dim, data in rows]
        samples = [(sha, label, vec) for sha, label, vec in samples if vec is not None]
        pos = sum(label == "positive" for _, label, _ in samples)
        neg = len(samples) - pos
        if min(pos, neg) < 2:
            return dict(message="当前安全范围内至少需要两张正例和两张负例。")
        vectors = np.stack([vec for _, _, vec in samples]).astype(np.float64)
        target = np.where(np.arange(len(samples)) < pos, 1., -1.)
        inverse = np.linalg.inv(_gram(vectors))
        margins = target - (inverse @ target) / np.diag(inverse)
        similarity = vectors @ vectors[:pos].T
        np.fill_diagonal(similarity, -np.inf)
        scores = _limit_extrapolation(np.clip(0.3 + 0.65 * margins, 0, 1), similarity.max(axis=1))
        # Weight both classes equally. Prefer a cutoff away from either boundary on ties.
        suggestion = None
        if min(pos, neg) >= 5:
            # Leave-one-out omits text clues and easy unlabelled negatives. Avoid
            # extrapolating a low cutoff into the large background population.
            current = db.execute("SELECT threshold FROM pattern_templates WHERE id=? AND source_id=?",
                                 (template_id, source_id)).fetchone()[0]
            percent = round(current * 100)
            cuts = np.arange(max(51, percent - 10), min(99, percent + 10) + 1) / 100
            predictions = scores[:, None] >= cuts
            loss = (~predictions[:pos]).sum(axis=0) * neg + predictions[pos:].sum(axis=0) * pos
            baseline = (scores[:pos] < current).sum() * neg + (scores[pos:] >= current).sum() * pos
            if cuts.size and loss.min() <= 0.4 * pos * neg and loss.min() < baseline:
                best = cuts[loss == loss.min()]
                clearance = np.abs(scores[:, None] - best).min(axis=0)
                suggestion = float(best[clearance.argmax()])
        return dict(positive=pos, negative=neg, suggested=suggestion,
                    examples=[dict(sha256=sha, label=label, score=float(score))
                              for (sha, label, _), score in zip(samples, scores)])

    def _cached_terms(self):
        if self.sidecar_terms is None:
            try:
                self.sidecar_terms = json.loads(self.terms_path.read_text(encoding="utf-8")) if self.terms_path else {}
            except FileNotFoundError:
                self.sidecar_terms = {}
        return self.sidecar_terms

    def fill_sidecar_terms(self, connect, source_id):
        """Read OCR words straight from the sidecars of pictures missing from the text index.

        The text index needs an embedding model and may lag far behind OCR; templates only need
        the words, so they are kept in a small file next to the index and read once per picture.
        """
        with closing(connect()) as db:
            root = Path(db.execute("SELECT linux_root FROM sources WHERE id=?", (source_id,)).fetchone()[0])
            rows = db.execute("""
                SELECT s.sha256, json_extract(s.result_json,'$.ocrSidecar.relativePath'), s.analyzed_at
                FROM specialized_analysis s
                WHERE s.source_id=? AND s.analysis_kind='text_safety_ocr' AND s.status='succeeded'
                  AND json_valid(s.result_json) AND EXISTS (
                      SELECT 1 FROM assets a WHERE a.source_id=s.source_id AND a.sha256=s.sha256 AND a.state='active')
            """, (source_id,)).fetchall()
        indexed = set()
        if self.ocr_index_path and self.ocr_index_path.is_file():
            with closing(sqlite3.connect(self.ocr_index_path.resolve().as_uri() + "?mode=ro", uri=True)) as ocr:
                if ocr.execute("SELECT 1 FROM sqlite_schema WHERE name='ocr_indexed_assets'").fetchone():
                    indexed = {row[0] for row in ocr.execute(
                        "SELECT sha256 FROM ocr_indexed_assets WHERE source_id=?", (source_id,))}
        cache = dict(self._cached_terms())
        changed = False
        for sha, relative, analyzed in rows:
            if sha in indexed or not relative or cache.get(sha, [None])[0] == analyzed:
                continue
            sidecar = Path(str(root) + ".ocr") / relative
            if not sidecar.is_file():
                continue
            lines = json.loads(sidecar.read_text(encoding="utf-8")).get("lines", [])
            words = set()
            for line in lines:
                words |= ocr_terms(line.get("text", "") if isinstance(line, dict) else str(line))
            cache[sha] = [analyzed, sorted(words)]
            changed = True
        if changed:
            staged = self.terms_path.with_suffix(".tmp")
            staged.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
            staged.replace(self.terms_path)
            with self.lock:
                self.sidecar_terms = cache
                self.terms_version += 1

    def _start_fill(self, connect, source_id):
        if not self.terms_path or source_id in self.filled:
            return
        self.filled.add(source_id)
        threading.Thread(target=self.fill_sidecar_terms, args=(connect, source_id), daemon=True).start()

    @staticmethod
    def list(db, source_id):
        models = {}
        for template_id, sha, model in db.execute("""
            SELECT s.template_id, s.sha256, s.model_id
            FROM pattern_templates t JOIN pattern_template_samples s ON s.template_id=t.id
            WHERE t.source_id=?
        """, (source_id,)):
            models.setdefault(template_id, {})[sha] = model
        removals = {row["template_id"]: row for row in db.execute("""
            SELECT r.id, r.template_id, r.sample_count, r.created_at
            FROM pattern_sample_removals r JOIN pattern_templates t ON t.id=r.template_id
            WHERE t.source_id=? AND r.restored_at IS NULL ORDER BY r.id
        """, (source_id,))}
        items = {}
        for row in db.execute("SELECT * FROM pattern_templates WHERE source_id=? ORDER BY id", (source_id,)):
            item = _template(row, models.get(row["id"], {}), removals.get(row["id"]))
            item.update(borrowNegatives=row["borrow_negatives"], discovery=row["discovery"])
            items[item["id"]] = item
        for item in items.values():
            for key, effective, default in (("borrowNegatives", "borrowEnabled", False),
                                            ("discovery", "discoveryEnabled", True)):
                current = item
                while current and current[key] is None:
                    current = items.get(current["parentId"])
                item[effective] = bool(current[key]) if current else default
        return list(items.values())

    def save(self, db, source_id, template_id, body):
        with db:
            db.execute("BEGIN IMMEDIATE")
            return self._save(db, source_id, template_id, body)

    @staticmethod
    def _require_visible_samples(db, source_id, hashes, scope, space, shield):
        if not 1 <= len(hashes) <= 500:
            raise ValueError("请选择 1 到 500 张图片作为例图")
        visible = multimodel_insights.space_filter_sql(space, "a")
        if shield:
            visible += f" AND ({multimodel_insights.visual_risk_sql('a')})=0 AND NOT ({multimodel_insights.ocr_privacy_sql('a')})"
        allowed = db.execute(f"""
            SELECT count(DISTINCT a.sha256) FROM json_each(?) x CROSS JOIN main.assets a
            WHERE a.source_id=? AND a.sha256=x.value AND a.state='active'
              AND (?='' OR instr(a.relative_path, ? || '/')=1) AND {visible}
        """, (json.dumps(hashes), source_id, scope, scope)).fetchone()[0]
        if allowed != len(set(hashes)):
            raise ValueError("选择中有已遮挡或不在当前范围的图片，未改动。请刷新后重选")

    def from_selection(self, db, source_id, name, hashes, scope, space, shield, parent=None):
        with db:
            db.execute("BEGIN IMMEDIATE")
            self._require_visible_samples(db, source_id, hashes, scope, space, shield)
            return self._save(db, source_id, None, {"name": name, "positiveShas": hashes, "parentId": parent})

    def label_batch(self, db, source_id, template_id, hashes, label, scope, space, shield, undo_version=None):
        """Only add unlabelled examples. Reject a stale selection as a unit, including on undo."""
        if label not in ("positive", "negative"):
            raise ValueError("请选择正例或负例")
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""
                SELECT positive_shas_json,negative_shas_json,updated_at FROM pattern_templates
                WHERE id=? AND source_id=?
            """, (template_id, source_id)).fetchone()
            if row is None:
                raise ValueError("当前图库里没有此相册")
            positive, negative = json.loads(row[0]), json.loads(row[1])
            wanted = set(hashes)
            target = positive if label == "positive" else negative
            self._require_visible_samples(db, source_id, hashes, scope, space, shield)
            if undo_version is not None:
                if undo_version != row[2] or not wanted.issubset(target):
                    raise ValueError("相册已有其他改动，未撤销。请刷新后查看例图")
                target[:] = [sha for sha in target if sha not in wanted]
            else:
                if wanted.intersection(positive) or wanted.intersection(negative):
                    raise ValueError("所选图片已有标注，未改动。请刷新后重选")
                target.extend(hashes)
            return self._save(db, source_id, template_id, {"positiveShas": positive, "negativeShas": negative})

    def _save(self, db, source_id, template_id, body):
        existing = {entry["id"]: entry for entry in self.list(db, source_id)}
        if template_id is not None and template_id not in existing:
            raise ValueError("当前图库里没有此相册")
        row = existing.get(template_id, {})
        parent = body.get("parentId", row.get("parentId"))
        if parent is not None and (type(parent) is not int or parent not in existing):
            raise ValueError("当前图库里没有此分组")
        if row and parent != row["parentId"]:
            ancestor = parent
            while ancestor is not None:
                if ancestor == template_id:
                    raise ValueError("不能把相册放进它自己里面")
                ancestor = existing[ancestor]["parentId"]
        name = str(body.get("name", row.get("name", ""))).strip()
        if not 1 <= len(name) <= 80:
            raise ValueError("名称要在 1 到 80 个字之间")
        positive = body.get("positiveShas", row.get("positiveShas", []))
        negative = body.get("negativeShas", row.get("negativeShas", []))
        sample = body.get("sample")
        if sample is not None:
            if not isinstance(sample, dict) or "positiveShas" in body or "negativeShas" in body:
                raise ValueError("样例操作无效")
            sha = sample.get("sha256")
            label = sample.get("label")
            if (not isinstance(sha, str) or not _DIGEST.fullmatch(sha)
                    or not isinstance(label, str) or label not in {"positive", "negative", "clear"}):
                raise ValueError("样例操作无效")
            positive = [value for value in positive if value != sha]
            negative = [value for value in negative if value != sha]
            if label == "positive":
                positive.append(sha)
            elif label == "negative":
                negative.append(sha)
        for values in (positive, negative):
            if not isinstance(values, list) or len(values) > 500 or not all(
                isinstance(sha, str) and _DIGEST.fullmatch(sha) for sha in values
            ):
                raise ValueError("正例和负例各最多 500 张")
        positive, negative = list(dict.fromkeys(positive)), list(dict.fromkeys(negative))
        if set(positive) & set(negative):
            raise ValueError("一张图不能既是正例又是负例")
        desired = {sha: label for label, values in (("positive", positive), ("negative", negative))
                   for sha in values}
        samples_changed = template_id is None or sample is not None or "positiveShas" in body or "negativeShas" in body
        pins = {item["sha256"]: item for item in db.execute(
            "SELECT sha256,label,width,height FROM pattern_template_samples WHERE template_id=?", (template_id,),
        )}
        new_pins = {}
        if samples_changed:
            missing = {item["sha256"]: item["label"] for item in row.get("missingSamples", [])}
            added = {sha for sha, label in desired.items() if sha not in pins and missing.get(sha) != label}
            new_pins = _sample_records(db, source_id, added, self.ocr_index_path, active_only=True)
            if added != new_pins.keys():
                raise ValueError("这张图还没识别完，暂时不能当例图")
        choices = body.get("anchorChoices", row.get("anchorChoices", {}))
        anchor = body.get("anchor")
        if anchor is not None:
            if not isinstance(anchor, dict) or "anchorChoices" in body or not isinstance(anchor.get("text"), str):
                raise ValueError("OCR 锚点选择无效")
            choices = {**choices, anchor["text"]: anchor.get("enabled")}
        if not isinstance(choices, dict) or len(choices) > 100 or not all(
            isinstance(word, str) and 1 <= len(word) <= 40 and (type(enabled) is bool or enabled == "always")
            for word, enabled in choices.items()
        ):
            raise ValueError("OCR 锚点选择无效")
        aspect = row.get("aspectPrior", {})
        if samples_changed:
            dimensions = {sha: (pin["width"], pin["height"]) for sha, pin in pins.items()}
            dimensions.update({sha: (record[4], record[5]) for sha, record in new_pins.items()})
            aspect = _aspect_prior(dimensions[sha] for sha in positive if sha in dimensions)
        threshold = threshold_value(body.get("threshold", row.get("threshold", 0.65)))
        encoded = [json.dumps(value, ensure_ascii=False) for value in (positive, negative, choices, aspect)]
        now = catalog.utc_now()
        if template_id is None:
            template_id = db.execute("""
                INSERT INTO pattern_templates(source_id, parent_id, name, positive_shas_json,
                    negative_shas_json, ocr_anchors_json, aspect_prior_json, threshold, created_at, updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)
            """, (source_id, parent, name, *encoded, threshold, now, now)).lastrowid
        else:
            db.execute("""UPDATE pattern_templates SET parent_id=?, name=?, positive_shas_json=?,
                          negative_shas_json=?, ocr_anchors_json=?, aspect_prior_json=?, threshold=?,
                          updated_at=? WHERE id=?""",
                       (parent, name, *encoded, threshold, now, template_id))
        for key, column in (("borrowNegatives", "borrow_negatives"), ("discovery", "discovery")):
            if key in body:
                if body[key] is not None and type(body[key]) is not bool:
                    raise ValueError("无效的分组策略")
                db.execute(f"UPDATE pattern_templates SET {column}=? WHERE id=?", (body[key], template_id))
        if samples_changed:
            db.executemany("DELETE FROM pattern_template_samples WHERE template_id=? AND sha256=?",
                           [(template_id, sha) for sha in pins.keys() - desired.keys()])
            db.executemany("UPDATE pattern_template_samples SET label=? WHERE template_id=? AND sha256=?",
                           [(desired[sha], template_id, sha) for sha, pin in pins.items()
                            if sha in desired and desired[sha] != pin["label"]])
            _insert_samples(db, template_id, desired, source_id, new_pins)
        return next(item for item in self.list(db, source_id) if item["id"] == template_id)

    def _ocr_stamp(self):
        if not self.ocr_index_path:
            return ()
        stamp = []
        for path in (self.ocr_index_path, Path(str(self.ocr_index_path) + "-wal")):
            try:
                stamp.append(path.stat().st_mtime_ns)
            except FileNotFoundError:
                stamp.append(0)
        return tuple(stamp)

    @staticmethod
    def versions(db, source_id):
        row = db.execute("""
            SELECT corpus, privacy, examples, manual FROM pattern_source_versions WHERE source_id=?
        """, (source_id,)).fetchone()
        return tuple(row) if row is not None else (0, 0, 0, 0)

    @staticmethod
    def _remember(cache, key, result, limit):
        cache[key] = result
        cache.move_to_end(key)
        if len(cache) > limit:
            cache.popitem(last=False)
        return result

    def _build_corpus(self, db, source_id):
        paths = {}
        for sha, path in db.execute(
            "SELECT sha256,relative_path FROM main.assets WHERE source_id=? AND state='active'", (source_id,),
        ):
            paths.setdefault(sha, []).append(path)
        shas, vectors, ratios = [], [], []
        for sha, dim, vector, width, height in db.execute("""
            SELECT e.sha256,e.dim,e.vector_f16,m.width,m.height
            FROM json_each(?) selected
            CROSS JOIN main.asset_embeddings e ON e.source_id=? AND e.model_id=? AND e.sha256=selected.value
            LEFT JOIN main.asset_metadata m ON e.source_id=m.source_id AND e.sha256=m.sha256
        """, (json.dumps(sorted(paths)), source_id, clipstral_index.MODEL_ID)):
            values = _normalized_vector(dim, vector)
            if values is None or (vectors and len(vectors[0]) != dim):
                continue
            shas.append(sha)
            vectors.append(values)
            ratios.append(math.log(width / height) if width and height and width > 0 and height > 0 else np.nan)
        documents = _sample_terms(db, source_id, paths, self.ocr_index_path)
        for sha, (_, words) in self._cached_terms().items():
            if sha in paths and sha not in documents and words:
                documents[sha] = set(words)
        names = {sha: set().union(*(name_terms(path) for path in found)) for sha, found in paths.items()}
        return Corpus(np.stack(vectors) if vectors else np.empty((0, 0), np.float32),
                      tuple(shas), {sha: row for row, sha in enumerate(shas)}, np.array(ratios),
                      documents, Counter(word for words in documents.values() for word in words), paths,
                      names=names, name_frequency=Counter(word for words in names.values() for word in words))

    def _refresh(self, connect, source_id):
        try:
            with closing(connect()) as db:
                db.execute("BEGIN")
                self._corpus(db, source_id, self.versions(db, source_id)[0])
        finally:
            with self.lock:
                self.refreshing.remove(source_id)

    def _corpus(self, db, source_id, version, connect=None):
        if connect is not None:
            self._start_fill(connect, source_id)
        stamp = (version, *self._ocr_stamp(), self.terms_version)
        with self.lock:
            cached = self.cache.get(source_id)
            if cached:
                self.cache.move_to_end(source_id)
                if cached[1] == stamp:
                    return cached
                if connect is not None:
                    if source_id not in self.refreshing:
                        self.refreshing.add(source_id)
                        threading.Thread(target=self._refresh, args=(connect, source_id), daemon=True).start()
                    return cached
            build_lock = self.build_locks.setdefault(source_id, threading.Lock())
        with build_lock:
            with self.lock:
                cached = self.cache.get(source_id)
                if cached and cached[1] == stamp:
                    return cached
            corpus = self._build_corpus(db, source_id)
            with self.lock:
                cached = self.cache.get(source_id)
                if cached and cached[1][0] > stamp[0]:
                    return corpus, stamp
                return self._remember(self.cache, source_id, (corpus, stamp), 3)

    @staticmethod
    def _visibility_rows(db, source_id, hashes=None, *, visual):
        ocr = multimodel_insights.ocr_privacy_sql("a")
        nsfw = multimodel_insights.space_filter_sql("nsfw", "a")
        if hashes is None:
            selection = """
                SELECT source_id, sha256, max(state='active') AS active
                FROM main.assets WHERE source_id=? GROUP BY sha256
            """
            bindings = (source_id,)
        else:
            selection = """
                SELECT a.source_id, a.sha256, max(a.state='active') AS active
                FROM json_each(?) wanted CROSS JOIN main.assets a
                WHERE a.source_id=? AND a.sha256=wanted.value GROUP BY a.sha256
            """
            bindings = (json.dumps(list(hashes)), source_id)
        return {sha: VisibilityRow(bool(active), risk, bool(ocr_flag), bool(nsfw_flag))
                for sha, active, risk, ocr_flag, nsfw_flag in db.execute(f"""
            SELECT a.sha256,a.active,{visual},{ocr},({nsfw}) FROM ({selection}) a
        """, bindings)}

    def _refresh_visibility(self, connect, source_id):
        try:
            with closing(connect()) as db:
                db.execute("BEGIN")
                self.visibility_for(db, source_id)
        finally:
            with self.visibility_lock:
                self.visibility_refreshing.remove(source_id)

    def _queue_visibility(self, connect, source_id):
        if source_id not in self.visibility_refreshing:
            self.visibility_refreshing.add(source_id)
            threading.Thread(target=self._refresh_visibility, args=(connect, source_id), daemon=True).start()

    def current_members(self, db, source_id, space, *, include_archived=False):
        """Reuse only an exact snapshot of the caller's read transaction."""
        corpus, privacy, _, manual = self.versions(db, source_id)
        visual = multimodel_insights.visual_risk_sql("a")
        stamp = (corpus, privacy, manual, sha256(visual.encode()).hexdigest())
        with self.visibility_lock:
            snapshot = self.visibility.get(source_id)
            if snapshot is None or snapshot.stamp != stamp:
                return None
            if include_archived:
                return [sha for sha, row in snapshot.rows.items() if row.fits(space)]
            return snapshot.allowed(space).copy()

    def visibility_for(self, db, source_id, connect=None, *, samples=None):
        corpus, privacy, _, manual = self.versions(db, source_id)
        visual = multimodel_insights.visual_risk_sql("a")
        stamp = (corpus, privacy, manual, sha256(visual.encode()).hexdigest())
        with self.visibility_lock:
            cached = self.visibility.get(source_id)
            if cached is not None and cached.stamp[3] != stamp[3]:
                del self.visibility[source_id]
                cached = None
            if cached is not None:
                self.visibility.move_to_end(source_id)
                if cached.stamp[:2] == stamp[:2] or (connect is not None and samples is None):
                    if cached.stamp[2] < manual:
                        hashes = [row[0] for row in db.execute("""
                            SELECT digest FROM pattern_manual_changes WHERE source_id=? AND version>?
                        """, (source_id, cached.stamp[2]))]
                        cached.patch(hashes, self._visibility_rows(db, source_id, hashes, visual=visual) if hashes else {}, manual)
                    if cached.stamp[:2] != stamp[:2]:
                        self._queue_visibility(connect, source_id)
                    return cached
            if samples is not None and connect is not None:
                self._queue_visibility(connect, source_id)
            build_lock = self.visibility_build_locks.setdefault(source_id, threading.Lock())
        if samples is not None and connect is not None:
            return Visibility(self._visibility_rows(db, source_id, samples, visual=visual), stamp)
        with build_lock:
            with self.visibility_lock:
                cached = self.visibility.get(source_id)
                if cached and cached.stamp == stamp:
                    return cached
            result = Visibility(self._visibility_rows(db, source_id, visual=visual), stamp)
            with self.visibility_lock:
                cached = self.visibility.get(source_id)
                if not cached or all(new >= old for new, old in zip(stamp[:2], cached.stamp[:2])):
                    return self._remember(self.visibility, source_id, result, 3)
                return result

    def _leaf_scores(self, corpus, scope, stamp, current, siblings, pins, template):
        selected, positives, negatives = _leaf_rows(current, siblings, pins, template)
        if not positives:
            return None
        rows = [selected[sha] for sha in positives] + [negatives[sha] for sha in sorted(negatives)]
        key = stamp, scope, current, len(positives), tuple(
            (pin["template_id"], pin["sha256"], pin["label"], pin["pinned_at"]) for pin in rows
        ), json.dumps(template["anchorChoices"], sort_keys=True)
        if key in self.scores:
            self.scores.move_to_end(key)
            return self.scores[key]
        return self._remember(self.scores, key, _score_leaf(corpus, scope, selected, positives, negatives, template), 32)

    @staticmethod
    def _pins(db, source_id, corpus):
        pins = {}
        for row in db.execute("""
            SELECT s.* FROM pattern_template_samples s
            JOIN pattern_templates t ON t.id=s.template_id
            WHERE t.source_id=? AND s.model_id=? AND s.dim=?
        """, (source_id, clipstral_index.MODEL_ID, corpus.matrix.shape[1])):
            pins.setdefault(row["template_id"], {})[row["sha256"]] = row
        return pins

    def _tree(self, db, source_id):
        return PatternTree(self.list(db, source_id))

    def move(self, db, source_id, template_id, parent):
        """Put a template (and everything under it) into another group, or at the top level."""
        with db:
            db.execute("BEGIN IMMEDIATE")
            existing = {entry["id"]: entry for entry in self.list(db, source_id)}
            if template_id not in existing:
                raise ValueError("当前图库里没有此相册")
            previous = existing[template_id]["parentId"]
            return self._save(db, source_id, template_id, {"parentId": parent}), previous

    def overlaps(self, db, source_id, template_id):
        """Group siblings that would also claim most of this template's own examples."""
        tree = self._tree(db, source_id)
        templates = tree.templates
        moved = templates[template_id]
        if template_id in tree.children or moved["parentId"] is None:
            return []
        corpus, _ = self._corpus(db, source_id, self.versions(db, source_id)[0])
        pins = self._pins(db, source_id, corpus)
        mine = [sha for sha in moved["positiveShas"] if sha in corpus.rows and sha in pins.get(template_id, {})]
        found = []
        for other in tree.siblings(template_id):
            template = templates[other]
            context = [leaf for leaf in tree.negative_sources(other) if leaf != template_id]
            selected, positives, negatives = _leaf_rows(other, context, pins, template)
            if not mine or not positives:
                continue
            scores, _ = _score_leaf(corpus, "", selected, positives, negatives, template)
            claimed = int(sum(scores[corpus.rows[sha]] >= np.float32(template["threshold"]) for sha in mine))
            if 10 * claimed >= 3 * len(mine):
                found.append(dict(id=other, name=template["name"], claimed=claimed, total=len(mine)))
        return found

    def _group_view(self, db, source_id, scope, template_id, allowed, connect, floor=0.3, limit=600):
        """Rank pictures by how much they look like the whole group, keeping those no sibling claims.

        The group model is fitted on every sibling's positives together, so it learns what the
        group has in common (a game result screen, say) rather than any one member.
        """
        corpus_version, _, examples_version, _ = self.versions(db, source_id)
        corpus, stamp = self._corpus(db, source_id, corpus_version, connect)
        tree = self._tree(db, source_id)
        templates = tree.templates
        if template_id not in templates:
            raise ValueError("当前图库里没有此相册")
        # A parent covers its own subtree. A leaf is looking for new examples
        # alongside its siblings, so keep the leaf itself out of that search.
        if not templates[template_id]["discoveryEnabled"]:
            return corpus, []
        parent_view = template_id in tree.children
        others = tree.trained_nodes(template_id) if parent_view else [
            leaf for leaf in tree.siblings(template_id) if templates[leaf]["positiveShas"]
        ]
        pins = self._pins(db, source_id, corpus) if others else {}
        claimed = np.zeros(len(corpus.shas), bool)
        positives = {}
        with self.scoring_lock:
            for leaf in others:
                scored = self._leaf_scores(corpus, scope if parent_view else "", (source_id, stamp, examples_version),
                                           leaf, tree.negative_sources(leaf), pins, templates[leaf])
                if scored is None:
                    continue
                claimed |= scored[0] >= np.float32(templates[leaf]["threshold"])
                positives.update((sha, pin) for sha, pin in pins[leaf].items() if pin["label"] == "positive")
        if not positives:
            return corpus, []
        sample = np.stack([_normalized_vector(pin["dim"], pin["vector_f16"]) for pin in positives.values()])
        likeness = _score_samples(corpus.matrix, sample, len(sample))
        keep = ~claimed & (likeness >= floor)
        if scope:
            keep &= corpus.scope(scope)[0]
        own = set(templates[template_id]["positiveShas"]) | set(templates[template_id]["negativeShas"])
        rows = [row for row in np.flatnonzero(keep) if corpus.shas[row] not in own
                and (allowed is None or corpus.shas[row] in allowed)]
        rows.sort(key=lambda row: (-likeness[row], corpus.shas[row]))
        return corpus, [(row, float(likeness[row])) for row in rows[:limit]]

    def unclaimed(self, db, source_id, scope, template_id, allowed=None, connect=None):
        """Pictures that look like the template's group but no other template in the group claims yet."""
        corpus, ranked = self._group_view(db, source_id, scope, template_id, allowed, connect)
        return [(corpus.shas[row], score) for row, score in ranked]

    def suggestions(self, db, source_id, scope, template_id, allowed=None, connect=None,
                    similar=0.8, smallest=2, limit=50):
        """Heaps of unclaimed look-alikes; each heap is likely one thing the group has no template for."""
        corpus, ranked = self._group_view(db, source_id, scope, template_id, allowed, connect, limit=400)
        heaps = []
        for row, score in ranked:
            vector = corpus.matrix[row]
            if heaps:
                closeness = np.array([heap["centre"] @ vector for heap in heaps])
                best = int(np.argmax(closeness))
                if closeness[best] >= similar:
                    heap = heaps[best]
                    heap["rows"].append(row)
                    heap["scores"].append(score)
                    heap["total"] += vector
                    heap["centre"] = heap["total"] / np.linalg.norm(heap["total"])
                    continue
            heaps.append(dict(rows=[row], scores=[score], total=vector.astype(np.float64), centre=vector.copy()))
        heaps = [heap for heap in heaps if len(heap["rows"]) >= smallest]
        heaps.sort(key=lambda heap: -len(heap["rows"]) * float(np.mean(heap["scores"])))
        result = []
        for heap in heaps[:limit]:
            order = sorted(heap["rows"], key=lambda row: -float(heap["centre"] @ corpus.matrix[row]))
            titles = Counter(title for row in order
                             if (title := name_title(corpus.paths[corpus.shas[row]][0])) is not None)
            title, count = titles.most_common(1)[0] if titles else (None, 0)
            result.append(dict(size=len(order), shas=[corpus.shas[row] for row in order],
                               title=title if 2 * count >= len(order) else None))
        return result

    def prune_plan(self, db, source_id, template_id, max_change=0.03):
        """Find positives whose removal leaves every match in the template's group unchanged."""
        started = time.monotonic()
        tree = self._tree(db, source_id)
        templates = tree.templates
        if template_id not in templates:
            raise ValueError("当前图库里没有此相册")
        if template_id in tree.children:
            raise ValueError("请在子相册里精简例图")
        corpus, _ = self._corpus(db, source_id, self.versions(db, source_id)[0])
        pins = self._pins(db, source_id, corpus)
        if not _leaf_rows(template_id, tree.negative_sources(template_id), pins, templates[template_id])[1]:
            raise ValueError("这个相册还没有可用的正例")
        group = [template_id] + [leaf for leaf in tree.siblings(template_id)
                                 if _leaf_rows(leaf, tree.negative_sources(leaf), pins, templates[leaf])[1]]
        own = {leaf: set(templates[leaf]["negativeShas"]) for leaf in group}

        def real_matches(removed):
            local = {**pins, template_id: {sha: pin for sha, pin in pins.get(template_id, {}).items()
                                           if sha not in removed}}
            result = {}
            for leaf in group:
                template = templates[leaf]
                if leaf == template_id:
                    template = {**template, "positiveShas": [sha for sha in template["positiveShas"]
                                                             if sha not in removed]}
                selected, positives, negatives = _leaf_rows(leaf, tree.negative_sources(leaf), local, template)
                if not positives:
                    result[leaf] = frozenset()
                    continue
                scores, _ = _score_leaf(corpus, "", selected, positives, negatives, template)
                result[leaf] = frozenset(corpus.shas[i] for i in np.flatnonzero(
                    scores >= np.float32(template["threshold"])))
            return result

        models = {leaf: _RidgeModel(leaf, tree.negative_sources(leaf), pins, templates[leaf]) for leaf in group}
        floor = max(0.0, min(float(model.threshold) for model in models.values()) - 0.05)
        keep = np.zeros(len(corpus.shas), bool)
        for model in models.values():
            keep |= model.raw_scores(corpus.matrix) >= floor
            keep[[corpus.rows[sha] for sha in model.shas if sha in corpus.rows]] = True
        evaluated = np.flatnonzero(keep)
        positions = {corpus.shas[row]: index for index, row in enumerate(evaluated)}
        for model in models.values():
            model.prepare(corpus.matrix[evaluated], positions)

        target = models[template_id]
        removed = []
        while len(target.positives) > 2:
            best = None
            for sha in target.redundant(_PRUNE_CANDIDATES):
                trial = {}
                drift = 0.0
                for leaf, model in models.items():
                    if leaf == template_id or (sha in model.negatives and sha not in own[leaf]):
                        trial[leaf] = model.without(sha)
                        changed, moved = model.compare(*trial[leaf][3:])
                    else:
                        changed, moved = model.compare(model.scores, model.positive_rows, model.negative_rows)
                    drift = max(drift, moved)
                    if changed or drift > max_change:
                        break
                else:
                    if best is None or drift < best[0]:
                        best = drift, sha, trial
            if best is None:
                break
            for leaf, state in best[2].items():
                models[leaf].apply(best[1], state)
            removed.append(best[1])

        baseline = real_matches(set())
        while removed and real_matches(set(removed)) != baseline:
            removed.pop()
        kept = [sha for sha in templates[template_id]["positiveShas"]
                if sha not in removed and sha in pins.get(template_id, {})]
        kept_vectors = np.stack([_normalized_vector(pins[template_id][sha]["dim"], pins[template_id][sha]["vector_f16"])
                                 for sha in kept]) if kept else np.empty((0, corpus.matrix.shape[1]), np.float32)
        pairs = []
        for sha in removed:
            pin = pins[template_id][sha]
            similarity = kept_vectors @ _normalized_vector(pin["dim"], pin["vector_f16"])
            closest = int(np.argmax(similarity))
            pairs.append(dict(sha256=sha, path=pin["origin_relative_path"], keep=kept[closest],
                              keepPath=pins[template_id][kept[closest]]["origin_relative_path"],
                              similarity=round(float(similarity[closest]), 3)))
        return dict(
            removable=pairs,
            positives=len(templates[template_id]["positiveShas"]),
            group=[dict(id=leaf, name=templates[leaf]["name"], matches=len(baseline[leaf])) for leaf in group],
            maxChange=round(max((model.drift() for model in models.values()), default=0.0), 4),
            seconds=round(time.monotonic() - started, 2),
        )

    def prune(self, db, source_id, template_id, hashes):
        with db:
            db.execute("BEGIN IMMEDIATE")
            existing = {entry["id"]: entry for entry in self.list(db, source_id)}
            if template_id not in existing:
                raise ValueError("当前图库里没有此相册")
            positives = existing[template_id]["positiveShas"]
            if not isinstance(hashes, list) or not hashes or not set(hashes) <= set(positives):
                raise ValueError("只能去掉这个相册现有的正例")
            removed = set(hashes)
            remaining = [sha for sha in positives if sha not in removed]
            if len(remaining) < 2:
                raise ValueError("每个相册至少保留 2 张正例")
            rows = db.execute(f"""
                SELECT * FROM pattern_template_samples WHERE template_id=? AND sha256 IN ({",".join("?" * len(removed))})
            """, (template_id, *removed)).fetchall()
            if len(rows) != len(removed):
                raise ValueError("有例图缺少图片识别结果，不能精简")
            saved = [{**dict(row), "vector_f16": base64.b64encode(row["vector_f16"]).decode()} for row in rows]
            removal = db.execute("""
                INSERT INTO pattern_sample_removals(template_id, positives_before_json, samples_json,
                    sample_count, created_at)
                VALUES(?,?,?,?,?)
            """, (template_id, json.dumps(positives), json.dumps(saved), len(saved), catalog.utc_now())).lastrowid
            return self._save(db, source_id, template_id, {"positiveShas": remaining}), removal

    def restore_pruned(self, db, source_id, template_id, removal_id):
        with db:
            db.execute("BEGIN IMMEDIATE")
            record = db.execute("""
                SELECT r.* FROM pattern_sample_removals r JOIN pattern_templates t ON t.id=r.template_id
                WHERE r.id=? AND r.template_id=? AND t.source_id=? AND r.restored_at IS NULL
            """, (removal_id, template_id, source_id)).fetchone()
            if record is None:
                raise ValueError("这次精简已经恢复过了")
            template = next(entry for entry in self.list(db, source_id) if entry["id"] == template_id)
            taken = set(template["positiveShas"]) | set(template["negativeShas"])
            returning = [sample for sample in json.loads(record["samples_json"]) if sample["sha256"] not in taken]
            db.executemany("""
                INSERT INTO pattern_template_samples(template_id, sha256, label, model_id, dim, vector_f16,
                    ocr_terms_json, width, height, origin_source_id, origin_relative_path, pinned_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """, [(template_id, sample["sha256"], "positive", sample["model_id"], sample["dim"],
                   base64.b64decode(sample["vector_f16"]), sample["ocr_terms_json"], sample["width"],
                   sample["height"], sample["origin_source_id"], sample["origin_relative_path"],
                   sample["pinned_at"]) for sample in returning])
            back = {sample["sha256"] for sample in returning}
            before = json.loads(record["positives_before_json"])
            current = set(template["positiveShas"])
            ordered = [sha for sha in before if sha in current or sha in back]
            ordered += [sha for sha in template["positiveShas"] if sha not in set(ordered)]
            db.execute("UPDATE pattern_sample_removals SET restored_at=? WHERE id=?",
                       (catalog.utc_now(), removal_id))
            return self._save(db, source_id, template_id, {"positiveShas": ordered})

    def _standalone_filter(self, db, source_id, space, visibility=None, connect=None):
        # Gallery cards fold a Live Photo clip into the still unless the clip
        # needs separate privacy handling. Pairing can change without re-embedding.
        clips = [row[0] for row in db.execute(
            "SELECT video_sha256 FROM main.live_photo_pairs WHERE source_id=?", (source_id,))]
        if space == "all" and not clips:
            return None, frozenset(), None
        if visibility is None:
            visibility = self.visibility_for(db, source_id, connect)
        with self.visibility_lock:
            folded = frozenset(sha for sha in clips if sha in visibility.rows and not visibility.rows[sha].nsfw)
            allowed = None if space == "all" else visibility.allowed(space).copy()
            return allowed, folded, visibility.stamp

    def ranked(self, db, source_id, scope, template_id, space="all", *, defaults=False, connect=None, visibility=None):
        corpus_version, _, examples_version, _ = self.versions(db, source_id)
        corpus, stamp = self._corpus(db, source_id, corpus_version, connect)
        key = source_id, scope, template_id, space, defaults, stamp, examples_version
        allowed, folded, visibility_stamp = self._standalone_filter(db, source_id, space, visibility, connect)
        key += (folded, visibility_stamp)
        with self.scoring_lock:
            result = self.rankings.get(key)
            if result is not None:
                self.rankings.move_to_end(key)
                return result, stamp
            tree = self._tree(db, source_id)
            leaves = tree.trained_nodes(template_id)
            pins = self._pins(db, source_id, corpus) if leaves else {}
            combined = np.full(len(corpus.shas), -1, dtype=np.float32)
            anchors = dict(clues=[], lifted=0, dropped=0)
            for current in leaves:
                template = tree.templates[current]
                scored = self._leaf_scores(corpus, scope, (source_id, stamp, examples_version),
                                           current, tree.negative_sources(current), pins, template)
                if scored is None:
                    continue
                scores, chips = scored
                if current == template_id:
                    anchors = chips
                if defaults:
                    scores = np.where(scores >= np.float32(template["threshold"]), scores, -1)
                np.maximum(combined, scores, out=combined)
            items = tuple(sorted(
                ((corpus.shas[i], float(combined[i])) for i in np.flatnonzero(combined >= 0)
                 if corpus.shas[i] not in folded and (allowed is None or corpus.shas[i] in allowed)),
                key=lambda item: (-item[1], item[0]),
            ))
            result = Ranking(items, tuple(-score for _, score in items), anchors)
            return self._remember(self.rankings, key, result, 48), stamp

    def match(self, db, source_id, scope, template_id, threshold=None, space="all"):
        threshold = None if threshold is None else threshold_value(threshold)
        ranking, _ = self.ranked(db, source_id, scope, template_id, space, defaults=threshold is None)
        return list(ranking.above(threshold or 0)), ranking.anchors

    def combined_shas(self, db, source_id, scope, conditions, space, existing=None, *, any_of=False, exclude=()):
        """Combine leaf masks on a shared vector index. Unindexed assets never match NOT."""
        event = None if existing is None else set(existing)
        if len(conditions) == 1 and not exclude:
            matches, _ = self.match(db, source_id, scope, *conditions[0], space)
            return sorted(sha for sha, _ in matches if event is None or sha in event)

        version, _, examples, _ = self.versions(db, source_id)
        corpus, stamp = self._corpus(db, source_id, version)
        tree = self._tree(db, source_id)
        pins = self._pins(db, source_id, corpus)
        key = (source_id, stamp, examples)

        def membership(root, threshold, *, excluding=False):
            leaves = tree.trained_nodes(root)
            hits = np.zeros(len(corpus.shas), dtype=bool)
            limit = None if threshold is None else threshold_value(threshold)
            for leaf in leaves:
                template = tree.templates[leaf]
                scored = self._leaf_scores(corpus, scope, key, leaf, tree.negative_sources(leaf), pins, template)
                if scored is None:
                    if excluding:
                        raise ValueError("排除条件有失效的正例，请先更新例图")
                    continue
                cutoff = template["threshold"] if limit is None else limit
                hits |= scored[0] >= np.float32(cutoff)
            if excluding and not leaves:
                raise ValueError("排除条件没有可用的正例，请先添加例图")
            return hits

        with self.scoring_lock:
            selected = np.full(len(corpus.shas), not any_of, dtype=bool)
            combine = np.logical_or if any_of else np.logical_and
            for root, threshold in conditions:
                combine(selected, membership(root, threshold), out=selected)
            for root in exclude:
                selected &= ~membership(root, None, excluding=True)
        allowed, folded, _ = self._standalone_filter(db, source_id, space)
        hashes = (corpus.shas[i] for i in np.flatnonzero(selected))
        return [sha for sha in hashes if sha not in folded and (allowed is None or sha in allowed)
                and (event is None or sha in event)]

    def warm(self, db, source_id, connect=None):
        version = self.versions(db, source_id)[0]
        return self._corpus(db, source_id, version, connect)[1]

    @staticmethod
    def candidates(db, source_id, space, search, offset, limit):
        predicate = multimodel_insights.space_filter_sql(space, "a")
        return [row[0] for row in db.execute(f"""
            SELECT a.sha256 FROM assets a JOIN asset_embeddings e
              ON e.source_id=a.source_id AND e.sha256=a.sha256
            WHERE a.source_id=? AND a.state='active' AND e.model_id=? AND {predicate}
              AND (?='' OR instr(lower(a.relative_path),lower(?)) > 0 OR instr(a.sha256,?) > 0)
            GROUP BY a.sha256 ORDER BY max(a.mtime_ns) DESC,a.sha256 LIMIT ? OFFSET ?
        """, (source_id, clipstral_index.MODEL_ID, search, search, search, limit, offset))]
