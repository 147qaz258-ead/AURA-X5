"""Public search discovery. Result snippets are leads, never verified events."""
from __future__ import annotations
import ipaddress
import os
import re
import socket
import xml.etree.ElementTree as ET
from urllib.parse import parse_qs, urlparse, urljoin
from bs4 import BeautifulSoup

def assert_public_url(url, trusted_hosts=()):
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("not a public HTTP URL")
    if parsed.port not in (None, 80, 443):
        raise ValueError("nonstandard port")
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((".local", ".localhost", ".internal", ".lan")):
        raise ValueError("local network destination")
    addresses = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    ips = [ipaddress.ip_address(entry[4][0]) for entry in addresses]
    # Some local proxy clients resolve public DNS to synthetic 198.18/15 addresses.
    # Only exact configured or explicitly verified HTTPS hosts may use this exception; never arbitrary links.
    fake_network = ipaddress.ip_network("198.18.0.0/15")
    trusted_fake_dns = (parsed.scheme == "https" and host in trusted_hosts and bool(ips)
                        and all(ip.version == 4 and ip in fake_network for ip in ips))
    if not ips or (not trusted_fake_dns and any(not ip.is_global for ip in ips)):
        raise ValueError("non-public address")

def public_page(client, url, max_bytes, trusted_hosts=()):
    """Bound redirects and validate each destination; never bypass access controls."""
    for _ in range(5):
        assert_public_url(url, trusted_hosts)
        with client.stream("GET", url, follow_redirects=False) as response:
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    raise ValueError("redirect without location")
                url = urljoin(str(response.url), location)
                continue
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").lower()
            if "html" not in content_type and "xhtml" not in content_type:
                raise ValueError("unsupported document type: " + content_type[:100])
            chunks = bytearray()
            for chunk in response.iter_bytes():
                chunks.extend(chunk)
                if len(chunks) > max_bytes:
                    raise ValueError("page exceeds byte limit")
            encoding = response.encoding or "utf-8"
            return str(response.url), bytes(chunks).decode(encoding, errors="replace")
    raise ValueError("redirect limit exceeded")

def plain(value):
    return BeautifulSoup(str(value or ""), "html.parser").get_text(" ", strip=True)

_TECH = re.compile(r"机器人|具身智能|人工智能|智能硬件|硬科技|智能制造|自动化|科创|科技创新|创新创业|开发者|黑客松|机甲大师|ROBOCON|RoboMaster|智能汽车|智能车|电子设计|工程实践|机械创新|工业设计|云原生|Kubernetes|\brobot(?:ics|s)?\b|\bai\b|hackathon|embodied intelligence|hardware|deep tech|open.?source|开源|OpenHarmony|AtomGit|Gitee|OpenLET|昇腾|系统移植|代码贡献|大模型|多模态|AI4S|嵌入式|芯片|物联网|传感器|软件工程|操作系统|应用开发|编程|机械设计|产品设计|3D打印|OPC", re.I)
_OPPORTUNITY = re.compile(r"比赛|竞赛|大赛|挑战赛|黑客松|报名|招募|征集|展会|博览会|论坛|峰会|路演|参展|孵化|训练营|实习|招聘|揭榜|展示|申报|系列赛|赛事|赛季|赛项|规则|赛务|公告|通知|报名名单|开发者大会|沙龙|工作坊|meetup|conference|summit|workshop|competition|challenge|hackathon|contest|registration|expo|forum|accelerator|internship|recruit|showcase|demo day|贡献|移植|开发者计划|开放日|扶持|共创|企业命题|技术合作|直通面试", re.I)
def relevant_search_lead(title, snippet):
    text = title + " " + snippet
    return bool(_TECH.search(text) and _OPPORTUNITY.search(text))

def _provider_entries(client, source, limit, provider):
    if provider == "brave":
        key = os.environ.get("RADAR_BRAVE_API_KEY", "").strip()
        if not key:
            raise ValueError("RADAR_BRAVE_API_KEY is required for Brave Search")
        response = client.get("https://api.search.brave.com/res/v1/web/search",
            params={"q": source.search_query, "count": min(limit, 20), "search_lang": "zh-hans", "text_decorations": "false"},
            headers={"X-Subscription-Token": key, "Accept": "application/json"}, follow_redirects=False)
        response.raise_for_status()
        if len(response.content) > 2_500_000:
            raise ValueError("search response exceeds byte limit")
        results = response.json().get("web", {}).get("results", [])
        return [(item.get("url"), plain(item.get("title")), plain(item.get("description")))
                for item in results if isinstance(item, dict)]
    if provider == "bing_rss":
        response = client.get("https://www.bing.com/search",
            params={"q": source.search_query, "format": "rss", "mkt": "zh-CN"})
        response.raise_for_status()
        if len(response.content) > 2_500_000:
            raise ValueError("search response exceeds byte limit")
        root = ET.fromstring(response.content)
        if root.tag.rsplit("}", 1)[-1].lower() != "rss":
            raise ValueError("search provider did not return RSS")
        return [(item.findtext("link"), plain(item.findtext("title")), plain(item.findtext("description")))
                for item in root.findall("./channel/item")]
    if provider == "duckduckgo_lite":
        response = client.get("https://lite.duckduckgo.com/lite/",
            params={"q": source.search_query}, headers={"User-Agent": "Mozilla/5.0"})
        response.raise_for_status()
        if len(response.content) > 2_500_000:
            raise ValueError("search response exceeds byte limit")
        soup = BeautifulSoup(response.text, "html.parser")
        entries = []
        for link in soup.select("a.result-link"):
            href = link.get("href", "")
            parsed = urlparse(urljoin("https://lite.duckduckgo.com", href))
            target = parse_qs(parsed.query).get("uddg", [None])[0] if parsed.hostname == "duckduckgo.com" else parsed.geturl()
            if not target:
                continue
            snippet = ""
            row = link.find_parent("tr")
            if row:
                for sibling in row.find_next_siblings("tr", limit=3):
                    node = sibling.select_one(".result-snippet")
                    if node:
                        snippet = plain(node.get_text(" ", strip=True))
                        break
            entries.append((target, plain(link.get_text(" ", strip=True)), snippet))
            if len(entries) >= min(limit, 20):
                break
        if not entries and any(term in response.text.lower() for term in ("captcha", "unfortunately, bots", "automated requests")):
            raise ValueError("DuckDuckGo Lite returned a challenge page")
        return entries
    raise ValueError(f"unsupported search provider: {provider}")


def search_results(client, source, limit):
    configured = source.search_providers or [os.environ.get("RADAR_SEARCH_PROVIDER", "bing_rss").strip().lower()]
    providers = list(dict.fromkeys(configured))
    provider_results = []
    failures = []
    for provider in providers:
        try:
            provider_results.append((provider, _provider_entries(client, source, limit, provider)))
        except Exception as exc:
            failures.append(f"{provider}: {type(exc).__name__}: {exc}")
    if not provider_results:
        raise ValueError("all search providers failed: " + "; ".join(failures))
    output = []
    seen = set()
    max_rounds = max((len(entries) for _, entries in provider_results), default=0)
    for index in range(max_rounds):
        for _, entries in provider_results:
            if index >= len(entries):
                continue
            url, title, snippet = entries[index]
            if not isinstance(url, str) or not url.startswith(("https://", "http://")) or not title:
                continue
            parsed = urlparse(url)
            key = (parsed.netloc.lower(), parsed.path.rstrip("/") or "/", parsed.query)
            if key in seen:
                continue
            seen.add(key)
            output.append((url, title[:500], snippet[:1200]))
            if len(output) >= limit:
                return "+".join(provider for provider, _ in provider_results), output
    return "+".join(provider for provider, _ in provider_results), output