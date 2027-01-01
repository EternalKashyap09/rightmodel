"use strict";

const $ = (id) => document.getElementById(id);
const percent = (v, digits = 1) => `${(v * 100).toFixed(digits)}%`;
const range = ([low, high], digits = 1) => `${(low * 100).toFixed(digits)} to ${(high * 100).toFixed(digits)}%`;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text; // Never HTML: answers come from a model.
  if (className) node.className = className;
  return node;
}

// --- The question box ---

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

// --- Results ---

function table(id, heads, rows) {
  const top = element("tr");
  for (const head of heads) {
    const cell = element("th", head);
    cell.scope = "col";
    top.append(cell);
  }
  const body = element("tbody");
  for (const { cells, main } of rows) {
    const row = element("tr", undefined, main ? "main" : "");
    cells.forEach((value, i) => {
      const cell = element(i ? "td" : "th");
      if (!i) cell.scope = "row";
      const [text, small] = Array.isArray(value) ? value : [value];
      cell.append(text);
      if (small) cell.append(element("small", small));
      row.append(cell);
    });
    body.append(row);
  }
  const head = element("thead");
  head.append(top);
  $(id).replaceChildren(head, body);
}

// With no errors at all, resampling cannot show any uncertainty, so "100 to 100%" would mislead.
const known = (e) => e.ci95[0] !== e.ci95[1];
const withRange = (e, digits = 1) => [percent(e.value, digits), known(e) ? range(e.ci95, digits) : ""];

function showVerdict(r) {
  const ours = r.systems.router_checker;
  const strong = r.systems.always_strong;
  const lost = strong.accuracy.value - ours.accuracy.value;
  const met = lost <= r.quality_margin + 1e-9;
  $("verdict").textContent = met
    ? "Yes, on this test: the router saved money and stayed within its quality target."
    : "Not well enough. The router saved a little money but missed its quality target.";
  const gap = ours.accuracy_minus_always_strong;
  $("verdict-detail").textContent =
    `On ${r.questions} test questions it was right ${percent(ours.accuracy.value)} of the time, against ` +
    `${percent(strong.accuracy.value)} for always using the 26B model, and cost ${percent(ours.saving_vs_always_strong.value)} less. ` +
    `We allowed a drop of ${r.quality_margin * 100} points and it lost ${(lost * 100).toFixed(1)} ` +
    `(95% confidence interval: ${Math.abs(gap.ci95[1] * 100).toFixed(1)} to ${Math.abs(gap.ci95[0] * 100).toFixed(1)}). ` +
    (!met && -gap.ci95[1] <= r.quality_margin ? "The true drop could still be within the limit, but this test does not show that it is. " : "") +
    (met ? "" : "With these two models, we would simply use the 26B model.");
}

const PLACES = {
  always_cheap: [-12, -10, "end"], always_strong: [-2, -14, "start"], random: [12, -10, "start"],
  length_rule: [12, -10, "start"], options_rule: [-4, 24, "middle"], router_checker: [13, 5, "start"], perfect: [0, 22, "middle"],
};
const SHORT = { random: "Random", router_checker: "Router", perfect: "Perfect", options_rule: "Options rule" };

function showOptions(r) {
  const s = { ...r.systems };
  const same = s.router.accuracy.value === s.router_checker.accuracy.value && s.router.saving_vs_always_strong.value === s.router_checker.saving_vs_always_strong.value;
  const points = Object.entries(s).filter(([key]) => key !== "router").map(([key, v]) => ({
    name: key === "perfect" ? "Perfect choice (impossible)" : v.label,
    short: SHORT[key] ?? v.label,
    x: v.saving_vs_always_strong.value, xRange: v.saving_vs_always_strong.ci95,
    y: v.accuracy.value, yRange: v.accuracy.ci95,
    kind: key === "router_checker" ? "main" : key === "perfect" ? "limit" : "",
    place: PLACES[key],
    tip: `${v.label}\nAccuracy ${percent(v.accuracy.value)} (${range(v.accuracy.ci95)})\nSaving ${percent(v.saving_vs_always_strong.value)} (${range(v.saving_vs_always_strong.ci95)})`,
  }));
  pointsChart($("chart-options"), points, { x: "Saving against always 26B", y: "Accuracy", label: "Accuracy and saving of every option. The table below has the same numbers." });
  table("table-options", ["", "Accuracy", "Saving", "Sent to 26B", "Mean wait"], Object.entries(s).map(([key, v]) => ({
    main: key === "router_checker",
    cells: [v.label, withRange(v.accuracy), withRange(v.saving_vs_always_strong), percent(v.share_answered_by_strong, 0), `${(v.mean_wait_ms / 1000).toFixed(1)} s`],
  })));
  const slow = r.strong_answers_slower_than_live_limit;
  $("basis").textContent =
    `Costs are ${r.cost_basis}. Small grey numbers are 95% confidence intervals, left out where resampling gives no range. ` +
    (same ? "The checker changed nothing here: none of the 4B answers it looked at broke a rule. " : "") +
    (slow ? `${slow} of the 26B answers took longer than the live service would wait. ` : "") +
    "The 4B model ran on a laptop and the 26B model on Google's servers, so the waiting times are not a fair race.";
}

function showShare(r) {
  const rows = r.by_everyday_share;
  const saving = (row, key) => row[key].saving_vs_always_strong;
  const ours = Math.round((r.everyday_questions / r.questions) * 100);
  const all = rows.at(-1);
  const now = rows.find((row) => row.everyday_percent === ours);
  $("share-text").textContent =
    `Our test had ${ours}% everyday questions, where the router saved ${percent(saving(now, "router_checker").value)}. ` +
    `If every question were an everyday one, it would save ${percent(saving(all, "router_checker").value)}, ` +
    `but accuracy would be ${percent(all.router_checker.accuracy.value)} against ${percent(all.always_strong.accuracy.value)} for the 26B model.`;
  const line = (key, name, kind, labelAt, band) => ({
    name, kind, labelAt, values: rows.map((row) => saving(row, key).value),
    range: band ? rows.map((row) => saving(row, key).ci95) : null,
  });
  linesChart($("chart-share"), rows.map((row) => row.everyday_percent),
    [line("perfect", "Perfect choice", "", 3, false), line("router_checker", "Router", "main", 6, true)],
    rows.map((row) => `${row.everyday_percent}% everyday questions\nRouter saves ${percent(saving(row, "router_checker").value)} (${range(saving(row, "router_checker").ci95)})\nRouter right ${percent(row.router_checker.accuracy.value)}, 26B right ${percent(row.always_strong.accuracy.value)}\nPerfect choice saves ${percent(saving(row, "perfect").value)}`),
    { x: "Share of everyday questions", mark: { at: ours, name: `Our test: ${ours}%` }, label: "Saving by share of everyday questions. Use the arrow keys to read each point." });
  table("table-share", ["Everyday", "Router saving", "Router accuracy", "26B accuracy", "Perfect saving"], rows.map((row) => ({
    main: row.everyday_percent === ours,
    cells: [`${row.everyday_percent}%`, withRange(saving(row, "router_checker")), percent(row.router_checker.accuracy.value), percent(row.always_strong.accuracy.value), percent(saving(row, "perfect").value)],
  })));
}

function showBreakdown(r, name, id) {
  table(id, ["", "Questions", "4B right", "26B right", "Router right", "Router saving"], Object.entries(r.breakdown[name]).map(([label, v]) => ({
    cells: [label[0].toUpperCase() + label.slice(1), String(v.questions), percent(v.always_cheap.accuracy.value, 0), percent(v.always_strong.accuracy.value, 0),
      withRange(v.router_checker.accuracy, 0), percent(v.router_checker.saving_vs_always_strong.value, 0)],
  })));
}

async function loadPage() {
  updateCount();
  try {
    const data = await (await fetch("/page-data")).json();
    maxChars = data.max_question_chars;
    $("question").maxLength = maxChars;
    updateCount();
    if (data.repo_url) {
      $("repo").href = data.repo_url;
      $("repo").hidden = false;
    }
    if (!data.results) {
      $("verdict").textContent = "TBD: the evaluation has not been run yet.";
      return;
    }
    showVerdict(data.results);
    showOptions(data.results);
    showShare(data.results);
    showBreakdown(data.results, "language", "table-language");
    showBreakdown(data.results, "type", "table-type");
  } catch {
    $("verdict").textContent = "The results could not be loaded. Reload the page to try again.";
  }
}
loadPage();
