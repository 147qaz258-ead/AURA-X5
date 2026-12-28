"""Deterministic document gate. A rejected document is still a discovery."""
import re
from urllib.parse import urlparse
from .identity import is_github_repository_url, is_generic_page_title

_BLOCKED_TITLE = re.compile(r"验证码|安全验证|访问受限|人机验证|access denied|just a moment|verify (?:you are|your identity)|captcha|checking your browser|attention required", re.I)
_DIRECTORY_PATH = re.compile(r"/(?:login|signin|sign-in|account|auth|captcha|verify|cli)(?:/|$)", re.I)

def blocked_reason(document):
    if _BLOCKED_TITLE.search(document.title or ""):
        return "blocked_or_challenge"
    if _DIRECTORY_PATH.search(urlparse(document.url).path):
        return "navigation_or_auth"
    return ""

def non_event_reason(document):
    reason = blocked_reason(document)
    if reason:
        return reason
    if document.metadata.get("repository") or is_github_repository_url(document.url):
        return "repository_resource"
    if document.metadata.get("document_kind") in {"event_collection", "search_lead"}:
        return document.metadata["document_kind"]
    return ""

def directory_without_evidence(document, actionable):
    if actionable or document.metadata.get("structured_event"):
        return False
    title = document.title.strip()
    return is_generic_page_title(title) or bool(re.search(
        r"官方网站|信息平台|众智平台|数据社区|热招职位|开发者实践|community dedicated to|where founders go|startup accelerator$|^join .+ for startups$",
        title, re.I))
