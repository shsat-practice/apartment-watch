#!/usr/bin/env python3
"""
site-watch: tells you when web pages get new listings (or change at all).

For every site in sites.yml it:
  1. downloads the page,
  2. keeps only the part you care about (optional CSS selector),
  3. compares it with what it has seen before (saved in snapshots/),
  4. writes changes.md (a readable alert) if there's something new,
  5. updates docs/status.json for the dashboard.

Modes (set per site, or a default under settings):
  listings  — alert only on NEW text and NEW links that have never appeared on
              the page before. Removals and re-ordering are ignored. Best for
              listing / vacancy / re-rental pages.
  text      — alert on any change to the words on the page, with a diff.
  html      — alert on any change to the page's HTML code, with a diff.

Run it locally with:  python monitor.py
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import difflib
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urljoin, urldefrag

import requests
import yaml
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
SNAP_DIR = ROOT / "snapshots"
STATUS_FILE = ROOT / "docs" / "status.json"
REPORT_FILE = ROOT / "changes.md"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 site-watch/1.1"
)
MAX_REPORT_CHARS = 60000   # GitHub issues max out around 65k characters
MAX_SEEN_LINES = 20000     # memory of past lines per site
THIN_PAGE_LINES = 8        # fewer lines than this = probably a JavaScript page
LINK_PREFIX = "🔗 "


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "site"


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def fetch(url: str, timeout: int) -> bytes:
    resp = requests.get(
        url,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
        timeout=timeout,
    )
    resp.raise_for_status()
    # Raw bytes: BeautifulSoup reads the page's own charset, which is more
    # reliable than requests' guess when the server doesn't say.
    return resp.content


def clean_lines(raw: str) -> list[str]:
    lines = (re.sub(r"\s+", " ", line).strip() for line in raw.splitlines())
    return [line for line in lines if line]


def extract(html: bytes, site: dict, mode: str) -> str:
    """Turn a page into stable, comparable text."""
    soup = BeautifulSoup(html, "html.parser")

    # Scripts and styles change constantly (tracking IDs, build hashes), so drop them.
    if site.get("strip_scripts", True):
        for tag in soup(["script", "style", "noscript", "template", "svg"]):
            tag.decompose()

    selector = site.get("selector")
    if selector:
        nodes = soup.select(selector)
        if not nodes:
            raise ValueError(f"selector {selector!r} matched nothing on the page")
    else:
        nodes = [soup.body or soup]

    if mode == "html":
        lines = clean_lines("\n".join(n.prettify() for n in nodes))
    elif mode in ("text", "listings"):
        lines = clean_lines("\n".join(n.get_text("\n") for n in nodes))
        if mode == "listings":
            # Also track links, so a new flyer PDF or "Apply" link counts as new.
            seen_links = set()
            for node in nodes:
                for a in node.select("a[href]"):
                    href = a["href"].strip()
                    if href.startswith(("#", "javascript:", "mailto:", "tel:")):
                        continue
                    url = urldefrag(urljoin(site["url"], href))[0]
                    text = re.sub(r"\s+", " ", a.get_text(" ")).strip() or "(link)"
                    item = f"{LINK_PREFIX}{text[:120]} → {url}"
                    if item not in seen_links:
                        seen_links.add(item)
                        lines.append(item)
    else:
        raise ValueError(f"mode must be 'listings', 'text' or 'html', not {mode!r}")

    content = "\n".join(lines)
    for pattern in site.get("ignore") or []:
        content = re.sub(pattern, "", content, flags=re.MULTILINE)
    return "\n".join(clean_lines(content)) + "\n"


def load_status() -> dict:
    if STATUS_FILE.exists():
        try:
            return json.loads(STATUS_FILE.read_text())
        except json.JSONDecodeError:
            pass
    return {"sites": {}}


def make_diff(old: str, new: str, max_lines: int) -> str:
    diff = list(
        difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=1)
    )[2:]  # drop the ---/+++ header lines
    if len(diff) > max_lines:
        diff = diff[:max_lines] + [f"... ({len(diff) - max_lines} more lines not shown)"]
    return "\n".join(diff)


def format_new_items(items: list[str], max_lines: int) -> str:
    out = []
    for line in items[:max_lines]:
        if line.startswith(LINK_PREFIX) and " → " in line:
            text, url = line[len(LINK_PREFIX):].rsplit(" → ", 1)
            text = text.replace("[", "(").replace("]", ")")
            out.append(f"- 🔗 [{text}]({url})")
        else:
            out.append(f"- {line}")
    if len(items) > max_lines:
        out.append(f"- …and {len(items) - max_lines} more")
    return "\n".join(out)


def set_output(key: str, value: str) -> None:
    """Pass values to later steps of the GitHub Actions workflow."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as fh:
            fh.write(f"{key}={value}\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "sites.yml"))
    args = ap.parse_args()

    config = yaml.safe_load(Path(args.config).read_text()) or {}
    sites = config.get("sites") or []
    settings = config.get("settings") or {}
    timeout = int(settings.get("timeout_seconds", 30))
    max_lines = int(settings.get("max_alert_lines", 40))
    default_mode = settings.get("default_mode", "listings")

    names = [s["name"] for s in sites]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        sys.exit(f"Each site needs a different name. Repeated: {', '.join(sorted(dupes))}")

    SNAP_DIR.mkdir(exist_ok=True)
    STATUS_FILE.parent.mkdir(exist_ok=True)
    status = load_status()
    stamp = now_iso()
    alerts, active = [], set()

    # Download all pages at once (much faster with many sites).
    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        futures = {i: pool.submit(fetch, s["url"], timeout) for i, s in enumerate(sites)}

    for i, site in enumerate(sites):
        name, url = site["name"], site["url"]
        mode = site.get("mode", default_mode)
        key = slug(name)
        active.add(key)
        entry = status["sites"].get(key, {})
        entry.update(name=name, url=url, mode=mode)
        snap = SNAP_DIR / f"{key}.txt"
        seen_file = SNAP_DIR / f"{key}.seen.txt"

        try:
            content = extract(futures[i].result(), site, mode)
        except Exception as exc:  # network error, 403, 404, bad selector...
            entry["status"] = "error"
            entry["error"] = str(exc)[:300]
            status["sites"][key] = entry
            print(f"[error]     {name}: {exc}")
            continue

        entry.pop("error", None)
        lines = content.splitlines()
        if len(lines) < THIN_PAGE_LINES:
            entry["note"] = "Very little text found. This page may load its listings with JavaScript, which site-watch can't see."
        else:
            entry.pop("note", None)

        first_time = not snap.exists()
        if first_time:
            entry["status"] = "watching"
            entry["first_seen"] = stamp
            entry.setdefault("change_count", 0)
            print(f"[new]       {name}: saved first copy ({len(lines)} lines)")

        elif mode == "listings":
            if seen_file.exists():
                seen = set(seen_file.read_text().splitlines())
            else:  # switched from another mode: treat the old copy as already seen
                seen = set(snap.read_text().splitlines())
            new_items = list(dict.fromkeys(l for l in lines if l not in seen))
            if new_items:
                entry["status"] = "new"
                entry["last_changed"] = stamp
                entry["change_count"] = entry.get("change_count", 0) + 1
                entry["latest"] = [l for l in new_items if not l.startswith(LINK_PREFIX)][:5]
                alerts.append((name, url, f"**{len(new_items)} new line(s) on this page:**\n\n"
                               + format_new_items(new_items, max_lines)))
                print(f"[NEW]       {name}: {len(new_items)} new lines")
            else:
                entry["status"] = "watching"
                print(f"[no new]    {name}")

        else:  # text / html: any change counts
            old = snap.read_text()
            if old != content:
                entry["status"] = "new"
                entry["last_changed"] = stamp
                entry["change_count"] = entry.get("change_count", 0) + 1
                alerts.append((name, url, "Lines starting with `-` were removed, `+` were added.\n\n"
                               f"```diff\n{make_diff(old, content, max_lines)}\n```"))
                print(f"[CHANGED]   {name}")
            else:
                entry["status"] = "watching"
                print(f"[unchanged] {name}")

        snap.write_text(content)
        if mode == "listings":
            seen = set(seen_file.read_text().splitlines()) if seen_file.exists() else set()
            seen.update(lines)
            if len(seen) > MAX_SEEN_LINES:
                seen = set(lines)
            seen_file.write_text("\n".join(sorted(seen)) + "\n")
        elif seen_file.exists():
            seen_file.unlink()
        entry["fingerprint"] = hashlib.sha256(content.encode()).hexdigest()[:12]
        status["sites"][key] = entry

    # Forget sites you removed from sites.yml.
    status["sites"] = {k: v for k, v in status["sites"].items() if k in active}
    for old in SNAP_DIR.glob("*.txt"):
        if old.name.split(".")[0] not in active:
            old.unlink()

    STATUS_FILE.write_text(json.dumps(status, indent=2, sort_keys=True, ensure_ascii=False) + "\n")

    if alerts:
        parts = [f"Checked at {stamp} (UTC).\n"]
        for name, url, body in alerts:
            parts.append(f"## {name}\n{url}\n\n{body}\n")
        report = "\n".join(parts)
        if len(report) > MAX_REPORT_CHARS:
            report = report[:MAX_REPORT_CHARS] + "\n\n…(cut short — see the snapshots/ folder for full copies)\n"
        REPORT_FILE.write_text(report)
    elif REPORT_FILE.exists():
        REPORT_FILE.unlink()

    alert_names = ", ".join(a[0] for a in alerts)
    if len(alert_names) > 150:
        alert_names = alert_names[:147] + "..."
    set_output("changed", "true" if alerts else "false")
    set_output("count", str(len(alerts)))
    set_output("names", alert_names)
    errors = sum(1 for k in active if status["sites"].get(k, {}).get("status") == "error")
    print(f"\nDone: {len(sites)} checked, {len(alerts)} with something new, {errors} errors.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
