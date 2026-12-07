"""Sampling frame of Indian websites: Tranco .in domains, NIFTY-500 company sites, top free Google Play India apps.

Each source is read from a public file or page; every request goes through Fetcher (robots.txt, one request per
second per host, generic user agent). Sectors come from simple, inspectable rules and carry their basis."""

from __future__ import annotations

import csv
import io
import random
import re
import zipfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
from bs4 import BeautifulSoup

from consentcheck import USER_AGENT
from consentcheck.crawl import normalise_domain
from consentcheck.fetch import Fetcher

TRANCO_URL = "https://tranco-list.eu/top-1m.csv.zip"
NIFTY_URL = "https://niftyindices.com/IndexConstituent/ind_nifty500list.csv"
WIKIDATA_URL = "https://query.wikidata.org/sparql"
WIKIDATA_NSE = "Q638740"  # National Stock Exchange of India
PLAY_CATEGORY_URL = "https://play.google.com/store/apps/category/{cat}?hl=en&gl=in"
HTTP_UA = USER_AGENT  # the project user agent everywhere; Wikidata accepts it

GOV_SUFFIXES = ("gov.in", "nic.in")
EDU_SUFFIXES = ("ac.in", "edu.in", "res.in")


def _under(domain: str, suffixes: tuple[str, ...]) -> bool:
    return any(domain == s or domain.endswith("." + s) for s in suffixes)
SECTORS = [
    "Government", "Education", "Financial services", "Healthcare", "E-commerce and retail", "Media and news",
    "Technology and software", "Telecommunication", "Travel and hospitality", "Automobile", "Energy and utilities",
    "Real estate and construction", "Manufacturing and industrial", "Consumer goods", "Jobs and services",
    "Entertainment and social", "Food and delivery", "Other", "Unclassified",
]

NIFTY_SECTOR = {
    "Financial Services": "Financial services",
    "Capital Goods": "Manufacturing and industrial",
    "Healthcare": "Healthcare",
    "Information Technology": "Technology and software",
    "Automobile and Auto Components": "Automobile",
    "Fast Moving Consumer Goods": "Consumer goods",
    "Oil Gas & Consumable Fuels": "Energy and utilities",
    "Power": "Energy and utilities",
    "Metals & Mining": "Manufacturing and industrial",
    "Chemicals": "Manufacturing and industrial",
    "Construction": "Real estate and construction",
    "Construction Materials": "Real estate and construction",
    "Realty": "Real estate and construction",
    "Consumer Durables": "Consumer goods",
    "Consumer Services": "E-commerce and retail",
    "Services": "Jobs and services",
    "Telecommunication": "Telecommunication",
    "Textiles": "Manufacturing and industrial",
    "Media Entertainment & Publication": "Media and news",
    "Diversified": "Other",
    "Forest Materials": "Manufacturing and industrial",
}

PLAY_CATEGORY_SECTOR = {
    "FINANCE": "Financial services", "SHOPPING": "E-commerce and retail", "EDUCATION": "Education",
    "HEALTH_AND_FITNESS": "Healthcare", "MEDICAL": "Healthcare", "TRAVEL_AND_LOCAL": "Travel and hospitality",
    "FOOD_AND_DRINK": "Food and delivery", "NEWS_AND_MAGAZINES": "Media and news", "MUSIC_AND_AUDIO": "Entertainment and social",
    "VIDEO_PLAYERS": "Entertainment and social", "ENTERTAINMENT": "Entertainment and social", "SOCIAL": "Entertainment and social",
    "COMMUNICATION": "Technology and software", "TOOLS": "Technology and software", "PRODUCTIVITY": "Technology and software",
    "BUSINESS": "Jobs and services", "AUTO_AND_VEHICLES": "Automobile", "HOUSE_AND_HOME": "Real estate and construction",
    "MAPS_AND_NAVIGATION": "Travel and hospitality", "LIFESTYLE": "Other", "PHOTOGRAPHY": "Technology and software",
    "PERSONALIZATION": "Technology and software", "BOOKS_AND_REFERENCE": "Education", "DATING": "Entertainment and social",
    "EVENTS": "Entertainment and social", "BEAUTY": "E-commerce and retail", "PARENTING": "Other", "SPORTS": "Entertainment and social",
    "WEATHER": "Other", "ART_AND_DESIGN": "Technology and software", "COMICS": "Entertainment and social",
}

# Keyword rules for the sector of a bare domain name, tried in order; first hit wins. Deliberately conservative.
DOMAIN_RULES: list[tuple[str, str]] = [
    (r"bank|finance|finserv|insur|loan|credit|capital|mutual|invest|stock|broker|wealth|nbfc|lending|payments?|fintech|forex|trading|demat", "Financial services"),
    (r"hospital|health|pharma|medic|clinic|doctor|dental|diagnos|ayur|wellness|nursing|care$", "Healthcare"),
    (r"educat|school|college|univers|academy|institute|tutor|coaching|^edu|edu$|iit|iim|exam", "Education"),
    (r"news|times|herald|daily|express|patrika|samachar|journal|gazette|radio|magazine|chronicle|tv$", "Media and news"),
    (r"shop|store|mart|buy|fashion|retail|bazaar|cart|deal|outlet|jewel|furniture|mall", "E-commerce and retail"),
    (r"travel|hotel|trips?$|flight|holiday|resort|yatra|airline|airways|rail|bus$|tours?$", "Travel and hospitality"),
    (r"food|restaurant|recipe|kitchen|cafe|pizza|biryani|dine|grocer|swiggy|zomato", "Food and delivery"),
    (r"job|career|naukri|recruit|hire|staffing|manpower|resume", "Jobs and services"),
    (r"realty|estate|homes?|propert|builder|housing|construct|infra|cement", "Real estate and construction"),
    (r"auto|motor|car$|cars$|bike|tractor|vehicle|tyres?$", "Automobile"),
    (r"power|energy|solar|electric|petro|coal", "Energy and utilities"),
    (r"telecom|broadband|fiber|fibre|jio|airtel", "Telecommunication"),
    (r"tech|soft|cloud|digital|web|host|cyber|systems|infotech|domain|code", "Technology and software"),
    (r"industr|engineer|manufactur|chemical|textile|steel|plast|machin|export|exim|pump", "Manufacturing and industrial"),
    (r"movie|film|music|song|game|cricket|sport|bollywood|video|stream|ott|cinema|entertain", "Entertainment and social"),
]
GENERIC_POLICY_HOSTS = (
    "google.com", "sites.google.com", "docs.google.com", "github.io", "github.com", "notion.site", "notion.so", "wixsite.com",
    "blogspot.com", "wordpress.com", "weebly.com", "firebaseapp.com", "web.app", "pages.dev", "netlify.app", "vercel.app",
    "termly.io", "iubenda.com", "freeprivacypolicy.com", "app-privacy-policy.com", "flycricket.io", "apple.com", "facebook.com",
)


@dataclass(slots=True)
class FrameRow:
    domain: str
    stratum: str  # government | education | in_general | nifty500 | play_india
    sector: str
    sector_basis: str  # nifty industry | play category | domain rule | tld | none
    sources: str  # semicolon list: tranco, nifty500, play
    tranco_rank: str = ""
    name: str = ""
    detail: str = ""  # NIFTY industry, Play category or app id
    policy_hint: str = ""  # a policy URL taken from a public listing, if any
    site_source: str = ""  # how the domain was found for NIFTY rows: wikidata | guessed and checked
    flag: str = ""  # piracy | betting | adult, set by `sample flag` (see flags.py)


FRAME_FIELDS = [f.name for f in fields(FrameRow)]


# ---- Tranco -----------------------------------------------------------------------------------------------

def parse_tranco(data: bytes) -> list[tuple[int, str]]:
    """Rows of a Tranco list, as a zip with one CSV (rank,domain) or the bare CSV."""
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            data = z.read(z.namelist()[0])
    out = []
    for line in data.decode("utf-8", "replace").splitlines():
        rank, _, dom = line.partition(",")
        if rank.isdigit() and dom:
            out.append((int(rank), dom.strip().lower()))
    return out


def tranco_stratum(domain: str) -> str | None:
    """None when the domain is not an Indian country domain."""
    if _under(domain, GOV_SUFFIXES):
        return "government"
    if _under(domain, EDU_SUFFIXES):
        return "education"
    if domain.endswith(".in"):
        return "in_general"
    return None


def sector_from_domain(domain: str) -> tuple[str, str]:
    """(sector, basis). The label is read from the domain name only, so many domains stay Unclassified."""
    if _under(domain, GOV_SUFFIXES):
        return "Government", "tld"
    if _under(domain, EDU_SUFFIXES):
        return "Education", "tld"
    if domain.endswith(".bank.in"):
        return "Financial services", "tld"
    name = re.sub(r"\.(co|org|net|com|gov|ac|edu|res|nic)?\.?in$", "", domain)
    for pattern, sector in DOMAIN_RULES:
        if re.search(pattern, name):
            return sector, "domain rule"
    return "Unclassified", "none"


def tranco_frame(rows: list[tuple[int, str]], general: int = 2500, government: int = 500, education: int = 250) -> list[FrameRow]:
    """Top Indian country domains by rank: `general` plain .in domains, with government and education strata apart."""
    quota = {"in_general": general, "government": government, "education": education}
    taken = {k: 0 for k in quota}
    out = []
    for rank, dom in rows:
        stratum = tranco_stratum(dom)
        if stratum is None or taken[stratum] >= quota[stratum] or dom.count(".") > 3:
            continue
        taken[stratum] += 1
        sector, basis = sector_from_domain(dom)
        out.append(FrameRow(dom, stratum, sector, basis, "tranco", tranco_rank=str(rank)))
    return out


# ---- NIFTY-500 --------------------------------------------------------------------------------------------

def parse_nifty(text: str) -> list[dict]:
    return [r for r in csv.DictReader(io.StringIO(text.lstrip("﻿"))) if r.get("Symbol")]


def wikidata_websites(nifty: list[dict], client: httpx.Client) -> dict[str, str]:
    """Official websites from Wikidata, matched on the ISIN and on the NSE ticker. Returns {symbol: url}."""
    isin_to_symbol = {r["ISIN Code"]: r["Symbol"] for r in nifty}
    values = " ".join(f'"{i}"' for i in isin_to_symbol)
    by_isin = (
        "SELECT ?key ?site WHERE { VALUES ?key { %s } ?item wdt:P946 ?key . ?item wdt:P856 ?site . }" % values
    )
    by_ticker = (
        "SELECT ?key ?site WHERE { ?item p:P414 ?st . ?st ps:P414 wd:%s . ?st pq:P249 ?key . ?item wdt:P856 ?site . }" % WIKIDATA_NSE
    )
    found: dict[str, str] = {}
    for query, lookup in ((by_isin, isin_to_symbol), (by_ticker, {r["Symbol"]: r["Symbol"] for r in nifty})):
        resp = client.post(WIKIDATA_URL, data={"query": query}, headers={"Accept": "text/csv", "User-Agent": HTTP_UA}, timeout=120)
        resp.raise_for_status()
        for row in csv.DictReader(io.StringIO(resp.text)):
            symbol = lookup.get(row["key"])
            if symbol and symbol not in found:
                found[symbol] = row["site"]
    return found


NAME_NOISE = re.compile(r"\b(ltd|limited|pvt|private|corporation|corp|company|co|inc|industries|the|of|and|&|\(i\)|\(india\))\b\.?", re.I)


def name_tokens(company: str) -> list[str]:
    cleaned = NAME_NOISE.sub(" ", company)
    return [t for t in re.findall(r"[a-z0-9]+", cleaned.lower()) if t]


def domain_guesses(company: str) -> list[str]:
    toks = name_tokens(company)
    if not toks:
        return []
    bases = ["".join(toks), "".join(toks[:2])] + ([toks[0]] if len(toks[0]) >= 4 else [])
    out = []
    for b in dict.fromkeys(bases):
        out += [f"{b}.com", f"{b}.in", f"{b}.co.in"]
    return out


def page_matches_company(html: str, company: str) -> bool:
    """A guessed site is accepted only when its title or site name carries the company's distinctive name."""
    soup = BeautifulSoup(html[:200_000], "lxml")
    heads = [soup.title.get_text(" ") if soup.title else ""]
    for key in ("og:site_name", "og:title", "application-name"):
        tag = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
        if tag and tag.get("content"):
            heads.append(tag["content"])
    blob = re.sub(r"[^a-z0-9]+", "", " ".join(heads).lower())
    toks = name_tokens(company)
    if not toks:
        return False
    return "".join(toks[:2]) in blob  # both of the first two name words, so "Action" alone does not match "Action Construction Equipment"


def nifty_frame(nifty: list[dict], websites: dict[str, str], guessed: dict[str, str]) -> tuple[list[FrameRow], list[dict]]:
    rows, missing = [], []
    for r in nifty:
        symbol = r["Symbol"]
        url, how = (websites.get(symbol), "wikidata") if symbol in websites else (guessed.get(symbol), "guessed and checked")
        if not url:
            missing.append(r)
            continue
        industry = r["Industry"].strip()
        rows.append(FrameRow(
            normalise_domain(url), "nifty500", NIFTY_SECTOR.get(industry, "Other"), "nifty industry", "nifty500",
            name=r["Company Name"].strip(), detail=industry, site_source=how,
        ))
    return rows, missing


def resolve_guesses(missing: list[dict], workers: int = 24, progress=None) -> dict[str, str]:
    """Guess a domain from the company name, fetch its home page politely and keep it only if the page names the company."""
    from concurrent.futures import ThreadPoolExecutor

    def one(r: dict) -> tuple[str, str | None]:
        with Fetcher(min_interval=1.0, timeout=10) as f:
            for dom in domain_guesses(r["Company Name"]):
                res = f.fetch(f"https://{dom}/")
                if not res.ok and res.outcome == "error" and "unreachable" in res.reason:
                    res = f.fetch(f"https://www.{dom}/")
                if res.ok and page_matches_company(res.html, r["Company Name"]):
                    return r["Symbol"], normalise_domain(res.final_url)
        return r["Symbol"], None

    out: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for symbol, dom in pool.map(one, missing):
            if dom:
                out[symbol] = dom
            if progress:
                progress(symbol, dom)
    return out


# ---- Google Play India ------------------------------------------------------------------------------------

PLAY_CATEGORIES = list(PLAY_CATEGORY_SECTOR)


def parse_play_category(html: str, limit: int = 12) -> list[str]:
    """App ids of the first carousel of a category page, which is the Top free chart."""
    ids = re.findall(r"/store/apps/details\?id=([A-Za-z0-9._]+)", html)
    return list(dict.fromkeys(ids))[:limit]


def parse_play_details(html: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    policy = None
    for a in soup.find_all("a", href=True):
        if (a.get("aria-label") or "").lower().startswith("privacy policy"):
            policy = a["href"].strip()
            break
    dev = soup.find("meta", attrs={"name": "appstore:developer_url"})
    title = soup.find("meta", attrs={"property": "og:title"})
    name = re.sub(r"\s*-\s*Apps on Google Play\s*$", "", title["content"]) if title and title.get("content") else ""
    return {"policy_url": policy, "developer_url": dev["content"].strip() if dev and dev.get("content") else None, "name": name}


def is_generic_host(url: str) -> bool:
    host = urlsplit(url).netloc.lower().removeprefix("www.")
    return any(host == h or host.endswith("." + h) for h in GENERIC_POLICY_HOSTS)


def play_frame(apps: list[dict]) -> list[FrameRow]:
    """One row per developer domain. A policy hosted on a generic service falls back to the developer's own site."""
    out = []
    for app in apps:
        policy, dev = app.get("policy_url"), app.get("developer_url")
        site = policy if policy and not is_generic_host(policy) else dev if dev and not is_generic_host(dev) else None
        if not site:
            continue
        sector = PLAY_CATEGORY_SECTOR.get(app["category"], "Other")
        out.append(FrameRow(
            normalise_domain(site), "play_india", sector, "play category", "play",
            name=app.get("name", ""), detail=f'{app["category"]}:{app["app_id"]}', policy_hint=policy or "",
        ))
    return out


def fetch_play_apps(per_category: int = 12, categories: list[str] | None = None, progress=None) -> list[dict]:
    """Top free apps per category in India: category pages, then each app's page, politely and within robots.txt."""
    apps, seen = [], set()
    with Fetcher(min_interval=1.0, timeout=60) as f:
        for cat in categories or PLAY_CATEGORIES:
            res = f.fetch(PLAY_CATEGORY_URL.format(cat=cat))
            if not res.ok:
                if progress:
                    progress(cat, f"category {res.outcome}: {res.reason}")
                continue
            for app_id in parse_play_category(res.html, per_category):
                if app_id in seen:
                    continue
                seen.add(app_id)
                page = f.fetch(f"https://play.google.com/store/apps/details?id={quote(app_id)}&hl=en&gl=in")
                if not page.ok:
                    continue
                info = parse_play_details(page.html)
                apps.append({"app_id": app_id, "category": cat, **info})
                if progress:
                    progress(cat, app_id)
    return apps


# ---- merge and write --------------------------------------------------------------------------------------

def merge_frame(*parts: list[FrameRow]) -> list[FrameRow]:
    """One row per domain; sources are joined, the more specific sector wins (nifty, then play, then domain rule)."""
    rank = {"nifty industry": 0, "play category": 1, "tld": 2, "domain rule": 3, "none": 4}
    merged: dict[str, FrameRow] = {}
    for part in parts:
        for row in part:
            cur = merged.get(row.domain)
            if cur is None:
                merged[row.domain] = row
                continue
            sources = sorted(set(cur.sources.split(";")) | set(row.sources.split(";")))
            better = row if rank[row.sector_basis] < rank[cur.sector_basis] else cur
            keep_stratum = cur.stratum if cur.stratum in ("government", "education") else better.stratum
            merged[row.domain] = FrameRow(
                row.domain, keep_stratum, better.sector, better.sector_basis, ";".join(sources),
                tranco_rank=cur.tranco_rank or row.tranco_rank, name=cur.name or row.name,
                detail=cur.detail or row.detail, policy_hint=cur.policy_hint or row.policy_hint,
                site_source=cur.site_source or row.site_source,
            )
    return list(merged.values())


def write_frame(path: Path, rows: list[FrameRow]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FRAME_FIELDS)
        w.writeheader()
        w.writerows(asdict(r) for r in rows)


def read_frame(path: Path) -> list[FrameRow]:
    with Path(path).open(newline="", encoding="utf-8") as fh:
        return [FrameRow(**row) for row in csv.DictReader(fh)]


def pilot_sample(rows: list[FrameRow], quotas: dict[str, int], seed: int = 2026) -> list[FrameRow]:
    """Seeded random draw per stratum. A domain in several sources is drawn once, under its first stratum."""
    rng = random.Random(seed)
    chosen: list[FrameRow] = []
    taken: set[str] = set()
    for stratum, n in quotas.items():
        pool = sorted((r for r in rows if r.stratum == stratum and r.domain not in taken), key=lambda r: r.domain)
        pick = rng.sample(pool, min(n, len(pool)))
        chosen += pick
        taken |= {r.domain for r in pick}
    return chosen


# ---- orchestration ----------------------------------------------------------------------------------------

def _download(client: httpx.Client, url: str, cache: Path) -> bytes:
    if cache.exists():
        return cache.read_bytes()
    resp = client.get(url, headers={"User-Agent": HTTP_UA}, timeout=180, follow_redirects=True)
    resp.raise_for_status()
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(resp.content)
    return resp.content


def build_frame(cache_dir: Path, general: int = 2500, government: int = 500, education: int = 250, play_per_category: int = 12,
                use_play: bool = True, guess_sites: bool = True, log=print) -> tuple[list[FrameRow], dict]:
    """Download the public lists (cached under cache_dir) and build the merged frame. Returns (rows, summary)."""
    import hashlib
    import json

    cache_dir = Path(cache_dir)
    summary: dict = {}
    with httpx.Client() as client:
        raw = _download(client, TRANCO_URL, cache_dir / "tranco-top-1m.csv.zip")
        summary["tranco_zip_sha256"] = hashlib.sha256(raw).hexdigest()
        tranco = tranco_frame(parse_tranco(raw), general, government, education)
        log(f"tranco: {len(tranco)} Indian country domains")

        nifty_rows = parse_nifty(_download(client, NIFTY_URL, cache_dir / "nifty500.csv").decode("utf-8", "replace"))
        cache_sites = cache_dir / "nifty-websites.json"
        if cache_sites.exists():
            known = json.loads(cache_sites.read_text())
            websites, guessed = known["wikidata"], known["guessed"]
        else:
            websites = wikidata_websites(nifty_rows, client)
            guessed = {}
        log(f"nifty500: {len(nifty_rows)} companies, {len(websites)} websites from Wikidata")
        if guess_sites and not cache_sites.exists():
            todo = [r for r in nifty_rows if r["Symbol"] not in websites]
            guessed = resolve_guesses(todo, progress=lambda s, d: log(f"  guess {s}: {d}"))
            cache_sites.write_text(json.dumps({"wikidata": websites, "guessed": guessed}, indent=1))
        nifty, missing = nifty_frame(nifty_rows, websites, guessed)
        log(f"nifty500: {len(nifty)} with a site, {len(missing)} without")
        summary["nifty500_companies"] = len(nifty_rows)
        summary["nifty500_with_site"] = len(nifty)
        summary["nifty500_missing"] = [m["Symbol"] for m in missing]

    play: list[FrameRow] = []
    if use_play:
        cache_play = cache_dir / "play-apps.json"
        if cache_play.exists():
            apps = json.loads(cache_play.read_text())
        else:
            apps = fetch_play_apps(play_per_category, progress=lambda c, a: log(f"  play {c}: {a}"))
            cache_play.write_text(json.dumps(apps, indent=1))
        play = play_frame(apps)
        log(f"play: {len(apps)} apps, {len(play)} with a usable site")
        summary["play_apps"] = len(apps)
    rows = merge_frame(tranco, nifty, play)
    summary["rows"] = len(rows)
    return rows, summary
