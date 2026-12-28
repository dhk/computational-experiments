# Kitten classifier — rungs 1–2 results (Dec 26, 2026)

Cheapest local models on the 60-image verified set (37 kitten, 10 unclear
young cat, 6 adult cat `cat-not-kitten`, 7 `not-a-cat`). Labels are the
harvest first pass, **not Dave-adjudicated truth**; `unclear` is reported
separately and never forced into kitten/adult. VM: 4 vCPU, ~7.8 GiB RAM,
CPU-only. Code: `run_clip.py`, `run_imagenet.py`, `crop_reddit.py`
(see `README-experiment.md` to reproduce).

## Headline

CLIP ViT-B/32 quantized, zero-shot, on footer-cropped images:
**kitten precision 0.833 / recall 0.946** at argmax counting unclear as
negatives; **0.972 precision** excluding unclear (only 1 of 13 definite
non-kittens called kitten, and it was an adult cat, not a dog/meme/object).
At a P(kitten) ≥ 0.7 threshold: precision 0.969 (31/31 excluding unclear),
recall 0.838. 0.16 s/image, 221 MB peak RSS, 156 MB on disk.
No image was predicted dog in either condition; all 7 not-a-cat images were
kept out of kitten at argmax.

## Rung 2 — CLIP ViT-B/32 quantized ONNX

Model: `Xenova/clip-vit-base-patch32`
(https://huggingface.co/Xenova/clip-vit-base-patch32),
`onnx/vision_model_quantized.onnx` (85 MB) +
`onnx/text_model_quantized.onnx` (62 MB) + `tokenizer.json` (2.2 MB) =
155.8 MB. Prompts, fixed: "a photo of a kitten", "a photo of an adult cat",
"a photo of a dog", "a photo of another animal", "a cartoon or meme",
"a photo with no animal". Softmax over 100×cosine similarity.
Raw scores: `results-clip-cropped.json`, `results-clip-uncropped.json`.

| condition | s/image | peak RSS | TP | FP | FN | precision | recall | precision excl. unclear |
|---|---|---|---|---|---|---|---|---|
| cropped (footer removed) | 0.155 | 221 MB | 35 | 7 | 2 | 0.833 | 0.946 | 0.972 (35/36) |
| uncropped (leakage ablation) | 0.176 | 228 MB | 35 | 7 | 2 | 0.833 | 0.946 | 0.946 (35/37) |

Confusion (argmax), cropped:

| true \ pred | kitten | adult cat | dog | other animal | cartoon/meme | no animal |
|---|---|---|---|---|---|---|
| kitten (37) | 35 | 2 | 0 | 0 | 0 | 0 |
| unclear (10) | 6 | 4 | 0 | 0 | 0 | 0 |
| cat-not-kitten (6) | 1 | 5 | 0 | 0 | 0 | 0 |
| not-a-cat (7) | 0 | 2 | 0 | 3 | 2 | 0 |

Uncropped differs only in: unclear 5 kitten / 5 adult; cat-not-kitten
2 kitten / 4 adult; not-a-cat 2 adult / 2 other / 2 cartoon / 1 no-animal.

Threshold sweep on P(kitten), cropped: ≥0.5 → P 0.854 R 0.946;
≥0.7 → P 0.969 R 0.838 (the one FP is an unclear);
≥0.8 → P 0.957 R 0.595; ≥0.9 → P 1.000 R 0.216.
Uncropped at ≥0.7: P 0.903 R 0.757 — the footer hurts at threshold even
where argmax is unchanged.

### Leakage ablation — how much was reading "r/kittens"?

Surprisingly little at argmax for CLIP: identical TP/FP/FN, 7 of 60 argmax
labels change, and they churn both ways. But the probabilities move where
it matters: mean P(kitten) for adult cats rises 0.341 → 0.468 uncropped
(the footer says kitten, so adults look more kitten-like), while true
kittens barely move (0.797 → 0.785) and not-a-cat is flat (0.028 → 0.028).
Mean delta on the 45 footer images is only +0.009 overall because the
effect concentrates on adult cats. Verdict: CLIP at this size mostly sees
the cat; the footer is a thumb on the scale for exactly the boundary class
(kitten vs adult) the job cares about. A VLM that reads fluently would
presumably leak far more — worth measuring on rung 4/5.

### Every CLIP error (cropped, kitten argmax)

False negatives (kitten → adult cat):
- `<post-id>.jpg` tabby kitten in Budweiser box — P(kitten) 0.389, P(adult) 0.586
- `<post-id>.jpg` tabby kitten in bed, unimpressed — 0.323 / 0.600

False positive, definite (adult → kitten):
- `<post-id>.jpg` Siamese-type cat asleep on pink cushion, adult — 0.593 / 0.375

Called kitten, label unclear (may be right; Dave adjudication decides):
- `<post-id>.jpg` black + orange cat cuddling — 0.475 / 0.442
- `<post-id>.jpg` two cats curled asleep — 0.869 / 0.093
- `<post-id>.jpg` young tabby by water bottle — 0.644 / 0.325
- `<post-id>.jpg` tabby young cat on grey blanket — 0.694 / 0.277
- `<post-id>.jpg` Bengal-type curled asleep with pink toy — 0.539 / 0.422
- `<post-id>.jpg` tuxedo young cat drinking from glass — 0.545 / 0.406

Uncropped-only extra definite FP: `<post-id>.jpg` dilute
tortoiseshell adult asleep close-up, P(kitten) 0.865 — the single worst
leakage case; cropped it is correctly adult. And
`<post-id>.jpg` adult stretched asleep flips to kitten (0.622)
uncropped, while `<post-id>.jpg` flips the other way.

Not-a-cat detail (cropped): chinchilla-like animal → adult cat (0.368,
dog 0.208); Captain America meme → cartoon/meme 0.843; sunset, coffee cup,
archway → other animal; pants guide → cartoon/meme 0.511; groceries →
adult cat 0.274 (low confidence everywhere). None near kitten
(max P(kitten) 0.060).

## Rung 1 — ImageNet floor (cat breeds only, no age notion)

Models: ONNX model zoo `mobilenetv2-7.onnx` (14.2 MB) and
`efficientnet-lite4-11.onnx` (51.9 MB, NHWC, emits probabilities).
"Cat" = summed probability of ImageNet classes 281–285 (tabby, tiger cat,
Persian, Siamese, Egyptian). Cropped images only.
Raw: `results-mobilenetv2-cropped.json`,
`results-efficientnetlite4-cropped.json`.

| model | size | s/image | peak RSS | mean cat-prob kitten / unclear / adult / not-a-cat | cat recall @0.5 (of 53 cats) | FP of 7 not-a-cat |
|---|---|---|---|---|---|---|
| MobileNetV2 | 14.2 MB | 0.058 | 113 MB | 0.480 / 0.699 / 0.563 / 0.000 | 0.547 | 0 |
| EfficientNet-Lite4 | 51.9 MB | 0.092 | 174 MB | 0.775 / 0.652 / 0.857 / 0.000 | 0.792 | 0 |

The floor is a decent cat-vs-not gate (zero not-a-cat false positives at
any threshold ≥0.3; EfficientNet cat recall 0.868 @0.3) and useless for
the actual job: adult cats score *higher* than kittens, as designed —
ImageNet has no kitten. Its failures are instructive: kittens read as
weasel, kit fox, lynx, komondor (dog!), bath towel (twice, kitten on
blanket), plastic bag. As a pre-filter before CLIP it would only add
false rejections; CLIP alone already excludes every not-a-cat.

## What this means for Pi o'clock

At P(kitten) ≥ 0.7 cropped, CLIP would auto-post 32 images from this set
with zero definite errors (1 unclear) and miss 6 true kittens — recall is
cheap here because the corpus is large; precision is the constraint, and
the residual risk is adult/unclear cats, not dogs or memes. That is close
to unattended-safe on this sample, but n=60 with first-pass labels is not
proof: the operating threshold needs Dave-adjudicated labels and the full
313-candidate pool before trusting 3:14 AM.

## Next rungs

3. SigLIP base zero-shot, same prompts — expect better calibration;
   measure whether P(kitten) thresholds mean what they say.
4. Tiny VLM (SmolVLM-256M/500M, moondream2 Q4) — language judgement,
   counting, costumes/humans rules; also the real leakage test, since a
   VLM can read the footer fluently.
5. Qwen2.5-VL-3B Q4 local ceiling if RAM allows.
Plus, before any of that: Dave adjudicates the 10 unclear + disagreements,
and the pool grows from 60 labelled to the 313 candidates.

## Publishable vs private

Publishable: `run_clip.py`, `run_imagenet.py`, `crop_reddit.py`,
`requirements.txt`, `README-experiment.md`, this results file (filenames
are post IDs — strip or keep per Dave's call; they identify his own posts).
Private, do not publish: `thumbs/`, `cropped/`, `verified.json` (post IDs,
URLs, captions), `index.json`, `candidates.json`, `pool-313.json`,
`engagement/`, `top-engagers.md`, `queue.json`, raw/contact sheets, and the
raw `results-*.json` (they carry post IDs + labels). Models are third-party
downloads, linked not vendored.
