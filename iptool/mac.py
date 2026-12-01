"""MAC address analyzer.

Give it a MAC address (any common format) and it explains it:
  * every notation (colon, Windows hyphen, Cisco dotted, bare, integer, binary)
  * unicast / multicast / broadcast, factory (UAA) or locally set (LAA - random/private MAC)
  * the maker from the IEEE registry (MA-L, MA-M, MA-S / IAB), with address and country -
    works offline from a bundled database, can update it from IEEE, and falls back to an
    online API for brand-new prefixes
  * known protocol addresses (STP, LLDP, VRRP, HSRP, IPv4/IPv6 multicast, ...) and
    virtual machines / containers (VMware, VirtualBox, Hyper-V, QEMU, Docker, ...)
  * the IPv6 link-local address / EUI-64 interface ID made from it
Also: list the devices in this computer's ARP table, and generate random MACs.
"""

import gzip
import ipaddress
import json
import math
import os
import random
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request

from . import APP_NAME
from .core import DEFAULT_TIMEOUT, USER_AGENT, http_json

BUNDLED_DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "oui.tsv.gz")

# IEEE registry files (all in the same text layout). The first one is required.
IEEE_SOURCES = [
    ("MA-L", ["https://standards-oui.ieee.org/oui/oui.txt",
              "https://raw.githubusercontent.com/netaddr/netaddr/master/netaddr/eui/oui.txt"]),
    ("MA-M", ["https://standards-oui.ieee.org/oui28/mam.txt"]),
    ("MA-S", ["https://standards-oui.ieee.org/oui36/oui36.txt"]),
    ("IAB", ["https://standards-oui.ieee.org/iab/iab.txt",
             "https://raw.githubusercontent.com/netaddr/netaddr/master/netaddr/eui/iab.txt"]),
]
BLOCK_TYPES = {24: "MA-L (large block, 16.7 million addresses)",
               28: "MA-M (medium block, 1 million addresses)",
               36: "MA-S / IAB (small block, 4,096 addresses)"}


class MacError(ValueError):
    """The text is not a MAC address."""


# --------------------------------------------------------------------------------------
# Parsing and formatting
# --------------------------------------------------------------------------------------
class Mac:
    """A parsed MAC: value (int) and size in bytes (3 = OUI only, 6 = EUI-48, 8 = EUI-64)."""

    def __init__(self, value, nbytes, text=""):
        self.value = value
        self.nbytes = nbytes
        self.text = text

    @property
    def octets(self):
        return [(self.value >> (8 * i)) & 0xFF for i in range(self.nbytes - 1, -1, -1)]

    def fmt(self, sep=":", upper=True):
        parts = [f"{o:02X}" if upper else f"{o:02x}" for o in self.octets]
        return sep.join(parts)

    def cisco(self):
        h = f"{self.value:0{self.nbytes * 2}x}"
        return ".".join(h[i:i + 4] for i in range(0, len(h), 4))

    def prefix(self, bits):
        """The first `bits` bits as an int (for registry lookups)."""
        return self.value >> (self.nbytes * 8 - bits)

    def __str__(self):
        return self.fmt()

    def __eq__(self, other):
        return isinstance(other, Mac) and (self.value, self.nbytes) == (other.value, other.nbytes)


def parse_mac(text):
    """Accepts 00:1A:2B:3C:4D:5E, 00-1a-2b-3c-4d-5e, 001a.2b3c.4d5e, 001A2B3C4D5E,
    0:1a:2b:3:4:5 (no zero padding), 8-byte EUI-64, or just the 3-byte OUI (00:1A:2B)."""
    raw = text
    t = (text or "").strip().strip("\"'")
    if not t:
        raise MacError("Please enter a MAC address.")
    if not re.fullmatch(r"[0-9A-Fa-f:\-. ]+", t):
        raise MacError(f"\"{t}\" is not a MAC address (only 0-9, A-F and : - . are allowed).")
    seps = set(re.findall(r"[:\-. ]", t))
    if len(seps) > 1:
        raise MacError(f"\"{t}\" mixes different separators.")
    if not seps:
        digits = t
    else:
        sep = seps.pop()
        groups = t.split(sep)
        if sep == ".":
            if any(len(g) != 4 for g in groups):
                raise MacError(f"\"{t}\": dotted (Cisco) form needs groups of 4 digits.")
            digits = "".join(groups)
        else:
            if any(not 1 <= len(g) <= 2 for g in groups):
                raise MacError(f"\"{t}\": each group must have 1 or 2 hex digits.")
            digits = "".join(g.zfill(2) for g in groups)
    if len(digits) not in (6, 12, 16):
        raise MacError(f"\"{t}\" has {len(digits)} hex digits - a MAC has 12 (or 6 for a vendor prefix, "
                       "16 for EUI-64).")
    return Mac(int(digits, 16), len(digits) // 2, raw)


def looks_like_mac(text):
    """True for text that is clearly meant as a MAC (used to auto-pick the MAC analyzer)."""
    t = (text or "").strip()
    try:
        m = parse_mac(t)
    except MacError:
        return False
    if m.nbytes == 8:                 # 1:2:3:4:5:6:7:8 is also a valid IPv6 address
        return False
    return bool(re.search(r"[:\-.]", t) or re.search(r"[A-Fa-f]", t)) and "::" not in t


# --------------------------------------------------------------------------------------
# Vendor database (IEEE registry)
# --------------------------------------------------------------------------------------
def app_data_dir():
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    path = os.path.join(base, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def user_db_path():
    return os.path.join(app_data_dir(), "oui.tsv.gz")


def parse_ieee_txt(text):
    """Parse an IEEE registry text file (oui.txt, mam.txt, oui36.txt, iab.txt).

    Returns [(prefix_int, bits, organization, country, address)].
    """
    rows = []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    n = len(lines)
    while i < n:
        m = re.match(r"\s*([0-9A-Fa-f]{2}-[0-9A-Fa-f]{2}-[0-9A-Fa-f]{2})\s+\(hex\)\s*(.*)", lines[i])
        if not m:
            i += 1
            continue
        oui = int(m.group(1).replace("-", ""), 16)
        name = m.group(2).strip()
        bits, prefix = 24, oui
        j = i + 1
        if j < n:
            b = re.match(r"\s*([0-9A-Fa-f]{6})(?:-([0-9A-Fa-f]{6}))?\s+\(base 16\)\s*(.*)", lines[j])
            if b:
                if b.group(2):                                   # a range inside the OUI
                    start, end = int(b.group(1), 16), int(b.group(2), 16)
                    size = end - start + 1
                    if size > 0 and size & (size - 1) == 0:
                        bits = 48 - int(math.log2(size))
                        prefix = ((oui << 24) | start) >> (48 - bits)
                name = b.group(3).strip() or name
                j += 1
        addr = []
        while j < n and lines[j].strip() and not re.match(r"\s*[0-9A-Fa-f]{2}-[0-9A-Fa-f]{2}-[0-9A-Fa-f]{2}\s+\(hex\)",
                                                          lines[j]):
            addr.append(re.sub(r"\s+", " ", lines[j].strip()))
            j += 1
        country = addr.pop() if addr and re.fullmatch(r"[A-Z]{2}", addr[-1]) else ""
        rows.append((prefix, bits, name, country, ", ".join(addr)))
        i = j
    return rows


def write_db(rows, path, source="IEEE registry", date=None):
    """Save rows as a small gzip'd TSV: prefix_hex, bits, organization, country, address."""
    import datetime as dt
    date = date or dt.date.today().isoformat()
    seen = {}
    for prefix, bits, name, country, addr in rows:
        seen[(bits, prefix)] = (name, country, addr)
    tmp = path + ".tmp"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=9) as f:
        f.write(f"# {source}\n# date: {date}\n# entries: {len(seen)}\n")
        for (bits, prefix), (name, country, addr) in sorted(seen.items()):
            clean = [s.replace("\t", " ").replace("\n", " ") for s in (name, country, addr)]
            f.write(f"{prefix:0{bits // 4}X}\t{bits}\t" + "\t".join(clean) + "\n")
    os.replace(tmp, path)
    return len(seen)


class VendorDB:
    def __init__(self, path):
        self.path = path
        self.date = None
        self.source = None
        self.tables = {24: {}, 28: {}, 36: {}}
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                if line.startswith("#"):
                    if line.startswith("# date:"):
                        self.date = line.split(":", 1)[1].strip()
                    elif self.source is None:
                        self.source = line[1:].strip()
                    continue
                parts = line.rstrip("\n").split("\t")
                if len(parts) < 3:
                    continue
                bits = int(parts[1])
                if bits in self.tables:
                    self.tables[bits][int(parts[0], 16)] = (parts[2], parts[3] if len(parts) > 3 else "",
                                                            parts[4] if len(parts) > 4 else "")

    def __len__(self):
        return sum(len(t) for t in self.tables.values())

    def lookup(self, mac):
        """Longest-prefix match: MA-S (36 bits), then MA-M (28), then MA-L (24)."""
        for bits in (36, 28, 24):
            if mac.nbytes * 8 < bits:
                continue
            hit = self.tables[bits].get(mac.prefix(bits))
            if hit:
                return bits, mac.prefix(bits), hit
        return None


_db = None
_db_lock = threading.Lock()


def vendor_db(reload=False):
    """The newest available database: the user's updated copy, else the bundled one."""
    global _db
    with _db_lock:
        if _db is not None and not reload:
            return _db
        candidates = []
        for p in (user_db_path(), BUNDLED_DB):
            if os.path.exists(p):
                try:
                    candidates.append(VendorDB(p))
                except (OSError, ValueError, EOFError):
                    pass
        _db = max(candidates, key=lambda d: (d.date or "", len(d))) if candidates else None
        return _db


def http_text(url, timeout=60, limit=64 * 1024 * 1024):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(limit).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} {e.reason}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"cannot connect ({e.reason})") from None
    except (TimeoutError, OSError) as e:
        raise RuntimeError(str(e) or "timed out") from None


def update_db(progress=None):
    """Download the current IEEE registry into the user's app-data folder. Returns a summary."""
    say = progress or (lambda _m: None)
    rows, got, failed = [], [], []
    for kind, urls in IEEE_SOURCES:
        for url in urls:
            say(f"Downloading {kind} list …")
            try:
                part = parse_ieee_txt(http_text(url))
            except RuntimeError as e:
                failed.append(f"{kind} ({urllib.parse.urlsplit(url).hostname}): {e}")
                continue
            if part:
                rows.extend(part)
                got.append(f"{kind}: {len(part):,}")
                break
    if not any(g.startswith("MA-L") for g in got):
        raise RuntimeError("Could not download the IEEE list - " + "; ".join(failed))
    count = write_db(rows, user_db_path(), source="IEEE registry (downloaded)")
    vendor_db(reload=True)
    return f"Vendor database updated: {count:,} entries ({', '.join(got)})"


def online_vendor(mac, timeout=DEFAULT_TIMEOUT):
    """Ask an online API (for prefixes newer than the local database)."""
    key = f"{mac.value >> (mac.nbytes * 8 - 24):06X}" if mac.nbytes < 6 else mac.fmt("")[:12]
    d = http_json(f"https://api.maclookup.app/v2/macs/{key}", timeout)
    if d.get("success") and d.get("found") and d.get("company"):
        return {"name": d["company"], "address": d.get("address"), "country": d.get("country"),
                "block": d.get("blockType"), "start": d.get("blockStart"), "end": d.get("blockEnd"),
                "updated": d.get("updated"), "source": "maclookup.app (online)"}
    if d.get("success") is False and d.get("error"):
        raise RuntimeError(str(d.get("error")))
    return None


# --------------------------------------------------------------------------------------
# Known special addresses
# --------------------------------------------------------------------------------------
# (mac, prefix bits, name, explanation) - most specific first
SPECIAL = [
    ("FF:FF:FF:FF:FF:FF", 48, "Broadcast", "Sent to every device on the local network (ARP, DHCP)"),
    ("00:00:00:00:00:00", 48, "All zeros", "Not a real address - unset or invalid"),
    ("01:80:C2:00:00:00", 48, "Spanning Tree (STP) bridge group", "IEEE 802.1D switches"),
    ("01:80:C2:00:00:01", 48, "Ethernet flow control (PAUSE)", "IEEE 802.3x"),
    ("01:80:C2:00:00:02", 48, "Slow protocols (LACP, OAM)", "IEEE 802.3 link aggregation"),
    ("01:80:C2:00:00:03", 48, "802.1X port authentication (EAPOL)", "IEEE 802.1X"),
    ("01:80:C2:00:00:0E", 48, "LLDP (link layer discovery)", "IEEE 802.1AB"),
    ("01:80:C2:00:00:00", 44, "IEEE 802.1 link-local group", "Never forwarded by switches"),
    ("01:00:0C:CC:CC:CC", 48, "Cisco CDP / VTP / DTP / PAgP", "Cisco discovery protocols"),
    ("01:00:0C:CC:CC:CD", 48, "Cisco PVST+", "Cisco per-VLAN spanning tree"),
    ("01:1B:19:00:00:00", 48, "Precision Time Protocol (PTP)", "IEEE 1588"),
    ("01:00:5E:00:00:00", 25, "IPv4 multicast", "Maps an IPv4 multicast group (RFC 1112)"),
    ("33:33:00:00:00:00", 16, "IPv6 multicast", "Maps an IPv6 multicast group (RFC 2464)"),
    ("00:00:5E:00:01:00", 40, "VRRP virtual router (IPv4)", "RFC 5798 - shared gateway address"),
    ("00:00:5E:00:02:00", 40, "VRRP virtual router (IPv6)", "RFC 5798 - shared gateway address"),
    ("00:00:0C:07:AC:00", 40, "Cisco HSRP v1 virtual router", "Shared gateway address"),
    ("00:00:0C:9F:F0:00", 36, "Cisco HSRP v2 virtual router", "Shared gateway address"),
    ("02:00:4C:4F:4F:50", 48, "Microsoft Loopback Adapter", "Windows virtual adapter"),
    ("02:42:00:00:00:00", 16, "Docker container", "Default Docker bridge network"),
    ("52:54:00:00:00:00", 24, "QEMU / KVM virtual machine", "Default for QEMU, KVM, Proxmox, libvirt"),
    ("00:50:56:00:00:00", 24, "VMware virtual machine", "Manually assigned VMware address"),
    ("00:0C:29:00:00:00", 24, "VMware virtual machine", "Automatically generated VMware address"),
    ("00:05:69:00:00:00", 24, "VMware virtual machine", "VMware (older products)"),
    ("00:1C:14:00:00:00", 24, "VMware virtual machine", "VMware"),
    ("08:00:27:00:00:00", 24, "VirtualBox virtual machine", "Oracle VirtualBox guest adapter"),
    ("0A:00:27:00:00:00", 24, "VirtualBox host-only adapter", "Oracle VirtualBox host side"),
    ("00:15:5D:00:00:00", 24, "Microsoft Hyper-V virtual machine", "Hyper-V / WSL2 / Windows Sandbox"),
    ("00:16:3E:00:00:00", 24, "Xen virtual machine", "Xen / AWS (older instances)"),
    ("00:1C:42:00:00:00", 24, "Parallels virtual machine", "Parallels Desktop"),
    ("00:03:FF:00:00:00", 24, "Microsoft Virtual PC / Virtual Server", "Microsoft"),
]
_SPECIAL = [(int(m.replace(":", ""), 16), bits, name, note) for m, bits, name, note in SPECIAL]

# words in the vendor name -> what kind of device it probably is
DEVICE_HINTS = [
    (("apple",), "Apple device (iPhone, iPad, Mac, Apple TV, Watch …)"),
    (("raspberry pi",), "Raspberry Pi single-board computer"),
    (("espressif", "tuya", "shelly", "sonoff", "itead", "broadlink", "wiz ", "lifx", "nanoleaf"),
     "Smart home / IoT gadget (smart plug, bulb, sensor …)"),
    (("hikvision", "dahua", "uniview", "axis communications", "reolink", "ezviz", "wyze"),
     "Security camera / CCTV / NVR"),
    (("cisco", "juniper", "aruba", "ubiquiti", "mikrotik", "routerboard", "tp-link", "netgear", "d-link",
      "tenda", "zyxel", "fortinet", "ruckus", "meraki", "cambium", "mercusys", "linksys", "draytek",
      "palo alto", "extreme networks", "arista", "sophos", "totolink", "edimax"),
     "Network equipment (router / switch / Wi-Fi access point / firewall)"),
    (("huawei", "zte", "fiberhome", "nokia shanghai bell", "sagemcom", "technicolor", "arris", "calix"),
     "ISP router / ONU / modem, or phone (telecom maker)"),
    (("samsung", "xiaomi", "oppo", "vivo mobile", "oneplus", "realme", "motorola", "google", "honor device",
      "transsion", "tecno", "infinix", "itel", "nothing technology", "nokia", "sony mobile", "lg electronics"),
     "Smartphone / tablet / TV maker"),
    (("intel", "realtek", "qualcomm", "broadcom", "mediatek", "atheros", "liteon", "azurewave", "murata",
      "marvell", "ralink", "hon hai", "foxconn", "universal global scientific", "chicony", "wistron"),
     "Network chip maker - usually a PC / laptop Wi-Fi or Ethernet card"),
    (("dell", "hewlett", "hp inc", "lenovo", "asustek", "acer", "micro-star", "gigabyte", "microsoft"),
     "Computer / laptop maker"),
    (("canon", "epson", "brother", "kyocera", "ricoh", "xerox", "lexmark"), "Printer / scanner"),
    (("amazon",), "Amazon device (Echo, Fire TV, Kindle, Ring …)"),
    (("roku", "chromecast", "nvidia"), "Streaming / media device"),
    (("nintendo", "sony interactive", "valve"), "Game console"),
    (("vmware", "pcs systemtechnik", "parallels", "xensource"), "Virtual machine"),
]


def device_hint(vendor):
    v = f"{vendor or ''} ".lower()
    for words, hint in DEVICE_HINTS:
        if any(w in v for w in words):
            return hint
    return None


def special_info(mac):
    if mac.nbytes != 6:
        return None
    for value, bits, name, note in _SPECIAL:
        if mac.value >> (48 - bits) == value >> (48 - bits):
            extra = {}
            low = mac.value & 0xFFFFFFFFFF
            if name.startswith("IPv4 multicast"):
                v = mac.value & 0x7FFFFF
                extra["IPv4 group"] = (f"224.{v >> 16}.{(v >> 8) & 0xFF}.{v & 0xFF} "
                                       "(or one of 31 other groups in 224-239.x.x.x with the same low 23 bits)")
            elif name.startswith("IPv6 multicast"):
                tail = mac.value & 0xFFFFFFFF
                extra["IPv6 group"] = str(ipaddress.IPv6Address((0xFF02 << 112) | tail)) + \
                    " (the last 32 bits of the group; scope may differ)"
                if tail >> 24 == 0xFF:
                    extra["Meaning"] = "Solicited-node group (IPv6 neighbour discovery)"
            elif name.startswith("VRRP"):
                extra["Virtual router ID (VRID)"] = low & 0xFF
            elif "HSRP v1" in name:
                extra["HSRP group"] = low & 0xFF
            elif "HSRP v2" in name:
                extra["HSRP group"] = low & 0xFFF
            return name, note, extra
    return None


# --------------------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------------------
# IEEE 802c SLAP quadrant of a locally administered unicast address, by its second hex digit
SLAP = {
    0xA: "ELI - Extended Local Identifier (2nd hex digit A)",
    0x2: "SAI - Standard Assigned Identifier (2nd hex digit 2)",
    0x6: "AAI - Administratively Assigned Identifier (2nd hex digit 6)",
    0xE: "Reserved (2nd hex digit E)",
}


def _slap_quadrant(first):
    return SLAP.get(first & 0xF)


def eui64_from_mac(mac):
    """Modified EUI-64 interface ID (RFC 4291) used by IPv6 SLAAC."""
    v = mac.value
    if mac.nbytes == 6:
        v = ((v >> 24) << 40) | (0xFFFE << 24) | (v & 0xFFFFFF)
    return v ^ (0x02 << 56)


class MacReport:
    def __init__(self, mac):
        self.mac = mac
        self.label = mac.fmt()
        self.sections = {}
        self.sources = {}
        self.map_url = None

    def add(self, title, values):
        clean = {k: v for k, v in values.items() if v not in (None, "", [], {})}
        if clean:
            self.sections.setdefault(title, {}).update(clean)

    def to_dict(self):
        return {"query": self.mac.text, "mac": self.mac.fmt(), "sections": self.sections, "sources": self.sources}

    def to_json(self, indent=2):
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False, default=str)


def analyze_mac(text, online=True, timeout=DEFAULT_TIMEOUT):
    mac = text if isinstance(text, Mac) else parse_mac(text)
    rep = MacReport(mac)
    first = mac.octets[0]
    multicast = bool(first & 1)
    local = bool(first & 2)
    broadcast = mac.nbytes == 6 and mac.value == 0xFFFFFFFFFFFF
    special = special_info(mac)
    oui_only = mac.nbytes == 3

    # ---- vendor ----------------------------------------------------------------------
    vendor = None
    db = vendor_db()
    hit = db.lookup(mac) if db else None
    if hit:
        bits, prefix, (name, country, addr) = hit
        start = prefix << (48 - bits)
        digits = f"{prefix:0{bits // 4}X}"
        vendor = {"name": name, "country": country, "address": addr, "block": BLOCK_TYPES.get(bits),
                  "prefix": ":".join(digits[i:i + 2] for i in range(0, len(digits), 2)) + f"/{bits}",
                  "start": Mac(start, 6).fmt(), "end": Mac(start | ((1 << (48 - bits)) - 1), 6).fmt(),
                  "size": f"{1 << (48 - bits):,} addresses",
                  "source": f"Offline IEEE database ({db.date})"}
        rep.sources["vendor database"] = "ok"
    elif online and not (multicast or local):
        try:
            vendor = online_vendor(mac, timeout)
            rep.sources["maclookup.app"] = "ok" if vendor else "not found"
        except RuntimeError as e:
            rep.sources["maclookup.app"] = f"error: {e}"

    vname = vendor["name"] if vendor else None
    private_reg = bool(vname and vname.strip().lower() == "private")

    # ---- kind ----------------------------------------------------------------------------
    if broadcast:
        cast = "Broadcast"
    elif multicast:
        cast = "Multicast (group address)"
    else:
        cast = "Unicast (one device)"
    if local:
        admin = "Locally administered (LAA) - set by software, not by the factory"
    else:
        admin = "Universally administered (UAA) - burned in by the manufacturer"

    likely = None
    if special:
        likely = special[0]
    elif local and not multicast:
        likely = "Random / private MAC (phone or PC Wi-Fi privacy), or a virtual / manually set address"
    elif vname:
        likely = device_hint(vname) or ("Hidden (company registered it as private)" if private_reg else None)

    rep.add("Overview", {
        "Input": str(mac.text).strip(),
        "MAC address": mac.fmt() if not oui_only else f"{mac.fmt()} (vendor prefix only)",
        "Vendor": vname or ("Not applicable (locally administered)" if local and not special else
                            "Unknown - not in the database" if not multicast else None),
        "Country": vendor.get("country") if vendor else None,
        "Type": None if oui_only else cast if multicast else
        f"{cast}, {'set by software (LAA)' if local else 'factory address (UAA)'}",
        "Probably": likely,
    })

    # ---- formats --------------------------------------------------------------------------
    rep.add("Formats", {
        "Colon (Linux / macOS)": mac.fmt(":", upper=False),
        "Hyphen (Windows)": mac.fmt("-"),
        "Colon upper-case": mac.fmt(":"),
        "Dotted (Cisco)": mac.cisco() if mac.nbytes in (6, 8) else None,
        "Bare": mac.fmt(""),
        "Integer": mac.value,
        "Binary": " ".join(f"{o:08b}" for o in mac.octets),
        "Length": {3: "24 bits (OUI only)", 6: "48 bits (EUI-48 / MAC-48)", 8: "64 bits (EUI-64)"}[mac.nbytes],
    })

    # ---- bits ---------------------------------------------------------------------------------
    bits_info = {
        "First byte": f"{first:02X} = {first:08b}",
        "I/G bit (bit 0)": f"{int(multicast)} -> {'group (multicast)' if multicast else 'individual (unicast)'}",
        "U/L bit (bit 1)": f"{int(local)} -> {'locally administered' if local else 'universally administered'}",
        "Cast": cast,
        "Administration": admin,
    }
    if local and not multicast:
        bits_info["SLAP quadrant (IEEE 802c)"] = _slap_quadrant(first)
    if not oui_only:
        bits_info["OUI (first 3 bytes)"] = Mac(mac.prefix(24), 3).fmt()
        bits_info["Device part (NIC)"] = ":".join(f"{o:02X}" for o in mac.octets[3:])
    rep.add("Address bits", bits_info)

    # ---- vendor details ---------------------------------------------------------------------
    if vendor:
        rep.add("Vendor (IEEE registry)", {
            "Organization": vname,
            "Address": vendor.get("address"),
            "Country": vendor.get("country"),
            "Block type": vendor.get("block"),
            "Assigned prefix": vendor.get("prefix"),
            "Block range": f"{vendor['start']} - {vendor['end']}" if vendor.get("start") else None,
            "Block size": vendor.get("size"),
            "Registry updated": vendor.get("updated"),
            "Note": "The company asked IEEE to hide its name" if private_reg else None,
            "Source": vendor.get("source"),
        })
    elif not multicast and not local:
        rep.add("Vendor (IEEE registry)", {
            "Organization": "Not found",
            "Tip": "The prefix may be newer than the database - use 'Update vendor database'",
            "Database": f"{len(db):,} entries, {db.date}" if db else "missing",
        })

    # ---- special / protocol ---------------------------------------------------------------
    if special:
        name, note, extra = special
        rep.add("Special address", dict({"What it is": name, "Details": note}, **extra))

    # ---- IPv6 ---------------------------------------------------------------------------------
    if mac.nbytes in (6, 8) and not multicast:
        iid = eui64_from_mac(mac)
        ipv6 = {
            "Modified EUI-64 interface ID": ":".join(f"{(iid >> s) & 0xFFFF:x}" for s in (48, 32, 16, 0)),
            "IPv6 link-local (SLAAC)": str(ipaddress.IPv6Address((0xFE80 << 112) | iid)),
            "Note": "Only if the device uses EUI-64 (most modern phones / PCs use random IPv6 IDs)",
        }
        if mac.nbytes == 8 and (mac.value >> 24) & 0xFFFF == 0xFFFE:
            ipv6["Embedded MAC-48"] = Mac(((mac.value >> 40) << 24) | (mac.value & 0xFFFFFF), 6).fmt()
        rep.add("IPv6 (EUI-64)", ipv6)

    if db:
        rep.sources.setdefault("vendor database", f"{len(db):,} entries, {db.date}")
    return rep


# --------------------------------------------------------------------------------------
# Extra tools
# --------------------------------------------------------------------------------------
def random_mac(prefix=None, local=True, multicast=False):
    """A random MAC. Default: locally administered unicast (safe for spoofing your own device)."""
    if prefix:
        p = parse_mac(prefix)
        if p.nbytes != 3:
            raise MacError("The prefix must be 3 bytes, like 00:1A:2B.")
        return Mac((p.value << 24) | random.getrandbits(24), 6)
    v = random.getrandbits(48)
    first = (v >> 40) & 0xFC
    first |= (0x02 if local else 0) | (0x01 if multicast else 0)
    return Mac((first << 40) | (v & 0xFFFFFFFFFF), 6)


_ARP_IP = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")
_ARP_MAC = re.compile(r"(?<![0-9A-Fa-f:-])((?:[0-9A-Fa-f]{1,2}[:-]){5}[0-9A-Fa-f]{1,2})(?![0-9A-Fa-f:-])")


def parse_arp_output(text):
    """[(ip, Mac, interface-or-None)] from `arp -a` (Windows / macOS / Linux) or /proc/net/arp."""
    out, iface = [], None
    for line in text.splitlines():
        low = line.strip().lower()
        if low.startswith("interface:"):                       # Windows section header
            iface = line.split(":", 1)[1].split("---")[0].strip()
            continue
        ip_m, mac_m = _ARP_IP.search(line), _ARP_MAC.search(line)
        if not (ip_m and mac_m):
            continue
        try:
            mac = parse_mac(mac_m.group(1))
        except MacError:
            continue
        if mac.value == 0:
            continue
        dev = None
        m = re.search(r"\bon\s+(\S+)", line)                   # macOS / BSD: "... on en0 ifscope"
        if m:
            dev = m.group(1)
        else:
            parts = line.split()                               # /proc/net/arp: ... HW-address Mask Device
            if len(parts) == 6 and parts[3] == mac_m.group(1):
                dev = parts[5]
        out.append((ip_m.group(1), mac, dev or iface))
    return out


def arp_table():
    """Devices this computer has recently talked to on the local network."""
    if sys.platform.startswith("linux") and os.path.exists("/proc/net/arp"):
        with open("/proc/net/arp", encoding="utf-8") as f:
            return parse_arp_output(f.read())
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = subprocess.run(["arp", "-a"], capture_output=True, text=True, timeout=15, creationflags=flags)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"Could not run 'arp -a': {e}") from None
    return parse_arp_output(res.stdout)


def search_vendor(text, limit=500):
    """Prefixes registered to companies whose name contains `text`: [(prefix, organization, country)]."""
    db = vendor_db()
    words = text.lower().split()
    if not db or not words:
        return []
    out = []
    for bits in (24, 28, 36):
        for prefix, (name, country, _addr) in db.tables[bits].items():
            low = name.lower()
            if all(w in low for w in words):
                digits = f"{prefix:0{bits // 4}X}"
                out.append((":".join(digits[i:i + 2] for i in range(0, len(digits), 2)) +
                            ("" if bits == 24 else f"/{bits}"), name, country))
    out.sort(key=lambda r: (r[1].lower(), r[0]))
    return out[:limit]


def describe_neighbours(entries):
    """[(ip, mac, vendor / kind, interface)] for display."""
    db = vendor_db()
    rows = []
    for ip, mac, dev in entries:
        first = mac.octets[0]
        sp = special_info(mac)
        if sp:
            what = sp[0]
        elif first & 2:
            what = "Random / private MAC"
        else:
            hit = db.lookup(mac) if db else None
            what = hit[2][0] if hit else "Unknown vendor"
        rows.append((ip, mac.fmt(), what, dev or ""))
    return rows
