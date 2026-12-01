import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from iptool import cli, mac  # noqa: E402

IEEE_SAMPLE = """OUI/MA-L                                                    Organization
company_id                                                  Organization
                                                            Address

B8-27-EB   (hex)\t\tRaspberry Pi Foundation
B827EB     (base 16)\t\tRaspberry Pi Foundation
\t\t\t\tMitchell Wood House
\t\t\t\tCaldecote  Cambridgeshire  CB23 7NU
\t\t\t\tUS

00-55-DA   (hex)\t\tShinko Technos co.,ltd.
100000-1FFFFF     (base 16)\t\tShinko Technos co.,ltd.
\t\t\t\tOsaka
\t\t\t\tJP

70-B3-D5   (hex)\t\tTiny Maker Ltd
F12000-F12FFF     (base 16)\t\tTiny Maker Ltd
\t\t\t\tBerlin
\t\t\t\tDE
"""


class ParseTests(unittest.TestCase):
    def test_formats(self):
        want = 0x001A2B3C4D5E
        for text in ("00:1A:2B:3C:4D:5E", "00-1a-2b-3c-4d-5e", "001a.2b3c.4d5e", "001A2B3C4D5E",
                     "0:1a:2b:3c:4d:5e", " 00 1A 2B 3C 4D 5E "):
            m = mac.parse_mac(text)
            self.assertEqual((m.value, m.nbytes), (want, 6), text)
        self.assertEqual(mac.parse_mac("00:1A:2B").nbytes, 3)
        self.assertEqual(mac.parse_mac("00:1a:2b:ff:fe:3c:4d:5e").nbytes, 8)

    def test_bad(self):
        for bad in ("", "hello", "00:1A:2B:3C:4D", "00:1A-2B:3C:4D:5E", "001.a2b.3c4d", "00:1A:2B:3C:4D:5E:6F",
                    "000:1A:2B:3C:4D:5E"):
            with self.assertRaises(mac.MacError, msg=bad):
                mac.parse_mac(bad)

    def test_looks_like_mac(self):
        self.assertTrue(mac.looks_like_mac("3c:22:fb:12:34:56"))
        self.assertTrue(mac.looks_like_mac("3c22.fb12.3456"))
        self.assertTrue(mac.looks_like_mac("3C22FB123456"))
        for not_mac in ("8.8.8.8", "2001:db8::1", "1:2:3:4:5:6:7:8", "123456123456", "google.com"):
            self.assertFalse(mac.looks_like_mac(not_mac), not_mac)

    def test_formatting(self):
        m = mac.parse_mac("3c22.fb12.3456")
        self.assertEqual(m.fmt("-"), "3C-22-FB-12-34-56")
        self.assertEqual(m.fmt(":", upper=False), "3c:22:fb:12:34:56")
        self.assertEqual(m.cisco(), "3c22.fb12.3456")


class DatabaseTests(unittest.TestCase):
    def test_bundled_db(self):
        db = mac.vendor_db()
        self.assertGreater(len(db), 30000)
        hit = db.lookup(mac.parse_mac("B8:27:EB:00:00:01"))
        self.assertEqual(hit[0], 24)
        self.assertIn("Raspberry Pi", hit[2][0])

    def test_parse_ieee_and_longest_prefix(self):
        rows = mac.parse_ieee_txt(IEEE_SAMPLE)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0], (0xB827EB, 24, "Raspberry Pi Foundation", "US",
                                   "Mitchell Wood House, Caldecote Cambridgeshire CB23 7NU"))
        self.assertEqual(rows[1][:2], (0x0055DA1, 28))          # MA-M
        self.assertEqual(rows[2][:2], (0x70B3D5F12, 36))        # MA-S
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "oui.tsv.gz")
            self.assertEqual(mac.write_db(rows + [(0x70B3D5, 24, "IEEE Registration Authority", "US", "")],
                                          path, date="2030-01-01"), 4)
            db = mac.VendorDB(path)
        self.assertEqual(db.date, "2030-01-01")
        self.assertEqual(db.lookup(mac.parse_mac("70:B3:D5:F1:23:45"))[2][0], "Tiny Maker Ltd")
        self.assertEqual(db.lookup(mac.parse_mac("70:B3:D5:00:00:01"))[2][0], "IEEE Registration Authority")
        self.assertEqual(db.lookup(mac.parse_mac("00:55:DA:1F:00:00"))[0], 28)
        self.assertIsNone(db.lookup(mac.parse_mac("00:55:DA:2F:00:00")))

    def test_search_vendor(self):
        found = mac.search_vendor("raspberry pi")
        self.assertIn("B8:27:EB", [p for p, _n, _c in found])


class AnalyzeTests(unittest.TestCase):
    def test_factory_mac(self):
        r = mac.analyze_mac("B8:27:EB:12:34:56", online=False)
        ov = r.sections["Overview"]
        self.assertIn("Raspberry Pi", ov["Vendor"])
        self.assertIn("factory", ov["Type"])
        self.assertEqual(r.sections["IPv6 (EUI-64)"]["IPv6 link-local (SLAAC)"], "fe80::ba27:ebff:fe12:3456")
        self.assertEqual(r.sections["Vendor (IEEE registry)"]["Block range"],
                         "B8:27:EB:00:00:00 - B8:27:EB:FF:FF:FF")

    def test_random_private_mac(self):
        r = mac.analyze_mac("DA:A1:19:5E:22:10", online=False)
        self.assertIn("Random / private", r.sections["Overview"]["Probably"])
        self.assertIn("ELI", r.sections["Address bits"]["SLAP quadrant (IEEE 802c)"])

    def test_special(self):
        r = mac.analyze_mac("01:00:5E:7F:00:01", online=False)
        self.assertTrue(r.sections["Special address"]["IPv4 group"].startswith("224.127.0.1"))
        r = mac.analyze_mac("33:33:00:00:00:01", online=False)
        self.assertTrue(r.sections["Special address"]["IPv6 group"].startswith("ff02::1 "))
        r = mac.analyze_mac("00:00:5E:00:01:0A", online=False)
        self.assertEqual(r.sections["Special address"]["Virtual router ID (VRID)"], 10)
        r = mac.analyze_mac("08:00:27:11:22:33", online=False)
        self.assertEqual(r.sections["Overview"]["Probably"], "VirtualBox virtual machine")
        r = mac.analyze_mac("ff:ff:ff:ff:ff:ff", online=False)
        self.assertEqual(r.sections["Overview"]["Type"], "Broadcast")

    def test_unknown_goes_online(self):
        answer = {"success": True, "found": True, "macPrefix": "F0F0F0", "company": "New Maker Inc",
                  "address": "Somewhere", "country": "SE", "blockType": "MA-L"}
        with mock.patch.object(mac, "vendor_db", return_value=None), \
                mock.patch.object(mac, "http_json", return_value=answer) as hj:
            r = mac.analyze_mac("F0:F0:F0:01:02:03", online=True)
        self.assertIn("F0F0F001", hj.call_args[0][0])
        self.assertEqual(r.sections["Overview"]["Vendor"], "New Maker Inc")
        self.assertEqual(r.sources["maclookup.app"], "ok")

    def test_eui64_input(self):
        r = mac.analyze_mac("ba:27:eb:ff:fe:12:34:56", online=False)
        self.assertEqual(r.sections["IPv6 (EUI-64)"]["Embedded MAC-48"], "BA:27:EB:12:34:56")


class ToolTests(unittest.TestCase):
    def test_random_mac(self):
        for _ in range(50):
            m = mac.random_mac()
            self.assertEqual(m.octets[0] & 0x03, 0x02)       # local, unicast
        self.assertEqual(mac.random_mac("B8:27:EB").fmt()[:8], "B8:27:EB")

    def test_arp_parsing(self):
        windows = ("Interface: 192.168.1.5 --- 0x7\n  Internet Address      Physical Address      Type\n"
                   "  192.168.1.1           b8-27-eb-12-34-56     dynamic\n"
                   "  192.168.1.255         ff-ff-ff-ff-ff-ff     static\n")
        macos = "? (10.0.0.1) at 3c:22:fb:aa:bb:cc on en0 ifscope [ethernet]\n? (10.0.0.2) at (incomplete) on en0\n"
        linux = ("IP address       HW type     Flags       HW address            Mask     Device\n"
                 "10.0.0.9         0x1         0x2         da:a1:19:5e:22:10     *        wlan0\n"
                 "10.0.0.10        0x1         0x0         00:00:00:00:00:00     *        wlan0\n")
        rows = mac.parse_arp_output(windows + macos + linux)
        self.assertEqual([(ip, m.fmt(), dev) for ip, m, dev in rows], [
            ("192.168.1.1", "B8:27:EB:12:34:56", "192.168.1.5"),
            ("192.168.1.255", "FF:FF:FF:FF:FF:FF", "192.168.1.5"),
            ("10.0.0.1", "3C:22:FB:AA:BB:CC", "en0"),
            ("10.0.0.9", "DA:A1:19:5E:22:10", "wlan0"),
        ])
        kinds = [r[2] for r in mac.describe_neighbours(rows)]
        self.assertEqual(kinds, ["Raspberry Pi Foundation", "Broadcast", "Apple, Inc.", "Random / private MAC"])

    def test_cli(self):
        import io
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            self.assertEqual(cli.main(["--no-color", "--offline", "B8-27-EB-12-34-56"]), 0)
        self.assertIn("Raspberry Pi Foundation", out.getvalue())
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            self.assertEqual(cli.main(["mac", "--no-color", "raspberry"]), 0)
        self.assertIn("B8:27:EB", out.getvalue())


if __name__ == "__main__":
    unittest.main()
