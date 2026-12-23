"""Signup to paid funnel and A/B test readouts, from plain SQL over SQLite.

    python3 funnel_ab.py funnel              # funnel by week and by channel
    python3 funnel_ab.py readout             # a verdict for every test
    python3 funnel_ab.py readout signup_copy_b
    python3 funnel_ab.py peeking             # why the early-stop rule exists
    python3 funnel_ab.py export              # writes examples/results.json for the browser demo

Reads data/app.db (run make_data.py first, or it builds it for you).
The SQL lives in sql/. The stats are written out below with the standard library only,
so you can check every formula. readout.js runs the same readout in a browser.
"""
import json
import math
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).parent
DB = ROOT / "data" / "app.db"
PLANS = json.loads((ROOT / "experiments.json").read_text(encoding="utf-8"))


# ---------- stats (mirrored line for line in readout.js) ----------

def erfc(x):
    """Complementary error function, Numerical Recipes erfcc. Fractional error under 1.2e-7."""
    z = abs(x)
    t = 1 / (1 + 0.5 * z)
    r = t * math.exp(-z * z - 1.26551223 + t * (1.00002368 + t * (0.37409196 + t * (0.09678418 + t * (
        -0.18628806 + t * (0.27886807 + t * (-1.13520398 + t * (1.48851587 + t * (-0.82215223 + t * 0.17087277)))))))))
    return r if x >= 0 else 2 - r


def norm_cdf(z):
    return 0.5 * erfc(-z / math.sqrt(2))


def norm_ppf(p):
    """Inverse of the normal CDF (Acklam's approximation, relative error under 1.2e-9)."""
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00]
    if p < 0.02425:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if p > 1 - 0.02425:
        return -norm_ppf(1 - p)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / \
           (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


def sample_size(baseline, mde, alpha=0.05, power=0.8):
    """Users needed per arm to detect an absolute lift of mde, two-sided test."""
    p1, p2 = baseline, baseline + mde
    z = norm_ppf(1 - alpha / 2) + norm_ppf(power)
    return math.ceil(z * z * (p1 * (1 - p1) + p2 * (1 - p2)) / (mde * mde))


def power_at(n, baseline, mde, alpha=0.05):
    """Chance of detecting the planned lift with n users per arm."""
    p1, p2 = baseline, baseline + mde
    se = math.sqrt((p1 * (1 - p1) + p2 * (1 - p2)) / n)
    return norm_cdf(mde / se - norm_ppf(1 - alpha / 2))


def two_proportion_test(n_a, x_a, n_b, x_b, alpha=0.05):
    """Pooled z test for the p-value, unpooled interval for the difference B minus A."""
    pa, pb = x_a / n_a, x_b / n_b
    pooled = (x_a + x_b) / (n_a + n_b)
    z = (pb - pa) / math.sqrt(pooled * (1 - pooled) * (1 / n_a + 1 / n_b))
    p_value = erfc(abs(z) / math.sqrt(2))
    half = norm_ppf(1 - alpha / 2) * math.sqrt(pa * (1 - pa) / n_a + pb * (1 - pb) / n_b)
    diff = pb - pa
    return {"rate_a": pa, "rate_b": pb, "diff": diff, "ci_low": diff - half, "ci_high": diff + half,
            "relative_lift": diff / pa if pa else None, "z": z, "p_value": p_value}


def srm_test(n_a, n_b, split_b=0.5):
    """Chi-square test (1 degree of freedom) that the arms match the planned split."""
    total = n_a + n_b
    exp_a, exp_b = total * (1 - split_b), total * split_b
    chi2 = (n_a - exp_a) ** 2 / exp_a + (n_b - exp_b) ** 2 / exp_b
    return {"chi2": chi2, "p_value": erfc(math.sqrt(chi2 / 2))}


# ---------- the readout rules ----------

def pct(x, places=1):
    return f"{x * 100:.{places}f}%"


def pts(x):
    text = f"{x * 100:+.1f}"
    return ("0.0" if text in ("-0.0", "+0.0") else text) + " points"


def readout(arms, plan, srm_alpha=0.001):
    """arms = {n_a, x_a, n_b, x_b, last_assigned}. Returns a verdict and the reasons for it.
    last_assigned and plan["planned_end"] are day numbers counted from the first day of the data.

    Order matters: a broken split or an early stop makes the numbers untrustworthy,
    so those are checked before anyone looks at lift.
    """
    n_a, x_a, n_b, x_b = arms["n_a"], arms["x_a"], arms["n_b"], arms["x_b"]
    need = sample_size(plan["baseline"], plan["mde"], plan["alpha"], plan["power"])
    have = min(n_a, n_b)
    srm = srm_test(n_a, n_b, plan["split_b"])
    test = two_proportion_test(n_a, x_a, n_b, x_b, plan["alpha"])
    power = power_at(have, plan["baseline"], plan["mde"], plan["alpha"])
    stopped_early = arms["last_assigned"] < plan["planned_end"]
    if srm["p_value"] < srm_alpha:
        verdict = "BLOCK"
        why = (f"Sample ratio mismatch: planned {pct(1 - plan['split_b'], 0)}/{pct(plan['split_b'], 0)}, "
               f"got {n_a:,}/{n_b:,} (p = {srm['p_value']:.1e}). Fix assignment before reading any result.")
    elif have < need and stopped_early:
        verdict = "BLOCK"
        why = (f"Stopped on day {arms['last_assigned']}, planned to run to day {plan['planned_end']}, with {have:,} of "
               f"{need:,} users per arm. An early stop after looking at results inflates false wins. Restart and run the plan.")
    elif have < need:
        verdict = "UNSURE"
        why = (f"Underpowered: {have:,} of {need:,} users per arm, so only a {pct(power, 0)} chance of seeing the "
               f"planned lift of {pts(plan['mde'])}. Do not call a winner.")
    elif test["p_value"] < plan["alpha"] and test["diff"] > 0:
        verdict = "SHIP"
        why = f"B beats A by {pts(test['diff'])}, p = {test['p_value']:.3f}, at full sample size."
    elif test["p_value"] < plan["alpha"]:
        verdict = "KEEP A"
        why = f"B trails A by {abs(test['diff']) * 100:.1f} points, p = {test['p_value']:.3f}."
    else:
        verdict = "NO WINNER"
        why = (f"Full sample size and no clear difference (p = {test['p_value']:.2f}). "
               f"If there is a lift, it is likely smaller than the {pts(plan['mde'])} the test was sized for.")
    return {"experiment": plan["name"], "verdict": verdict, "why": why, "need_per_arm": need,
            "have_per_arm": have, "power": round(power, 6), "srm_p": srm["p_value"],
            "rate_a": round(test["rate_a"], 6), "rate_b": round(test["rate_b"], 6),
            "diff": round(test["diff"], 6), "ci_low": round(test["ci_low"], 6), "ci_high": round(test["ci_high"], 6),
            "relative_lift": round(test["relative_lift"], 6), "p_value": round(test["p_value"], 6)}


def peeking_sim(runs=500, seed=11):
    """A/A tests (no real difference) checked every day and stopped at the first p < 0.05.

    Returns how often that habit declares a false winner, how often running the full
    plan does, and how many of the early stops the readout blocks.
    """
    import random
    rng = random.Random(seed)
    plan = {"name": "aa_test", "baseline": 0.2, "mde": 0.04, "alpha": 0.05, "power": 0.8,
            "split_b": 0.5, "planned_end": 14}
    peek_wins = full_wins = early = blocked = 0
    for _ in range(runs):
        n_a = x_a = n_b = x_b = 0
        stopped = None
        for day in range(1, 15):
            for _ in range(120):
                n_a += 1
                x_a += rng.random() < 0.2
                n_b += 1
                x_b += rng.random() < 0.2
            if stopped is None and day < 14 and two_proportion_test(n_a, x_a, n_b, x_b)["p_value"] < 0.05:
                stopped = {"n_a": n_a, "x_a": x_a, "n_b": n_b, "x_b": x_b,
                           "last_assigned": day}
        full = two_proportion_test(n_a, x_a, n_b, x_b)["p_value"] < 0.05
        full_wins += full
        if stopped or full:
            peek_wins += 1
        early += stopped is not None
        if stopped and readout(stopped, plan)["verdict"] == "BLOCK":
            blocked += 1
    return {"runs": runs, "peeking_false_wins": peek_wins, "full_plan_false_wins": full_wins,
            "early_stops": early, "early_stops_blocked": blocked}


# ---------- SQL ----------

def connect(path=DB):
    if not path.exists():
        import make_data
        make_data.build(path)
    db = sqlite3.connect(path)
    db.executescript((ROOT / "sql" / "01_user_steps.sql").read_text())
    return db


def query(db, name):
    cur = db.execute((ROOT / "sql" / name).read_text())
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def arm_counts(db):
    arms = {}
    for row in query(db, "04_ab_counts.sql"):
        side = arms.setdefault(row["experiment"], {"last_assigned": 0})
        side["n_" + row["variant"].lower()] = row["users"]
        side["x_" + row["variant"].lower()] = row["conversions"]
        side["last_assigned"] = max(side["last_assigned"], row["last_assigned"])
    return arms


def all_readouts(db):
    arms = arm_counts(db)
    return [readout(arms[p["name"]], p, PLANS["srm_alpha"]) for p in PLANS["experiments"] if p["name"] in arms]


def table(rows):
    cols = list(rows[0])
    widths = [max(len(str(c)), *(len(f"{r[c]:,}" if isinstance(r[c], int) else str(r[c])) for r in rows)) for c in cols]
    show = lambda v: f"{v:,}" if isinstance(v, int) else str(v)
    lines = ["  ".join(str(c).rjust(w) for c, w in zip(cols, widths))]
    lines += ["  ".join(show(r[c]).rjust(w) for c, w in zip(cols, widths)) for r in rows]
    return "\n".join(lines)


def main(argv):
    command = argv[1] if len(argv) > 1 else ""
    db = connect()
    if command == "funnel":
        print("Funnel by signup week (sample data)\n" + table(query(db, "02_funnel_by_week.sql")))
        print("\nFunnel by channel\n" + table(query(db, "03_funnel_by_segment.sql")))
    elif command == "readout":
        results = all_readouts(db)
        if len(argv) > 2:
            results = [r for r in results if r["experiment"] == argv[2]]
            if not results:
                sys.exit(f"No test named {argv[2]}")
        for r in results:
            print(f"{r['verdict']:<10} {r['experiment']}\n           A {pct(r['rate_a'])}  B {pct(r['rate_b'])}  "
                  f"lift {pts(r['diff'])} (95% CI {pts(r['ci_low'])} to {pts(r['ci_high'])})\n           {r['why']}\n")
    elif command == "peeking":
        sim = peeking_sim()
        print(f"{sim['runs']} A/A tests with no real difference, checked daily for 14 days:\n"
              f"  stop at first p < 0.05: {sim['peeking_false_wins']} false winners ({sim['peeking_false_wins'] / sim['runs']:.0%})\n"
              f"  run the full plan:      {sim['full_plan_false_wins']} false winners ({sim['full_plan_false_wins'] / sim['runs']:.0%})\n"
              f"  the readout blocks {sim['early_stops_blocked']} of the {sim['early_stops']} early stops")
    elif command == "export":
        out = {"note": "Sample data for a made-up product. Built by funnel_ab.py export.",
               "srm_alpha": PLANS["srm_alpha"], "plans": PLANS["experiments"], "arms": arm_counts(db),
               "funnel_by_week": query(db, "02_funnel_by_week.sql"),
               "funnel_by_segment": query(db, "03_funnel_by_segment.sql"), "readouts": all_readouts(db)}
        (ROOT / "examples" / "results.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
        print("Wrote examples/results.json")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
