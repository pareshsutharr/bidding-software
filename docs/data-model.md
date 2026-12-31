# Data model

Each phase adds the tables it uses, so no table exists without working code behind it. Every business table has `company_id`, and every query filters by it.

## Now

| Table | Holds |
|---|---|
| `login_failures` | Wrong logins by network address, kept for a day. Never the email or password typed. `wrong_code` marks those where the password was right |
| `companies`, `users`, `user_sessions` | Accounts, roles and logins. Only a hash of each session token is stored. `users.phone_secret` is the encrypted key of the phone code, and `companies.phone_code_for` says who must use one. The `companies.ai_…` columns are AI mode: the switch, the two limits, and until when and why AI is paused |
| `recovery_codes` | For logging in without the phone. Only hashes, each works once |
| `backup_reports` | What `scripts/backup.sh` reported after each run. About the whole server, so without a company |
| `bids` | The current state of each bid. Unique by company and bid number |
| `bid_versions` | A full copy of the bid at each version, with the differences. Append-only |
| `stored_files`, `bid_documents` | Original files, found by SHA-256 hash, and which bids they belong to. `kept` marks a file that is never removed: every bid PDF unless `KEEP_BID_PDFS` is off, and one that a person brought back. `removed_at` is set when a bid PDF was removed after reading; the row stays, so the same PDF is not taken in again. |
| `file_texts` | What the worker found when it looked into a file, one row per file. `scans` holds the words of each scanned page of a buyer's file, without email addresses. `dates` holds the expiry dates printed in one of our papers, each with its page and words; the rest of our papers' text is not kept. `status` is `reading`, `done` or `failed` |
| `upload_items` | Each uploaded file and its result. For a bid PDF, `result.scan` counts what was read from it, or says why it could not be read |
| `data_sources`, `sync_runs` | Bid sources, their settings, and run history with maximum and actual cost |
| `keywords` | Words to match, how to match them, and words to leave out |
| `scoring_settings` | Company profile and the points for each rule |
| `bid_scores` | Latest score, each rule's result, and which keywords matched |
| `bid_source_details` | Extra facts from each source, kept apart so they can be compared. One row per bid and source |
| `company_documents`, `company_document_versions` | Our papers, their kind, expiry and who verified them, and every file version. `bid_id` is set for a paper used by one tender only |
| `document_reads` | Each AI reading of a bid PDF: status, model, tokens, cost and the full answer. It is also the queue of the AI reader. `created_by` is empty when AI mode started it. `next_at` is when a waiting one is tried again, `started_at` when it went to Claude, which is what the limits count |
| `worker_beats` | One row, written twice a minute by the worker: when it was last seen, and which AI model it can use. The pages can run on another computer, and this tells them whether documents are being read |
| `bid_requirements`, `requirement_documents` | What a buyer asks for (from the bid PDF, or from the list that Fetch bids brings until the PDF is read), and which version of which paper a person confirmed for it |
| `letterheads`, `bid_letters` | Company letterhead, and the letter text for each bid |
| `submission_packages` | Each package version, its PDFs, and a fingerprint that shows when it is out of date |
| `catalogue_items` | Our products and their specifications. Never holds a cost |
| `bid_lines` | Each item of a bid, where it came from (`pdf`, `apify` or `manual`), the product a person confirmed for it, and the comparison as it was confirmed |
| `rate_versions` | Each proposed set of rates and the decision on it. Holds nothing about cost, so everyone may see it |
| `past_prices` | Our rate and the L1 rate of finished tenders. `bid_id` is set when the row came from the result of one of our bids, and it follows that result |
| `submissions` | One for each submitted bid: time, reference, total shown on GeM, acknowledgement file, and the package and rate version that were used. Never a GeM password or OTP |
| `bid_results` | Technical and final outcome with date, reason and order value. The bid's status says which has been reached |
| `bid_bidders` | Bidders in the published result, with price and rank as GeM shows them. Ours has `is_us` |
| `tender_stages` | GeM's stage of each submitted bid, since when, and when it was last checked. Apart from the bid's own status |
| `tracker_runs`, `tracker_checks` | Each update of the Tender Tracker, and in it one row for each bid: old and new stage, attempts, error and cost. The most a check may cost is saved before Apify is asked |
| `tracker_settings` | For each company: daily update on or off, and the spending limits of the tracker |
| `clarifications` | Questions from the buyer, their deadline, and when they were answered |
| `catalogue_costs`, `cost_settings`, `bid_costs`, `bid_line_costs` | Purchase prices, company charges, and each bid's costs, lowest and highest rate. **Managers only** |
| `price_sheets` | The two connected Google Sheets, `floor` and `ceiling`: the id in the link, the last try, the last good read, and why a try failed. **Managers only** |
| `floor_prices`, `market_prices` | What stands in those sheets now: our lowest price by product and quantity, and the L1 rate of finished bids. All rows are replaced together after a good read. No names of sellers or consignees. **Managers only** |
| `audit_events` | Every status change, edit, assignment and user change. Append-only |
| `notifications` | Alerts, one row per person. `dedupe_key` stops the same alert from being given twice |
| `alert_deliveries` | Each alert to send outside the app: channel, waiting, sent or failed, and why |
| `jobs` | The background queue |

`bid_source_details` with source `pdf` holds what was read from the bid's PDFs:

- `evidence` gives, for each fact, the file, the page, the exact words, whether those words were found in the PDF, and `by`: `scan` for the app's own reader, or the AI model.
- `more` holds every other row of the bid as label, value and page. These are shown but not used in scores.
- `terms` holds the buyer's added terms, each with its page, file and `by`. Reading a second file keeps the terms of the first.
- `boq` holds each item, with its specifications, consignee and delivery days.
- `scans` holds one entry for each file read without AI: pages, counts, warnings, and when. It is how the app knows not to read the same file again.

What the app's own reader found is never replaced by AI. AI only adds what is missing.

Values that OCR reads from a buyer's scan are worked out from `file_texts` each time and never saved here. They are shown as source `ocr`, the least trusted of all, and never count as checked. When a person uses one, it goes into the bid like a value typed by hand, with a line in the history.

A row with source `tender_iq` holds what was copied from GeM Tender IQ. Only `ocr` is trusted less.

The row of kind `apify_gem` in `data_sources` is for the button "Fetch bids". Its `config` holds the spending limits, when each keyword was last fetched, and `fetch`: the press that is running, or the last one, with the keywords still to do and how many rows are saved. Each keyword is one row in `sync_runs`, with the run's id at Apify, the most it may cost and what it did cost. That row is saved before Apify is asked, so a crash can never hide a paid run. Until the real cost is known, the maximum counts against the limits.

A row with source `apify` in the bid details holds what Apify said, from GeM's list and the bid document. The bid PDF is trusted more.

`data_sources` also keeps rows of kind `tender_iq` and `gem_site`. Neither is a source any more: the rows stay because past runs in `sync_runs` point to them. The same goes for the source `gem_list` in the bid details, from when bids came straight from GeM's list.

The row of kind `downloads_folder` says whether GeM PDFs come in from the Downloads folder, under whose name, how many came in, and what is wrong with one.

A tender marked as submitted in GeM Tender IQ has `submission_recorded_at` (when it was marked) but no row in `submissions`, because its reference, price and papers are not known. Its `bid.taken_over` entry in `audit_events` says who decided there, and when.

`bids.source_values` keeps what each source last said. A sync applies only what that source has changed, so it does not undo a manual correction.

## Planned

| Phase | Table | Holds |
|---|---|---|
| 2 | `approvals` | Gate 1 and Gate 2 recommendations and decisions |

The columns `documents_ready_at`, `catalogue_ready_at`, `rate_approved_at` and `submission_recorded_at` on `bids` already block the later workflow steps. Making a submission package sets `documents_ready_at`, and changing its documents clears it. "Catalogue match complete" sets `catalogue_ready_at`, and changing an item or its product clears it. Approving a rate sets `rate_approved_at`, and sending the bid back clears it. Recording a submission sets `submission_recorded_at`, and undoing it clears it. Moves that need facts (submitted, qualified, disqualified, won, lost) are refused by the plain move request and go through `routes/submissions.py`.

Cost tables stay separate from `bids`, `bid_lines` and `rate_versions`, so an ordinary query cannot return a cost by accident. Only the routes that need `VIEW_COSTS` read them.
