/**
 * Power, fan speed and zones of one air conditioner on a single time axis.
 *
 *   type: custom:melview-power-card
 *   entity: climate.ducted
 *
 * Power is the line and has the only scale. Fan speed is the shading behind it, stronger
 * for faster, and each zone is a lane below, so nothing is drawn against a second scale.
 * The integration loads this file by itself.
 */

const PLATFORM = "mitsubishi_melview";
const HOUR = 3600e3;
const PLOT_HEIGHT = 180;
const TOP = 22;
const LANE = 20;
const BAR = 10;
const GUTTER = 92;
const RIGHT = 12;
const TICK_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 180, 360, 720, 1440, 2880, 10080].map(
  (minutes) => minutes * 60e3,
);

// ---- Working with history -------------------------------------------------------------

/** Turn one entity's history into [{t, s}], oldest first, without repeats. */
export function toTimeline(rows) {
  const timeline = [];
  for (const row of rows ?? []) addState(timeline, row.lu * 1000, row.s);
  return timeline;
}

/** Add a state to a timeline, ignoring repeats and anything out of order. */
export function addState(timeline, t, s) {
  const last = timeline.at(-1);
  if (last && (last.s === s || t < last.t)) return false;
  timeline.push({ t, s });
  return true;
}

/** Return the state at a time, or undefined before the first one. */
export function stateAt(timeline, t) {
  let low = 0;
  let high = timeline.length;
  while (low < high) {
    const mid = (low + high) >> 1;
    if (timeline[mid].t <= t) low = mid + 1;
    else high = mid;
  }
  return timeline[low - 1]?.s;
}

/** Cut a timeline into [{from, to, s}] that fit between two times. */
export function spans(timeline, start, end) {
  return timeline
    .map(({ t, s }, i) => ({
      from: Math.max(t, start),
      to: Math.min(timeline[i + 1]?.t ?? end, end),
      s,
    }))
    .filter(({ from, to }) => to > from);
}

const toNumber = (s) => (s === undefined || s === null || s === "" ? NaN : Number(s));

/** Average a numeric timeline over equal slices of time; null where there is no reading. */
export function averages(timeline, start, end, count) {
  const width = (end - start) / count;
  const sum = new Array(count).fill(0);
  const time = new Array(count).fill(0);
  for (const { from, to, s } of spans(timeline, start, end)) {
    const value = toNumber(s);
    if (!Number.isFinite(value)) continue;
    const last = Math.min(count - 1, Math.floor((to - start) / width));
    for (let i = Math.floor((from - start) / width); i <= last; i++) {
      const part =
        Math.min(to, start + (i + 1) * width) - Math.max(from, start + i * width);
      if (part <= 0) continue;
      sum[i] += value * part;
      time[i] += part;
    }
  }
  return sum.map((total, i) => (time[i] > 0 ? total / time[i] : null));
}

/**
 * Average power for each combination of fan speed and number of open zones.
 * Returns [{fan, zones, ms, watts}], fan being what the sensor said ("unknown" is auto).
 */
export function summarise(power, fan, zones, start, end) {
  const groups = new Map();
  const cuts = new Set([start, end]);
  for (const timeline of [power, fan, zones]) {
    for (const { t } of timeline) if (t > start && t < end) cuts.add(t);
  }
  const times = [...cuts].sort((a, b) => a - b);
  for (let i = 0; i < times.length - 1; i++) {
    const watts = toNumber(stateAt(power, times[i]));
    const speed = stateAt(fan, times[i]);
    const open = toNumber(stateAt(zones, times[i]));
    if (!Number.isFinite(watts) || !speed || speed === "unavailable") continue;
    const count = Number.isFinite(open) ? open : null;
    const key = `${speed}|${count}`;
    const group = groups.get(key) ?? { fan: speed, zones: count, ms: 0, total: 0 };
    group.ms += times[i + 1] - times[i];
    group.total += watts * (times[i + 1] - times[i]);
    groups.set(key, group);
  }
  const rank = (speed) => (speed === "unknown" ? Infinity : Number(speed));
  return [...groups.values()]
    .map(({ total, ...group }) => ({ ...group, watts: total / group.ms }))
    .sort((a, b) => rank(a.fan) - rank(b.fan) || a.zones - b.zones);
}

/** Round scale for an axis from 0: {max, step} with about four steps. */
export function scale(highest) {
  const rough = Math.max(highest, 40) / 4;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * magnitude).find((s) => s >= rough);
  return { max: step * Math.ceil(Math.max(highest, 40) / step), step };
}

// ---- The card -------------------------------------------------------------------------

const STYLE = `
  :host {
    --power: #257de0; --fan: #f47230; --zone: #00b894;
    --ink: var(--primary-text-color, #191919);
    --ink-2: var(--secondary-text-color, #666);
    --surface: var(--ha-card-background, var(--card-background-color, #fff));
    --grid: #e7e7e7; --axis: #c2c2c2;
  }
  :host([dark]) {
    --power: #338ced; --fan: #e76624; --zone: #00a888; --grid: #303030; --axis: #474747;
  }
  ha-card { padding: 16px; color: var(--ink); display: block; }
  header { display: flex; align-items: baseline; gap: 8px; margin-bottom: 8px; }
  h2 { font-size: 16px; font-weight: 500; margin: 0; flex: 1; }
  button {
    font: inherit; font-size: 13px; color: var(--ink-2); background: none; cursor: pointer;
    border: 1px solid var(--axis); border-radius: 6px; padding: 4px 10px;
  }
  .legend {
    display: flex; flex-wrap: wrap; gap: 4px 16px; font-size: 12px; color: var(--ink-2);
    margin-bottom: 4px;
  }
  .legend span { display: inline-flex; align-items: center; gap: 6px; }
  .legend i { display: inline-block; width: 14px; height: 10px; border-radius: 2px; }
  .legend i.line { height: 2px; }
  .chart { position: relative; }
  .chart.loading { opacity: 0.5; }
  svg { display: block; width: 100%; outline-offset: 2px; touch-action: pan-y; }
  svg text { fill: var(--ink-2); font-size: 11px; font-family: inherit; }
  svg .tick { font-variant-numeric: tabular-nums; }
  .lane {
    position: absolute; left: 0; width: ${GUTTER - 10}px; height: ${LANE}px;
    line-height: ${LANE}px; font-size: 12px; text-align: right; color: var(--ink-2);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .tip {
    position: absolute; top: 0; pointer-events: none; z-index: 1; font-size: 12px;
    background: var(--surface); border: 1px solid var(--axis); border-radius: 8px;
    padding: 8px 10px; box-shadow: 0 2px 8px rgba(0, 0, 0, 0.18); max-width: 220px;
  }
  .tip div { display: flex; align-items: center; gap: 6px; line-height: 18px; }
  .tip div:first-child { color: var(--ink-2); }
  .tip i { width: 12px; height: 2px; flex: none; }
  .tip b { font-weight: 600; }
  .tip em { font-style: normal; color: var(--ink-2); overflow: hidden; text-overflow: ellipsis; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th { font-weight: 500; color: var(--ink-2); }
  th, td { text-align: right; padding: 6px 4px; border-bottom: 1px solid var(--grid); }
  th:first-child, td:first-child { text-align: left; }
  td { font-variant-numeric: tabular-nums; }
  .note { font-size: 13px; color: var(--ink-2); margin: 8px 0 0; }
  [hidden] { display: none !important; }
`;

/** Make an HTML element. Text always goes in as text, never as markup. */
function html(tag, { text, ...attributes } = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    element.setAttribute(name, value);
  }
  if (text !== undefined) element.textContent = text;
  element.append(...children);
  return element;
}

function svg(tag, { text, ...attributes } = {}) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) {
    element.setAttribute(name, value);
  }
  if (text !== undefined) element.textContent = text;
  return element;
}

const capital = (text) => {
  const words = String(text).replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
};

class MelViewPowerCard extends (globalThis.HTMLElement ?? class {}) {
  static getStubConfig(hass) {
    const entity = Object.values(hass.entities).find(
      (e) => e.platform === PLATFORM && e.entity_id.startsWith("climate."),
    );
    return { entity: entity?.entity_id ?? "" };
  }

  static getConfigForm() {
    return {
      schema: [
        {
          name: "entity",
          required: true,
          selector: { entity: { integration: PLATFORM, domain: "climate" } },
        },
        { name: "title", selector: { text: {} } },
        {
          name: "hours_to_show",
          default: 24,
          selector: {
            number: { min: 1, max: 240, mode: "box", unit_of_measurement: "h" },
          },
        },
      ],
      computeLabel: ({ name }) =>
        ({ entity: "Air conditioner", title: "Title", hours_to_show: "Hours to show" })[
          name
        ],
    };
  }

  setConfig(config) {
    if (!config.entity?.startsWith("climate.")) {
      throw new Error("Set entity to the air conditioner, such as climate.ducted");
    }
    const hours = Number(config.hours_to_show ?? 24);
    if (!(hours > 0)) throw new Error("hours_to_show must be a number above 0");
    this._config = config;
    this._length = hours * HOUR;
    this._history = undefined;
    this._ids = undefined;
    if (!this.shadowRoot) this._build();
    this._load();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    this.toggleAttribute("dark", Boolean(hass.themes?.darkMode));
    if (first || (this._ids && this._findEntities().key !== this._ids.key)) {
      this._load();
      return;
    }
    if (!this._history) return;
    let changed = false;
    for (const id of this._ids.all) {
      const state = hass.states[id];
      if (!state) continue;
      const at = Date.parse(state.last_changed);
      changed = addState(this._history[id], at, state.state) || changed;
    }
    if (changed) this._draw();
  }

  connectedCallback() {
    this._timer = setInterval(() => this._draw(), 60e3);
    this._resize = new ResizeObserver(() => this._draw());
    this._resize.observe(this);
    // Anything that happened while the card was away has to be fetched.
    if (this._history) this._load();
  }

  disconnectedCallback() {
    clearInterval(this._timer);
    clearTimeout(this._retry);
    this._resize?.disconnect();
  }

  getCardSize() {
    return 6;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  /** Find the entities on the same device as the climate entity. */
  _findEntities() {
    const { entities } = this._hass;
    const device = entities[this._config.entity]?.device_id;
    const own = Object.values(entities).filter(
      (e) => device && e.device_id === device && e.platform === PLATFORM,
    );
    const byKey = (key) => own.find((e) => e.translation_key === key)?.entity_id;
    const zones = own
      .filter((e) => e.translation_key === "zone")
      .map((e) => e.entity_id)
      .sort((a, b) => this._zoneNumber(a) - this._zoneNumber(b));
    const ids = {
      found: own.length > 0,
      power: byKey("power"),
      fan: byKey("fan_speed"),
      open: byKey("open_zones"),
      zones,
    };
    ids.all = [ids.power, ids.fan, ids.open, ...zones].filter(Boolean);
    ids.key = ids.all.join();
    return ids;
  }

  _zoneNumber(id) {
    // Missing while the unit is offline, so fall back to a steady order.
    return this._hass.states[id]?.attributes.zone_id ?? 99;
  }

  async _load() {
    if (!this._hass || !this._config) return;
    clearTimeout(this._retry);
    const ids = this._findEntities();
    this._ids = ids;
    this._error = undefined;
    if (!ids.all.length) {
      this._history = undefined;
      this._draw();
      return;
    }
    const token = (this._token = {});
    this._chart.classList.add("loading");
    const now = Date.now();
    try {
      const rows = await this._hass.callWS({
        type: "history/history_during_period",
        start_time: new Date(now - this._length).toISOString(),
        end_time: new Date(now).toISOString(),
        entity_ids: ids.all,
        minimal_response: true,
        no_attributes: true,
        significant_changes_only: false,
      });
      if (token !== this._token) return;
      this._history = Object.fromEntries(
        ids.all.map((id) => [id, toTimeline(rows[id])]),
      );
      for (const id of ids.all) {
        const state = this._hass.states[id];
        if (state) {
          addState(this._history[id], Date.parse(state.last_changed), state.state);
        }
      }
    } catch (err) {
      if (token !== this._token) return;
      this._error = `Could not read the history: ${err?.message ?? err}`;
      this._retry = setTimeout(() => this._load(), 30e3);
    }
    this._chart.classList.remove("loading");
    this._draw();
  }

  _build() {
    const root = this.attachShadow({ mode: "open" });
    this._title = html("h2");
    this._toggle = html("button", { type: "button", text: "Table" });
    this._toggle.addEventListener("click", () => {
      this._showTable = !this._showTable;
      this._draw();
    });
    this._legend = html("div", { class: "legend" });
    this._chart = html("div", { class: "chart" });
    this._table = html("div");
    this._note = html("p", { class: "note" });
    const card = document.createElement("ha-card");
    card.append(
      html("header", {}, this._title, this._toggle),
      this._legend,
      this._chart,
      this._table,
      this._note,
    );
    root.append(html("style", { text: STYLE }), card);
  }

  // Names and formats

  _name(id) {
    const name = this._hass.entities[id]?.name ?? this._hass.states[id]?.attributes.friendly_name;
    return name ?? id;
  }

  /** Name the fan speed that a state of the fan speed sensor stands for. */
  _fanName(state) {
    if (state === undefined || state === "unavailable") return "No data";
    if (state === "unknown") return "Auto";
    const share = Number(state);
    if (share === 0) return "Off";
    const climate = this._hass.states[this._config.entity];
    const speeds = (climate?.attributes.fan_modes ?? []).filter((m) => m !== "auto");
    const speed = speeds[Math.round((share / 100) * speeds.length) - 1];
    if (!speed) return `${share}%`;
    return (
      this._hass.formatEntityAttributeValue?.(climate, "fan_mode", speed) ??
      capital(speed)
    );
  }

  _number(value) {
    return new Intl.NumberFormat(this._hass.locale?.language, {
      maximumFractionDigits: 0,
    }).format(value);
  }

  _format(options) {
    const { locale, config } = this._hass;
    const format = { ...options };
    if (locale?.time_zone === "server") format.timeZone = config.time_zone;
    if (options.hour && locale?.time_format === "12") format.hour12 = true;
    if (options.hour && locale?.time_format === "24") format.hourCycle = "h23";
    return new Intl.DateTimeFormat(locale?.language, format);
  }

  /** Milliseconds the displayed time zone is ahead of UTC. */
  _offset(t) {
    const { locale, config } = this._hass;
    if (locale?.time_zone !== "server") return -new Date(t).getTimezoneOffset() * 60e3;
    const parts = Object.fromEntries(
      new Intl.DateTimeFormat("en", {
        timeZone: config.time_zone,
        hourCycle: "h23",
        year: "numeric",
        month: "numeric",
        day: "numeric",
        hour: "numeric",
        minute: "numeric",
      })
        .formatToParts(t)
        .map((p) => [p.type, Number(p.value)]),
    );
    const { year, month, day, hour, minute } = parts;
    return Date.UTC(year, month - 1, day, hour, minute) - Math.floor(t / 60e3) * 60e3;
  }

  // Drawing

  _draw() {
    if (!this._hass || !this._ids) return;
    const name = this._hass.states[this._config.entity]?.attributes.friendly_name;
    this._title.textContent = this._config.title ?? `${name ?? "Air conditioner"} power`;
    const ready = Boolean(this._history) && !this._error;
    this._note.textContent = this._message();
    this._note.hidden = !this._note.textContent;
    this._toggle.hidden = !ready || !this._ids.power || !this._ids.fan;
    const table = Boolean(this._showTable) && !this._toggle.hidden;
    this._toggle.textContent = table ? "Chart" : "Table";
    this._legend.hidden = this._chart.hidden = !ready || table;
    this._table.hidden = !table;
    if (!ready) return;
    this._end = Date.now();
    this._start = this._end - this._length;
    // Forget what has scrolled off, keeping the state that was current at the start.
    for (const timeline of Object.values(this._history)) {
      while (timeline.length > 1 && timeline[1].t <= this._start) timeline.shift();
    }
    if (table) this._drawTable();
    else this._drawChart();
  }

  _message() {
    if (this._error) return this._error;
    if (!this._ids.found) {
      return `${this._config.entity} is not an air conditioner of the Mitsubishi MelView integration.`;
    }
    if (!this._ids.power) {
      return "No power meter chosen. Choose one under Settings > Devices & services > Mitsubishi MelView.";
    }
    return "";
  }

  _drawChart() {
    // The chart is rebuilt here, so whatever was pointed at is put back afterwards.
    const focused = this.shadowRoot.activeElement === this._svg && Boolean(this._svg);
    const width = this._chart.clientWidth;
    if (width < GUTTER + 60) return;
    const { power, fan, zones } = this._ids;
    const right = width - RIGHT;
    const bottom = TOP + PLOT_HEIGHT;
    const height = bottom + 8 + zones.length * LANE + 20;
    const x = (t) => GUTTER + ((t - this._start) / this._length) * (right - GUTTER);
    const count = Math.max(2, Math.floor((right - GUTTER) / 2));
    const watts = averages(this._history[power] ?? [], this._start, this._end, count);
    const axis = scale(Math.max(0, ...watts.filter((v) => v !== null)));
    const y = (v) => bottom - (Math.max(0, v) / axis.max) * PLOT_HEIGHT;
    this._geometry = { width, right, bottom, count, watts, x, y };

    const chart = svg("svg", {
      viewBox: `0 0 ${width} ${height}`,
      height,
      tabindex: 0,
      role: "img",
      "aria-label":
        "Power, fan speed and open zones over time. Use the arrow keys to read values, or the Table button for averages.",
    });

    // Fan speed: shading behind everything else.
    const speeds = new Set();
    for (const { from, to, s } of spans(this._history[fan] ?? [], this._start, this._end)) {
      const opacity = this._fanOpacity(s);
      if (!opacity) continue;
      speeds.add(s);
      const [left, wide] = [x(from), x(to) - x(from)];
      chart.append(
        svg("rect", {
          x: left,
          y: TOP,
          width: wide,
          height: PLOT_HEIGHT,
          fill: s === "unknown" ? "var(--ink-2)" : "var(--fan)",
          "fill-opacity": opacity,
        }),
      );
      const label = this._fanName(s);
      if (wide > label.length * 7 + 12) {
        chart.append(svg("text", { x: left + 6, y: TOP - 6, text: label }));
      }
    }

    // Scale and time axis.
    for (let v = 0; v <= axis.max; v += axis.step) {
      chart.append(
        svg("line", {
          x1: GUTTER,
          x2: right,
          y1: y(v),
          y2: y(v),
          stroke: v ? "var(--grid)" : "var(--axis)",
        }),
        svg("text", {
          class: "tick",
          x: GUTTER - 8,
          y: y(v) + 4,
          "text-anchor": "end",
          text: `${this._number(v)}${v + axis.step > axis.max ? " W" : ""}`,
        }),
      );
    }
    for (const [t, text] of this._timeTicks(right - GUTTER)) {
      if (x(t) < GUTTER + 16 || x(t) > right - 16) continue;
      chart.append(
        svg("text", {
          class: "tick",
          x: x(t),
          y: height - 4,
          "text-anchor": "middle",
          text,
        }),
      );
    }

    // Zones: a lane each. An open zone is faint while the unit is off.
    const labels = [];
    zones.forEach((id, i) => {
      const top = bottom + 8 + i * LANE;
      chart.append(
        svg("line", {
          x1: GUTTER,
          x2: right,
          y1: top + LANE / 2,
          y2: top + LANE / 2,
          stroke: "var(--grid)",
        }),
      );
      for (const span of this._openSpans(id)) {
        chart.append(
          svg("rect", {
            x: x(span.from),
            y: top + (LANE - BAR) / 2,
            width: Math.max(1, x(span.to) - x(span.from)),
            height: BAR,
            rx: 2,
            fill: "var(--zone)",
            "fill-opacity": span.running ? 1 : 0.3,
          }),
        );
      }
      const label = html("div", {
        class: "lane",
        style: `top: ${top}px`,
        title: this._name(id),
        text: this._name(id),
      });
      labels.push(label);
    });

    // Power, on top.
    let path = "";
    let pen = "M";
    watts.forEach((v, i) => {
      if (v === null) {
        pen = "M";
        return;
      }
      const px = GUTTER + ((i + 0.5) / count) * (right - GUTTER);
      path += `${pen}${px.toFixed(1)} ${y(v).toFixed(1)}`;
      pen = "L";
    });
    chart.append(
      svg("path", {
        d: path,
        fill: "none",
        stroke: "var(--power)",
        "stroke-width": 2,
        "stroke-linejoin": "round",
        "stroke-linecap": "round",
      }),
    );

    this._cursor = svg("line", {
      y1: TOP,
      y2: height - 20,
      stroke: "var(--ink-2)",
      visibility: "hidden",
    });
    this._dot = svg("circle", {
      r: 4,
      fill: "var(--power)",
      stroke: "var(--surface)",
      "stroke-width": 2,
      visibility: "hidden",
    });
    chart.append(this._cursor, this._dot);
    this._tip = html("div", { class: "tip", hidden: "" });
    this._listen(chart);
    this._svg = chart;
    this._chart.replaceChildren(chart, ...labels, this._tip);
    this._drawLegend(speeds);
    if (focused) chart.focus({ preventScroll: true });
    if (this._at !== undefined) this._point(Math.min(this._at, count - 1));
  }

  _fanOpacity(state) {
    if (state === "unknown") return 0.1;
    const share = Number(state) / 100;
    return share > 0 ? 0.03 + 0.3 * share : 0;
  }

  /** When a zone was open, split by whether the unit was running. */
  _openSpans(id) {
    const fan = this._history[this._ids.fan];
    const running = fan
      ? spans(fan, this._start, this._end).map((span) => ({
          ...span,
          running: this._isRunning(span.s),
        }))
      : [{ from: this._start, to: this._end, running: true }];
    // Join neighbours, so that a change of speed does not cut the bar.
    const joined = [];
    for (const { from, to, running: on } of running) {
      const last = joined.at(-1);
      if (last && last.running === on && last.to === from) last.to = to;
      else joined.push({ from, to, running: on });
    }
    return spans(this._history[id], this._start, this._end)
      .filter(({ s }) => s === "on")
      .flatMap((open) =>
        joined
          .map((part) => ({
            from: Math.max(open.from, part.from),
            to: Math.min(open.to, part.to),
            running: part.running,
          }))
          .filter(({ from, to }) => to > from),
      );
  }

  _isRunning(fan) {
    return fan === "unknown" || Number(fan) > 0;
  }

  _timeTicks(width) {
    const most = Math.max(2, Math.floor(width / 55));
    const step =
      TICK_STEPS.find((s) => this._length / s <= most) ?? TICK_STEPS.at(-1);
    const days = step >= 24 * HOUR;
    const time = this._format({ hour: "numeric", minute: "2-digit" });
    const day = this._format({ day: "numeric", month: "short" });
    const offset = this._offset(this._end);
    const ticks = [];
    let t = Math.ceil((this._start + offset) / step) * step - offset;
    for (; t < this._end; t += step) {
      const midnight = (t + offset) % (24 * HOUR) === 0;
      ticks.push([t, (days || midnight ? day : time).format(t)]);
    }
    return ticks;
  }

  _drawLegend(speeds) {
    const item = (style, text, kind = "") =>
      html("span", {}, html("i", { class: kind, style }), text);
    const items = [];
    if (this._ids.power) items.push(item("background: var(--power)", "Power", "line"));
    const known = [...speeds].filter((s) => s !== "unknown").sort((a, b) => a - b);
    for (const s of known) {
      const share = Math.round(this._fanOpacity(s) * 100);
      items.push(
        item(
          `background: color-mix(in srgb, var(--fan) ${share}%, transparent)`,
          `Fan ${this._fanName(s).toLowerCase()}`,
        ),
      );
    }
    if (speeds.has("unknown")) {
      items.push(
        item(
          "background: color-mix(in srgb, var(--ink-2) 10%, transparent)",
          "Fan auto (speed not reported)",
        ),
      );
    }
    if (this._ids.zones.length) {
      items.push(item("background: var(--zone)", "Zone open"));
      items.push(item("background: var(--zone); opacity: 0.3", "Open, unit off"));
    }
    this._legend.replaceChildren(...items);
  }

  // Reading values

  _listen(chart) {
    const move = (event) => {
      const box = chart.getBoundingClientRect();
      const { right, count } = this._geometry;
      const share = (event.clientX - box.left - GUTTER) / (right - GUTTER);
      if (share < 0 || share > 1) this._point(undefined);
      else this._point(Math.min(count - 1, Math.floor(share * count)));
    };
    chart.addEventListener("pointermove", move);
    chart.addEventListener("pointerdown", move);
    chart.addEventListener("pointerleave", () => this._point(undefined));
    chart.addEventListener("blur", () => this._point(undefined));
    chart.addEventListener("keydown", (event) => {
      const { count } = this._geometry;
      const step = event.shiftKey ? 20 : 4;
      const at = this._at ?? count - 1;
      const next = {
        ArrowLeft: at - step,
        ArrowRight: at + step,
        Home: 0,
        End: count - 1,
      }[event.key];
      if (event.key === "Escape") this._point(undefined);
      if (next === undefined) return;
      event.preventDefault();
      this._point(Math.max(0, Math.min(count - 1, next)));
    });
  }

  /** Show what was going on in one slice of time. */
  _point(at) {
    this._at = at;
    const shown = at === undefined ? "hidden" : "visible";
    this._cursor.setAttribute("visibility", shown);
    this._tip.hidden = at === undefined;
    if (at === undefined) {
      this._dot.setAttribute("visibility", "hidden");
      return;
    }
    const { width, right, count, watts, y } = this._geometry;
    const px = GUTTER + ((at + 0.5) / count) * (right - GUTTER);
    const t = this._start + ((at + 0.5) / count) * this._length;
    this._cursor.setAttribute("x1", px);
    this._cursor.setAttribute("x2", px);
    const value = watts[at];
    this._dot.setAttribute("visibility", value === null ? "hidden" : "visible");
    if (value !== null) {
      this._dot.setAttribute("cx", px);
      this._dot.setAttribute("cy", y(value));
    }
    const row = (color, strong, label) =>
      html(
        "div",
        {},
        html("i", { style: `background: ${color}` }),
        html("b", { text: strong }),
        html("em", { text: label }),
      );
    const when = this._format({
      weekday: "short",
      hour: "numeric",
      minute: "2-digit",
    }).format(t);
    const rows = [html("div", { text: when })];
    if (this._ids.power) {
      const text = value === null ? "No data" : `${this._number(value)} W`;
      rows.push(row("var(--power)", text, "Power"));
    }
    if (this._ids.fan) {
      const fan = this._fanName(stateAt(this._history[this._ids.fan], t));
      rows.push(row("var(--fan)", fan, "Fan"));
    }
    for (const id of this._ids.zones) {
      const state = stateAt(this._history[id], t);
      const text = { on: "Open", off: "Shut" }[state] ?? "No data";
      rows.push(
        row(state === "on" ? "var(--zone)" : "var(--axis)", text, this._name(id)),
      );
    }
    this._tip.replaceChildren(...rows);
    const wide = this._tip.offsetWidth;
    const left = px + 12 + wide > width ? px - 12 - wide : px + 12;
    this._tip.style.left = `${Math.max(0, left)}px`;
  }

  _drawTable() {
    const { power, fan, open } = this._ids;
    const history = this._history;
    const rows = summarise(
      history[power],
      history[fan],
      history[open] ?? [],
      this._start,
      this._end,
    );
    const line = (tag, cells) =>
      html("tr", {}, ...cells.map((text) => html(tag, { text })));
    const hours = this._length / HOUR;
    const body = rows.map(({ fan: speed, zones, ms, watts }) =>
      line("td", [
        this._fanName(speed),
        zones === null ? "–" : String(zones),
        this._duration(ms),
        `${this._number(watts)} W`,
      ]),
    );
    this._table.replaceChildren(
      html(
        "table",
        {},
        html("thead", {}, line("th", ["Fan", "Open zones", "Time", "Average power"])),
        html("tbody", {}, ...body),
      ),
      html("p", { class: "note", text: `Over the last ${this._number(hours)} hours.` }),
    );
  }

  _duration(ms) {
    const minutes = Math.round(ms / 60e3);
    if (minutes < 1) return "< 1 min";
    if (minutes < 60) return `${minutes} min`;
    return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
  }
}

function register() {
  if (customElements.get("melview-power-card")) return;
  customElements.define("melview-power-card", MelViewPowerCard);
  window.customCards = window.customCards ?? [];
  window.customCards.push({
    type: "melview-power-card",
    name: "MelView power",
    description: "Power, fan speed and zones of an air conditioner on one chart",
  });
}

if (globalThis.customElements) {
  // Home Assistant replaces the browser's element registry while it starts. A cached copy
  // of this file can run before that, and a card registered then is never found, so wait
  // for Home Assistant's own root element (hc-main when casting).
  Promise.race(
    ["home-assistant", "hc-main"].map((name) => customElements.whenDefined(name)),
  ).then(register);
}
