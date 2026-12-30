# RightModel

An API that sends each question to the cheapest LLM that can answer it well, in English, Hindi and Hinglish.

**Status: in development.** The API works with a simple hand-written rule. The trained router, its
evaluation and the live demo are not built yet. Results: TBD.

## Quick start

You need [Docker](https://www.docker.com/products/docker-desktop/).

```
docker compose up --build
docker compose exec api python -m scripts.create_api_key create my-app
```

This starts in fake mode: answers are canned and no AI key is needed. For real answers, copy
`.env.example` to `.env`, add your keys, set `PROVIDER_MODE=real`, and start again.

## Example

```
curl http://localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer YOUR_KEY" -H "Content-Type: application/json" \
  -d '{"model": "auto", "messages": [{"role": "user", "content": "India ki capital kya hai?"}]}'
```

`model` is `auto`, `cheap` or `strong`. The reply follows the OpenAI chat format and adds a `rightmodel`
object that says which model answered, why, and the estimated cost at list price.

Built with the help of AI coding tools. Licence: MIT.
