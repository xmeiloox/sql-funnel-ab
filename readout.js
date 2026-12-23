// The same stats and readout rules as funnel_ab.py, for the browser demo.
// It reads the precomputed arm counts in examples/results.json (the SQL runs in Python).

function erfc(x) {
  const z = Math.abs(x);
  const t = 1 / (1 + 0.5 * z);
  const r = t * Math.exp(-z * z - 1.26551223 + t * (1.00002368 + t * (0.37409196 + t * (0.09678418 + t * (
    -0.18628806 + t * (0.27886807 + t * (-1.13520398 + t * (1.48851587 + t * (-0.82215223 + t * 0.17087277)))))))));
  return x >= 0 ? r : 2 - r;
}

const normCdf = (z) => 0.5 * erfc(-z / Math.SQRT2);

function normPpf(p) {
  const a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
    1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00];
  const b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
    6.680131188771972e+01, -1.328068155288572e+01];
  const c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
    -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00];
  const d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00];
  if (p < 0.02425) {
    const q = Math.sqrt(-2 * Math.log(p));
    return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) /
      ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1);
  }
  if (p > 1 - 0.02425) return -normPpf(1 - p);
  const q = p - 0.5, r = q * q;
  return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q /
    (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1);
}

function sampleSize(baseline, mde, alpha = 0.05, power = 0.8) {
  const p1 = baseline, p2 = baseline + mde;
  const z = normPpf(1 - alpha / 2) + normPpf(power);
  return Math.ceil(z * z * (p1 * (1 - p1) + p2 * (1 - p2)) / (mde * mde));
}

function powerAt(n, baseline, mde, alpha = 0.05) {
  const p1 = baseline, p2 = baseline + mde;
  const se = Math.sqrt((p1 * (1 - p1) + p2 * (1 - p2)) / n);
  return normCdf(mde / se - normPpf(1 - alpha / 2));
}

function twoProportionTest(nA, xA, nB, xB, alpha = 0.05) {
  const pa = xA / nA, pb = xB / nB, pooled = (xA + xB) / (nA + nB);
  const z = (pb - pa) / Math.sqrt(pooled * (1 - pooled) * (1 / nA + 1 / nB));
  const half = normPpf(1 - alpha / 2) * Math.sqrt(pa * (1 - pa) / nA + pb * (1 - pb) / nB);
  const diff = pb - pa;
  return { rate_a: pa, rate_b: pb, diff, ci_low: diff - half, ci_high: diff + half,
    relative_lift: pa ? diff / pa : null, z, p_value: erfc(Math.abs(z) / Math.SQRT2) };
}

function srmTest(nA, nB, splitB = 0.5) {
  const total = nA + nB, expA = total * (1 - splitB), expB = total * splitB;
  const chi2 = (nA - expA) ** 2 / expA + (nB - expB) ** 2 / expB;
  return { chi2, p_value: erfc(Math.sqrt(chi2 / 2)) };
}

const pct = (x, places = 1) => (x * 100).toFixed(places) + "%";
function pts(x) {
  const text = (x >= 0 ? "+" : "") + (x * 100).toFixed(1);
  return (text === "-0.0" || text === "+0.0" ? "0.0" : text) + " points";
}
const num = (n) => n.toLocaleString("en-US");
const round = (x) => Math.round(x * 1e6) / 1e6;

function readout(arms, plan, srmAlpha = 0.001) {
  const { n_a, x_a, n_b, x_b } = arms;
  const need = sampleSize(plan.baseline, plan.mde, plan.alpha, plan.power);
  const have = Math.min(n_a, n_b);
  const srm = srmTest(n_a, n_b, plan.split_b);
  const test = twoProportionTest(n_a, x_a, n_b, x_b, plan.alpha);
  const power = powerAt(have, plan.baseline, plan.mde, plan.alpha);
  const stoppedEarly = arms.last_assigned < plan.planned_end;
  let verdict, why;
  if (srm.p_value < srmAlpha) {
    verdict = "BLOCK";
    why = `Sample ratio mismatch: planned ${pct(1 - plan.split_b, 0)}/${pct(plan.split_b, 0)}, ` +
      `got ${num(n_a)}/${num(n_b)} (p = ${srm.p_value.toExponential(1)}). Fix assignment before reading any result.`;
  } else if (have < need && stoppedEarly) {
    verdict = "BLOCK";
    why = `Stopped on day ${arms.last_assigned}, planned to run to day ${plan.planned_end}, with ${num(have)} of ` +
      `${num(need)} users per arm. An early stop after looking at results inflates false wins. Restart and run the plan.`;
  } else if (have < need) {
    verdict = "UNSURE";
    why = `Underpowered: ${num(have)} of ${num(need)} users per arm, so only a ${pct(power, 0)} chance of seeing the ` +
      `planned lift of ${pts(plan.mde)}. Do not call a winner.`;
  } else if (test.p_value < plan.alpha && test.diff > 0) {
    verdict = "SHIP";
    why = `B beats A by ${pts(test.diff)}, p = ${test.p_value.toFixed(3)}, at full sample size.`;
  } else if (test.p_value < plan.alpha) {
    verdict = "KEEP A";
    why = `B trails A by ${(Math.abs(test.diff) * 100).toFixed(1)} points, p = ${test.p_value.toFixed(3)}.`;
  } else {
    verdict = "NO WINNER";
    why = `Full sample size and no clear difference (p = ${test.p_value.toFixed(2)}). ` +
      `If there is a lift, it is likely smaller than the ${pts(plan.mde)} the test was sized for.`;
  }
  return { experiment: plan.name, verdict, why, need_per_arm: need, have_per_arm: have, power: round(power),
    srm_p: srm.p_value, rate_a: round(test.rate_a), rate_b: round(test.rate_b), diff: round(test.diff),
    ci_low: round(test.ci_low), ci_high: round(test.ci_high), relative_lift: round(test.relative_lift),
    p_value: round(test.p_value) };
}

if (typeof module !== "undefined") module.exports = { erfc, normCdf, normPpf, sampleSize, powerAt, twoProportionTest, srmTest, readout };
