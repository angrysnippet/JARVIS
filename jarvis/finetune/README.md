# Jarvis Fine-Tuning — a learn-the-craft pipeline

This module builds a **QLoRA fine-tuned model** that makes Jarvis natively speak in
Aditya's mentor format, and wires it back into the live assistant. It's structured
as a teaching pipeline: each stage is a separate, observable script you can run and
inspect on its own.

## Why fine-tune here (and why a *small* model)

We already have RAG + memory + a system prompt. Fine-tuning is NOT for facts — those
belong in the memory layer. It's for **style/persona distillation**: baking the
response *shape* (situation -> trade-offs -> risks -> recommendation -> next steps)
into the weights so a **smaller, faster model** sounds right with a short prompt.

Hardware reality (this machine): **RTX 5060 Laptop, 8 GB VRAM**. That comfortably
fits **QLoRA on a 1.5B-3B model** (Qwen2.5-3B / Qwen3-1.7B). The 8B we run today is
too tight to train on 8 GB. So: **teacher = qwen3:8b (or cloud), student = a 3B.**

## The technique: distillation

We have very little real personal data (4 transcripts, a small memory db). Training a
big model on tiny data overfits. The fix — and a great thing to learn — is
**distillation**: use the strong model we already have as a *teacher* to generate
many (instruction -> ideal mentor-style answer) pairs, then train the small *student*
to reproduce that style from a short prompt.

## Two environments (important)

Fine-tuning is an **offline pipeline that produces an artifact Ollama loads** — it is
NOT part of the live runtime. So we split environments:

| Env            | Python | Used for                                  | Why                                  |
|----------------|--------|-------------------------------------------|--------------------------------------|
| Jarvis runtime | 3.14   | the assistant + Stage 1 (dataset)         | already set up; pure-Python stages   |
| `.venv-ft`     | 3.11   | Stages 3-4 (train, export) — torch/unsloth| ML wheels don't exist for 3.14 yet   |

The two never share an interpreter. Stage 1 writes a JSONL file; Stage 3 reads it.

## Pipeline stages

```
 [1] dataset.py    -> data/finetune/dataset.jsonl        (3.14, no GPU)   <-- BUILT
       real export (memory + transcripts) + teacher-distilled synthetic pairs
 [2] env setup     -> .venv-ft (Python 3.11 + torch-cu128 + unsloth)      (next)
 [3] train.py      -> outputs/lora-adapter/               (3.11, GPU)
       QLoRA on Qwen2.5-3B; logs loss; ~minutes on the 5060
 [4] export.py     -> outputs/jarvis-tuned.gguf + Modelfile (3.11, GPU)
       merge adapter -> base, quantize to GGUF
 [5] deploy        -> `ollama create jarvis-tuned -f Modelfile`           (cmd)
 [6] wire-in       -> config.yaml brain.local.model: jarvis-tuned         (1 line)
       then `python -m jarvis.cli ask "..."` runs on YOUR tuned model
```

## What you'll learn at each stage

1. **Data is the product.** Chat/JSONL format, instruction tuning, why distillation
   beats training on raw logs, train/eval split, avoiding leakage.
2. **The ML toolchain.** CUDA/torch/Blackwell wheel matching — the real-world pain.
3. **QLoRA.** 4-bit base + low-rank adapters: why it fits 8 GB, rank/alpha/lr,
   reading a loss curve, catching overfit.
4. **Quantization & serving.** Merging adapters, GGUF, how Ollama loads a custom model.
5. **Evaluation.** Did it actually get better? A/B the tuned vs base model on held-out
   prompts — the part everyone skips and you shouldn't.

## Run Stage 1

```powershell
# Export only what exists (no model needed) — fast, inspectable:
python -m jarvis.finetune.dataset --real-only --out data/finetune/dataset.jsonl

# Full set: real export + N teacher-distilled synthetic pairs (needs Ollama up):
python -m jarvis.finetune.dataset --synthesize 40 --out data/finetune/dataset.jsonl

# Peek without writing:
python -m jarvis.finetune.dataset --dry-run --synthesize 3
```
