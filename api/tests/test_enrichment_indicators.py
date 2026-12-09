"""Which indicators may leave the network for a lookup (app/enrichment/indicators.py), and `select_indicators`, which
picks them from extraction's output, called through the tool registry."""

import pytest
from sqlalchemy.orm import sessionmaker

from app.enrichment.indicators import Refused, check_indicator
from app.workflows import build_registry
from workflow_engine import ToolContext


def refusal(kind: str, value: str, internal: tuple[str, ...] = ()) -> str:
    with pytest.raises(Refused) as refused:
        check_indicator(kind, value, internal)
    return str(refused.value)


def test_public_indicators_are_normalised_as_sent():
    assert check_indicator("ip", "8.8.8.8").value == "8.8.8.8"
    assert check_indicator("ip", "2001:4860:4860:0:0:0:0:8888").value == "2001:4860:4860::8888"
    assert check_indicator("domain", "Update-Check.Example-Cdn.NET.").value == "update-check.example-cdn.net"
    assert check_indicator("domain", "bücher.de").value == "xn--bcher-kva.de"
    assert check_indicator("hash", "D41D8CD98F00B204E9800998ECF8427E").value == "d41d8cd98f00b204e9800998ecf8427e"
    assert check_indicator("sha256", "a" * 64).type == "hash"
    assert check_indicator("url", "HTTPS://Evil.Example-Cdn.net:8443/a/b?x=1").value == "https://evil.example-cdn.net:8443/a/b?x=1"
    assert check_indicator("url", "http://[2001:4860:4860::8888]/x").value == "http://[2001:4860:4860::8888]/x"
    assert check_indicator("url", "8.8.8.8/resources/12/y.ps1").value == "http://8.8.8.8/resources/12/y.ps1"
    assert check_indicator("url", "evil.example-cdn.net/x").value == "http://evil.example-cdn.net/x"
    assert check_indicator("url", "https://evil.example-cdn.net/a?b=1#token=x").value == "https://evil.example-cdn.net/a?b=1"
    assert check_indicator("domain", "faß.de").value == "xn--fa-hia.de"  # not fass.de, another domain
    assert check_indicator("ip", "2001:4860:4860::8888%eth0").value == "2001:4860:4860::8888"
    assert check_indicator("ip", "::ffff:8.8.8.8").value == "8.8.8.8"


def test_defanged_values_are_refanged():
    assert check_indicator("domain", "evil[.]example-cdn[.]net").value == "evil.example-cdn.net"
    assert check_indicator("url", "hxxps[:]//evil(.)example-cdn(.)net/payload").value == "https://evil.example-cdn.net/payload"
    assert check_indicator("ip", "8[.]8[.]8[.]8").value == "8.8.8.8"


def test_private_and_reserved_addresses_are_never_sent():
    for address in ("10.20.30.40", "192.168.1.5", "127.0.0.1", "169.254.1.1", "100.64.0.1", "192.0.2.10", "::1",
                    "fe80::1", "fc00::1", "::ffff:10.0.0.1", "64:ff9b::a00:1", "224.0.0.1", "0.0.0.0"):
        assert refusal("ip", address) == "a private or reserved address is never sent", address
    assert refusal("url", "http://10.0.0.5/admin") == "a private or reserved address is never sent"


def test_internal_and_reserved_names_are_never_sent():
    for name in ("fileserver", "host.corp", "dc01.internal", "printer.local", "x.home.arpa", "site.example", "a.test",
                 "localhost"):
        assert refusal("domain", name) in ("an internal or reserved name is never sent",
                                           "a name without a dot is internal and never sent"), name
    assert refusal("domain", "wiki.acme-intra.com", ("acme-intra.com",)) == "an internal or reserved name is never sent"
    assert refusal("domain", "acme-intra.com", ("ACME-intra.com.",)) == "an internal or reserved name is never sent"
    assert check_indicator("domain", "notacme-intra.com", ("acme-intra.com",)).value == "notacme-intra.com"
    assert refusal("url", "https://intranet.acme-intra.com/x", ("acme-intra.com",)) == "an internal or reserved name is never sent"
    # A newline inside the name must not hide an internal suffix (a regex `$` matches before one).
    for name in ("server.acme-intra\n.com", "printer.local\n.com", "dc01.corp\n.com"):
        assert refusal("domain", name, ("acme-intra.com",)) == "contains spaces, control or invisible characters"
    assert refusal("domain", "dc01.corp​.com") == "contains spaces, control or invisible characters"
    # Numbers a browser reads as an IPv4 address.
    assert refusal("domain", "10.0.0.0x5") == "not a valid domain name"
    assert refusal("url", "http://0xa.0.0.0x1/") == "not a valid domain name"


def test_malformed_or_unsupported_values_are_refused_with_the_reason():
    assert refusal("domain", "a/../b.com") == "not a valid domain name"
    assert refusal("domain", "evil.com?x") == "not a valid domain name"
    assert refusal("domain", "-bad-.com") == "not a valid domain name"
    assert refusal("domain", "1.2.3.4") == "not a valid domain name"
    assert refusal("ip", "999.1.1.1") == "not an IP address"
    assert refusal("hash", "a" * 128) == "SHA-512 hashes aren't looked up"
    assert refusal("hash", "abc") == "not an MD5, SHA-1 or SHA-256 hash"
    assert refusal("hash", "z" * 32) == "not a hash (hexadecimal)"
    assert refusal("url", "ftp://files.example-cdn.net/a") == "only http and https URLs are looked up"
    assert refusal("url", "10.0.0.5/admin.php") == "a private or reserved address is never sent"
    assert refusal("url", "https://user:secret@evil.example-cdn.net/") == "a URL with a user name or password is never sent"
    assert refusal("url", "https://evil.example-cdn.net:99999/") == "not a valid URL"
    assert refusal("url", "https://evil.example-cdn.net/a b") == "contains spaces, control or invisible characters"
    assert refusal("hash", "a" * 32 + "\n" + "a" * 31) == "contains spaces, control or invisible characters"
    assert refusal("url", "https://x.example-cdn.net/" + "a" * 2100) == "longer than 2048 bytes"
    assert refusal("file_path", "C:\\Users\\Public\\a.exe") == "file paths aren't looked up"
    assert refusal("email", "a@b.com") == "indicators of type 'email' aren't looked up"
    assert refusal("domain", "  ") == "empty"


@pytest.fixture
def select(db_session, test_settings):
    settings = test_settings.model_copy(update={"lookup_internal_domains": "acme-intra.com"})
    registry = build_registry(sessionmaker(db_session.get_bind()), settings)

    def call(**given):
        tool = registry.get("select_indicators")
        assert tool.for_agents
        return tool.run(tool.input_model.model_validate(given), ToolContext(run_id=1, step_id="pick")).model_dump(mode="json")

    return call


def test_select_indicators_picks_from_extraction_output_and_says_why_the_rest_were_left_out(select):
    iocs = [
        {"type": "hash", "value": "A" * 64, "sentence": "The loader's SHA-256 was AAAA…"},
        {"type": "domain", "value": "update-check[.]example-cdn[.]net", "sentence": "It beaconed to …"},
        {"type": "domain", "value": "Update-Check.example-cdn.net", "sentence": "again, written differently"},
        {"type": "ip", "value": "10.20.30.40", "sentence": "an internal host"},
        {"type": "file_path", "value": "C:\\Users\\Public\\a.exe", "sentence": "dropped to …"},
        {"type": "domain", "value": "sp.acme-intra.com", "sentence": "the victim's SharePoint"},
        {"type": "url", "value": "hxxps://update-check.example-cdn.net/p", "sentence": "…"},
    ]

    result = select(items=iocs, limit=2)

    assert result["indicators"] == [{"type": "hash", "value": "a" * 64},
                                    {"type": "domain", "value": "update-check.example-cdn.net"}]
    assert [(item["value"], item["reason"]) for item in result["left_out"]] == [
        ("10.20.30.40", "a private or reserved address is never sent"),
        ("C:\\Users\\Public\\a.exe", "file paths aren't looked up"),
        ("sp.acme-intra.com", "an internal or reserved name is never sent"),
        ("hxxps://update-check.example-cdn.net/p", "over the limit of 2"),
    ]
    assert result["left_out_count"] == 4


def test_select_indicators_keeps_only_the_types_asked_for_and_caps_what_it_lists(select):
    many = [{"type": "ip", "value": f"10.0.{n // 250}.{n % 250}"} for n in range(300)]
    result = select(items=[{"type": "hash", "value": "b" * 40}, *many], types=["ip"])

    assert result["indicators"] == []
    assert result["left_out"][0] == {"type": "hash", "value": "b" * 40, "reason": "hash indicators weren't asked for"}
    assert (len(result["left_out"]), result["left_out_count"]) == (100, 301)
