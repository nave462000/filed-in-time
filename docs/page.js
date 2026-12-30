"use strict";
/* What happens on the page. The thinking is in check.js. */

const STATES = "Alabama AL,Alaska AK,Arizona AZ,Arkansas AR,California CA,Colorado CO,Connecticut CT,Delaware DE,District of Columbia DC,Florida FL,Georgia GA,Hawaii HI,Idaho ID,Illinois IL,Indiana IN,Iowa IA,Kansas KS,Kentucky KY,Louisiana LA,Maine ME,Maryland MD,Massachusetts MA,Michigan MI,Minnesota MN,Mississippi MS,Missouri MO,Montana MT,Nebraska NE,Nevada NV,New Hampshire NH,New Jersey NJ,New Mexico NM,New York NY,North Carolina NC,North Dakota ND,Ohio OH,Oklahoma OK,Oregon OR,Pennsylvania PA,Puerto Rico PR,Rhode Island RI,South Carolina SC,South Dakota SD,Tennessee TN,Texas TX,Utah UT,Vermont VT,Virginia VA,Washington WA,West Virginia WV,Wisconsin WI,Wyoming WY,Everywhere else XX";

/* STILL OPEN: who runs this page, and the project's own email address. While they're empty, the page
   doesn't offer to answer anyone by email. docs/page.md says what to do when someone writes. */
const OWNER = { name: "", email: "" };

const OLD = 45; // Days. The IRS updates the list about once a month.

const $ = (id) => document.getElementById(id);
const isoDay = (date) => new Date(date - new Date(date).getTimezoneOffset() * 60000).toISOString().slice(0, 10);
let today = isoDay(Date.now());
const count = (number, one, many = `${one}s`) => `${number.toLocaleString("en-US")} ${number === 1 ? one : many}`;

let lists = []; // The newest list of each state that was opened.
let groups = new Map(); // Everyone on them, by tax ID.
let all = [];

/** Names from the list only ever go in as text, never as HTML. */
function el(tag, props, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

if (OWNER.name && OWNER.email) {
  $("ask").hidden = $("who").hidden = false;
  $("ask").querySelector("a").href = mail(OWNER.email, REQUEST.subject, REQUEST.body);
  $("who").querySelector("b").textContent = OWNER.name;
  $("who").querySelector("a").href = mail(OWNER.email, "About your page for head offices", "");
}

const link = (text, href) => el("a", { href, target: "_blank", rel: "noopener noreferrer" }, text);

/* ---------- 1. Download ---------- */

for (const entry of STATES.split(",")) $("state").append(el("option", { value: entry.slice(-2).toLowerCase() }, entry.slice(0, -3)));

$("state").addEventListener("change", () => {
  const code = $("state").value;
  const link = $("download");
  link.hidden = $("saved").hidden = !code;
  link.href = `https://www.irs.gov/pub/irs-soi/eo_${code}.csv`; // The browser saves it, and this page stays open.
  $("filename").textContent = `eo_${code}.csv`;
});
$("download").addEventListener("click", () => goTo("two"));

// Safari, and every browser on an iPhone, shows the list instead of saving it.
if (/AppleWebKit/.test(navigator.userAgent) && !/Chrom/.test(navigator.userAgent)) {
  $("save").hidden = false;
  $("download").target = "_blank"; // Otherwise the list would replace this page.
}

/** Mark the step that comes next. */
function goTo(step) {
  for (const section of document.querySelectorAll(".step")) section.classList.toggle("next", section.id === step);
}
goTo("one");

/* ---------- 2. Open ---------- */

async function open(files) {
  const said = [];
  const opened = [];
  for (const file of files) {
    try {
      const text = new TextDecoder("latin1").decode(await file.arrayBuffer());
      opened.push({ file: file.name, ...readList(text, isoDay(file.lastModified)) });
    } catch {
      said.push(`${file.name} isn't the IRS's list. Look for a file whose name starts with eo_ and ends in .csv.`);
    }
  }
  lists = newest([...lists, ...opened]);
  for (const list of opened) if (!lists.includes(list)) said.push(`${list.file} is an older copy, so it isn't used.`);
  groups = new Map(lists.flatMap((list) => list.groups.map((group) => [group.ein, group])));
  all = organizations([...groups.values()]);
  for (const { file, day, groups: some } of lists) {
    const isOld = (new Date(today) - new Date(day)) / 86400000 > OLD;
    said.push(`${file}: ${count(some.length, "group")}, downloaded ${long(day)}.${isOld ? " That's an old copy. Please download a new one." : ""}`);
  }
  $("opened").replaceChildren(...said.map((line) => el("span", { className: "line" }, line)));
  $("result").hidden = true; // It may be about a list that has just been replaced.
  if (!lists.length) return;
  $("search").disabled = false;
  $("search").placeholder = "A name, or a list of tax IDs";
  $("search").focus();
  goTo("three");
  look();
}

$("file").addEventListener("change", (event) => open(event.target.files));
$("choose").addEventListener("click", async () => {
  if (!window.showOpenFilePicker) return $("file").click();
  try { // Chrome and Edge can start in the right folder.
    const chosen = await showOpenFilePicker({ startIn: "downloads", multiple: true });
    open(await Promise.all(chosen.map((one) => one.getFile())));
  } catch (error) {
    if (error.name !== "AbortError") $("file").click(); // Some offices block the other way. Otherwise, they just closed it.
  }
});
addEventListener("dragover", (event) => event.preventDefault());
addEventListener("drop", (event) => { event.preventDefault(); open(event.dataTransfer.files); });

/* ---------- 3. Find ---------- */

let pause;
$("search").addEventListener("input", () => { // Wait for a pause. A large state takes a moment.
  clearTimeout(pause);
  pause = setTimeout(look, 200);
});
$("search").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey) return;
  event.preventDefault();
  look();
  $("matches").querySelector("button")?.click();
});

function look() {
  const text = $("search").value.trim();
  const ids = taxIds(text);
  let choices = [];
  let note = "";
  if (ids.length) {
    const mine = ids.map((id) => groups.get(id)).filter(Boolean);
    const missing = ids.filter((id) => !groups.has(id)).map(dashed);
    if (mine.length) choices.push({ name: mine.length === 1 ? `Only ${label(mine[0])}` : "The groups you pasted", chapters: mine });
    if (mine.length === 1) choices.unshift(...all.filter((one) => mine[0].isChapter && one.number === mine[0].number));
    if (missing.length) note = `Not on the list you opened: ${missing.join(", ")}. It may be in another state's list, or have lost its status already.`;
  } else if (text.length > 1) {
    const others = { name: `Groups with "${text}" in their name`, chapters: alone([...groups.values()], text) };
    choices = find(all, text).slice(0, 6).map((one) => ({ ...one, others }));
    if (!choices.length && others.chapters.length) choices = [others];
    if (!choices.length) note = "Nothing fits. The IRS writes names in full, such as \"Veterans of Foreign Wars\". The tax ID of any one chapter works too.";
  }
  $("matches").replaceChildren(
    ...choices.map((one) => el("button", { type: "button", className: "match", onclick: () => show(one) }, one.name, el("span", {}, count(one.chapters.length, "group")))),
    el("p", { className: "quiet" }, note),
  );
}

/* ---------- The result ---------- */

const MANY = 200; // More groups than this with a word in their name say more about the word.

$("example").addEventListener("click", () => show({ ...example(today), isExample: true }));

/** Chapters by how they stand, the most urgent first. */
function sort(chapters) {
  const judged = chapters.map((group) => ({ group, verdict: judge(group, today) }));
  return Object.keys(PARTS).map((status) => [status, judged.filter((one) => one.verdict.status === status)]).filter(([, some]) => some.length);
}

const summary = (parts) => el("ul", { className: "summary" }, ...parts.map(([status, some]) => el("li", { className: status }, `${PARTS[status][0]}: `, el("b", {}, some.length.toLocaleString("en-US")))));

/** What to say about the head office itself. If it loses its status, being up to date helps no chapter. */
function aboutTheOffice({ number, office }) {
  if (!number) return "";
  const verdict = office ? judge(office, today) : { status: "missing" };
  const text = OFFICE[verdict.status]?.replace("{name}", office && label(office)).replace("{due}", verdict.due && long(verdict.due));
  return text ? el("div", { className: `step office ${verdict.status}` }, el("p", {}, text, " ", link("The IRS says so", LOSES_ALL), "."), office ? card({ group: office, verdict }) : el("p", {}, link("The IRS's search", SEARCH), " finds it by its name.")) : "";
}

function show(organization) {
  const { name, chapters, others = { chapters: [] }, isExample } = organization;
  today = isoDay(Date.now()); // The page may have been open for days.
  const isTooMany = others.chapters.length > MANY;
  const more = isTooMany ? [] : sort(others.chapters);
  const soon = more.find(([status]) => status === "urgent")?.[1].length;
  const day = chapters.map((group) => group.day).sort()[0];
  $("result").replaceChildren(
    el("h2", {}, name),
    aboutTheOffice(organization),
    summary(sort(chapters)),
    others.chapters.length ? el("p", {}, `${others.name}, but not listed as your chapters: ${others.chapters.length.toLocaleString("en-US")}. `,
      soon ? `${soon} of them ${soon === 1 ? "has" : "have"} to file soon. ` : "",
      isTooMany ? "Type more of the name to see fewer of them." : el("a", { href: "#others" }, "See them")) : "",
    el("p", { className: "quiet" }, isExample ? "These clubs are made up. This is what you'd see about your own chapters."
      : `From the list you downloaded on ${long(day)}. The newest filings may be missing. If your office files one return for all its chapters, some may look behind here although they aren't.`),
    el("p", {}, isExample ? el("button", { type: "button", onclick: () => { $("result").hidden = true; $("one").scrollIntoView(); $("state").focus(); } }, "Check your own chapters")
      : el("button", { type: "button", className: "plain", onclick: () => print() }, "Print this list")),
    ...sort(chapters).map(part),
    ...(more.length ? [
      el("h2", { id: "others" }, others.name),
      el("p", {}, "The IRS doesn't list them as your chapters. They may be an auxiliary, a foundation or a chapter with an exemption of its own, or have nothing to do with you."),
      summary(more), ...more.map(part),
    ] : []),
    questions(),
  );
  if (isExample) $("result").querySelector("details").open = true;
  $("result").hidden = false;
  $("result").focus();
  $("result").scrollIntoView();
}

// What's folded up on the screen belongs on paper as well: everyone who's up to date.
addEventListener("beforeprint", () => { for (const list of document.querySelectorAll("#result > details:has(ul)")) list.open = true; });

function questions() {
  return el("details", {}, el("summary", {}, "If a chapter has questions"), el("ul", {},
    ...QUESTIONS.map(([before, text, href, end]) => el("li", {}, before, text ? link(text, href) : "", end ?? ""))));
}

function part([status, some]) {
  const [title, note] = PARTS[status];
  const byDate = (a, b) => (a.verdict.due ?? "").localeCompare(b.verdict.due ?? "") || label(a.group).localeCompare(label(b.group), "en", { numeric: true });
  const byName = (a, b) => label(a.group).localeCompare(label(b.group), "en", { numeric: true });
  const isQuiet = !WORDING[status]; // There's nothing to write about.
  some.sort(isQuiet ? byName : byDate);
  if (isQuiet) {
    const names = el("ul", {}, ...some.map(({ group }) => el("li", {}, `${label(group)}, ${group.city}${group.last ? `. Last filing: tax year that ended in ${MONTH.format(new Date(group.last))}` : ""}`)));
    return el("details", {}, el("summary", {}, `${title}: ${count(some.length, "chapter")}`), el("p", {}, note), names);
  }
  return el("section", { className: status }, el("h3", {}, `${title} (${some.length.toLocaleString("en-US")})`), el("p", {}, note), ...some.map(card));
}

function card({ group, verdict }) {
  const deadline = verdict.status === "urgent" || verdict.status === "behind";
  return el("article", {},
    el("h4", {}, label(group)),
    el("p", {}, `${group.city}. Tax ID ${dashed(group.ein)}.`),
    deadline ? el("p", { className: "due" }, "File by ", el("b", {}, long(verdict.due)), group.code === "01" ? ". The list says that they file a longer form, 990-EZ or 990." : "") : "",
    el("details", {}, el("summary", {}, "Message to pass on"), ...message(group, verdict)),
    el("details", { className: "why" }, el("summary", {}, deadline ? "Where this date comes from, and how to check it" : "What this is based on, and how to check it"), ...why(group, verdict)),
  );
}

let signature = "";

/** Sign every message at once. */
function sign(text) {
  signature = text.trim();
  for (const box of document.querySelectorAll("#result .signature")) if (box.value !== text) box.value = text;
}

function message(group, verdict) {
  const { subject, body } = write(group, verdict, today);
  const text = el("textarea", { className: "message", value: body, rows: 16, ariaLabel: `Message for ${label(group)}` });
  const box = el("textarea", { className: "signature", value: signature, rows: 2 });
  box.addEventListener("input", () => sign(box.value));
  const signed = () => [text.value.trim(), signature].filter(Boolean).join("\n\n");
  const said = el("span", { role: "status" });
  const email = el("a", { className: "button plain", href: "mailto:", ariaLabel: `Open in email, for ${label(group)}` }, "Open in email");
  email.addEventListener("click", async () => {
    email.href = mail("", subject, signed());
    try {
      await navigator.clipboard.writeText(signed());
      said.textContent = "It's copied as well. If the email is empty, or none opens, paste it there yourself.";
    } catch {
      said.textContent = "If nothing opens, copy the message instead.";
    }
  });
  return [
    el("p", {}, "Subject: ", el("b", {}, subject)),
    text,
    el("label", {}, "Sign it, so that it doesn't look like a scam: your name, your office and your phone number", box),
    el("p", {}, copyButton("Copy message", label(group), signed, said, () => signature ? "Copied." : "Copied, but it isn't signed yet."), " ", email, " ", said),
  ];
}

function why(group, verdict) {
  const last = group.last && MONTH.format(new Date(group.last));
  const reason = !last ? "The list has no date for a yearly form from this group."
    : `The list says its last yearly form was for the tax year that ended in ${last}. A group loses its status on the day the third missed form in a row is due.${verdict.due ? ` Here, that's ${long(verdict.due)}.` : ""}`;
  const said = el("span", { role: "status" });
  return [
    el("p", {}, reason),
    el("p", {}, "To check it, look up its tax ID in the ", link("IRS's search", SEARCH), ". If you see a later year there, the group has filed since, and this page is out of date about it. ", copyButton("Copy tax ID", label(group), () => dashed(group.ein), said), " ", said),
  ];
}

function copyButton(name, whose, text, said, done = () => "Copied.") {
  const button = el("button", { type: "button", ariaLabel: `${name}, for ${whose}` }, name);
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(text());
      said.textContent = done();
    } catch {
      said.textContent = "That didn't work. Please select the text and copy it yourself.";
    }
  });
  return button;
}
