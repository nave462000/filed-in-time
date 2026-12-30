"""Leave out the right groups, and only those."""

from __future__ import annotations

import zipfile
from collections.abc import Callable
from itertools import permutations
from pathlib import Path

import pytest
from made_up import group, write_lists

from filed_in_time import screening, sources
from filed_in_time.irs import FormatError
from filed_in_time.screening import Reason
from filed_in_time.sources import MissingFileError

ORDER = "Cease and Desist Order"


def reason(
    data_dir: Path, name: str = "GARDEN CLUB", city: str = "FRESNO", state: str = "CA"
) -> str:
    return screening.load(data_dir).reason("000000001", name, city, state) or ""


@pytest.mark.parametrize(
    ("status", "why"),
    [
        ("Suspended", Reason.BARRED),
        ("Revoked", Reason.BARRED),
        (ORDER, Reason.ORDERED),
        ("Delinquent", Reason.DELINQUENT),
        ("Whatever comes next", Reason.DELINQUENT),
    ],
)
def test_leaves_out_everyone_who_may_not_operate_in_california(
    tmp_path: Path, status: str, why: str
) -> None:
    write_lists(tmp_path, barred={1: status, 2: "Revoked"})
    assert reason(tmp_path) == why
    assert reason(tmp_path, state="NV") == why, "some groups elsewhere are registered there"


@pytest.mark.parametrize("statuses", permutations([ORDER, "Revoked", "Delinquent"]))
def test_the_worst_of_several_entries_counts(tmp_path: Path, statuses: tuple[str, ...]) -> None:
    """A group can have one for each registration it ever had, in any order."""
    rows = {ORDER: f"{ORDER},,", "Revoked": "Listed,Revoked,", "Delinquent": "Listed,Delinquent,"}
    header = "Entity Status,Registration Status,FEIN,Entity Name,City,State"
    write_lists(tmp_path, barred={})
    path = sources.latest(sources.BARRED_IN_CALIFORNIA, tmp_path).path
    for left, worst in ((statuses, Reason.ORDERED), (set(statuses) - {ORDER}, Reason.BARRED)):
        lines = [f"{rows[status]}00-0000001,ANY,FRESNO,CA" for status in statuses if status in left]
        path.write_text("\n".join([header, *lines]))
        assert reason(tmp_path) == worst


def test_the_worst_of_several_lists_counts(tmp_path: Path) -> None:
    """Late paperwork says the least about a group, so it's only given if nothing else is known."""
    club = ("GARDEN CLUB", "FRESNO")
    write_lists(tmp_path, {1: "Delinquent"}, barred_by_name=[(*club, "CA", ORDER)])
    assert reason(tmp_path) == Reason.ORDERED
    write_lists(tmp_path, {1: "Suspended"}, barred_by_name=[(*club, "CA", "Delinquent")])
    assert reason(tmp_path) == Reason.BARRED
    write_lists(tmp_path, {1: "Delinquent"}, revoked=[club])
    screening.own_list(tmp_path).write_text("00-0000001\n")
    assert reason(tmp_path) == Reason.REVOKED
    assert reason(tmp_path, "ANOTHER CLUB") == Reason.DELINQUENT
    write_lists(tmp_path, {1: "Suspended"}, sanctioned=["GARDEN CLUB"], excluded=["GARDEN CLUB"])
    assert reason(tmp_path) == Reason.SANCTIONED
    write_lists(tmp_path, {1: "Suspended"}, excluded=["GARDEN CLUB"])
    assert reason(tmp_path) == Reason.EXCLUDED


@pytest.mark.parametrize(
    ("name", "city", "state", "left_out"),
    [
        ("GARDEN CLUB", "OAKLAND", "CA", True),
        ("Garden Club, Inc.", "Oakland", "CA", True),
        ("GARDEN CLUB", "FRESNO", "CA", False),
        ("GARDEN CLUB", "OAKLAND", "TN", False),
        ("GARDENERS CLUB", "OAKLAND", "CA", False),
        ("THE INC", "OAKLAND", "CA", False),
    ],
)
def test_an_entry_without_a_tax_id_goes_by_name_and_town(
    tmp_path: Path, name: str, city: str, state: str, left_out: bool
) -> None:
    """One in six has none. The rest go by the tax ID alone, so a namesake isn't left out."""
    listed = [("The Garden Club", "OAKLAND", "CA", ORDER), ("The Inc", "OAKLAND", "CA", ORDER)]
    write_lists(tmp_path, barred={7: "Revoked"}, barred_by_name=listed)
    assert reason(tmp_path, name, city, state) == (Reason.ORDERED if left_out else "")
    assert reason(tmp_path, "ANY", "FRESNO", "CA") == "", "that's the name of number 7"


def test_such_an_entry_can_be_in_any_state_and_can_have_a_zero_for_a_tax_id(tmp_path: Path) -> None:
    write_lists(tmp_path, barred={0: "Revoked"}, barred_by_name=[("CLUB", "RENO", "NV", ORDER)])
    assert reason(tmp_path, "CLUB", "RENO", "NV") == Reason.ORDERED
    assert reason(tmp_path, "CLUB", "RENO", "CA") == ""
    assert reason(tmp_path, "ANY", "FRESNO", "CA") == Reason.BARRED


@pytest.mark.parametrize(
    ("name", "city", "state", "left_out"),
    [
        ("FRIENDS OF MT SHASTA", "S LAKE TAHOE", "CA", True),
        ("The Friends of Mount Shasta, Inc.", "South Lake Tahoe", "CA", True),
        ("FRIENDS OF MT SHASTA", "FRESNO", "CA", False),
        ("FRIENDS OF MT SHASTA", "S LAKE TAHOE", "NV", False),
        ("FRIEND OF MT SHASTA", "S LAKE TAHOE", "CA", False),
        ("THE INC", "S LAKE TAHOE", "CA", False),
    ],
)
def test_finds_a_revoked_exemption_by_name_and_town(
    tmp_path: Path, name: str, city: str, state: str, left_out: bool
) -> None:
    """The tax board's list has no EINs."""
    listed = [("FRIENDS OF MT SHASTA INC", "S. LAKE TAHOE"), ("A OF THE", "S. LAKE TAHOE")]
    write_lists(tmp_path, {}, revoked=listed)
    assert reason(tmp_path, name, city, state) == (Reason.REVOKED if left_out else "")


@pytest.mark.parametrize(
    ("name", "left_out"),
    [
        ("BAD ACTORS FOUNDATION INC", True),
        ("Actors, Bad", False),
        ("BAD ACTOR FOUNDATION", False),
        ("WORSE ACTORS", True),
        ("MADE UP PERSONS CLUB", False),  # Another name for a person.
        ("A OF THE", False),  # Nothing to go by.
    ],
)
def test_finds_a_sanctioned_organization_by_name_or_alias(
    tmp_path: Path, name: str, left_out: bool
) -> None:
    write_lists(tmp_path, {}, sanctioned=["BAD ACTORS FOUNDATION"], aliases=["WORSE ACTORS", "THE"])
    assert reason(tmp_path, name, "RENO", "NV") == (Reason.SANCTIONED if left_out else "")


def test_leaves_out_everyone_the_government_lists_for_terrorism(tmp_path: Path) -> None:
    """The two short lists are built in. The long one is downloaded."""
    write_lists(tmp_path, {})
    screen = screening.load(tmp_path)
    names = ("Holy Land Foundation for Relief & Development", "TAMIL FOUNDATION INC", "Al-Manar")
    for name in (*names, *screening.TERRORISM):
        assert screen.reason("000000001", name, "RENO", "NV") == Reason.SANCTIONED, name
    assert len(screening.TERRORISM) > 130


def test_a_sanctioned_organization_can_go_by_its_tax_id(tmp_path: Path) -> None:
    write_lists(tmp_path, {})
    screen = screening.load(tmp_path)
    assert screen.reason("000888888", "NEW NAME", "RENO", "NV") == Reason.SANCTIONED
    for foreign_or_a_persons in ("000777777", "000666666"):
        assert screen.reason(foreign_or_a_persons, "NEW NAME", "RENO", "NV") is None


@pytest.mark.parametrize(
    ("name", "left_out"),
    [
        ("Made Up Contractors", True),
        ("ROGUE HELPERS INC", True),  # Another name of theirs.
        ("Clinic of No Return", True),
        ("MADE UP PERSONS CLUB", False),
        ("ROGUE HELPER INC", False),
        ("A OF THE", False),
    ],
)
def test_leaves_out_the_namesake_of_anyone_a_federal_agency_has_barred(
    tmp_path: Path, name: str, left_out: bool
) -> None:
    """Even in another state. It costs a few groups, and it's the careful way."""
    clinics = ["CLINIC OF NO RETURN"]
    write_lists(tmp_path, {}, excluded=["Rogue Helpers", "The"], from_health_care=clinics)
    assert reason(tmp_path, name, "FARGO", "ND") == (Reason.EXCLUDED if left_out else "")


def test_the_owner_can_keep_a_list_of_their_own(tmp_path: Path) -> None:
    write_lists(tmp_path, {2: "Revoked"})
    assert reason(tmp_path) == ""
    listed = "# My own list\n\n00-0000001 named in a press release\n  000000002\n"
    screening.own_list(tmp_path).write_text(listed)
    assert reason(tmp_path) == Reason.OWN_LIST
    screen = screening.load(tmp_path)
    assert screen.reason("000000002", "GARDEN CLUB", "RENO", "NV") == Reason.BARRED
    assert screen.reason("000000003", "GARDEN CLUB", "RENO", "NV") is None


@pytest.mark.parametrize("line", ["Garden Club", "12-345678", "123456789012", "see 00-0000001"])
def test_no_line_of_the_owners_list_is_skipped(tmp_path: Path, line: str) -> None:
    """They'd think that the group is left out."""
    write_lists(tmp_path, {})
    screening.own_list(tmp_path).write_text(f"00-0000001\n{line}\n")
    with pytest.raises(FormatError, match=r"leave-out\.txt, line 2: it has to start with a tax ID"):
        screening.load(tmp_path)


def test_the_gravest_reason_comes_first(tmp_path: Path) -> None:
    write_lists(
        tmp_path,
        {1: "Revoked"},
        revoked=[("GARDEN CLUB", "FRESNO")],
        sanctioned=["GARDEN CLUB"],
        excluded=["GARDEN CLUB"],
    )
    assert reason(tmp_path) == Reason.SANCTIONED
    fresno = [("GARDEN CLUB", "FRESNO")]
    write_lists(tmp_path, {1: "Revoked"}, revoked=fresno, excluded=["GARDEN CLUB"])
    assert reason(tmp_path) == Reason.EXCLUDED
    write_lists(tmp_path, {1: "Revoked"}, revoked=fresno)
    assert reason(tmp_path) == Reason.BARRED


def test_one_of_several_offices_is_enough(tmp_path: Path) -> None:
    write_lists(tmp_path, {2: "Suspended"})
    screen = screening.load(tmp_path)
    assert screen.first_reason([group(1), group(2)]) == Reason.BARRED
    assert screen.first_reason([group(1), group(3)]) is None
    assert screen.first_reason([]) is None


@pytest.mark.parametrize(
    ("listed", "ours"),
    [
        ("RANCHO SANTA MARGARITA", "RANCHO SANTA MARGARITA"),
        ("ROLLING HILLS ESTATES", "ROLLING HILLS ESTATE"),  # The IRS has it both ways.
    ],
)
def test_the_tax_board_cuts_long_town_names_off(tmp_path: Path, listed: str, ours: str) -> None:
    write_lists(tmp_path, {}, revoked=[("GARDEN CLUB", listed)])
    assert reason(tmp_path, city=ours) == Reason.REVOKED


@pytest.mark.parametrize(
    ("source", "change"),
    [
        (sources.BARRED_IN_CALIFORNIA, lambda text: text.splitlines()[0]),
        (sources.REVOKED_IN_CALIFORNIA, lambda text: text.splitlines()[0]),
        (sources.SANCTIONED, lambda text: text.replace("Security,,", "Security,Vessel,")),
        (sources.EXCLUDED_FROM_HEALTH_CARE, lambda text: text.replace("MADE UP CLINIC", "")),
    ],
)
def test_a_list_that_names_nobody_clears_nobody(
    tmp_path: Path, source: sources.Source, change: Callable[[str], str]
) -> None:
    """An export can fail and leave only its header, or call things by another name one day."""
    write_lists(tmp_path, {})
    path = sources.latest(source, tmp_path).path
    path.write_text(change(path.read_text("utf-8-sig")))
    with pytest.raises(FormatError, match=f"{source.filename} doesn't name anyone to leave out"):
        screening.load(tmp_path)


def test_neither_does_an_empty_one_in_a_zip_file(tmp_path: Path) -> None:
    write_lists(tmp_path, {})
    with zipfile.ZipFile(sources.latest(sources.EXCLUDED, tmp_path).path, "w") as archive:
        archive.writestr("exclusions.CSV", "Classification,Name,Cross-Reference\n")
    with pytest.raises(FormatError, match="doesn't name anyone to leave out"):
        screening.load(tmp_path)


@pytest.mark.parametrize("source", sources.LISTS)
def test_says_so_when_a_list_is_missing_or_laid_out_differently(
    tmp_path: Path, source: sources.Source
) -> None:
    with pytest.raises(MissingFileError, match="Run: filed-in-time fetch"):
        screening.load(tmp_path)
    write_lists(tmp_path, {})
    path = sources.latest(source, tmp_path).path
    path.write_text("something,else\n1,2\n")
    if path.suffix == ".ZIP":
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("exclusions.CSV", "something,else\n1,2\n")
    with pytest.raises(FormatError, match=source.filename):
        screening.load(tmp_path)
