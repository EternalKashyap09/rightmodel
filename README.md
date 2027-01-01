# RightModel

An API that sends each question to a small or a large language model, tested in English, Hindi and Hinglish.

**[See the results page](https://eternalkashyap09.github.io/rightmodel/)**, with charts and 12 recorded examples. Demo video: TBD. There is no live demo, because the 4B model would need a paid host.

## Main result

<!-- results:start -->
**In short: the router works, but not well enough.** With these two models, always using the larger one is the better choice.

**Bad**
- On 200 test questions it was right 95.5% of the time, against 98.5% for always using the 26B model. That is
  3.0 points lower (0.0 to 6.5). The target, set before the test, was at most 2.
- It saved only 8.0% (5.1 to 12.3%), estimated at list price. Even a perfect router would have saved 33.1%.
- It cannot tell which *everyday* questions the 4B model will get wrong. All of its lost accuracy is there: 94.4%
  against 98.1%.

**Good**
- It was clearly more accurate than random routing with the same share of 26B calls, by 8.5 points (5.3 to 11.8).
- It was clearly more accurate than sending long questions to the 26B model, by 5.0 points (1.0 to 9.0). The difference in cost was too small to be sure of.
- It sent every hard question to the 26B model, and all 40 were answered correctly. The 4B model alone got 30% of them.

Brackets hold 95% confidence intervals.

![Accuracy and saving of every option, with 95% confidence intervals](artifacts/results.svg)

| Option | Accuracy | Saving against always 26B | Sent to 26B | Escalated | Mean wait |
|---|---|---|---|---|---|
| Always 4B | 73.5% (67.0 to 79.5%) | 58.1% (45.4 to 68.9%) | 0% | 0% | 18.9 s |
| Always 26B | 98.5% (96.5 to 100.0%) | 0.0% | 100% | 0% | 6.6 s |
| Random, same share | 87.0% (83.9 to 89.8%) | 26.7% (20.9 to 31.7%) | 54% | 0% | 12.2 s |
| Length rule | 90.5% (86.5 to 94.5%) | 10.8% (6.7 to 16.4%) | 62% | 0% | 6.5 s |
| Option-count rule | 87.5% (82.5 to 92.0%) | 18.7% (12.0 to 27.7%) | 20% | 0% | 7.4 s |
| Router | 95.5% (92.5 to 98.0%) | 8.0% (5.1 to 12.3%) | 54% | 0% | 6.3 s |
| **Router + checker** | 95.5% (92.5 to 98.0%) | 8.0% (5.1 to 12.3%) | 54% | 0% | 6.3 s |
| Perfect choice (impossible in practice) | 99.5% (98.5 to 100.0%) | 33.1% (21.2 to 47.5%) | 26% | 0% | 7.2 s |

The [results page](https://eternalkashyap09.github.io/rightmodel/) has results by language and type of question, and recorded examples.
<!-- results:end -->

The project is still useful as a worked example of measuring this honestly, and the API works with any two models.

## How it works

```mermaid
flowchart LR
    Q[Question] --> L[Key, limits, budget, cache]
    L --> R{Router: will the 4B model be right?}
    R -- likely --> C[4B model]
    R -- may fail --> S[26B model]
    C --> K{Checker: does the answer look broken?}
    K -- no --> A[Answer, cost and reason]
    K -- yes --> S
    S --> A
```

- **Router:** logistic regression on a multilingual sentence embedding and nine simple features, such as length and language.
  It gives the chance that the 4B model will be right.
- **Checker:** fixed rules for empty, cut-off, refused or badly formatted answers. It asks the 26B model at most once.
- **If something breaks:** if one model is down the other answers. If the router cannot load, the 26B model answers everything.

## Quick start

You need [Docker](https://www.docker.com/products/docker-desktop/). The first build downloads about 135 MB for the router.

```
docker compose up --build --wait
docker compose exec api python -m scripts.create_api_key create my-app
```

Open http://localhost:8000. This starts in fake mode: the routing is real, the answers are canned, and no AI key is needed.

For real answers:
1. Install [Ollama](https://ollama.com/download) and run `ollama pull gemma3:4b` (3.3 GB).
2. Copy `.env.example` to `.env`. Set `PROVIDER_MODE=real` and `GEMINI_API_KEY`, which is free from
   [Google AI Studio](https://aistudio.google.com/apikey).
3. Run the first command again.

## API example

```
curl http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer YOUR_KEY" -H "Content-Type: application/json" \
  -d '{"model": "auto", "messages": [{"role": "user", "content": "India ki capital kya hai?"}]}'
```

- `model` is `auto`, `cheap` or `strong`. The reply follows the OpenAI chat format and adds a `rightmodel` object with the
  chosen model, the reason, and the cost and saving estimated at list price.
- With `"stream": true` the router works but the checker does not, because text already sent cannot be taken back.
- `GET /v1/stats` shows your own totals. `GET /docs` lists every route.

## Evaluation method and limits

- 500 different questions: 250 to train, 50 to set the threshold, 200 to test. The test set was locked before any model
  answered it, and scored once.
- Answers are scored automatically against known answers. Intervals come from a paired bootstrap.
- The questions are short with one right answer. All hard ones come from one exam-style source, so the router may be
  recognising that style. Advice and writing were not tested.
- An AI assistant translated 148 of the Hindi and Hinglish questions, and one person read 100 of the 300.

Repeat it from the saved answers, without calling any model:

```
uv sync
uv run python -m scripts.get_embedding_model
uv run python -m ml.train
uv run python -m ml.evaluate
uv run python -m ml.report
uv run python -m ml.build_site
```

## What I would do next

- Try a pair with a bigger price gap. The "perfect choice" row above shows how little there was to gain here.
- Collect more everyday questions that the small model gets wrong, which is where this router is weak.
- Use hard questions from several sources, so the router cannot learn one exam's style.
- Set the threshold on more than 50 questions.

## Credits

- **Data:** MASSIVE 1.1 (CC BY 4.0), Hinglish-TOP (Apache 2.0), GSM8K (MIT), MMLU-Pro (MIT) and ARC-Easy (CC BY-SA 4.0, which
  also covers our translations of it). Details are in [data/DATA_CARD.md](data/DATA_CARD.md).
- **Embedding model:** [multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small) (MIT), in the
  [ONNX form by Xenova](https://huggingface.co/Xenova/multilingual-e5-small).
- Built with the help of AI coding tools. Code licence: MIT.
