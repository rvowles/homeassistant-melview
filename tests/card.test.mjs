// Run with: node --test tests/
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  addState,
  averages,
  scale,
  spans,
  stateAt,
  summarise,
  toTimeline,
} from "../custom_components/mitsubishi_melview/www/melview-power-card.js";

const line = (...pairs) => pairs.map(([t, s]) => ({ t, s }));

test("history becomes a timeline without repeats", () => {
  const rows = [
    { s: "on", lu: 1 },
    { s: "on", lu: 2 },
    { s: "off", lu: 3 },
  ];
  assert.deepEqual(toTimeline(rows), line([1000, "on"], [3000, "off"]));
  assert.deepEqual(toTimeline(undefined), []);
});

test("late and repeated states are ignored", () => {
  const timeline = line([10, "on"]);
  assert.equal(addState(timeline, 20, "on"), false);
  assert.equal(addState(timeline, 5, "off"), false);
  assert.equal(addState(timeline, 20, "off"), true);
});

test("state at a time", () => {
  const timeline = line([10, "a"], [20, "b"]);
  assert.deepEqual(
    [5, 10, 19, 20, 99].map((t) => stateAt(timeline, t)),
    [undefined, "a", "a", "b", "b"],
  );
});

test("spans are cut to the window", () => {
  assert.deepEqual(spans(line([0, "a"], [10, "b"], [40, "c"]), 5, 30), [
    { from: 5, to: 10, s: "a" },
    { from: 10, to: 30, s: "b" },
  ]);
});

test("averages are weighted by time and leave gaps", () => {
  const power = line([0, "100"], [15, "300"], [20, "unavailable"], [30, "50"]);
  assert.deepEqual(averages(power, 0, 40, 4), [100, 200, null, 50]);
});

test("power is averaged for each fan speed and zone count", () => {
  const power = line([0, "1000"], [10, "2000"], [20, "3000"], [30, "5"]);
  const fan = line([0, "33"], [20, "unknown"], [30, "0"]);
  const zones = line([0, "1"], [30, "0"]);
  assert.deepEqual(summarise(power, fan, zones, 0, 40), [
    { fan: "0", zones: 0, ms: 10, watts: 5 },
    { fan: "33", zones: 1, ms: 20, watts: 1500 },
    { fan: "unknown", zones: 1, ms: 10, watts: 3000 },
  ]);
});

test("the scale ends on a round number above the data", () => {
  assert.deepEqual(scale(2400), { max: 3000, step: 1000 });
  assert.deepEqual(scale(0), { max: 40, step: 10 });
  assert.ok(scale(1510).max >= 1510);
});
