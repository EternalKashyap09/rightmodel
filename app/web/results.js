"use strict";
// Shared by the live page and the recorded one. Fills in the results from a saved data file.

const $ = (id) => document.getElementById(id);
const percent = (v, digits = 1) => `${(v * 100).toFixed(digits)}%`;
const range = ([low, high], digits = 1) => `${(low * 100).toFixed(digits)} to ${(high * 100).toFixed(digits)}%`;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text; // Never HTML: answers come from a model.
  if (className) node.className = className;
  return node;
}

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
  try {
    const data = await (await fetch(document.body.dataset.source)).json();
    document.dispatchEvent(new CustomEvent("page-data", { detail: data }));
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
document.addEventListener("DOMContentLoaded", loadPage);
