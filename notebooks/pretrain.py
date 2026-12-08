"""Domain-adaptive pre-training of the encoder on Indian privacy policies (masked language modelling).

Runs as a Kaggle notebook with a GPU; "# %%" lines mark the notebook cells.
Input: a dataset holding corpus.jsonl (one policy per line: site, text).
Output in /kaggle/working: the adapted encoder and metrics.json with held-out loss before and after."""


# %% [markdown]
# ## 1. Settings

# %%
import glob
import json
import math
import os
import random

import torch
from transformers import (AutoModelForMaskedLM, AutoTokenizer, DataCollatorForLanguageModeling, Trainer,
                          TrainingArguments)

BLOCK = 512
EPOCHS = 2.0
OUT = "/kaggle/working/encoder-dapt"
SEED = 2026


# %% [markdown]
# ## 2. GPU check

# %%
if not torch.cuda.is_available():
    raise SystemExit("No GPU in this session. Turn on a GPU accelerator (it needs a phone-verified Kaggle account).")


# %% [markdown]
# ## 3. Inputs: the base model and the corpus, with 5% of sites held out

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

BASE = local_base()
random.seed(SEED)
torch.manual_seed(SEED)

path = glob.glob("/kaggle/input/**/corpus.jsonl", recursive=True)[0]
docs = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
sites = sorted({d["site"] for d in docs})
random.shuffle(sites)
held = set(sites[: max(1, len(sites) // 20)])
train_docs = [d for d in docs if d["site"] not in held]
eval_docs = [d for d in docs if d["site"] in held]
print(f"{len(docs)} texts from {len(sites)} sites; {len(eval_docs)} held out from {len(held)} sites")


# %% [markdown]
# ## 4. Blocks of 512 tokens

# %%
tok = AutoTokenizer.from_pretrained(BASE)


def blocks(texts):
    ids = []
    for t in texts:
        ids.extend(tok(t, add_special_tokens=False)["input_ids"] + [tok.sep_token_id])
    usable = BLOCK - 2
    out = []
    for i in range(0, len(ids) - usable + 1, usable):
        out.append({"input_ids": [tok.cls_token_id] + ids[i:i + usable] + [tok.sep_token_id]})
    return out


train_set = blocks(d["text"] for d in train_docs)
eval_set = blocks(d["text"] for d in eval_docs)
print(f"{len(train_set)} training blocks, {len(eval_set)} held-out blocks of {BLOCK} tokens")


# %% [markdown]
# ## 5. Train, and measure held-out loss before and after

# %%
model = AutoModelForMaskedLM.from_pretrained(BASE)
collator = DataCollatorForLanguageModeling(tok, mlm_probability=0.3, seed=SEED)
steps = math.ceil(len(train_set) / (8 * 4)) * EPOCHS  # batch 8, accumulation 4
args = TrainingArguments(
    output_dir="/kaggle/working/ckpt", per_device_train_batch_size=8, per_device_eval_batch_size=16,
    gradient_accumulation_steps=4, learning_rate=5e-5, warmup_steps=int(0.06 * steps), weight_decay=0.01,
    num_train_epochs=EPOCHS, fp16=True, logging_steps=25, eval_strategy="epoch", save_strategy="no",
    report_to=[], seed=SEED, dataloader_num_workers=2,
)
trainer = Trainer(model=model, args=args, train_dataset=train_set, eval_dataset=eval_set, data_collator=collator)
before = trainer.evaluate()["eval_loss"]
trainer.train()
after = trainer.evaluate()["eval_loss"]
trainer.save_model(OUT)
tok.save_pretrained(OUT)
metrics = {"base_model": BASE, "texts": len(docs), "sites": len(sites), "held_out_sites": len(held),
           "train_blocks": len(train_set), "eval_blocks": len(eval_set), "block_tokens": BLOCK, "epochs": EPOCHS,
           "eval_loss_before": before, "eval_loss_after": after,
           "perplexity_before": math.exp(before), "perplexity_after": math.exp(after),
           "log": trainer.state.log_history}
json.dump(metrics, open("/kaggle/working/metrics.json", "w"), indent=2)
print(json.dumps({k: v for k, v in metrics.items() if k != "log"}, indent=2))
