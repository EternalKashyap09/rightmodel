"use strict";
// The question box on the live page. Uses helpers from results.js.

const REASONS = {
  router_cheap_likely_ok: "The router expected the 4B model to get this right.",
  router_cheap_may_fail: "The router thought the 4B model might get this wrong.",
  router_unavailable: "The router could not load, so the 26B model answers everything.",
  router_error: "The router failed on this question, so the 26B model answered.",
  cheap_model_unavailable: "The 4B model was not available, so the 26B model answered.",
  strong_model_unavailable: "The 26B model was not available, so the 4B model answered. This answer is more likely to be wrong.",
};

function explain(info) {
  if (REASONS[info.reason]) return REASONS[info.reason];
  if (info.reason.endsWith("_strong_model_unavailable")) return "The 4B answer looked faulty, but the 26B model was not available.";
  if (info.reason.startsWith("checker_")) return "The 4B answer looked faulty, so the 26B model was asked as well.";
  return info.reason;
}

function money(usd) {
  if (usd === 0) return "$0";
  return `${usd < 0 ? "-" : ""}$${Math.abs(usd).toFixed(6)}`;
}

function showAnswer(data) {
  const info = data.rightmodel;
  const big = info.route === "strong";
  const facts = element("dl");
  const fact = (name, value) => {
    const box = element("div");
    box.append(element("dt", name), element("dd", value));
    facts.append(box);
  };
  if (info.p_cheap_ok !== null) fact("Chance the 4B model is right", percent(info.p_cheap_ok, 0));
  fact("Time", info.cache_hit ? "Saved answer" : `${(info.latency_ms / 1000).toFixed(1)} s`);
  fact("Cost, estimated at list price", money(info.estimated_cost_usd));
  fact("Estimated saving against 26B", money(info.estimated_saving_usd));
  const parts = [
    element("p", `Answered by the ${big ? "26B" : "4B"} model (${data.model})`, "who"),
    element("p", explain(info), "quiet"),
    element("p", data.answer, "answer"),
  ];
  if (data.cut_off) parts.push(element("p", "The answer was cut off at the demo's length limit.", "quiet"));
  $("reply").replaceChildren(...parts, facts);
}

function showError(message, hint) {
  $("reply").replaceChildren(element("p", message, "error"), element("p", hint, "quiet"));
}

function explainError(response, body) {
  const code = body?.error?.code;
  const wait = Number(response.headers.get("Retry-After"));
  if (response.status === 429) {
    const minutes = Math.ceil(wait / 60);
    showError("You have reached the question limit.", minutes ? `Try again in about ${minutes > 90 ? `${Math.ceil(minutes / 60)} hours` : `${minutes} min`}.` : "Try again later.");
  } else if (response.status === 402) {
    showError("The demo has used up today's budget.", "It starts again tomorrow (UTC). The results below are still here.");
  } else if (code === "demo_off") {
    showError("The demo is switched off right now.", "The results below are still here.");
  } else if (response.status === 422) {
    showError("That question cannot be sent.", body?.error?.message ?? "Shorten it and try again.");
  } else {
    showError("No answer this time.", body?.error?.message ?? "Try again in a minute.");
  }
}

let maxChars = 500;
function updateCount() {
  const left = maxChars - $("question").value.length;
  $("count").textContent = `${left} characters left`;
}

$("question").addEventListener("input", updateCount);
for (const button of document.querySelectorAll(".examples button")) {
  button.addEventListener("click", () => {
    $("question").value = button.textContent;
    updateCount();
    $("question").focus();
  });
}

$("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const question = $("question").value.trim();
  if (!question || $("send").disabled) return;
  const reply = $("reply");
  $("send").disabled = true;
  reply.hidden = false;
  reply.setAttribute("aria-busy", "true");
  reply.replaceChildren(element("p", "Waiting for an answer. This can take up to a minute.", "quiet"));
  try {
    const response = await fetch("/demo/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
    const body = await response.json().catch(() => null);
    if (response.ok && body) showAnswer(body);
    else explainError(response, body);
  } catch {
    showError("The server could not be reached.", "Check your connection and try again.");
  } finally {
    $("send").disabled = false;
    reply.setAttribute("aria-busy", "false");
  }
});

document.addEventListener("page-data", (event) => {
  maxChars = event.detail.max_question_chars;
  $("question").maxLength = maxChars;
  updateCount();
});
updateCount();
