import pytest

from ndcx import ndc


@pytest.mark.parametrize("raw, layout, ndc11, ndc12", [
    ("0999-0101-30", "4-4-2", "00999010130", "000999010130"),
    ("12345-678-01", "5-3-2", "12345067801", "012345067801"),
    ("54321-0012-1", "5-4-1", "54321001201", "054321001201"),
    ("54321-0012-01", "5-4-2", "54321001201", "054321001201"),
    ("54321001201", "5-4-2", "54321001201", "054321001201"),
])
def test_package_layouts(raw, layout, ndc11, ndc12):
    n = ndc.package(raw)
    assert (n.layout, n.ndc11, n.ndc12, n.product11) == (layout, ndc11, ndc12, ndc11[:9])
    assert n.as_delivered == raw and not n.repaired


def test_unhyphenated_ten_digits_is_ambiguous_not_guessed():
    with pytest.raises(ndc.NDCError) as e:
        ndc.package("1234567890")
    assert e.value.reason == "ndc_ambiguous_10_digit"


def test_eleven_digit_code_that_lost_leading_zeros_is_restored_and_flagged():
    n = ndc.package("999010130")
    assert n.ndc11 == "00999010130" and n.repaired


@pytest.mark.parametrize("raw, reason", [
    ("", "ndc_missing"), (None, "ndc_missing"), ("ABC", "ndc_not_numeric"), ("12-34-56", "ndc_bad_layout"),
    ("123456789012", "ndc_bad_layout"), ("1234-567-89", "ndc_bad_layout"),
])
def test_rejections(raw, reason):
    with pytest.raises(ndc.NDCError) as e:
        ndc.package(raw)
    assert e.value.reason == reason


def test_six_digit_labeler_has_ndc12_but_no_ndc11():
    n = ndc.package("123456-7890-12")
    assert n.ndc11 is None and n.ndc12 == "123456789012"


def test_product_and_segments():
    assert ndc.product("0999-0101") == "009990101"
    assert ndc.product("12345-678") == "123450678"
    with pytest.raises(ndc.NDCError):
        ndc.product("123450678")
    assert ndc.from_segments("999", "101", "30").ndc11 == "00999010130"
    assert ndc.hyphenate11("00999010130") == "00999-0101-30"
