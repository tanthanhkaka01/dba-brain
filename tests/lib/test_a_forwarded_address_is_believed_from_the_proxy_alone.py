"""A forwarded client address is believed from the proxy's own address, and from nobody else.

Two nodes' consoles stand behind one reverse proxy (2.7.0.20), so every TCP peer a console sees is the
proxy. The console counts wrong passwords per address: counted by peer, one person's typos refuse the
whole office for fifteen minutes. So the proxy states the client's address in a header - and a header
is a thing anybody can write:

* believed from anybody, a caller sets it to a colleague's address and has *that* address refused, or
  changes it on every try and is never refused at all;
* believed from a network, every container on that network is "the proxy".

So it is believed from one address, which the node states (``web.proxy_address``) and the code holds
no value for; a console that states none reads no header. And of a header with several addresses only
the last is read - the one the proxy wrote itself; what stands before it came with the request.

The rule is a pure function, held here value by value. That the console's login limit follows it over
a real socket is ``tests/webhost/test_the_login_limit_counts_the_real_client_behind_the_proxy.py``.
"""

from __future__ import annotations

import pytest

from dbabrain.lib import web_proxy
from dbabrain.lib.web_proxy import ProxyAddressInvalid, client_address, parse_proxy_address

PROXY = "172.30.240.10"
PERSON = "10.20.30.44"
SOMEBODY_ELSE = "10.20.30.99"


# --------------------------------------------------------------------------- #
# happens: the proxy's word is taken
# --------------------------------------------------------------------------- #
def test_the_proxy_says_who_the_client_is():
    assert client_address(PROXY, [PERSON], PROXY) == PERSON


def test_a_dual_stack_listener_sees_the_same_proxy():
    """A socket bound to ``::`` reports an IPv4 peer as ``::ffff:a.b.c.d``. One proxy, two spellings:
    compared as text the header would be believed on one listener and ignored on the other."""
    assert client_address(f"::ffff:{PROXY}", [PERSON], PROXY) == PERSON
    assert client_address(PROXY, [f"::ffff:{PERSON}"], PROXY) == PERSON


def test_an_ipv6_client_is_a_client():
    assert client_address(PROXY, ["2001:db8::7"], PROXY) == "2001:db8::7"


# --------------------------------------------------------------------------- #
# must not happen: anybody else's header
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("peer", [PERSON, "172.30.240.11", "172.30.240.1", "127.0.0.1", "::1"])
def test_a_header_from_anybody_but_the_proxy_is_ignored(peer):
    """Another container of the same network, the network's gateway, the host itself: none is the proxy."""
    assert client_address(peer, [SOMEBODY_ELSE], PROXY) == peer


def test_with_no_proxy_stated_no_header_is_read_from_anybody():
    assert client_address(PERSON, [SOMEBODY_ELSE], "") == PERSON
    assert client_address(PROXY, [SOMEBODY_ELSE], "") == PROXY


def test_what_a_client_wrote_before_the_proxys_address_is_not_the_client():
    """The proxy this writes replaces the header. One that appended instead would send the client's own
    claim first and its address last - and the claim must lose either way."""
    assert client_address(PROXY, [f"{SOMEBODY_ELSE}, {PERSON}"], PROXY) == PERSON
    assert client_address(PROXY, [SOMEBODY_ELSE, PERSON], PROXY) == PERSON
    assert client_address(PROXY, [f"{SOMEBODY_ELSE},{SOMEBODY_ELSE}", f"1.2.3.4 , {PERSON} "], PROXY) == PERSON


# --------------------------------------------------------------------------- #
# fails: a header that names nobody
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("header", [None, [], [""], ["unknown"], [f"{PERSON}, not-an-address"], [f"{PERSON},"],
                                    ["10.20.30.44:5123"], ["10.20.30"]])
def test_a_header_that_ends_in_no_address_counts_under_the_proxy_never_under_a_guess(header):
    assert client_address(PROXY, header, PROXY) == PROXY


def test_a_peer_nobody_could_read_is_not_the_proxy():
    assert client_address("", [PERSON], PROXY) == ""
    assert client_address(None, [PERSON], PROXY) == ""


# --------------------------------------------------------------------------- #
# the field: one address, stated
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("absent", [None, "", "   "])
def test_a_node_that_states_no_proxy_has_none(absent):
    assert parse_proxy_address(absent, source="webhost_config.json") == ""


def test_the_stated_address_is_read_in_its_plain_form():
    assert parse_proxy_address(" 172.30.240.10 ", source="f") == PROXY
    assert parse_proxy_address("::ffff:172.30.240.10", source="f") == PROXY


@pytest.mark.parametrize("wider", ["172.30.240.0/24", "0.0.0.0/0", "proxy", "dbabrain_proxy.local", "*",
                                   "172.30.240.10, 172.30.240.11", ["172.30.240.10"], True, 1722302410,
                                   {"address": "172.30.240.10"}])
def test_anything_wider_than_one_address_is_refused_by_the_fields_name(wider):
    """A network, a name, a list: each would be believed for more than one proxy. None is read as
    something narrower, and none is quietly dropped - a console that started with the header ignored
    would count the whole office as one address without a word."""
    with pytest.raises(ProxyAddressInvalid) as refused:
        parse_proxy_address(wider, source="webhost_config.json")

    assert "webhost_config.json: web.proxy_address must be one IP address" in str(refused.value)


def test_the_code_holds_no_address():
    """No default: the only address ever believed is one a node stated."""
    assert web_proxy.PROXY_ADDRESS_FIELD == "proxy_address"
    assert not [name for name, value in vars(web_proxy).items()
                if isinstance(value, str) and name.isupper() and web_proxy._address(value)]
