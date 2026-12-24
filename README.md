# Memory chip news alerts

Checks public chip-industry feeds every 15 minutes, screens new memory stories with Claude, and sends short alerts through [ntfy](https://ntfy.sh).

- Each alert says whether it is official, data, a forecast or only reported, names the source, and opens the original article.
- Stock tips, price targets and repeats are dropped.
- The screen sees only the headline and excerpt in the feed. It does not verify the story.

## Setup

Add two repository secrets under Settings → Secrets and variables → Actions:

- `ANTHROPIC_API_KEY`: a Claude API key
- `NTFY_TOPIC`: a long random topic name. Anyone who knows it can read the alerts.

To try it, open Actions → Memory chip alerts → Run workflow and choose a mode. `live` also creates the saved spending record if it is missing. `timer` is for an outside scheduler and stops instead, like a scheduled run. To change sources, edit `feeds.toml`.

GitHub pauses scheduled workflows in public repositories after 60 days without repository activity. Turn it back on from the Actions tab.

## Spending limits

- At most one Claude call per run, 60 a day, $0.05 a day and $1.00 a month.
- Each story goes to Claude once, and failed calls are not retried.
- The highest possible cost is counted before each call, then replaced with the actual cost.
- Over a limit, or if Claude is unavailable, you get plain headlines marked UNFILTERED.
- If the saved spending record is missing, scheduled runs stop until you start one by hand in live mode.

These limits live in `alerts.py`. They are separate from the limits on the API account.

## Tests

    pip install -r requirements.txt pytest
    python -m pytest
