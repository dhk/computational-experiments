# Experiment 007: The Cherny Enlightenment Curve

Research specification: TBD — no Open Research Ledger issue exists yet.

## Project promise

Which tasks do you still do by hand because an AI assistant failed at them six
months ago?

Boris Cherny described twelve ways he uses Claude Code. This experiment turns
that account into an instrument: use your own project history to compare what
you remember about how you work with AI against what you actually did, find the
tasks you stopped delegating, and choose one to try delegating again.

The guide, prompt and skill live in
[dhk/ai-applied](https://github.com/dhk/ai-applied/tree/main/cherny-enlightenment-curve),
which is canonical for the instrument itself. This folder tracks the
experiment: the question, the protocol, the evidence and the decision.

## Research question

Do people's AI delegation habits lag model capability? Specifically: when a
task fails once and is quietly dropped, does it stay dropped after the models
improve — a frozen habit — and can a structured retrospective surface those
tasks and get one of them retried?

## Hypothesis

Delegation habits are set by the last memorable failure, not by current model
capability. A two-period, evidence-based retrospective against Cherny's twelve
practices will surface at least one abandoned task per person that a current
model can now do well enough to be worth retrying. This is a hypothesis, not
a result.

## Method

- **Comparison frame:** Cherny's twelve practices, summarized in the
  [prompt](https://github.com/dhk/ai-applied/blob/main/cherny-enlightenment-curve/PROMPT.md).
  They are one expert's setup at the company that makes the tool — a
  comparison, not a target.
- **Scale:** a five-level delegation scale, applied per practice. The scale is
  this project's own interpretation; Cherny did not propose or endorse it, and
  the report must say so.
- **Evidence:** two comparable periods of the person's own project history
  (for example an earlier release and a recent one), read from repositories,
  run logs and records — not from memory alone. Configuration is not proof of
  use; unknown is not a low score; inferences are labeled and can be rejected.
- **Interview:** capped at about ten questions, spent where the evidence is
  ambiguous, including the direct question repository history cannot answer:
  what have you stopped asking AI to do because it did it badly, and when did
  you last try?
- **Output:** a dated curve per practice (flat stretches and setbacks kept,
  gaps left where evidence is missing, no overall score when too few
  practices have evidence), ending in one chosen retry experiment with a
  baseline, a success criterion and a review date.
- **Forms:** copy-paste prompt, or the installable
  [skill](https://github.com/dhk/ai-applied/tree/main/skills/cherny-enlightenment-curve),
  which adds a scoring script that applies the rules and draws the curve the
  same way each time.

## Status

- [x] Guide, prompt and skill built in dhk/ai-applied.
- [x] Prompt reviewed against its stated goals (25 December 2026); all seven
  review recommendations applied. The review is published alongside the
  instrument:
  [REVIEW.md](https://github.com/dhk/ai-applied/blob/main/cherny-enlightenment-curve/REVIEW.md).
- [x] Three test situations rerun after the fixes; every miss from the review
  was fixed. The skill carries three eval cases with graders.
- [ ] First real-user run.
- [ ] Retry-experiment follow-through measured at review dates.
- [ ] Open Research Ledger issue created and linked here.

No real users have run it yet. The sample curve in the guide uses a fictional
project.

## Evaluation criteria

Stated before running, per repository principles:

- **Completion:** does a real user finish the retrospective, or does the
  interview lose them? Record where they stop.
- **Yield:** does each run surface at least one abandoned task the person
  agrees is worth retrying?
- **Follow-through:** at the review date, was the retry experiment run, and
  did it meet its pre-agreed success criterion?
- **Evidence discipline:** do reports keep unknown as unknown, label
  self-report, and refuse an overall score on thin evidence — under pressure,
  not just in evals?
- **Cost:** time to complete, and whether the curve changed any decision.

## Limitations

- Cherny's exact wording was not checked against his original thread (behind
  a login); the summary was verified against a condensed text. All twelve
  practices are present and in order, but small differences may remain.
- Test evidence is one run per situation: it shows problems can happen, not
  how often.
- The sample curve is fictional; there is no real worked example yet.
- Interview-length risk is a judgment, not a measurement, until real users
  run it.
- One scale stretched over twelve unlike practices fits scheduled work better
  than explanatory work; for the latter, a concrete better decision may matter
  more than a score.

## Start here

- [Guide](https://github.com/dhk/ai-applied/tree/main/cherny-enlightenment-curve)
- [Prompt](https://github.com/dhk/ai-applied/blob/main/cherny-enlightenment-curve/PROMPT.md)
- [Skill](https://github.com/dhk/ai-applied/tree/main/skills/cherny-enlightenment-curve)
- [Review](https://github.com/dhk/ai-applied/blob/main/cherny-enlightenment-curve/REVIEW.md)
- [Implementation handoff](CLAUDE.md)

## License and data

Retrospectives run on the person's own history with their permission. Exclude
secrets and private conversations; ask separately before opening session
transcripts; never copy secrets or colleagues' private messages into a
report. Published results use only material the person agrees to share,
anonymized where needed.
