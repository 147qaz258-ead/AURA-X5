"""Public WeChat/Xiaohongshu discovery; social posts are evidence leads, not calendar events.

No account cookies, private endpoints, browser fingerprinting, CAPTCHA solving or login.
"""
from dataclasses import replace
from datetime import date
import re
from urllib.parse import urlparse, urljoin, urlencode, parse_qsl
from bs4 import BeautifulSoup
from .models import FetchedDocument
from .discovery_search import public_page, search_results, relevant_search_lead
from .page_quality import blocked_reason

WX_HOSTS = ("mp.weixin.qq.com",)
XHS_HOSTS = ("www.xiaohongshu.com", "xiaohongshu.com")
SEARCH_HOSTS = ("weixin.sogou.com", "www.xiaohongshu.com")
CALL = re.compile(r"报名|招募|征集|参展|申请|开放|路演|展会|黑客松|挑战赛|大赛|竞赛|论坛|峰会|训练营|实习|比赛|hackathon|competition|expo|demo day", re.I)
BLOCKED = re.compile(r"当前环境异常|完成验证后即可继续访问|访问受限|安全验证|请先登录|登录后查看|内容不存在|笔记已删除|该笔记暂时无法浏览|captcha|access denied", re.I)

def platform(url):
    parsed = urlparse(url)
    host = parsed.hostname
    if host in WX_HOSTS or host == "weixin.sogou.com":
        return "wechat"
    if host in XHS_HOSTS:
        return "xiaohongshu"
    return ""

def post_url(url, kind):
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in (None, 443):
        return ""
    if kind == "wechat" and parsed.hostname in WX_HOSTS:
        if re.fullmatch(r"/s/[A-Za-z0-9_-]+/?", parsed.path):
            return "https://mp.weixin.qq.com" + parsed.path.rstrip("/")
        if parsed.path == "/s":
            q = dict(parse_qsl(parsed.query))
            if all(q.get(k) for k in ("__biz", "mid", "idx")):
                return "https://mp.weixin.qq.com/s?" + urlencode([(k,q[k]) for k in ("__biz","mid","idx","sn") if k in q])
    if kind == "xiaohongshu" and parsed.hostname in XHS_HOSTS:
        match = re.fullmatch(r"/(?:explore|discovery/item)/([0-9a-fA-F]{24})/?", parsed.path)
        if match:
            return "https://www.xiaohongshu.com/explore/" + match.group(1).lower()
    return ""

def _meta(soup, name):
    node = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
    return str(node.get("content", "")).strip() if node else ""

def parse_social_post(source_id, url, html, kind):
    stable = post_url(url, kind)
    if not stable:
        return None
    soup = BeautifulSoup(html, "html.parser")
    for node in soup(["script", "style", "noscript", "nav", "footer"]):
        node.decompose()
    if kind == "wechat":
        heading = soup.select_one("#activity-name")
        content = soup.select_one("#js_content")
        title = heading.get_text(" ", strip=True) if heading else _meta(soup,"og:title")
        body = content.get_text("\n", strip=True) if content else ""
        method = "wechat_article"
    else:
        heading = soup.select_one("#detail-title, .note-content .title, h1")
        content = soup.select_one("#detail-desc, .note-content .desc, .note-content .note-text")
        title = heading.get_text(" ", strip=True) if heading else _meta(soup,"og:title")
        body = content.get_text("\n", strip=True) if content else ""
        # A public preview is useful as a lead, but not equivalent to the full note.
        method = "xiaohongshu_note" if body else "xiaohongshu_preview"
        body = body or _meta(soup,"og:description") or _meta(soup,"description")
    if not title or not body or BLOCKED.search(title) or BLOCKED.search(body[:200]):
        return None
    if not relevant_search_lead(title, body[:3000]) or not CALL.search(title + " " + body[:3000]):
        return None
    from .catalog import official_links
    author_node = soup.select_one('#js_name, .author-wrapper .name, .author .name, [itemprop=author]')
    author = (author_node.get_text(' ', strip=True) if author_node else _meta(soup, 'author'))[:200]
    images = []
    for img in content.select('img') if content else []:
        target = urljoin(stable, img.get('data-src') or img.get('src') or '')
        parsed = urlparse(target)
        if parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password and target != stable and target not in images:
            images.append(target)
        if len(images) >= 12:
            break
    publisher_links = official_links(stable, html, lambda value: value)
    return FetchedDocument(source_id, stable, title[:500], body[:1200], body[:80000],
        metadata={"method":method,"document_kind":"search_lead","catalog_candidate":True,
                  "social_platform":kind,"quality_reason":"social_post_unverified",
                  "social_author":author,"poster_image_urls":images,
                  "catalog_resolved":False,"publisher_links":publisher_links})

def _native_results(fetcher, source, kind):
    params = {"type":"2","query":source.search_query} if kind == "wechat" else {"keyword":source.search_query}
    url = source.url + ("&" if "?" in source.url else "?") + urlencode(params)
    final, html = public_page(fetcher.client, url, fetcher.max_bytes, trusted_hosts=SEARCH_HOSTS)
    if not html.strip():
        raise ValueError("public social search returned empty HTML")
    soup = BeautifulSoup(html,"html.parser")
    results = []
    seen = set()
    for anchor in soup.select("a[href]"):
        target = urljoin(final, anchor["href"])
        stable = post_url(target,kind)
        title = anchor.get_text(" ",strip=True)
        if stable and title and stable not in seen:
            results.append((target,title,""))
            seen.add(stable)
    if not results:
        raise ValueError("public social search has no accessible post links")
    return results

def fetch_social(fetcher, source):
    kind = platform(source.url)
    if not kind:
        raise ValueError("unsupported social platform")
    year = date.today().year
    source = replace(source,search_query=source.search_query.replace("{year}",str(year)).replace("{next_year}",str(year+1)))
    results, errors = [], []
    try:
        results.extend(_native_results(fetcher, source, kind))
    except Exception as exc:
        errors.append("native: " + str(exc)[:160])
    # Use only domain-restricted public search results; never follow generic result pages.
    domain = "mp.weixin.qq.com" if kind == "wechat" else "www.xiaohongshu.com"
    try:
        provider, rows = search_results(fetcher.client,replace(source, search_query="site:"+domain+" "+source.search_query),12)
        results.extend(rows)
        if not any(post_url(row[0],kind) for row in rows):
            errors.append(provider + ": no matching public post URLs")
    except Exception as exc:
        errors.append("indexed search: " + str(exc)[:160])
    docs, seen = [], set()
    max_posts = min(5,max(1,source.max_follow_links))
    hosts = WX_HOSTS if kind == "wechat" else XHS_HOSTS
    for url,title,snippet in results:
        try:
            stable = post_url(url,kind)
        except ValueError:
            continue
        if not stable or stable in seen or not relevant_search_lead(title,snippet):
            continue
        if len(seen) >= max_posts:
            break
        seen.add(stable)
        try:
            final,html = public_page(fetcher.client,url,fetcher.max_bytes,trusted_hosts=hosts)
            if post_url(final,kind) != stable:
                raise ValueError("post redirected to a different or restricted page")
            doc = parse_social_post(source.id,final,html,kind)
            if doc:
                docs.append(doc)
                continue
            raise ValueError("post has no accessible relevant article content")
        except Exception as exc:
            # Keep a real indexed post as a separate lead even when its body is unavailable.
            docs.append(FetchedDocument(source.id,stable,title[:500],snippet[:1200],snippet[:1200],
                metadata={"method":"social_index","document_kind":"search_lead","catalog_candidate":True,
                          "social_platform":kind,"quality_reason":"social_content_unavailable",
                          "publisher_links":[],"scan_error":str(exc)[:240]}))
    if errors or not docs:
        docs.append(FetchedDocument(source.id,source.url+"#radar-social-status",source.name,"","",
            metadata={"document_kind":"search_lead","social_platform":kind,"catalog_candidate":False,
                      "scan_error":"; ".join(errors or ["no relevant public posts found"])[:500]}))
    return docs
