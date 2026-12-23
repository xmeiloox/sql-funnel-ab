# SQL funnel and A/B readout

Builds a signup to paid funnel with plain SQL and reads A/B tests the way a careful analyst would: it checks the split and the sample size before it looks at lift.

[Try it in your browser](https://xmeiloox.github.io/work/tool-funnel-ab-readout.html)

![SQL funnel and A/B readout running on made-up sample data](docs/demo.png)

```
$ python3 funnel_ab.py readout
SHIP       pricing_page_v2
           A 8.8%  B 11.1%  lift +2.3 points (95% CI +0.7 points to +3.8 points)
           B beats A by +2.3 points, p = 0.003, at full sample size.

NO WINNER  onboarding_checklist
           A 54.6%  B 54.5%  lift -0.1 points (95% CI -3.3 points to +3.2 points)
           Full sample size and no clear difference (p = 0.96). If there is a lift, it is likely smaller than the +5.0 points the test was sized for.

BLOCK      trial_length_21d
           A 20.6%  B 20.5%  lift 0.0 points (95% CI -2.5 points to +2.5 points)
           Sample ratio mismatch: planned 50%/50%, got 2,287/1,827 (p = 7.4e-13). Fix assignment before reading any result.

BLOCK      signup_copy_b
           A 56.2%  B 61.8%  lift +5.6 points (95% CI -0.5 points to +11.8 points)
           Stopped on day 14, planned to run to day 56, with 493 of 1,554 users per arm. An early stop after looking at results inflates false wins. Restart and run the plan.

UNSURE     welcome_email_nudge
           A 21.8%  B 24.9%  lift +3.1 points (95% CI -3.1 points to +9.3 points)
           Underpowered: 357 of 1,786 users per arm, so only a 24% chance of seeing the planned lift of +4.0 points. Do not call a winner.
```

Everything here is sample data for a made-up team budgeting app called Tallyfern.

## In plain words

**What the SQL does.** Four short files in `sql/` turn raw event logs into answers. `01_user_steps.sql` makes one row per signup that says whether that person activated, then started a trial, then paid, in that order. `02` and `03` count those rows by signup week and by channel, so you can see which week or channel leaks. `04` counts, for each test, how many people landed in A and B and how many of them reached the test's goal after they were assigned. Those counts are all the readout needs.

**Why check the split first.** If a test is meant to send half its users to each version and one side gets noticeably more, something in the assignment is broken (a redirect that drops people, a bot filter on one side). The users in A and B are then no longer alike, so any difference in results could come from the bug, not the change. In the sample, `trial_length_21d` got 2,287 against 1,827 users. The chance of a gap that big from a fair coin is under 1 in a trillion, so the readout blocks it before anyone looks at the lift.

**Why peeking matters.** A 95% test accepts a 5% chance of calling a winner when there is none, but only if you look once, at the planned end. Every extra look is another chance for noise to cross the line. The simulation below runs 500 tests where A and B are identical. Checking daily and stopping the first time p dips under 0.05 called a false winner in 19% of them. Waiting for the planned end called one in 4%, close to the promised 5%. So a team that peeks and stops early ships more than four times as many changes that do nothing. The readout blocks any test that stopped before its planned end and sample size.

**The SQL is real.** It runs on SQLite, which ships with Python, and uses no special functions, so it pastes into most SQL tools with small changes. To run one file yourself:

```
python3 make_data.py
python3 -c "import sqlite3; db = sqlite3.connect('data/app.db'); db.executescript(open('sql/01_user_steps.sql').read()); [print(r) for r in db.execute(open('sql/03_funnel_by_segment.sql').read())]"
```

The tests rebuild the database and check that the week and channel tables both add up to all 6,050 signups. A separate recount of the funnel in plain Python, with no SQL, gives the same 3,234 activated, 1,285 trials and 602 paid.

## Who it's for

Growth and PLG product marketers who own a self-serve funnel and get asked whether a test won. Run it before the result goes on a slide.

## Run it

```
git clone https://github.com/xmeiloox/sql-funnel-ab
cd sql-funnel-ab
python3 make_data.py          # about 6,000 made-up signups and 20,000 events in data/app.db
python3 funnel_ab.py funnel   # funnel by week and by channel
python3 funnel_ab.py readout  # a verdict for every test in experiments.json
python3 funnel_ab.py peeking  # shows why the early-stop rule exists
```

Python 3 and nothing to install. SQLite ships with Python. Only the tests need a package: `pip install pytest`.

## How it works

1. **Data (script).** `make_data.py` writes four tables: users, events, test assignments and test plans. The true effect of each test is hidden in that script, so the readout has to find it like it would in real life.
2. **Funnel (SQL).** The queries in `sql/` build one row per user with the first time they activated, started a trial and paid. A step only counts if the step before it came first. Then they group by signup week and by channel. You can paste them into any SQL tool.
3. **Plan (a person).** Each test in `experiments.json` has its baseline rate, the smallest lift worth finding, and a planned last day, written before the test starts. Days are counted from the first day of the data: the sample holds no calendar dates, and its times are day numbers (1.5 is noon on day 1). The readout holds the test to that plan.
4. **Readout (plain rules, in this order).**
   - Sample ratio check. A chi-square test against the planned split. If the arms are lopsided, assignment is broken and nothing else matters: BLOCK.
   - Early stop check. If the test stopped before its planned end without reaching the planned sample size, it was probably stopped because someone liked what they saw: BLOCK.
   - Power check. Too few users to see the planned lift: UNSURE, no winner called.
   - Only then, a two-proportion z test with a 95% confidence interval on the lift: SHIP, KEEP A or NO WINNER.
5. **Decision (a person).** The verdict and its reason go to whoever owns the test. The tool never changes a feature flag.

The stats are written out by hand with the standard library (normal curve, inverse normal, sample size, power, z test, chi-square) so every formula can be checked. There is no AI in the readout. A yes or no rule about sample size should give the same answer every time.

`readout.js` runs the same rules in the browser. `demo.html` shows the saved results, lets you type in your own test, and runs the 500 A/A tests below live in the page. To open the demo, run `python3 -m http.server` in this folder and go to http://localhost:8000/demo.html. The page loads the sample files, and browsers block that when the file is opened directly.

## Why the early stop rule

`python3 funnel_ab.py peeking` runs 500 A/A tests where B is identical to A, checks each one daily for 14 days, and stops at the first p below 0.05:

```
500 A/A tests with no real difference, checked daily for 14 days:
  stop at first p < 0.05: 94 false winners (19%)
  run the full plan:      21 false winners (4%)
  the readout blocks 93 of the 93 early stops
```

Checking every day and stopping on a good day turns a 5% false win rate into about 19%. The readout blocked all 93 early stops. The 94th false winner only crossed the line on day 14, the planned last day, so it was not an early stop. The run uses a fixed seed so anyone gets the same numbers. Across ten other seeds (5,000 A/A tests) the rates were 22% and 5%, so 19% is on the low side, not a lucky pick. The browser demo uses a new seed on each click, so its numbers move around that range.

## How it was tested

```
python3 -m pytest -q
22 passed, 5 subtests passed in 0.84s
```

- The stats are checked against known values: normal table quantiles (1.959964 at 97.5%), a worked z test (200 of 1,000 against 250 of 1,000 gives z 2.677 and p 0.0074), a hand-worked sample size (2,504 per arm for 10% to 12.5%), and a chi-square split check (1,150 against 950 gives p 1.3e-5). The error function is checked against Python's own to within 2 in 10 million.
- Each readout rule has a test, including a big lift on 300 users per arm that has p below 0.05 and still gets UNSURE.
- The five sample tests get five expected verdicts: SHIP, NO WINNER, BLOCK for the split, BLOCK for the early stop, UNSURE.
- The funnel only shrinks step to step, and the week and channel tables add up to the same 6,050 signups.
- One test runs the JavaScript readout on the saved results and fails if any verdict, reason or number differs from Python.

These tests show the math and rules work as written on sample data. They don't show how often a real team's tests would be blocked.

## What it can't do yet

- One metric per test, two arms, conversion rates only. No revenue per user, no multiple arms.
- No sequential testing method that would make daily looks safe. It blocks early stops instead.
- No check for novelty effects or for users who sit in several tests at once.
- The funnel counts a step only once per user and ignores time windows (for example, paid within 30 days).
- It reads the day of the last assignment as the day the test stopped, so it is for finished tests. A test that is still running and short of its sample size reads as an early stop.

## How it was made

Built with Claude from Mei's PMM process.

## License

MIT, see [LICENSE](LICENSE).
