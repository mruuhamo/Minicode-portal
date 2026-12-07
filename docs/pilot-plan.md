# Pilot plan: Learning section (week 5, triage in week 6)

## Goal

Check with 5-10 colleagues, before a wider launch, that people can **find a relevant minicode and jump to the right moment** quickly, and that the publishing process works for presenters.

## Participants (5-10)

| Role | Count | Why |
|---|---|---|
| Regular consultants, different practices (Azure, data, AI, dev) | 3-5 | Search and filter quality across topics |
| Recent joiner (< 6 months) | 1-2 | Onboarding use case, knows the fewest names |
| Minicode presenter / organizer | 1-2 | Publishing process ([minicode-process.md](minicode-process.md)) |
| Learning admin | 1 | Admin view: corrections, hiding, re-enrich |

Ask for different devices: at least one person on a laptop with a small screen, and one keyboard-only or screen-reader user if possible.

## Prerequisites

- [ ] The dev or prod environment is deployed with real Graph and Speech, and the backfill and enrichment have run (see [week 2](week2-ingestion.md) and [week 3](week3-enrichment-search.md)).
- [ ] Participants are assigned to the API enterprise app, and the admin has the `Learning.Admin` role.
- [ ] The Microsoft Forms questionnaire has been created from [pilot-feedback-form.md](pilot-feedback-form.md), and its URL is set as `feedbackUrl` (or `VITE_FEEDBACK_URL`).
- [ ] App Insights telemetry is wired (see [week5-process-pilot.md](week5-process-pilot.md#usage-telemetry)), and participants have been told what is collected.
- [ ] Change notifications are on (`notificationsEnabled=true`), and at least one fresh minicode is scheduled during the pilot.

## Tasks to try

Send these as a short list. Participants do them in their own time and note anything odd.

1. Find a minicode about **a topic you need this month** and watch the relevant part.
2. Search for something specific (e.g. "private registry", "threat model") and **open a transcript hit**. Does the video start at the right moment?
3. Use the filters: one **tag**, a **presenter** and a **date range**. Then share the URL with a colleague. Does it open with the same filters?
4. Find all minicodes by **one presenter** you know.
5. Search for something you expect *not* to exist. Was the empty result clear?
6. Presenters: publish a minicode following [minicode-process.md](minicode-process.md), and check it appears within 2 hours with sensible tags.
7. Admin: fix one wrong title or tag, hide a non-minicode item, and check the change shows in search.
8. Fill in the feedback form (the **Give feedback** button).

## Schedule

| When | What |
|---|---|
| Week 5, day 1 | Kick-off (15 min): demo, tasks, how to give feedback |
| Week 5, days 1-5 | Participants use it; one fresh minicode is published and checked |
| Week 5, day 4 | Reminder to fill in the form |
| Week 5, day 5 | Form closes; export telemetry (queries with no results, clicks) |
| Week 6, day 1 | Triage in the [feedback log](pilot-feedback-log.md): fix now / backlog / won't do |

## Success metrics

| Metric | Source | Target |
|---|---|---|
| Found a relevant minicode in under 2 minutes | Form Q2 | ≥ 80 % of participants |
| Jump-to-timestamp landed at the right spot | Form Q4 | ≥ 80 % "yes" |
| Tags correct on the items they checked | Form Q5 + admin corrections | ≥ 85 % |
| Would recommend to a colleague (1-5) | Form Q8 | average ≥ 4 |
| Searches with no results | Telemetry `search_no_results` / `search` | < 15 % |
| Search → open a result | Telemetry `hit_click` + `minicode_open` / `search` | ≥ 50 % |
| New minicode visible after recording | Presenter report and ingestion logs | ≤ 2 h (usually minutes) |
| Blocking bugs | Feedback log | 0 open at the end of week 6 |

## Exit

Go to a wider launch when there are no blocking bugs and at least 4 of the 6 quantitative targets are met. Otherwise fix the top items from the triage and repeat a short pilot.
