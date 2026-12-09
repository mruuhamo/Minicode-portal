# How to publish a minicode

For presenters and organizers. About 5 minutes of work per minicode.

## 1. Before: name the meeting

Use the [naming convention](naming-convention.md):

```
Minicode: <Topic in English, 4-10 words>[ - Part N]
```

- Use the `Project Intro`, `Training` or `AI Series` prefix instead of `Minicode` only when it fits.
- Don't put dates, presenter names, emoji or markers like `(Optional)` in the title.
- Good: `Minicode: Bicep private registry`, `Project Intro: Valmet AI Search PoC`.

Add this block to the **meeting description**. It is optional, but it makes the tags right the first time:

```
Presenter: Firstname Lastname
Level: 200
Tags: azure-platform, devops-iac
Language: en
```

## 2. Choose tags

Pick **1-3 topics** from the list below. The AI suggests tags as well, and admins can fix them later.

| Tag | Use for |
|---|---|
| `azure-platform` | Azure services, landing zones, networking, cost |
| `devops-iac` | CI/CD, GitHub Actions, Bicep, Terraform |
| `testing-qa` | Test automation, quality |
| `data-analytics` | Fabric, Databricks, SQL, Power BI |
| `ai-genai` | LLMs, agents, Copilot, ML |
| `security-identity` | Entra ID, security, compliance |
| `integration-api` | APIM, Logic Apps, messaging, APIs |
| `software-engineering` | Architecture, languages, patterns |
| `monitoring-operations` | Observability, SRE, operations |
| `iot-location` | IoT, maps, digital twins |
| `ux-design` | UX, design, accessibility |
| `ways-of-working` | Agile, product, ways of working |
| `people-culture` | HR, onboarding, culture |
| `internal-tooling` | Our own tools and templates |
| `conferences-events` | Conference and event recaps |
| `customer-projects` | Customer project stories and intros |

**Level:** `100` intro, no prior knowledge needed · `200` familiar with the basics · `300` hands-on experience · `400` expert deep dive.

The full list is in [taxonomy.md](taxonomy.md).

## 3. Record

1. Hold the minicode as a meeting **in the minicode Teams channel**, so the recording lands in the channel's SharePoint *Recordings* folder.
2. Start **recording and transcription** together. Without a transcript the talk is transcribed with Azure AI Speech, which is slower and less accurate with speaker names.
3. Don't move, rename or delete the recording file afterwards.

## 4. Check it appeared

- It usually appears in the Learning section **within a few minutes**. Within **2 hours** at the latest, because an hourly sync is the safety net.
- Check that the title, summary, presenter and tags look right.
- Not there after 2 hours? Make sure the file is in the channel's Recordings folder, then tell a Learning admin.

## 5. Fix mistakes

Admins (with the `Learning.Admin` role) open **Admin** in the Learning section. There they can:

- correct the title, summary, key takeaways, presenter, date, topics, level and content type;
- hide a recording that isn't a minicode, or that the presenter asked to remove;
- revert a field to the AI value, re-run the AI, or reindex search.

Admin corrections are never overwritten by later AI runs, and every change is logged with who made it and when. Presenters ask an admin for corrections.

## Retention and expiry

- Teams meeting recordings can have an **automatic expiry date** (tenant default, often 120 days). An expired recording disappears from SharePoint, and then from the Learning section at the next sync.
- To keep a minicode, the recording owner removes the expiry. In the recording's details in Stream or SharePoint, set **Expiration date** to *Never*.
- The Learning section shows an **Expires in N days** badge, and admins have an **Expiring soon** list, so there is time to react.
- Transcripts, summaries and tags are kept in the Learning section's own storage, but the video can't play once the file is gone.
- To remove a minicode on purpose, delete the recording or ask an admin to hide it.
