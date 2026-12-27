# Evaluation framework: cheapest local model that classifies well enough

Generalised from the kitten classifier (Exp 006, Dec 2026). The question
it answers, for any dataset and label set:

> What models can I run locally, as cheaply as possible, to get
> reasonable classifications out of my dataset?

## Classification or categorization?

**Classification.** The labels are fixed in advance (kitten / adult cat /
dog / other animal / cartoon / no animal) and each item gets assigned one
of them — that is classification, even when the model is zero-shot and
never trained on the dataset. Categorization is the broader, softer act:
inventing or arranging the categories themselves, grouping by resemblance,
taxonomy design. The framework below does classification; categorization
is what you do once, up front, when you design the label set — and again
when error analysis shows the label set is wrong (our "unclear young cat"
class dissolved under adjudication: the category, not the model, was the
problem).

## The framework

### 1. Fix the decision the classification serves
State what a wrong label costs, in each direction, before touching a
model. Pi o'clock: posting an adult cat or a dog is the visible error;
missing a kitten costs nothing but supply. That asymmetry picks the
metric (precision first) and the operating point. A framework without a
cost statement produces accuracy numbers nobody can act on.

### 2. Design the label set (the categorization step)
- Mutually exclusive, collectively exhaustive, plus explicit reject
  classes for the junk the data actually contains (dog, cartoon, no
  animal) — reject classes are what stop forced-choice errors.
- Every label needs a one-line operational definition a second human
  could apply. If adjudicators can't agree, the label is wrong, not the
  humans.

### 3. Build ground truth in two passes
- **First pass, cheap and fast** (one labeller, or a model): label a
  sample, keep an explicit `unclear` bucket instead of forcing calls.
- **Adjudication pass, expensive and small**: a human with authority
  labels only the boundary — the unclear bucket plus every
  model/human disagreement. In Exp 006 that was 13 of 60 images, and it
  reversed the headline conclusion (the 0.7 threshold died; argmax won).
- Report metrics against adjudicated truth only. First-pass metrics are
  labelled as such and never tuned on.

### 4. Hunt leakage before believing scores
Find the shortcuts the data offers a model — watermarks, source footers,
filenames, EXIF, background regularities — and ablate them: score with
and without. Exp 006: Reddit footers left argmax unchanged but inflated
adult cats' P(kitten) 0.341 → 0.468, enough to matter at threshold.
Cropped inputs are what contenders see; originals are kept for use.

### 5. Climb a cost ladder, cheapest first
Rungs, in order, stopping when a rung clears the bar from step 1:
1. **Rules / metadata** — free, often embarrassing how far they get.
2. **Generic pretrained floors** — small ImageNet classifiers
   (MobileNet, EfficientNet-Lite): can they even see the distinction?
   (Exp 006: no — kitten vs adult is below their resolution. A floor
   that fails is still information: it kills a whole model family.)
3. **Zero-shot embedding models** — CLIP-family, quantized ONNX, fixed
   prompts written once and frozen. Prompt wording is part of the
   model; version it.
4. **Better-calibrated siblings** — SigLIP and kin. (Exp 006: worse —
   bigger, 3× slower, calls every cat a kitten. Reputation is not
   evidence; the ladder exists to test, not to ascend on faith.)
5. **Small local VLMs / fine-tunes** — only if no rung above clears the
   bar. Fine-tuning on adjudicated labels is the last resort, not the
   first move.

### 6. Score cost and quality on the same page
Per rung, report together:
- **Quality**: per-class precision/recall, confusion only where it
  matters, at argmax *and* across thresholds — the threshold sweep is
  what exposes a tuned-on-noise operating point.
- **Cost**: model size on disk, latency per item, peak memory, hardware
  assumed. "Cheap" means all four; a 156 MB model at 0.16 s/image on
  CPU is a different proposition from 213 MB at 0.50 s.
- **Supply translation**: convert recall into the unit the decision
  cares about (Exp 006: 228 usable kittens = 76 days). Abstract recall
  hides whether you have enough.

### 7. Error analysis with names, not just counts
Every false positive gets looked at and named (the dog in the snow, the
bear-hat costume). Boundary-band spot-checks (scores near the operating
point) are mandatory before the model touches production data — the
first real false positive lived there, not in the confident zone.

### 8. Decide, then freeze
Pick the cheapest rung that clears the bar, freeze prompts/threshold/
preprocessing, and write down what would reopen the decision (new data
source, supply running low, a cheaper rung appearing). Publish aggregate
results; keep images, labels and IDs private when the data is personal.

## Exp 006 as the worked example

| Step | What happened |
|---|---|
| Decision | Post 3 kittens daily; false kitten is the costly error |
| Labels | 6 classes incl. reject classes; `unclear` held separately |
| Truth | 60 first-pass → 13 Dave-adjudicated, all kitten |
| Leakage | Reddit footer ablation; cropped inputs adopted |
| Ladder | MobileNet/EfficientNet floors fail → CLIP clears bar → SigLIP worse |
| Scores | CLIP argmax P 1.000 / R 0.875; 156 MB, 0.16 s/img, 221 MB RSS |
| Errors | Dog-in-snow FP in boundary band, removed; costume flagged |
| Decision | CLIP quantized, argmax, no threshold; 228 kittens = 76 days |
