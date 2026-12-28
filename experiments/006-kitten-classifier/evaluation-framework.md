# Evaluation framework: cheapest local model that classifies well enough

Generalised from the kitten classifier (Exp 006, Dec 2026). The question
it answers, for any dataset and label set:

> What models can I run locally, as cheaply as possible, to get
> reasonable classifications out of my dataset?

The labels are fixed in advance and each item gets assigned one of them —
classification, even when the model is zero-shot. Designing the label
set is the categorization step, done once up front and revisited when
error analysis shows the label set itself is wrong (Exp 006's "unclear
young cat" class dissolved under adjudication: the category, not the
model, was the problem).

## The framework

### 1. Fix the decision the classification serves
State what a wrong label costs, in each direction, before touching a
model. Exp 006: posting an adult cat or a dog at Pi o'clock is the
visible error; missing a kitten costs nothing but supply. That asymmetry
picks the metric (precision first) and the operating point. State the
bar in advance, including the acceptable error rate in production. A
framework without a cost statement produces accuracy numbers nobody can
act on.

### 2. Design the label set
- Mutually exclusive, collectively exhaustive, plus explicit reject
  classes for the junk the data actually contains (dog, cartoon, no
  animal) — reject classes are what stop forced-choice errors.
  (Multi-label problems break both exclusivity and argmax; they need
  per-label thresholds and per-label metrics throughout.)
- Every label needs a one-line operational definition a second human
  could apply. If adjudicators can't agree, the label is wrong, not the
  humans.
- Revisit the label set after error analysis (step 6); a class that
  adjudicators keep dissolving was never a class.

### 3. Hunt leakage before believing scores
Find the shortcuts the data offers a model — watermarks, source footers,
filenames, EXIF, background regularities, and free rules/metadata that
already encode the answer — and ablate them: score with and without.
Exp 006: Reddit footers left argmax unchanged but inflated adult cats'
P(kitten) 0.341 → 0.468, enough to matter at threshold. Cleaned inputs
are what contenders see; originals are kept for use. Leakage differs by
modality: text leaks through templates and boilerplate, audio through
recording conditions, tabular through post-outcome columns.

### 4. Split before you label, then build ground truth in two passes
- **Split first**: dev set for label design, prompt wording and
  threshold decisions; held-out set touched once, for the final scores.
  The same items must not drive the design and then grade it.
- **First pass, cheap and fast** (one labeller, or a model): label the
  dev sample, keep an explicit `unclear` bucket instead of forcing
  calls.
- **Adjudication pass, expensive and small**: an authoritative human
  labels the boundary — the `unclear` bucket plus every model/human
  disagreement — **plus a random slice of the items everyone agreed
  on**. Boundary-only adjudication treats all agreements as correct, so
  shared errors are never seen, and metrics computed on the boundary
  alone cannot estimate precision. Weight adjudicated items by their
  sampling fraction when estimating population metrics. Stratify the
  random slice when classes are imbalanced.
- First-pass metrics are labelled as such and never tuned on.

### 5. Climb a cost ladder, cheapest first
Rungs, in order, stopping when a rung clears the bar from step 1 — where
"clears" means the **lower confidence bound** clears it (step 6):
1. **Generic pretrained floors** — small ImageNet classifiers
   (MobileNet, EfficientNet-Lite), *only when the family could plausibly
   see the distinction*. Exp 006 ran them and they could not (kitten vs
   adult is below their resolution); a floor that fails kills a model
   family, but a floor that could never have passed teaches nothing.
   Tabular data inverts this ladder: gradient-boosted trees are the
   floor, not the ceiling.
2. **Zero-shot embedding models** — CLIP-family, quantized ONNX. Prompt
   wording is part of the model: before freezing, test sensitivity
   across a few paraphrases and report the spread (or ensemble them);
   wording alone can move zero-shot accuracy by several points. Then
   freeze and version the prompts.
3. **Sibling architectures** — SigLIP and kin, judged on their native
   readout (SigLIP: independent sigmoid scores, not softmax over
   logits) and identical prompts. Exp 006: SigLIP was worse on both
   readouts — raw P(kitten) never exceeded 0.09, adults scored above
   kittens, and it was bigger and 3× slower. Reputation is not
   evidence; the ladder exists to test, not to ascend on faith.
4. **Small local VLMs / fine-tunes** — only if no rung above clears the
   bar. Fine-tuning on adjudicated labels is the last resort, not the
   first move.

### 6. Score cost, quality and errors on the same page
Per rung, report together:
- **Quality with uncertainty**: per-class precision/recall **with counts
  and intervals**. "P 1.000" from a small set is a claim about n, not
  about perfection: zero errors in n positives still leaves an upper
  error bound of about 3/n. The interval must match the sampling design:
  Wilson or Clopper–Pearson only for a simple random sample. Under
  step 4's adjudication scheme — boundary items sampled exhaustively,
  agreements sparsely — ordinary binomial intervals applied to raw
  counts describe the boundary-enriched subset, and applied to
  population-weighted counts they treat unaudited items as independent
  observations and overstate confidence. Use design-based intervals
  instead (stratified variance estimators or a bootstrap that resamples
  within strata and re-applies the sampling weights). This is load-
  bearing, not pedantry: the stopping rule is the lower confidence
  bound, so an interval that is too narrow can certify a model for
  unattended use on evidence it does not have. Report at
  argmax *and* across thresholds — the sweep exposes a tuned-on-noise
  operating point. Imbalanced data: precision–recall curves, not ROC.
- **Cost**: model size on disk, latency per item, peak memory, hardware
  assumed. "Cheap" means all four; a 156 MB model at 0.16 s/image on
  CPU is a different proposition from 213 MB at 0.50 s.
- **Supply translation**: convert recall into the unit the decision
  cares about (Exp 006: 228 usable kittens = 76 days). Abstract recall
  hides whether you have enough.
- **Named errors**: every false positive gets looked at and named (the
  dog in the snow, the bear-hat costume). Boundary-band spot-checks
  (scores near the operating point) are mandatory before the model
  touches production data — the first real false positive lived there,
  not in the confident zone.

### 7. Decide, freeze, and monitor
Pick the cheapest rung whose lower bound clears the bar; freeze prompts,
threshold and preprocessing; write down what would reopen the decision
(new data source, supply running low, a cheaper rung appearing). If it
runs unattended, schedule a periodic random audit of production outputs
against the acceptable error rate from step 1 — the audit is the only
thing that catches drift and shared-error blindness after launch.
Publish aggregate results; keep images, labels and IDs private when the
data is personal.

## Exp 006 as the worked example

| Step | What happened |
|---|---|
| Decision | Post 3 kittens daily; false kitten is the costly error |
| Labels | 6 classes incl. reject classes; `unclear` held separately, later dissolved |
| Leakage | Reddit footer ablation; cropped inputs adopted |
| Truth | 60 first-pass → 13 adjudicated boundary items, all kitten. **Caveat:** no held-out split and no random agreed slice — the framework above is partly written from this mistake |
| Ladder | ImageNet floors fail → CLIP clears bar → SigLIP worse on native readout |
| Scores | CLIP argmax: 0 false kittens among 12 definite non-kittens (upper 95% error bound ≈ 3/12 ≈ 25% — small n, hence the boundary spot-checks); recall 42/48 adjudicated kittens; 156 MB, 0.16 s/img, 221 MB RSS |
| Errors | Dog-in-snow FP in boundary band, removed; costume flagged |
| Decision | CLIP quantized, argmax, no threshold; 228 kittens = 76 days; periodic audit of posted items |
