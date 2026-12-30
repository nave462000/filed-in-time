/* Everything the page says about filing. It was checked on December 30, 2026, against the irs.gov pages
   linked here. A test fails if a word of it changes without a new check. */
const SEARCH = "https://apps.irs.gov/app/eos/";

/* The parts of the result, the most urgent first. */
const PARTS = {
  urgent: ["Have to file soon", "They've missed two years. If they miss the date below, they lose their status."],
  passed: ["May have lost their status already", "Going by this list, they've missed three years. Look them up before you write."],
  unknown: ["Nothing on the list", "The list doesn't say why. Some are new, and some may never have filed. It's best to ask."],
  behind: ["Not urgent: missed one year", "They have more than a year left. A filing now keeps them safe."],
  fine: ["Up to date", ""],
  exempt: ["No yearly form of their own", "That's what the list says. They're churches, for example, or their head office files for them."],
  foundation: ["Private foundations", "They have to file Form 990-PF every year. This page doesn't check whether they have."],
};

/* The organization that holds the group exemption, which is what gives the chapters their status. */
const LOSES_ALL = "https://www.irs.gov/charities-non-profits/automatic-exemption-revocation-for-nonfiling-treatment-of-subordinates-in-group-rulings";
const OFFICE = {
  urgent: "First of all: {name} has to file by {due} itself. If it doesn't, all of these chapters lose their status with it, even those that are up to date.",
  passed: "First of all: {name} may have lost its own status. If it has, all of these chapters have lost theirs with it, even those that are up to date.",
  also: `\n\nAll of its chapters would lose theirs with it, even those that have filed. The IRS says so: ${LOSES_ALL}`,
  missing: "Look up the head office too. It isn't on the list you opened. If it loses its status, all of its chapters lose theirs with it, even those that are up to date.",
};

const QUESTIONS = [
  ["It takes in more than $50,000 a year: it needs ", "a longer form", "https://www.irs.gov/charities-non-profits/form-990-series-which-forms-do-exempt-organizations-file", "."],
  ["It has closed: it can say so on a final Form 990-N."],
  ["It can't sign in, or doesn't want to file online: the IRS answers at 877-829-5500."],
  ["It has filed already: ask when, and check it in ", "the IRS's search", SEARCH, "."],
];

/* What a head office can write to a chapter. */
const LATE = `Hello,

{who} has to file its yearly form with the IRS by {due}, or it automatically loses its tax-exempt status. Getting that back means applying again and paying a fee.{also}

The IRS's public list, copied on {copied}, shows nothing from you since your tax year that ended in {last}. One filing is enough. Please do it {when}.

If you normally take in $50,000 or less a year before expenses, the short form usually does it. It's free, even if it's late:

1. On a computer, go to https://www.irs.gov/990n and choose "Submit Form 990-N (e-Postcard)".
2. Sign in with Login.gov or ID.me, or create an account there.
3. File for the latest tax year that has ended. Today, that's the one ending {latest}. Your tax ID (EIN) is {ein}.

If you get stuck, call the IRS at 877-829-5500. They can file it for you.

If you take in more, you need a longer form, and it has to be complete: https://www.irs.gov/charities-non-profits/form-990-series-which-forms-do-exempt-organizations-file Form 8868 gives you six more months, if the IRS gets it by the same day: https://www.irs.gov/form8868

Have you closed, or filed already? Please tell me. If you aren't sure this is from me, call me first.`;

const WORDING = {
  urgent: { subject: "{label}: please file with the IRS by {due}", body: LATE },
  behind: { subject: "{label}: please file with the IRS by {due}", body: LATE },
  passed: {
    subject: "{label}: has it lost its tax-exempt status?",
    body: `Hello,

{who} may have lost its tax-exempt status. The IRS's public list, copied on {copied}, shows nothing from you since your tax year that ended in {last}. A group that misses three yearly forms in a row loses its status automatically.

Could you find out? The IRS has a search page: https://apps.irs.gov/app/eos/ Your tax ID (EIN) is {ein}.

If the status is still there, please file right away. It may be a matter of days. Small groups can usually use the short form: https://www.irs.gov/990n

If it's gone, you can apply to get it back. The IRS explains how: https://www.irs.gov/charities-non-profits/charitable-organizations/automatic-revocation-how-to-have-your-tax-exempt-status-reinstated

If you've filed since, please tell me when. And if you aren't sure that this is from me, call me first.`,
  },
  unknown: {
    subject: "{label}: when did it last file with the IRS?",
    body: `Hello,

When did {who} last file a yearly form with the IRS, and which one? The IRS's public list, copied on {copied}, doesn't show any. Most tax-exempt groups have to file one, even very small ones. A group that misses three in a row loses its status automatically.

If nobody knows, the IRS has a search page: https://apps.irs.gov/app/eos/ Your tax ID (EIN) is {ein}.

If you aren't sure that this is from me, call me first.`,
  },
};

/* For an office that would rather ask us than download a file. */
const REQUEST = {
  subject: "Which of our chapters have to file?",
  body: `Hello,

Please send me the list of our chapters that are close to losing their tax-exempt status.

Our organization:
Our state:
Our website:

Thank you!`,
};
