# Data card

Both sets here are small pilots for choosing models and question sources. They are **not** the dataset for
training or testing the router, and must not be mixed into it.

## `pilot/` (60 questions)

- 20 questions, each in English, Hindi and Hinglish, written by an AI assistant for this project.
- Not reviewed by a Hindi speaker.

## `pilot_hard/` (60 questions)

- 20 questions sampled with a fixed seed from **MMLU-Pro**, up to 10 options each.
  Source: https://huggingface.co/datasets/TIGER-Lab/MMLU-Pro, revision `b189ec765a`. Licence: MIT.
- Filter: 10 options, at most 450 characters, fixed number for each category (`ml/build_hard_pilot.py`).
- Changes: instructions added; Hindi and Hinglish versions translated by an AI assistant (`translations.json`)
  and **not reviewed by a Hindi speaker**. English text is unchanged, including its scanning errors.
- Multiple choice only, and mostly maths and science. Answer keys are the benchmark's own and may contain
  mistakes; question 1050 looks debatable.
- The questions are public, so a model may have seen them in training.

## Sources looked at and not used (2027-01-01)

| Source | Why not |
|---|---|
| `sarvamai/mmlu-indic` (MIT) | The romanised Hindi has missing rows and errors such as "argon pipe" for "organ pipe" |
| `sarvamai/gsm8k-indic`, `LinguaLift/IndicMMLU-Pro` | No licence stated in the dataset's tags |
| `ai4bharat/MILU` | Access needs approval |
