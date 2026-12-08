# Apartment watch (site-watch)

Get an alert when new affordable re-rental listings show up on the management-company and broker pages in `sites.yml`. Runs free on GitHub — no server, no computer left on.

Every hour, GitHub opens each page and compares it with everything it has seen there before. When something **new** appears — a new address, unit, rent, or flyer/application PDF — it opens a GitHub issue listing just the new items, with links. GitHub emails you about new issues, and the GitHub phone app can send push notifications too.

Listings that are removed, shuffled around, or re-posted later **don't** trigger alerts, so you only hear about things you haven't seen.

## Set it up (about 5 minutes)

1. **Create a repo.** On github.com click **+ → New repository**, name it `apartment-watch`, and click **Create repository**. (Public or private — see "Public or private?" below.)
2. **Upload the files.** On the new repo's page click **uploading an existing file**, drag in *everything* from this folder — including the hidden `.github` folder (on a Mac, press `Cmd+Shift+.` in Finder to show hidden files) — and click **Commit changes**.
   - Double-check: the repo should now have a `.github/workflows/check-sites.yml` file. If it doesn't, alerts won't run.
3. **Let it save its copies.** **Settings → Actions → General → Workflow permissions** → choose **Read and write permissions** → **Save**.
4. **Start it.** Go to **Actions → Check websites → Run workflow**. (If the Actions tab asks you to enable workflows, click the green button first.)
5. **Get notified.** Click **Watch** (top of the repo) → **All Activity**. For phone alerts, install the **GitHub** app and turn on notifications.

**The first run only saves a starting copy of every page** — it won't alert you about listings that are already up. Alerts start from the second check, about an hour later.

## Check that each site works

After the first run, look at the run's log (**Actions → the latest run → check → Check sites**), or turn on the status page (below). Each site shows one of:

- `[new] … saved first copy (120 lines)` — working.
- `[error]` — the site refused, timed out, or the address is wrong. A few errors on one run are normal (sites go down); if a site errors every time, remove it or check it by hand.
- **"Very little text found"** (status page) — that page probably loads its listings with JavaScript, which this tool can't see. Check it by hand, or look for a different page on that site that lists the units directly.

## The status page (optional)

**Settings → Pages → Source: Deploy from a branch → Branch `main`, folder `/docs` → Save.** A minute later it's at `https://YOUR-USERNAME.github.io/apartment-watch/` and shows every site, when it last had something new, what the newest items were, and any errors. Bookmark it on your phone.

## Adding, removing, or pausing sites

Edit `sites.yml` on github.com (click the ✏️ pencil). Each site is two lines:

```yaml
  - name: Some Management Co
    url: https://example.com/re-rentals
```

Names must all be different. To pause one, put `#` in front of its lines. Saving the file runs a check right away (new sites just get their first copy saved).

**Too many false alarms from one site?** Usually it's something like a date or "© 2026" changing. Add an `ignore` pattern for it, or a `selector` so only the listings section is watched:

```yaml
  - name: Some Management Co
    url: https://example.com/re-rentals
    selector: main          # only watch the main content
    ignore:
      - 'Posted .* ago'
```

## Changing how often it checks

Edit the `cron:` line in `.github/workflows/check-sites.yml` (times are UTC, which is 5 hours ahead of New York in winter):

| Schedule | cron |
|---|---|
| Every hour (default) | `17 * * * *` |
| Every 30 minutes | `*/30 * * * *` |
| Every 3 hours | `17 */3 * * *` |
| Once a day, 8am New York | `17 13 * * *` |

GitHub sometimes runs scheduled jobs late at busy times. That's normal.

## Public or private?

- **Public repo:** everything is free and unlimited. Anyone could see your list of sites (not your email or anything personal).
- **Private repo:** free accounts get 2,000 Action minutes a month. Hourly checks use roughly 700–1,500, so you should be fine; switch to every 2–3 hours if GitHub warns you. The status page needs a paid plan on private repos.
- Public repos only: GitHub pauses schedules after 60 days with no new commits. This tool commits whenever something new shows up, so that's unlikely; if it happens, GitHub emails you — click **Enable workflow** on the Actions tab.

## Good to know

- **Each alert lists the new lines from the page.** Click the site link in the alert to see the full listing and apply. Re-rentals often go first-come, first-served, so act quickly.
- **Your saved copies** are in `snapshots/` — click a file, then **History**, to see how a page looked on any past day.
- **Run it on your own computer:** `pip install -r requirements.txt` then `python monitor.py`. Alerts are written to `changes.md`.
- Other modes, if you ever want to watch a non-listings page: `mode: text` (alert on any wording change, with a before/after diff) or `mode: html` (any change to the page's code).
