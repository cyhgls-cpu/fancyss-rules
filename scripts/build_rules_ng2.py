#!/usr/bin/env python3
"""Build fancyss 3.6.1 geodata from direct source lists + local rules.

DAT wire layout: v2fly/v2ray-core app/router/routercommon/common.proto.
Only the scalar/string/repeated-message fields used by fancyss are emitted.
No runtime Python packages are required.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
import gzip
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.request import Request, urlopen

DOMAIN = re.compile(r"[a-z0-9._-]+", re.I)
SITE_TYPES = {"keyword": 0, "regexp": 1, "domain": 2, "full": 3}
OVERLAYS = {"cn": "chnlist.gz", "gfw": "gfwlist.gz", "apple-cn": "apple_china.txt",
            "google-cn": "google_china.txt", "cdn-test": "cdn_test.txt",
            "block-list": "block_list.txt", "rotlist": "rotlist.txt"}


def fetch(url):
    for attempt in range(3):
        try:
            with urlopen(Request(url, headers={"User-Agent": "fancyss-rules-builder"}), timeout=45) as response:
                data = response.read()
            if not data or b"<html" in data[:200].lower():
                raise ValueError("empty or HTML response: " + url)
            return data
        except Exception:
            if attempt == 2:
                raise
            time.sleep(attempt + 1)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def varint(value):
    result = bytearray()
    while value > 127:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


def blob(field, value):
    if isinstance(value, str):
        value = value.encode("utf-8")
    return varint((field << 3) | 2) + varint(len(value)) + value


def integer(field, value):
    return varint(field << 3) + varint(value) if value else b""


def clean_lines(data):
    for line in data.decode("utf-8-sig").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            yield line


def site_rules(data, plain=False):
    result = set()
    for line in clean_lines(data):
        if plain and re.fullmatch(r"\[autoproxy[^]]*\]", line, re.I):
            continue
        kind, sep, value = line.partition(":")
        if plain:
            kind, value = "domain", line.lower().lstrip("*.")
        elif not sep or kind not in SITE_TYPES:
            raise ValueError("unsupported site rule: " + line)
        if kind != "regexp":
            value = value.lower()
            if not DOMAIN.fullmatch(value) or "*" in value:
                raise ValueError("invalid domain/keyword: " + line)
        if not value or " @" in value:
            raise ValueError("empty/attributed site rule: " + line)
        result.add(kind + ":" + value)
    if not result:
        raise ValueError("empty site category")
    return sorted(result)


def ip_rules(data, collapse=False):
    networks = {ipaddress.ip_network(line, strict=True) for line in clean_lines(data)}
    if not networks:
        raise ValueError("empty IP category")
    if collapse:
        networks = set(n for version in (4, 6) for n in ipaddress.collapse_addresses(
            n for n in networks if n.version == version))
    return sorted(networks, key=lambda n: (n.version, int(n.network_address), n.prefixlen))


def compile_site(categories):
    table = []
    for code, rules in sorted(categories.items()):
        entries = []
        for rule in rules:
            kind, value = rule.split(":", 1)
            entries.append(blob(2, integer(1, SITE_TYPES[kind]) + blob(2, value)))
        table.append(blob(1, blob(1, code.upper()) + b"".join(entries)))
    return b"".join(table)


def compile_ip(categories):
    return b"".join(blob(1, blob(1, code.upper()) + b"".join(
        blob(2, blob(1, n.network_address.packed) + integer(2, n.prefixlen)) for n in rules))
        for code, rules in sorted(categories.items()))


def normalize_remote_site(data, kind):
    rules = []
    for line in clean_lines(data):
        # Match fancyss token support: regexp rules and DLC attributes are not
        # part of its normalized domain/full/keyword source format.
        if kind == "remote_domain_list_custom":
            prefix, sep, value = line.partition(",")
            mapping = {"DOMAIN": "full", "DOMAIN-SUFFIX": "domain", "DOMAIN-KEYWORD": "keyword"}
            if prefix.upper() not in mapping or not sep:
                raise ValueError("unsupported Clash rule: " + line)
            token = mapping[prefix.upper()] + ":" + value
        elif kind == "remote_v2fly_dlc":
            line = line.split(" @", 1)[0]
            if line.startswith("include:"):
                raise ValueError("DLC includes must be resolved explicitly: " + line)
            token = line if ":" in line else "domain:" + line
        else:
            if line.startswith("+."):
                token = "domain:" + line[2:]
            elif line.startswith("."):
                token = "domain:" + line[1:]
            elif ":" not in line:
                token = "full:" + line
            else:
                token = line
        if token.startswith(("regexp:", "regex:")):
            continue
        rules.extend(site_rules(token.encode()))
    if not rules:
        raise ValueError("empty remote site list")
    return sorted(set(rules))


def download_seed(root, config):
    assets = json.loads((config / "assets.json").read_text(encoding="utf-8"))
    write_json(root / "meta/assets.json", assets)
    (root / "meta/presets.json").write_bytes((config / "presets.json").read_bytes())
    urls = sorted({s["url"] for f in ("site", "ip") for a in assets[f] for s in a.get("sources", []) if "url" in s})
    with ThreadPoolExecutor(max_workers=6) as pool:
        downloaded = dict(zip(urls, pool.map(fetch, urls)))
    provenance = {url: {"sha256": hashlib.sha256(data).hexdigest()} for url, data in downloaded.items()}
    for family in ("site", "ip"):
        for asset in assets[family]:
            code = asset["id"]
            if (family == "site" and code in OVERLAYS) or (family == "ip" and code == "cn"):
                continue
            values = set()
            for source in asset.get("sources", []):
                kind = source["type"]
                if "url" in source:
                    data = downloaded[source["url"]]
                    parsed = normalize_remote_site(data, kind) if family == "site" else map(str, ip_rules(data))
                elif kind == "local_manual":
                    data = (config.parent / source["path"]).read_bytes()
                    parsed = site_rules(data) if family == "site" else map(str, ip_rules(data))
                else:
                    raise ValueError("unsupported source: " + str(source))
                values.update(parsed)
            if not values:
                raise ValueError("missing source: " + code)
            target = root / family / (code + ".txt")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("\n".join(sorted(values)) + "\n", encoding="utf-8")
    return provenance


def legacy_file(root, name, manifest):
    key = name.split(".", 1)[0]
    meta = manifest[key]
    if meta["name"] != name:
        raise ValueError("legacy filename mismatch: " + name)
    raw = (root / name).read_bytes()
    if hashlib.md5(raw).hexdigest() != meta["md5"]:
        raise ValueError("legacy MD5 mismatch: " + name)
    data = gzip.decompress(raw) if name.endswith(".gz") else raw
    if len(data.splitlines()) != int(meta["count"]):
        raise ValueError("legacy line count mismatch: " + name)
    return data


def build(seed, legacy, output, source_provenance):
    manifest = json.loads((legacy / "rules.json.js").read_text(encoding="utf-8"))
    sites = {p.stem: site_rules(p.read_bytes()) for p in sorted((seed / "site").glob("*.txt"))}
    ips = {p.stem: ip_rules(p.read_bytes()) for p in sorted((seed / "ip").glob("*.txt"))}
    for code, name in OVERLAYS.items():
        sites[code] = site_rules(legacy_file(legacy, name, manifest), plain=True)
    ips["cn"] = ip_rules(legacy_file(legacy, "chnroute.txt", manifest) + b"\n" +
                         legacy_file(legacy, "chnroute6.txt", manifest), collapse=True)
    for code, floor in {"cn": 50000, "gfw": 3000, "block-list": 100, "rotlist": 10}.items():
        if len(sites.get(code, [])) < floor:
            raise ValueError("too few rules for " + code)
    if sum(n.version == 4 for n in ips["cn"]) < 2000 or sum(n.version == 6 for n in ips["cn"]) < 500:
        raise ValueError("too few CN networks")
    old_counts = output / "meta/rule_counts.json"
    previous = json.loads(old_counts.read_text(encoding="utf-8")) if old_counts.exists() else None
    if previous:
        for family, cats in (("site", sites), ("ip", ips)):
            for code, rules in cats.items():
                old = previous[family].get(code, {}).get("total", 0)
                if old >= 20 and len(rules) < old * 0.6:
                    raise ValueError(f"large category drop: {family}/{code}: {old} -> {len(rules)}")
    assets = json.loads((seed / "meta/assets.json").read_text(encoding="utf-8"))
    presets = json.loads((seed / "meta/presets.json").read_text(encoding="utf-8"))
    for entry in assets["site"]:
        if entry["id"] in OVERLAYS:
            entry.update(mode="generated", sources=[{"type": "local_rules_ng", "path": "rules_ng/" + OVERLAYS[entry["id"]]}])
    for entry in assets["ip"]:
        if entry["id"] == "cn":
            entry.update(mode="generated", sources=[{"type": "local_rules_ng", "path": "rules_ng/chnroute.txt"},
                                                      {"type": "local_rules_ng", "path": "rules_ng/chnroute6.txt"}])
    counts = {"source": "fancyss-rules-python", "dat": {},
              "site": {k: {"total": len(v)} for k, v in sites.items()},
              "ip": {k: {"total": len(v), "ipv4": sum(n.version == 4 for n in v),
                         "ipv6": sum(n.version == 6 for n in v)} for k, v in ips.items()}, "preset": {}}
    counts["ip"]["cn"]["ipv4_ips"] = sum(n.num_addresses for n in ips["cn"] if n.version == 4)
    for p in presets:
        sc = sum(counts["site"][code]["total"] for code in p.get("site", []))
        ic = sum(counts["ip"][code]["total"] for code in p.get("ip", []))
        counts["preset"][p["id"]] = {"site_assets": p.get("site", []), "ip_assets": p.get("ip", []),
                                     "site_count": sc, "ip_count": ic, "total": sc + ic}
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".rules-ng2-", dir=output.parent) as temp:
        stage = Path(temp) / "rules_ng2"
        for directory in ("site", "ip", "dat", "meta"):
            (stage / directory).mkdir(parents=True, exist_ok=True)
        for family, cats in (("site", sites), ("ip", ips)):
            for code, rules in cats.items():
                (stage / family / (code + ".txt")).write_text("\n".join(map(str, rules)) + "\n", encoding="utf-8")
        for name, data in (("geosite.dat", compile_site(sites)), ("geoip.dat", compile_ip(ips))):
            (stage / "dat" / name).write_bytes(data)
            counts["dat"][name] = {"md5": hashlib.md5(data).hexdigest(), "size": len(data)}
        now = int(os.environ.get("SOURCE_DATE_EPOCH", time.time()))
        same = previous and {k: v for k, v in previous.items() if k not in ("date", "generated_at")} == counts
        counts.update(generated_at=previous["generated_at"] if same else now,
                      date=previous["date"] if same else datetime.fromtimestamp(now, timezone(timedelta(hours=8))).strftime("%Y-%m-%d"))
        for name, data in (("assets.json", assets), ("presets.json", presets), ("rule_counts.json", counts),
                           ("build.json", {"remote_sources": source_provenance,
                                           "legacy_manifest_canonical_sha256": hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()})):
            write_json(stage / "meta" / name, data)
        backup = Path(temp) / "previous"
        if output.exists():
            output.rename(backup)
        try:
            stage.rename(output)
        except BaseException:
            if backup.exists():
                backup.rename(output)
            raise
    print(f"Built {len(sites)} site / {len(ips)} IP categories: {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy", type=Path, default=Path("rules_ng"))
    parser.add_argument("--output", type=Path, default=Path("rules_ng2"))
    parser.add_argument("--config", type=Path, default=Path("config"))
    parser.add_argument("--source-root", type=Path, help="local normalized source directory for offline rebuilds")
    args = parser.parse_args()
    if args.source_root:
        build(args.source_root, args.legacy, args.output, {"offline": True})
    else:
        with tempfile.TemporaryDirectory(prefix="fancyss-seed-") as tmp:
            seed = Path(tmp)
            sources = download_seed(seed, args.config)
            build(seed, args.legacy, args.output, sources)


if __name__ == "__main__":
    main()
