import test from "node:test";
import assert from "node:assert/strict";
import { filterPersons, median, createCounter } from "../static/people.js";

test("filterPersons keeps persons with score >= 0.5", () => {
  const preds = [
    { class: "person", score: 0.5 },
    { class: "person", score: 0.49 },
    { class: "dog", score: 0.99 },
    { class: "person", score: 0.9 },
  ];
  assert.deepEqual(filterPersons(preds).map((p) => p.score), [0.5, 0.9]);
});

test("filterPersons custom threshold and tolerant of bad input", () => {
  assert.equal(filterPersons([{ class: "person", score: 0.6 }], 0.7).length, 0);
  assert.deepEqual(filterPersons([null, {}, { class: "person" }, { score: 0.9 }]), []);
  assert.deepEqual(filterPersons(undefined), []);
});

test("median", () => {
  assert.equal(median([]), 0);
  assert.equal(median([3]), 3);
  assert.equal(median([1, 3, 2]), 2);
  assert.equal(median([1, 2]), 1);
  assert.equal(median([4, 1, 3, 2]), 2);
});

test("counter smooths a one-frame false positive and peak ignores it", () => {
  const c = createCounter();
  c.push(0); c.push(0);
  assert.deepEqual(c.push(1), { now: 0, peak: 0 });
  assert.deepEqual(c.push(0), { now: 0, peak: 0 });
});

test("counter follows a stable count and keeps the peak", () => {
  const c = createCounter();
  let r;
  for (let i = 0; i < 5; i++) r = c.push(2);
  assert.deepEqual(r, { now: 2, peak: 2 });
  for (let i = 0; i < 5; i++) r = c.push(0);
  assert.deepEqual(r, { now: 0, peak: 2 });
});

test("counter window is limited", () => {
  const c = createCounter({ window: 3 });
  c.push(5); c.push(5); c.push(5);
  c.push(1); c.push(1);
  assert.equal(c.push(1).now, 1);
});

test("reset clears the window but keeps the peak", () => {
  const c = createCounter();
  for (let i = 0; i < 3; i++) c.push(3);
  c.reset();
  assert.deepEqual(c.push(0), { now: 0, peak: 3 });
});
