"""Build the sample database: about 6,000 made-up signups and 20,000 events.

    python3 make_data.py            # writes data/app.db

Same seed, same data, every time. The true effects of each test live only in
this file, the way they would in real life: the readout has to find them.

Times are days since the sample started, with no calendar dates: day 1 is a Monday,
and 1.5 is noon on day 1. Weeks run day 1 to 7, day 8 to 14, and so on.
"""
import json
import random
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).parent
SEED = 7
START = 8 * 60  # signups start at 8:00 on day 1, in minutes
DAYS = 84  # 12 weeks of signups

CHANNELS = [("search", 0.40, 0.00), ("referral", 0.20, 0.08), ("paid_social", 0.25, -0.07), ("partner", 0.15, 0.03)]
SIZES = [("solo", 0.50, -0.05), ("team", 0.35, 0.00), ("business", 0.15, 0.08)]
BASE = {"activated": 0.52, "trial_started": 0.42, "paid": 0.38}  # each step given the one before

# Hidden truth. traffic = share of eligible signups in the test; split_b = chance of landing in B.
TESTS = {
    "pricing_page_v2": dict(first=0, last=83, traffic=1.0, split_b=0.5, step="paid", lift=0.15),
    "onboarding_checklist": dict(first=0, last=55, traffic=0.9, split_b=0.5, step="activated", lift=0.0),
    "trial_length_21d": dict(first=28, last=83, traffic=1.0, split_b=0.45, step="trial_started", lift=0.0),
    "signup_copy_b": dict(first=0, last=13, traffic=1.0, split_b=0.5, step="activated", lift=0.10),
    "welcome_email_nudge": dict(first=0, last=83, traffic=0.12, split_b=0.5, step="trial_started", lift=0.03),
}

SCHEMA = """
CREATE TABLE users (user_id INTEGER PRIMARY KEY, signed_up_at REAL, channel TEXT, company_size TEXT);
CREATE TABLE events (event_id INTEGER PRIMARY KEY, user_id INTEGER, event_name TEXT, occurred_at REAL);
CREATE TABLE assignments (user_id INTEGER, experiment TEXT, variant TEXT, assigned_at REAL);
CREATE TABLE experiments (name TEXT PRIMARY KEY, metric_event TEXT, start INTEGER, planned_end INTEGER);
CREATE INDEX events_by_user ON events (user_id, event_name, occurred_at);
"""


def pick(rng, options):
    roll, total = rng.random(), 0.0
    for name, share, bump in options:
        total += share
        if roll < total:
            return name, bump
    return options[-1][0], options[-1][2]


def stamp(minutes):
    """Minutes since midnight before day 1, as a day number: 1.5 is noon on day 1."""
    return round(1 + minutes / 1440, 6)


def build(path=ROOT / "data" / "app.db"):
    rng = random.Random(SEED)
    path.parent.mkdir(exist_ok=True)
    if path.exists():
        path.unlink()
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    plans = json.loads((ROOT / "experiments.json").read_text())["experiments"]
    db.executemany("INSERT INTO experiments VALUES (?,?,?,?)",
                   [(p["name"], p["metric_event"], p["start"], p["planned_end"]) for p in plans])
    users, events, assigns = [], [], []
    user_id = 0
    for day in range(DAYS):
        for _ in range(rng.randint(55, 88)):
            user_id += 1
            signed = START + day * 1440 + rng.randint(0, 720)
            channel, c_bump = pick(rng, CHANNELS)
            size, s_bump = pick(rng, SIZES)
            users.append((user_id, stamp(signed), channel, size))
            lift = {"activated": c_bump, "trial_started": s_bump, "paid": 0.0}
            for name, t in TESTS.items():
                if t["first"] <= day <= t["last"] and rng.random() < t["traffic"]:
                    variant = "B" if rng.random() < t["split_b"] else "A"
                    assigns.append((user_id, name, variant, stamp(signed)))
                    if variant == "B":
                        lift[t["step"]] += t["lift"]
            events.append((user_id, "signup", signed))
            when = signed
            for step in ("activated", "trial_started", "paid"):
                if rng.random() >= BASE[step] + lift[step]:
                    break
                when += rng.randint(2, 96) * 60
                events.append((user_id, step, when))
            for _ in range(rng.choice([0, 0, 1, 1, 2, 3, 4])):
                events.append((user_id, "viewed_pricing", signed + rng.randint(0, 200) * 60))
    events.sort(key=lambda e: e[2])
    db.executemany("INSERT INTO users VALUES (?,?,?,?)", users)
    db.executemany("INSERT INTO events (user_id, event_name, occurred_at) VALUES (?,?,?)",
                   [(u, n, stamp(t)) for u, n, t in events])
    db.executemany("INSERT INTO assignments VALUES (?,?,?,?)", assigns)
    db.commit()
    db.close()
    return len(users), len(events)


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "app.db"
    n_users, n_events = build(out)
    print(f"Wrote {out}: {n_users:,} signups, {n_events:,} events (sample data)")
