"""本地 RBT3 五分类。仅加载本地 ONNX 和分词表，运行时不下载模型。"""

import json
import math
from functools import lru_cache
from pathlib import Path

import numpy as np

from ..core.logging import get_logger

logger = get_logger("intent_bert")
LABELS = ("general", "direct", "hyde", "subqueries", "step_back")


@lru_cache(maxsize=1)
def _load(directory: Path):
    try:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        cfg = json.loads((directory / "config.json").read_text(encoding="utf-8"))
        if (tuple(cfg["labels"]) != LABELS or not 0 < cfg["threshold"] <= 1
                or not 0 < cfg["temperature"] <= 10 or not 2 < cfg["max_length"] <= 512):
            raise ValueError("意图模型参数不匹配")
        tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        tokenizer.no_padding()
        tokenizer.no_truncation()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        session = ort.InferenceSession(str(directory / "intent.onnx"), options, providers=["CPUExecutionProvider"])
        return tokenizer, session, cfg
    except Exception as exc:
        logger.warning("本地意图分类器加载失败，改用模型规划：%s", exc)
        return None


def predict(directory: Path, question: str, trace: dict) -> str | None:
    loaded = _load(directory)
    if loaded is None:
        trace["fallback"] = "unavailable"
        return None
    tokenizer, session, cfg = loaded
    try:
        ids = tokenizer.encode(question).ids
        if len(ids) > cfg["max_length"]:
            trace["fallback"] = "too_long"
            return None
        inputs = np.asarray([ids], dtype=np.int64)
        logits = session.run(["logits"], {"input_ids": inputs, "attention_mask": np.ones_like(inputs)})[0][0]
        if logits.shape != (len(LABELS),) or not np.isfinite(logits).all():
            raise ValueError("无效的分类结果")
        weights = np.exp((logits - logits.max()) / cfg["temperature"])
        confidence = float(weights.max() / weights.sum())
        if not math.isfinite(confidence):
            raise ValueError("无效的置信度")
        label = LABELS[int(logits.argmax())]
        trace.update(bert_label=label, confidence=round(confidence, 5), threshold=cfg["threshold"])
        if confidence < cfg["threshold"]:
            trace["fallback"] = "low_confidence"
            return None
        return label
    except Exception as exc:
        logger.warning("本地意图推理失败，改用模型规划：%s", type(exc).__name__)
        trace["fallback"] = "unavailable"
        return None
