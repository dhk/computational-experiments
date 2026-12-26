# The interview

December 24, 2026. **Claude** is the interviewer and **DHK** is the subject. Edited for reading; see [how this was edited](README.md#how-this-was-edited). The result is in [`report.md`](report.md).

## 1. What should we look at?

**Claude:** So far I've only looked at repository names, commit dates, commit credits and transcript counts.

| Period | Repositories | Commits |
|---|---|---|
| Apr 29 – Dec 24 | `dhk-website` | 212 |
| May 31 – Oct 18 | `tricorder` | 150 |
| Jul 15 – Dec 24 | `wingman` | 652 |
| Dec 4 – Dec 24 | `computational-experiments` | 288 |

There were several smaller repositories too. The limits of this evidence:

- No local repository has commits before April 29.
- Local Claude Code sessions only go back to November 28.
- Commit credits show that Claude contributed, not how the work was delegated.

I'd compare April–June, July–September and October–now, using those four repositories. I'd read git history, agent instructions, CI configuration and pull requests. I'd leave session transcripts, Slack, email and other accounts alone unless you approve them separately.

Do those repositories and periods fairly represent how you work? Is there important work that isn't on this machine?

**DHK:** Yes.

**Claude:** I'll take that as approval for the sample. You didn't mention work elsewhere or before April, so that stays open.

## 2. Why did the agent loop stop, and who merges?

**Claude:** Directly observed in `wingman`:

- **July–August:** 318 PRs, with a median time to merge of 2.5 minutes in July and 8.7 in August.
- **October:** 59 PRs, with a median of about 22 hours.
- **October 12:** you merged [#620](https://github.com/dhk/wingman/pull/620), a bounded loop where one agent writes, another reviews and repairs are capped. It had one successful run, which produced [#622](https://github.com/dhk/wingman/pull/622).
- **December:** 36 PRs, with a median of 17 minutes.

My inference, unverified: in October you moved to agents working in parallel, with you as the merge gate. If so, your bottleneck is deciding what to merge, not producing code.

Other explanations: the loop was only a pilot; it cost too much; the slow merges were time away; or agents merge through your account, so "merged by you" doesn't mean you reviewed it.

Why did you stop using the loop, and what does your merge step involve today?

**DHK:** Three things:

1. I do everything through GitHub, so you can't always tell that an agent did the merge.
2. Orchestration has been a challenge, one I haven't really solved yet.
3. Things were slower because I was away from the computer.

**Claude:** That changes my reading. I'm dropping two inferences: that the October delay was a deliberate gate, and that "merged by dhk" shows a person merged. Orchestration is the thread to follow.

## 3. What stops when you're not there?

**Claude:** Directly observed in `computational-experiments`:

- **Before December 5:** [#49](https://github.com/dhk/computational-experiments/pull/49) says each step was "a command block pasted from a Duet chat", with no shared record of folders or branches. Runs used the wrong data, and builds competed for memory.
- **Since then:** the rules set one session per worktree, a lock for heavy jobs, a shared run log and "Merge only when DHK says so".
- **The loop in `wingman`:** no reviewer returned a valid verdict, so it stopped for a person.

My inference, unverified: you've largely solved *isolation*, which keeps sessions from colliding. What's missing is *coordination*: something other than you that knows what's in flight, what's blocked and what comes next.

*The first version of the question asked for a specific story and packed in too much. DHK answered a different point:*

**DHK:** My work with Duet was opportunistic. There was a lot of free Claude Duet capacity available, so I figured I'd use it up as quickly as possible. What else are you asking?

**Claude:** That helps: I shouldn't treat the December spike as growth in maturity. My question was too tangled. What I'm really asking is **what stops when you're not there?**

- **A. Waiting for permission:** the work is done, but nothing moves until you say yes.
- **B. Waiting for direction:** agents finish a task, and nothing tells them what's next.
- **C. Waiting for a messenger:** you carry context between tools, so handoffs only happen when you make them.
- **D. Nothing is really stuck:** it's fine for these projects to pause when you do.

A letter is enough, or two in order.

**DHK:** A and C.

**Claude:** Recorded as confirmed: work stalls mainly on your approval, then on you carrying context. It isn't short of direction, so better backlogs wouldn't be the first fix.

## 4. What do you do before saying yes?

**Claude:** Directly observed in `computational-experiments`:

- The rules require your yes for merging, publishing, spending money, deleting data and changing what personal data is withheld.
- At least 20 of the 75 merged PRs went in within about three minutes of being opened, many of them small fixes.
- Others waited days, including one about publishing business owners' names.

My inference, unverified: one merge rule covers two kinds of decision. For small fixes with passing tests, your yes may be a formality. For privacy, public data and money, it's a real judgment.

When an agent says a small fix is ready and tests pass, what do you do before saying yes? Has that check ever caught something the tests or AI reviewers missed?

**DHK:** Yeah, for sure. When it's a formality, it should just happen. When it's a significant change to surface area, or there's a lot of coordination involved, or money, then I pay attention.

**Claude:** That's nearly a policy already, and your written rules don't make the distinction: every merge waits for you. You didn't say whether your check has caught something the tests missed, so that stays open.

## 5. How does review feedback get back to the author?

**Claude:** Codex and Copilot review your PRs directly. On #622, though, the automated review failed, and the next day a structured review appeared under your name.

My inference, unverified: an agent wrote that review, and you carried it between sessions.

When one agent writes code and another reviews it, how does the feedback get back to the author?

**DHK:** One thing to realize is that a lot of these policies and rules came from Claude dogmatically implementing things I'd said. One good example: identifying information in FCC wireless applications is in the public domain and is not, per se, PII. But because of the rules about confidentiality across repositories, those rules were applied there.

I started from "it's commercial information, so I don't have to worry about it." Then I spent some time on a different question: how reasonable is it to make this publicly visible in a way it likely hasn't been before?

Pretty much all the reviews come from Copilot, Codex or Claude. I have a practice of having a model from a different vendor review the code.

**Claude:** This corrects something I got wrong: I'd been treating your repository rules as your stated intent. From here on, I won't treat a rule as your view unless you confirm it.

## 6. What do you do when Claude takes something too far?

**Claude:** Your cross-vendor review habit is well supported:

- **`wingman`, October–December:** 70 of 103 PRs had review activity, and 54 of those got more commits afterwards. Some of those commits may only be merges from `main`.
- **Handoffs in October** were written out, such as "Claude re-review handover". **In December**, Claude Code posts `@codex review` on the PR itself.

On the FCC data, [#50](https://github.com/dhk/computational-experiments/pull/50) withheld every person's name. The next day, [#84](https://github.com/dhk/computational-experiments/pull/84) proposed a narrower rule: publish owners who already file as a business, plus tower owners with ten or more current registrations.

My inferences, unverified: asking for a review is now automatic, but acting on it may still need you. And on the FCC data, you replaced a blanket rule with a better principle.

When you notice Claude has taken something you said too far, do you correct it in the session, edit the rule or write down the principle? Do you make the same correction again elsewhere?

**DHK:** The improvement in handoffs you're seeing comes from a structural change I made: configuring GitHub so that the agents themselves are part of the process. I forget what that's called. It's repository process hygiene that has been evolving for me.

The vacillation on names in the data was, frankly, me losing context. Claude tends to dive deep, to absolutely rabbit-hole on code, to the point where I lose track of what's happening. I don't like that, but I generally like the results. I'm trying to get better at it.

I'll instruct Claude in the moment to remember the change in the rule, and I rely on that. If I see the problem again, I'll ask for a PR to make sure the rule gets written in the right place for work across repositories.

**Claude:** The term is probably a **GitHub App**; the Codex reviewer appears on your PRs as one.

- **Confirmed:** handoffs improved because you deliberately made agents part of the process.
- **Rejected:** my reading that you replaced the FCC rule with a better principle. You say you'd lost context.
- **New bottleneck:** Claude goes deep and you lose track.

My inference, unverified: that last one may matter more than approvals or handoffs. You want to pay attention to significant changes, but you can only do that if you can still follow the work when one comes up. Handing off more merges without fixing this could make it worse.

## 7. What would have helped when you lost the thread?

**Claude:** A letter is fine.

- **A.** A short check-in before Claude goes deep.
- **B.** An interruption only when a decision changes the outcome.
- **C.** A plain-English recap at the end.
- **D.** A picture or page you could look at any time to see where everything stands.

**DHK:** It's the second one that matters most. Two things would help:

1. A block of text: a plain-English statement of the implications, the outcomes and the alternative decisions.
2. What would be really nice is some sort of graph showing where I am in the journey, and which aspects of the product surface this decision affects.

## 8. Could you decide from this alone?

**Claude:** Here's roughly how that could have looked for the FCC names decision. The details are illustrative.

> **Decision needed: whose names appear in the public tower data?**
>
> These records are already public at the FCC. We'd be making them much easier to search.
>
> | Option | What it means |
> |---|---|
> | Hide all individuals | Safest, but hides some real businesses that filed as a person |
> | **Show likely businesses** (what #84 did) | Shows owners who also file as a business or, for towers, hold ten or more registrations. Some judgment calls at the edges |
> | Show everyone | Most complete, but makes private individuals easy to find |
>
> **To undo it:** needs a full data rebuild, and copies already downloaded can't be recalled.

With it came a small map, drawn as pipeline stages: download → private data → **name rule** → public tables → release.

If that had landed on your phone, could you have made the call from it alone?

**DHK:** Yeah, that looks good. Keeping context about where I am in the journey is pretty helpful. A system map, not dissimilar to a London Underground or SFMTA map, might be an interesting way to show where you are. It's less about which module you're in and more about which part of the product surface area, which concept.

**Claude:** So the brief works, but my map got it wrong: it should show product concepts, not modules. A transit map fits because interchanges show where one decision affects two parts of the product. Here's a sketch using `wingman` [#702](https://github.com/dhk/wingman/pull/702), with station names guessed from PR titles:

![Two transit lines, Getting started and Transcripts, meeting where Setup page connects to Connect Wispr, marked You are here](decision-map.svg)

Read that way, #702 looks like a transcripts change, but it also changes what new users see during setup.

## 9. How would you know if a scheduled job stopped?

**Claude:** The repositories show weekly data refreshes and a nightly redeploy. I've only seen the code, so I don't know whether they're running. If one quietly stopped tonight, how would you find out, and how long might it take?

**DHK:** I wouldn't notice. I just assume things will work. I'd like to be notified, probably in Muse, which is where I do my daily chief-of-staff coordination.

**Claude:** That's a clear gap: you have recurring work, but nothing tells you whether it's running. It matters for the score, because sustained responsibility needs evidence that the work is still getting done, not just a schedule. A job that never starts can't send its own failure notice, so silence needs an alert too.

## 10. What did working with AI look like before April?

**Claude:** The earliest repository I can see starts on April 29, and Claude is already credited on 19 of its first 36 commits. So your starting point is before anything I can observe. What did it look like?

**DHK:** Take a look at the Reading with Ears repo. That was work I did back in February, and it's pretty instructive about my level of skill at the time. Also look at the Adventures in AI repo, which is where the Reading with Ears work began. I mention both because I refactored a lot of the Reading with Ears code in one big swoop, in late Q4, I think it was.

**Claude:** That moves your visible starting point back to August 2024, and shows the biggest change in how you work.

| When | What it shows |
|---|---|
| Aug 2024 | First visible AI use: a commit titled "summary of analysis, generated by Claude" |
| Mar 21–28, 2026 | The podcast pipeline begins, with commits like "autopoll and timeout", "hardening" and "fixup process" |
| Mar 29 | You add a skill where Claude and Codex review each other's work |
| Apr 27 | Claude rebuilds the pipeline around one skill in a day |
| Nov 14 | You open an epic, four urgent fixes and a set of numbered work items |
| Nov 15–25 | 21 of the 22 rewrite PRs merge, all from Codex branches. The last merges on December 22 |

*The last row corrects the original, which was unclear about which PRs merged when.*

I found no commits from February, so that work either wasn't committed or happened in a different month.

In March, the commits look like fixing problems as they appeared. In November, 17 architecture decisions came first, with your answers recorded word for word. Work items had scope and acceptance criteria, and the final test simulated a whole week, including failures.

My inference, unverified: this is your best orchestration so far. You made the big decisions up front, so agents could run without you carrying context between them.

Other explanations: rewriting something you already understood is easier than exploring something new, or an agent wrote the plan and you mostly approved it.

## 11. What made the November rewrite different?

**Claude:** Did you keep the thread better than on the FCC work? If so, was it deciding things up front, already knowing the product, or something else?

**DHK:** A lot of the formalism and structure came about in response to two things:

1. My increasing dismay at the chaos that was intruding: my lack of control and oversight, because I had multiple projects going on.
2. Frankly, just the capability of the tools to do a better job.

As I realized that my job needed to be to orchestrate and oversee rather than partner with, I started thinking about the different ways I could introduce process control, governance, guidelines and reproducibility into the process.

**Claude:** That gives me the turning point in your own words. You didn't say whether you kept the thread better during the rewrite, so that stays open. The interview is done.

Next: [the report](report.md).
