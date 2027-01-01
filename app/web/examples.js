"use strict";
// The recorded examples on the results page. Uses helpers from results.js.

const LANGUAGE_CODES = { English: "en", Hindi: "hi", Hinglish: "hi-Latn" };

function exampleCard(example) {
  const card = element("article", undefined, `example ${example.good ? "good" : "poor"}`);
  card.append(element("p", `${example.good ? "\u2713" : "\u2717"} ${example.outcome}`, "outcome"));
  const question = element("p", example.question, "asked");
  question.lang = LANGUAGE_CODES[example.language];
  card.append(question);

  const facts = element("dl");
  const fact = (name, value) => {
    const box = element("div");
    box.append(element("dt", name), element("dd", value));
    facts.append(box);
  };
  fact("Sent to", `${example.sent_to} model`);
  fact("Predicted chance 4B is right", percent(example.p_cheap_ok, 0));
  fact("Correct answer", example.expected);
  for (const [name, a] of Object.entries(example.answers)) fact(`${name} answered`, `${a.final} ${a.correct ? "\u2713" : "\u2717"}`);
  fact("Cost, estimated at list price", `$${example.cost_usd.toFixed(6)}`);
  fact("Time when recorded", `${(example.wait_ms / 1000).toFixed(1)} s`);
  card.append(facts);

  const details = element("details");
  details.append(element("summary", `Full recorded answer from the ${example.sent_to} model`), element("p", example.full_answer, "answer"));
  card.append(details, element("p", `${example.language}. Source: ${example.source}`, "quiet"));
  return card;
}

document.addEventListener("page-data", (event) => {
  const { wrong, questions } = event.detail.mistakes;
  $("mistake-rate").textContent = `in the whole test, ${wrong} of the router's ${questions} answers were wrong (${percent(wrong / questions)}).`;
  $("examples-list").replaceChildren(...event.detail.examples.map(exampleCard));
});
