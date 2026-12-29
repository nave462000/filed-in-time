import pytest

from filed_in_time import pages
from filed_in_time.pages import PageCheck, PageError

PAGE = """Join us!  The Garden Club
meets on “first Tuesdays” — call (510) 555-0100. hello@garden.example"""


@pytest.mark.parametrize(
    "wanted",
    [
        "the garden club meets",
        'meets on "first Tuesdays" - call',
        "HELLO@garden.example",
        "510-555-0100",
        "+1 510.555.0100",
    ],
)
def test_finds_a_faithful_quote_whatever_its_spacing_and_punctuation(wanted: str) -> None:
    assert pages.check("https://garden.example", wanted, lambda url: PAGE) is PageCheck.FOUND


@pytest.mark.parametrize(
    "wanted", ["The Garden Club meets on Mondays", "help@garden.example", "510-555-0199"]
)
def test_notices_words_that_are_not_there(wanted: str) -> None:
    assert pages.check("https://garden.example", wanted, lambda url: PAGE) is PageCheck.MISSING


def test_says_so_when_a_page_cannot_be_read() -> None:
    def broken(url: str) -> str:
        raise PageError("404")

    assert pages.check("https://garden.example", "x", broken) is PageCheck.UNREADABLE


@pytest.mark.parametrize(
    ("url", "public"),
    [
        ("https://garden.example/contact", True),
        ("http://garden.example", True),
        ("https://garden.example:443/", True),
        ("http://localhost:8000/", False),
        ("http://127.0.0.1/", False),
        ("http://[::1]/", False),
        ("http://192.168.1.1/admin", False),
        ("http://printer.local/", False),
        ("https://garden.example:8000/", False),
        ("file:///etc/passwd", False),
        ("ftp://garden.example/", False),
        ("not a url", False),
    ],
)
def test_opens_only_ordinary_websites(url: str, public: bool) -> None:
    """The addresses come from a model that reads untrusted pages."""
    assert pages.is_public(url) is public


def test_reads_text_and_link_targets_but_not_scripts() -> None:
    parser = pages._Text()
    parser.feed(
        '<p>Hello</p><script>var hidden = 1</script><a href="mailto:hello@garden.example">Email</a>'
    )
    assert parser.parts == ["Hello", "mailto:hello@garden.example", "Email"]
