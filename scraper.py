from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote, urljoin, urlparse

import pandas as pd
from bs4 import BeautifulSoup
from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError, sync_playwright

DEFAULT_URL = "https://id.quora.com/Apakah-menurutmu-situasi-politik-lebih-parah-saat-jokowi-menjabat-atau-prabowo-menjabat"
DEFAULT_PROFILE_DIR = "profile"

DEFAULT_MAX_SCROLLS = 80
DEFAULT_NO_CHANGE_LIMIT = 4
DEFAULT_SCROLL_PAUSE = 2.0
DEFAULT_SCROLL_JITTER = 1.0
DEFAULT_EXPAND_PASSES = 2
DEFAULT_EXPAND_EVERY = 2
DEFAULT_LOG_PROGRESS_EVERY = 5

FAST_MAX_SCROLLS = 25
FAST_NO_CHANGE_LIMIT = 3
FAST_SCROLL_PAUSE = 0.8
FAST_SCROLL_JITTER = 0.2
FAST_EXPAND_PASSES = 1
FAST_EXPAND_EVERY = 3
FAST_LOG_PROGRESS_EVERY = 5

ANSWER_CONTAINER_SELECTORS = [
    'div[data-qa="answer"]',
    'div[data-testid="answer"]',
    'div[id^="answer"]',
]

SCROLL_ANSWER_SELECTORS = [
    'div[data-qa="answer"]',
    'div[data-testid="answer"]',
    'div[id^="answer"]',
]

ANSWER_CONTAINER_SCOPE = (
    'div[data-qa="answer"], div[data-testid="answer"], div[id^="answer"]'
)

ANSWER_CONTENT_SELECTORS = [
    'div[data-qa="answer-content"]',
    'div[data-testid="answer-content"]',
]

USER_LINK_SELECTORS = [
    'a[href^="/profile/"]',
    'a[href*="/profile/"]',
    'a[href*="quora.com/profile"]',
]

USER_NAME_SELECTORS = [
    'span[data-qa*="author"]',
    'span[data-testid*="author"]',
    'div[data-qa*="author"]',
    'div[data-testid*="author"]',
]

ANSWER_LINK_SELECTORS = [
    'a[href*="/answer/"]',
]

DATA_COUNT_ATTRS = [
    "data-votes",
    "data-upvotes",
    "data-vote-count",
    "data-reaction-count",
]

INVALID_USERNAME_TOKENS = {
    "ikuti",
    "follow",
    "mengikuti",
    "followed",
}

DISPLAY_NAME_PREFIXES = [
    "foto profil untuk ",
    "foto profil dari ",
    "foto profil ",
    "profile photo for ",
    "profile picture for ",
    "profile photo ",
    "profile picture ",
    "photo of ",
]

UPVOTE_KEYWORDS = ["upvote", "upvotes", "vote", "votes", "terbantu", "dukung", "dukung naik"]
COMMENT_KEYWORDS = ["comment", "comments", "komentar"]
SHARE_KEYWORDS = ["share", "shares", "bagikan", "dibagikan"]

UPVOTE_TESTID_SELECTORS = [
    '[data-testid*="upvote"]',
    '[data-qa*="upvote"]',
    '[data-testid*="vote"]',
]

COMMENT_TESTID_SELECTORS = [
    '[data-testid*="comment"]',
    '[data-qa*="comment"]',
]

SHARE_TESTID_SELECTORS = [
    '[data-testid*="share"]',
    '[data-qa*="share"]',
]

COUNT_VALUE_SELECTORS = [
    'span.q-text.qu-whiteSpace--nowrap',
    'div.q-text.qu-whiteSpace--nowrap',
    'span.qu-whiteSpace--nowrap',
    'div.qu-whiteSpace--nowrap',
]

EXPAND_TEXTS = [
    "More",
    "Read more",
    "View more",
    "See more",
    "Selengkapnya",
    "Lihat selengkapnya",
    "Lihat lebih banyak",
    "Baca selengkapnya",
    "Baca lebih lanjut",
]

COMMENT_EXPAND_TEXTS = [
    "Comment",
    "Comments",
    "Komentar",
    "Lihat komentar",
    "Lihat semua komentar",
]


@dataclass
class ScraperConfig:
    url: str
    outdir: str
    output_prefix: str
    append_timestamp: bool
    max_scrolls: int
    no_change_limit: int
    scroll_pause: float
    scroll_jitter: float
    expand_passes: int
    expand_every: int
    max_answers: Optional[int]
    headless: bool
    user_agent: Optional[str]
    locale: str
    timeout_ms: int
    slow_mo: int
    log_dir: str
    user_data_dir: Optional[str]
    login: bool
    browser_channel: Optional[str]
    log_progress_every: int
    strict_url: bool
    pin_url: bool


def setup_logging(log_dir: str) -> str:
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "scraper.log")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(log_path, encoding="utf-8"), logging.StreamHandler()],
    )
    return log_path


def clean_text(text: str) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def normalize_url(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url)
    path = parsed.path.rstrip("/")
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{parsed.scheme}://{parsed.netloc}{path}{query}"


def normalize_question_path(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url)
    path = unquote(parsed.path).rstrip("/")
    if "/answer/" in path:
        path = path.split("/answer/")[0]
    return path


def is_same_question_path(answer_url: str, question_url: str) -> bool:
    if not answer_url:
        return True
    answer_path = normalize_question_path(answer_url)
    question_path = normalize_question_path(question_url)
    if not question_path:
        return True
    return answer_path == question_path


def build_pin_script(target_url: str) -> str:
    parsed = urlparse(target_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    path = parsed.path.rstrip("/")
    return (
        "(() => {"
        f"const allowedOrigin = {json.dumps(origin)};"
        f"const allowedPath = {json.dumps(path)};"
        "const normalize = (u) => {"
        "  try {"
        "    const url = new URL(u, window.location.origin);"
        "    const path = url.pathname.replace(/\\/$/, '');"
        "    return { origin: url.origin, path };"
        "  } catch (e) { return { origin: null, path: null }; }"
        "};"
        "const allowed = (u) => { const n = normalize(u); return n.origin === allowedOrigin && n.path === allowedPath; };"
        "const origPush = history.pushState;"
        "const origReplace = history.replaceState;"
        "history.pushState = function(state, title, url) { if (url && !allowed(url)) { return; } return origPush.apply(this, arguments); };"
        "history.replaceState = function(state, title, url) { if (url && !allowed(url)) { return; } return origReplace.apply(this, arguments); };"
        "window.addEventListener('popstate', () => {"
        "  if (!allowed(window.location.href)) { history.replaceState(null, '', allowedOrigin + allowedPath); }"
        "});"
        "})();"
    )


def select_first(node, selectors: List[str]):
    for sel in selectors:
        el = node.select_one(sel)
        if el:
            return el
    return None


def iter_search_nodes(node, max_hops: int = 3):
    current = node
    for _ in range(max_hops + 1):
        if not current:
            break
        yield current
        current = getattr(current, "parent", None)


def extract_paragraph_text(node) -> str:
    if not node:
        return ""
    paragraphs = node.find_all("p")
    if paragraphs:
        parts = []
        for p in paragraphs:
            text = clean_text(p.get_text(" ", strip=True))
            if text:
                parts.append(text)
        if parts:
            return clean_text(" ".join(parts))
    return clean_text(node.get_text(" ", strip=True))


def get_answer_content_node(node):
    direct = select_first(node, ANSWER_CONTENT_SELECTORS)
    if direct:
        return direct
    best = None
    best_len = 0
    for el in node.select("div.q-text, span.q-text"):
        if not el.find("p"):
            continue
        text = extract_paragraph_text(el)
        if len(text) > best_len:
            best = el
            best_len = len(text)
    if best_len >= 30:
        return best
    best = None
    best_len = 0
    for box in node.select("div.q-box"):
        text = extract_paragraph_text(box)
        if len(text) > best_len:
            best = box
            best_len = len(text)
    if best_len >= 30:
        return best
    return None


def is_descendant_of(node, ancestor) -> bool:
    if not node or not ancestor:
        return False
    for parent in node.parents:
        if parent is ancestor:
            return True
    return False


def is_descendant_of_any(node, ancestors) -> bool:
    if not node:
        return False
    for ancestor in ancestors or []:
        if ancestor and is_descendant_of(node, ancestor):
            return True
    return False


def get_count_exclude_nodes(content_node) -> List:
    if not content_node:
        return []
    classes = content_node.get("class", [])
    if "q-box" in classes:
        paragraphs = content_node.find_all("p")
        if paragraphs:
            return paragraphs
    return [content_node]


def extract_first_number(text: str) -> Optional[int]:
    if not text:
        return None
    cleaned = clean_text(text)
    match = re.search(r"(\d+(?:[.,]\d+)?)(?:\s*(k|rb|m|jt))?", cleaned.lower())
    if not match:
        return None
    num = float(match.group(1).replace(",", "."))
    suffix = (match.group(2) or "").strip()
    if suffix in ("k", "rb"):
        num *= 1000
    elif suffix in ("m", "jt"):
        num *= 1000000
    return int(num)


def parse_username_from_href(href: str) -> str:
    match = re.search(r"/profile/([^/?#]+)", href)
    if not match:
        return ""
    slug = match.group(1)
    return clean_text(slug.replace("-", " "))


def extract_element_text(el) -> str:
    if not el:
        return ""
    text = clean_text(el.get_text(" ", strip=True))
    if text:
        return text
    return clean_text(el.get("aria-label") or el.get("title") or "")


def extract_username_from_link(link) -> str:
    text = extract_element_text(link)
    if text:
        return normalize_display_name(text)
    img = link.find("img")
    if img and img.get("alt"):
        return normalize_display_name(img.get("alt"))
    return ""


def is_valid_username(name: str) -> bool:
    if not name:
        return False
    lowered = name.strip().lower()
    if lowered in INVALID_USERNAME_TOKENS:
        return False
    if lowered.startswith("ikuti ") or lowered.startswith("follow"):
        return False
    return True


def normalize_display_name(text: str) -> str:
    cleaned = clean_text(text)
    if not cleaned:
        return ""
    lowered = cleaned.lower()
    for prefix in DISPLAY_NAME_PREFIXES:
        if lowered.startswith(prefix):
            cleaned = clean_text(cleaned[len(prefix) :].lstrip(" -:"))
            break
    return cleaned


def extract_number_near_keyword(text: str, keywords: List[str]) -> Optional[int]:
    if not text:
        return None
    t = text.lower()
    for kw in keywords:
        kw_pattern = re.escape(kw)
        patterns = [
            rf"(\d+(?:[.,]\d+)?)\s*(k|rb|m|jt)?\s*{kw_pattern}",
            rf"{kw_pattern}\s*(\d+(?:[.,]\d+)?)(?:\s*(k|rb|m|jt))?",
        ]
        for pattern in patterns:
            match = re.search(pattern, t)
            if not match:
                continue
            num = extract_first_number(match.group(0))
            if num is not None:
                return num
    return None


def extract_count_from_button(button) -> Optional[int]:
    if not button:
        return None
    spans = button.select("span.q-text")
    for span in spans:
        classes = span.get("class", [])
        if "qu-visibility--hidden" in classes:
            continue
        text = clean_text(span.get_text(" ", strip=True))
        if not text or not re.search(r"\d", text):
            continue
        count = extract_first_number(text)
        if count is not None:
            return count
    for span in spans:
        text = clean_text(span.get_text(" ", strip=True))
        if not text or not re.search(r"\d", text):
            continue
        count = extract_first_number(text)
        if count is not None:
            return count
    label = clean_text(" ".join([button.get("aria-label", ""), button.get("title", "")]))
    if label:
        count = extract_first_number(label)
        if count is not None:
            return count
    return None


def find_button_by_keywords(node, keywords: List[str]):
    keyword_lower = [kw.lower() for kw in keywords]
    for button in node.find_all("button"):
        parts = [
            button.get("aria-label", ""),
            button.get("title", ""),
            button.get("data-qa", ""),
            button.get("data-testid", ""),
            " ".join(button.get("class", []) or []),
        ]
        label = " ".join([p for p in parts if p]).lower()
        if label and any(kw in label for kw in keyword_lower):
            return button
    return None


def extract_action_counts(node, content_node=None) -> Dict[str, Optional[int]]:
    result = {"upvotes": None, "comments_count": None, "share_count": None}

    upvote_button = node.select_one("button.puppeteer_test_votable_upvote_button")
    if not upvote_button:
        upvote_button = find_button_by_keywords(node, ["dukung", "upvote", "vote"])
    if upvote_button:
        result["upvotes"] = extract_count_from_button(upvote_button)

    comment_button = find_button_by_keywords(node, ["komentar", "comment"])
    if comment_button:
        result["comments_count"] = extract_count_from_button(comment_button)

    share_button = node.select_one("button.puppeteer_test_answer_quora_share_button")
    if not share_button:
        share_button = find_button_by_keywords(node, ["dibagikan", "bagikan", "share"])
    if share_button:
        result["share_count"] = extract_count_from_button(share_button)

    return result


def extract_count_from_labeled_ancestors(node, keywords: List[str], content_node=None) -> Optional[int]:
    keyword_lower = [kw.lower() for kw in keywords]
    exclude_nodes = get_count_exclude_nodes(content_node)
    for el in node.find_all(["span", "button", "div", "a"]):
        if exclude_nodes and is_descendant_of_any(el, exclude_nodes):
            continue
        text = extract_element_text(el)
        if not text or not re.search(r"\d", text):
            continue
        for ancestor in iter_search_nodes(el, max_hops=3):
            labels = []
            for attr in ("aria-label", "title", "data-qa", "data-testid"):
                val = ancestor.get(attr)
                if val:
                    labels.append(str(val))
            if not labels:
                continue
            label = " ".join(labels).lower()
            if any(kw in label for kw in keyword_lower):
                count = extract_first_number(text)
                if count is not None:
                    return count
    return None


def extract_count_from_keyword_group(node, keywords: List[str], content_node=None) -> Optional[int]:
    keyword_lower = [kw.lower() for kw in keywords]
    exclude_nodes = get_count_exclude_nodes(content_node)
    for el in node.find_all(["button", "a", "div", "span"]):
        if exclude_nodes and is_descendant_of_any(el, exclude_nodes):
            continue
        labels = [
            extract_element_text(el),
            el.get("aria-label", ""),
            el.get("title", ""),
            el.get("data-qa", ""),
            el.get("data-testid", ""),
        ]
        label = " ".join([str(v) for v in labels if v]).lower()
        if not label or not any(kw in label for kw in keyword_lower):
            continue
        count = extract_first_number(extract_element_text(el))
        if count is not None:
            return count
        for child in el.find_all(["span", "div", "button", "a"]):
            if exclude_nodes and is_descendant_of_any(child, exclude_nodes):
                continue
            count = extract_first_number(extract_element_text(child))
            if count is not None:
                return count
        parent = el.parent
        if parent:
            for sib in parent.find_all(["span", "div", "button", "a"], recursive=False):
                if sib is el:
                    continue
                if exclude_nodes and is_descendant_of_any(sib, exclude_nodes):
                    continue
                count = extract_first_number(extract_element_text(sib))
                if count is not None:
                    return count
            for sib in parent.find_all(["span", "div", "button", "a"]):
                if exclude_nodes and is_descendant_of_any(sib, exclude_nodes):
                    continue
                count = extract_first_number(extract_element_text(sib))
                if count is not None:
                    return count
    return None


def extract_count_from_elements(node, keywords: List[str], content_node=None) -> Optional[int]:
    keyword_lower = [kw.lower() for kw in keywords]
    exclude_nodes = get_count_exclude_nodes(content_node)
    for el in node.find_all(["span", "button", "div", "a"]):
        if exclude_nodes and is_descendant_of_any(el, exclude_nodes):
            continue
        label = " ".join([el.get(attr, "") for attr in ("aria-label", "title")]).strip()
        if label and any(kw in label.lower() for kw in keyword_lower):
            for text in (label, clean_text(el.get_text(" ", strip=True))):
                count = extract_number_near_keyword(text, keywords)
                if count is not None:
                    return count
                count = extract_first_number(text)
                if count is not None:
                    return count

    for el in node.find_all(["span", "button", "div", "a"]):
        if exclude_nodes and is_descendant_of_any(el, exclude_nodes):
            continue
        for attr in DATA_COUNT_ATTRS:
            val = el.get(attr)
            if val:
                count = extract_first_number(str(val))
                if count is not None:
                    return count
    return None


def extract_question_title(soup: BeautifulSoup) -> str:
    h1 = soup.find("h1")
    if h1:
        return clean_text(h1.get_text(" ", strip=True))
    title = soup.find("title")
    if title:
        text = clean_text(title.get_text(" ", strip=True))
        return text.replace(" - Quora", "")
    return ""


def extract_user(node, base_url: str) -> Tuple[str, str]:
    fallback_profile_url = ""
    for search_node in iter_search_nodes(node, max_hops=5):
        for sel in USER_LINK_SELECTORS:
            for link in search_node.select(sel):
                href = link.get("href") or ""
                if not href:
                    continue
                profile_url = urljoin(base_url, href)
                if not fallback_profile_url:
                    fallback_profile_url = profile_url
                username = extract_username_from_link(link)
                if not username and href:
                    username = parse_username_from_href(href)
                if is_valid_username(username):
                    return username, profile_url

    for search_node in iter_search_nodes(node, max_hops=5):
        for sel in USER_NAME_SELECTORS:
            el = search_node.select_one(sel)
            username = extract_element_text(el)
            if is_valid_username(username):
                return username, fallback_profile_url

    return "", fallback_profile_url


def extract_answer_url(node, base_url: str) -> str:
    for search_node in iter_search_nodes(node, max_hops=3):
        for sel in ANSWER_LINK_SELECTORS:
            link = search_node.select_one(sel)
            if link and link.get("href"):
                return urljoin(base_url, link.get("href"))
    return ""


def extract_answer_id(node, answer_url: str) -> str:
    for attr in ("data-answerid", "data-answer-id", "data-qa", "data-testid", "id"):
        val = node.get(attr)
        if val:
            match = re.search(r"(\d+)", val)
            if match:
                return match.group(1)
    if answer_url:
        match = re.search(r"/answer/([^/?#]+)", answer_url)
        if match:
            return unquote(match.group(1))
    return ""


def extract_answer_time(node) -> str:
    time_tag = node.find("time")
    if time_tag:
        if time_tag.get("datetime"):
            return time_tag.get("datetime")
        return clean_text(time_tag.get_text(" ", strip=True))
    for el in node.find_all(["span", "div", "a"]):
        classes = " ".join(el.get("class", []))
        if any(token in classes.lower() for token in ("time", "date", "timestamp")):
            text = clean_text(el.get_text(" ", strip=True))
            if text:
                return text
    return ""


def extract_answer_content(node, content_node=None) -> str:
    content_node = content_node or get_answer_content_node(node)
    if not content_node:
        return ""
    return extract_paragraph_text(content_node)


def extract_upvotes(node, content_node=None) -> Optional[int]:
    count = extract_count_from_keyword_group(node, UPVOTE_KEYWORDS, content_node)
    if count is not None:
        return count
    count = extract_count_from_labeled_ancestors(node, UPVOTE_KEYWORDS, content_node)
    if count is not None:
        return count
    count = extract_count_from_elements(node, UPVOTE_KEYWORDS, content_node)
    if count is not None:
        return count
    exclude_nodes = get_count_exclude_nodes(content_node)
    for sel in UPVOTE_TESTID_SELECTORS:
        for el in node.select(sel):
            if exclude_nodes and is_descendant_of_any(el, exclude_nodes):
                continue
            count = extract_first_number(extract_element_text(el))
            if count is not None:
                return count
    return None


def extract_comments_count(node, content_node=None) -> Optional[int]:
    count = extract_count_from_keyword_group(node, COMMENT_KEYWORDS, content_node)
    if count is not None:
        return count
    count = extract_count_from_labeled_ancestors(node, COMMENT_KEYWORDS, content_node)
    if count is not None:
        return count
    count = extract_count_from_elements(node, COMMENT_KEYWORDS, content_node)
    if count is not None:
        return count
    exclude_nodes = get_count_exclude_nodes(content_node)
    for sel in COMMENT_TESTID_SELECTORS:
        for el in node.select(sel):
            if exclude_nodes and is_descendant_of_any(el, exclude_nodes):
                continue
            count = extract_first_number(extract_element_text(el))
            if count is not None:
                return count
    return None


def extract_share_count(node, content_node=None) -> Optional[int]:
    count = extract_count_from_keyword_group(node, SHARE_KEYWORDS, content_node)
    if count is not None:
        return count
    count = extract_count_from_labeled_ancestors(node, SHARE_KEYWORDS, content_node)
    if count is not None:
        return count
    count = extract_count_from_elements(node, SHARE_KEYWORDS, content_node)
    if count is not None:
        return count
    exclude_nodes = get_count_exclude_nodes(content_node)
    for sel in SHARE_TESTID_SELECTORS:
        for el in node.select(sel):
            if exclude_nodes and is_descendant_of_any(el, exclude_nodes):
                continue
            count = extract_first_number(extract_element_text(el))
            if count is not None:
                return count
    return None


def find_answer_nodes(soup: BeautifulSoup) -> List:
    nodes: List = []
    for sel in ANSWER_CONTAINER_SELECTORS:
        for node in soup.select(sel):
            if get_answer_content_node(node):
                nodes.append(node)
    if not nodes:
        for div in soup.find_all("div"):
            for attr in ("data-qa", "data-testid"):
                val = div.get(attr)
                if val and "answer" in val.lower():
                    nodes.append(div)
                    break
    if not nodes:
        for box in soup.select("div.q-box"):
            content_node = get_answer_content_node(box)
            user_node = select_first(box, USER_LINK_SELECTORS) or select_first(box, USER_NAME_SELECTORS)
            if not content_node or not user_node:
                continue
            text = extract_paragraph_text(content_node)
            if len(text) < 40:
                continue
            nodes.append(box)
    unique = []
    seen = set()
    for node in nodes:
        node_id = id(node)
        if node_id not in seen:
            seen.add(node_id)
            unique.append(node)
    return unique


def dedupe_answers(records: List[Dict[str, str]]) -> List[Dict[str, str]]:
    seen = set()
    result = []
    for record in records:
        key = ""
        if record.get("answer_id"):
            key = f"id:{record['answer_id']}"
        elif record.get("answer_url"):
            key = f"url:{record['answer_url']}"
        else:
            base = f"{record.get('username','')}|{record.get('answer_time','')}|{record.get('answer_content','')}"
            key = "hash:" + hashlib.sha1(base.encode("utf-8")).hexdigest()
        if key in seen:
            continue
        seen.add(key)
        result.append(record)
    return result


def count_answers(page) -> int:
    return page.evaluate(
        """() => {
            const selectors = [
                'div[data-qa="answer"]',
                'div[data-testid="answer"]',
                'div[id^="answer"]',
                'div[role="article"]'
            ];
            const nodes = selectors.flatMap(sel => Array.from(document.querySelectorAll(sel)));
            return new Set(nodes).size;
        }"""
    )


def build_text_selectors(texts: List[str]) -> List[str]:
    selectors: List[str] = []
    for text in texts:
        selectors.extend(
            [
                f'button:has-text("{text}")',
                f'a:has-text("{text}")',
                f'span:has-text("{text}")',
            ]
        )
    return selectors


def click_all(page, selectors: List[str], max_clicks: int) -> int:
    clicked = 0
    for sel in selectors:
        locator = page.locator(sel)
        try:
            count = locator.count()
        except Exception:
            continue
        for i in range(min(count, max_clicks)):
            if clicked >= max_clicks:
                return clicked
            el = locator.nth(i)
            try:
                if el.is_visible():
                    el.click(timeout=1000)
                    clicked += 1
            except PlaywrightTimeoutError:
                continue
            except Exception:
                continue
    return clicked


def expand_all(page, max_clicks: int) -> int:
    selectors = build_text_selectors(EXPAND_TEXTS + COMMENT_EXPAND_TEXTS)
    scoped_selectors = [f"{ANSWER_CONTAINER_SCOPE} {sel}" for sel in selectors]
    return click_all(page, scoped_selectors, max_clicks=max_clicks)


def scroll_to_last_answer(page) -> None:
    page.evaluate(
        """(selectors) => {
            const nodes = selectors.flatMap((sel) => Array.from(document.querySelectorAll(sel)));
            if (nodes.length > 0) {
                nodes[nodes.length - 1].scrollIntoView({ block: 'end' });
                return;
            }
            window.scrollTo(0, document.body.scrollHeight);
        }""",
        SCROLL_ANSWER_SELECTORS,
    )


def auto_scroll(page, config: ScraperConfig, logger: Optional[logging.Logger] = None) -> None:
    last_height = page.evaluate("() => document.body.scrollHeight")
    no_change = 0
    for i in range(config.max_scrolls):
        scroll_to_last_answer(page)
        time.sleep(config.scroll_pause + random.uniform(0, config.scroll_jitter))
        if config.expand_every > 0 and (i % config.expand_every == 0):
            expand_all(page, max_clicks=200)
        if config.strict_url:
            current_url = page.url
            if normalize_url(current_url) != normalize_url(config.url):
                if logger:
                    logger.warning("URL changed during scroll to %s; stopping scroll.", current_url)
                return
        if logger and config.log_progress_every > 0 and ((i + 1) % config.log_progress_every == 0):
            try:
                logger.info("Scroll %s/%s: answers=%s", i + 1, config.max_scrolls, count_answers(page))
            except Exception:
                pass
        new_height = page.evaluate("() => document.body.scrollHeight")
        if new_height == last_height:
            no_change += 1
        else:
            no_change = 0
            last_height = new_height
        if no_change >= config.no_change_limit:
            break
        if config.max_answers:
            try:
                if count_answers(page) >= config.max_answers:
                    break
            except Exception:
                pass


def wait_for_page_ready(page, timeout_ms: int) -> None:
    page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
    try:
        page.wait_for_load_state("networkidle", timeout=timeout_ms)
    except PlaywrightTimeoutError:
        return


def goto_with_retry(page, url: str, timeout_ms: int, max_attempts: int = 3) -> None:
    for attempt in range(1, max_attempts + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            return
        except PlaywrightError as exc:
            message = str(exc).lower()
            if "interrupted by another navigation" in message and attempt < max_attempts:
                time.sleep(1.5)
                continue
            raise


def scrape(config: ScraperConfig) -> List[Dict[str, str]]:
    logger = logging.getLogger("quora_scraper")
    parsed = urlparse(config.url)
    base_url = f"{parsed.scheme}://{parsed.netloc}"

    with sync_playwright() as p:
        if config.user_data_dir:
            context = p.chromium.launch_persistent_context(
                config.user_data_dir,
                headless=config.headless,
                slow_mo=config.slow_mo,
                locale=config.locale,
                user_agent=config.user_agent,
                viewport={"width": 1280, "height": 720},
                channel=config.browser_channel,
            )
            browser = None
        else:
            browser = p.chromium.launch(
                headless=config.headless,
                slow_mo=config.slow_mo,
                channel=config.browser_channel,
            )
            context = browser.new_context(
                locale=config.locale,
                user_agent=config.user_agent,
                viewport={"width": 1280, "height": 720},
            )
        page = context.new_page()

        if config.login:
            logger.info("Login mode enabled. Please sign in to Quora in the opened browser.")
            page.goto("https://id.quora.com/", wait_until="domcontentloaded", timeout=config.timeout_ms)
            wait_for_page_ready(page, config.timeout_ms)
            input("After you finish login in the browser, press Enter to continue...")

        if config.login:
            try:
                page.close()
            except Exception:
                pass
            page = context.new_page()

        if config.pin_url:
            page.add_init_script(build_pin_script(config.url))

        logger.info("Opening URL: %s", config.url)
        goto_with_retry(page, config.url, config.timeout_ms)
        wait_for_page_ready(page, config.timeout_ms)
        time.sleep(random.uniform(1.0, 2.0))

        final_url = page.url
        redirected = normalize_url(final_url) != normalize_url(config.url)
        if redirected:
            logger.warning("Redirected from %s to %s", config.url, final_url)
            if config.strict_url:
                logger.warning("Strict URL enabled; stopping without scraping.")
                if browser:
                    browser.close()
                else:
                    context.close()
                return []
        else:
            logger.info("Loaded URL: %s", final_url)

        for _ in range(config.expand_passes):
            expand_all(page, max_clicks=200)
            auto_scroll(page, config, logger)
            if config.strict_url:
                current_url = page.url
                if normalize_url(current_url) != normalize_url(config.url):
                    logger.warning("Strict URL enabled; stopping without scraping.")
                    if browser:
                        browser.close()
                    else:
                        context.close()
                    return []

        html = page.content()
        if browser:
            browser.close()
        else:
            context.close()

    soup = BeautifulSoup(html, "lxml")
    question_title = extract_question_title(soup)
    if question_title:
        logger.info("Question title: %s", question_title)
    answer_nodes = find_answer_nodes(soup)
    logger.info("Answer containers found: %s", len(answer_nodes))

    scraped_at = datetime.now(timezone.utc).isoformat()
    records: List[Dict[str, str]] = []

    for node in answer_nodes:
        content_node = get_answer_content_node(node)
        answer_content = extract_answer_content(node, content_node)
        if not answer_content:
            continue
        username, profile_url = extract_user(node, base_url)
        answer_url = extract_answer_url(node, base_url)
        if answer_url and not is_same_question_path(answer_url, config.url):
            continue
        answer_id = extract_answer_id(node, answer_url)
        answer_time = extract_answer_time(node)
        action_counts = extract_action_counts(node, content_node)
        upvotes = action_counts.get("upvotes")
        comments_count = action_counts.get("comments_count")
        share_count = action_counts.get("share_count")
        if upvotes is None:
            upvotes = extract_upvotes(node, content_node)
        if comments_count is None:
            comments_count = extract_comments_count(node, content_node)
        if share_count is None:
            share_count = extract_share_count(node, content_node)

        record = {
            "question_title": question_title,
            "answer_id": answer_id,
            "username": username,
            "profile_url": profile_url,
            "answer_content": answer_content,
            "answer_time": answer_time,
            "upvotes": upvotes if upvotes is not None else 0,
            "comments_count": comments_count if comments_count is not None else 0,
            "share_count": share_count if share_count is not None else 0,
            "answer_url": answer_url,
            "scraped_at": scraped_at,
        }
        records.append(record)

    return dedupe_answers(records)


def write_outputs(records: List[Dict[str, str]], config: ScraperConfig) -> Tuple[str, str, str]:
    os.makedirs(config.outdir, exist_ok=True)
    suffix = ""
    if config.append_timestamp:
        suffix = "_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    base_name = f"{config.output_prefix}{suffix}"
    csv_path = os.path.join(config.outdir, f"{base_name}.csv")
    json_path = os.path.join(config.outdir, f"{base_name}.json")
    xlsx_path = os.path.join(config.outdir, f"{base_name}.xlsx")

    df = pd.DataFrame(records)
    df.to_csv(csv_path, index=False)
    df.to_excel(xlsx_path, index=False)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)

    return csv_path, json_path, xlsx_path


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Quora discussion scraper for NLP research")
    parser.add_argument("url", nargs="?", default=DEFAULT_URL, help="Quora question URL")
    parser.add_argument("--outdir", default="output", help="Output directory")
    parser.add_argument("--output-prefix", default="quora_data", help="Output file prefix")
    parser.add_argument("--append-timestamp", action="store_true", help="Append timestamp to output")
    parser.add_argument("--max-scrolls", type=int, default=DEFAULT_MAX_SCROLLS, help="Maximum scroll iterations")
    parser.add_argument("--no-change-limit", type=int, default=DEFAULT_NO_CHANGE_LIMIT, help="Stop after N no-change scrolls")
    parser.add_argument("--scroll-pause", type=float, default=DEFAULT_SCROLL_PAUSE, help="Pause between scrolls (sec)")
    parser.add_argument("--scroll-jitter", type=float, default=DEFAULT_SCROLL_JITTER, help="Random extra delay per scroll")
    parser.add_argument("--expand-passes", type=int, default=DEFAULT_EXPAND_PASSES, help="Expand and scroll passes")
    parser.add_argument("--expand-every", type=int, default=DEFAULT_EXPAND_EVERY, help="Expand every N scrolls")
    parser.add_argument("--max-answers", type=int, default=0, help="Stop after N answers (0 = unlimited)")
    parser.add_argument("--fast", action="store_true", help="Use fast preset for scrolling")
    parser.add_argument(
        "--log-progress-every",
        type=int,
        default=DEFAULT_LOG_PROGRESS_EVERY,
        help="Log progress every N scrolls (0 = off)",
    )
    parser.add_argument("--headed", action="store_true", help="Run with a visible browser")
    parser.add_argument("--user-agent", default="", help="Custom user agent string")
    parser.add_argument("--locale", default="id-ID", help="Browser locale")
    parser.add_argument("--timeout-ms", type=int, default=30000, help="Navigation timeout (ms)")
    parser.add_argument("--slow-mo", type=int, default=0, help="Playwright slow motion (ms)")
    parser.add_argument("--log-dir", default="logs", help="Log directory")
    parser.add_argument("--user-data-dir", default="", help="Persistent profile dir for login cookies")
    parser.add_argument("--login", action="store_true", help="Pause for manual login in browser")
    parser.add_argument(
        "--browser-channel",
        default="",
        help="Use installed browser channel (chrome or msedge)",
    )
    parser.add_argument("--strict-url", action="store_true", help="Stop if redirected to another question")
    parser.add_argument("--pin-url", action="store_true", help="Prevent SPA navigation to other questions")
    return parser


def main() -> None:
    parser = build_arg_parser()
    args = parser.parse_args()

    log_path = setup_logging(args.log_dir)
    logger = logging.getLogger("quora_scraper")
    logger.info("Logging to %s", log_path)

    if args.fast:
        if args.max_scrolls == DEFAULT_MAX_SCROLLS:
            args.max_scrolls = FAST_MAX_SCROLLS
        if args.no_change_limit == DEFAULT_NO_CHANGE_LIMIT:
            args.no_change_limit = FAST_NO_CHANGE_LIMIT
        if args.scroll_pause == DEFAULT_SCROLL_PAUSE:
            args.scroll_pause = FAST_SCROLL_PAUSE
        if args.scroll_jitter == DEFAULT_SCROLL_JITTER:
            args.scroll_jitter = FAST_SCROLL_JITTER
        if args.expand_passes == DEFAULT_EXPAND_PASSES:
            args.expand_passes = FAST_EXPAND_PASSES
        if args.expand_every == DEFAULT_EXPAND_EVERY:
            args.expand_every = FAST_EXPAND_EVERY
        if args.log_progress_every == DEFAULT_LOG_PROGRESS_EVERY:
            args.log_progress_every = FAST_LOG_PROGRESS_EVERY

    user_data_dir = args.user_data_dir.strip() or None
    if args.login and not user_data_dir:
        user_data_dir = os.path.abspath(DEFAULT_PROFILE_DIR)
    if not user_data_dir:
        default_profile = os.path.abspath(DEFAULT_PROFILE_DIR)
        if os.path.isdir(default_profile):
            user_data_dir = default_profile
            logger.info("Using existing profile: %s", user_data_dir)

    browser_channel = args.browser_channel.strip().lower() or None
    if browser_channel and browser_channel not in {"chrome", "msedge"}:
        parser.error("--browser-channel must be 'chrome' or 'msedge'.")

    headless = not args.headed
    if args.login and headless:
        headless = False
        logger.info("Login mode forces headed browser so you can sign in.")

    config = ScraperConfig(
        url=args.url,
        outdir=args.outdir,
        output_prefix=args.output_prefix,
        append_timestamp=args.append_timestamp,
        max_scrolls=args.max_scrolls,
        no_change_limit=args.no_change_limit,
        scroll_pause=args.scroll_pause,
        scroll_jitter=args.scroll_jitter,
        expand_passes=args.expand_passes,
        expand_every=args.expand_every,
        max_answers=args.max_answers if args.max_answers > 0 else None,
        headless=headless,
        user_agent=args.user_agent or None,
        locale=args.locale,
        timeout_ms=args.timeout_ms,
        slow_mo=args.slow_mo,
        log_dir=args.log_dir,
        user_data_dir=user_data_dir,
        login=args.login,
        browser_channel=browser_channel,
        log_progress_every=args.log_progress_every,
        strict_url=args.strict_url,
        pin_url=args.pin_url,
    )

    logger.info("Starting scrape")
    records = scrape(config)
    logger.info("Collected %s answers", len(records))

    csv_path, json_path, xlsx_path = write_outputs(records, config)
    logger.info("Wrote CSV: %s", csv_path)
    logger.info("Wrote JSON: %s", json_path)
    logger.info("Wrote XLSX: %s", xlsx_path)


if __name__ == "__main__":
    main()
