# Milestone 7: charities California bars from fundraising

**Status:** next. Part 1 can start now, because it only reads public files. Part 2 waits until
research, review and sending work (steps 3 to 5 of the [main plan](../../README.md)).

## The problem

California's Attorney General publishes a list of charities that
[may not operate or ask for donations](https://oag.ca.gov/charities/reports) in the state. Online
donation platforms
[can't collect for them](https://apcp.assembly.ca.gov/system/files/2026-04/ab-2221-irwin-apcp-analysis.pdf)
either.

Many of these charities are still running. More than half of the active ones based in California
are marked "delinquent", which means a yearly filing with the state is missing or incomplete.

That makes this list a good fit. On the IRS list, many groups have closed, and the files can't say
which. Here, a recent IRS filing shows who is still going.

## What the data shows

From the state's list of December 16, 2026 and the IRS files of December 7 to 24, 2026:

| | Charities |
|---|---:|
| On California's list | 49,637 |
| Have a tax ID the IRS still counts as active | 11,496 |
| Also filed with the IRS for a year ending December 2024 or later | 9,462 |
| Also based in California | 7,654 |
| Also marked delinquent | **4,090** |

The last row is the group to help first. Of those 4,090:

- 2,731 file the e-Postcard, and 973 file Form 990 or 990-EZ
- 927 gave a website on their last e-Postcard

Separately, 800 of the tax IDs on California's list belong to groups on course to lose their federal
status in the next 12 months. Of those, 313 are suspended, revoked or ordered to stop, and they
[hear nothing from us](../screening.md). Each of the others needs one message about both problems,
not two.

## The data

| | |
|---|---|
| File | [charities-may-not-operate.csv](https://oag.ca.gov/sites/all/files/agweb/pdfs/charities/reports/charities-may-not-operate.csv), 5 MB |
| Updated | First and third Wednesday of each month |
| Columns | Entity Status, Registration Status, Registration Number, FEIN, SOS Entity Number, FTB Entity Number, Entity Name, City, State, Zip Code, Current Issuance Date |
| Meaning | [The state's data legend](https://oag.ca.gov/system/files/media/charity-reports-data-legend.pdf) |

"Filed recently" means the group's latest e-Postcard is for tax year 2025 or later, or its tax
period on the IRS active list is 202412 or later.

Traps:

- The file starts with a byte-order mark, which hides the first column's name from a plain reader.
- About 8,000 rows have no tax ID, so they can't be matched to the IRS files.
- "Current Issuance Date" is when the registration was approved. It isn't when the charity became
  delinquent, and nothing in the file says when that was.
- The state's Registry Search Tool is live, and it wins wherever the two disagree. Check each
  charity there before drafting anything.

## How a charity gets off the list

This becomes a fixed text, like the IRS instructions. Check it against the state's
[delinquency page](https://oag.ca.gov/charities/delinquency) before using it.

- File the missing Form RRF-1 for each year, with its fee, through the state's Online Filing
  Service.
- Include a copy of the Form 990, 990-EZ or 990-PF sent to the IRS. A group that files the
  e-Postcard sends Form CT-TR-1 instead, because the state doesn't take the e-Postcard.

Left alone, "delinquent" can become "suspended" or "revoked".

Two dates to know:

- Renewals due between September 1 and November 15, 2026
  [now have until February 1, 2027](https://oag.ca.gov/charities/renewals).
- From January 1, 2028, a charity that files to fix a delinquency counts as in good standing after
  15 days, even if the state hasn't processed it yet. This comes from a
  [law firm's summary](https://www.adlercolvin.com/wp-content/themes/adlercolvin/pdf/UPDATE-New-Legislation-in-California-Addressing-Online-Charitable-Fundraising-Platforms.pdf)
  of Assembly Bill 2221, so check the law itself before quoting it.

## Part 1: find them

1. Read the list as a second source. Load only the tax ID, registration status and state.
2. Report the table above, and the number of groups on both lists. Totals only.
3. Keep a private copy of the key columns from every new version, to see who joins and who leaves.
   Without those copies, results can't be measured.
4. Test on made-up rows in the state's exact layout.

Done when the table above reproduces, allowing for newer files.

## Part 2: reach them

1. **Check the list first.** Look up 50 delinquent charities in the Registry Search Tool. Is the
   status right, and what is missing? If more than 10 are wrong, or are already waiting on the
   state, stop and rethink.
2. **Research contacts** with step 3. Start with the 973 that file Form 990 or 990-EZ, because
   those returns give a phone number and often a website.
3. **Draft and approve** with step 4. The same rule applies: a person approves every message.
4. **Measure.** Message a random half first, then compare how many from each half have left the
   list. Write the plan down before the first message goes out.

## What could go wrong

- **It can be real work to fix.** Some charities will owe several years of forms and late fees. The
  message should say so.
- **Some already know.** They may have filed and be waiting for the state.
- **Some don't mind.** A charity that no longer works in California may have let it lapse on
  purpose.
- **"Delinquent" sounds like an accusation.** The message should explain that it usually means
  missing paperwork.
- **It mustn't look official.** Nothing should suggest it comes from the Attorney General.
