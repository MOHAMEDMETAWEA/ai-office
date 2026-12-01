# Leakage checklist

Ask of every feature: "Would this value be known at the moment the prediction is made, in production?" If not, it leaks.

## Common sources
- **Target in disguise:** a column computed from the label (status after the outcome, refund flag for a fraud label, discharge code for a diagnosis label).
- **Future information:** aggregates that include events after the prediction time; features joined with the latest snapshot instead of the snapshot at that time.
- **Duplicates across splits:** identical or near-identical rows in train and test inflate scores.
- **Group leakage:** several rows of the same entity on both sides of the split.
- **Preprocessing leakage:** scaling, imputing, encoding, feature selection or target encoding fitted on all data before splitting.
- **Identifier leakage:** IDs, row numbers or file names that correlate with the label because of how data was collected.
- **Collection artefacts:** different sources or sensors per class; watermarks; time-of-day patterns.

## Detection
Single-feature models: if one feature alone predicts nearly perfectly, investigate it. Compare train and test performance gaps. Check feature importance for implausible leaders. Re-run with a strictly time-ordered split.

## Rule of thumb
Suspiciously high performance is a bug until proven otherwise.
