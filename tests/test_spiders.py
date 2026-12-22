import json
from datetime import datetime, timedelta
from urllib.parse import parse_qs

import pytest
from freezegun import freeze_time
from scrapy.http import HtmlResponse
from scrapy.utils.test import get_crawler

from city_scrapers_core.constants import CANCELLED, PASSED, TENTATIVE
from city_scrapers_core.spiders import CityScrapersSpider, LegistarSpider
from city_scrapers_core.spiders.legistar import BROWSER_USER_AGENT


@pytest.fixture
def spider():
    return CityScrapersSpider(name="city_scrapers")


def test_spider_clean_title(spider):
    assert spider._clean_title(" | Test 12 : Canceledd - ") == "Test 12"


def test_spider_get_id(spider):
    item = {"start": datetime(2000, 1, 1, 0, 0, 0), "title": "Test 1 : Canceled"}
    assert spider._get_id(item) == "city_scrapers/200001010000/x/test_1"
    assert (
        spider._get_id(item, identifier="test")
        == "city_scrapers/200001010000/test/test_1"
    )


def test_spider_get_status(spider):
    now = datetime.now()
    yesterday = now - timedelta(days=1)
    tomorrow = now + timedelta(days=1)
    assert spider._get_status({"start": yesterday}) == PASSED
    assert spider._get_status({"start": tomorrow}) == TENTATIVE
    assert (
        spider._get_status({"start": tomorrow, "description": "Canceled"}) == CANCELLED
    )
    assert spider._get_status({"start": yesterday}, text="rescheduled") == CANCELLED


@pytest.mark.parametrize(
    "title,expected_future,expected_past",
    [
        ("Board Meeting – Rescheduled from September 10, 2026", TENTATIVE, PASSED),
        ("RESCHEDULED FROM 9/10: Board Meeting", TENTATIVE, PASSED),
        ("Board Meeting - Cancelled", CANCELLED, CANCELLED),
        ("Board Meeting Rescheduled", CANCELLED, CANCELLED),
        ("Board Meeting - Postponed", CANCELLED, CANCELLED),
        ("Board Meeting - Rescheduled from Sept 10 - CANCELLED", CANCELLED, CANCELLED),
        ("Board Meeting - Rescheduled from Oct 1 to Oct 15", CANCELLED, CANCELLED),
    ],
)
def test_spider_get_status_rescheduled_from(
    spider, title, expected_future, expected_past
):
    now = datetime.now()
    tomorrow = now + timedelta(days=1)
    yesterday = now - timedelta(days=1)
    assert spider._get_status({"start": tomorrow, "title": title}) == expected_future
    assert spider._get_status({"start": yesterday, "title": title}) == expected_past


def test_spider_get_status_rescheduled_from_other_cancel_signal(spider):
    tomorrow = datetime.now() + timedelta(days=1)
    item = {"start": tomorrow, "title": "Board Meeting - Rescheduled from Sept 10"}
    assert spider._get_status({**item, "description": "Canceled"}) == CANCELLED
    assert spider._get_status(item, text="Meeting postponed") == CANCELLED


def test_spider_get_status_rescheduled_from_text_and_description(spider):
    tomorrow = datetime.now() + timedelta(days=1)
    item = {"start": tomorrow, "title": "Board Meeting"}
    assert (
        spider._get_status(item, text="Board Meeting - Rescheduled from 9/10")
        == TENTATIVE
    )
    assert spider._get_status(item, text="Rescheduled from 9/10\nto 10/21") == CANCELLED
    assert (
        spider._get_status({**item, "description": "Rescheduled from 9/10"})
        == CANCELLED
    )


def test_spider_get_id_rescheduled_from_unchanged(spider):
    # A changed ID would duplicate meetings downstream.
    item = {
        "start": datetime(2026, 10, 21, 17, 0),
        "title": "Board Meeting - Rescheduled from September 10, 2026",
    }
    assert (
        spider._get_id(item)
        == "city_scrapers/202610211700/x/board_meetingfrom_september_10_2026"
    )


def test_legistar_spider_links():
    class PatchedLegistarSpider(LegistarSpider):
        link_types = ["Fixture"]

    TEST_ITEM = {
        "Agenda": {"url": "https://example.com"},
        "Fixture": {"url": "https://example.org"},
    }
    spider = LegistarSpider(name="city_scrapers")
    patched_spider = PatchedLegistarSpider(name="city_scrapers")
    assert spider.legistar_links(TEST_ITEM) == [
        {"href": "https://example.com", "title": "Agenda"}
    ]
    assert patched_spider.legistar_links(TEST_ITEM) == [
        {"href": "https://example.com", "title": "Agenda"},
        {"href": "https://example.org", "title": "Fixture"},
    ]


def test_legistar_spider_browser_user_agent():
    class RobotsLegistarSpider(LegistarSpider):
        name = "robots"
        custom_settings = {"ROBOTSTXT_OBEY": False}

    class OwnAgentLegistarSpider(LegistarSpider):
        name = "own_agent"
        custom_settings = {"USER_AGENT": "Own Agent"}

    class PlainSpider(CityScrapersSpider):
        name = "plain"

    def agent(spidercls):
        crawler = get_crawler(spidercls, {"USER_AGENT": "City Scrapers"})
        return crawler.settings["USER_AGENT"]

    assert agent(RobotsLegistarSpider) == BROWSER_USER_AGENT
    assert get_crawler(RobotsLegistarSpider).settings["ROBOTSTXT_OBEY"] is False
    assert agent(OwnAgentLegistarSpider) == "Own Agent"
    assert agent(PlainSpider) == "City Scrapers"


@freeze_time("2026-12-16")
def test_legistar_parse_requests_each_year_and_next_year():
    url = "https://cityscrapers.legistar.com/Calendar.aspx"
    response = HtmlResponse(
        url=url,
        body=b'<input name="__VIEWSTATE" value="state">',
        encoding="utf-8",
    )
    spider = LegistarSpider(name="city_scrapers", start_urls=[url])

    values = [
        json.loads(
            parse_qs(request.body.decode())[
                "ctl00_ContentPlaceHolder1_lstYears_ClientState"
            ][0]
        )["value"]
        for request in spider.parse(response)
    ]

    assert values == ["2025", "2026", "Next Year"]


def test_legistar_start():
    spider = LegistarSpider(name="city_scrapers")
    assert spider.legistar_start(
        {"Meeting Date": "1/1/2019", "Meeting Time": "12:00 PM"}
    ) == datetime(2019, 1, 1, 12)
    assert spider.legistar_start(
        {"Meeting Date": "1/1/2019", "Meeting Time": "Cancelled"}
    ) == datetime(2019, 1, 1)


def test_legistar_source():
    DEFAULT = "https://cityscrapers.legistar.com/Calendar.aspx"
    EXAMPLE = "https://example.com"
    spider = LegistarSpider(name="city_scrapers", start_urls=[DEFAULT])
    assert spider.legistar_source({"Name": {"url": EXAMPLE}}) == EXAMPLE
    assert (
        spider.legistar_source({"Meeting Details": {"url": EXAMPLE}, "Name": ""})
        == EXAMPLE
    )
    assert spider.legistar_source({"Meeting Details": ""}) == DEFAULT


def _legistar_table(ical_header, rows):
    rows_html = "".join(
        f'<tr class="{"rgRow" if i % 2 == 0 else "rgAltRow"}">'
        f'<td><a href="{name_url}">{name}</a></td>'
        f"<td>{date}</td>"
        f"<td>{ical}</td>"
        "</tr>"
        for i, (name, name_url, date, ical) in enumerate(rows)
    )
    return (
        '<table class="rgMasterTable"><thead><tr>'
        '<th class="rgHeader"><a href="javascript:void(0)">Name</a>'
        '<input type="button" value=" " /></th>'
        '<th class="rgHeader"><a href="javascript:void(0)">Meeting Date</a>'
        '<input type="button" value=" " /></th>'
        f'<th class="rgHeader">{ical_header}</th>'
        f"</tr></thead><tbody>{rows_html}</tbody></table>"
    )


def _ical(meeting_id):
    return (
        f'<a href="View.ashx?M=IC&amp;ID={meeting_id}&amp;GUID=X"><img alt="x" /></a>'
    )


ICAL_HEADER_SPACE = (
    '<img title="Export to Calendar" src="Images/ical.gif" '
    'alt="Export to Calendar" /><input type="button" value=" " />'
)
LEGISTAR_ROWS = [
    ("Board of Fire and Police", "DepartmentDetail.aspx?ID=1", "12/22/2026", _ical(1)),
    ("City Council", "DepartmentDetail.aspx?ID=2", "01/19/2027", _ical(2)),
    ("City Council", "DepartmentDetail.aspx?ID=2", "01/19/2027", _ical(2)),
    ("Planning", "DepartmentDetail.aspx?ID=3", "01/06/2027", "&nbsp;"),
]


def _parse_table(ical_header):
    spider = LegistarSpider(
        name="city_scrapers",
        start_urls=["https://cityscrapers.legistar.com/Calendar.aspx"],
    )
    response = HtmlResponse(
        url="https://cityscrapers.legistar.com/Calendar.aspx",
        body=_legistar_table(ical_header, LEGISTAR_ROWS),
        encoding="utf-8",
    )
    return list(spider._parse_legistar_events(response))


@pytest.mark.parametrize(
    "ical_header",
    [
        pytest.param(ICAL_HEADER_SPACE, id="single-space-input-value"),
        pytest.param(
            ICAL_HEADER_SPACE.replace('value=" "', 'value=""'), id="empty-input"
        ),
        pytest.param("ics", id="ics-text"),
        pytest.param('<img alt="ics" />', id="img-alt-ics"),
    ],
)
def test_legistar_events_ical_header_variants(ical_header):
    events = _parse_table(ical_header)
    # duplicate iCal URL is dropped; row without any iCal link is skipped
    assert [e["Name"]["label"] for e in events] == [
        "Board of Fire and Police",
        "City Council",
    ]
    assert [e["iCalendar"]["url"] for e in events] == [
        "https://cityscrapers.legistar.com/View.ashx?M=IC&ID=1&GUID=X",
        "https://cityscrapers.legistar.com/View.ashx?M=IC&ID=2&GUID=X",
    ]


def test_legistar_events_non_ical_header_with_link_not_renamed():
    # a different column whose header is only a space must not become iCalendar
    events = _parse_table('Agenda<input type="button" value=" " />')
    assert events == []
