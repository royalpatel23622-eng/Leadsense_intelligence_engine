import pytest

from app.security import UnsafeURLError, assert_public_url, is_blocked_ip, normalize_url


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "172.16.3.4", "192.168.1.1", "169.254.169.254", "0.0.0.0", "100.64.0.1",
                                "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1", "::ffff:10.1.1.1", "224.0.0.1", "240.0.0.1", "192.0.2.1"])
def test_blocked_ips(ip):
    assert is_blocked_ip(ip)


@pytest.mark.parametrize("ip", ["93.184.216.34", "8.8.8.8", "2606:4700:4700::1111"])
def test_public_ips_allowed(ip):
    assert not is_blocked_ip(ip)


@pytest.mark.parametrize("url", [
    "http://localhost/", "http://LOCALHOST:8000/x", "http://127.0.0.1/", "http://127.1/", "http://2130706433/", "http://0x7f000001/",
    "http://[::1]/", "http://10.0.0.1/", "http://169.254.169.254/latest/meta-data/", "http://[::ffff:127.0.0.1]/", "http://foo.localhost/",
    "http://printer.local/", "http://0.0.0.0/",
])
async def test_private_targets_rejected(url):
    with pytest.raises(UnsafeURLError):
        await assert_public_url(url)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/", "javascript:alert(1)", "gopher://x/", "data:text/html,hi",
                                 "http://user:pass@example.com/", "", "   ", "http://", "http://exa mple.com", "x" * 3000])
async def test_bad_schemes_and_forms_rejected(url):
    with pytest.raises(UnsafeURLError):
        await assert_public_url(url)


async def test_public_literal_ip_allowed():
    t = await assert_public_url("http://93.184.216.34/page")
    assert t.ips == ("93.184.216.34",)


async def test_private_allowed_only_with_explicit_flag():
    t = await assert_public_url("http://127.0.0.1:8080/", allow_private=True)
    assert t.port == 8080


def test_normalize_adds_https_and_strips_fragment():
    assert normalize_url("Example.com/a#frag") == "https://example.com/a"
    assert normalize_url("https://example.com:443/") == "https://example.com/"
    assert normalize_url("http://example.com:8080/x?y=1") == "http://example.com:8080/x?y=1"
