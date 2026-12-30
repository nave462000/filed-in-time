"use strict";
/* Which chapters of an organization are close to losing their tax-exempt status?

   All it needs is one public file: the IRS's list of the active nonprofits in a state. Everything
   happens in the browser. index.html doesn't let this page connect to anything.

   A wrong date could cost a group its status. So this doesn't work out any due date. They all come
   from due-dates.js, which this project's own tested code writes, and tests/test_page.py compares the
   results with that code. */

/* ---------- Reading the list ---------- */

// It also has street addresses and the names of officers. Those columns are never read.
const COLUMNS = ["EIN", "NAME", "SORT_NAME", "CITY", "STATE", "GROUP", "AFFILIATION", "FILING_REQ_CD", "PF_FILING_REQ_CD", "TAX_PERIOD", "ACCT_PD"];

function splitLine(line) {
  if (!line.includes('"')) return line.split(",");
  const fields = line.matchAll(/(?:^|,)(?:"((?:[^"]|"")*)"|([^,]*))/g);
  return [...fields].map(([, quoted, plain]) => (quoted ?? "").replaceAll('""', '"') || plain || "");
}

/** The list, with everyone on it. `day` is when it was downloaded. Throws if it isn't the IRS's list. */
function readList(text, day) {
  const lines = text.split("\n");
  const header = splitLine(lines[0]).map((name) => name.trim());
  const at = COLUMNS.map((name) => header.indexOf(name));
  if (at.includes(-1)) throw new Error("not the list");
  const groups = lines.slice(1).map((line) => {
    const row = splitLine(line);
    const [ein, name, chapter, city, state, number, affiliation, code, foundation, period, month] = at.map((i) => (row[i] ?? "").trim());
    return {
      day,
      ein: ein.padStart(9, "0"), // A spreadsheet drops the zeros in front.
      name: tidy(name),
      chapter: tidy(chapter),
      city: tidy(city),
      state,
      number: number.padStart(4, "0"),
      isChapter: affiliation === "7" || affiliation === "9",
      isOffice: affiliation === "6" || affiliation === "8",
      isFoundation: foundation === "1",
      code: code.padStart(2, "0"),
      last: /^[12]\d{3}(0[1-9]|1[0-2])$/.test(period) ? `${period.slice(0, 4)}-${period.slice(4)}` : "",
      ends: /^(0?[1-9]|1[0-2])$/.test(month) ? month.padStart(2, "0") : "", // The month its tax year ends in now.
    };
  }).filter((group) => /^\d{9}$/.test(group.ein) && group.name);
  return { day, state: groupBy(groups, (group) => group.state)[0]?.[0], groups };
}

/** The newest list of each state. A group that has left the newest one mustn't come back from an old copy. */
function newest(lists) {
  const byDay = (a, b) => a.day.localeCompare(b.day);
  const kept = new Map([...lists].sort(byDay).map((list) => [list.state, list]));
  return [...kept.values()].sort(byDay);
}

const INITIALS = new Set(["USA", "US", "VFW", "PTA", "PTO", "PTSA", "AFSCME", "AFL-CIO", "AMVETS", "II", "III", "IV"]);
const SMALL_WORDS = new Set(["OF", "THE", "AND", "FOR", "IN", "AT", "ON", "TO"]);

/** The IRS writes names in capitals. This is a first guess at how the group would. */
function tidy(name) {
  return name.split(/\s+/).map((word, i) => {
    if (INITIALS.has(word)) return word;
    if (i > 0 && SMALL_WORDS.has(word)) return word.toLowerCase();
    return word.slice(0, 1) + word.slice(1).toLowerCase();
  }).join(" ");
}

/* ---------- Finding an organization ---------- */

function groupBy(list, key) {
  const found = new Map();
  for (const item of list) {
    if (!found.has(key(item))) found.set(key(item), []);
    found.get(key(item)).push(item);
  }
  return [...found].sort((a, b) => b[1].length - a[1].length);
}

/** Chapters share their parent organization's group number. The largest organizations come first.
    `office` is the one that holds the group exemption, if it's on the list. */
function organizations(groups) {
  const offices = new Map(groups.filter((group) => group.isOffice).map((group) => [group.number, group]));
  return groupBy(groups.filter((group) => group.isChapter), (group) => group.number)
    .map(([number, chapters]) => ({ number, name: groupBy(chapters, (group) => group.name)[0][0], chapters, office: offices.get(number) }));
}

/** Some names are written both ways, by people and by the IRS. */
const SHORT = {
  VFW: ["VETERANS", "FOREIGN", "WARS"],
  DAV: ["DISABLED", "AMERICAN", "VETERANS"],
  FOP: ["FRATERNAL", "ORDER", "POLICE"],
};
const known = new Map(); // California's list has 200,000 names, and every letter typed goes through them.

function words(text) {
  if (!known.has(text)) {
    const all = text.toUpperCase().replace(/[^A-Z0-9]+/g, " ").split(" ");
    known.set(text, all.filter((word) => word && !SMALL_WORDS.has(word)).flatMap((word) => SHORT[word] ?? [word]));
  }
  return known.get(text);
}

/** How many of the words a name has, from 0 to 1. A word may be cut short, as in "vet". */
const share = (some, has) => some.filter((word) => has.some((one) => one.startsWith(word))).length / some.length;
const called = (group) => words(`${group.name} ${group.chapter}`);

/** The organizations that fit a name, a group number or a chapter's name. The best fits come first.
    Half of the words are enough, because people and the IRS seldom write a name the same way. */
function find(all, text) {
  const some = words(text);
  if (!some.length) return [];
  const fit = (one) => one.number === some[0].padStart(4, "0") ? 1
    : Math.max(share(some, words(one.name)), one.chapters.some((group) => share(some, called(group)) === 1) ? 0.9 : 0);
  const scored = all.map((one) => [fit(one), one]).sort((a, b) => b[0] - a[0]);
  return scored.filter(([score]) => score >= 0.5 && score > scored[0][0] - 0.4).map(([, one]) => one);
}

/** Groups with this name that have no parent organization on the list, such as a post with an exemption
    of its own. Their office may not know that. */
const alone = (groups, text) => groups.filter((group) => !group.isChapter && share(words(text), called(group)) === 1);

/** Every tax ID in a text, however it's written, and even if a spreadsheet dropped the zero in front. */
const taxIds = (text) => [...new Set([...text.matchAll(/(?:^|\D)(\d{1,2})-?(\d{7})(?!\d)/g)].map((m) => (m[1] + m[2]).padStart(9, "0")))];

/* ---------- Judging a chapter ---------- */

const [FIRST, FINAL] = [Object.keys(DUE_DATES).at(0), Object.keys(DUE_DATES).at(-1)];
const [LONG_AGO, FAR_OFF] = ["0", "9"]; // For what's outside the table. They sort like the dates.
const dueDate = (yearEnd) => yearEnd < FIRST ? LONG_AGO : yearEnd > FINAL ? FAR_OFF : DUE_DATES[yearEnd];

/** The day to name for the form that's due this many years after the last one filed. A group that has
    changed the month its tax year ends in has two possible days. If the one by its old month is
    earlier, that's the one, unless it had passed by `asOf`: filing too early costs nothing. */
function dueDay({ last, ends }, years, asOf) {
  const [year, month] = last.split("-");
  const began = Number(year) - (month === "12" ? 0 : 1); // The IRS counts by the year a tax year begins in.
  const now = ends || month;
  const byTheRule = dueDate(`${began + years + (now === "12" ? 0 : 1)}-${now}`);
  const byTheOldMonth = dueDate(`${Number(year) + years}-${month}`);
  return asOf <= byTheOldMonth && byTheOldMonth < byTheRule ? byTheOldMonth : byTheRule;
}

/** How a chapter stands. `today` is a date such as "2026-12-30". */
function judge(group, today) {
  if (group.isFoundation) return { status: "foundation" };
  if (group.code !== "01" && group.code !== "02") return { status: "exempt" };
  if (!group.last) return { status: "unknown" };
  const due = dueDay(group, 3, group.day);
  if (due === FAR_OFF) return { status: "unknown" };
  if (due === LONG_AGO) return { status: "passed" };
  if (due < today) return { status: "passed", due };
  const missed = [1, 2].filter((years) => dueDay(group, years, LONG_AGO) < today).length;
  return { status: ["fine", "behind", "urgent"][missed], due };
}

/** Made-up clubs, one for each way a chapter can stand. Nobody should have to download anything before
    they know what they'll get. */
function example(today) {
  const name = "Example Garden Clubs";
  const clubs = { "Maple Street": "urgent", Riverside: "urgent", "Oak Hill": "unknown", Lakeview: "behind", Sunnyside: "fine", "Old Town": "fine", Westfield: "fine" };
  const chapters = Object.entries(clubs).map(([place, status], i) => {
    const club = { day: today, ein: `00000000${i + 1}`, name, chapter: `${place} Garden Club`, city: "Springfield", code: "02" };
    const last = Object.keys(DUE_DATES).find((month) => month.endsWith("-12") && judge({ ...club, last: month }, today).status === status);
    return { ...club, last: last ?? "" };
  });
  return { name, chapters };
}

/* ---------- Writing to a chapter ---------- */

const MONTH = new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
const DAY = new Intl.DateTimeFormat("en-US", { dateStyle: "long", timeZone: "UTC" });
const long = (day) => DAY.format(new Date(day));
const dashed = (ein) => `${ein.slice(0, 2)}-${ein.slice(2)}`;
const label = (group) => group.chapter || group.name;

/** The latest tax year that has ended, for one that ends in `month`, such as "06". */
const latest = (month, today) => `${Number(today.slice(0, 4)) - (month < today.slice(5, 7) ? 0 : 1)}-${month}`;

const SOON = 60; // Days. From then on, "in the next few weeks" could be too late.

/** The message to pass on. */
function write(group, verdict, today) {
  const days = (new Date(verdict.due) - new Date(today)) / 86400000;
  const facts = {
    label: label(group),
    who: `${label(group)} in ${group.city}`,
    ein: dashed(group.ein),
    last: group.last && MONTH.format(new Date(group.last)),
    latest: group.last && MONTH.format(new Date(latest(group.ends || group.last.slice(5), today))),
    also: group.isOffice ? OFFICE.also : "",
    when: days < SOON ? "this week" : "in the next few weeks",
    due: verdict.due && long(verdict.due),
    copied: long(group.day),
  };
  const fill = (text) => text.replace(/\{(\w+)\}/g, (_, name) => facts[name]);
  const { subject, body } = WORDING[verdict.status];
  return { subject: fill(subject), body: fill(body) };
}

const LONGEST = 2040; // Windows can't open links of more than about 2,080 characters.

/** A link that opens a ready-written email. If it would be too long, the body stays out. */
function mail(address, subject, body) {
  const link = `mailto:${address}?subject=${encodeURIComponent(subject)}`;
  const whole = `${link}&body=${encodeURIComponent(body)}`;
  return whole.length <= LONGEST ? whole : link;
}
