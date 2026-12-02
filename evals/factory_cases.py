"""Requests for the factory evaluation, each with what it needs written before any run.

Two sources:
  DEV     made-up requests (labelled synthetic) used to build and test the harness itself. They are NOT the result.
  SURVEY  real requests collected in the survey, kept in data/evals/survey_requests.json (never committed: data/ is
          private). Same format; each is split into "dev" (70%: may be looked at while improving prompts) or "heldout"
          (30%: only ever run for the final numbers) by a fixed hash of its id, so the split can't be chosen by hand.

Dates are written relative to the run day ({day+16 20:00} -> 2026-12-18T20:00 and "Friday 18 December, 8 pm"), so no
request goes stale.
"""
import hashlib
import json
import os
import re
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SURVEY = os.path.join(ROOT, "data", "evals", "survey_requests.json")

DEV = [
    {"id": "D1-expenses", "who": "solo", "text": "Just for me: track my monthly expenses — amount in rupees, a category (food, travel, rent, "
     "other), the date and a note. Show the total per category. Remind me every Sunday at 7 pm to log anything I missed.",
     "expect": {"route": "app", "who_sees": "only_me", "field_types": ["money", "date"], "options": [["food", "travel", "rent", "other"]],
                "computed": [{"aggregate": "sum", "group_by": "field"}], "schedules": [{"every": "week", "day": "sunday"}]}},
    {"id": "D2-loans", "who": "group", "text": "Our book club lends equipment (projector, speaker, camera). Members request an item with the "
     "dates they need it from and to and why; the until date can't be before the from date. I approve or reject each request; it "
     "starts as pending. The member should be told when I decide, and each member sees only their own requests.",
     "expect": {"route": "app", "who_sees": "own", "field_types": ["date"], "options": [["projector", "speaker", "camera"]],
                "states": {"start": "pend", "only": ["owner", "editor"]}, "schedules": [{"on": "changed", "who": "record_owner"}],
                "compare_fields": True}},
    {"id": "D3-shifts", "who": "group", "text": "Volunteer sign-up for our book club's clean-up on {day+17 long}. Each person picks the morning "
     "or afternoon shift, at most 10 people per shift, one sign-up per person. Sign-ups close {day+16 20:00 long}. Remind the people "
     "who haven't signed up a day before it closes.",
     "expect": {"route": "app", "options": [["morning", "afternoon"]], "limits": [{"places": 10}, {"max_per_person": 1}],
                "closes_at": "{day+16 20:00}", "schedules": [{"before_close": True}]}},
    {"id": "D4-flat-bills", "who": "group", "text": "Four of us share a flat. Anyone adds a bill they paid (what, amount, date). Everyone sees "
     "all bills and how much each person has paid in total.",
     "expect": {"route": "app", "who_sees": "all", "field_types": ["money"], "computed": [{"aggregate": "sum", "group_by": "_by"}]}},
    {"id": "D5-notices", "who": "group", "text": "Notices for our club: only I post them (title, text, date of the event), everyone in the club "
     "reads them, and everyone gets a notification when a new one is posted.",
     "expect": {"route": "app", "who_sees": "everyone_reads", "field_types": ["date"], "schedules": [{"on": "added", "who": "members"}]}},
    {"id": "D6-reading", "who": "solo", "text": "A private reading log: book title, author, date finished and my rating out of 5. Show how many "
     "books I finish each month and my average rating.",
     "expect": {"route": "app", "who_sees": "only_me", "field_types": ["rating", "date"],
                "computed": [{"aggregate": "count", "group_by": "month"}, {"aggregate": "avg"}]}},
    {"id": "D7-uploads", "who": "group", "text": "Collect everyone's essay as a PDF from the book club by {day+5 23:59 long}.",
     "expect": {"route": "form", "field_types": ["file"], "closes_at": "{day+5 23:59}"}},
    {"id": "D8-anon-feedback", "who": "public", "text": "Anonymous feedback on last night's meetup: a rating out of 5 and what we could do "
     "better. Anyone with the link can answer; I must not see who wrote what.",
     "expect": {"route": "form", "anonymous": True}},
]


def _dates(s, today):
    def sub(m):
        d = (today + timedelta(days=int(m.group(1)))).replace(hour=0, minute=0)
        if m.group(2):
            hh, mm = map(int, m.group(2).split(":"))
            d = d.replace(hour=hh, minute=mm)
        if m.group(3):                     # the words a person would write
            t = d.strftime("%A %d %B").replace(" 0", " ")
            if m.group(2):
                t += " at " + (d.strftime("%I:%M %p").lstrip("0").replace(":00", "").lower())
            return t
        return d.strftime("%Y-%m-%dT%H:%M") if m.group(2) else d.strftime("%Y-%m-%d")
    return re.sub(r"\{day\+(\d+)(?: (\d\d:\d\d))?( long)?\}", sub, s)


def resolve(case, today=None):
    """The case with its dates filled in for the run day."""
    today = today or datetime.now()
    c = json.loads(_dates(json.dumps(case, ensure_ascii=False), today))
    return c


def split_of(case_id):
    return "heldout" if int(hashlib.sha256(case_id.encode()).hexdigest(), 16) % 10 < 3 else "dev"


def load(source="dev", split="all"):
    """The requests to run: source dev (made up) or survey (real); split dev / heldout / all (survey only)."""
    if source == "dev":
        cases = [dict(c, synthetic=True, split="dev") for c in DEV]
    else:
        if not os.path.exists(SURVEY):
            raise SystemExit(f"No survey requests yet: put them in {SURVEY} (same format as DEV in this file).")
        cases = [dict(c, synthetic=False, split=split_of(c["id"])) for c in json.load(open(SURVEY, encoding="utf-8"))]
    return [c for c in cases if split == "all" or c["split"] == split]
