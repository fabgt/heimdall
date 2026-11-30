// Pure counting logic for the person detector: no DOM, no globals.
export function filterPersons(predictions, minScore = 0.5) {
  if (!Array.isArray(predictions)) return [];
  return predictions.filter(
    (p) => p && p.class === "person" && typeof p.score === "number" && p.score >= minScore,
  );
}

// Median of integers; lower median for even length; 0 for empty.
export function median(values) {
  if (!values || values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.ceil(sorted.length / 2) - 1];
}

// Smoothed "now" = median of the last `window` raw counts; peak = max of the smoothed count.
export function createCounter({ window = 5 } = {}) {
  let history = [];
  let peak = 0;
  return {
    push(raw) {
      history.push(raw);
      if (history.length > window) history.shift();
      const now = median(history);
      if (now > peak) peak = now;
      return { now, peak };
    },
    reset() {
      history = [];
    },
  };
}
