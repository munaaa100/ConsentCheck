"""Fine-tuning the encoder as a multi-label sentence classifier for the DPDP checklist items.

Runs as a Kaggle notebook with a GPU; "# %%" lines mark the notebook cells. Training has two phases: transfer
examples first (only the items a source can speak to count in the loss), then gold train sentences. With gold data,
thresholds are tuned on dev and test predictions are written only when test.jsonl is supplied. Without gold data
(the transfer-only run), 5% of transfer sites are held out and scored instead. Several configurations can run in one
session (ABLATIONS), so they share the same data and seeds."""


# %% [markdown]
# ## 1. Settings

# %%
import glob
import json
import os
import random
import zlib

import numpy as np
import torch
from torch.utils.data import DataLoader
from transformers import AutoModelForSequenceClassification, AutoTokenizer, get_linear_schedule_with_warmup

ITEMS = ["D01", "D02", "D03", "D04", "D05", "D06", "D07", "D08", "D09", "D11", "D12", "D13", "D15", "D16",
         "X1", "X2", "X3"]
SEED = 2026
MAXLEN = 256
ABLATIONS = True  # with gold data, also train without pre-training, without transfer, and transfer only
DEV = torch.device("cuda" if torch.cuda.is_available() else "cpu")


# %% [markdown]
# ## 2. GPU check

# %%
if not torch.cuda.is_available():
    raise SystemExit("No GPU in this session. Turn on a GPU accelerator (it needs a phone-verified Kaggle account).")


# %% [markdown]
# ## 3. Finding and reading the inputs

# %%
def local_base():
    """The base encoder attached as a Kaggle model, so the run needs no internet."""
    for cfg in sorted(glob.glob("/kaggle/input/**/config.json", recursive=True)):
        d = os.path.dirname(cfg)
        if "encoder-dapt" in d or not os.path.exists(os.path.join(d, "tokenizer.json")):
            continue
        if json.load(open(cfg)).get("model_type") == "modernbert":
            return d
    return "answerdotai/ModernBERT-base"


def find(name):
    hits = glob.glob(f"/kaggle/input/**/{name}", recursive=True)
    return hits[0] if hits else None


def load(name):
    p = find(name)
    return [json.loads(line) for line in open(p, encoding="utf-8") if line.strip()] if p else []


def text_of(r):
    h = r.get("heading", "")
    return f"{h}: {r['text']}" if h else r["text"]


def encode(rows, tok, masked):
    enc = tok([text_of(r) for r in rows], truncation=True, max_length=MAXLEN)
    out = []
    for i, r in enumerate(rows):
        y = [1.0 if it in r["labels"] else 0.0 for it in ITEMS]
        m = [1.0 if (not masked or it in r["mask"]) else 0.0 for it in ITEMS]
        out.append({"input_ids": enc["input_ids"][i], "y": y, "m": m})
    return out


def collate(batch, pad):
    n = max(len(b["input_ids"]) for b in batch)
    ids = torch.full((len(batch), n), pad)
    att = torch.zeros((len(batch), n), dtype=torch.long)
    for i, b in enumerate(batch):
        ids[i, : len(b["input_ids"])] = torch.tensor(b["input_ids"])
        att[i, : len(b["input_ids"])] = 1
    return ids, att, torch.tensor([b["y"] for b in batch]), torch.tensor([b["m"] for b in batch])


# %% [markdown]
# ## 4. Training and scoring

# %%
def train(model, data, tok, epochs, lr, pos_weight, bs=32):
    if not data:
        return
    dl = DataLoader(data, batch_size=bs, shuffle=True, collate_fn=lambda b: collate(b, tok.pad_token_id),
                    generator=torch.Generator().manual_seed(SEED))
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=0.01)
    steps = epochs * len(dl)
    sch = get_linear_schedule_with_warmup(opt, int(0.06 * steps), steps)
    scaler = torch.amp.GradScaler()
    pw = torch.tensor(pos_weight, device=DEV)
    model.train()
    for ep in range(epochs):
        total = 0.0
        for ids, att, y, m in dl:
            ids, att, y, m = ids.to(DEV), att.to(DEV), y.to(DEV), m.to(DEV)
            with torch.autocast("cuda", dtype=torch.float16):
                logits = model(input_ids=ids, attention_mask=att).logits.float()
            loss = torch.nn.functional.binary_cross_entropy_with_logits(logits, y, pos_weight=pw, reduction="none")
            loss = (loss * m).sum() / m.sum().clamp(min=1)
            opt.zero_grad()
            scaler.scale(loss).backward()
            scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(opt)
            scaler.update()
            sch.step()
            total += loss.item()
        print(f"  epoch {ep + 1}/{epochs} loss {total / len(dl):.4f}")


@torch.no_grad()
def probs(model, data, tok):
    model.eval()
    dl = DataLoader(data, batch_size=64, collate_fn=lambda b: collate(b, tok.pad_token_id))
    out = []
    for ids, att, _, _ in dl:
        with torch.autocast("cuda", dtype=torch.float16):
            out.append(torch.sigmoid(model(input_ids=ids.to(DEV), attention_mask=att.to(DEV)).logits.float()).cpu())
    return torch.cat(out).numpy() if out else np.zeros((0, len(ITEMS)))


def f1(y, p):
    tp = float((y & p).sum()); fp = float((~y & p).sum()); fn = float((y & ~p).sum())
    return 2 * tp / (2 * tp + fp + fn) if tp else 0.0


def thresholds(y, pr):
    """Per item, the threshold that maximises dev F1; items with no dev positive keep the global best."""
    grid = np.arange(0.05, 0.96, 0.05)
    yb = y.astype(bool)
    glob_t = max(grid, key=lambda t: f1(yb, pr >= t))
    out = []
    for j in range(len(ITEMS)):
        if yb[:, j].sum() == 0:
            out.append(float(glob_t))
        else:
            out.append(float(max(grid, key=lambda t: f1(yb[:, j], pr[:, j] >= t))))
    return out, float(glob_t)


# %% [markdown]
# ## 5. One configuration from start to end

# %%
def write_preds(path, rows, pr, th):
    with open(path, "w", encoding="utf-8") as fh:
        for r, p in zip(rows, pr):
            labels = [it for j, it in enumerate(ITEMS) if p[j] >= th[j]]
            fh.write(json.dumps({"doc_id": r["doc_id"], "seg_id": r["seg_id"], "labels": labels}) + "\n")


def run(name, base, use_transfer, use_gold, transfer, gtrain, gdev, gtest):
    print(f"=== {name}: base={base} transfer={use_transfer} gold={use_gold}")
    random.seed(SEED); np.random.seed(SEED); torch.manual_seed(SEED)
    tok = AutoTokenizer.from_pretrained(base)
    model = AutoModelForSequenceClassification.from_pretrained(
        base, num_labels=len(ITEMS), problem_type="multi_label_classification").to(DEV)
    if use_transfer:
        # without gold dev data, 5% of transfer sites are held out to check the model; never train on them
        train_rows = transfer if gdev else [r for r in transfer if zlib.crc32(r["site"].encode()) % 20 != 0]
        tr = encode(train_rows, tok, masked=True)
        train(model, tr, tok, epochs=2, lr=3e-5, pos_weight=[2.0] * len(ITEMS))
    if use_gold:
        ys = np.array([[it in r["labels"] for it in ITEMS] for r in gtrain], dtype=float)
        pos = ys.sum(0)
        pw = [float(min(10.0, max(1.0, (len(ys) - p) / max(p, 1.0) / 4))) for p in pos]
        train(model, encode(gtrain, tok, masked=False), tok, epochs=8, lr=2e-5, pos_weight=pw, bs=16)
    if not gdev:
        hold = [r for r in transfer if zlib.crc32(r["site"].encode()) % 20 == 0][:3000]
        ph = probs(model, encode(hold, tok, masked=True), tok)
        yh = np.array([[it in r["labels"] for it in ITEMS] for r in hold], dtype=bool)
        mh = np.array([[it in r["mask"] for it in ITEMS] for r in hold], dtype=bool)
        score = f1(yh & mh, (ph >= 0.5) & mh)
        print(f"  no gold dev; transfer hold-out micro F1 at 0.5: {score:.3f} on {len(hold)}")
        os.makedirs(f"/kaggle/working/{name}", exist_ok=True)
        per_item = {it: round(f1(yh[:, j] & mh[:, j], (ph[:, j] >= 0.5) & mh[:, j]), 3)
                    for j, it in enumerate(ITEMS) if mh[:, j].any()}
        json.dump({"base": base, "train_rows": len(train_rows) if use_transfer else 0, "holdout_rows": len(hold),
                   "holdout_micro_f1_at_0.5": round(score, 3), "holdout_f1_per_item": per_item, "seed": SEED},
                  open(f"/kaggle/working/{name}/metrics.json", "w"), indent=2)
        if SAVE == name:
            model.save_pretrained(f"/kaggle/working/{name}/model")
            tok.save_pretrained(f"/kaggle/working/{name}/model")
        return
    dev_data = encode(gdev, tok, masked=False)
    pd_ = probs(model, dev_data, tok)
    ydev = np.array([[it in r["labels"] for it in ITEMS] for r in gdev])
    th, gt = thresholds(ydev, pd_)
    os.makedirs(f"/kaggle/working/{name}", exist_ok=True)
    write_preds(f"/kaggle/working/{name}/dev_pred.jsonl", gdev, pd_, th)
    json.dump({"items": ITEMS, "thresholds": th, "global_threshold": gt, "base": base,
               "transfer": use_transfer, "gold": use_gold, "maxlen": MAXLEN, "seed": SEED},
              open(f"/kaggle/working/{name}/config.json", "w"), indent=2)
    dev_f1 = f1(ydev.astype(bool), pd_ >= np.array(th))
    print(f"  dev micro F1 {dev_f1:.3f} (tuned on dev, optimistic)")
    if gtest:
        write_preds(f"/kaggle/working/{name}/test_pred.jsonl", gtest, probs(model, encode(gtest, tok, False), tok), th)
        print("  test predictions written")
    if SAVE == name:
        model.save_pretrained(f"/kaggle/working/{name}/model")
        tok.save_pretrained(f"/kaggle/working/{name}/model")
    del model
    torch.cuda.empty_cache()


# %% [markdown]
# ## 6. Load the data

# %%
transfer = load("transfer.jsonl")
gtrain, gdev, gtest = load("train.jsonl"), load("dev.jsonl"), load("test.jsonl")
dapt = next(iter(glob.glob("/kaggle/input/**/encoder-dapt/config.json", recursive=True)), None)
dapt = os.path.dirname(dapt) if dapt else None
base = local_base()
print(f"transfer {len(transfer)}, gold train {len(gtrain)}, dev {len(gdev)}, test {len(gtest)}; dapt={dapt}")
SAVE = "full" if gtrain else "transfer_only"  # the configuration whose model is kept


# %% [markdown]
# ## 7. Train

# %%
configs = [("full", dapt or base, True, True)] if gtrain else [("transfer_only", dapt or base, True, False)]
if ABLATIONS and gtrain:
    configs += [("no_dapt", base, True, True), ("no_transfer", dapt or base, False, True),
                ("transfer_only", dapt or base, True, False)]
for name, b, t, g in configs:
    run(name, b, t, g, transfer, gtrain, gdev, gtest)


# %% [markdown]
# ## 8. Results

# %%
for p in sorted(glob.glob('/kaggle/working/*/metrics.json') + glob.glob('/kaggle/working/*/config.json')):
    print(p)
    print(open(p).read())
