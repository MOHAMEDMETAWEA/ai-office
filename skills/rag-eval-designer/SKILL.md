---
name: rag-eval-designer
description: Designs and runs a rigorous evaluation of a RAG system: golden set, retrieval metrics with confidence intervals, groundedness checks, stage-by-stage failure diagnosis and regression gates.
version: 1
---
# RAG evaluation designer

## When to use
Use when someone asks whether a retrieval-augmented pipeline is good, why it answers wrongly, whether a change (chunk size, embedding model, reranker, prompt, generator) helped, or how to set up regression tests. Not needed for plain chat without retrieval.

## Collect first (ask once, then state your assumptions)
1. Task and stakes: question types, languages, what a wrong answer costs.
2. Corpus: size, formats (tables, PDFs, code), update rate.
3. Pipeline: chunking, embedding model, index, hybrid search, reranker, top-k fed to the generator, prompt, generator model.
4. Existing data: real user queries, logs, any labelled examples.
5. Constraints: budget per evaluation run, who can label.

## Procedure
### 1. Define success and failure modes
Write 3-5 measurable targets, for example "recall@5 >= 0.85", "every claim supported by retrieved text in >= 95% of answers", "correct refusal on unanswerable questions >= 90%". Classify failures with the taxonomy in `references/golden-set-guide.md` (retrieval miss, bad ranking, context overload, hallucination despite good context, wrong refusal, over-refusal, stale source, citation error, multi-hop failure, format failure).

### 2. Build the golden set (this decides the quality of everything else)
- Size: 100-300 answerable questions for a first reliable signal. Below 30, differences are noise. Add >= 15% unanswerable and >= 10% multi-hop or comparison questions.
- Sources in order of value: real user queries, expert-written questions, synthetic questions generated from chunks. Label synthetic ones as such, paraphrase them, and add distractors: questions generated from a chunk share its wording and inflate retrieval scores.
- Per item: question, short gold answer, gold evidence ids (stable chunk or document ids, several valid ones allowed), type, difficulty, answerable flag.
- Split: dev (iterate freely) and a frozen test split (never tune on it).
- Label quality: two people label 20% of items; measure agreement; resolve and write down the guideline.
- Keep golden questions out of prompts, few-shot examples and any fine-tuning data.

### 3. Evaluate retrieval with the script
Export one JSON line per query: `{"query_id": "q1", "relevant": ["d1"], "retrieved": ["d9", "d1"]}` (add `"gains"` for graded relevance; empty `relevant` marks an unanswerable query). Call the tool `run_skill_script` with `script` set to `rag_metrics`, `input` set to those JSON lines and `args` set to `["--k", "1,3,5,10"]`. The tool runs this skill's own `scripts/rag_metrics.py` on the text you pass; you never run shell commands yourself.
- Recall@k at the k you actually feed the generator is the ceiling of answer quality.
- MRR shows how early the first good chunk appears; nDCG handles graded relevance; Precision@k shows noise in the context.
- Ignore differences smaller than the bootstrap interval. Report by slice (question type, document type, language), not only the average.

### 4. Evaluate generation
Score separately: correctness against the gold answer, groundedness (every claim supported by the retrieved text, checked claim by claim), relevance, completeness, refusal correctness, citation accuracy (the cited chunk really supports the sentence), format compliance. Calibrate any model-based judge first (`references/judge-protocol.md`). Run the generator once with the GOLD evidence ("oracle context"): the gap between oracle accuracy and pipeline accuracy is the loss caused by retrieval and context packing.

### 5. Diagnose by stage
| Symptom | Likely cause | Cheapest experiment |
|---|---|---|
| Recall@k low although the evidence exists | chunking too coarse/fine, embedding mismatch (domain, language), missing filters, vague queries | hybrid keyword+dense search, structure-aware chunks with overlap, query rewriting, inspect 20 chunks by eye |
| Recall@50 high but Hit@1 and Precision@5 low | ranking | add or tune a cross-encoder reranker |
| Recall high, oracle high, pipeline low | context packing | lower k, deduplicate, reorder, compress |
| Oracle accuracy also low | generator or prompt | clearer instructions, quote-then-answer, stronger model, structured output |
| Answers to unanswerable questions | no abstention rule | explicit rule plus retrieval-score threshold, test with unanswerable set |
| Too many refusals | threshold too strict | relax, add examples, re-measure both error types |
| Multi-hop failures | single-shot retrieval | question decomposition or iterative retrieval |
| Out-of-date answers | stale index | freshness metadata, recency boost, refresh schedule |
Change ONE thing per experiment and log it.

### 6. Regression gate and monitoring
Freeze the test split. Define floors and allowed drops (a metric may not fall by more than its interval width or 2 points, whichever is larger). Run on every retriever, prompt, model or corpus change and store results with a hash of the configuration. Each week label 30 real production queries to detect drift.

## Output format
1. Verdict in two lines. 2. Setup (data sizes, configuration, assumptions). 3. Retrieval table with intervals and slices. 4. Generation table. 5. Failure breakdown: top three causes with counts and example ids. 6. Ranked experiments by expected gain and effort. 7. Limits: sample size, synthetic share, judge agreement.

## Pitfalls
- Scoring only end-to-end accuracy: you cannot tell where it fails.
- Evaluating on questions generated from the same chunks that are searched.
- Reporting averages without intervals or slices.
- Tuning on the test split.
- Uncalibrated model judges, or a judge that is the same model as the generator.
- Ignoring unanswerable questions.
- Chunk ids that change between runs: derive ids from content so evidence labels stay valid.
- Comparing runs against different corpus versions.

## Files in this skill

Reference files ship with the skill. Read one with the tool `load_skill_file`: `name` is `rag-eval-designer`, `path` is the file below.
- `references/golden-set-guide.md`
- `references/judge-protocol.md`

Scripts ship with the skill and are run for you by the tool `run_skill_script`; you never execute them directly.
- `scripts/rag_metrics.py`
