from homestate.address import address_key, normalize_email, normalize_phone, normalize_street


def test_street_normalization():
    assert normalize_street("12 North Main Street Apt 4") == ("12 N MAIN ST", "4")
    assert normalize_street("0012 Oak Avenue")[0] == "12 OAK AVE"


def test_address_key_dedups_variants():
    assert address_key("123 Maple Drive", "20850-1234") == address_key("123 MAPLE DR.", "20850")


def test_contact_normalization():
    assert normalize_phone("(301) 555-0101") == "+13015550101"
    assert normalize_phone("123") is None
    assert normalize_email(" Foo@Example.COM ") == "foo@example.com"
