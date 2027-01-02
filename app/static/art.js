// The drawings: bag tag, aeroplane, flight path and gauge. All are built here from numbers and fixed shapes only.

const NS = "http://www.w3.org/2000/svg";
function s(tag, props = {}, ...kids) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(props)) if (v != null) el.setAttribute(k, v);
  el.append(...kids.flat().filter(Boolean));
  return el;
}

/** An airliner from above, pointing right, about 100 wide and centred on 0,0. */
const PLANE = "M52 0c0-4.6-7-7-15-7H14L-9-44h-10l12 37h-22l-10-12h-8l5 19-5 19h8l10-12h22l-12 37h10L14 7h23c8 0 15-2.400 15-7z";
const TAG = "M10 0h32q6 0 6 6v20q0 6-6 6H10L2 24q-2-2-2-5v-6q0-3 2-5z";

/** The app's mark: a yellow bag tag. */
export const mark = (size = 34) => s("svg", { viewBox: "0 0 48 32", width: size * 1.1, height: size * .74, "aria-hidden": "true" },
  s("path", { d: TAG, fill: "#ffc933" }), s("circle", { cx: 12.5, cy: 16, r: 4, fill: "#2b2100" }));

/** The large shape cropped by a band: an aeroplane with its route, or a bag tag. Drawn in one darker shade of the band. */
export function bandArt(kind) {
  if (kind === "tag") {
    return s("svg", { class: "art", viewBox: "0 0 480 320", "aria-hidden": "true" }, s("g", { transform: "translate(70 -6) rotate(14) scale(9.2)" },
      s("path", { fill: "currentColor", "fill-rule": "evenodd", d: TAG + "M12.500 12a4 4 0 1 0 .01 0z" })));
  }
  return s("svg", { class: "art", viewBox: "0 0 620 320", "aria-hidden": "true" },
    s("path", { d: "M-40 330Q160 60 640 90", fill: "none", stroke: "currentColor", "stroke-width": 10, "stroke-dasharray": "2 24", "stroke-linecap": "round" }),
    s("g", { transform: "translate(452 128) rotate(-9) scale(2.9)" }, s("path", { d: PLANE, fill: "currentColor" })));
}

/** The picture beside the first question: a wing's view of routes and tags. */
export function setupArt() {
  return s("svg", { class: "art", viewBox: "0 0 720 900", preserveAspectRatio: "xMidYMid slice", "aria-hidden": "true" },
    s("circle", { cx: 560, cy: 210, r: 120, fill: "#ffc933" }),
    s("path", { d: "M0 620q120-90 250-50 60-90 190-60 150-50 280 60v330H0z", fill: "#4a70f5" }),
    s("path", { d: "M0 730q150-80 290-30 130-90 260-20 90-30 170 20v200H0z", fill: "#7f9bfa" }),
    s("path", { d: "M0 830q180-60 340-10 190-70 380 0v80H0z", fill: "#fff" }),
    s("path", { d: "M-30 690Q190 330 420 330", fill: "none", stroke: "#fff", "stroke-width": 7, "stroke-dasharray": "1 20", "stroke-linecap": "round" }),
    s("g", { transform: "translate(458 326) rotate(-10) scale(2.5)" }, s("path", { d: PLANE, fill: "#14161b", opacity: .18, transform: "translate(5 9)" }), s("path", { d: PLANE, fill: "#fff" })));
}

// ---------------------------------------------------------------- the flight path of a boarding pass

const FROM = [14, 138], OVER = [180, -64], TO = [346, 138];
const mix = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
/** The part of the route between two points in time, as a path of its own. */
function piece(t0, t1) {
  const cut = (t) => { const p = mix(FROM, OVER, t), q = mix(OVER, TO, t); return [p, mix(p, q, t), q]; };
  const end = cut(t1), start = cut(t0), control = mix(mix(FROM, OVER, t0), mix(OVER, TO, t0), t1);
  return `M${start[1].map((n) => n.toFixed(1))}Q${control.map((n) => n.toFixed(1))} ${end[1].map((n) => n.toFixed(1))}`;
}

/** Uploaded on the left, done on the right. The solid line is what is tagged, and the aeroplane is where the work stands. */
export function flightPath({ auto, person, to_tag: open }, label) {
  const whole = Math.max(1, auto + person + open), stop = (auto + person) / whole, turn = auto / whole;
  const rest = s("path", { fill: "none", stroke: "#ffffffa6", "stroke-width": 4, "stroke-dasharray": "1 10", "stroke-linecap": "round" });
  const done = s("path", { fill: "none", stroke: "#fff", "stroke-width": 7, "stroke-linecap": "round" });
  const hand = s("path", { fill: "none", stroke: "#ffc933", "stroke-width": 7, "stroke-linecap": "round" });
  const plane = s("g", {}, s("path", { d: PLANE, fill: "#0003", transform: "translate(4 9)" }), s("path", { d: PLANE, fill: "#fff" }));
  const port = ([x, y], full) => s("circle", { cx: x, cy: y, r: 7.5, fill: full ? "#fff" : "none", stroke: "#fff", "stroke-width": 4 });
  const el = s("svg", { class: "flight", viewBox: "0 0 360 152", role: "img", "aria-label": label }, rest, done, hand, port(FROM, true), port(TO, stop >= 1), plane);
  function draw(t) {
    const first = Math.min(t, turn);
    rest.setAttribute("d", t < 1 ? piece(t, 1) : "");
    done.setAttribute("d", first > .002 ? piece(0, first) : "");
    hand.setAttribute("d", t > turn + .002 ? piece(turn, t) : "");
    const at = Math.max(t, .09);  // at the very start it has just taken off, clear of the words below
    const p = mix(FROM, OVER, at), q = mix(OVER, TO, at), [x, y] = mix(p, q, at);
    plane.setAttribute("transform", `translate(${x.toFixed(1)} ${y.toFixed(1)}) rotate(${(Math.atan2(q[1] - p[1], q[0] - p[0]) * 180 / Math.PI).toFixed(1)}) scale(.66)`);
  }
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) draw(stop);
  else {
    draw(0);
    let began;
    const fly = (now) => { began ??= now; const k = Math.min(1, (now - began) / 1100); draw(stop * (1 - (1 - k) ** 3)); if (k < 1 && el.isConnected) requestAnimationFrame(fly); else draw(stop); };
    requestAnimationFrame(fly);
  }
  return el;
}

/** A half circle that fills to a percentage. The number itself is written under it. */
export function gauge(percent) {
  const arc = (to, color) => s("path", { d: "M14 92A78 78 0 0 1 170 92", fill: "none", stroke: color, "stroke-width": 15, "stroke-linecap": "round", pathLength: 100, "stroke-dasharray": `${to} 200` });
  return s("svg", { class: "gauge", viewBox: "0 0 184 104", "aria-hidden": "true" }, arc(100, "color-mix(in srgb, currentColor, transparent 78%)"), percent > 0 && arc(percent, "currentColor"));
}
