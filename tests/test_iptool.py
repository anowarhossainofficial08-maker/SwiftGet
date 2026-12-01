import ipaddress
import json
import os
import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from iptool import cli, core  # noqa: E402

IP = ipaddress.ip_address

# Answers in the shape the real services send them (trimmed).
IPWHOIS = {
    "ip": "8.8.8.8", "success": True, "type": "IPv4", "continent": "North America",
    "continent_code": "NA", "country": "United States", "country_code": "US",
    "region": "California", "region_code": "CA", "city": "Mountain View",
    "latitude": 37.3860517, "longitude": -122.0838511, "is_eu": False, "postal": "94039",
    "calling_code": "1", "capital": "Washington D.C.",
    "flag": {"img": "https://cdn.ipwhois.io/flags/us.svg", "emoji": "🇺🇸"},
    "connection": {"asn": 15169, "org": "Google LLC", "isp": "Google LLC", "domain": "google.com"},
    "timezone": {"id": "America/Los_Angeles", "abbr": "PST", "is_dst": False, "offset": -28800,
                 "utc": "-08:00", "current_time": "2026-12-01T02:00:00-08:00"},
}
IPINFO = {"ip": "8.8.8.8", "hostname": "dns.google", "city": "Mountain View", "region": "California",
          "country": "US", "loc": "37.4056,-122.0775", "org": "AS15169 Google LLC",
          "postal": "94043", "timezone": "America/Los_Angeles", "anycast": True}
IPAPI = {"status": "success", "continent": "North America", "continentCode": "NA",
         "country": "United States", "countryCode": "US", "region": "VA", "regionName": "Virginia",
         "city": "Ashburn", "district": "", "zip": "20149", "lat": 39.03, "lon": -77.5,
         "timezone": "America/New_York", "offset": -18000, "currency": "USD", "isp": "Google LLC",
         "org": "Google Public DNS", "as": "AS15169 Google LLC", "asname": "GOOGLE",
         "reverse": "dns.google", "mobile": False, "proxy": False, "hosting": True, "query": "8.8.8.8"}
RDAP = {
    "rdapConformance": ["nro_rdap_profile_0", "rdap_level_0", "cidr0"],
    "handle": "NET-8-8-8-0-2", "startAddress": "8.8.8.0", "endAddress": "8.8.8.255",
    "ipVersion": "v4", "name": "GOGL", "type": "DIRECT ALLOCATION", "parentHandle": "NET-8-0-0-0-0",
    "cidr0_cidrs": [{"v4prefix": "8.8.8.0", "length": 24}], "port43": "whois.arin.net",
    "events": [{"eventAction": "last changed", "eventDate": "2023-12-28T17:24:56-05:00"},
               {"eventAction": "registration", "eventDate": "2023-12-28T17:24:33-05:00"}],
    "remarks": [{"title": "Registration Comments", "description": ["Google public DNS"]}],
    "entities": [{
        "handle": "GOGL", "roles": ["registrant"],
        "vcardArray": ["vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", "Google LLC"],
                                 ["adr", {"label": "1600 Amphitheatre Parkway\nMountain View\nCA\n94043\nUnited States"},
                                  "text", ["", "", "", "", "", "", ""]],
                                 ["kind", {}, "text", "org"]]],
        "entities": [{
            "handle": "ABUSE5250-ARIN", "roles": ["abuse"],
            "vcardArray": ["vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", "Abuse"],
                                     ["tel", {"type": ["work", "voice"]}, "text", "+1-650-253-0000"],
                                     ["email", {}, "text", "network-abuse@google.com"]]],
        }],
    }],
}
SHODAN = {"cpes": [], "hostnames": ["dns.google"], "ip": "8.8.8.8", "ports": [53, 443],
          "tags": [], "vulns": []}


def fake_http_json(url, timeout=None, accept=None):
    if "ipwho.is" in url:
        return IPWHOIS
    if "ipinfo.io" in url:
        return IPINFO
    if "ip-api.com" in url:
        return IPAPI
    if "rdap.org" in url:
        return RDAP
    if "internetdb" in url:
        return SHODAN
    if "ipify" in url:
        return {"ip": "8.8.8.8"}
    raise AssertionError(url)


def fake_dnsbl(ip, zone):
    return "listed (127.0.0.2)" if zone == "bl.spamcop.net" else "clean"


class ParseTests(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(core.parse_target("8.8.8.8").ip, IP("8.8.8.8"))
        self.assertEqual(core.parse_target(" 1.2.3.4:8080 ").ip, IP("1.2.3.4"))
        self.assertEqual(core.parse_target("[2001:db8::1]:443").ip, IP("2001:db8::1"))
        self.assertEqual(core.parse_target("https://1.1.1.1/dns-query").ip, IP("1.1.1.1"))
        self.assertEqual(core.parse_target("134744072").ip, IP("8.8.8.8"))
        t = core.parse_target("10.1.2.3/8")
        self.assertEqual((t.ip, str(t.network)), (IP("10.1.2.3"), "10.0.0.0/8"))

    def test_bad_input(self):
        for bad in ("", "   ", "hello world", "999.1.1.1/40", "not_a_host"):
            with self.assertRaises(core.TargetError):
                core.parse_target(bad, resolve=False)

    def test_domain_resolves(self):
        infos = [(socket.AF_INET6, 1, 6, "", ("2001:db8::5", 0, 0, 0)),
                 (socket.AF_INET, 1, 6, "", ("192.0.2.5", 0))]
        with mock.patch.object(core.socket, "getaddrinfo", return_value=infos):
            t = core.parse_target("Example.com")
        self.assertEqual(t.ip, IP("192.0.2.5"))          # IPv4 preferred
        self.assertEqual(t.hostname, "example.com")
        self.assertEqual(len(t.resolved), 2)


class OfflineTests(unittest.TestCase):
    def test_classify(self):
        cases = {
            "8.8.8.8": "Public (global)", "10.0.0.1": "Private network", "172.20.1.1": "Private network",
            "192.168.0.1": "Private network", "100.64.1.1": "Shared address space (CGNAT)",
            "127.0.0.1": "Loopback", "169.254.3.3": "Link-local (APIPA)", "224.0.0.251": "Multicast",
            "203.0.113.9": "Documentation (TEST-NET-3)", "255.255.255.255": "Limited broadcast",
            "::1": "Loopback", "fd12::1": "Unique local address (private)", "fe80::1": "Link-local",
            "2606:4700:4700::1111": "Public (global)", "2001:db8::1": "Documentation",
        }
        for addr, name in cases.items():
            self.assertEqual(core.classify(IP(addr))[0], name, addr)
        self.assertTrue(core.classify(IP("1.1.1.1"))[2])
        self.assertIn("Private network", core.classify(IP("::ffff:192.168.1.1"))[0])

    def test_address_forms(self):
        a = core.analyze_address(IP("192.168.1.10"))
        self.assertEqual(a["Hex"], "0xC0A8010A")
        self.assertEqual(a["Integer"], 3232235786)
        self.assertEqual(a["Class"][0], "C")
        self.assertEqual(a["Reverse DNS name"], "10.1.168.192.in-addr.arpa")
        v6 = core.analyze_address(IP("fe80::21a:2bff:fe3c:4d5e"))
        self.assertEqual(v6["MAC (from EUI-64)"], "00:1a:2b:3c:4d:5e")
        teredo = core.analyze_address(IP("2001:0:4136:e378:8000:63bf:3fff:fdd2"))
        self.assertEqual(teredo["Teredo client (real IPv4)"], "192.0.2.45")

    def test_network(self):
        n = core.analyze_network(ipaddress.ip_network("192.168.1.0/26"))
        self.assertEqual(n["Broadcast address"], "192.168.1.63")
        self.assertEqual(n["Usable hosts"], "62")
        self.assertEqual(n["Last usable host"], "192.168.1.62")
        self.assertEqual(n["Wildcard (host mask)"], "0.0.0.63")
        p2p = core.analyze_network(ipaddress.ip_network("10.0.0.0/31"))
        self.assertEqual(p2p["Usable hosts"], "2")

    def test_offline_report_has_no_online_parts(self):
        r = core.lookup("192.168.1.5/24", online=False)
        self.assertIn("Network range (CIDR)", r.sections)
        self.assertNotIn("Location", r.sections)
        self.assertEqual(r.sources, {})


class RdapTests(unittest.TestCase):
    def test_parse(self):
        info = core.parse_rdap(RDAP)
        self.assertEqual(info["Owner"], "Google LLC")
        self.assertEqual(info["Abuse email"], "network-abuse@google.com")
        self.assertEqual(info["Abuse phone"], "+1-650-253-0000")
        self.assertEqual(info["CIDR"], ["8.8.8.0/24"])
        self.assertEqual(info["Registered"], "2023-12-28")
        self.assertTrue(info["Registry (RIR)"].startswith("ARIN"))
        self.assertIn("Mountain View", info["Owner address"])

    def test_error(self):
        with self.assertRaises(RuntimeError):
            core.parse_rdap({"errorCode": 404, "title": "Not Found", "_http_status": 404})


class FullLookupTests(unittest.TestCase):
    def setUp(self):
        patches = [
            mock.patch.object(core, "http_json", side_effect=fake_http_json),
            mock.patch.object(core, "dnsbl_query", side_effect=fake_dnsbl),
            mock.patch.object(core, "reverse_dns", return_value={
                "PTR (hostname)": "dns.google", "Aliases": [], "Forward-confirmed": True}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_public_ip(self):
        r = core.lookup("8.8.8.8")
        ov = r.sections["Overview"]
        self.assertEqual(ov["Hostname"], "dns.google")
        self.assertIn("Mountain View", ov["Location"])          # ipwho.is wins over ip-api
        self.assertEqual(ov["ASN"], "AS15169 Google LLC")
        self.assertIn("Hosting / data center", ov["Risk signals"])
        self.assertIn("Blacklisted on 1 list(s)", ov["Risk signals"])
        loc = r.sections["Location"]
        self.assertEqual(loc["UTC offset"], "UTC-08:00")
        self.assertEqual(loc["Local time there"], "2026-12-01 02:00:00")
        self.assertEqual(r.map_url, "https://www.google.com/maps?q=37.3860517,-122.0838511")
        sec = r.sections["Security"]
        self.assertEqual(sec["Open ports (Shodan)"], ["53", "443"])
        self.assertTrue(sec["Anycast"])
        self.assertTrue(sec["Blacklists"].startswith("Listed on 1 of 8"))
        self.assertEqual(sec["Abuse report to"], "network-abuse@google.com")
        self.assertEqual(r.sections["Whois (RDAP)"]["Network name"], "GOGL")
        self.assertTrue(all(v == "ok" for v in r.sources.values()), r.sources)
        json.loads(r.to_json())                                   # serialisable

    def test_one_service_down(self):
        def flaky(url, timeout=None, accept=None):
            if "ipwho.is" in url:
                raise RuntimeError("timed out")
            return fake_http_json(url, timeout, accept)
        with mock.patch.object(core, "http_json", side_effect=flaky):
            r = core.lookup("8.8.8.8")
        self.assertEqual(r.sources["ipwho.is"], "error: timed out")
        self.assertIn("Mountain View", r.sections["Location"]["City"])   # from ipinfo.io

    def test_private_ip_skips_services(self):
        r = core.lookup("192.168.0.10")
        self.assertEqual(list(r.sources), ["reverse DNS"])
        self.assertNotIn("Location", r.sections)

    def test_6to4_uses_embedded_ipv4(self):
        r = core.lookup("2002:808:808::1")
        self.assertIn("8.8.8.8", r.sections["Overview"]["Details shown for"])
        self.assertIn("Location", r.sections)

    def test_cli_text_and_json(self):
        import io
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            self.assertEqual(cli.main(["--no-color", "8.8.8.8"]), 0)
        text = out.getvalue()
        self.assertIn("== Overview", text)
        self.assertIn("network-abuse@google.com", text)
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            cli.main(["--json", "--me"])
        self.assertEqual(json.loads(out.getvalue())["ip"], "8.8.8.8")


class HttpJsonTests(unittest.TestCase):
    """http_json against a real local server (JSON body on 200 and on 404)."""

    @classmethod
    def setUpClass(cls):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                code = 404 if "missing" in self.path else 200
                body = json.dumps({"detail": "No information available"} if code == 404 else {"ok": 1}).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def test_ok_and_404(self):
        with mock.patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}):
            self.assertEqual(core.http_json(self.base + "/x", 5), {"ok": 1})
            d = core.http_json(self.base + "/missing", 5)
        self.assertEqual(d["_http_status"], 404)


if __name__ == "__main__":
    unittest.main()
