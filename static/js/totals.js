// The same sums as sales/services.py, in whole cents and hundredths of a percent.
// tests/test_totals_match.py checks that the two always agree.
"use strict";

// Divide and round halves up, using whole numbers only.
function divideRounded(amount, by) {
  const doubled = 2 * amount + by;
  return (doubled - (doubled % (2 * by))) / (2 * by);
}

function workOutTotals(amounts, discountPercent, taxRate, taxIncluded) {
  const discountParts = Math.round(discountPercent * 100);
  const taxParts = Math.round(taxRate * 100);
  const subtotal = amounts.reduce((sum, amount) => sum + amount, 0);
  const net = subtotal - divideRounded(subtotal * discountParts, 10000);
  const tax = taxIncluded
    ? divideRounded(net * taxParts, 10000 + taxParts)
    : divideRounded(net * taxParts, 10000);
  return { subtotal, tax, total: taxIncluded ? net : net + tax };
}

if (typeof module !== "undefined") module.exports = { workOutTotals };
