"""Look up everything about an IP address.

Offline part (always works): version, address type (private / public / CGNAT /
documentation / ...), integer / hex / binary forms, reverse-DNS name, CIDR maths,
IPv6 tunnels (6to4, Teredo, IPv4-mapped).

Online part (free services, no API key):
  * ipwho.is, ipinfo.io, ip-api.com  -> location, ISP, ASN, timezone, proxy / hosting flags
  * rdap.org (RDAP = modern whois)   -> owner, registry, IP range, abuse contact, dates
  * internetdb.shodan.io             -> ports / CVEs that Shodan has seen on the address
  * DNS blacklists (DNSBL)           -> is the address listed for spam / abuse
  * reverse DNS (PTR) with forward confirmation

Everything is gathered in parallel and merged into one `Report`.
"""

import concurrent.futures as cf
import datetime as _dt
import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

from . import APP_NAME, VERSION

USER_AGENT = f"{APP_NAME}/{VERSION} (+python urllib)"
DEFAULT_TIMEOUT = 8.0

# --------------------------------------------------------------------------------------
# Special address ranges (IANA IPv4 / IPv6 special-purpose registries), most specific first
# --------------------------------------------------------------------------------------
SPECIAL_RANGES = [
    # IPv4
    ("0.0.0.0/32", "Unspecified address", "This host on this network"),
    ("0.0.0.0/8", "Reserved (\"this network\")", "RFC 791"),
    ("10.0.0.0/8", "Private network", "RFC 1918 - home / office LAN"),
    ("100.64.0.0/10", "Shared address space (CGNAT)", "RFC 6598 - carrier-grade NAT used by ISPs"),
    ("127.0.0.0/8", "Loopback", "RFC 1122 - this computer itself"),
    ("169.254.0.0/16", "Link-local (APIPA)", "RFC 3927 - auto address when DHCP fails"),
    ("172.16.0.0/12", "Private network", "RFC 1918 - home / office LAN"),
    ("192.0.0.0/24", "IETF protocol assignments", "RFC 6890"),
    ("192.0.2.0/24", "Documentation (TEST-NET-1)", "RFC 5737 - only for examples"),
    ("192.31.196.0/24", "AS112-v4", "RFC 7535"),
    ("192.52.193.0/24", "AMT", "RFC 7450"),
    ("192.88.99.0/24", "6to4 relay anycast (deprecated)", "RFC 7526"),
    ("192.168.0.0/16", "Private network", "RFC 1918 - home / office LAN"),
    ("192.175.48.0/24", "Direct delegation AS112 service", "RFC 7534"),
    ("198.18.0.0/15", "Benchmarking", "RFC 2544 - network device testing"),
    ("198.51.100.0/24", "Documentation (TEST-NET-2)", "RFC 5737 - only for examples"),
    ("203.0.113.0/24", "Documentation (TEST-NET-3)", "RFC 5737 - only for examples"),
    ("224.0.0.0/4", "Multicast", "RFC 5771"),
    ("255.255.255.255/32", "Limited broadcast", "RFC 919"),
    ("240.0.0.0/4", "Reserved (future use)", "RFC 1112"),
    # IPv6
    ("::/128", "Unspecified address", "RFC 4291"),
    ("::1/128", "Loopback", "RFC 4291 - this computer itself"),
    ("::ffff:0:0/96", "IPv4-mapped address", "RFC 4291"),
    ("64:ff9b::/96", "NAT64 (IPv4-IPv6 translation)", "RFC 6052"),
    ("64:ff9b:1::/48", "Local-use NAT64", "RFC 8215"),
    ("100::/64", "Discard-only", "RFC 6666"),
    ("2001::/32", "Teredo tunnel", "RFC 4380"),
    ("2001:2::/48", "Benchmarking", "RFC 5180"),
    ("2001:db8::/32", "Documentation", "RFC 3849 - only for examples"),
    ("2001:10::/28", "ORCHID (deprecated)", "RFC 4843"),
    ("2001:20::/28", "ORCHIDv2", "RFC 7343"),
    ("2001::/23", "IETF protocol assignments", "RFC 2928"),
    ("2002::/16", "6to4 tunnel", "RFC 3056"),
    ("3fff::/20", "Documentation", "RFC 9637 - only for examples"),
    ("5f00::/16", "Segment routing (SRv6) SIDs", "RFC 9602"),
    ("fc00::/7", "Unique local address (private)", "RFC 4193 - IPv6 private LAN"),
    ("fe80::/10", "Link-local", "RFC 4291"),
    ("fec0::/10", "Site-local (deprecated)", "RFC 3879"),
    ("ff00::/8", "Multicast", "RFC 4291"),
]
_SPECIAL = [(ipaddress.ip_network(n), name, note) for n, name, note in SPECIAL_RANGES]

RIR_BY_WHOIS = {
    "whois.arin.net": "ARIN (North America)",
    "whois.ripe.net": "RIPE NCC (Europe, Middle East, Central Asia)",
    "whois.apnic.net": "APNIC (Asia-Pacific)",
    "whois.lacnic.net": "LACNIC (Latin America, Caribbean)",
    "whois.afrinic.net": "AFRINIC (Africa)",
}

# DNS blacklists checked for IPv4 addresses: (zone, readable name)
DNSBL_ZONES = [
    ("zen.spamhaus.org", "Spamhaus ZEN"),
    ("bl.spamcop.net", "SpamCop"),
    ("dnsbl.sorbs.net", "SORBS"),
    ("psbl.surriel.com", "PSBL"),
    ("dnsbl-1.uceprotect.net", "UCEPROTECT L1"),
    ("dnsbl.dronebl.org", "DroneBL"),
    ("all.s5h.net", "s5h.net"),
    ("b.barracudacentral.org", "Barracuda"),
]


class TargetError(ValueError):
    """The text given is neither an IP address nor a resolvable host name."""


# --------------------------------------------------------------------------------------
# Input parsing
# --------------------------------------------------------------------------------------
class Target:
    """What the user typed, turned into an address (plus a network / host name if given)."""

    def __init__(self, text, ip, network=None, hostname=None, resolved=None):
        self.text = text
        self.ip = ip                  # ipaddress.IPv4Address / IPv6Address
        self.network = network        # ipaddress network when a /prefix was given
        self.hostname = hostname      # when a domain / URL was given
        self.resolved = resolved or []  # every address the host name resolved to


def _strip_input(text):
    text = (text or "").strip().strip("\"'")
    if "://" in text:                                   # a URL -> its host
        text = urllib.parse.urlsplit(text).hostname or ""
    elif text.startswith("[") and "]" in text:          # [2001:db8::1]:443
        text = text[1:text.index("]")]
    elif text.count(":") == 1:                          # 1.2.3.4:80  or  example.com:443
        host, _, port = text.partition(":")
        if port.isdigit():
            text = host
    return text.strip().rstrip(".")


def parse_target(text, resolve=True):
    """Turn user input into a Target.

    Accepts: 8.8.8.8 | 2001:4860::8888 | 8.8.8.0/24 | 1.2.3.4:80 | [::1]:443 |
             134744072 (integer) | example.com | https://example.com/page
    """
    raw = text
    text = _strip_input(text)
    if not text:
        raise TargetError("Please enter an IP address or a domain name.")

    if "/" in text:
        try:
            iface = ipaddress.ip_interface(text)
        except ValueError as e:
            raise TargetError(f"Not a valid IP network: {text} ({e})") from None
        return Target(raw, iface.ip, network=iface.network)

    try:
        return Target(raw, ipaddress.ip_address(text))
    except ValueError:
        pass

    if text.isdigit():
        n = int(text)
        if n <= 0xFFFFFFFF:
            return Target(raw, ipaddress.IPv4Address(n))
        if n < 2 ** 128:
            return Target(raw, ipaddress.IPv6Address(n))

    if not re.fullmatch(r"[A-Za-z0-9_\-.\u00a1-\uffff]+", text) or ("." not in text and text != "localhost"):
        raise TargetError(f"\"{text}\" is not an IP address or a domain name.")
    if not resolve:
        raise TargetError(f"\"{text}\" is a host name and lookups are offline.")

    try:
        infos = socket.getaddrinfo(text, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError) as e:
        raise TargetError(f"Could not resolve \"{text}\": {e}") from None
    addrs = []
    for info in infos:
        a = ipaddress.ip_address(info[4][0].split("%")[0])
        if a not in addrs:
            addrs.append(a)
    if not addrs:
        raise TargetError(f"\"{text}\" has no IP address.")
    addrs.sort(key=lambda a: a.version)                 # prefer IPv4
    return Target(raw, addrs[0], hostname=text.lower(), resolved=addrs)


# --------------------------------------------------------------------------------------
# Offline analysis
# --------------------------------------------------------------------------------------
def classify(ip):
    """(type name, explanation, is_public) for an address."""
    probe = ip
    if ip.version == 6 and ip.ipv4_mapped:              # judge ::ffff:a.b.c.d by its IPv4 part
        name, note, public = classify(ip.ipv4_mapped)
        return f"IPv4-mapped - {name}", note, public
    for net, name, note in _SPECIAL:
        if net.version == probe.version and probe in net:
            return name, note, False
    if ip.is_global:
        return "Public (global)", "Routable on the Internet", True
    if ip.is_private:
        return "Private / reserved", "Not routable on the Internet", False
    return "Reserved", "Not routable on the Internet", False


def _ipv4_class(ip):
    first = int(ip) >> 24
    if first < 128:
        return "A (default mask 255.0.0.0)"
    if first < 192:
        return "B (default mask 255.255.0.0)"
    if first < 224:
        return "C (default mask 255.255.255.0)"
    if first < 240:
        return "D (multicast)"
    return "E (experimental)"


def analyze_address(ip):
    """Facts that need no network at all."""
    kind, note, public = classify(ip)
    info = {
        "IP address": str(ip),
        "Version": f"IPv{ip.version}",
        "Type": kind,
        "Meaning": note,
        "Public (routable)": public,
    }
    if ip.version == 4:
        info["Class"] = _ipv4_class(ip)
        info["Binary"] = ".".join(f"{int(o):08b}" for o in str(ip).split("."))
        info["Hex"] = "0x" + f"{int(ip):08X}"
        info["Integer"] = int(ip)
        info["IPv4-mapped IPv6"] = f"::ffff:{ip}"
        info["6to4 prefix"] = str(ipaddress.IPv6Network(((0x2002 << 112) | (int(ip) << 80), 48)))
    else:
        info["Compressed"] = ip.compressed
        info["Exploded"] = ip.exploded
        info["Hex"] = "0x" + f"{int(ip):032X}"
        info["Integer"] = int(ip)
        if ip.ipv4_mapped:
            info["Embedded IPv4 (mapped)"] = str(ip.ipv4_mapped)
        if ip.sixtofour:
            info["Embedded IPv4 (6to4)"] = str(ip.sixtofour)
        if ip.teredo:
            server, client = ip.teredo
            info["Teredo server"] = str(server)
            info["Teredo client (real IPv4)"] = str(client)
        if ip.scope_id:
            info["Scope / zone"] = ip.scope_id
        iid = int(ip) & ((1 << 64) - 1)
        if not ip.is_multicast and (iid >> 24) & 0xFFFF == 0xFFFE:   # EUI-64 interface ID
            mac = (((iid >> 40) << 24) | (iid & 0xFFFFFF)) ^ (0x02 << 40)
            info["MAC (from EUI-64)"] = ":".join(f"{(mac >> s) & 0xFF:02x}" for s in range(40, -8, -8))
    info["Reverse DNS name"] = ip.reverse_pointer
    flags = [name for name, on in (
        ("multicast", ip.is_multicast), ("private", ip.is_private), ("global", ip.is_global),
        ("loopback", ip.is_loopback), ("link-local", ip.is_link_local),
        ("reserved", ip.is_reserved), ("unspecified", ip.is_unspecified),
    ) if on]
    info["Flags"] = flags
    return info


def analyze_network(net):
    """Subnet maths for a CIDR like 192.168.1.0/24."""
    total = net.num_addresses
    info = {
        "CIDR": str(net),
        "Network address": str(net.network_address),
        "Prefix length": f"/{net.prefixlen}",
        "Netmask": str(net.netmask),
        "Wildcard (host mask)": str(net.hostmask),
        "Total addresses": f"{total:,}",
    }
    if net.version == 4:
        info["Broadcast address"] = str(net.broadcast_address)
        if net.prefixlen >= 31:
            first, last, usable = net.network_address, net.broadcast_address, total
        else:
            first, last, usable = net.network_address + 1, net.broadcast_address - 1, total - 2
    else:
        first, last, usable = net.network_address, net[-1], total
    info["First usable host"] = str(first)
    info["Last usable host"] = str(last)
    info["Usable hosts"] = f"{usable:,}"
    if net.version == 4 and net.prefixlen >= 8:
        info["Netmask (binary)"] = ".".join(f"{int(o):08b}" for o in str(net.netmask).split("."))
    return info


# --------------------------------------------------------------------------------------
# Networking helpers
# --------------------------------------------------------------------------------------
def http_json(url, timeout=DEFAULT_TIMEOUT, accept="application/json"):
    """GET a URL and parse the JSON body (also for 4xx answers that carry JSON)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as e:
        body = e.read(1024 * 1024)
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            raise RuntimeError(f"HTTP {e.code} {e.reason}") from None
        if isinstance(data, dict):
            data.setdefault("_http_status", e.code)
        return data
    except urllib.error.URLError as e:
        raise RuntimeError(f"cannot connect ({e.reason})") from None
    except (TimeoutError, socket.timeout):
        raise RuntimeError("timed out") from None
    try:
        return json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        raise RuntimeError("the answer was not JSON") from None


def _asn(value):
    """'AS15169 Google LLC' / 15169 / 'AS15169' -> ('AS15169', 'Google LLC')."""
    if value in (None, ""):
        return None, None
    m = re.match(r"\s*(?:AS)?(\d+)\s*(.*)", str(value), re.I)
    if not m:
        return None, str(value)
    return f"AS{m.group(1)}", (m.group(2).strip() or None)


def _flag_emoji(cc):
    if not cc or len(cc) != 2 or not cc.isalpha():
        return None
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in cc.upper())


def _fmt_offset(seconds):
    sign = "+" if seconds >= 0 else "-"
    seconds = abs(int(seconds))
    return f"UTC{sign}{seconds // 3600:02d}:{seconds % 3600 // 60:02d}"


def _parse_offset(text):
    m = re.fullmatch(r"(?:UTC)?\s*([+-])(\d{1,2}):?(\d{2})?", str(text or "").strip())
    if not m:
        return None
    secs = int(m.group(2)) * 3600 + int(m.group(3) or 0) * 60
    return -secs if m.group(1) == "-" else secs


# ---- geolocation providers: each returns a dict in one common shape -------------------
def geo_ipwhois(ip, timeout=DEFAULT_TIMEOUT):
    d = http_json(f"https://ipwho.is/{ip}", timeout)
    if not d.get("success", False):
        raise RuntimeError(d.get("message") or "no data")
    conn = d.get("connection") or {}
    tz = d.get("timezone") or {}
    asn, _ = _asn(conn.get("asn"))
    return {
        "continent": d.get("continent"), "continent_code": d.get("continent_code"),
        "country": d.get("country"), "country_code": d.get("country_code"),
        "region": d.get("region"), "region_code": d.get("region_code"), "city": d.get("city"),
        "postal": d.get("postal"), "lat": d.get("latitude"), "lon": d.get("longitude"),
        "is_eu": d.get("is_eu"), "capital": d.get("capital"),
        "calling_code": ("+" + str(d["calling_code"])) if d.get("calling_code") else None,
        "flag": (d.get("flag") or {}).get("emoji"),
        "timezone": tz.get("id"), "tz_abbr": tz.get("abbr"), "is_dst": tz.get("is_dst"),
        "utc_offset": _parse_offset(tz.get("utc")) if tz.get("utc") else tz.get("offset"),
        "local_time": tz.get("current_time"),
        "asn": asn, "org": conn.get("org"), "isp": conn.get("isp"), "domain": conn.get("domain"),
    }


def geo_ipinfo(ip, timeout=DEFAULT_TIMEOUT):
    d = http_json(f"https://ipinfo.io/{ip}/json", timeout)
    if d.get("bogon"):
        raise RuntimeError("bogon (not a public address)")
    if "error" in d:
        err = d["error"]
        raise RuntimeError(err.get("message") if isinstance(err, dict) else str(err))
    lat = lon = None
    try:
        lat, lon = (float(x) for x in str(d.get("loc") or "").split(",", 1))
    except ValueError:
        pass
    asn, as_name = _asn(d.get("org"))
    return {
        "country_code": d.get("country"), "region": d.get("region"), "city": d.get("city"),
        "postal": d.get("postal"), "lat": lat, "lon": lon, "timezone": d.get("timezone"),
        "hostname": d.get("hostname"), "asn": asn, "as_name": as_name, "org": as_name,
        "anycast": d.get("anycast"),
    }


IPAPI_FIELDS = ("status,message,continent,continentCode,country,countryCode,region,regionName,city,"
                "district,zip,lat,lon,timezone,offset,currency,isp,org,as,asname,reverse,mobile,proxy,"
                "hosting,query")


def geo_ipapi(ip, timeout=DEFAULT_TIMEOUT):
    # the free tier of ip-api.com is only served over plain http
    d = http_json(f"http://ip-api.com/json/{ip}?fields={IPAPI_FIELDS}", timeout)
    if d.get("status") != "success":
        raise RuntimeError(d.get("message") or "no data")
    asn, as_org = _asn(d.get("as"))
    return {
        "continent": d.get("continent"), "continent_code": d.get("continentCode"),
        "country": d.get("country"), "country_code": d.get("countryCode"),
        "region": d.get("regionName"), "region_code": d.get("region"), "city": d.get("city"),
        "district": d.get("district"), "postal": d.get("zip"), "lat": d.get("lat"), "lon": d.get("lon"),
        "timezone": d.get("timezone"), "utc_offset": d.get("offset"), "currency": d.get("currency"),
        "isp": d.get("isp"), "org": d.get("org") or as_org, "asn": asn,
        "as_name": d.get("asname"), "hostname": d.get("reverse"),
        "mobile": d.get("mobile"), "proxy": d.get("proxy"), "hosting": d.get("hosting"),
    }


GEO_PROVIDERS = [("ipwho.is", geo_ipwhois), ("ipinfo.io", geo_ipinfo), ("ip-api.com", geo_ipapi)]


def merge_geo(results):
    """results: [(provider, dict)] in priority order -> one dict (first non-empty value wins)."""
    merged = {}
    for _name, data in results:
        for k, v in data.items():
            if v not in (None, "") and k not in merged:
                merged[k] = v
    return merged


# ---- RDAP (whois) ----------------------------------------------------------------------
def _vcard(entity):
    out = {}
    arr = entity.get("vcardArray")
    if not (isinstance(arr, list) and len(arr) == 2 and isinstance(arr[1], list)):
        return out
    for item in arr[1]:
        if not isinstance(item, list) or len(item) < 4:
            continue
        key, params, value = item[0], item[1] or {}, item[3]
        if key == "adr":
            label = params.get("label") if isinstance(params, dict) else None
            if not label and isinstance(value, list):
                label = ", ".join(str(x) for x in value if x and not isinstance(x, list))
            value = (label or "").replace("\n", ", ")
        elif key == "tel" and isinstance(value, str):
            value = value.replace("tel:", "")
        if isinstance(value, list):
            value = " ".join(str(x) for x in value if x)
        if value:
            out.setdefault(key, value)
    return out


def _walk_entities(entities, found=None):
    found = found if found is not None else []
    for e in entities or []:
        if isinstance(e, dict):
            found.append(e)
            _walk_entities(e.get("entities"), found)
    return found


def parse_rdap(d):
    """Pick the useful bits out of an RDAP IP-network answer."""
    if d.get("errorCode") or d.get("_http_status"):
        raise RuntimeError(d.get("title") or (d.get("description") or ["no data"])[0])
    info = {}
    info["Network name"] = d.get("name")
    info["Handle"] = d.get("handle")
    if d.get("startAddress") and d.get("endAddress"):
        info["IP range"] = f"{d['startAddress']} - {d['endAddress']}"
    cidrs = []
    for c in d.get("cidr0_cidrs") or []:
        prefix = c.get("v4prefix") or c.get("v6prefix")
        if prefix is not None and c.get("length") is not None:
            cidrs.append(f"{prefix}/{c['length']}")
    if not cidrs and d.get("startAddress") and d.get("endAddress"):
        try:
            start, end = ipaddress.ip_address(d["startAddress"]), ipaddress.ip_address(d["endAddress"])
            cidrs = [str(n) for n in ipaddress.summarize_address_range(start, end)][:8]
        except (ValueError, TypeError):
            pass
    info["CIDR"] = cidrs
    info["Allocation type"] = d.get("type")
    info["Country"] = d.get("country")
    info["Parent handle"] = d.get("parentHandle")
    port43 = (d.get("port43") or "").lower()
    info["Registry (RIR)"] = RIR_BY_WHOIS.get(port43, port43 or None)

    for ev in d.get("events") or []:
        action, date = ev.get("eventAction"), (ev.get("eventDate") or "")[:10]
        if action == "registration":
            info["Registered"] = date
        elif action == "last changed":
            info["Last changed"] = date

    entities = _walk_entities(d.get("entities"))
    by_role = {}
    for e in entities:
        for role in e.get("roles") or []:
            by_role.setdefault(role, e)
    owner = by_role.get("registrant") or by_role.get("administrative")
    if owner:
        card = _vcard(owner)
        info["Owner"] = card.get("fn") or owner.get("handle")
        info["Owner address"] = card.get("adr")
    abuse = by_role.get("abuse")
    if abuse:
        card = _vcard(abuse)
        info["Abuse contact"] = card.get("fn")
        info["Abuse email"] = card.get("email")
        info["Abuse phone"] = card.get("tel")
    tech = by_role.get("technical")
    if tech:
        card = _vcard(tech)
        info["Tech email"] = card.get("email")
    remarks = []
    for r in d.get("remarks") or []:
        for line in r.get("description") or []:
            if line and len(remarks) < 3:
                remarks.append(str(line).strip())
    info["Remarks"] = remarks
    return info


def rdap_lookup(ip, timeout=DEFAULT_TIMEOUT):
    d = http_json(f"https://rdap.org/ip/{ip}", timeout, accept="application/rdap+json, application/json")
    return parse_rdap(d)


# ---- Shodan InternetDB --------------------------------------------------------------------
def internetdb_lookup(ip, timeout=DEFAULT_TIMEOUT):
    d = http_json(f"https://internetdb.shodan.io/{ip}", timeout)
    if d.get("_http_status") == 404 or d.get("detail"):
        return {"ports": [], "hostnames": [], "tags": [], "vulns": [], "cpes": [], "_none": True}
    return {k: d.get(k) or [] for k in ("ports", "hostnames", "tags", "vulns", "cpes")}


# ---- DNS based checks ----------------------------------------------------------------------
def reverse_dns(ip):
    """PTR name, its aliases, and whether the name points back to the address (FCrDNS)."""
    try:
        name, aliases, _ = socket.gethostbyaddr(str(ip))
    except (socket.herror, socket.gaierror, OSError):
        return {"PTR (hostname)": None, "Aliases": [], "Forward-confirmed": None}
    confirmed = False
    try:
        for info in socket.getaddrinfo(name, None, proto=socket.IPPROTO_TCP):
            if ipaddress.ip_address(info[4][0].split("%")[0]) == ip:
                confirmed = True
                break
    except (socket.gaierror, OSError, ValueError):
        pass
    return {"PTR (hostname)": name, "Aliases": aliases, "Forward-confirmed": confirmed}


def dnsbl_query(ip, zone):
    """'listed' / 'clean' / 'error: ...' for one blacklist (IPv4 only)."""
    query = ".".join(reversed(str(ip).split("."))) + "." + zone
    try:
        answer = socket.gethostbyname(query)
    except socket.gaierror as e:
        if e.errno in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA", -5), 11001, 11004):
            return "clean"
        return "error: lookup failed"
    except OSError:
        return "error: lookup failed"
    if answer.startswith("127.255.255.") or not answer.startswith("127."):
        return "error: query refused (public DNS resolver)"
    return f"listed ({answer})"


def dnsbl_check(ip, pool=None):
    if ip.version != 4:
        return {}
    own = pool is None
    pool = pool or cf.ThreadPoolExecutor(max_workers=len(DNSBL_ZONES))
    try:
        futs = {name: pool.submit(dnsbl_query, ip, zone) for zone, name in DNSBL_ZONES}
        out = {}
        for name, fut in futs.items():
            try:
                out[name] = fut.result(timeout=10)
            except cf.TimeoutError:
                out[name] = "error: timed out"
        return out
    finally:
        if own:
            pool.shutdown(wait=False)


def my_public_ip(timeout=DEFAULT_TIMEOUT):
    """This computer's public IP address as the Internet sees it."""
    errors = []
    for url, key in (("https://api64.ipify.org?format=json", "ip"),
                     ("https://api.ipify.org?format=json", "ip"),
                     ("https://ipwho.is/", "ip"),
                     ("https://ipinfo.io/json", "ip")):
        try:
            value = http_json(url, timeout).get(key)
            if value:
                return str(ipaddress.ip_address(value))
        except (RuntimeError, ValueError) as e:
            errors.append(f"{urllib.parse.urlsplit(url).hostname}: {e}")
    raise RuntimeError("Could not find your public IP - " + "; ".join(errors))


# --------------------------------------------------------------------------------------
# The report
# --------------------------------------------------------------------------------------
class Report:
    def __init__(self, target):
        self.target = target
        self.ip = target.ip
        self.label = str(target.ip)
        self.sections = {}          # section title -> {label: value}
        self.sources = {}           # service -> "ok" / error text
        self.map_url = None
        self.raw = {}

    def add(self, title, values):
        clean = {k: v for k, v in values.items() if v not in (None, "", [], {})}
        if clean:
            self.sections.setdefault(title, {}).update(clean)

    def to_dict(self):
        return {"query": self.target.text, "ip": str(self.target.ip), "sections": self.sections,
                "map": self.map_url, "sources": self.sources}

    def to_json(self, indent=2):
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False, default=str)


def _local_time(geo):
    if geo.get("local_time"):
        return str(geo["local_time"]).replace("T", " ")[:19]
    tzname = geo.get("timezone")
    if tzname:
        try:
            from zoneinfo import ZoneInfo
            return _dt.datetime.now(ZoneInfo(tzname)).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:  # noqa: BLE001 - no tz database (e.g. Windows without tzdata)
            pass
    if isinstance(geo.get("utc_offset"), (int, float)):
        now = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(seconds=geo["utc_offset"])
        return now.strftime("%Y-%m-%d %H:%M:%S")
    return None


def lookup(text, online=True, dnsbl=True, timeout=DEFAULT_TIMEOUT, progress=None):
    """Full report for an IP / CIDR / domain / URL.

    progress(message) is called as parts finish (handy for a GUI status bar).
    Raises TargetError for unusable input.
    """
    say = progress or (lambda _m: None)
    target = parse_target(text, resolve=online)
    report = Report(target)
    address = analyze_address(target.ip)
    kind, _note, public = classify(target.ip)

    # IPv6 tunnel / mapped forms carry a real IPv4 address: look that one up online
    ip = target.ip
    embedded = None
    if ip.version == 6:
        embedded = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if embedded is not None and classify(embedded)[2]:
            ip, public = embedded, True
        else:
            embedded = None

    pool = cf.ThreadPoolExecutor(max_workers=16)
    futures = {}
    if online:
        futures["reverse DNS"] = pool.submit(reverse_dns, ip)
        if public:
            for name, fn in GEO_PROVIDERS:
                futures[name] = pool.submit(fn, ip, timeout)
            futures["rdap.org"] = pool.submit(rdap_lookup, ip, timeout)
            futures["internetdb.shodan.io"] = pool.submit(internetdb_lookup, ip, timeout)
            if dnsbl and ip.version == 4:
                futures["DNS blacklists"] = pool.submit(dnsbl_check, ip)
    results = {}
    for name, fut in futures.items():
        try:
            results[name] = fut.result(timeout=timeout + 15)
            report.sources[name] = "ok"
        except cf.TimeoutError:
            report.sources[name] = "error: timed out"
        except Exception as e:  # noqa: BLE001 - one failing service must not stop the rest
            report.sources[name] = f"error: {e}"
        say(f"{name}: {report.sources[name]}")
    pool.shutdown(wait=False)
    report.raw = results

    geo_parts = [(n, results[n]) for n, _ in GEO_PROVIDERS if n in results]
    geo = merge_geo(geo_parts)
    rdap = results.get("rdap.org") or {}
    shodan = results.get("internetdb.shodan.io")
    rdns = results.get("reverse DNS") or {}
    bl = results.get("DNS blacklists") or {}

    # ---- overview -------------------------------------------------------------------
    hostname = rdns.get("PTR (hostname)") or geo.get("hostname")
    place = ", ".join(x for x in (geo.get("city"), geo.get("region"),
                                  geo.get("country") or geo.get("country_code")) if x)
    flag = geo.get("flag") or _flag_emoji(geo.get("country_code"))
    if place and flag:
        place = f"{flag}  {place}"
    risk = []
    if geo.get("proxy"):
        risk.append("Proxy / VPN / Tor")
    if geo.get("hosting"):
        risk.append("Hosting / data center")
    if geo.get("mobile"):
        risk.append("Mobile network")
    listed = [n for n, v in bl.items() if v.startswith("listed")]
    if listed:
        risk.append(f"Blacklisted on {len(listed)} list(s)")
    if shodan and shodan.get("vulns"):
        risk.append(f"{len(shodan['vulns'])} known CVE(s)")
    report.add("Overview", {
        "Query": target.text.strip(),
        "IP address": str(target.ip),
        "Details shown for": f"{ip} (the IPv4 inside this IPv6 address)" if embedded else None,
        "Hostname": hostname,
        "Type": f"IPv{ip.version} - {kind}",
        "Location": place,
        "ISP": geo.get("isp") or geo.get("org") or rdap.get("Owner"),
        "ASN": " ".join(x for x in (geo.get("asn"), geo.get("as_name")) if x),
        "Owner (whois)": rdap.get("Owner") or rdap.get("Network name"),
        "Risk signals": risk or (["None found"] if "proxy" in geo else None),
    })
    if not public:
        report.add("Overview", {"Note": "Private / special address - it has no public location or owner."})

    # ---- address --------------------------------------------------------------------
    report.add("Address", address)
    if target.network is not None:
        report.add("Network range (CIDR)", analyze_network(target.network))

    # ---- DNS --------------------------------------------------------------------------
    dns = {}
    if target.hostname:
        dns["Domain queried"] = target.hostname
        dns["All addresses of domain"] = [str(a) for a in target.resolved]
    dns.update(rdns)
    if shodan and shodan.get("hostnames"):
        dns["Hostnames seen (Shodan)"] = shodan["hostnames"][:20]
    report.add("DNS / Hostname", dns)

    # ---- location ---------------------------------------------------------------------
    if geo:
        lat, lon = geo.get("lat"), geo.get("lon")
        coords = f"{lat}, {lon}" if lat is not None and lon is not None else None
        if coords:
            report.map_url = f"https://www.google.com/maps?q={lat},{lon}"
        offset = geo.get("utc_offset")
        report.add("Location", {
            "Continent": " ".join(x for x in (geo.get("continent"),
                                              f"({geo['continent_code']})" if geo.get("continent_code") else None) if x),
            "Country": " ".join(x for x in (flag, geo.get("country"),
                                            f"({geo['country_code']})" if geo.get("country_code") else None) if x),
            "Region / state": " ".join(x for x in (geo.get("region"),
                                                   f"({geo['region_code']})" if geo.get("region_code") else None) if x),
            "City": geo.get("city"),
            "District": geo.get("district"),
            "Postal / ZIP": geo.get("postal"),
            "Coordinates": coords,
            "Map": report.map_url,
            "Time zone": " ".join(x for x in (geo.get("timezone"),
                                              f"({geo['tz_abbr']})" if geo.get("tz_abbr") else None) if x),
            "UTC offset": _fmt_offset(offset) if isinstance(offset, (int, float)) else None,
            "Local time there": _local_time(geo),
            "Currency": geo.get("currency"),
            "Calling code": geo.get("calling_code"),
            "Capital": geo.get("capital"),
            "In the EU": geo.get("is_eu"),
            "Accuracy": "City-level estimate (IP location is never exact)",
        })

    # ---- ISP / ASN ---------------------------------------------------------------------
    if geo or rdap:
        report.add("ISP / ASN", {
            "ISP": geo.get("isp"),
            "Organization": geo.get("org"),
            "ASN": geo.get("asn"),
            "AS name": geo.get("as_name"),
            "ISP domain": geo.get("domain"),
            "ASN details": f"https://bgp.he.net/{geo['asn']}" if geo.get("asn") else None,
        })

    # ---- security -----------------------------------------------------------------------
    if online and public:
        sec = {
            "Proxy / VPN / Tor": geo.get("proxy"),
            "Hosting / data center": geo.get("hosting"),
            "Mobile (cellular) network": geo.get("mobile"),
            "Anycast": geo.get("anycast"),
        }
        if shodan is not None:
            if shodan.get("_none"):
                sec["Open ports (Shodan)"] = "No data - Shodan has not seen this address"
            else:
                sec["Open ports (Shodan)"] = [str(p) for p in shodan.get("ports", [])] or "none seen"
                sec["Tags (Shodan)"] = shodan.get("tags")
                sec["Known CVEs (Shodan)"] = shodan.get("vulns", [])[:25]
                sec["Software (CPE)"] = shodan.get("cpes", [])[:15]
        if bl:
            usable = {n: v for n, v in bl.items() if not v.startswith("error")}
            if usable:
                sec["Blacklists"] = (f"Listed on {len(listed)} of {len(usable)}: " + ", ".join(listed)
                                     if listed else f"Clean on all {len(usable)} checked lists")
        sec["Abuse report to"] = rdap.get("Abuse email")
        report.add("Security", sec)

    # ---- whois --------------------------------------------------------------------------
    report.add("Whois (RDAP)", rdap)

    # ---- blacklists ----------------------------------------------------------------------
    if bl:
        report.add("DNS blacklists", bl)

    # ---- tools ---------------------------------------------------------------------------
    if public:
        report.add("More info", {
            "AbuseIPDB": f"https://www.abuseipdb.com/check/{ip}",
            "VirusTotal": f"https://www.virustotal.com/gui/ip-address/{ip}",
            "Shodan": f"https://www.shodan.io/host/{ip}",
            "Censys": f"https://search.censys.io/hosts/{ip}",
        })

    if report.sources:
        report.add("Data sources", dict(report.sources))
    return report


def format_value(value):
    """Readable text for a report value."""
    if value is True:
        return "Yes"
    if value is False:
        return "No"
    if isinstance(value, (list, tuple)):
        return ", ".join(format_value(v) for v in value)
    return str(value)
