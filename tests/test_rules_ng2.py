"""Independent protobuf decoding and updater-contract regression tests."""
import hashlib
import importlib.util
import ipaddress
import json
from pathlib import Path
import tempfile
import unittest
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("builder", ROOT / "scripts/build_rules_ng2.py")
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)

# routercommon/common.proto field definitions, decoded by Google's protobuf
# runtime rather than by the builder's wire encoder.
f = descriptor_pb2.FileDescriptorProto(name="routercommon.proto", package="test", syntax="proto3")
def message(name, fields):
    m = f.message_type.add(name=name)
    for name, number, kind, repeated, target in fields:
        x = m.field.add(name=name, number=number, type=kind, label=3 if repeated else 1)
        if target:
            x.type_name = ".test." + target
message("Domain", [("type",1,13,False,None),("value",2,9,False,None)])
message("CIDR", [("ip",1,12,False,None),("prefix",2,13,False,None)])
message("GeoSite", [("country_code",1,9,False,None),("domain",2,11,True,"Domain")])
message("GeoIP", [("country_code",1,9,False,None),("cidr",2,11,True,"CIDR")])
message("GeoSiteList", [("entry",1,11,True,"GeoSite")])
message("GeoIPList", [("entry",1,11,True,"GeoIP")])
pool = descriptor_pool.DescriptorPool()
pool.Add(f)
def decode(name, data):
    cls = message_factory.GetMessageClass(pool.FindMessageTypeByName("test." + name))
    return cls.FromString(data)

class RulesTest(unittest.TestCase):
    def test_site_wire_types(self):
        value = decode("GeoSiteList", b.compile_site({"demo": ["keyword:needle", "domain:example.org", "full:a.example.org"]}))
        self.assertEqual(value.entry[0].country_code, "DEMO")
        self.assertEqual([(r.type,r.value) for r in value.entry[0].domain], [(0,"needle"),(2,"example.org"),(3,"a.example.org")])

    def test_ip_wire_prefixes(self):
        ns = [ipaddress.ip_network("0.0.0.0/0"),ipaddress.ip_network("2001:db8::/32")]
        value = decode("GeoIPList",b.compile_ip({"demo":ns}))
        self.assertEqual([(r.ip,r.prefix) for r in value.entry[0].cidr],[(n.network_address.packed,n.prefixlen) for n in ns])

    def test_normalization(self):
        self.assertEqual(b.site_rules(b"[AutoProxy0.2.9]\n*.EXAMPLE.org\nexample.org # comment",plain=True),["domain:example.org"])
        self.assertEqual(b.normalize_remote_site(b"+.Example.org\nexact.example.org\nregex:x.*", "remote_666os_site"),["domain:example.org","full:exact.example.org"])
        with self.assertRaises(ValueError):
            b.ip_rules(b"1.2.3.4/24")
        with self.assertRaises(ValueError):
            b.site_rules(b"<html>error</html>",plain=True)
        with self.assertRaises(ValueError):
            b.normalize_remote_site(b"include:unresolved", "remote_v2fly_dlc")

    def test_legacy_corruption_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/"gfwlist.gz").write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError,"MD5"):
                b.legacy_file(p,"gfwlist.gz",{"gfwlist":{"name":"gfwlist.gz","md5":"0"*32,"count":1}})

    def test_legacy_index_and_no_runtime_mirror(self):
        root=ROOT/"rules_ng"
        manifest=json.loads((root/"rules.json.js").read_text(encoding="utf8"))
        for meta in manifest.values():
            name=meta["name"]
            b.legacy_file(root,name,manifest)
        total=sum(ipaddress.ip_network(line).num_addresses for line in (root/"chnroute.txt").read_text().splitlines())
        self.assertEqual(int(manifest["chnroute"]["count_ip"]),total)
        self.assertNotIn("[autoproxy",__import__("gzip").decompress((root/"gfwlist.gz").read_bytes()).decode().lower())
        provenance=json.loads((ROOT/"rules_ng2/meta/build.json").read_text(encoding="utf8"))
        self.assertEqual(provenance["legacy_manifest_canonical_sha256"],hashlib.sha256(json.dumps(manifest,sort_keys=True,separators=(",", ":")).encode()).hexdigest())
        self.assertGreater(len(provenance["remote_sources"]),40)
        self.assertFalse(any("hq450/fancyss" in url for url in provenance["remote_sources"]))
        for value in provenance["remote_sources"].values():
            self.assertRegex(value["sha256"],r"^[0-9a-f]{64}$")

    def test_all_artifacts(self):
        root=ROOT/"rules_ng2"
        counts=json.loads((root/"meta/rule_counts.json").read_text(encoding="utf8"))
        self.assertRegex(counts["date"],r"^\d{4}-\d{2}-\d{2}$")
        self.assertGreater(counts["generated_at"],0)
        for filename, meta in counts["dat"].items():
            data=(root/"dat"/filename).read_bytes()
            self.assertEqual(hashlib.md5(data).hexdigest(),meta["md5"])
            self.assertEqual(len(data),meta["size"])
        site=decode("GeoSiteList",(root/"dat/geosite.dat").read_bytes())
        ip=decode("GeoIPList",(root/"dat/geoip.dat").read_bytes())
        sites={c.country_code.lower():c for c in site.entry}
        ips={c.country_code.lower():c for c in ip.entry}
        self.assertEqual(set(sites),set(counts["site"]))
        self.assertEqual(set(ips),set(counts["ip"]))
        pubg = counts["preset"]["pubg"]
        self.assertEqual(pubg["site_assets"], ["pubg"])
        self.assertEqual(pubg["ip_assets"], [])
        self.assertEqual(pubg["total"], len(sites["pubg"].domain))
        self.assertEqual(b.site_rules((ROOT/"config/site/pubg.txt").read_bytes()),
                         b.site_rules((root/"site/pubg.txt").read_bytes()))
        self.assertIn((3, "pubg1.battleye.com"), [(d.type, d.value) for d in sites["pubg"].domain])
        for code,c in sites.items():
            self.assertEqual(len(c.domain),counts["site"][code]["total"])
            expected=b.site_rules((root/"site"/(code+".txt")).read_bytes())
            labels={0:"keyword",1:"regexp",2:"domain",3:"full"}
            self.assertEqual(sorted(labels[r.type]+":"+r.value for r in c.domain),expected)
        for code,c in ips.items():
            nets=[ipaddress.ip_network((ipaddress.ip_address(r.ip),r.prefix)) for r in c.cidr]
            self.assertEqual([str(n) for n in nets],[str(n) for n in b.ip_rules((root/"ip"/(code+".txt")).read_bytes())])
            self.assertEqual(len(nets),counts["ip"][code]["total"])
            for v in (4,6):
                self.assertEqual(sum(n.version==v for n in nets),counts["ip"][code]["ipv"+str(v)])
            if code=="cn":
                self.assertEqual(sum(n.num_addresses for n in nets if n.version==4),counts["ip"][code]["ipv4_ips"])
        for key in ("cn","gfw","block-list","rotlist","cdn-test","apple-cn","google-cn"):
            self.assertGreater(counts["site"][key]["total"],0)
        for p in json.loads((root/"meta/presets.json").read_text(encoding="utf8")):
            sc=sum(counts["site"][k]["total"] for k in p.get("site",[]))
            ic=sum(counts["ip"][k]["total"] for k in p.get("ip",[]))
            self.assertEqual(counts["preset"][p["id"]]["total"],sc+ic)

if __name__=="__main__":
    unittest.main()
