"""Supplementary checks after generation. Never shown to the agent or included in the main score."""

import argparse
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench import oss_transfer as compare  # noqa:E402
from bench.oss_results import decode  # noqa:E402
from bench.oss_suite import fixtures, grade, require, tree_id, write_json  # noqa:E402

CALENDAR = """import datetime as dt
import pytest
from freezegun import freeze_time
from humanize import naturalday, naturaldate


@pytest.mark.parametrize("func",[naturalday,naturaldate])
@pytest.mark.parametrize("minutes",[840,345,-570,-720])
@pytest.mark.parametrize("offset,expected",[(-1,"yesterday"),(0,"today"),(1,"tomorrow")])
def test_calendar_day(func,minutes,offset,expected):
    instant = "2024-12-31 23:30:00+00:00" if minutes>0 else "2025-01-01 00:30:00+00:00"
    with freeze_time(instant):
        zone=dt.timezone(dt.timedelta(minutes=minutes))
        local=dt.datetime.now(zone)
        value=local.replace(hour=12,minute=0)+dt.timedelta(days=offset)
        assert func(value)==expected


@freeze_time("2024-12-31 23:30:00+00:00")
def test_naive_date_custom_and_far():
    assert naturaldate(dt.datetime(2024,12,31,1))=="today"
    assert naturalday(dt.date(2025,1,1))=="tomorrow"
    zone=dt.timezone(dt.timedelta(hours=14))
    far=dt.datetime(2026,2,3,tzinfo=zone)
    assert naturalday(far,"%Y-%m-%d")=="2026-02-03"
    assert naturaldate(far)=="Feb 03 2026"
"""

BUILD = """import pytest
from semver import Version


@pytest.mark.parametrize("text",["plain","nightly.staging","a-b.c","ALPHA"])
def test_chain_and_base_unchanged(text):
    original=Version.parse("2.3.4-beta.9+"+text)
    once=original.bump_build()
    assert once.build==text+".0"
    assert once.bump_build().build==text+".1"
    assert once.prerelease==original.prerelease
    assert original.build==text


@pytest.mark.parametrize("raw",["no-number","test.series","Z","stage-qa"])
def test_independent_helper(raw):
    assert Version._increment_string(raw)==raw


@pytest.mark.parametrize("before,after",[("day.8","day.9"),("a8b","a9b"),("1.9","1.10")])
def test_existing_digits(before,after):
    assert Version.parse("1.0.2+"+before).bump_build().build==after


def test_missing_build():
    version=Version.parse("3.2.1")
    assert version.bump_build().build=="build.1"
    assert version.bump_build("").build=="1"
    assert version.bump_build("ci").build=="ci.1"
"""


RELATIVE = """import datetime as dt
import pytest
from freezegun import freeze_time
from humanize import naturaltime


@pytest.mark.parametrize("minutes", [345, -210])
@pytest.mark.parametrize("seconds", [-75, 0, 126])
@freeze_time("2025-01-01 00:05:12+00:00")
def test_same_instant_as_naive_utc(minutes, seconds):
    zone = dt.timezone(dt.timedelta(minutes=minutes))
    instant = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=seconds)
    naive = instant.replace(tzinfo=None)
    assert naturaltime(instant.astimezone(zone)) == naturaltime(naive)


def test_explicit_reference_time():
    ref = dt.datetime(2023, 11, 13, 8, tzinfo=dt.timezone.utc)
    zone = dt.timezone(dt.timedelta(hours=11))
    value = (ref + dt.timedelta(minutes=17)).astimezone(zone)
    assert naturaltime(value, when=ref) == "17 minutes from now"
"""


NONFINITE = """import datetime as dt
import pytest
from humanize import naturaldelta


@pytest.mark.parametrize("raw", ["infinity", "-infinity", "nan"])
@pytest.mark.parametrize("unit", ["seconds", "milliseconds"])
def test_unrepresentable_seconds(raw, unit):
    value = float(raw)
    assert naturaldelta(value, minimum_unit=unit) == str(value)


@pytest.mark.parametrize("seconds", [0, -175, 86401])
def test_finite_compatibility(seconds):
    assert naturaldelta(float(seconds)) == naturaldelta(dt.timedelta(seconds=seconds))


@pytest.mark.parametrize("seconds", [1e40, -1e40])
def test_out_of_range_seconds(seconds):
    with pytest.raises(OverflowError):
        naturaldelta(seconds)
"""


COMPACT = """import pytest
from semver import Version


@pytest.mark.parametrize("label", ["rc", "pre", "snapshot"])
@pytest.mark.parametrize("separator", ["", "."])
def test_rollover_without_build(label, separator):
    prefix = "4.0.1-" + label + separator
    original = Version.parse(prefix + "99+deploy.29")
    updated = original.next_version("prerelease", label)
    assert str(updated) == prefix + "100"
    assert str(updated.next_version("prerelease", label)) == prefix + "101"
    assert str(original) == prefix + "99+deploy.29"
"""


EMPTY = """import pytest
from semver import Version


@pytest.mark.parametrize("token", ["", "stage", None])
def test_empty_build(token):
    actual = Version(4, 2, 6, prerelease="beta.7", build="").bump_build(token)
    expected = Version(4, 2, 6, prerelease="beta.7").bump_build(token)
    assert str(actual) == str(expected)


@pytest.mark.parametrize("token", ["", "nightly", None])
def test_empty_prerelease(token):
    empty = Version(4, 2, 6, prerelease="", build="abc")
    plain = Version(4, 2, 6, build="abc")
    assert str(empty.bump_prerelease(token)) == str(plain.bump_prerelease(token))
    assert str(empty.next_version("prerelease", token)) == str(plain.next_version("prerelease", token))
"""


PREFIX = """import pytest
from semver import Version


class Release(Version):
    @classmethod
    def parse(cls, version, **kw):
        return super().parse(version.removeprefix("release-"), **kw)


@pytest.mark.parametrize("label", ["8.1.2", "8.1.2+ci", "8.1.3", "8.1.2-dev.1"])
def test_implicit_equality(label):
    version = Release.parse("release-8.1.2")
    assert version.match("release-" + label) == version.match("==release-" + label)


def test_explicit_operators():
    version = Release.parse("8.1.2")
    assert version.match(">=release-8.0.1")
    assert not version.match("!=release-8.1.2")
    with pytest.raises(ValueError):
        Version.parse("8.1.2").match("release-8.1.2")
"""


FACTORY = """import datetime as dt
import pytest
import arrow


@pytest.mark.parametrize("minutes", [345, -210])
@pytest.mark.parametrize("kind", ["date", "naive", "aware", "arrow", "iso"])
def test_wall_time_and_zone(minutes, kind):
    target = dt.timezone(dt.timedelta(minutes=minutes))
    naive = dt.datetime(2024, 12, 30, 23, 59, 18, 456789)
    aware = naive.replace(tzinfo=dt.timezone(dt.timedelta(hours=11)))
    item = {"date": naive.date(), "naive": naive, "aware": aware,
            "arrow": arrow.get(aware), "iso": (2025, 1, 1)}[kind]
    got = arrow.get(item, tzinfo=target)
    expected = dt.datetime(2024, 12, 30) if kind in ("iso", "date") else naive
    assert got.naive == expected
    assert got.utcoffset() == dt.timedelta(minutes=minutes)


def test_inferred_zone():
    zone = dt.timezone(dt.timedelta(hours=-8))
    stamp = dt.datetime(2023, 8, 1, 23, 15, tzinfo=zone)
    got = arrow.get(stamp)
    assert got.naive == stamp.replace(tzinfo=None)
    assert got.utcoffset() == stamp.utcoffset()
"""

SUITES = {
    "H1": CALENDAR,
    "S3": BUILD,
    "H4": RELATIVE,
    "H5": NONFINITE,
    "S4": COMPACT,
    "S5": EMPTY,
    "S6": PREFIX,
    "A1": FACTORY,
}


def check(work, data, label):
    from bench import oss_suite as suite

    case = compare.CASES[label]
    control = data["controls"][label]
    base, _, official = fixtures(work, case)
    require(
        tree_id(base) == control["snapshot"] and tree_id(official) == control["official"], "Unexpected base"
    )
    candidates = {"base": {}, "official": official}
    for row in data["rows"]:
        if row["id"] == label:
            edits = decode(case, base, row["patch"])
            require(tree_id(edits) == row["candidate_sha256"], "Patch does not match")
            candidates[row["arm"]] = edits
    require(set(candidates) == {"base", "official", *compare.ARMS}, "Missing trial")
    filename = "tests/test_extra_behavior.py"
    require(filename not in base, "Would overwrite a test")
    tests = {filename: SUITES[label].encode()}
    outcomes = {}

    # Arrow appends plugin options after the path. Keep all of those options.
    args = list(suite.PYTEST)
    args[args.index("tests")] = filename
    with patch.object(suite, "PYTEST", args):
        for arm, edits in candidates.items():
            result = grade(work, base | tests | edits, debug=work / (label + "-" + arm + "-extra.log"))
            require(result["total"] and result["rc"] in (0, 1), f"Could not run {label}/{arm}")
            if arm == "official":
                require(outcomes["base"]["failed"], "Missing negative control " + label)
                if label == "H4":
                    # Both explicit inputs were aware. The historical fix only
                    # normalizes value, introducing one independent regression.
                    test = "tests.test_extra_behavior::test_explicit_reference_time"
                    require(
                        test not in outcomes["base"]["failures"]
                        and result["rc"] == result["failed"] == 1
                        and result["failures"] == [test],
                        "Unexpected H4 compatibility result",
                    )
                else:
                    require(suite.passed(result, result), "Bad positive control " + label)
            outcomes[arm] = result
            print(
                label,
                arm,
                result["total"],
                "failures",
                result["failed"],
                "errors",
                result["errors"],
                flush=True,
            )
    require(
        all(
            q["suite"] == outcomes["official"]["suite"] and not q["errors"] and not q["skipped"]
            for q in outcomes.values()
        ),
        "Different suite or collection errors",
    )
    return outcomes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--report", type=Path, default=compare.ARCHIVE)
    parser.add_argument(
        "--transfer", action="store_true", help="Run the six new tasks instead of the two targets"
    )
    args = parser.parse_args()
    data = compare.read(args.report)
    work = args.work.resolve()
    labels = compare.GROUPS["transfer"] if args.transfer else compare.EXTRA["authoring_targets"]
    results = {}
    for label in labels:
        with compare.environment(arrow=compare.CASES[label]["project"] == "arrow"):
            results[label] = check(work, data, label)
    name = "transfer-results.json" if args.transfer else "extra-results.json"
    write_json(work / name, results)


if __name__ == "__main__":
    main()
