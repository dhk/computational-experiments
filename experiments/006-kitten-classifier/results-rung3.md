# Kitten classifier — rung 3 (SigLIP) + CLIP over the 313 pool (Dec 26, 2026)

Same 60-image verified set and same six prompts as rungs 1–2
(37 kitten, 10 unclear, 6 adult cat, 7 not-a-cat; first-pass labels, not
Dave-adjudicated). Footer-cropped images throughout. VM: 4 vCPU,
~7.8 GiB RAM, CPU-only. Code: `run_siglip.py`, `run_clip.py`,
`crop_reddit.py`.

## Headline

SigLIP base is **worse than CLIP at this job**, despite the better
calibration reputation: it calls every cat a kitten. And CLIP over the
full 313-candidate pool finds **184 images at P(kitten) ≥ 0.7 ≈ 61 days
of Pi o'clock supply** (67 at ≥0.9 ≈ 22 days), with no exact duplicates.

## Rung 3 — SigLIP base patch16-224, quantized ONNX

Model: `Xenova/siglip-base-patch16-224`
(https://huggingface.co/Xenova/siglip-base-patch16-224),
vision (99 MB) + text (111 MB) + tokenizer (2.4 MB) = **213 MB**,
**0.50 s/image**, **291 MB peak RSS** — bigger and ~3× slower than CLIP
(156 MB, 0.16 s/image, 221 MB).

SigLIP scores each prompt independently: sigmoid(117.33·cosine − 12.93).
The scale/bias are the model's trained constants, recovered exactly by
regressing the combined model's `logits_per_image` on cosine similarity
(residual ~1e-11); they are not in `config.json`. Text padded to 64
tokens as trained — shorter padding badly distorts embeddings.
Raw scores: `results-siglip-cropped.json` (sigmoid + softmax-normalized
+ cosine per prompt).

### Raw sigmoid: calibrated in name only, for these prompts

P("a photo of a kitten") never exceeds 0.09 on any of the 60 images.
Mean sigmoid by true label: kitten 0.006, unclear 0.004, adult 0.008,
not-a-cat 0.000. Adults score *higher* than kittens on average. The
absolute values are useless as probabilities for this prompt phrasing —
SigLIP was trained on alt-text, and "a photo of a kitten" is apparently
a caption it almost never believes. Ranking still separates cats from
not-a-cat (all 7 not-a-cat ≈ 0.000), but there is no usable threshold:
nothing passes even ≥0.1.

### Argmax / softmax-normalized: no age discrimination

| model | argmax TP/FP/FN | precision | recall | precision excl. unclear |
|---|---|---|---|---|
| CLIP ViT-B/32 | 35 / 7 / 2 | 0.833 | 0.946 | 0.972 |
| SigLIP (sigmoid argmax) | 37 / 19 / 0 | 0.661 | 1.000 | 0.804 |
| SigLIP (softmax-norm argmax) | 37 / 16 / 0 | 0.698 | 1.000 | 0.860 |

SigLIP softmax-normalized confusion: kitten 37/37 → kitten; unclear
10/10 → kitten; adult 6/6 → kitten; not-a-cat 0/7 → kitten
(3 other animal, 3 dog, 1 cartoon). Perfect cat-vs-not, zero
kitten-vs-adult. Mean softmax P(kitten): kitten 0.771, unclear 0.690,
adult 0.749, not-a-cat 0.103 — adults nearly indistinguishable from
kittens, where CLIP had adult mean 0.341 vs kitten 0.797. At
softmax ≥0.7: precision 0.805, recall 0.892, still 4 definite FPs —
no threshold reaches CLIP's ≥0.7 operating point (precision 0.969,
zero definite FPs).

Prompt-phrasing probe (indicative only — see quantization note):
"a small young cat" separates better (mean sigmoid kitten 0.0074 vs
adult 0.0012; kitten-vs-adult prompt margin right on 32/37 kittens and
4/6 adults, vs 33/37 and 2/6 for the standard prompts). SigLIP may be
prompt-starved rather than incapable, but with identical prompts —
the protocol — CLIP wins rung 3 outright.

Quantization note: the quantized text model is batch-sensitive —
embedding the same prompt in a batch of 6 vs 7 gives cosine 0.994
between the two embeddings, shifting these tiny sigmoid scores by
~20% relative. Another reason not to trust SigLIP's absolute values here.

## CLIP over the full 313-candidate pool

All 313 pool thumbnails fetched (257 new via Facebook post read,
56 already held; 0 failures), footers cropped on 213/313 (68%,
7.3–16.3% of height), CLIP scored cropped at 0.13 s/image.
Raw: `results-clip-pool313.json`. **Only 56 of the 313 carry labels;
no precision claim is made for the pool** — this is a supply estimate
using the threshold validated on the 60.

P(kitten) distribution: mean 0.633, median 0.79, quartiles 0.38 / 0.88.
Argmax: 224 kitten, 57 adult cat, 11 other animal, 11 cartoon/meme,
6 no animal, 4 dog.

| threshold | images | days at 3/day |
|---|---|---|
| ≥0.5 | 220 | 73 |
| ≥0.7 | 184 | 61 |
| ≥0.8 | 146 | 49 |
| ≥0.9 | 67 | 22 |
| ≥0.95 | 12 | 4 |

No exact-duplicate files in the pool (313 unique MD5s), so the ≥0.7
count is already deduplicated at file level; near-duplicates
(reposts at different crops/sizes) are not ruled out. At the rung-2
operating point (≥0.7, zero definite errors on the labelled 60),
the 2021–22 pool alone supplies about **two months** of Pi o'clock
before any human verification — and the archive extends years beyond
2022. Supply is not the constraint; adjudicated precision is.

## What this means

- CLIP ViT-B/32 quantized remains the cheapest model that can do the
  job; SigLIP base costs more (size, latency, RAM) and does less
  (no age discrimination, unusable absolute scores for these prompts).
- The 313 pool at ≥0.7 gives ~61 days of candidate supply. Before
  trusting unattended posting: Dave adjudicates the unclear/disagreement
  set, and a spot-check of pool images near the 0.7 boundary would
  estimate pool precision directly.
- Rung 4 (tiny VLM) is still the interesting one for the rules CLIP
  can't express: no costumes, no visible humans, counting.

## Publishable vs private

Publishable: `run_siglip.py` plus this file (no post IDs).
Private: pool thumbs/cropped, `pool-313.json`, `pool-thumb-meta.json`,
raw `results-*.json` (post IDs + labels), models (third-party, linked).
