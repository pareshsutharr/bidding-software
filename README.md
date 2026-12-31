# GeM Bid Management

An internal app for finding, preparing and tracking bids on GeM. **The app prepares bids. A person always submits on GeM and enters the OTP.** It never asks for a GeM password or OTP.

The app does the routine work: it fetches the bids, reads the PDFs, scores them, finds the matching company papers and puts the PDFs together. People decide: is this bid for us, are these papers right, what is our price.

One button fetches the open bids on GeM for your keywords, through the paid service Apify (see "Fetch bids" below). You can also download bid PDFs from GeM yourself, without a login, and the app reads every page. Lists in CSV or Excel and bids typed by hand work too. Demo bids are invented and marked "Mock". Turn off "Mock bids" in Settings, Fetching bids to hide them everywhere; nothing is deleted.

## Start it

You need Docker Desktop. From this folder:

```bash
docker compose up --build
```

Open http://localhost:3000. The first start takes a few minutes to build and create 10,000 mock bids.

| Demo login | Can do |
|---|---|
| `executive@example.com` | Prepare bids: accept, papers, products, price, submission |
| `manager@example.com` | All of that, plus approve, reject, send back, and see costs and margins |
| `admin@example.com` | People and settings only |

The password for all of them is `demo-password-123`. If port 3000 is busy, use `WEB_PORT=3100 docker compose up`. If the browser ever shows "HTTP ERROR 431", it holds too many cookies of other projects on `localhost`: open http://127.0.0.1:3000 instead, or delete the site data of `localhost`.

## How a bid goes through the app

**Home** shows what to do next, the closest deadline first. Every bid shows one next step and one button.

| Step | The app does | You do |
|---|---|---|
| **Find** | Fetches the bids, reads each one, gives it a score and puts bids for your own products first | Press **Accept** or **Not for us** |
| **1. Check** | Shows the main facts and what does not fit | A manager approves or rejects. When a manager presses Accept, that is the approval |
| **2. Papers** | Lists every paper the buyer wants, finds the matching ones among yours, and makes the PDFs when all are settled | Look at the papers it found and confirm them with one button. Upload what is missing |
| **3. Price** | Lists the items the buyer wants and works out the total, for managers also the margin | Say that you supply the items exactly as asked, or choose your product. Enter the price. A manager approves it, or saves and approves in one press |
| **4. Submit** | Has the PDFs, products and prices ready to copy | Submit on GeM yourself, then record the time, reference and total |
| **5. Result** | Keeps the questions, ranks and dates, and learns the prices | Enter what GeM shows |

Every step, with its person, time and reason, is under **History** on the bid, and nobody can change it. Less common things, such as editing, sending back a step or cancelling, are under **More**.

The rules are enforced on the server: three roles (a person can hold several), account lock after repeated failures, and approval again when a material term changes after approval. Not built: alerts by WhatsApp, and other connections.

## Finding and scoring bids

1. **Settings, Keywords**: add the products you sell. Choose "Contains" or "Exact word", and list words to leave out.
2. **Settings, Company profile and scoring**: what you sell and where you deliver. An admin enters it, and sets how many of the 100 points each rule is worth. The page shows every rule for every bid. "Needs info" means a value is missing. It gives no points, but is not a failed check. "Partly" on Product category means only some of the items are our products: 5 of 20 items earn a quarter of the points, so bids for our own products come before long mixed lists.
3. **Find bids, New bids**: open bids nobody has decided on. Those with only our products come first, marked "Only our products", then the best score, with the reason each one matched.
4. **Find bids, Not for us**: bids you said no to, which can be brought back, and reverse auctions (`GEM/2026/R/...`).
5. **My bids**: every accepted bid, how far it is, and what it needs now. "Submitted and results" has the ones that are with the buyer or finished.

Scores are plain rules, not AI. They update within a minute when a bid, keyword or rule changes.

### Copied from GeM Tender IQ

`backend/app/tender_iq.py` copies the keywords and bids of the app used before this one. What to expect:

- A bid rejected there is under Find bids, Not for us, with its reason if one was typed. It can be brought back as usual.
- A bid marked as submitted there is under My bids, Submitted and results. That app kept no GeM reference, price or acknowledgement, so the Submit step says they are not known. The result can be recorded.
- The History of each bid says who decided there, and when. Reports count those steps on those days.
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

Press **Fetch bids** on Home or on Find bids, then **Start fetching**. The app goes through all your active keywords, one after the other. For each new bid it saves the details and what the bid document says, and gives it a score. New bids appear in the list while it runs. You can close the window, stop at any time, and start again later.

GeM closes the connection on programs like ours, so the app does not contact GeM itself. It uses **Apify**, with the tool [automatic/gem-tenders-scraper](https://apify.com/automatic/gem-tenders-scraper). This is an unofficial, paid service of somebody else. **It is not a GeM API**, and it can stop working when GeM changes its site. It reads GeM's public pages through Indian home-internet addresses. GeM's website policy asks for written permission to reproduce its content, so make sure that GeM's agreement covers this.

### Set it up (once)

1. Open Apify Console, Settings, API & Integrations, and copy your API token.
2. Put it in `.env`, after `APIFY_TOKEN=`.
3. Run `docker compose up -d`.

### What it costs

Apify takes $0.005 for each keyword, and $0.004 for each new bid with its document (prices of 28 Dec 2026). 200 new bids cost about $0.85. Apify remembers what each keyword brought before, so a later fetch costs only for new and changed bids.

An admin sets the most that may be spent in a day and in a month under Settings, Fetching bids ($1.00 and $5.00 at first). What is left is shared between the active keywords, so that the first one cannot use up everything, and each run gets its part as its maximum. When a limit is reached, fetching stops and says so. The same page shows the last runs with their cost, and has a switch to turn fetching off.

### Good to know

- Nothing is fetched until a person presses Start fetching. An admin can turn on **Fetch bids every morning at 8:00** under Settings, Fetching bids. It is off at first and keeps to the same limits. If this computer is off at 8:00, it is done when the app runs again that day. It counts as started by the admin who turned it on.
- A keyword is fetched once in 15 minutes at most, and brings 750 bids at a time at most. The window says when there may be more.
- If GeM refuses Apify, fetching stops at once, the window says why, and the admins are told. It never tries again by itself.
- If the internet is gone for a while, the app goes on with the same run later. It never pays twice for one.
- A bid is saved once, by its number. For a bid that is already here, only blank fields are filled in, and a new closing time is taken over. The bid PDF is trusted more than Apify: if they differ, the Check step shows both.
- Reverse auctions, and the words that a keyword leaves out, are left out. When you remove a word from "Leave out", the next fetch gets all bids of that keyword again, which costs a little more.
- A bid is never marked as cancelled because a fetch did not find it.
- The PDF itself does not come with it. Only the PDF has the specifications of each item, the delivery places and the buyer's own terms. Your browser gets it at the same time, see the next part.

### The PDFs come at the same time

Press **Start fetching** in Chrome on the computer that runs the app, with the Downloads folder connected (see below). While Apify brings the bids, your own browser downloads their PDFs from GeM, one after the other, and the app reads each one within seconds, scanned pages by OCR. Bids you work on come first, then the best ones.

- If Chrome asks to download several files, press **Allow**. Chrome asks this once.
- Keep the tab of the app open, and go on working in it. While that tab is in sight, the computer does not go to sleep by itself. 100 PDFs take about 10 minutes. They go on after the last bid was fetched.
- Bids that are still without their PDF are shown on Home and Find bids, with the button **Read all PDFs**. It gets only the PDFs and costs nothing, for example after you closed the tab.
- Only your own browser asks GeM, and only after you press a button. It asks for the next PDF when the last one is in the app, and does not log in to GeM.
- If GeM does not send a PDF, for example because it shows a check for robots, everything stops after that one. **Go on** then uses a small window, so that you can see what GeM shows. The app never tries to get around it.
- It also stops when no PDF reaches the app, for example because this is another computer. "Fetch bids" then leaves the PDFs out in that browser, until "Read all PDFs" works there. A PDF that did not come is tried once more.
- Closed bids, bids you said no to, and bids typed in by hand are left out.
- Each PDF is stored in the app, so you can delete the ones in your Downloads folder once they are read.
- Run the app with the worker on **one** computer only when the database is at Supabase. A second worker, above all with an older version, does the same work twice, uses up the few connections that Supabase allows, and follows its own settings.

### By hand, without Apify

On GeM, search the keyword and press the number of each bid you want. Its PDF downloads. Add it under **Find bids, Upload files**, up to 100 at a time, or let it come in by itself from the Downloads folder (see below). The app then reads the whole PDF.

### The app keeps every PDF

Every bid PDF is stored in the app, with everything read from it. Open it on the Check step of the bid with **Open**, also from another computer. A bid PDF is about 0.15 MB, so 1,000 of them take about 150 MB.

- A PDF that an earlier version of the app removed comes back by itself while it is still in the Downloads folder. Otherwise add it again on the Check step.
- When a new version of the app can read better, it reads the stored PDFs of open bids again by itself, whenever it has nothing else to do. What you entered or confirmed stays.
- To save space, set `KEEP_BID_PDFS=false` in `.env` and run `docker compose up -d`. The app then removes its copy of a new PDF about half a minute after everything in it was read without problems, and keeps the details with their page numbers and exact words. A PDF that a person has to look at stays, and so does each PDF that came in before.
- Company papers, letterhead, packages and acknowledgements are never removed.

### What is read

What is read and saved, without AI and at no cost: dates, buyer, quantity, estimated value, turnover and experience, EMD and ePBG, preferences, pre-bid meeting, each item with its specifications, consignees and delivery days, the papers to give, the buyer's added terms, links, and every other row of the bid. A 34-page bid takes about a second.

- Each value shows its page. Main facts also show the exact words, so you can check them.
- Only blank fields are filled in. If the PDF says something else than the bid here, both are shown.
- The same PDF is read once. A PDF of another bid is refused on a bid's own page.
- When the buyer added terms in a separate file, the Check step says so and links to it on GeM. Download it and add it there. "Read with AI" can read it.
- Email addresses in the text are left out.
- A PDF with text that GeM did not make is filed, but not read. The Upload files page says so. Use "Read with AI", or type the details in.
- Scanned pages (pictures of a page) are read by OCR, see below. A scan always asks you to check its bid number.
- "Also read each PDF with AI" is off. It costs about $0.20 for a short bid and can find special conditions in the text of the terms. It adds to what was read and never replaces it. See [AI mode](#ai-mode) to let AI do this by itself.

The reader was checked by hand on two real bids for goods, and in December 2026 on 547 real bids, 14 of them for services. In every one the item list was found, and where GeM prints a total quantity, the items add up to it. Bids for one make only (PAC) show the make and model with each item. GeM prints no total quantity on a bid for services, so it stays "Not known" there. If the app does not recognise the layout, it says so and takes no values from the file.

### Scans and OCR

Tesseract, a free program inside the worker, turns pictures of pages into words. It reads English and Hindi, takes a few seconds for a page, costs nothing and sends nothing out. The page itself always stays the proof: OCR can misread words and numbers, so nothing it finds is used before a person says yes.

- **Our papers:** the app looks for the expiry date in every paper, by OCR where a page is a scan. The Documents page shows the date, the page and the words around it, and you press "Valid until …" if it is right. Where no date is printed, it says so. "Answer for all" lists those papers, so you can say which of them do not expire.
- **Files from buyers:** the words of scanned pages are shown on the Check step under the bid's PDF. A value found behind one of GeM's own labels, such as EMD, is marked "Read by OCR, please check" and has a button to use it. Lines such as "Seat width: 450 mm" are offered on the Price step as specifications, for you to correct first.
- A page that OCR could not read well is marked. A file is tried three times and then says that it could not be read.
- A bid PDF with scanned pages is kept, so the page can be compared with the words.
- OCR reads print. It cannot read handwriting or stamps reliably.

### PDFs from the Downloads folder

This works on the computer you browse on.

1. Add `compose.downloads.yaml` to `COMPOSE_FILE` in `.env`, for example `COMPOSE_FILE=compose.yaml:compose.downloads.yaml`, and run `docker compose up -d`. If the Mac asks whether Docker may read the Downloads folder, allow it.
2. Open **Find bids, Upload files** and turn on **Also take bid PDFs from the Downloads folder of this computer**. The PDFs come in under the name of the person who turned it on.

- A new PDF comes in within seconds, also when the app is not open in the browser. PDFs that were already there come in too. The app opens only files named `GeM-Bidding-<number>.pdf`.
- The folder is connected for reading only. Files are copied, never moved, changed or deleted.
- The same PDF comes in once, even when you download it twice.
- It works while Docker and the app are running on this computer. Do not use it on a server.
- Another folder: set `GEM_DOWNLOADS_DIR` in `.env`.

## Papers

1. **Documents, Our papers**: add your company papers once, many at a time. The app suggests the kind from the file name. Enter each expiry date and say that you checked it. A new copy keeps the old file, and must be checked again.
2. **The Papers step of a bid**: every paper the buyer asks for, with the one of yours that seems to fit. The list comes with "Fetch bids", so it is there before the PDF is; reading the PDF adds the page of each one. A paper named after the bid's own product comes first, so name them like "Past Performance - Towel". A person confirms them, all at once or one by one. A paper must be valid until the bid closes.
3. **Letter for the buyer's added terms (ATC)**: a draft on your letterhead (Settings, Letterhead). It is never signed by the app. Print, sign and upload it.
4. **The finished PDFs**: when the last paper is settled, the app makes one PDF for each section, and a ZIP. When a paper changes later, they are marked out of date.
5. **Documents, Missing papers**: everything that is still missing, for all bids together.

### AI mode

This is optional. Bid PDFs from GeM are read by the app itself without it, at no cost.

Put `ANTHROPIC_API_KEY` in `.env` on the computer where the worker runs, and restart. Then an admin turns on **Settings, AI mode**. From then on nobody has to press anything. AI reads by itself:

- the PDFs of every bid you accept, for special conditions and papers that are easy to miss,
- files that the app cannot read itself, such as a buyer's own file or a scan.

It does this once for each file, the closest deadline first, until the papers of the bid are finished. AI mode only reads. It never accepts a bid, confirms a paper or a product, sets a price or submits anything.

With AI mode off, AI reads a PDF only when a person asks: with "Read with AI" on a bid, or by ticking "Also read each PDF with AI" on the Upload files page.

**Limits.** The same page sets how many readings a day (50) and how many US dollars a month (20) at most. They count for all readings, also those a person asks for. A short bid costs about $0.20 with Claude Opus 5.6.

**When a document has to wait,** it is not refused. The Home page, the bid and Settings, AI mode say why, and it starts by itself:

| Why | When it goes on |
|---|---|
| Today's readings are used up | At midnight, or when an admin raises the limit |
| The money for this month is used up | On the 1st, or when an admin raises the limit |
| The Claude account has no credit, or the key is not accepted | Tried again every hour, or at once with "Try now" |
| No internet, or too many requests | Tried again after 5 minutes |
| Claude has a problem of its own | That document is tried again after 5, 10, 20, 40 and 80 minutes. The others go on |
| The computer with the worker is off or asleep | As soon as it is on again. Then new uploads and "Fetch bids" wait too |

A document that Claude cannot read, for example because it is too long, says so and is not tried again unless you press "Read with AI".

- From AI, only values whose words were found in the PDF fill blank fields. Anything else is shown for you to check, and is not used.
- The bid PDF is sent to Anthropic, which keeps it for 30 days for this model. Company papers are never sent.
- If Claude Opus 5.6 declines a document, Anthropic may answer with another Claude model. The model that answered is recorded.
- `LLM_PROVIDER=mock` uses an invented reader for tests. It is refused when `ENVIRONMENT=production`.

## Products and prices

1. **Products & prices, Products**: optional, but it saves typing. Import your products from CSV or Excel ("Empty sheet" gives the headings), or add them one by one. A column with any other heading is read as a specification. One that looks like a price is refused, because everyone can see specifications. Rows are matched by code. Only a manager's file can set purchase prices.
2. **The items of a bid**, on its Price step: they come by themselves, from the bid PDF or else from what Fetch bids brought. Fetch bids has no specifications, so the page links to the PDF on GeM. When you add the PDF later, its list takes the place of the fetched one, unless somebody already worked on it. If you supply them exactly as the buyer asks, one press confirms them all. If you offer something different, choose your product and check the comparison line by line. When the app is not sure it says "Not known", never "Meets". A difference needs a note and stays visible.
3. **Our price**: for one unit of each item, with GST. Past L1 rates give a range only when there are at least 5 for similar items, in 1/4 to 4 times the quantity, from the last 3 years.
4. **Price database** (managers only): see below. It helps to fill the lowest and highest rate.
5. **Our costs** (managers only): costs of one unit without GST, the lowest and highest rate, and the margin. They are optional. An empty cost is never counted as zero: the page lists what is missing.
6. **Approval**: managers only. A rate outside the limits needs a reason, which only managers can see. Approval moves the bid to Ready to submit. If a product or item changes, the price must be entered again.
7. **Reverse auction sheet**: each step down to the lowest rate, with its margin. It is for reading only. The app never bids.

For the margin, a manager must first fill in Products & prices, Company charges. There are no preset values. Check GeM's current charges yourself.

### Price database

Two Google Sheets of the company help with the price: database 1 holds the lowest price we want (floor), database 2 what finished GeM bids were won at (ceiling). A manager connects them in Settings, Price database, by pasting the link.

- **Sharing**: in Google Sheets press Share and choose "Anyone with the link" as Viewer. The app has no Google login. Anyone who has the link can read the prices, so pass it on with care.
- **Reading**: the worker reads both sheets every hour, and "Read again now" reads at once. The app never writes to them. "Connected" is shown only when the prices were really read. When a read fails, the page says why, and the prices from the last good read stay.
- **Floor sheet**: any tab with the headings "Product Name", "Specification" and "Floor Price" in one row, and below them the names of the specifications and the quantities, such as `0-300` or `1000+`. A size without a unit is in inches. Prices include GST.
- **Ceiling sheet**: any tab with the headings "Bid Number", "Quantity" and "Per Unit L1 Rate (INR)". Rows without a rate are not finished and are passed over. The same result counts once. A row where rate × quantity is not the total is left out and counted. Names of sellers and consignees are not taken over.
- **On the Price step** each item shows the floor prices that fit, by kind, size, weight, GSM, colour and quantity. When several fit, a person chooses. The ceiling price is the middle (median) L1 rate of finished bids of the same category from the last 3 years, and also of the same size, brand rule and quantity (1/4 to 4 times) as long as at least 5 are left. The list shows them. Nothing that fits: "not found". No price is filled in without a press, and every one can be changed.
- The "Small Buffer" of the floor sheet is shown as a reminder and not added. The "knowledge Buffer" is not used.

How the margin is worked out, for the whole bid: rates without GST, less cost of items, overhead (% of items), finance (EMD and ePBG, for the days they are held, at the yearly rate) and the GeM charge (% of the total with GST, after the free limit and up to the maximum).

## Submission and results

1. **The Submit step**: a checklist, the PDFs to upload, the products and approved prices, and the closing time. You submit on GeM yourself. Then record the time, GeM's reference and the total shown there, and upload the acknowledgement. A total that is not the approved one needs a note, and managers are told.
2. **After the deadline**: a bid that was submitted in time but recorded late shows as Missed. Open its Submit step and record it. A time after the closing time is refused, so correct the closing time first if GeM extended the bid.
3. **The Result step**: questions from the buyer with their deadlines, the technical result, the bidders with prices and ranks, then won or lost. A person always chooses the result. The app only warns when it does not fit the ranks, because the bid's own terms can decide otherwise.
4. **Corrections**: anyone who works on bids can correct a submission record, with a reason. Only a manager can undo a submission or a result. The history keeps the old values.
5. **My bids, Submitted and results**: all bids that are ready, waiting for a result or finished. Home lists what is due in the next 7 days.
6. **Reports**: from found to won, win rate by category and buyer, why bids were lost or disqualified, average gap to L1, and workload. A win rate needs at least 5 results.

A finished bid also goes into Past prices, but only with rates that are certain. For one item, that is the total divided by the quantity. For several items only our own rates are saved, and only if our final total is the approved total. Mock bids are never added.

## Tender Tracker

**My bids, Tender Tracker** shows where every bid you took part in stands on GeM: Preparing, Submitted, Awaiting Evaluation, Technical Stage, Financial Stage, Order Awarded. Press a count to see only those bids. Total Participated counts bids with a recorded submission. Cancelled bids are shown apart, and a bid that closed without a submission leaves the page.

- The worker asks GeM's public list, through the same Apify account as Fetch bids, about each submitted bid from its closing time until its order is awarded. It does so every day at 9:00, or later that day if the computer was off. **Update Status** does it at once, for people who work on bids.
- One check costs about $0.006 (December 2026). An admin sets the most for a day and a month ($1.00 and $5.00 at first) under **Update log**, apart from the limits of Fetch bids, and can turn the daily update off there.
- A check that fails is tried up to 3 times. Whatever could not be checked is in the Update log, and the admins get an alert. The stage from before stays.
- The page never changes the bid itself. GeM's list does not say who won, so a person still records the result.
- When a bid goes on as a reverse auction that is not evaluated yet, it is shown under Financial Stage.

## Alerts

Every alert is shown under the bell. If email is set up, it is also sent to the person's login address.

| Alert | Who gets it |
|---|---|
| New bid with a high score. Many found together are one alert | Everyone who prepares bids |
| A bid or a price waits for approval | Managers |
| A bid closes in 72, 24 or 6 hours, or was missed | Its owner, and managers if it waits for approval. Everyone who prepares bids if it has no owner |
| A bid changed | Its owner, and managers if it needs approval again |
| The buyer asked a question, and 72, 24 and 6 hours before the answer is due, and when it is late | The owner and managers |
| A company document expires in 30 or 7 days, or has expired | Everyone who prepares bids |
| A rate decision, submission or result | The owner and managers |
| A backup failed, or none came for 48 hours | Admins |
| The right password was entered with wrong phone codes | That person and the admins |
| A recovery code was used, or an admin changed someone's password or phone code | That person |

Nobody is told about a step they took themselves. Each person turns emails on or off by kind under Settings, My alerts. Alerts that wait together go out as one email. No alert contains a cost, margin or limit. Mock bids and demo logins (`@example.com`) are never emailed.

### Setting up email

1. Get the outgoing mail (SMTP) details from your email provider. Many need an "app password" instead of your normal one.
2. Fill in `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USERNAME`, `SMTP_PASSWORD` and `EMAIL_FROM` in `.env`. Set `APP_URL` to the address people open the app at, because the links in emails use it.
3. Run `docker compose up -d`, then use Settings, Email, "Send me a test email".

An email that fails is tried 5 times. After that, Settings, Email shows who did not get it and why. If the worker stops in the middle of sending, an email can arrive twice.

To add WhatsApp or another way, write a class like `EmailChannel` in `backend/app/channels.py` and add it to `CHANNELS`. The My alerts page then shows it by itself.

## Phone code at login

A second step after the password: a 6-digit code from an authenticator app such as Google Authenticator or Microsoft Authenticator. It is free and needs no SMS. It protects this app only and is **not** the OTP from GeM.

- **Turn it on:** Settings, Phone code. Scan the QR code, enter the first code, and save the 8 recovery codes.
- **Make it a must:** Settings, People, "Who must use a phone code at login". The admin's own must be on first.
- **Lost the phone:** log in with a recovery code, or ask an admin to turn it off under Settings, People, Edit. For the only admin, see [docs/server-setup.md](docs/server-setup.md).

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
| `backend/app/flow.py` | What each bid needs next, the one-press Accept, and what the app does by itself |
| `backend/app/permissions.py` | What each role can do |
| `backend/app/bids.py` | Creating bids, versions, and what counts as a material change |
| `backend/app/sources/` | The `BidSource` interface and its adapters |
| `backend/app/tender_iq.py` | The one-time copy of keywords and tenders from GeM Tender IQ |
| `backend/app/scoring.py` | Keyword matching and every scoring rule |
| `backend/app/details.py` | Extra bid facts, compared between sources |
| `backend/app/apify.py`, `routes/gem.py` | The button "Fetch bids": one run for each keyword, the spending limits, never paying twice |
| `backend/app/sources/apify_gem.py` | The calls to Apify, and what each field of its answer means |
| `backend/app/tracker.py`, `sources/gem_stage.py`, `routes/tracker.py` | Tender Tracker: asking for the stage of each submitted bid, the limits and the log |
| `backend/app/downloads.py`, `compose.downloads.yaml` | Taking in GeM PDFs from this computer's Downloads folder |
| `backend/app/bid_pdfs.py`, `frontend/src/lib/pdf-run.ts`, `pdf-place.ts` | The PDFs of the bids: which ones are missing, and the browser downloading one after the other |
| `backend/app/gem_pdf.py` | Reading a whole GeM bid PDF without AI, from the rows and cells GeM draws |
| `backend/app/reading.py`, `llm.py` | Asking Claude about a bid PDF, and checking every value against the PDF |
| `backend/app/ai_reader.py` | AI mode: what AI reads by itself, the limits, and what waits and why |
| `backend/app/doctypes.py`, `documents.py` | Kinds of document, matching them to requirements, making packages |
| `backend/app/catalogue.py` | Comparing our product with what the buyer asks, and suggesting products |
| `backend/app/pricing.py` | Margin, auction steps and past price range |
| `backend/app/google_sheets.py`, `price_sheets.py`, `price_help.py` | Getting the two price sheets, reading them, and finding the prices for an item |
| `backend/app/results.py` | Ranks, gap to L1, reasons, and what a result adds to past prices |
| `backend/app/alerts.py`, `channels.py` | Who is told what and when, and the ways to send it outside the app |
| `backend/app/security.py`, `phone_code.py` | Login, limits on wrong attempts, and the phone code |
| `backend/app/backups.py` | What the backup script reports, and the warning |
| `backend/app/ingestion.py`, `jobs.py`, `worker.py` | Reading files and sources, the job queue, schedules |
| `compose.prod.yaml`, `Caddyfile`, `scripts/` | Running on a server, backup and restore |
| `compose.supabase.yaml`, `scripts/move-to-supabase.sh` | The database at Supabase |
| `docs/data-model.md` | Tables now, and tables planned for later phases |

## Develop and test

Needs Python 3.12, Node 24 and PostgreSQL 16, with an empty database for tests. With Tesseract installed (`tesseract` with the languages `eng` and `hin`), three more tests read real pictures, and the worker can read scans. Without it those tests are skipped.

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

`frontend/e2e/app.ts` holds what the browser tests share. With the app running on demo data and `LLM_PROVIDER=mock`:

```bash
cd frontend && npm run e2e                                     # browser tests, uses Google Chrome
cd backend && python scripts/benchmark.py http://127.0.0.1:3000   # bid list speed
```

No test ever opens GeM, Apify or Google, so tests cost nothing. The two tests of the button in `gem-bids.spec.ts` need a stand-in for Apify: run `python -m tests.fake_apify 4010` in `backend`, start the api and the worker with `APIFY_TOKEN=e2e APIFY_URL=http://127.0.0.1:4010`, and set `E2E_APIFY=1`. The test of Update Status in `tracker.spec.ts` needs the same, and says at its top which bids it needs. In the same way `price-database.spec.ts` needs a stand-in for Google: `python -m tests.fake_sheets 4020`, the api started with `GOOGLE_SHEETS_URL=http://127.0.0.1:4020`, and `E2E_SHEETS=1`. For the Downloads folder part of `gem-bids.spec.ts`, start the api and the worker with `DOWNLOADS_PATH` set to an empty folder and set `E2E_DOWNLOADS` to the same folder. The test of the PDFs needs both, and answers in place of GeM. The test browser cannot reach GeM at all. Run `ai-mode.spec.ts` and `phone-code.spec.ts` when no other browser test is running, for they change a rule of the whole company for a moment.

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
