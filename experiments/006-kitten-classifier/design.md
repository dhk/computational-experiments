# Pi o'clock kittens — classifier experiment (design, Dec 26, 2026)

## Question
How good are current image classifiers at the actual job: pick postable kitten images from Dave's Facebook archive, three a day, no duds?

## Why it's still interesting
Binary "kitten: yes/no" on clean photos is near ceiling for modern VLMs. The archive is not clean:
- kitten vs adult cat (age judgement, genuinely fuzzy)
- counting: exactly how many kittens (post wants three images; some images hold several)
- cartoons, memes, text-heavy images, screenshots vs photographs
- dogs (Potter-era posts), other animals, people holding cats
- duplicates / near-duplicates across years of reposting
- tiny, occluded, or background cats
- calibration: when a classifier says 0.9, is it right 90% of the time? That decides whether 3:14 AM posting can run unattended.
- cost/latency per image: frontier VLM vs small local model (CLIP-family) vs classical CV

## Contenders (to confirm)
1. Frontier VLM zero-shot (the one doing the harvest verification)
2. A second VLM family, zero-shot, same prompt
3. CLIP / SigLIP zero-shot with text prompts ("a photo of a kitten" vs alternatives) — local, near-free
4. Fine-tuned small classifier if corpus is big enough (train/test split by post date, not random, to avoid near-duplicate leakage)

## Ground truth
- Harvest verification labels = first pass, not truth.
- Dave adjudicates disagreements + a random audit sample; his labels are truth.
- Label schema: kitten / adult-cat / other-animal / no-animal / cartoon-or-meme / unclear; kitten count; postable yes/no.

## Metrics
- Precision at the operating point that matters: of images auto-posted, fraction wrong (target ~0; a dog at Pi o'clock is the failure mode)
- Recall: fraction of true kittens found (corpus size / days of supply)
- Count accuracy; calibration curve; cost + latency per 1,000 images
- Error gallery: every disagreement shown, categorised

## Protocol
- Freeze corpus + labels before running contenders; identical image set and prompt wording where applicable.
- No contender sees Dave's labels. Thresholds chosen on a validation slice, reported on held-out slice.
- Write-up in Dave's ARC style: what was tried, what broke, what it costs, whether unattended posting is justified.

## Update Dec 26, 2026 — cheapest possible local models (Dave)
Dave's direction: test the cheapest possible local models. Environment checked Dec 26: 4 vCPU, ~7.8 GiB RAM (tight while other work runs), 141 GB free disk, Python 3.12, no torch/transformers/onnxruntime installed yet. CPU-only inference; RAM is the binding constraint.

Ladder, cheapest first:
1. MobileNetV3 / EfficientNet-Lite (ImageNet, ONNX, ~10–25 MB) — cat breeds only, no kitten-age notion; the floor.
2. CLIP ViT-B/32 quantized ONNX (~150 MB) zero-shot prompts: kitten vs adult cat vs dog vs cartoon vs no animal.
3. SigLIP base zero-shot, same prompts — usually better calibrated than CLIP.
4. Tiny local VLM: SmolVLM-256M/500M or moondream2 (Q4) — actual language judgement, seconds per image on CPU.
5. Qwen2.5-VL-3B Q4 as the local ceiling, if RAM allows.

Report per model: size on disk, RAM, seconds/image on this VM, precision/recall/count, calibration. The finding Dave wants: how cheap can we go before Pi o'clock posts a dog?

## Leakage control — Reddit footer crop (Dec 26, 2026)
Most corpus images are Reddit screenshots with a black footer: "Posted in r/kittens by u/<name>" + Reddit logo. That text is a perfect label leak — a classifier (especially a VLM or CLIP) can read r/kittens instead of seeing a kitten. Dave flagged this Dec 26.
- crop_reddit.py detects the footer band (per-row near-black fraction, split maximising below-vs-above contrast in bottom 18%) and crops it. On the 60 verified thumbs: 45/60 had footers, cropped 7.3-13.8% of height; 15 had no footer. Output in cropped/, report in crop-report.json, visual check in crop-check.jpg.
- All classifier contenders run on cropped/ only. Originals in thumbs/ stay for posting (footer = attribution) and as the leakage ablation: run one contender on uncropped vs cropped to measure how much accuracy was reading, not seeing.
