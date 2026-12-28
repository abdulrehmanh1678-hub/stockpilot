// The same sums as sales/services.py, in whole cents and hundredths of a percent.
// tests/test_totals_match.py checks that the two always agree.
"use strict";

// BigInt, because a large amount times a large share no longer fits an ordinary number exactly.
// Divide and round halves up. Nothing here is ever below zero.
const divideRounded = (amount, by) => (2n * amount + by) / (2n * by);

// Split a total in proportion to the weights, so that the parts add up to it.
function shareOut(total, weights) {
  const whole = weights.reduce((sum, weight) => sum + weight, 0n);
  let running = 0n;
  let given = 0n;
  return weights.map((weight) => {
    if (!whole) return 0n;
    running += weight;
    const part = divideRounded(total * running, whole) - given;
    given += part;
    return part;
  });
}

// lines: [{ amount: cents, tax: percent }]
function workOutTotals(lines, discountPercent, taxIncluded) {
  const amounts = lines.map((line) => BigInt(line.amount));
  const subtotal = amounts.reduce((sum, amount) => sum + amount, 0n);
  const discounts = shareOut(divideRounded(subtotal * BigInt(Math.round(discountPercent * 100)), 10000n), amounts);

  // Tax is rounded once for each rate, over all of its lines.
  const taxed = new Map();
  let net = 0n;
  lines.forEach((line, index) => {
    const rate = BigInt(Math.round(line.tax * 100));
    const amount = amounts[index] - discounts[index];
    taxed.set(rate, (taxed.get(rate) || 0n) + amount);
    net += amount;
  });
  let tax = 0n;
  for (const [rate, amount] of taxed) tax += divideRounded(amount * rate, taxIncluded ? 10000n + rate : 10000n);
  return { subtotal: Number(subtotal), tax: Number(tax), total: Number(taxIncluded ? net : net + tax) };
}

if (typeof module !== "undefined") module.exports = { workOutTotals };
