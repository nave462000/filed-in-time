# The data and the rule

Everything comes from public files. `filed-in-time fetch` downloads them into `data/`, which git
ignores, and keeps each version in a folder named for the day it was published.

## Files

| File | What it holds | Columns used |
|---|---|---|
| [e-Postcards](https://www.irs.gov/charities-non-profits/tax-exempt-organization-search-bulk-data-downloads) | The latest Form 990-N of every group that has ever filed one | EIN, tax year, terminated flag, tax period end |
| [Automatic revocations](https://www.irs.gov/charities-non-profits/tax-exempt-organization-search-bulk-data-downloads) | Every automatic loss of status since 2010 | EIN, revocation date, reinstatement date |
| [Active list](https://www.irs.gov/charities-non-profits/exempt-organizations-business-master-file-extract-eo-bmf) (EO Business Master File) | Every nonprofit the IRS counts as active, in four regional files | EIN, state, group number, affiliation, filing code, tax period, ruling date |
| [Archived active list](https://nccsdata.s3.us-east-1.amazonaws.com/raw/bmf/2026-01-BMF.csv) | The same list as it stood in January 2026, kept by the Urban Institute's National Center for Charitable Statistics | Same as above |

`filed-in-time pace` also reads that archive's lists for other months, without keeping a copy.

Five more files say [who we don't write to](screening.md): two from California, and three lists of
organizations that the federal government has sanctioned or barred. They go in `data/lists/`.

If one file can't be had, `fetch` still gets the others and then says which one is missing. It also
turns a file down if it has no date, is older than the copy that's here already, or is less than
half as big. Then the owner decides.

The first and third also hold officers' names and home addresses. The readers in
[`irs.py`](../src/filed_in_time/irs.py) never load those columns, and the tests plant marked
names and addresses in the made-up files to check that none gets out.

## Who counts as at risk

Let E be the end of the last tax year a group filed for. If it files nothing more, its third
missed deadline is the 15th day of the fifth month after the tax year that ends three years after
E. For E = December 31, 2023 that's May 15, 2027, a Saturday, so the form is due Monday, May 17.

A group is at risk if that deadline falls in the next 12 months and all of these hold:

- it's on the active list
- its filing code is 01 (Form 990 or 990-EZ) or 02 (Form 990-N)
- its last e-Postcard didn't say it had closed
- the active list doesn't show a later return than its last e-Postcard

## Traps in the files

- **Two versions of each deadline.** The revocation list always shows the 15th, even on a weekend
  ([IRS notice](https://www.irs.gov/charities-non-profits/automatic-revocation-of-exemption-list-notice-regarding-effective-date-of-revocation)).
  The code matches files on the listed date and tells people the real one.
- **Holidays move deadlines too.** February 15, 2027 is Presidents' Day, so the 626 groups with
  that deadline have until February 16.
- **2020 is wrong on the revocation list.** Dates from April 1 to July 14, 2020 should read
  July 15, 2020 ([IRS note](https://www.irs.gov/charities-non-profits/tax-exempt-organization-search-bulk-data-downloads)).
- **EINs lose their leading zeros** in the archived list, as do its filing codes. Blanks are "NA".
- **Some fields contain the column separator.** Seven e-Postcard rows have a stray `|`, all to
  the right of the columns used here. One further left would shift them, so the reader checks.
- **Some recognition dates have no month**, such as 190900. Dropping those rows would have lost a
  parent organization.
- **The files lag.** A filing takes weeks to appear, so everything is "as of" the file's date.
- **History disappears.** The e-Postcard file holds only each group's latest filing.

## The back-test

The question: if this rule had run in January 2026, would it have picked groups that went on to
lose their status in May?

The full rule needs January's e-Postcard file, and the IRS doesn't archive it. The stand-in picks groups from
the archived active list alone: filing code 02, latest return for the tax year ending
December 2022. Run on today's list, the stand-in finds 99% of the groups the full rule finds, plus
about 14% more. A little over half of those extras have no e-Postcard on file at all.

Each group then gets the first of these that fits, using today's files:

1. It lost its status on May 15, 2026.
2. It filed something later than December 2022.
3. It's no longer on the active list.
4. Nothing changed.

A group that both lost its status and filed later counts as lost, because filing after the
deadline doesn't undo the loss. That applies to 283 groups.

## Snapshots

`filed-in-time fetch` saves the key columns of every new e-Postcard file (EIN, tax year, year end
and terminated flag) to `data/snapshots/`. Measuring whether a message helped depends on having
the version from before it was sent.

The snapshots stay private. Their checksums are published here, so the results can later be
checked against data that provably existed at the time.

| Published | Filings | SHA-256 of the unzipped CSV |
|---|---:|---|
| 2026-12-24 | 1,560,763 | `f60a2b1978c9f8933d2565570320c9f903aa02ad33ddb7a7514aee9e6f5583e0` |
