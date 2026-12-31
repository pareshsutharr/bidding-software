# Security

The phone code and the backup warning were added after this check, with their own tests. Everything else was checked on 28 December 2026: a review of the code by a second, independent AI reviewer, automatic tests of every API address, a scan of all libraries for known weaknesses, and a trial of the server setup on one computer. It was not tested by an outside security company.

## What protects the data

| Risk | Protection |
|---|---|
| Someone without a login | Every API address except login, logout and the health check refuses them. A test goes through the full list, so a new address cannot be forgotten |
| Guessing passwords | Passwords have 12 characters or more and are stored only as Argon2 hashes. 5 wrong tries block an account for 15 minutes for that network, 20 block the network, and 50 from anywhere block the account. A block is in the Activity Log |
| A stolen password | Each person can turn on a code from an authenticator app on their phone, and an admin can make it a must. A code works once and for about a minute. 5 wrong codes lock the login and warn the person and the admins, and 20 in a day stop the codes for that login. The key is stored encrypted, the recovery codes only as hashes |
| A stolen session | The cookie cannot be read by scripts, is sent only over HTTPS on a server, and ends after 12 hours. A new password or phone ends all other sessions, and changing either needs the password and the phone code |
| An executive or admin seeing costs | Costs, limits and margins are in separate tables, and only addresses that need the cost permission read them. A test searches the answers an executive gets for those values |
| Another company's data | Every address that names a thing also checks the company. A test tries them all |
| Dangerous uploads | The type is decided from the content. Size, pages, rows, columns and picture size are limited. Only PDF, JPG and PNG open in the browser |
| Instructions hidden in a PDF | The AI reader has no tools. Its values must be found in the PDF, and only fill empty fields |
| Another site acting for a logged-in user | Changes need a header that other sites cannot send. Browser rules stop outside scripts and framing |
| Changing history | The database refuses edits and deletes in the history |
| The server | Only ports 80 and 443 are published. The database has no outside port. The app runs without special rights. Weak settings and demo passwords stop the start |

Secrets are only in `.env`. The app never asks for a GeM password or OTP.

## Found and fixed in this check

| Found | Effect before the fix |
|---|---|
| A tiny Excel file could claim billions of rows | It could block the app or stop alerts for hours |
| A price column with an unknown heading, such as "Purchase Price (Rs)", became a product specification | Executives could have seen purchase prices |
| Large requests were read before the login check | Anyone could have used up the memory |
| A huge picture, or many large papers in one section | Making a package could stop the app |
| A crafted login link could lead to another site after login | Useful for stealing passwords |
| A bid could stay "documents ready" if an AI reading added papers at the same moment | A missing paper would show only at the last check |
| An odd digit such as "30²" in a PDF | Scoring and new-tender alerts stopped |
| Two admins removing each other at the same moment | No admin would be left |
| Gaps in the history numbers | Showed an executive that a hidden approval note exists |
| Wrong passwords locked the account for everyone | An outsider could keep the owner out |
| Database errors printed values | Password hashes or costs could reach the server log |
| A file link worked without a login for 5 minutes | Anyone who got the link could open the file |
| Very long PDFs were read before the page limit | Could use up the memory |
| Uploads over 10 MB hung and failed | Not a security problem, but found in the trial |

## What is not covered

- **The phone code is off until someone turns it on.** Without it, a stolen password is enough to get in. Make it a must under Settings, People.
- **The phone code does not stop a fake login page.** Someone who types the password and the code into a copy of this site gives both away. Always check the address in the browser.
- **An admin can turn off someone's phone code and set a new password**, and could then log in as that person. Both are in the Activity Log, and the person is told in the app. Give the Admin role to few people.
- **Uploads are not scanned for viruses.** A file from a stranger is as risky as an email attachment.
- **The app cannot see whether a copy of the backups exists in another place**, or whether a backup can be restored. It warns only when a backup fails or none comes. See the monthly checks in `server-setup.md`.
- **Files and the database are not encrypted by the app.** Use a provider that encrypts disks, and protect the backups.
- **With the database at Supabase, all bids, prices and user names are stored there**, on servers of a US company in the region you choose. Use a strong Supabase login with two steps, because whoever has it can read everything. Uploaded files stay with the app.
- **Bid PDFs go to Anthropic** only when someone presses "Read with AI", ticks "Also read each PDF with AI" on the Upload files page, or when an admin turned on AI mode. All three are off by default. With AI mode on, the PDFs of every accepted bid go there, and files that the app cannot read itself. The normal reading of a GeM PDF happens on your own server and sends nothing out. Company papers never go to Anthropic.
- **AI mode spends money without a person.** An admin sets how many readings a day and how many US dollars a month at most. The money limit is checked before each reading, from our own estimate, so the last one can go a little over it. Set a limit in the Claude Console too.
- **OCR runs in the background worker** with Tesseract, on the same computer, and sends nothing out. Each page has a time limit, and a file with more than 200 scanned pages is not read. The words are shown as plain text and never followed as an instruction. From our own papers only the lines with an expiry date are kept.
- **The Downloads folder** is connected only when you add `compose.downloads.yaml`, only to the background worker, and only for reading. The worker could read other files there, but its code opens only files named like a GeM bid PDF. Links to other files are skipped.
- **The bid PDFs are downloaded by the person's own browser**, after a press of "Start fetching" or "Read all PDFs". The app only gives it the addresses of bid documents on `bidplus.gem.gov.in`, and nothing else is let through. This happens in a frame that is out of sight and may only download: a page in it can run no script and cannot reach the app. For this, the pages may hold frames of `gem.gov.in` and of no other site. GeM is not told which site sent the browser. It waits for each PDF, and stops when GeM sends something else.
- **The price database reads two Google Sheets** that are shared as "Anyone with the link". Whoever has a link can read your lowest prices, so the app shows it to managers only and keeps it out of the log. To shut out somebody who has it, stop sharing the sheet, make a copy, and connect the copy. The app asks only `docs.google.com`, and the `googleusercontent.com` address Google sends it to for the file, whatever link is pasted. Size and time are limited, and cells are only shown, never followed as an instruction.
- **"Fetch bids" uses Apify**, a company in the Czech Republic, and there an unofficial tool that somebody else wrote. Apify gets your active keywords, one by one, and nothing else about your company or your bids. This server never contacts GeM itself, and never logs in there. Apify's tool reads GeM's public pages through Indian home-internet addresses.
- **The Apify token** is only in `.env` and in the memory of the server. It is never sent to the browser or written to a log. Whoever has it can spend your Apify credit. If it gets out, make a new one in Apify Console. The app's daily and monthly limits protect against surprises in the app, not against a stolen token, so set a limit in Apify too.
- **What Apify sends is not trusted.** Every value is checked, links to other sites are dropped, and text is only shown, never followed as an instruction. The tool also offers names and email addresses of buyers: the app does not ask for them, and removes email addresses from other text.
- **Every bid PDF is kept**, with the names, phone numbers and email addresses that are printed in it. With `KEEP_BID_PDFS=false`, a new one is removed once it was read without problems, but older backups may still have it. The details read from it leave out email addresses, but a consignee's name and address stay, as GeM publishes them.
- A manager can write a cost into a note or a reason that everyone can read. The app cannot notice that.
- Pillow 13.0.0, used for pictures, has a known weakness (CVE-2026-137940) without a fix yet. It is in a function this app does not use.

## Reporting and repeating

After changing the code, run the tests and:

```bash
pip install pip-audit && pip-audit -r backend/requirements.txt
cd frontend && npm audit
```
