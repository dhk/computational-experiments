# Worked example: the Cherny Enlightenment Curve

A real run of the [Cherny Enlightenment Curve prompt](https://github.com/dhk/ai-applied/tree/main/cherny-enlightenment-curve): an AI assistant interviews someone about how they work with AI, checks the answers against their repositories, then scores the change over time. The subject is DHK, who owns this repository. It ran on December 24, 2026.

| File | What it is |
|---|---|
| [`interview.md`](interview.md) | The interview, edited for reading |
| [`report.md`](report.md) | The assessment it produced |

**Result:** a median of Level 3, *outcome delegation*, across the 11 of 12 practices that could be scored.

![Maturity over time, rising from between levels 1 and 2 in 2024–25 to a median of 3 in late 2026](curve.svg)

## What to look for

- **The interviewer was wrong, and said so.** It read October's slow merges as a deliberate review gate; DHK had been away from the computer. It took repository rules as DHK's own views; many were Claude's over-literal reading. Each mistake came to light because the guess was labelled as a guess, with other explanations beside it.
- **Git history was not enough.** Agents merge through DHK's GitHub account, so "merged by dhk" doesn't show that a person merged anything.
- **A question that was too tangled failed.** Question 3 only worked once it became four options and "a letter is enough".
- **The main problem surfaced late.** Losing track while Claude goes deep in the code came up in answer to question 6, about something else.
- **Gaps stay visible.** One practice is unscored, spring has no overall median, and eight questions are still open.

## How this was edited

This is not a verbatim transcript.

- Spelling, grammar and dictation errors are fixed. False starts, progress messages and unrelated background speech are gone, and long turns are shortened.
- Wrong inferences and their corrections are kept, because they show how the method works.
- Details from private repositories and accounts are left out or described in general terms, so some evidence can't be checked from here.
- The report was an interactive page; this is a Markdown version with the same scores. One date range was corrected, as noted in the interview.
- Counts and PR states are as of December 24, 2026.

The run used the [original prompt](https://github.com/dhk/ai-applied/blob/343c9f1/cherny-enlightenment-curve/PROMPT.md). The prompt has since been revised, and there is now a [skill](https://github.com/dhk/ai-applied/tree/main/skills/cherny-enlightenment-curve), so a new run would differ. It is one person's assessment, with scores that are the assistant's judgment, not a benchmark.
