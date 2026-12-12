# Documentation written for AI agents

- **Experiment:** 001 (FCC ASR and ULS)
- **Date:** 2026-12-06
- **Status:** proposed in this PR; nothing published. Stacked on PR 76, which brings
  `bigquery/dataset.yml` and the Hugging Face stager to main.

## Question

The owner, 2026-12-06: follow the established Doc Watson conventions, and add
"documentation that is intended for AI to consume". People rightly dislike
AI-generated documentation because it is hard for humans to read, but documentation
*for* AI is a different thing: closer to context snapshots, memory or a semantic layer.

## What Doc Watson already says

The [Doc Watson standard](https://github.com/dhk/doc-watson/blob/main/docs/standard.md)
(version 0.3.0) is the convention this repository follows. Three of its rules decide
the shape here:

1. *Mutable facts have one authority; other documents link* (principle 6). The card and
   the BigQuery descriptions already come from `bigquery/dataset.yml` and the column
   files (issue #67). The agent layer must come from the same place, or the three
   audiences drift apart.
2. *Machine contracts exist because a tool parses the repository* (trigger rule). The
   agent files are parsed by agents and programs, so they are a machine contract and
   need a stable, versioned shape (`format`, `format_version` in `semantics.json`).
3. *Executable claims are verified or labelled unverified* (principle 4, evidence model).
   A worked query in agent documentation is an executable claim. Here every one runs on
   the release's own files when staging, and the published result says which engine
   and release it ran on. The BigQuery spelling is the same SQL but was not run by the
   stager, and the file says so.

The standard's *agent memory* concern covers agents that return to work on a
repository (CLAUDE.md, AGENTS.md). Nothing in it covers agents that consume a
published artifact, such as a dataset, from outside. That is the owner's addition.
Proposed for Doc Watson, not done: a trigger rule "add agent context when outside agents
consume a published artifact", scored under machine contracts.

## Design

```mermaid
flowchart LR
  Y[bigquery/dataset.yml<br/>sections, tables, notes,<br/>agents.rules, agents.questions] --> G[fccasr hf-stage]
  C[columns.yml<br/>uls_columns.yml] --> G
  P[staged Parquet] --> G
  Y --> D[fccasr ddl / describe]
  C --> D
  G --> CARD[README.md card<br/>people]
  G --> L[llms.txt<br/>index for agents]
  G --> X[agents/CONTEXT.md<br/>one-fetch context]
  G --> J[agents/semantics.json<br/>same, as data]
  D --> BQ[BigQuery table and<br/>column descriptions]
```

So what: an agent that lands on any of the three surfaces (Hugging Face page, raw
files, BigQuery `INFORMATION_SCHEMA`) gets the same grain, keys, joins and traps, and a
change to a fact is made once.

What is new in `dataset.yml`:

| Key | Holds | Reaches |
|---|---|---|
| `tables.<t>.notes` | The trap to avoid in that table (filter one snapshot, use `is_current`, null name means withheld) | Card, BigQuery table description, CONTEXT.md, semantics.json |
| `agents.rules` | Six imperatives for every query, each restating a fact held elsewhere in the file or the column text | llms.txt, CONTEXT.md, semantics.json |
| `agents.questions` | Worked questions with portable SQL and snapshot placeholders | CONTEXT.md and semantics.json, with the result on this release |

What each output file is for:

- **`llms.txt`** follows the [llms.txt proposal](https://llmstxt.org/): an H1, a summary
  blockquote, then H2 lists of links. Links are pinned to the release tag, so an agent
  never mixes releases.
- **`agents/CONTEXT.md`** is the whole context in one fetch, written compressed: rules,
  locations, every table with grain, keys, joins, notes and every column, the worked
  questions with results, and the provenance, privacy and limitation sections.
- **`agents/semantics.json`** is the same content as data, for programs and for vendors
  building their own semantic layer on top.

Guards, in the stager: a worked question that fails stops the stage, and so does one
that returns a name column (`entity_name`, `licensee_name`) or a contact column,
because its rows are published.

## Not done, on purpose

- **Croissant** is not hand-written. Hugging Face generates Croissant JSON-LD for every
  dataset it can convert to Parquet, at `/api/datasets/{repo}/croissant`, with columns
  taken from the Parquet files
  ([Hugging Face docs](https://huggingface.co/docs/dataset-viewer/croissant)). Issue #70
  tracks checking what it produces for this release.
- **A pointer from the BigQuery dataset description to the agent files** waits until
  the Hugging Face repository is public; until then the link would not open for anyone
  else. The table notes already reach BigQuery.
- **`llms.txt` at the map's root** (fcc-wireless.dhk.io/llms.txt), the place the
  proposal expects it, is a small follow-up to `fccasr publish`.
- **A formal semantic-layer format** (metrics, dimensions, entities) is left to the
  vendor extension point, so the owner does not have to pick one standard for everyone.

## Before or after Hugging Face goes public

Recommended before. The private upload on 2026-12-06 already carries the tag
`snapshot-2026-11-29`, and the card tells users to pin it. While the repository is
private, restaging and moving that tag affects no one. After it is public, adding the
agent files means either moving a tag people may have pinned, which breaks the
reproducibility the card promises, or leaving that release without them until the next
snapshot. The change adds files and text only; it changes no data.
