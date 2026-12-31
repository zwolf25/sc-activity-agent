# SC Activity Agent

Generates realistic ServiceChannel activity through the public API: work orders, proposals and invoices, with Subscriber actions done as Subscribers and Provider actions done as Providers, so the audit trail reads like real work.

You run it on your own machine, connect your own integration apps, and choose your own locations. It creates work orders only where one of your provider connections holds Rank 1 for the trade, then walks each work order from creation to a paid invoice.

## Prerequisites

- One Subscriber integration app and one Provider integration app per environment. Clients do not cross environments.
- **Check-in/out permission for each Subscriber and Provider pair.** ServiceChannel must enable XML check-in/out (between that Subscriber and Provider) or GPS check-in/out (for the Subscriber). Without it, check-in returns 403 error 804 and the Errors page says so. Repeat for every new pair. The Setup page shows each pair's status and the request text to send.
- **Provider billing exemption.** If the first invoice returns error 1145 (outstanding balance), a Super Admin must open Fixxbook > CSA Billing, mark the provider "paid by check" and extend its grace period. Demo providers hit this.

A ServiceChannel support team member sets up the check-in/out permission, so ask early. Request text: "Please link Subscriber ID <subscriber id> with Provider ID <provider id> for API work and enable XML check-in/out (and GPS check-in/out if a radius is wanted) for this pair."

## Quick start

**Install with Python.** You need Python 3.11 or newer; the installer checks and tells you how to get it if it is missing.

- macOS or Linux: `curl -fsSL https://raw.githubusercontent.com/zwolf25/sc-activity-agent/main/install.sh | sh` (add `-s sb2` after `sh` for an SB2 instance; the default is Production)
- Windows (PowerShell): `irm https://raw.githubusercontent.com/zwolf25/sc-activity-agent/main/install.ps1 | iex`

It creates a launcher named SC Activity Agent (in `~/Applications` on macOS, the Start menu on Windows). Double-click it: it starts the agent if needed and opens the console in your browser. The agent keeps running when you close the tab. Turn on Start at login in Settings so it runs after a restart. Update from Settings > Check for updates, or with `agent update`. An update pauses the agent, saves a backup, installs the release and restarts; if the new version does not start, the old version and your data come back.

**By hand (developers).** `pip install "https://github.com/zwolf25/sc-activity-agent/archive/refs/tags/<tag>.zip"`, then `agent init --env sb2` (or `prod`; locked per data folder), then `agent install-app` or `agent run`.

**Setup.** The console walks you through:

1. Add one **Subscriber** connection (an integration app: client ID and secret) and a Subscriber user.
2. Enter the Subscriber ID and press Save and check users. The agent shows the Subscriber user's own dashboard and its issue list (Dashboard column; the refresh icon checks it again), and draws problems from that list. To use another list, assign another dashboard to that user in ServiceChannel and check again. The list we build and test against is [SCActivityAgentIssueList.xlsx](sc_activity_agent/SCActivityAgentIssueList.xlsx) (notes in [issue-list/](issue-list/); also attached to each release and downloadable from Settings); load it on your Subscriber's dashboard to run the same setup.
3. Add one **Provider** connection per provider you play, with its Provider ID and users.
4. Add your locations: on the Locations page click Load, search the list, tick several rows (or paste store IDs as a list or CSV) and click Add selected. Ids, coordinates and time zone come from ServiceChannel. The Locations page also shows the trades the agent can create, the trades it skips because another provider is Rank 1, and a Refresh now button that re-reads Rank 1 straight away (otherwise it refreshes daily).
5. On Connections, tick **Can do** for each user. The first user on a connection starts with every action; later users start empty. Each action needs at least one user, and every Provider needs a user who can check in. Add several Provider users to look like a real crew: the agent picks randomly among the users who can do an action and belong to the WO's provider, and a check-out is done by the tech who checked in.
6. Review the **Behavior** settings.

**Checklists.** If your Subscriber has checklists set up in ServiceChannel for a trade and location, Settings > Work > "Answer checklists at check-out" makes the provider answer them when it checks out, with a before-and-after photo where a picture is asked for. It is off by default, and it does nothing where no checklist exists. The agent cannot create checklists; set them up in ServiceChannel.

**Photos.** Two Behavior sliders, both 0 by default: "Before photo on new WOs %" and "After photo on closing note %". The photos come from a library that ships with the app, matched to the WO's trade, and a WO's before and after photos come from the same scene.

**Star ratings and rework.** Two Behavior sliders, both 0 by default: "Star rating on review %" (the share of reviews that carry a star rating) and "Unsatisfactory work % of rated reviews" (of the rated ones, the share that get 1 or 2 stars with a comment, the rest get 3 to 5; the WO goes back to In Progress, the provider returns for another visit, and the Subscriber reviews again). At most one rework round per WO.

**PM work orders.** A toggle under Settings > Work, off by default: "Work planned-maintenance (PM) work orders". Once an hour the agent looks for open PM work orders at your locations that are held by one of your providers (in a trade where your provider is Rank 1, without the protect label) and plans them like any other: accept, check-in, check-out, review, and an invoice only if the work order allows one. Subscribers cannot create PM work orders through the API, so it only picks up existing ones.

**Avoided work orders.** Behavior has "Skip a create when the same issue is already open" (on by default, right under Work orders per month): before each new work order the agent asks ServiceChannel for open duplicates and skips the create on a hit. The Behavior slider "Solved by troubleshooting %" (0 by default) records that share of new issues as solved by Guided Troubleshooting instead of creating a work order; check it in the Audit log (action `solved_issue`).

Work order creation only runs while the agent runs. If the machine sleeps, the agent notices the gap and moves the remaining steps forward. Settings > System chooses how. Start at login is on the Settings page and cannot wake a sleeping machine.

## Production and test

Production and SB2 are two separate instances with their own data, keys and ports (8080 and 8081). Nothing switches between them. On a Production instance, Connections has an **Open SB2 test instance** button that starts the SB2 copy. The SB2 copy lives in a folder beside the Production data folder, with `-sb2` added to its name. Integration apps are registered per environment, so the SB2 copy needs SB2 apps.


## Factory reset

Settings > System > Danger zone > Factory reset clears all data and settings and starts setup again, without a reinstall. It saves a backup first, keeps the environment, port and secret key, and does not delete work orders already in ServiceChannel (run Clean-up first for that). You must type RESET to confirm. Settings > Backups > Restore brings a backup back while the agent runs.

## Telegram alerts (optional)

Settings > Alerts walks you through it, with a check at each step:

1. In Telegram, message @BotFather, send `/newbot`, and copy the token.
2. Paste the token on Settings > Alerts. The app shows the bot's name.
3. Open the bot in Telegram, press **Start**, then click **Find my chat** there.
4. Click **Send test message**, then tick the alerts you want and **Send alerts**.

Alerts cover a step that failed after its retries, check-in blocked (error 804), a connection or login failure, and the agent coming back after being offline over an hour. A message names the WO, the location, the step and the error text, so that text goes to Telegram. Nothing else is sent. The token is stored encrypted. The same alert is not repeated within 6 hours, and at most 10 go out per hour.

**Action buttons** (optional) add Retry, Skip step, Pause agent and Cancel WO to an alert. The agent reads taps by asking Telegram (outbound only; no open port). Only the chat saved in Settings can tap. Cancel WO asks for a yes first. Each tap is logged in the `changes` setting.

Each instance has its own bot. Set up Production on its Settings > Alerts page. To get SB2 alerts, set up a second bot on the SB2 instance's Settings > Alerts page; messages start with [PROD] or [SB2]. Buttons need one bot per instance, because one bot's taps can be read by only one program.

## Commands

| Command | What it does |
|---|---|
| `agent init --env prod\|sb2` | Create an instance and lock its environment |
| `agent run` | Run the engine and the console |
| `agent open` | Start the agent if needed and open the console |
| `agent install-app` | Create a launcher with an icon |
| `agent login on\|off\|status` | Start at login |
| `agent pause` / `agent resume` | Block or allow writes |
| `agent status` | Counts and state |
| `agent update` | Install the latest GitHub Release |
| `agent get [key]` / `agent set key value` | Show or change a setting, for example `agent set behavior.proposal_rate 10`. A running agent uses it on the next tick |
| `agent plan <WO id>` | List a work order's steps |
| `agent step <id> retry\|skip\|due +2h` | Retry, skip or reschedule one step |

Every `set` and `step` change is recorded in the `changes` setting (`agent get changes`). These commands are also how an AI assistant such as Claude Code changes settings or plans for you: ask it in plain words, and it runs them.

Use `--data-dir` (or `SC_AGENT_DATA`) to choose where an instance keeps its data. The default is `~/.sc-activity-agent`.

## Safety

- The console listens on 127.0.0.1 only.
- Client secrets and passwords are encrypted in the instance's database. The key stays in the data folder.
- The agent never retries a failed work order create, because ServiceChannel leaves a VOID shell behind.
- Before each create the agent checks that the location's dashboard can resolve the issue, and redraws if not.
- Pause blocks every write.
- By default the agent adds one of its refrigerant assets to an HVAC or Refrigeration work order that has none, just before the final check-out, including work orders it picked up. To turn this off, set "Refrigerant asset on HVAC and Refrigeration WOs %" on the Behavior page to 0.
- Daily limits (Settings > Work, default 40 work orders and 3000 API calls a day, 0 = off) pause the agent and send an alert when reached.
- The API cannot set VOID. Cleanup cancels a work order as Completed / Canceled.
- **Demo cleanup (Production only).** Settings > Cleanup tab > Demo cleanup. For a demo, training or test environment that has filled up with old records, at all of your Subscriber's locations (Subscriber ID from Connections). It is a general tool: run it again whenever the environment fills up. It is Production-only on purpose, so a destructive job is never started on the SB2 test instance by accident. Preview first: it only reads, can take about 45 minutes on a large backlog, and gives a CSV of every record. Then tick the box and start. "Every night until done" works inside your time window until the previewed list is finished; "Run now" stops after a record limit so you can resume. A preview must be started within 24 hours. **There is no undo.** Cancelling dates the work order's completion today and sets NTE to 0. For a first run, use Run now with a small limit and check ServiceChannel and your dashboards before the rest. Keep the Mac on power with the lid open. To protect a record, put the `do not touch` label on its work order in ServiceChannel before the preview.
- **Seed assets.** `agent assets plan --location HQ-NYC` lists the assets the agent would create (HVAC, Electrical and Plumbing, only where your provider is Rank 1; `--trade` overrides). `agent assets seed --location HQ-NYC --yes` creates them at 5 a minute; `audit` compares counts with the target; `enrich --yes` fills empty fields on assets the agent created. Rerunning creates only what is missing. On Production, first add the location with `agent set assets.approved_locations '["HQ-NYC"]'`.
- **Clean up old work orders.** Settings > Cleanup tab (the daily sweep runs on your Activity days; or `agent cleanup --days 14`, add `--run` to cancel): lists open work orders at your enabled locations that the agent did not create and that have had no activity for N days. Cancel runs only after you preview and confirm, and skips any work order with the label `do not touch` (change the name on the page; labels are set in ServiceChannel, not by the agent). The list is picked for you. **Clean up now** (or `agent cleanup --run --auto`) skips the review, and the weekday setting (own Save button and confirm box; first run a day later) does it daily on its own, 100 work orders at most per day. "Finish ours" (not offered on Production) gives work orders held by your own providers a short plan and cancels the rest.

## More

- How it works and why: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- What is planned: [docs/BACKLOG.md](docs/BACKLOG.md)
- API findings: [docs/api-notes.md](docs/api-notes.md)
- Changes: [CHANGELOG.md](CHANGELOG.md)

Develop with `pip install -e ".[dev]"` and `pytest`.
