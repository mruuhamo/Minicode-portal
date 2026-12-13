# Minicode Learning - user guide

The **Learning** section of the portal lets you find and watch our internal minicode recordings: short talks recorded in
the minicode Teams channel. Every recording is transcribed, summarised and tagged automatically, so you can search
*what was said*, not only the titles.

- [For everyone](#for-everyone)
- [For admins (curators)](#for-admins-curators)
- [For presenters](#for-presenters)
- [Problems and feedback](#problems-and-feedback)

## For everyone

You sign in with your normal company account. Every employee can see every minicode.

### Browse

The start page lists the minicodes, newest first. Each card shows the title, presenter, date, level (100 = intro ...
400 = expert) and topic tags.

![Listing](screenshots/listing.png)

### Search

- Type in the search box and press **Enter**. The search matches titles, summaries **and transcripts**, in Finnish or
  English, and finds related wording too (it is semantic, not only exact words).
- Results show the matching **transcript passages** with the matched words highlighted and the time in the
  recording, e.g. `12:34`.
- **Click a passage** to open the recording at that moment.

![Search results](screenshots/search.png)

### Filter

- Narrow the list by **topic**, **presenter** and **date range** in the filter panel. The numbers next to each filter
  value show how many minicodes match.
- Filters and the search text are kept in the page address, so you can **bookmark or share** a filtered view (for
  example *all Security minicodes from this year*).
- **Clear filters** resets everything.

### Watch

The detail page has the video player, the AI-written summary with a list of key takeaways, tags, presenter and date.
Opening it from a search
passage starts playback at that time. If the video doesn't play, you may not have access to the original Teams channel
recording in SharePoint/Stream. Ask the minicode organisers.

Next to the video is the **full transcript**: every sentence with its time and speaker. Click a line (or Tab to it and
press Enter) to jump there. The line that is playing is highlighted, and **Follow along** keeps it in view as the video
plays; scrolling stops while your mouse or keyboard focus is in the transcript, and you can turn it off. (With the
Stream player the highlight shows the line you last jumped to, because Stream doesn't report its position.) Transcripts
uploaded as `.txt` have no times, so they show as plain text.

![Detail](screenshots/detail.png)

### Keyboard and screen readers

Everything works with the keyboard (**Tab** / **Shift+Tab**, **Enter**). Filters, results and the player have labels
for screen readers. Report any accessibility issue through the feedback link.

### Good to know

- Titles, summaries and tags are produced by AI and checked by curators. They can be wrong. The recording is the
  source of truth.
- New minicodes appear automatically, usually within 2 hours of the recording being saved in the channel.
- Recordings that Teams has expired or deleted disappear from the Learning section as well. An **Expires in N days**
  badge warns when a recording is about to expire. Ask the recording owner to set its expiration to *Never*.

## For admins (curators)

Admins have the **Learning.Admin** role (requested from the portal team). An **Admin** link then appears in the
Learning section.

![Admin list](screenshots/admin-list.png)

### Review queue

- **Needs review** (the default view) lists minicodes where the AI was unsure, enrichment failed, or nothing has been
  enriched yet. Work through this list about once a week.
- **Expiring soon** lists recordings that Teams will remove within the warning window (default 30 days), soonest first.
  Ask the owner to set the expiration to *Never* in Stream/SharePoint.
- **All** and **Hidden** show everything else. Filter by title or presenter.

### Correct a minicode

Open a minicode to edit its title, summary, key takeaways (one per line), presenter, date, topics (from the
[taxonomy](taxonomy.md) only), content
type, level, or to **hide** it (for example a non-minicode upload or a recording that must not be shown).

![Admin edit](screenshots/admin-edit.png)

- Next to each field you see the **AI value**. Fields you changed get an *edited by admin* badge.
- **Your corrections always win:** re-running the AI never overwrites them. **Revert to AI value** removes your
  correction for that field.
- Titles should follow the [naming convention](naming-convention.md): `Minicode: <topic> - <presenter>`.
- **Re-enrich with AI** re-runs the AI for this minicode (e.g. after the transcript was fixed). **Reindex search**
  pushes the current data to search again if results look stale.
- **Change history** shows who changed what and when.

Changes are visible in search within a few seconds.

### Upload a minicode

Use **Upload** (top right, admins only) for a recording that was not picked up automatically, for example one recorded
outside the minicode channel.

![Upload page](screenshots/upload.png)

1. **Video:** choose an `.mp4`, `.m4v`, `.mov` or `.webm` file (up to 2 GB by default). It is stored in the
   **Minicode uploads** folder on the minicode SharePoint site and plays in the same player as other minicodes.
2. **Transcript:** either **Transcribe video** (Azure AI Speech, Finnish or English; takes a few minutes for a long
   video) or **Upload video transcript**: a `.vtt` file, a Teams transcript download (`.docx`) or a `.txt` file.
   A `.txt` file has no timestamps, so viewers can search it but can't jump to a point in the video.
3. **Summary and key takeaways:** write them yourself, or **Let AI create summary and takeaways** from the transcript
   and then edit the result. The AI needs a transcript first.
4. Pick the **tags** and fill in the title (naming convention), presenter, recording date, content type and level.
5. **Save** publishes the minicode straight away (it is not sent to the review queue) and it appears in search within
   seconds. The **Uploaded** view in the admin list shows all uploads. **Cancel** deletes the uploaded files.

## For presenters

See **[How to publish a minicode](minicode-process.md)**: name the meeting, pick tags, record with transcription on,
and check that it appears.

## Problems and feedback

- Use the **Feedback** link in the Learning section. It goes to a short form.
- Something is wrong with one minicode (title, tags, presenter)? Tell an admin, or use the feedback form and include
  the link.
- A recording is missing more than a day after the session? Check that it was recorded *in the minicode channel*, then
  contact the minicode organisers.
