#!/usr/bin/env python3
"""The weekly NerdVerse newsletter.

  python3 newsletter.py draft   Fridays, after the daily build: collects the week's videos (with
                                their episode-page teasers), the Ideas of the Month and the race
                                for this month, and the nerd releases coming up (found with
                                Claude + web search), renders the email and stores it in
                                newsletters/{YYYY-MM-DD} as a draft. Nothing is sent.
  python3 newsletter.py send    Every 15 minutes (newsletter-send.yml): sends whatever the admin
                                approved or asked a test of on /admin/newsletter/.
  python3 newsletter.py preview Renders this week's issue to newsletter_preview.html, no writes.

Flags: --force drafts on any day and replaces an unsent draft; --no-events skips the search.

Firestore: Application Default Credentials (workload identity in GitHub Actions); locally,
the `gcloud auth print-access-token` of the signed-in account when there are none.
Email: sent from nerdsciencepartnerships@gmail.com through Gmail's SMTP server; the only secret
needed is SMTP_PASS, a Google app password for that account. SMTP_HOST, SMTP_PORT, SMTP_USER and
NEWSLETTER_FROM override the defaults (to move to Resend, Brevo, Amazon SES...).
NEWSLETTER_ADDRESS is the postal address the footer must carry (CAN-SPAM); without it the
send step refuses to mail subscribers.
"""
import html
import json
import os
import re
import secrets
import smtplib
import ssl
import subprocess
import sys
import time
import urllib.request

try:  # python.org builds on macOS ship without a CA bundle
    import certifi
    ssl._create_default_https_context = lambda: ssl.create_default_context(cafile=certifi.where())
except ImportError:
    pass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

import build
import render_episodes

HERE = Path(__file__).resolve().parent
SENDER = "nerdsciencepartnerships@gmail.com"
PROJECT = "nerdscience-ideas"
SITE = build.SITE
CH = {c["key"]: c for c in build.CHANNELS}
COLORS = {"science": "#1e9b4a", "history": "#d62631", "nature": "#1d66d6"}
INK, PAPER, YELLOW, RED = "#141414", "#fffdf5", "#ffd60a", "#d62631"
DISPLAY = "Bangers,Impact,'Arial Narrow Bold',sans-serif"
TEXT = "Barlow,'Helvetica Neue',Helvetica,Arial,sans-serif"
# The admin's note and each reader's unsubscribe link are filled in at send time (and in the
# admin preview), so one stored draft serves everyone.
NOTE_START, NOTE_END, NOTE_TEXT, UNSUB = "<!--NOTE_START-->", "<!--NOTE_END-->", "%%NOTE_TEXT%%", "%%UNSUB%%"
ADDRESS = "%%ADDRESS%%"  # the postal address, also filled at send time
e = html.escape


# ── Firestore ────────────────────────────────────────────────────────────────

def db():
    from google.cloud import firestore
    try:
        return firestore.Client(project=PROJECT)
    except Exception:  # no ADC on this machine: borrow the gcloud sign-in
        from google.oauth2.credentials import Credentials
        token = subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True).strip()
        return firestore.Client(project=PROJECT, credentials=Credentials(token))


# ── Content ──────────────────────────────────────────────────────────────────

def thumb(video_id):
    """maxresdefault when the upload has one (i.ytimg answers 404 when it doesn't)."""
    url = f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD", headers=build.UA), timeout=15):
            return url
    except Exception:
        return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"


def week_videos(now):
    """Every episode published in the last 7 days, newest first, with its page's teaser."""
    since = (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = []
    for key, eps in render_episodes.load().items():
        for d in eps:
            if d["published"] >= since:
                out.append({"channel": key, "title": d["video_title"], "headline": d["headline"],
                            "teaser": d.get("meta_description") or d.get("dek") or "",
                            "watch": f"https://www.youtube.com/watch?v={d['video_id']}",
                            "page": d["url"], "thumb": thumb(d["video_id"]), "published": d["published"]})
    return sorted(out, key=lambda v: v["published"], reverse=True)


def ideas(client, now):
    month = now.strftime("%Y-%m")
    last = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    st = client.collection("standings").document("current").get()
    s = st.to_dict() if st.exists else {}
    leaders = s.get("leaders", []) if s.get("month") == month else []
    w = client.collection("winners").document(last).get()
    win = w.to_dict() if w.exists else None
    winners = []
    if win:
        for i, t in enumerate(win.get("top3") or [win]):
            vid = win.get(["videoId", "videoId2", "videoId3"][i])
            winners.append({**t, "video": f"https://www.youtube.com/watch?v={vid}" if vid else None})
    return {"month": month, "last": last, "leaders": leaders, "winners": winners}


EVENTS_SYSTEM = """\
You put together the "coming up" list for the NerdVerse newsletter, read by fans of three \
YouTube channels: NerdScience (superheroes, comics, movies, anime, video games, horror), \
NerdHistory (real wars, armies and battles) and NerdNature (animals, predators, prehistoric life). \
Find the releases these fans will care about: big superhero, sci-fi, fantasy and horror movies \
and series, major video games and expansions, anime, comic events, and notable history or \
nature documentaries. Use web_search to confirm every title and date on an official or reputable \
source (studio, platform, publisher, trade press). Leave out anything you can't confirm. No \
rumours, no leaks, no spoilers."""

EVENTS_ASK = """\
Today is {today}. List 4 to 6 releases coming out between {start} and {end}, plus anything big \
that came out in the last 3 days. Prefer the ones with the widest appeal to this audience.

Reply with only this JSON:
{{"events": [{{"title": "...", "date": "YYYY-MM-DD", "kind": "Movie|Series|Game|Anime|Comics|Documentary|Event",
  "where": "where to watch or play it, a few words (In theaters / Netflix / PS5, Xbox, PC)",
  "blurb": "one sentence, at most 25 words, why a NerdVerse fan should care; no spoilers",
  "url": "the official or reputable page you confirmed it on"}}]}}"""


# Search only, no page fetches: release dates are in the results, and fetching pages cost
# ~500K input tokens a week in the first run.
EVENT_TOOLS = [{"type": "web_search_20260209", "name": "web_search", "max_uses": 8}]


def events(now):
    import episodes  # Claude helpers (streaming, pause_turn resumes, JSON extraction)
    text, _ = episodes._turn(EVENTS_SYSTEM, EVENTS_ASK.format(
        today=now.strftime("%A, %B %-d, %Y"), start=now.strftime("%B %-d"),
        end=(now + timedelta(days=14)).strftime("%B %-d, %Y")),
        tools=EVENT_TOOLS, max_tokens=16000, label="events")
    rows = episodes._json(text).get("events", [])
    good = []
    for r in rows:
        if r.get("title") and re.fullmatch(r"\d{4}-\d{2}-\d{2}", r.get("date", "")) and str(r.get("url", "")).startswith("http"):
            good.append(r)
    return sorted(good, key=lambda r: r["date"])[:6]


# ── Email ────────────────────────────────────────────────────────────────────

def btn(href, label, bg=YELLOW, fg=INK):
    return (f'<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="display:inline-table;margin:0 10px 10px 0">'
            f'<tr><td style="background:{bg};border:3px solid {INK};mso-padding-alt:12px 20px">'
            f'<a href="{e(href)}" style="display:inline-block;padding:12px 20px 10px;font:400 20px/1 {DISPLAY};'
            f'letter-spacing:1px;color:{fg};text-decoration:none">{e(label)}</a></td></tr></table>')


def chip(key):
    return (f'<span style="display:inline-block;background:{COLORS[key]};color:{PAPER};font:400 15px/1 {DISPLAY};'
            f'letter-spacing:1px;padding:5px 8px 3px">{e(CH[key]["name"].upper())}</span>')


def section_head(text, color=INK, shadow=YELLOW):
    return (f'<h2 style="margin:0 0 18px;font:400 38px/1 {DISPLAY};letter-spacing:1px;color:{color};'
            f'text-shadow:3px 3px 0 {shadow}">{e(text)}</h2>')


def panel(inner, bg=PAPER, pad=24):
    """A comic panel: ink border with a solid offset shadow (two cells, so it holds in Outlook)."""
    return (f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin:0 0 24px">'
            f'<tr><td style="background:{bg};border:3px solid {INK};padding:{pad}px">{inner}</td>'
            f'<td width="6" style="background:{INK};width:6px;font-size:0;line-height:0;vertical-align:top">'
            f'<div style="height:6px;background:transparent"></div></td></tr>'
            f'<tr><td colspan="2" style="padding-left:6px"><div style="height:6px;background:{INK};font-size:0;line-height:0">&nbsp;</div></td></tr></table>')


def video_block(v):
    return panel(
        f'<a href="{e(v["watch"])}" style="display:block;border:3px solid {INK};margin-bottom:16px">'
        f'<img src="{e(v["thumb"])}" width="528" alt="{e(v["title"])}" style="display:block;width:100%;height:auto;border:0"></a>'
        f'{chip(v["channel"])}'
        f'<h3 style="margin:12px 0 8px;font:400 30px/1.02 {DISPLAY};letter-spacing:.5px;color:{INK}">{e(v["title"])}</h3>'
        f'<p style="margin:0 0 18px;font:500 17px/1.5 {TEXT};color:{INK}">{e(v["teaser"])}</p>'
        f'{btn(v["watch"], "Watch it")}{btn(v["page"], "Read the breakdown", bg=PAPER)}', pad=20)


def video_row(v):
    """The compact listing for the rest of the week: small thumbnail, title, teaser."""
    return (f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin:0 0 18px"><tr>'
            f'<td class="stack" width="176" valign="top" style="padding:0 16px 0 0"><a href="{e(v["watch"])}" style="display:block;border:3px solid {INK}">'
            f'<img src="{e(v["thumb"])}" width="170" alt="{e(v["title"])}" style="display:block;width:170px;height:auto;border:0"></a></td>'
            f'<td valign="top" style="font:500 15px/1.45 {TEXT};color:{INK}">{chip(v["channel"])}<br>'
            f'<a href="{e(v["watch"])}" style="display:block;margin:8px 0 6px;font:400 21px/1.05 {DISPLAY};letter-spacing:.5px;color:{INK};text-decoration:none">{e(v["title"])}</a>'
            f'{e(v["teaser"])} <a href="{e(v["page"])}" style="font-weight:800;color:{INK}">Breakdown</a></td></tr></table>')


def featured(videos):
    """The newest video of each channel gets the big card; everything else is a row."""
    big, seen = [], set()
    for v in videos:
        if v["channel"] not in seen:
            seen.add(v["channel"])
            big.append(v)
    return big, [v for v in videos if v not in big]


def ideas_block(d):
    name = lambda m, fmt="%B": datetime.strptime(m + "-15", "%Y-%m-%d").strftime(fmt)
    parts = []
    if d["winners"]:
        rows = []
        for i, t in enumerate(d["winners"]):
            place = ["WINNER", "2ND", "3RD"][i]
            watch = (f'<br><a href="{e(t["video"])}" style="font:800 15px/1.4 {TEXT};color:{INK}">Watch the video &rarr;</a>'
                     if t.get("video") else "")
            rows.append(
                f'<tr><td width="74" valign="top" style="padding:0 12px 14px 0">'
                f'<span style="display:block;background:{YELLOW if i == 0 else PAPER};border:3px solid {INK};text-align:center;'
                f'font:400 17px/1 {DISPLAY};letter-spacing:1px;padding:7px 0 5px;color:{INK}">{place}</span></td>'
                f'<td valign="top" style="padding:0 0 14px;font:500 16px/1.4 {TEXT};color:{INK}">'
                f'<strong style="font:400 22px/1.05 {DISPLAY};letter-spacing:.5px">{e(t["title"])}</strong><br>'
                f'{e(CH.get(t.get("channel"), {}).get("name", ""))}'
                f'{" · +" + str(t["gained"]) + " votes" if t.get("gained") is not None else ""}'
                f'{" · by " + e(t["authorName"]) if t.get("authorName") else ""}{watch}</td></tr>')
        parts.append(section_head(f'{name(d["last"])}\'s Ideas of the Month', color=PAPER, shadow=INK)
                     + f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">{"".join(rows)}</table>')
    race = f'<p style="margin:{"10px" if parts else "0"} 0 10px;font:400 26px/1 {DISPLAY};letter-spacing:1px;color:{YELLOW};text-shadow:2px 2px 0 {INK}">Leading {name(d["month"])} so far</p>'
    if d["leaders"]:
        race += "".join(
            f'<p style="margin:0 0 10px;background:rgba(0,0,0,.18);background-color:#17803d;padding:10px 12px;font:500 16px/1.4 {TEXT};color:{PAPER}">'
            f'<strong style="font:400 21px/1.05 {DISPLAY};letter-spacing:.5px;color:{YELLOW if i == 0 else PAPER}">{i + 1}. {e(l["title"])}</strong><br>'
            f'{e(CH.get(l.get("channel"), {}).get("name", ""))} · +{l.get("gained", 0)} votes this month · by {e(l.get("authorName", ""))}</p>'
            for i, l in enumerate(d["leaders"]))
    else:
        race += f'<p style="margin:0 0 10px;font:500 16px/1.5 {TEXT};color:{PAPER}">No votes yet this month. One vote could put your favorite on top.</p>'
    inner = ("".join(parts) + race
             + f'<p style="margin:14px 0 18px;font:500 16px/1.5 {TEXT};color:{PAPER}">The idea that gains the most votes by the end of the month becomes a video. Got a better fight?</p>'
             + btn(f"{SITE}ideas/", "Submit and vote"))
    return panel(inner, bg=COLORS["science"])


def events_block(rows):
    if not rows:
        return ""
    items = []
    for r in rows:
        dt = datetime.strptime(r["date"], "%Y-%m-%d")
        items.append(
            f'<tr><td width="76" valign="top" style="padding:0 14px 18px 0">'
            f'<table role="presentation" width="76" cellspacing="0" cellpadding="0" border="0"><tr>'
            f'<td style="background:{YELLOW};border:3px solid {INK};text-align:center;padding:6px 0 4px">'
            f'<span style="display:block;font:800 12px/1 {TEXT};letter-spacing:1px;color:{INK}">{dt.strftime("%b").upper()}</span>'
            f'<span style="display:block;font:400 32px/1 {DISPLAY};color:{INK}">{dt.day}</span></td></tr></table></td>'
            f'<td valign="top" style="padding:0 0 18px;font:500 16px/1.45 {TEXT};color:{INK}">'
            f'<span style="font:800 12px/1 {TEXT};letter-spacing:1px;color:{RED}">{e(r.get("kind", "").upper())}'
            f'{" · " + e(r["where"].upper()) if r.get("where") else ""}</span><br>'
            f'<a href="{e(r["url"])}" style="font:400 23px/1.1 {DISPLAY};letter-spacing:.5px;color:{INK};text-decoration:none">{e(r["title"])}</a><br>'
            f'{e(r.get("blurb", ""))} <a href="{e(r["url"])}" style="font-weight:800;color:{INK}">Details</a></td></tr>')
    return panel(section_head("Coming up in nerd land")
                 + f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">{"".join(items)}</table>')


def render(now, videos, idea_data, event_rows):
    issue = now.strftime("%B %-d, %Y")
    lead = videos[0]["title"] if videos else None
    subject = f"This week in the NerdVerse: {lead}" if lead else f"This week in the NerdVerse · {issue}"
    count = len(videos)
    preheader = (f"{count} new {'video' if count == 1 else 'videos'}, the race for Idea of the Month, and what's coming up."
                 if count else "The race for Idea of the Month and what's coming up.")
    note = (f'{NOTE_START}<tr><td style="padding:0 24px">'
            + panel(f'<p style="margin:0;font:600 18px/1.55 {TEXT};color:{INK}">{NOTE_TEXT}</p>', bg=YELLOW, pad=20)
            + f'</td></tr>{NOTE_END}')
    big, rest = featured(videos)
    more = (panel(section_head("More this week", shadow=YELLOW) + "".join(video_row(v) for v in rest), pad=20)
            if rest else "")
    vids = ("".join(video_block(v) for v in big) + more if videos else
            panel(f'<p style="margin:0;font:500 17px/1.5 {TEXT};color:{INK}">No new episodes this week. '
                  f'Catch up on <a href="{SITE}nerdscience/" style="color:{INK};font-weight:800">every breakdown</a>.</p>'))
    chans = " &nbsp;·&nbsp; ".join(f'<a href="https://www.youtube.com/@{c["handle"]}" style="color:{YELLOW};text-decoration:none">{c["name"]}</a>'
                                   for c in build.CHANNELS)
    body = f'''<!doctype html>
<html lang="en" xmlns="http://www.w3.org/1999/xhtml">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light only">
<meta name="supported-color-schemes" content="light">
<title>{e(subject)}</title>
<link href="https://fonts.googleapis.com/css2?family=Bangers&family=Barlow:wght@500;600;800&display=swap" rel="stylesheet">
<style>
  body{{margin:0;padding:0;background:{INK}}}
  a{{color:{INK}}}
  @media (max-width:620px){{ .px{{padding-left:14px!important;padding-right:14px!important}} .hero-h{{font-size:46px!important}}
    .stack{{display:block!important;width:100%!important;padding:0 0 12px!important}} }}
</style>
</head>
<body style="margin:0;padding:0;background:{INK}">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:{INK}">{e(preheader)}&#8203;&zwnj;&nbsp;&#8203;&zwnj;&nbsp;&#8203;&zwnj;&nbsp;&#8203;&zwnj;&nbsp;</div>
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:{INK}">
<tr><td align="center" style="padding:0">
<table role="presentation" width="600" cellspacing="0" cellpadding="0" border="0" style="width:100%;max-width:600px">

<tr><td class="px" style="padding:22px 24px 18px">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0"><tr>
  <td><a href="{SITE}" style="font:400 34px/1 {DISPLAY};letter-spacing:1.5px;color:{YELLOW};text-decoration:none">NERDVERSE</a></td>
  <td align="right" style="font:800 13px/1.3 {TEXT};letter-spacing:1px;color:{PAPER}">WEEKLY<br>{e(issue.upper())}</td>
  </tr></table>
</td></tr>

<tr><td class="px" style="background:{RED};border-top:4px solid {INK};border-bottom:4px solid {INK};padding:36px 24px 34px">
  <h1 class="hero-h" style="margin:0 0 14px;font:400 58px/.92 {DISPLAY};letter-spacing:1px;color:{YELLOW};text-shadow:4px 4px 0 {INK}">THIS WEEK IN THE NERDVERSE</h1>
  <p style="margin:0;font:700 18px/1.45 {TEXT};color:{PAPER}">{e(preheader)}</p>
</td></tr>

<tr><td style="background:{PAPER};padding:30px 0 6px">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
{note}
<tr><td class="px" style="padding:0 24px">
  {section_head("Videos of the week")}
  {vids}
</td></tr>
<tr><td class="px" style="padding:6px 24px 0">
  {ideas_block(idea_data)}
</td></tr>
<tr><td class="px" style="padding:6px 24px 0">
  {events_block(event_rows)}
</td></tr>
</table>
</td></tr>

<tr><td class="px" style="padding:30px 24px 36px;border-top:4px solid {INK}">
  <p style="margin:0 0 12px;font:400 40px/1 {DISPLAY};letter-spacing:1.5px;color:{YELLOW}">NERDVERSE</p>
  <p style="margin:0 0 16px;font:800 15px/1.6 {TEXT};color:{PAPER}">{chans} &nbsp;·&nbsp;
    <a href="{build.STORE}" style="color:{YELLOW};text-decoration:none">Store</a></p>
  <p style="margin:0 0 10px;font:500 13px/1.6 {TEXT};color:#bdbab0">You're getting this because you suggested a fight on the
    <a href="{SITE}ideas/" style="color:#bdbab0">NerdVerse ideas board</a>.
    <a href="{UNSUB}" style="color:{PAPER};font-weight:800">Unsubscribe</a> &nbsp;·&nbsp;
    <a href="{SITE}privacy/#email" style="color:#bdbab0">Privacy</a></p>
  <p style="margin:0;font:500 13px/1.6 {TEXT};color:#bdbab0">NerdScience{ADDRESS}<br>
    NerdVerse is independent and not affiliated with Marvel, DC, Disney or any other rights holder.</p>
</td></tr>

</table>
</td></tr>
</table>
</body>
</html>'''
    return subject, preheader, body


def plain_text(subject, videos, idea_data, event_rows):
    lines = [subject, ""]
    if videos:
        lines += ["VIDEOS OF THE WEEK", ""]
        for v in videos:
            lines += [f"{v['title']} ({CH[v['channel']]['name']})", v["teaser"], f"Watch: {v['watch']}", f"Breakdown: {v['page']}", ""]
    if idea_data["leaders"]:
        lines += ["IDEA OF THE MONTH: WHO'S WINNING", ""]
        lines += [f"{i + 1}. {l['title']} (+{l.get('gained', 0)} votes)" for i, l in enumerate(idea_data["leaders"])]
        lines += [f"Vote: {SITE}ideas/", ""]
    if event_rows:
        lines += ["COMING UP", ""]
        lines += [f"{r['date']}  {r['title']} ({r.get('kind', '')}) {r['url']}" for r in event_rows]
        lines += [""]
    lines += ["Unsubscribe: " + UNSUB]
    return "\n".join(lines)


def fill(body, note, unsub):
    """The stored draft, with the admin's note (or without its box) and a reader's unsubscribe link."""
    if note.strip():
        body = body.replace(NOTE_TEXT, e(note.strip()).replace("\n", "<br>"))
    else:
        body = re.sub(re.escape(NOTE_START) + ".*?" + re.escape(NOTE_END), "", body, flags=re.S)
    address = os.environ.get("NEWSLETTER_ADDRESS", "").strip()
    return body.replace(UNSUB, unsub).replace(ADDRESS, " · " + e(address) if address else "")


# ── Commands ─────────────────────────────────────────────────────────────────

def compose(client, now, with_events=True):
    videos = week_videos(now)
    idea_data = ideas(client, now)
    event_rows = []
    if with_events:
        try:
            event_rows = events(now)
        except Exception as ex:  # a failed search leaves the section out; the issue still goes to review
            print("events: skipped:", ex)
    subject, preheader, body = render(now, videos, idea_data, event_rows)
    return {"subject": subject, "preheader": preheader, "html": body,
            "text": plain_text(subject, videos, idea_data, event_rows),
            "videos": len(videos), "events": event_rows, "leaders": len(idea_data["leaders"])}


def draft(force=False, with_events=True):
    now = datetime.now(timezone.utc)
    if not force and (now.weekday() != 4 or now.hour < 12):
        print("newsletter: drafts are made on Friday's daily build; nothing to do")
        return
    client = db()
    ref = client.collection("newsletters").document(now.strftime("%Y-%m-%d"))
    snap = ref.get()
    if snap.exists and snap.get("status") in ("approved", "sending", "sent"):
        print(f"newsletter: {ref.id} is already {snap.get('status')}; left as is")
        return
    if snap.exists and not force:
        print(f"newsletter: {ref.id} already drafted")
        return
    from google.cloud import firestore
    issue = compose(client, now, with_events)
    ref.set({**issue, "status": "draft", "note": "", "createdAt": firestore.SERVER_TIMESTAMP})
    print(f"newsletter: drafted {ref.id}: {issue['subject']!r} ({issue['videos']} videos, "
          f"{len(issue['events'])} events). Review it at {SITE}admin/newsletter/")


def preview(with_events=True):
    issue = compose(db(), datetime.now(timezone.utc), with_events)
    out = HERE / "newsletter_preview.html"
    out.write_text(fill(issue["html"], "Editor's note preview: a line or two from you goes here.", "#"))
    print(f"wrote {out} | {issue['subject']}")


def smtp():
    host = os.environ.get("SMTP_HOST") or "smtp.gmail.com"
    if not os.environ.get("SMTP_PASS"):
        raise RuntimeError(f"Email isn't set up yet: add the SMTP_PASS repository secret "
                           f"(a Google app password for {SENDER}).")
    port = int(os.environ.get("SMTP_PORT") or 587)
    ctx = ssl.create_default_context()
    s = smtplib.SMTP_SSL(host, port, context=ctx, timeout=60) if port == 465 else smtplib.SMTP(host, port, timeout=60)
    if port != 465:
        s.starttls(context=ctx)
    s.login(os.environ.get("SMTP_USER") or SENDER, os.environ["SMTP_PASS"])
    return s


def message(issue, to, unsub_url):
    m = EmailMessage()
    sender = os.environ.get("NEWSLETTER_FROM") or formataddr(("NerdVerse", SENDER))
    m["From"], m["To"], m["Subject"] = sender, to, issue["subject"]
    m["Reply-To"] = SENDER
    m["Message-ID"] = make_msgid(domain=sender.rsplit("@", 1)[-1].strip("> "))
    m["List-Unsubscribe"] = f"<{unsub_url}>, <mailto:{SENDER}?subject=unsubscribe>"
    m.set_content(issue["text"].replace(UNSUB, unsub_url))
    m.add_alternative(fill(issue["html"], issue.get("note", ""), unsub_url), subtype="html")
    return m


def unsub_link(client, doc):
    """The reader's own unsubscribe link; its token is made on first send and checked by the rules."""
    token = doc.get("unsubToken")
    if not token:
        token = secrets.token_urlsafe(18)
        doc.reference.update({"unsubToken": token})
    return f"{SITE}unsubscribe/?u={doc.id}&t={token}"


def send():
    from google.cloud import firestore
    from google.cloud.firestore_v1.base_query import FieldFilter
    client = db()
    todo = list(client.collection("newsletters").where(filter=FieldFilter("status", "in", ["test", "approved"])).stream())
    if not todo:
        print("newsletter: nothing approved")
        return
    for snap in todo:
        ref, issue = snap.reference, snap.to_dict()
        try:
            conn = smtp()
        except Exception as ex:
            ref.update({"lastError": str(ex), "status": "draft" if issue["status"] == "test" else "approved"})
            print("newsletter:", ex)
            continue
        with conn:
            if issue["status"] == "test":
                for to in build.ADMINS:
                    conn.send_message(message(issue, to, f"{SITE}unsubscribe/?test=1"))
                ref.update({"status": "draft", "testSentAt": firestore.SERVER_TIMESTAMP, "lastError": firestore.DELETE_FIELD})
                print(f"newsletter: test of {ref.id} sent to {', '.join(build.ADMINS)}")
                continue
            if not os.environ.get("NEWSLETTER_ADDRESS", "").strip():
                ref.update({"lastError": "Add the NEWSLETTER_ADDRESS repository secret (a postal address or PO box; "
                                         "US law requires one in every marketing email) and approve again.",
                            "status": "draft"})
                continue

            @firestore.transactional
            def claim(tx):  # two overlapping runs must not both send
                cur = ref.get(transaction=tx)
                if cur.get("status") != "approved":
                    return False
                tx.update(ref, {"status": "sending", "sendStartedAt": firestore.SERVER_TIMESTAMP})
                return True
            if not claim(client.transaction()):
                continue
            done = set(issue.get("sentTo") or [])
            subs = client.collection("subscribers").where(filter=FieldFilter("subscribed", "==", True)).stream()
            sent = failed = 0
            for doc in subs:
                d = doc.to_dict()
                if not d.get("email") or doc.id in done:
                    continue
                try:
                    conn.send_message(message(issue, d["email"], unsub_link(client, doc)))
                    done.add(doc.id)
                    sent += 1
                except smtplib.SMTPRecipientsRefused:
                    failed += 1
                if sent and sent % 25 == 0:  # progress, so a crash resumes where it stopped
                    ref.update({"sentTo": sorted(done)})
                time.sleep(float(os.environ.get("SMTP_PAUSE", "0.3")))
            ref.update({"status": "sent", "sentAt": firestore.SERVER_TIMESTAMP, "sentTo": sorted(done),
                        "sentCount": len(done), "failedCount": failed, "lastError": firestore.DELETE_FIELD})
            print(f"newsletter: {ref.id} sent to {len(done)} subscribers ({failed} refused)")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    with_events = "--no-events" not in sys.argv
    if cmd == "draft":
        draft("--force" in sys.argv, with_events)
    elif cmd == "send":
        send()
    elif cmd == "preview":
        preview(with_events)
    else:
        sys.exit(__doc__)
