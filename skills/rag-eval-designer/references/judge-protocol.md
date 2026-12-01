# Model-judge protocol (calibrate before trusting)

1. Write a rubric of binary criteria, for example: "Every factual claim is supported by the provided context: yes/no", "The answer addresses the question asked: yes/no", "The answer states it cannot answer when the context lacks the information: yes/no". Binary criteria are more stable than 1-10 scales.
2. Ask the judge to quote the supporting context sentence for every yes. No quote means no.
3. Hand-label 50 diverse outputs yourself. Run the judge. Compute agreement (raw agreement and Cohen's kappa). Rough reading of kappa: below 0.4 weak, 0.4-0.6 moderate, 0.6-0.8 good, above 0.8 very good. Revise the rubric until agreement is at least good, and re-check after every rubric or judge-model change.
4. Controls: temperature 0; randomise answer order in pairwise comparisons; do not let answer length influence the verdict (state it in the rubric); use a different model family from the generator when possible; keep the judge prompt versioned.
5. Report judge agreement next to every judged metric. If it is unknown, say so.
6. Re-audit: every month, hand-check 20 judged items to catch drift.

## Judge prompt skeleton
Role and task in one sentence; the question; the retrieved context (clearly delimited and labelled as data); the answer to grade; the criteria list; the required output as JSON with a boolean and a quote per criterion; instruction to grade only the text provided.
