# Data card

`main/` is the dataset for training and testing the router. The two pilot sets were only for choosing models
and sources. They are not mixed into it, and a test checks that.

## `main/` (500 different questions)

200 English, 150 Hindi, 150 Hinglish. Split: 250 train, 50 validation, 200 test. No question is a translation
or variant of another, so each has its own `group_id`.

| Type | English | Hindi | Hinglish | Source and licence |
|---|---|---|---|---|
| Which request is this? | 50 | 38 | | [MASSIVE 1.1](https://github.com/alexa/massive), CC BY 4.0 |
| | | | 38 | [Hinglish-TOP](https://github.com/google-research-datasets/Hinglish-TOP-Dataset), Apache 2.0 |
| Copy a name from a message | 40 | 30 | | MASSIVE 1.1 |
| | | | 30 | Hinglish-TOP |
| Everyday arithmetic | 35 | 26 | 26 | [GSM8K](https://huggingface.co/datasets/openai/gsm8k) test set, MIT |
| General knowledge | 25 | 18 | 18 | [ARC-Easy](https://huggingface.co/datasets/allenai/ai2_arc) test set, CC BY-SA 4.0 |
| Answer in a set format | 10 | 8 | 8 | Written by an AI assistant for this project |
| Hard exam questions | 40 | 30 | 30 | [MMLU-Pro](https://huggingface.co/datasets/TIGER-Lab/MMLU-Pro), MIT |

- **Mix:** 80% everyday and 20% hard, fixed in `config/dataset_mix.yaml` before any question was chosen. The
  reasons are in that file.
- **Hindi and Hinglish requests** were written or localised by people. For Hindi we kept only rows that every
  MASSIVE judge rated well.
- **Hindi and Hinglish arithmetic, knowledge and exam questions** (148) were translated from English by an AI
  assistant. The owner read the wording of a random 100 of the 300 Hindi and Hinglish questions on 2027-01-01.
  They did not check the hard maths and science answers. The other 200 were not reviewed by a person.
- **Choosing rows:** shuffled with a fixed seed, then read one by one. Faulty or unclear rows were skipped before
  any model answered. Reasons are in `main/selection.yaml`. Answer keys were checked by an AI assistant, which
  found wrong keys in MMLU-Pro questions 707, 7895 and 9709.
- **Eight exam questions were replaced** after that review and before any model answered: three the owner named
  and five found by an AI assistant that worked through all the others. Reasons are in `main/selection.yaml`.
  The new ones keep the same language, type and split. Their translations were not reviewed by a person.
- **Frozen** on 2027-01-01. Checksums are in `main/frozen.json`, and a test fails if a question changes.
- **Changes to sources:** instructions added to every question. Small clarifications in some translations, such as
  stating that bankers' interest uses 360 days (98), which side is the front (599) and a clearer start (11584).
- **Hindi has no traffic requests.** MASSIVE had only one clean one, and it was unclear.
- **Sharing:** the ARC-Easy questions and our translations of them stay under CC BY-SA 4.0.
- **Limits:** exam questions all have number or formula options, so they are mostly maths and science. There is no
  open-ended writing or advice. The sources are public, so a model may have seen them in training.
- Rebuild with `uv run python -m ml.build_dataset`. Downloads are checked against fixed checksums.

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
| `facebook/belebele` (CC BY-SA 4.0) | The romanised Hindi was converted by machine: "Fnome chrome" for Phnom Krom |
| `CohereLabs/include-base-44` (Apache 2.0) | Some Hindi questions are garbled |
