# GeM Bid Management

An internal app for finding, preparing and tracking bids on GeM. **The app prepares bids. A person always submits on GeM and enters the OTP.** It never asks for a GeM password or OTP.

**Status: finding tenders, documents, the catalogue and rates, submissions and results are complete. Alerts are complete. The server setup and the security check are ready for review.** One button fetches the open bids on GeM for your keywords, through the paid service Apify (see "Fetch bids" below). You can also download bid PDFs from GeM yourself, without a login, and the app reads every page. Lists in CSV or Excel and bids typed by hand work too. Demo bids are invented and marked "Mock". Turn off "Mock bids" in Settings, Bid sources to hide them everywhere; nothing is deleted.

## Start it

You need Docker Desktop. From this folder:

```bash
docker compose up --build
```

Open http://localhost:3000. The first start takes a few minutes to build and create 10,000 mock bids.

| Demo login | Can do |
|---|---|
| `executive@example.com` | Upload, edit, shortlist, send for approval |
| `manager@example.com` | All of that, plus approve, reject, send back, and see costs and margins |
| `admin@example.com` | Users and bid sources only |

The password for all of them is `demo-password-123`. If port 3000 is busy, use `WEB_PORT=3100 docker compose up`. If the browser ever shows "HTTP ERROR 431", it holds too many cookies of other projects on `localhost`: open http://127.0.0.1:3000 instead, or delete the site data of `localhost`.

## What works in Phase 1

- Login, three roles (a person can hold several), account lock after repeated failures
- Upload of bid PDFs, and CSV or XLSX lists, with a clear result for every file and row
- Bid list with search, filters, sorting, bulk actions and keyboard control
- The full bid workflow, enforced on the server. A step that cannot be taken yet says why
- Versions with differences. A material change to an approved bid sends it back for approval
- Permanent history of every step: who, when and why
- Mock bid source with scheduled sync, retries and a sync log

Not built: alerts by WhatsApp, fetching on a schedule, and other connections.

## Finding and scoring tenders

1. **Keywords & Criteria**: add the products you sell. Choose "Contains" or "Exact word", and list words to leave out. An admin enters the company profile and sets how many of the 100 points each rule is worth.
2. **Tender Inbox**: open tenders. Those with only our products come first, marked "Only our products", then the best score, with the reason each one matched. Accept moves one to My Tenders. Reject needs a reason.
3. **My Tenders**: a board and a table of accepted tenders. Manager approval is still needed before preparation starts.
4. **Rejected & Auctions**: rejected tenders, which can go back to the inbox, and reverse auctions (`GEM/2026/R/...`).
5. **Tender Scoring**: every rule for every tender. "Needs info" means a value is missing. It gives no points, but is not a failed check. "Partly" on Product category means only some of the items are our products: 5 of 20 items earn a quarter of the points, so tenders for our own products come before long mixed lists.

Scores are plain rules, not AI. They update within a minute when a tender, keyword or rule changes.

### Copied from GeM Tender IQ

`backend/app/tender_iq.py` copies the keywords and tenders of the app used before this one. What to expect:

- A tender rejected there is under Rejected & Auctions, with its reason if one was typed. "Back to inbox" works as usual.
- A tender marked as submitted there is under Submissions & Results. That app kept no GeM reference, price or acknowledgement, so the Submit tab says they are not known. The result can be recorded.
- Each tender's Activity tab says who decided there, and when. Reports count those steps on those days.
- That app kept closing dates without a time. They are shown as "time not known". Check the time on GeM before relying on one.
- Its other facts are marked "GeM Tender IQ, not checked here". Reading the bid PDF takes priority over them.
- A bid that was already here kept its own values and decision. Only its gaps were filled.

To copy again, make a file with its `keywords`, `tenders` and `activity` (the log entries about rejected and submitted tenders), then try it before saving. Everything is saved, or nothing:

```bash
docker compose exec -T api python -m app.tender_iq < export.json          # a try, saves nothing
docker compose exec -T api python -m app.tender_iq --save < export.json
```

A second copy adds what is new and follows changed values. It never touches a decision or correction made in this app.

## Fetch bids

Press **Fetch bids** on the Dashboard or in the Tender Inbox, then **Start fetching**. The app goes through all your active keywords, one after the other. For each new bid it saves the details and what the bid document says, and gives it a score. New tenders appear in the inbox while it runs. You can close the window, stop at any time, and start again later.

GeM closes the connection on programs like ours, so the app does not contact GeM itself. It uses **Apify**, with the tool [automatic/gem-tenders-scraper](https://apify.com/automatic/gem-tenders-scraper). This is an unofficial, paid service of somebody else. **It is not a GeM API**, and it can stop working when GeM changes its site. It reads GeM's public pages through Indian home-internet addresses. GeM's website policy asks for written permission to reproduce its content, so make sure that GeM's agreement covers this.

### Set it up (once)

1. Open Apify Console, Settings, API & Integrations, and copy your API token.
2. Put it in `.env`, after `APIFY_TOKEN=`.
3. Run `docker compose up -d`.

### What it costs

Apify takes $0.005 for each keyword, and $0.004 for each new bid with its document (prices of 28 Dec 2026). 200 new bids cost about $0.85. Apify remembers what each keyword brought before, so a later fetch costs only for new and changed bids.

An admin sets the most that may be spent in a day and in a month under Settings, Bid sources ($1.00 and $5.00 at first). What is left is shared between the active keywords, so that the first one cannot use up everything, and each run gets its part as its maximum. When a limit is reached, fetching stops and says so. The same page shows the last runs with their cost, and has a switch to turn fetching off.

### Good to know

- Nothing is fetched until a person presses Start fetching. There is no schedule.
- A keyword is fetched once in 15 minutes at most, and brings 750 bids at a time at most. The window says when there may be more.
- If GeM refuses Apify, fetching stops at once, the window says why, and the admins are told. It never tries again by itself.
- If the internet is gone for a while, the app goes on with the same run later. It never pays twice for one.
- A bid is saved once, by its number. For a bid that is already here, only blank fields are filled in, and a new closing time is taken over. The bid PDF is trusted more than Apify: if they differ, Details shows both.
- Reverse auctions, and the words that a keyword leaves out, are left out. When you remove a word from "Leave out", the next fetch gets all bids of that keyword again, which costs a little more.
- A bid is never marked as cancelled because a fetch did not find it.
- The PDF itself does not come with it. Details has a link to it on GeM.

### By hand, without Apify

On GeM, search the keyword and press the number of each bid you want. Its PDF downloads. Add it under **Uploads**, up to 100 at a time, or let it come in by itself from the Downloads folder (see below). The app then reads the whole PDF.

### The app keeps what it read, not the PDF

When everything in a bid PDF was read without problems, the app removes its own copy about half a minute later. Every detail stays, with its page number and the exact words. The file in your Downloads folder is not touched.

- A PDF stays when a person has to look at it: it could not be read, a main detail is missing, or AI was asked to read it and has not finished.
- A removed PDF cannot be opened from the app, so check a doubtful value in your own copy or on GeM. To open it in the app or read it with AI, add it again on the tender's Documents tab. Then it stays.
- Company papers, letterhead, packages and acknowledgements are never removed.
- To keep every bid PDF from now on, set `KEEP_BID_PDFS=true` in `.env` and run `docker compose up -d`.

### What is read

What is read and saved, without AI and at no cost: dates, buyer, quantity, estimated value, turnover and experience, EMD and ePBG, preferences, pre-bid meeting, each item with its specifications, consignees and delivery days, the papers to give, the buyer's added terms, links, and every other row of the bid. A 34-page bid takes about a second.

- Each value shows its page. Main facts also show the exact words, so you can check them.
- Only blank fields are filled in. If the PDF says something else than the bid here, both are shown.
- The same PDF is read once. A PDF of another bid is refused on a bid's own page.
- When the buyer added terms in a separate file, Details says so and links to it on GeM. Download it and add it on the Documents tab. "Read with AI" can read it.
- Email addresses in the text are left out.
- A scan (a picture of a page) or a PDF that GeM did not make is filed, but not read. The Uploads page says so. Use "Read with AI", or type the details in. A scan without a readable bid number asks for it.
- "Also read each PDF with AI" is off. It costs about $0.10 for a short bid and can find special conditions in the text of the terms. It adds to what was read and never replaces it. When today's limit (`AI_READS_PER_DAY`) is used up, the Uploads page says which PDFs AI did not read.

The reader was checked by hand on two real bids for goods. A bid for services has a different layout, which has not been tried yet. If the app does not recognise the layout, it says so and takes no values from the file.

### PDFs from the Downloads folder

This works on the computer you browse on.

1. Add `compose.downloads.yaml` to `COMPOSE_FILE` in `.env`, for example `COMPOSE_FILE=compose.yaml:compose.downloads.yaml`, and run `docker compose up -d`. If the Mac asks whether Docker may read the Downloads folder, allow it.
2. Open **Uploads** and turn on **Watch the Downloads folder**. The PDFs come in under the name of the person who turned it on.

- A new PDF comes in within seconds, also when the app is not open in the browser. PDFs that were already there come in too. The app opens only files named `GeM-Bidding-<number>.pdf`.
- The folder is connected for reading only. Files are copied, never moved, changed or deleted.
- The same PDF comes in once, even when you download it twice.
- It works while Docker and the app are running on this computer. Do not use it on a server.
- Another folder: set `GEM_DOWNLOADS_DIR` in `.env`.

## Documents and packages

1. **Documents**: add your company papers once. Enter each expiry date and verify it. A new version keeps the old file, and must be verified again.
2. **Read a bid PDF**: add the PDF on a tender's Documents tab. A bid PDF from GeM is read in full at once, at no cost (see "What is read"). For a scan or the buyer's own file, press "Read with AI". From AI, only values whose words were found in the PDF fill blank fields. Anything else is shown for you to check, and is not used.
3. **Requirements**: every paper the buyer asks for, with the library document that seems to fit. The list comes with "Fetch bids", so it is there before the PDF is; reading the PDF adds the page of each one. A paper named after the bid's own product comes first, so name them like "Past Performance - Towel". A person confirms each one. A paper must be valid until the bid closes.
4. **Letter for added terms (ATC)**: a draft on your letterhead (Settings, Letterhead). It is never signed by the app. Print, sign and upload it.
5. **Submission Package**: one PDF for each section, and a ZIP. It is blocked until every compulsory paper is settled, and is marked out of date when anything changes.

### Setting up the AI reader

This is optional. Bid PDFs from GeM are read without it.

Put `ANTHROPIC_API_KEY` in `.env` and restart. Settings, AI reader shows the model, today's use and the month's cost.

- A reading starts only when a person asks: with "Read with AI" on a tender, or by ticking "Also read each PDF with AI" on the Uploads page. A short bid costs about $0.10 with Claude Opus 5.6. `AI_READS_PER_DAY` sets the limit.
- The bid PDF is sent to Anthropic, which keeps it for 30 days for this model. Company papers are never sent.
- If Claude Opus 5.6 declines a document, Anthropic may answer with another Claude model. The model that answered is recorded.
- `LLM_PROVIDER=mock` uses an invented reader for tests. It is refused when `ENVIRONMENT=production`.

## Catalogue and rates

1. **Catalogue**: import your products from CSV or Excel ("Empty sheet" gives the headings), or add them one by one. A column with any other heading is read as a specification. One that looks like a price is refused, because everyone can see specifications. Rows are matched by code. Only a manager's file can set purchase prices.
2. **Catalogue tab of a tender**: take the items from the PDF, choose your product for each, and check the comparison line by line. When the app is not sure it says "Not known", never "Meets". A difference needs a note and stays visible on the Rate tab. Then press "Catalogue match complete".
3. **Rate tab**: propose a rate for one unit of each item, with GST. Past L1 rates give a range only when there are at least 5 for similar items, in 1/4 to 4 times the quantity, from the last 3 years.
4. **Costs and limits** (managers only, on the Rate tab): costs of one unit without GST, the lowest and highest rate, and the margin. An empty cost is never counted as zero: the page lists what is missing.
5. **Approval**: managers only. A rate outside the limits needs a reason, which only managers can see. Approval moves the bid to Ready to submit. If a product or item changes, the rates must be proposed again.
6. **Reverse auction sheet**: each step down to the lowest rate, with its margin. It is for reading only. The app never bids.

A manager must first fill in Rates, Company charges. There are no preset values. Check GeM's current charges yourself.

How the margin is worked out, for the whole bid: rates without GST, less cost of items, overhead (% of items), finance (EMD and ePBG, for the days they are held, at the yearly rate) and the GeM charge (% of the total with GST, after the free limit and up to the maximum).

## Submission and results

1. **Submit tab**: a checklist, the PDFs to upload, the products and approved rates, and the closing time. You submit on GeM yourself. Then record the time, GeM's reference and the total shown there, and upload the acknowledgement. A total that is not the approved one needs a note, and managers are told.
2. **After the deadline**: a bid that was submitted in time but recorded late shows as Missed. Open its Submit tab and record it. A time after the closing time is refused, so correct the closing time first if GeM extended the bid.
3. **Results tab**: questions from the buyer with their deadlines, the technical result, the bidders with prices and ranks, then won or lost. A person always chooses the result. The app only warns when it does not fit the ranks, because the bid's own terms can decide otherwise.
4. **Corrections**: anyone who works on bids can correct a submission record, with a reason. Only a manager can undo a submission or a result. The history keeps the old values.
5. **Submissions & Results**: all bids that are ready, waiting for a result or finished. The Dashboard lists what is due in the next 7 days.
6. **Reports**: from found to won, win rate by category and buyer, why bids were lost or disqualified, average gap to L1, and workload. A win rate needs at least 5 results.

A finished bid also goes into Past Prices, but only with rates that are certain. For one item, that is the total divided by the quantity. For several items only our own rates are saved, and only if our final total is the approved total. Mock bids are never added.

## Alerts

Every alert is shown under the bell. If email is set up, it is also sent to the person's login address.

| Alert | Who gets it |
|---|---|
| New tender with a high score. Many found together are one alert | Everyone who prepares bids |
| A go decision or a rate waits for approval | Managers |
| A bid closes in 72, 24 or 6 hours, or was missed | Its owner, and managers if it waits for approval. Everyone who prepares bids if it has no owner |
| A bid changed | Its owner, and managers if it needs approval again |
| The buyer asked a question, and 72, 24 and 6 hours before the answer is due, and when it is late | The owner and managers |
| A company document expires in 30 or 7 days, or has expired | Everyone who prepares bids |
| A rate decision, submission or result | The owner and managers |
| A backup failed, or none came for 48 hours | Admins |
| The right password was entered with wrong phone codes | That person and the admins |
| A recovery code was used, or an admin changed someone's password or phone code | That person |

Nobody is told about a step they took themselves. Each person turns emails on or off by kind under their name, My alerts. Alerts that wait together go out as one email. No alert contains a cost, margin or limit. Mock tenders and demo logins (`@example.com`) are never emailed.

### Setting up email

1. Get the outgoing mail (SMTP) details from your email provider. Many need an "app password" instead of your normal one.
2. Fill in `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USERNAME`, `SMTP_PASSWORD` and `EMAIL_FROM` in `.env`. Set `APP_URL` to the address people open the app at, because the links in emails use it.
3. Run `docker compose up -d`, then use Settings, Alerts, "Send me a test email".

An email that fails is tried 5 times. After that, Settings, Alerts shows who did not get it and why. If the worker stops in the middle of sending, an email can arrive twice.

To add WhatsApp or another way, write a class like `EmailChannel` in `backend/app/channels.py` and add it to `CHANNELS`. The My alerts page then shows it by itself.

## Phone code at login

A second step after the password: a 6-digit code from an authenticator app such as Google Authenticator or Microsoft Authenticator. It is free and needs no SMS. It protects this app only and is **not** the OTP from GeM.

- **Turn it on:** your name at the top right, Phone code. Scan the QR code, enter the first code, and save the 8 recovery codes.
- **Make it a must:** Settings, Users, "Who must use a phone code at login". The admin's own must be on first.
- **Lost the phone:** log in with a recovery code, or ask an admin to turn it off under Settings, Users, Edit. For the only admin, see [docs/server-setup.md](docs/server-setup.md).

The codes depend on the time, so phone and server must both have the right one.

## Backups

`scripts/backup.sh` saves the database and all files in `backups/`. It tells the app how it went: Settings, Backups shows the last ones, and admins see a warning on every page when one failed or when none came for 48 hours. An app that never had a backup says so only in Settings, except on a server, where the warning comes by itself. Restore with `scripts/restore.sh`.

## The database at Supabase

The app can keep its database at Supabase instead of on this computer. Everything else stays here: the app itself and the uploaded files. Step by step: [docs/server-setup.md](docs/server-setup.md#the-database-at-supabase).

## Use it with real data

Start with an empty database, because demo and real data should not mix:

1. Copy `.env.example` to `.env`.
2. Set `SEED_DEMO_DATA=false`, `BOOTSTRAP_ADMIN_EMAIL`, `BOOTSTRAP_ADMIN_PASSWORD`, `SECRET_KEY` and `DB_PASSWORD`.
3. If you ran the demo before, `docker compose down -v` removes it. **This deletes the database and all uploaded files.**
4. Run `docker compose up --build`, log in as the admin, and add users.

This is for one computer. To let your team use it, follow [docs/server-setup.md](docs/server-setup.md). It adds HTTPS, safe settings and backups. [docs/security.md](docs/security.md) lists what is protected and what is not.

## How it fits together

```
Browser → web (Next.js) → api (FastAPI) → PostgreSQL ← worker (jobs, schedules)
                                 └────── files (local folder or S3) ──────┘
```

| Look here | For |
|---|---|
| `backend/app/workflow.py` | Every status, allowed move, permission and blocking rule |
| `backend/app/permissions.py` | What each role can do |
| `backend/app/bids.py` | Creating bids, versions, and what counts as a material change |
| `backend/app/sources/` | The `BidSource` interface and its adapters |
| `backend/app/tender_iq.py` | The one-time copy of keywords and tenders from GeM Tender IQ |
| `backend/app/scoring.py` | Keyword matching and every scoring rule |
| `backend/app/details.py` | Extra bid facts, compared between sources |
| `backend/app/apify.py`, `routes/gem.py` | The button "Fetch bids": one run for each keyword, the spending limits, never paying twice |
| `backend/app/sources/apify_gem.py` | The calls to Apify, and what each field of its answer means |
| `backend/app/downloads.py`, `compose.downloads.yaml` | Taking in GeM PDFs from this computer's Downloads folder |
| `backend/app/gem_pdf.py` | Reading a whole GeM bid PDF without AI, from the rows and cells GeM draws |
| `backend/app/reading.py`, `llm.py` | Reading a bid PDF with Claude, and checking every value against the PDF |
| `backend/app/doctypes.py`, `documents.py` | Kinds of document, matching them to requirements, making packages |
| `backend/app/catalogue.py` | Comparing our product with what the buyer asks, and suggesting products |
| `backend/app/pricing.py` | Margin, auction steps and past price range |
| `backend/app/results.py` | Ranks, gap to L1, reasons, and what a result adds to past prices |
| `backend/app/alerts.py`, `channels.py` | Who is told what and when, and the ways to send it outside the app |
| `backend/app/security.py`, `phone_code.py` | Login, limits on wrong attempts, and the phone code |
| `backend/app/backups.py` | What the backup script reports, and the warning |
| `backend/app/ingestion.py`, `jobs.py`, `worker.py` | Reading files and sources, the job queue, schedules |
| `compose.prod.yaml`, `Caddyfile`, `scripts/` | Running on a server, backup and restore |
| `compose.supabase.yaml`, `scripts/move-to-supabase.sh` | The database at Supabase |
| `docs/data-model.md` | Tables now, and tables planned for later phases |

## Develop and test

Needs Python 3.12, Node 24 and PostgreSQL 16, with an empty database for tests.

```bash
cd backend
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
export TEST_DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/gem_test
pytest
ruff check .

cd ../frontend
npm ci
npm test && npm run lint && npm run typecheck
```

With the app running on demo data and `LLM_PROVIDER=mock`:

```bash
cd frontend && npm run e2e                                     # browser tests, uses Google Chrome
cd backend && python scripts/benchmark.py http://127.0.0.1:3000   # bid list speed
```

No test ever opens GeM or Apify, so tests cost nothing. The two tests of the button in `gem-bids.spec.ts` need a stand-in for Apify: run `python -m tests.fake_apify 4010` in `backend`, start the api and the worker with `APIFY_TOKEN=e2e APIFY_URL=http://127.0.0.1:4010`, and set `E2E_APIFY=1`. For the Downloads folder part of `gem-bids.spec.ts`, start the api and the worker with `DOWNLOADS_PATH` set to an empty folder and set `E2E_DOWNLOADS` to the same folder.

The alerts browser test is skipped unless mail goes to the fake server, which keeps it in a file and sends nothing on. Run `python -m tests.fake_smtp 1025 mail.txt` in `backend`, start the api and the worker with `SMTP_HOST=127.0.0.1 SMTP_PORT=1025 SMTP_SECURITY=none EMAIL_FROM=alerts@gem-e2e.in`, and set `E2E_MAIL_FILE` to the full path of that file.

After changing `models.py`: `alembic revision --autogenerate -m "what changed"`, then read the generated file.

## Rules the code relies on

- Money and quantities are decimals in the database and text in JSON. They are never floating point.
- An empty value means "not known". It is never treated as zero, "no" or a failed check.
- Times are stored in UTC and shown in IST. Dates in uploaded lists are read day first. When only the closing date is known, 23:59 is stored, and every screen and alert says the time is not known.
- Record anything holding cost, margin, floor or ceiling with `is_commercial=True`, so executives cannot see it.
- `audit_events` and `bid_versions` are append-only. The database refuses edits and deletes.
- Text from documents and lists is data. It is never followed as an instruction.
- Bid numbers must look like `GEM/2026/B/1234567`. This is assumed from public documents; change `BID_NUMBER` in `bids.py` if yours differ.
# bidding-software
