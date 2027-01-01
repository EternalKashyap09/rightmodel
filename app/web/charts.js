"use strict";
// Two small SVG charts. All text is set with textContent, never as HTML.

const tip = document.getElementById("tip");
let showAgain = null; // Set while a chart has keyboard focus, to follow the page as it scrolls.

function svg(tag, attributes, parent, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  if (parent) parent.append(node);
  return node;
}

function showTip(text, x, y) {
  tip.textContent = text;
  tip.hidden = false;
  const box = tip.getBoundingClientRect();
  tip.style.left = `${Math.max(8, Math.min(x + 14, innerWidth - box.width - 8))}px`;
  tip.style.top = `${y - box.height - 12 < 8 ? y + 18 : y - box.height - 12}px`;
}
function hideTip() { tip.hidden = true; showAgain = null; }
addEventListener("keydown", (event) => { if (event.key === "Escape") hideTip(); });
addEventListener("scroll", () => (showAgain ? showAgain() : hideTip()), { passive: true });

function drawWhenSized(holder, draw) {
  let last = 0;
  new ResizeObserver(() => {
    const width = Math.round(holder.clientWidth);
    if (width && width !== last) {
      last = width;
      holder.replaceChildren(draw(width));
    }
  }).observe(holder);
}

function frame(width, height, label) {
  return svg("svg", { viewBox: `0 0 ${width} ${height}`, role: "group", "aria-label": label });
}

// points: [{name, x, y, xRange, yRange, kind, tip, place}], all values from 0 to 1.
function pointsChart(holder, points, axes) {
  drawWhenSized(holder, (width) => {
    const narrow = width < 560;
    const height = narrow ? 380 : 420;
    const box = { left: 44, right: width - 12, top: 14, bottom: height - 44 };
    const xMax = Math.ceil(Math.max(...points.map((p) => p.xRange[1])) * 10) / 10;
    const yMin = Math.floor(Math.min(...points.map((p) => p.yRange[0])) * 10) / 10;
    const x = (v) => box.left + (v / xMax) * (box.right - box.left);
    const y = (v) => box.bottom - ((v - yMin) / (1 - yMin)) * (box.bottom - box.top);
    const root = frame(width, height, axes.label);
    for (let v = yMin; v <= 1.001; v += 0.1) {
      svg("line", { class: "grid", x1: box.left, x2: box.right, y1: y(v), y2: y(v) }, root);
      svg("text", { x: box.left - 8, y: y(v) + 4, "text-anchor": "end" }, root, `${Math.round(v * 100)}%`);
    }
    for (let v = 0; v <= xMax + 0.001; v += narrow ? 0.2 : 0.1) {
      svg("text", { x: x(v), y: box.bottom + 18, "text-anchor": "middle" }, root, `${Math.round(v * 100)}%`);
    }
    svg("line", { class: "axis", x1: box.left, x2: box.right, y1: box.bottom, y2: box.bottom }, root);
    svg("text", { x: (box.left + box.right) / 2, y: height - 6, "text-anchor": "middle" }, root, axes.x);
    svg("text", { class: "name", x: box.left + 6, y: box.bottom - 8 }, root, axes.y);

    for (const p of points) {
      const style = `whisker ${p.kind}`;
      svg("line", { class: style, x1: x(p.xRange[0]), x2: x(p.xRange[1]), y1: y(p.y), y2: y(p.y) }, root);
      svg("line", { class: style, x1: x(p.x), x2: x(p.x), y1: y(p.yRange[0]), y2: y(p.yRange[1]) }, root);
    }
    for (const p of points) {
      svg("circle", { class: `dot ${p.kind}`, cx: x(p.x), cy: y(p.y), r: p.kind === "main" ? 8 : 6 }, root);
    }
    for (const p of points) {
      const [dx, dy, anchor] = p.place;
      svg("text", { class: `name ${p.kind}`, x: x(p.x) + dx, y: y(p.y) + dy, "text-anchor": anchor }, root, narrow ? p.short : p.name);
      const hit = svg("circle", { class: "hit", cx: x(p.x), cy: y(p.y), r: 14, tabindex: 0, role: "img", "aria-label": p.tip }, root);
      const show = (event) => {
        const at = hit.getBoundingClientRect();
        showTip(p.tip, event.clientX ?? at.right, event.clientY ?? at.top);
      };
      hit.addEventListener("pointermove", show);
      hit.addEventListener("focus", () => { showAgain = () => show({}); showAgain(); });
      hit.addEventListener("pointerleave", hideTip);
      hit.addEventListener("blur", hideTip);
    }
    return root;
  });
}

// lines: [{name, kind, values, range}] with one value per x position.
function linesChart(holder, xs, lines, tips, axes) {
  drawWhenSized(holder, (width) => {
    const height = 300;
    const box = { left: 44, right: width - 20, top: 14, bottom: height - 44 };
    const yMax = Math.ceil(Math.max(...lines.flatMap((l) => l.range ? l.range.map((r) => r[1]) : l.values)) * 10) / 10;
    const x = (v) => box.left + (v / 100) * (box.right - box.left);
    const y = (v) => box.bottom - (v / yMax) * (box.bottom - box.top);
    const root = frame(width, height, axes.label);
    for (let v = 0; v <= yMax + 0.001; v += 0.2) {
      svg("line", { class: "grid", x1: box.left, x2: box.right, y1: y(v), y2: y(v) }, root);
      svg("text", { x: box.left - 8, y: y(v) + 4, "text-anchor": "end" }, root, `${Math.round(v * 100)}%`);
    }
    for (const v of [0, 20, 40, 60, 80, 100]) {
      svg("text", { x: x(v), y: box.bottom + 18, "text-anchor": "middle" }, root, `${v}%`);
    }
    svg("line", { class: "axis", x1: box.left, x2: box.right, y1: box.bottom, y2: box.bottom }, root);
    svg("text", { x: (box.left + box.right) / 2, y: height - 6, "text-anchor": "middle" }, root, axes.x);
    for (const line of lines) {
      if (!line.range) continue;
      const up = line.range.map((r, i) => `${x(xs[i])},${y(r[1])}`);
      const down = line.range.map((r, i) => `${x(xs[i])},${y(r[0])}`).reverse();
      svg("polygon", { class: "band", points: [...up, ...down].join(" ") }, root);
    }
    svg("line", { class: "mark", x1: x(axes.mark.at), x2: x(axes.mark.at), y1: box.top, y2: box.bottom }, root);
    svg("text", { class: "name", x: x(axes.mark.at) - 6, y: box.top + 10, "text-anchor": "end" }, root, axes.mark.name);
    for (const line of lines) {
      svg("polyline", { class: `curve ${line.kind}`, points: line.values.map((v, i) => `${x(xs[i])},${y(v)}`).join(" ") }, root);
      const at = line.labelAt;
      svg("text", { class: `name ${line.kind}`, x: x(xs[at]), y: y(line.values[at]) - 12, "text-anchor": "middle" }, root, line.name);
    }
    const hair = svg("line", { class: "axis", y1: box.top, y2: box.bottom, visibility: "hidden" }, root);
    const area = svg("rect", { class: "hit", x: box.left, y: box.top, width: box.right - box.left, height: box.bottom - box.top, tabindex: 0, role: "slider", "aria-label": axes.x, "aria-valuemin": 0, "aria-valuemax": 100 }, root);
    let index = xs.indexOf(axes.mark.at);
    const show = (i, px, py) => {
      index = i;
      hair.setAttribute("x1", x(xs[i]));
      hair.setAttribute("x2", x(xs[i]));
      hair.setAttribute("visibility", "visible");
      area.setAttribute("aria-valuenow", xs[i]);
      area.setAttribute("aria-valuetext", tips[i]);
      const at = root.getBoundingClientRect();
      showTip(tips[i], px ?? at.left + x(xs[i]), py ?? at.top + box.top + 60);
    };
    const hide = () => { hair.setAttribute("visibility", "hidden"); hideTip(); };
    area.setAttribute("aria-valuenow", xs[index]);
    area.setAttribute("aria-valuetext", tips[index]);
    area.addEventListener("pointermove", (event) => {
      const share = (event.clientX - area.getBoundingClientRect().left) / area.getBoundingClientRect().width;
      show(Math.max(0, Math.min(xs.length - 1, Math.round(share * (xs.length - 1)))), event.clientX, event.clientY);
    });
    area.addEventListener("pointerleave", hide);
    area.addEventListener("focus", () => { showAgain = () => show(index); showAgain(); });
    area.addEventListener("blur", hide);
    area.addEventListener("keydown", (event) => {
      const step = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[event.key];
      if (!step) return;
      event.preventDefault();
      show(Math.max(0, Math.min(xs.length - 1, index + step)));
    });
    return root;
  });
}
