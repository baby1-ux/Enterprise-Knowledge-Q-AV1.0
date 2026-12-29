"""本地微调 HFL RBT3。输入目录含 rbt3/ 和 dataset/，不访问线上服务。"""

import argparse
import csv
import hashlib
import json
import random
from pathlib import Path

import msgpack
import numpy as np
import onnxruntime as ort
import torch
from transformers import BertConfig, BertForSequenceClassification, BertTokenizerFast

LABELS = ["general", "direct", "hyde", "subqueries", "step_back"]
MAX_LENGTH = 96
SEED = 4239
WEIGHT_SHA = "61171bca62daefbca3949cb811e5534b243f254d3dff76e0a7ed6ce1311868c7"


def load_encoder(root):
    # 固定 hfl/rbt3 版本 0aa0527ff4170f29e1dfd3eb6ef60dc67e1bf75c，读取公开 Flax 权重。
    raw = (root / "flax_model.msgpack").read_bytes()
    if hashlib.sha256(raw).hexdigest() != WEIGHT_SHA:
        raise ValueError("RBT3 权重校验失败")
    values = msgpack.unpackb(raw)["bert"]
    config = BertConfig.from_json_file(str(root / "config.json"))
    config.num_labels = len(LABELS)
    config._attn_implementation = "eager"
    net = BertForSequenceClassification(config)
    # 预训练掩码模型没有 pooler，保留新初始化的池化层和分类头。
    for name, param in net.bert.named_parameters():
        if name.startswith("pooler."):
            continue
        path = name.split(".")
        if path[-1] == "weight":
            path[-1] = "scale" if "LayerNorm" in path else "embedding" if path[0] == "embeddings" else "kernel"
        value = values
        for key in path:
            value = value[key]
        shape, dtype, buffer = msgpack.unpackb(value.data)
        tensor = torch.from_numpy(np.frombuffer(buffer, dtype=dtype).reshape(shape).copy())
        if path[-1] == "kernel":
            tensor = tensor.T
        if tensor.shape != param.shape:
            raise ValueError(name)
        with torch.no_grad():
            param.copy_(tensor)
    return net


def read_set(path, tokenizer):
    with path.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    texts = [row["question"].strip() for row in rows]
    labels = torch.tensor([LABELS.index(row["label"]) for row in rows])
    inputs = tokenizer(texts, padding=True, truncation=True, max_length=MAX_LENGTH, return_tensors="pt")
    return texts, labels, inputs


def metrics(logits, y):
    pred = logits.argmax(1)
    cm = torch.bincount(y * 5 + pred, minlength=25).view(5, 5)
    f1 = 2 * cm.diag() / (cm.sum(0) + cm.sum(1)).clamp_min(1)
    return {"accuracy": (pred == y).float().mean().item(), "macro_f1": f1.mean().item(),
            "per_class_f1": dict(zip(LABELS, f1.tolist())), "confusion_matrix": cm.tolist()}


def calibrate(logits, labels):
    # 仅用验证集温度缩放。选择准确率达到 95%、覆盖最多的阈值。
    temperature = min([i / 10 for i in range(5, 41)],
                      key=lambda t: torch.nn.functional.cross_entropy(logits / t, labels).item())
    confidence, pred = (logits / temperature).softmax(1).max(1)
    for pct in range(80, 100):
        mask = confidence >= pct / 100
        if mask.sum() >= 20 and (pred[mask] == labels[mask]).sum() >= 0.95 * mask.sum():
            return temperature, pct / 100
    return temperature, 1.0


class Inference(torch.nn.Module):
    def __init__(self, net):
        super().__init__()
        self.net = net

    def forward(self, input_ids, attention_mask):
        return self.net(input_ids=input_ids, attention_mask=attention_mask).logits


def main(root):
    random.seed(SEED)
    torch.manual_seed(SEED)
    torch.set_num_threads(4)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    src, data, out = root / "rbt3", root / "dataset", root / "model"
    out.mkdir(exist_ok=True)
    tokenizer = BertTokenizerFast(vocab_file=str(src / "vocab.txt"), do_lower_case=True)
    train, val, test = [read_set(data / f"{name}.csv", tokenizer)
                        for name in ("train", "validation", "test")]
    texts = train[0] + val[0] + test[0]
    if len(texts) != len(set(texts)):
        raise ValueError("数据集包含重复问题")
    net = load_encoder(src).to(device)
    print(device, "parameters", sum(p.numel() for p in net.parameters()), flush=True)
    optim = torch.optim.AdamW([
        {"params": net.bert.embeddings.parameters(), "lr": 1e-5},
        {"params": net.bert.encoder.parameters(), "lr": 3e-5},
        {"params": net.bert.pooler.parameters(), "lr": 1e-4},
        {"params": net.classifier.parameters(), "lr": 2e-4},
    ])
    best, history = -1, []
    for epoch in range(1, 7):
        net.train()
        losses = []
        for ids in torch.randperm(len(train[0])).split(32):
            optim.zero_grad(set_to_none=True)
            batch = {k: v[ids].to(device) for k, v in train[2].items()}
            loss = net(**batch, labels=train[1][ids].to(device)).loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
            optim.step()
            losses.append(loss.item())
        net.eval()
        with torch.no_grad():
            logits = net(**{k: v.to(device) for k, v in val[2].items()}).logits.cpu()
        score = metrics(logits, val[1])["macro_f1"]
        history.append({"epoch": epoch, "loss": float(np.mean(losses)), "validation_macro_f1": score})
        print(history[-1], flush=True)
        if score > best:
            state = {k: v.detach().cpu().clone() for k, v in net.state_dict().items()}
            best, best_epoch, best_logits = score, epoch, logits
    temperature, threshold = calibrate(best_logits, val[1])
    net.cpu().load_state_dict(state)
    net.eval()
    inputs = ["input_ids", "attention_mask"]
    file = out / "intent.onnx"
    torch.onnx.export(Inference(net).eval(), tuple(val[2][k][:1] for k in inputs), str(file),
                      input_names=inputs, output_names=["logits"], opset_version=17,
                      dynamic_axes={**{k: {0: "batch", 1: "sequence"} for k in inputs}, "logits": {0: "batch"}})
    tokenizer.backend_tokenizer.no_padding()
    tokenizer.backend_tokenizer.no_truncation()
    tokenizer.backend_tokenizer.save(str(out / "tokenizer.json"))
    settings = {"labels": LABELS, "max_length": MAX_LENGTH, "temperature": temperature, "threshold": threshold}
    ort_model = ort.InferenceSession(str(file), providers=["CPUExecutionProvider"])
    logits = torch.from_numpy(ort_model.run(None, {k: test[2][k].numpy() for k in inputs})[0])
    with torch.no_grad():
        torch.testing.assert_close(logits, net(**test[2]).logits, atol=1e-4, rtol=1e-4)
    confidence, pred = (logits / temperature).softmax(1).max(1)
    accept = confidence >= threshold
    report = dict(settings, seed=SEED, best_epoch=best_epoch, epochs=history,
                  validation=metrics(best_logits, val[1]), test=metrics(logits, test[1]),
                  test_count=len(pred), accepted=int(accept.sum()), fallback=int((~accept).sum()),
                  accepted_correct=int(((pred == test[1]) & accept).sum()))
    with (root / "predictions.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["question", "label", "prediction", "confidence", "fallback"])
        for i, text in enumerate(test[0]):
            writer.writerow([text, LABELS[test[1][i]], LABELS[pred[i]], float(confidence[i]), not bool(accept[i])])
    (root / "metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out / "config.json").write_text(json.dumps(settings, indent=2), encoding="utf-8")
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    main(parser.parse_args().root)
