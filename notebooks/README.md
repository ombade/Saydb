# Notebooks

One notebook per idea, numbered in run order. They import reusable code from `proto/`, so a notebook holds only the demonstration and its numbers.

- The first cell is Markdown titled "What this proves".
- The last cell is Markdown titled "Result" and states the numbers in plain words, with the date. Outputs are stripped on commit, so this cell is the record.
- A notebook has to run top to bottom with "Restart and run all".
- Never print a password, a key or a connection string.

Run `make up` first, then `uv run jupyter lab`. To run one without opening it:

```
uv run jupyter execute notebooks/00_setup_and_smoke.ipynb
```

| Notebook | Idea |
| --- | --- |
| `00_setup_and_smoke` | all three databases answer as the read role, and so does the model, from the cache the second time |
| `01_guard_and_readonly` | the guard's verdicts, and the read role refusing writes without it |
| `02_baseline_full_schema` | the whole schema in one prompt, on ten questions |
| `03_eval_harness` | the gold SQL scores 100%, and what the baseline scores on all 60 questions |
| `08_fanout_and_result_checks` | joins that make an aggregate count rows twice, and results that look wrong |
| `09_writes` | propose, approve and execute the 12 write requests, a race, and a second execute |
