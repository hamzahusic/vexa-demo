# 5-minute demo script

Read this aloud once the bot has joined. Roughly 5 minutes at a deliberate pace.

**How to read it:** short sentences, and a real **1-second pause** at each `⏸`.
Your Whisper worker runs on CPU and submits audio serially at ~5–8s per chunk,
so pauses are where it catches up. Fast continuous speech is where text is lost.

Don't read the headings or the `⏸` marks out loud.

---

### Opening

Okay, let's get started. This is the weekly sync for the Meridian rollout. ⏸

I want to cover four things today. The Q3 delivery, the staging problem,
the vendor contract, and hiring. ⏸

---

### 1. Q3 delivery

First, the Q3 delivery. ⏸

The client demo is confirmed for the twentieth. We agreed last week that we are
not moving that date again. ⏸ The build is about eighty percent complete. ⏸

The remaining work is the reporting module and the export feature. ⏸
Amina is finishing the reporting module. She said she will have it ready for
review by Friday. ⏸

The export feature is already done and tested. ⏸ We had a question about whether
it should support Excel as well as CSV. ⏸ The client only asked for CSV, so we
are leaving Excel out of this release. ⏸

There is one dependency I need to clear. Amina cannot finalise the delivery
timeline until she has the updated pricing. ⏸ So I will send her the pricing
sheet by end of this week. ⏸

Once she has that, Amina will send the revised timeline to the client. She is
aiming for end of next week. ⏸

---

### 2. Staging environment

Second, staging. ⏸

The staging environment has fallen over three times this month. ⏸ Every time it
is the same memory issue. ⏸

Marko has been looking into it. He thinks it is the worker pool configuration,
not the database. ⏸ Marko is going to write up what he found and share it with
the team. ⏸ He did not give me a date for that, so let's leave it open for now. ⏸

We also discussed moving staging onto the new cluster. ⏸ That is a much bigger
conversation and it affects the deployment pipeline. ⏸ We are not deciding that
today. I want to come back to it once Marko's write-up is done. ⏸

---

### 3. Vendor contract

Third, the vendor contract. ⏸

The current contract expires at the end of September. ⏸ Somebody needs to book a
call with them before then to negotiate the renewal. ⏸

We did not decide who owns that yet. ⏸ I will raise it again at next week's sync
and we can assign it then. ⏸

---

### 4. Hiring

Fourth, hiring. ⏸

We have two open positions on the backend team. ⏸ We interviewed four candidates
last week. ⏸

Two of them were strong. ⏸ One was not a fit for the role, and one withdrew
before the second interview. ⏸

The decision is to make an offer to the second candidate. ⏸ Everyone was
comfortable with that. ⏸ We will keep the other strong candidate warm in case
the first offer is declined. ⏸

Because hiring has slipped by a few weeks, the delivery risk has gone up. ⏸
Amina will update the risk register after this call to reflect that. ⏸

---

### Wrap-up

One last thing. ⏸ Somebody floated the idea of switching our monitoring tool. ⏸
Nobody picked it up, and we are not doing anything about it right now. ⏸

That is everything. Let's stop there. Thanks. ⏸

---

## What the output should look like

Stop the bot, then run `python poll_transcript.py <code>` and check:

**Notes** — should have a heading per topic: Q3 delivery, staging, vendor
contract, hiring.

**Action items** — expect roughly these five or six:

| # | Owner | Deadline | Item |
|---|---|---|---|
| 1 | Amina | resolves to the coming **Friday** | Reporting module ready for review |
| 2 | Hamza (you) | end of **this** week | Send the pricing sheet to Amina |
| 3 | Amina | end of **next** week | Send revised timeline to the client |
| 4 | Marko | `null` — none was given | Write up the staging findings |
| 5 | `null` — nobody was named | end of September | Book the vendor renewal call |
| 6 | Amina | `null` or the meeting date | Update the risk register |

**Should NOT appear as action items** — this is the part worth checking, because
it proves the extractor isn't inventing work:

- Switching the monitoring tool (nobody took it on)
- Moving staging to the new cluster (explicitly deferred)
- The offer to the second candidate (a decision, belongs in notes)

**Dates** are resolved against the meeting date, so note what day you record on.
Record on a Tuesday and "by Friday" should come out as that same week's Friday.
