#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
智能体联网阅读工作台 · 核心工具（原创编写，仅用 Python 标准库）

给 AI 智能体一条命令就能搜索和阅读公开网络内容，无需付费 API：
  fetch           抓取公开网页，提取标题与正文
  github-search   用 GitHub 公开接口搜索仓库
  github-repo     查看仓库信息与 README
  x-profile       读取 X 公开账号近期带媒体的帖子（经 FxTwitter 公开接口）
  x-post          读取 X 单条公开帖子（经 FxTwitter 公开接口）
  youtube         读取 YouTube 公开视频的标题、作者与简介
  reddit-search   尝试 Reddit 公开搜索（被风控拦截时如实报告）
  xiaohongshu     尝试读取小红书公开笔记页（需登录时如实报告，绝不绕过）
  digest          把多个来源合并成带来源标注的调研简报
  demo            一键演示，验证环境与网络

合规边界：只读公开内容；不绕过登录、验证码与平台风控；引用必须标注来源。
每个子命令都支持 --help；加 --json 输出结构化结果；加 -o 保存到文件。
"""

import argparse
import base64
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser

VERSION = "1.0.0"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 "
    f"AgentWebReader/{VERSION}"
)
DEFAULT_TIMEOUT = 20

# 退出码：0 成功；1 参数或输入错误；2 网络/请求失败；4 平台暂不可用（已如实报告原因）
EXIT_OK = 0
EXIT_USAGE = 1
EXIT_NETWORK = 2
EXIT_PLATFORM = 4


class ReaderError(Exception):
    """带中文说明的读取错误。"""

    def __init__(self, message, exit_code=EXIT_NETWORK):
        super().__init__(message)
        self.exit_code = exit_code


def now_iso():
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


# ---------------------------------------------------------------------------
# 网络层
# ---------------------------------------------------------------------------

def http_get(url, timeout=DEFAULT_TIMEOUT, accept="text/html,application/json,*/*"):
    """发起 GET 请求，返回 (状态码, 响应头字典, 字节内容)。失败抛 ReaderError。"""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": accept,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, dict(resp.headers.items()), body
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b""
        return e.code, dict(e.headers.items()) if e.headers else {}, body
    except urllib.error.URLError as e:
        raise ReaderError(f"网络请求失败：{url}\n原因：{e.reason}。请检查网络连接后重试。")
    except TimeoutError:
        raise ReaderError(f"请求超时（{timeout} 秒）：{url}。可加大 --timeout 后重试。")
    except Exception as e:  # 兜底：把未知异常转成可读提示
        raise ReaderError(f"请求出错：{url}\n原因：{type(e).__name__}: {e}")


def decode_body(body, headers):
    """按响应头 charset 解码，失败时依次尝试 utf-8 / gb18030。"""
    charset = None
    ctype = (headers or {}).get("Content-Type", "")
    m = re.search(r"charset=([\w\-]+)", ctype, re.I)
    if m:
        charset = m.group(1)
    for enc in [charset, "utf-8", "gb18030"]:
        if not enc:
            continue
        try:
            return body.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return body.decode("utf-8", errors="ignore")


def get_json(url, timeout=DEFAULT_TIMEOUT):
    """请求并解析 JSON，返回 (状态码, 对象或 None, 原始文本)。"""
    status, headers, body = http_get(url, timeout=timeout, accept="application/json")
    text = decode_body(body, headers)
    try:
        return status, json.loads(text), text
    except json.JSONDecodeError:
        return status, None, text


def require_http_url(url):
    if not re.match(r"^https?://", url or "", re.I):
        raise ReaderError(f"链接格式不正确（需要以 http:// 或 https:// 开头）：{url}", EXIT_USAGE)
    return url


# ---------------------------------------------------------------------------
# HTML 正文提取
# ---------------------------------------------------------------------------

SKIP_TAGS = {
    "script", "style", "noscript", "nav", "footer", "header", "aside",
    "form", "button", "select", "textarea", "svg", "iframe", "input",
    "object", "embed", "canvas", "video", "audio",
}
BLOCK_TAGS = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote",
    "pre", "td", "th", "dt", "dd", "figcaption", "caption", "summary",
}
HEADING_LEVEL = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}


class PageExtractor(HTMLParser):
    """提取标题、meta 描述、正文段落与链接，跳过脚本与导航噪声。"""

    def __init__(self, base_url=""):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.title = ""
        self.meta_description = ""
        self.og_title = ""
        self.og_description = ""
        self.paragraphs = []      # [(类型, 文本)] 类型：h1..h6 / p / li / quote / pre
        self.links = []           # [(文本, 链接)]
        self._skip_depth = 0
        self._in_title = False
        self._title_parts = []
        self._cur_tag = None
        self._cur_parts = []
        self._cur_href = None
        self._link_parts = []

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "meta":
            name = (attr.get("name") or "").lower()
            prop = (attr.get("property") or "").lower()
            content = (attr.get("content") or "").strip()
            if name == "description" and content and not self.meta_description:
                self.meta_description = content
            if prop == "og:title" and content:
                self.og_title = content
            if prop == "og:description" and content:
                self.og_description = content
            return
        if tag in SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = True
            return
        if tag == "a":
            self._cur_href = attr.get("href") or ""
            self._link_parts = []
            return
        if tag in BLOCK_TAGS:
            self._flush_block()
            self._cur_tag = tag
            self._cur_parts = []
        elif tag == "br" and self._cur_tag:
            self._cur_parts.append("\n")

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS:
            if self._skip_depth:
                self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = False
            self.title = _clean_text(" ".join(self._title_parts))
            return
        if tag == "a":
            text = _clean_text(" ".join(self._link_parts))
            href = (self._cur_href or "").strip()
            if href and not href.startswith(("#", "javascript:", "mailto:", "tel:")):
                full = urllib.parse.urljoin(self.base_url, href) if self.base_url else href
                self.links.append((text or full, full))
            self._cur_href = None
            self._link_parts = []
            return
        if tag == self._cur_tag:
            self._flush_block()

    def handle_data(self, data):
        if self._in_title:
            self._title_parts.append(data)
            return
        if self._skip_depth:
            return
        if self._cur_tag:
            self._cur_parts.append(data)
        if self._cur_href is not None:
            self._link_parts.append(data)

    def _flush_block(self):
        if not self._cur_tag:
            return
        raw = "".join(self._cur_parts)
        text = _clean_text(raw, keep_newlines=(self._cur_tag == "pre"))
        if text:
            kind = self._cur_tag
            if kind == "blockquote":
                kind = "quote"
            elif kind in ("td", "th", "dt", "dd", "figcaption", "caption", "summary"):
                kind = "p"
            self.paragraphs.append((kind, text))
        self._cur_tag = None
        self._cur_parts = []

    def close(self):
        super().close()
        self._flush_block()
        # 去掉连续重复段落（常见于模板重复渲染）
        deduped = []
        for item in self.paragraphs:
            if not deduped or deduped[-1] != item:
                deduped.append(item)
        self.paragraphs = deduped


def _clean_text(text, keep_newlines=False):
    text = html.unescape(text or "")
    if keep_newlines:
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
        return "\n".join(ln for ln in lines if ln)
    return re.sub(r"\s+", " ", text).strip()


def extract_page(html_text, base_url=""):
    """从 HTML 文本提取结构化页面信息（供 fetch 与自测复用）。"""
    parser = PageExtractor(base_url=base_url)
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception:
        # HTMLParser 对残缺页面容错较好；真失败时退化为纯文本剥离
        plain = re.sub(r"<[^>]+>", " ", html_text or "")
        return {
            "title": "", "description": "",
            "paragraphs": [("p", _clean_text(plain))],
            "links": [],
        }
    title = parser.title or parser.og_title
    desc = parser.meta_description or parser.og_description
    # 链接去重并过滤过短锚文本
    seen, links = set(), []
    for text, href in parser.links:
        if href in seen:
            continue
        seen.add(href)
        links.append((text, href))
    return {
        "title": title,
        "description": desc,
        "paragraphs": parser.paragraphs,
        "links": links,
    }


def paragraphs_to_markdown(paragraphs, max_chars=None):
    """把段落渲染成 Markdown 文本；超过 max_chars 时截断并注明。"""
    lines = []
    total = 0
    truncated = False
    for kind, text in paragraphs:
        if kind in HEADING_LEVEL:
            rendered = "#" * HEADING_LEVEL[kind] + " " + text
        elif kind == "li":
            rendered = "- " + text
        elif kind == "quote":
            rendered = "> " + text
        elif kind == "pre":
            rendered = "```\n" + text + "\n```"
        else:
            rendered = text
        if max_chars and total + len(rendered) > max_chars:
            remain = max_chars - total
            if remain > 50:
                lines.append(rendered[:remain] + "…")
            truncated = True
            break
        lines.append(rendered)
        total += len(rendered) + 2
    body = "\n\n".join(lines)
    return body, truncated


# ---------------------------------------------------------------------------
# 输出辅助
# ---------------------------------------------------------------------------

def emit(text, data, as_json, output):
    """统一输出：--json 输出 JSON，否则输出文本；-o 保存到文件。"""
    if as_json:
        payload = json.dumps(data, ensure_ascii=False, indent=2)
    else:
        payload = text
    if output:
        with open(output, "w", encoding="utf-8") as f:
            f.write(payload + ("\n" if not payload.endswith("\n") else ""))
        print(f"已保存到：{output}")
    else:
        print(payload)
    return EXIT_OK


def truncate_text(text, max_chars):
    if max_chars and len(text) > max_chars:
        return text[:max_chars] + f"\n\n（内容过长，已截断：原文共 {len(text)} 字符，此处显示前 {max_chars} 字符。可用 --max-chars 调整。）", True
    return text, False


# ---------------------------------------------------------------------------
# fetch：抓取公开网页
# ---------------------------------------------------------------------------

def cmd_fetch(args):
    url = require_http_url(args.url)
    status, headers, body = http_get(url, timeout=args.timeout)
    if status >= 400:
        raise ReaderError(
            f"抓取失败：{url} 返回 HTTP {status}。\n"
            "可能原因：页面不存在、需要登录、或站点拦截了自动访问。本工具不会绕过登录与风控；"
            "可换一个公开链接，或把页面内容粘贴给我后用 digest 整理。"
        )
    text = decode_body(body, headers)
    page = extract_page(text, base_url=url)
    body_md, truncated = paragraphs_to_markdown(page["paragraphs"], max_chars=args.max_chars)
    title = page["title"] or "（无标题）"
    lines = [f"# {title}", "", f"来源：{url}", f"抓取时间：{now_iso()}"]
    if page["description"]:
        lines += ["", f"页面描述：{page['description']}"]
    lines += ["", "## 正文", "", body_md or "（未能提取到正文段落，页面可能主要由脚本渲染。）"]
    if truncated:
        lines += ["", f"（正文已截断至约 {args.max_chars} 字符，可用 --max-chars 调整上限。）"]
    if page["links"]:
        lines += ["", "## 页面链接（前 20 条）", ""]
        for t, href in page["links"][:20]:
            lines.append(f"- [{t}]({href})")
    data = {
        "command": "fetch", "url": url, "status": status,
        "title": title, "description": page["description"],
        "fetched_at": now_iso(), "truncated": truncated,
        "paragraphs": [{"kind": k, "text": t} for k, t in page["paragraphs"]],
        "links": [{"text": t, "url": h} for t, h in page["links"][:50]],
    }
    return emit("\n".join(lines), data, args.json, args.output)


# ---------------------------------------------------------------------------
# GitHub
# ---------------------------------------------------------------------------

def parse_github_repo(value):
    """把 owner/repo 或 GitHub 仓库链接解析成 (owner, repo)。"""
    v = (value or "").strip().rstrip("/")
    m = re.search(r"github\.com/([^/\s]+)/([^/\s#?]+)", v)
    if m:
        return m.group(1), m.group(2).removesuffix(".git")
    m = re.fullmatch(r"([^/\s]+)/([^/\s]+)", v)
    if m:
        return m.group(1), m.group(2).removesuffix(".git")
    raise ReaderError(f"仓库格式不正确，请用 owner/repo 或 GitHub 仓库链接：{value}", EXIT_USAGE)


def format_github_search(payload, limit):
    items = (payload or {}).get("items") or []
    rows = []
    for it in items[:limit]:
        rows.append({
            "full_name": it.get("full_name", ""),
            "stars": it.get("stargazers_count", 0),
            "forks": it.get("forks_count", 0),
            "language": it.get("language") or "未标注",
            "description": it.get("description") or "（无简介）",
            "url": it.get("html_url", ""),
            "updated_at": it.get("updated_at", ""),
        })
    return rows


def cmd_github_search(args):
    q = urllib.parse.quote(args.keyword)
    url = f"https://api.github.com/search/repositories?q={q}&per_page={max(1, min(args.limit, 30))}"
    status, payload, raw = get_json(url, timeout=args.timeout)
    if status == 403:
        raise ReaderError(
            "GitHub 公开接口暂时限流（HTTP 403）：未登录搜索每分钟约 10 次。请稍等一分钟再试，"
            "或缩小关键词范围。本工具不使用任何付费或私人令牌。"
        )
    if status != 200 or payload is None:
        raise ReaderError(f"GitHub 搜索失败（HTTP {status}）。返回片段：{raw[:200]}")
    rows = format_github_search(payload, args.limit)
    total = payload.get("total_count", len(rows))
    lines = [f"# GitHub 搜索：{args.keyword}", "", f"共找到约 {total} 个仓库，以下是前 {len(rows)} 个：", ""]
    for i, r in enumerate(rows, 1):
        lines.append(f"{i}. **{r['full_name']}**（★ {r['stars']} · {r['language']}）")
        lines.append(f"   {r['description']}")
        lines.append(f"   链接：{r['url']}（最近更新：{r['updated_at']}）")
    lines += ["", f"来源：GitHub 公开搜索接口，查询时间：{now_iso()}"]
    data = {"command": "github-search", "keyword": args.keyword, "total_count": total,
            "results": rows, "fetched_at": now_iso()}
    return emit("\n".join(lines), data, args.json, args.output)


def cmd_github_repo(args):
    owner, repo = parse_github_repo(args.repo)
    full = f"{owner}/{repo}"
    status, info, raw = get_json(f"https://api.github.com/repos/{full}", timeout=args.timeout)
    if status == 404:
        raise ReaderError(f"仓库不存在或为私有仓库：{full}。本工具只读取公开仓库。", EXIT_USAGE)
    if status != 200 or info is None:
        raise ReaderError(f"读取仓库信息失败（HTTP {status}）。返回片段：{raw[:200]}")

    readme_text, readme_name, readme_url = "", "", ""
    rstatus, rpayload, _ = get_json(f"https://api.github.com/repos/{full}/readme", timeout=args.timeout)
    if rstatus == 200 and rpayload:
        readme_name = rpayload.get("name", "README")
        readme_url = rpayload.get("html_url", "")
        content_b64 = rpayload.get("content") or ""
        try:
            readme_text = base64.b64decode(content_b64).decode("utf-8", errors="ignore")
        except Exception:
            readme_text = ""
    readme_shown, truncated = truncate_text(readme_text, args.max_chars) if readme_text else ("", False)

    lic = (info.get("license") or {}).get("name") or "未标注"
    lines = [
        f"# {full}", "",
        f"简介：{info.get('description') or '（无简介）'}",
        f"星标：{info.get('stargazers_count', 0)} · 分叉：{info.get('forks_count', 0)} · 主要语言：{info.get('language') or '未标注'}",
        f"许可证：{lic} · 默认分支：{info.get('default_branch', '')} · 最近更新：{info.get('updated_at', '')}",
    ]
    if info.get("topics"):
        lines.append(f"主题标签：{', '.join(info['topics'])}")
    if info.get("homepage"):
        lines.append(f"主页：{info['homepage']}")
    lines += [f"仓库链接：{info.get('html_url', '')}", ""]
    if readme_text:
        lines += [f"## {readme_name}（原文节选）", "", readme_shown]
        if readme_url:
            lines += ["", f"README 完整链接：{readme_url}"]
    else:
        lines += ["## README", "", "（该仓库未提供可公开读取的 README，或读取失败。）"]
    lines += ["", f"来源：GitHub 公开接口，查询时间：{now_iso()}"]
    data = {
        "command": "github-repo", "full_name": full,
        "description": info.get("description") or "",
        "stars": info.get("stargazers_count", 0), "forks": info.get("forks_count", 0),
        "language": info.get("language") or "", "license": lic,
        "url": info.get("html_url", ""), "updated_at": info.get("updated_at", ""),
        "readme_name": readme_name, "readme_url": readme_url,
        "readme_excerpt": readme_shown, "readme_truncated": truncated,
        "fetched_at": now_iso(),
    }
    return emit("\n".join(lines), data, args.json, args.output)


# ---------------------------------------------------------------------------
# X（经 FxTwitter 公开接口，只读公开帖子）
# ---------------------------------------------------------------------------

def parse_x_post_id(value):
    v = (value or "").strip()
    m = re.search(r"/status/(\d+)", v)
    if m:
        return m.group(1)
    if re.fullmatch(r"\d{5,}", v):
        return v
    raise ReaderError(f"无法识别帖子 ID，请提供 X 帖子链接或纯数字 ID：{value}", EXIT_USAGE)


def parse_x_media(tweet):
    """从 FxTwitter 帖子对象里提取媒体链接（容错解析）。"""
    media = (tweet or {}).get("media") or {}
    urls = []
    for item in media.get("all") or []:
        if not isinstance(item, dict):
            continue
        if item.get("url"):
            urls.append(item["url"])
        for variant in item.get("variants") or []:
            if isinstance(variant, dict) and variant.get("url"):
                urls.append(variant["url"])
                break
    return urls


def format_x_tweet(tweet):
    author = (tweet or {}).get("author") or {}
    return {
        "id": str(tweet.get("id", "")),
        "url": tweet.get("url", ""),
        "author": author.get("name", ""),
        "screen_name": author.get("screen_name", ""),
        "created_at": tweet.get("created_at", ""),
        "text": tweet.get("text", ""),
        "likes": tweet.get("likes", 0),
        "reposts": tweet.get("reposts", tweet.get("retweets", 0)),
        "replies": tweet.get("replies", 0),
        "views": tweet.get("views", 0),
        "media": parse_x_media(tweet),
    }


def _x_tweet_lines(t, heading=None):
    lines = []
    if heading:
        lines += [heading, ""]
    lines.append(f"作者：{t['author']}（@{t['screen_name']}）· 时间：{t['created_at']}")
    lines.append(f"互动：赞 {t['likes']} · 转发 {t['reposts']} · 回复 {t['replies']} · 浏览 {t['views']}")
    lines += ["", t["text"] or "（无文本）"]
    if t["media"]:
        lines += ["", "媒体链接："]
        lines += [f"- {u}" for u in t["media"]]
    lines += ["", f"帖子链接：{t['url']}"]
    return lines


def cmd_x_profile(args):
    account = (args.account or "").strip().lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,15}", account):
        raise ReaderError(f"账号格式不正确（应为 X 用户名，可带 @）：{args.account}", EXIT_USAGE)
    # 实测：FxTwitter 该接口对用户名大小写敏感，且连续快速请求时偶有瞬时 404；
    # X 用户名本身不区分大小写，故依次尝试大小写变体（仍是同一账号），
    # 变体之间留间隔，全部失败后再等几秒重试一次（礼貌访问，避免触发限流）。
    import time as _time

    candidates = []
    for cand in [account, account.capitalize(), account.upper(), account.lower()]:
        if cand not in candidates:
            candidates.append(cand)
    status, payload = 0, None
    for attempt, cand in enumerate(candidates):
        if attempt:
            _time.sleep(1.5)
        status, payload, raw = get_json(
            f"https://api.fxtwitter.com/2/profile/{cand}/media", timeout=args.timeout)
        if status == 200 and payload and payload.get("code") == 200:
            account = cand
            break
    if status != 200 or not payload or payload.get("code") != 200:
        _time.sleep(8)
        status, payload, raw = get_json(
            f"https://api.fxtwitter.com/2/profile/{candidates[0]}/media", timeout=args.timeout)
    if status != 200 or not payload or payload.get("code") != 200:
        raise ReaderError(
            f"读取 X 账号失败（HTTP {status}）：@{account}。可能原因：账号不存在、已设为私密、"
            "或公开接口暂时不可用。本工具只读取公开帖子，不登录、不绕过隐私设置。"
        )
    results = payload.get("results") or []
    tweets = [format_x_tweet(t) for t in results[: args.limit]]
    lines = [f"# X 账号 @{account} 近期帖子（带媒体）", ""]
    if not tweets:
        lines.append("（该账号近期没有带媒体的公开帖子，或接口未返回结果。）")
    for i, t in enumerate(tweets, 1):
        lines += _x_tweet_lines(t, heading=f"## 第 {i} 条")
        lines += ["", "---", ""]
    lines.append("说明：此接口返回的是带媒体（图片/视频）的公开帖子，不含纯文字帖与回复。")
    lines.append(f"来源：FxTwitter 公开接口，查询时间：{now_iso()}")
    data = {"command": "x-profile", "account": account, "results": tweets, "fetched_at": now_iso()}
    return emit("\n".join(lines), data, args.json, args.output)


def cmd_x_post(args):
    post_id = parse_x_post_id(args.post)
    status, payload, raw = get_json(f"https://api.fxtwitter.com/status/{post_id}", timeout=args.timeout)
    tweet_raw = (payload or {}).get("tweet") if payload else None
    if status != 200 or not tweet_raw:
        raise ReaderError(
            f"读取帖子失败（HTTP {status}）：ID {post_id}。可能原因：帖子已删除、账号私密、"
            "或公开接口暂时不可用。本工具只读取公开帖子。"
        )
    t = format_x_tweet(tweet_raw)
    lines = _x_tweet_lines(t, heading=f"# X 帖子 {post_id}")
    lines += ["", f"来源：FxTwitter 公开接口，查询时间：{now_iso()}"]
    data = {"command": "x-post", "post": t, "fetched_at": now_iso()}
    return emit("\n".join(lines), data, args.json, args.output)


# ---------------------------------------------------------------------------
# YouTube
# ---------------------------------------------------------------------------

def parse_youtube_id(value):
    v = (value or "").strip()
    patterns = [
        r"[?&]v=([A-Za-z0-9_\-]{6,})",
        r"youtu\.be/([A-Za-z0-9_\-]{6,})",
        r"/shorts/([A-Za-z0-9_\-]{6,})",
        r"/embed/([A-Za-z0-9_\-]{6,})",
        r"/live/([A-Za-z0-9_\-]{6,})",
    ]
    for pat in patterns:
        m = re.search(pat, v)
        if m:
            return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_\-]{6,}", v):
        return v
    raise ReaderError(f"无法识别 YouTube 视频 ID，请提供视频链接：{value}", EXIT_USAGE)


def _meta_content(html_text, attr, value):
    m = re.search(rf'<meta[^>]*{attr}="{re.escape(value)}"[^>]*content="([^"]*)"', html_text)
    if not m:
        m = re.search(rf'<meta[^>]*content="([^"]*)"[^>]*{attr}="{re.escape(value)}"', html_text)
    return html.unescape(m.group(1)) if m else ""


def _json_string_field(html_text, field):
    m = re.search(rf'"{field}":"((?:[^"\\]|\\.)*)"', html_text)
    if not m:
        return ""
    try:
        return json.loads('"' + m.group(1) + '"')
    except Exception:
        return m.group(1)


def cmd_youtube(args):
    vid = parse_youtube_id(args.url)
    watch_url = f"https://www.youtube.com/watch?v={vid}"
    notes = []

    title = author = author_url = thumb = ""
    oembed_url = "https://www.youtube.com/oembed?url=" + urllib.parse.quote(watch_url, safe="") + "&format=json"
    status, payload, _ = get_json(oembed_url, timeout=args.timeout)
    if status == 200 and payload:
        title = payload.get("title", "")
        author = payload.get("author_name", "")
        author_url = payload.get("author_url", "")
        thumb = payload.get("thumbnail_url", "")
    else:
        notes.append(f"oEmbed 接口未返回信息（HTTP {status}），改用视频页信息。")

    description = publish_date = view_count = length_seconds = ""
    try:
        wstatus, wheaders, wbody = http_get(watch_url, timeout=args.timeout)
        if wstatus == 200:
            page = decode_body(wbody, wheaders)
            title = title or _meta_content(page, "name", "title")
            description = _json_string_field(page, "shortDescription") or _meta_content(page, "name", "description")
            publish_date = _json_string_field(page, "publishDate")
            view_count = _json_string_field(page, "viewCount")
            length_seconds = _json_string_field(page, "lengthSeconds")
        else:
            notes.append(f"视频页抓取返回 HTTP {wstatus}，简介信息可能不完整。")
    except ReaderError as e:
        notes.append(f"视频页抓取失败：{e}")

    if not title:
        raise ReaderError(f"未能读取该视频信息：{watch_url}。视频可能已下架、设为私密或地区受限。")

    duration = ""
    if length_seconds.isdigit():
        s = int(length_seconds)
        duration = f"{s // 60} 分 {s % 60} 秒"
    desc_shown, truncated = truncate_text(description, args.max_chars) if description else ("", False)

    lines = [f"# {title}", "", f"作者：{author}（{author_url}）" if author else "作者：（未取到）"]
    if publish_date:
        lines.append(f"发布时间：{publish_date}")
    if view_count:
        lines.append(f"播放量（抓取时）：{view_count}")
    if duration:
        lines.append(f"时长：{duration}")
    lines += [f"视频链接：{watch_url}"]
    if thumb:
        lines.append(f"封面图：{thumb}")
    lines += ["", "## 简介", "", desc_shown or "（未能取到简介文本。）"]
    lines += ["", "## 能取到与取不到", "",
              "能取到：标题、作者、简介、发布时间、播放量、时长、封面图（公开视频）。",
              "取不到：字幕全文与逐字稿（本工具不承诺字幕；需要时请在视频页开启字幕后把文本粘贴给我整理）、评论区、私密/会员视频内容。"]
    for n in notes:
        lines.append(f"备注：{n}")
    lines += ["", f"来源：YouTube 公开接口与视频页，查询时间：{now_iso()}"]
    data = {
        "command": "youtube", "video_id": vid, "url": watch_url, "title": title,
        "author": author, "author_url": author_url, "description": desc_shown,
        "description_truncated": truncated, "publish_date": publish_date,
        "view_count": view_count, "duration_seconds": length_seconds,
        "thumbnail_url": thumb, "notes": notes, "fetched_at": now_iso(),
    }
    return emit("\n".join(lines), data, args.json, args.output)


# ---------------------------------------------------------------------------
# Reddit（公开接口常被风控拦截：尝试后如实报告，绝不绕过）
# ---------------------------------------------------------------------------

def parse_rss_atom(xml_text):
    """解析 RSS/Atom 文本，返回条目列表（供 reddit-search 与自测复用）。"""
    entries = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return entries
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for entry in root.findall(".//atom:entry", ns):
        title_el = entry.find("atom:title", ns)
        link_el = entry.find("atom:link", ns)
        upd_el = entry.find("atom:updated", ns)
        sum_el = entry.find("atom:summary", ns)
        content_el = entry.find("atom:content", ns)
        summary = ""
        if sum_el is not None and sum_el.text:
            summary = _clean_text(re.sub(r"<[^>]+>", " ", sum_el.text))
        elif content_el is not None and content_el.text:
            summary = _clean_text(re.sub(r"<[^>]+>", " ", content_el.text))
        entries.append({
            "title": (title_el.text or "").strip() if title_el is not None else "",
            "url": link_el.get("href", "") if link_el is not None else "",
            "updated": (upd_el.text or "").strip() if upd_el is not None else "",
            "summary": summary[:500],
        })
    if not entries:  # RSS 2.0 兜底
        for item in root.findall(".//item"):
            def txt(tag):
                el = item.find(tag)
                return (el.text or "").strip() if el is not None and el.text else ""
            entries.append({
                "title": txt("title"), "url": txt("link"),
                "updated": txt("pubDate"),
                "summary": _clean_text(re.sub(r"<[^>]+>", " ", txt("description")))[:500],
            })
    return entries


def cmd_reddit_search(args):
    kw = urllib.parse.quote(args.keyword)
    attempts = []

    # 尝试一：公开 JSON 接口
    status, payload, _ = get_json(f"https://www.reddit.com/search.json?q={kw}&limit={args.limit}", timeout=args.timeout)
    attempts.append(f"search.json 返回 HTTP {status}")
    if status == 200 and payload:
        children = ((payload.get("data") or {}).get("children")) or []
        rows = []
        for ch in children[: args.limit]:
            d = ch.get("data") or {}
            rows.append({
                "title": d.get("title", ""), "subreddit": d.get("subreddit", ""),
                "score": d.get("score", 0), "comments": d.get("num_comments", 0),
                "url": "https://www.reddit.com" + (d.get("permalink") or ""),
                "summary": (d.get("selftext") or "")[:300],
            })
        if rows:
            lines = [f"# Reddit 搜索：{args.keyword}", ""]
            for i, r in enumerate(rows, 1):
                lines.append(f"{i}. **{r['title']}**（r/{r['subreddit']} · 赞 {r['score']} · 评论 {r['comments']}）")
                if r["summary"]:
                    lines.append(f"   {r['summary']}")
                lines.append(f"   链接：{r['url']}")
            lines += ["", f"来源：Reddit 公开接口，查询时间：{now_iso()}"]
            data = {"command": "reddit-search", "keyword": args.keyword, "status": "ok",
                    "results": rows, "attempts": attempts, "fetched_at": now_iso()}
            return emit("\n".join(lines), data, args.json, args.output)

    # 尝试二：公开 RSS
    for rss_url in [
        f"https://www.reddit.com/search.rss?q={kw}",
        f"https://old.reddit.com/search.rss?q={kw}",
    ]:
        rstatus, rheaders, rbody = http_get(rss_url, timeout=args.timeout, accept="application/atom+xml,application/rss+xml,*/*")
        attempts.append(f"{rss_url} 返回 HTTP {rstatus}")
        if rstatus == 200:
            entries = parse_rss_atom(decode_body(rbody, rheaders))
            if entries:
                rows = entries[: args.limit]
                lines = [f"# Reddit 搜索：{args.keyword}", ""]
                for i, r in enumerate(rows, 1):
                    lines.append(f"{i}. **{r['title']}**")
                    if r["summary"]:
                        lines.append(f"   {r['summary']}")
                    lines.append(f"   链接：{r['url']}")
                lines += ["", f"来源：Reddit 公开 RSS，查询时间：{now_iso()}"]
                data = {"command": "reddit-search", "keyword": args.keyword, "status": "ok",
                        "results": rows, "attempts": attempts, "fetched_at": now_iso()}
                return emit("\n".join(lines), data, args.json, args.output)

    # 全部失败：如实报告，不伪造结果
    search_page = f"https://www.reddit.com/search/?q={kw}"
    lines = [
        f"# Reddit 搜索：{args.keyword}（本次未取到结果）", "",
        "失败原因：Reddit 对自动访问有风控，本机请求被拦截，未能通过公开接口读到帖子。",
        "已尝试：" + "；".join(attempts) + "。",
        "本工具不会绕过风控（不伪装登录、不破解验证），因此如实报告，不编造帖子内容。", "",
        "替代做法：",
        f"1. 在浏览器打开搜索页查看：{search_page}",
        "2. 把感兴趣的帖子链接或正文粘贴给我，我用 digest 整理成简报；帖子页若为公开内容，可尝试 fetch 读取。",
        "3. 过一段时间重试（风控可能随网络环境变化）；或换其他平台交叉核对同一问题。",
        "", f"查询时间：{now_iso()}",
    ]
    data = {"command": "reddit-search", "keyword": args.keyword, "status": "unavailable",
            "attempts": attempts, "search_page": search_page, "fetched_at": now_iso()}
    emit("\n".join(lines), data, args.json, args.output)
    return EXIT_PLATFORM


# ---------------------------------------------------------------------------
# 小红书（只尝试公开页面；需登录/需脚本渲染时如实报告，绝不绕过）
# ---------------------------------------------------------------------------

GENERIC_XHS_TITLES = {"小红书 - 你的生活兴趣社区", "rednote (小红书) - global lifestyle hub", "小红书"}


def extract_xhs_note(html_text):
    """尝试从公开页面提取笔记标题与正文；提取不到返回 None（不绕过任何登录墙）。"""
    title = _meta_content(html_text, "property", "og:title") or _meta_content(html_text, "name", "title")
    desc = _meta_content(html_text, "property", "og:description") or _meta_content(html_text, "name", "description")
    if title and title.strip() not in GENERIC_XHS_TITLES and desc:
        return {"title": title.strip(), "description": desc.strip(), "via": "页面 meta"}
    # 尝试解析页面内嵌的初始状态 JSON 中的笔记字段（仅读取公开页面已下发的数据）
    m = re.search(r'"note"\s*:\s*\{', html_text)
    if m:
        snippet = html_text[m.start(): m.start() + 20000]
        tm = re.search(r'"title"\s*:\s*"((?:[^"\\]|\\.)*)"', snippet)
        dm = re.search(r'"desc"\s*:\s*"((?:[^"\\]|\\.)*)"', snippet)
        if tm and dm:
            try:
                t = json.loads('"' + tm.group(1) + '"')
                d = json.loads('"' + dm.group(1) + '"')
            except Exception:
                t, d = tm.group(1), dm.group(1)
            if t.strip() and d.strip():
                return {"title": t.strip(), "description": d.strip(), "via": "页面公开数据"}
    return None


def cmd_xiaohongshu(args):
    url = require_http_url(args.url)
    if "xiaohongshu.com" not in url and "xhslink.com" not in url:
        raise ReaderError("这不是小红书链接。小红书笔记链接形如 https://www.xiaohongshu.com/discovery/item/... 或 xhslink.com 短链。", EXIT_USAGE)
    status, headers, body = http_get(url, timeout=args.timeout)
    page = decode_body(body, headers)
    note = extract_xhs_note(page) if status == 200 else None
    if note:
        desc_shown, truncated = truncate_text(note["description"], args.max_chars)
        lines = [f"# {note['title']}", "", desc_shown, "",
                 f"来源：{url}", f"读取方式：{note['via']}，查询时间：{now_iso()}",
                 "说明：仅提取公开页面已下发的标题与正文摘要，图片与评论不在读取范围。"]
        data = {"command": "xiaohongshu", "url": url, "status": "ok", "note": note,
                "description_truncated": truncated, "fetched_at": now_iso()}
        return emit("\n".join(lines), data, args.json, args.output)

    lines = [
        "# 小红书笔记（本次无法公开读取）", "",
        f"链接：{url}（HTTP {status}）",
        "结论：该页面需登录或需脚本渲染后才能看到笔记正文，公开页面未下发可读的标题与正文。",
        "本工具不会绕过登录、验证码与风控，因此不强行抓取，也不编造笔记内容。", "",
        "替代流程（推荐）：",
        "1. 你在小红书 App 或浏览器打开这篇笔记，把标题与正文复制粘贴给我；",
        "2. 我把粘贴内容存为来源文件，再用 digest 合并成带来源标注的简报；",
        "3. 若笔记有公开的网页版镜像或作者在其他平台同步发布，可把那个公开链接发我用 fetch 读取。",
        "", f"查询时间：{now_iso()}",
    ]
    data = {"command": "xiaohongshu", "url": url, "status": "login_required",
            "http_status": status, "fetched_at": now_iso()}
    emit("\n".join(lines), data, args.json, args.output)
    return EXIT_PLATFORM


# ---------------------------------------------------------------------------
# digest：多来源合并简报
# ---------------------------------------------------------------------------

def parse_source_file(path):
    """读取一个来源文件，提取标题、来源链接与要点摘录。"""
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        text = f.read()
    title = ""
    m = re.search(r"^#\s+(.+)$", text, re.M)
    if m:
        title = m.group(1).strip()
    source = ""
    # 优先「来源：」行（链接型或文字型），其次各类链接行，最后任意网址
    m = re.search(r"^来源[:：]\s*(https?://\S+)", text, re.M)
    if m:
        source = m.group(1).strip()
    if not source:
        m = re.search(r"^来源[:：]\s*(.+)$", text, re.M)
        if m:
            source = m.group(1).strip()
    if not source:
        m = re.search(r"(?:帖子链接|视频链接|仓库链接|链接)[:：]\s*(https?://\S+)", text)
        if m:
            source = m.group(1).strip()
    if not source:
        m = re.search(r"https?://\S+", text)
        if m:
            source = m.group(0)
    # 摘录：跳过标题与元信息行，取前几段正文
    body_lines = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith("#") or s.startswith(("来源：", "抓取时间：", "查询时间：", "页面描述：")):
            continue
        if s.startswith(("作者：", "互动：", "星标：", "简介：")):
            body_lines.append(s)
            continue
        body_lines.append(s)
    excerpt = "\n".join(body_lines)
    excerpt, _ = truncate_text(excerpt, 800)
    return {"file": path, "title": title or path, "source": source, "excerpt": excerpt}


def build_digest(sources, title, question):
    lines = [f"# {title}", "", f"生成时间：{now_iso()} · 来源数量：{len(sources)}", ""]
    lines += ["## 调研问题", "", question or "（未填写：请补充本次调研要回答的问题）", ""]
    lines += ["## 结论", "",
              "（待综合填写：请智能体在核对下方证据后，用自己的话写出结论；每条结论后标注来源编号，如 [1][2]。）", ""]
    lines += ["## 证据与来源", ""]
    for i, s in enumerate(sources, 1):
        lines.append(f"### [{i}] {s['title']}")
        lines.append("")
        lines.append(s["excerpt"] or "（该来源文件无可摘录正文）")
        lines.append("")
        lines.append(f"来源：{s['source'] or '（未标注链接，见本地文件 ' + s['file'] + '）'}")
        lines.append("")
    lines += ["## 待核实事项", "",
              "- [ ] 关键结论是否至少有 2 个独立来源相互印证？",
              "- [ ] 数据与说法是否有明确时间？是否已过期？",
              "- [ ] 是否有来源之间互相矛盾之处需要向用户说明？",
              ""]
    lines += ["## 来源清单", ""]
    for i, s in enumerate(sources, 1):
        lines.append(f"{i}. {s['title']} — {s['source'] or s['file']}")
    return "\n".join(lines)


def cmd_digest(args):
    sources = []
    for path in args.files:
        try:
            sources.append(parse_source_file(path))
        except FileNotFoundError:
            raise ReaderError(f"来源文件不存在：{path}", EXIT_USAGE)
    text = build_digest(sources, args.title, args.question)
    data = {"command": "digest", "title": args.title, "question": args.question,
            "sources": sources, "fetched_at": now_iso()}
    return emit(text, data, args.json, args.output)


# ---------------------------------------------------------------------------
# demo
# ---------------------------------------------------------------------------

def cmd_demo(args):
    print("智能体联网阅读工作台 · 一键演示")
    print("=" * 40)
    ok = True
    print("\n[1/2] 抓取公开网页 https://example.com/")
    try:
        status, headers, body = http_get("https://example.com/", timeout=args.timeout)
        page = extract_page(decode_body(body, headers), base_url="https://example.com/")
        print(f"  成功（HTTP {status}）：标题「{page['title']}」，提取段落 {len(page['paragraphs'])} 段")
        if page["paragraphs"]:
            print(f"  首段：{page['paragraphs'][0][1][:80]}")
    except ReaderError as e:
        ok = False
        print(f"  失败：{e}")

    print("\n[2/2] GitHub 公开搜索「web reader」")
    try:
        status, payload, _ = get_json(
            "https://api.github.com/search/repositories?q=web+reader&per_page=3", timeout=args.timeout)
        if status == 200 and payload:
            rows = format_github_search(payload, 3)
            print(f"  成功：共约 {payload.get('total_count')} 个仓库，前 3 个：")
            for r in rows:
                print(f"  - {r['full_name']}（★ {r['stars']}）{r['url']}")
        else:
            ok = False
            print(f"  失败：HTTP {status}（可能触发未登录限流，稍后重试）")
    except ReaderError as e:
        ok = False
        print(f"  失败：{e}")

    print("\n" + ("演示通过：环境与网络正常，可以开始使用。" if ok else "演示未完全通过：请按上方提示检查网络后重试。"))
    return EXIT_OK if ok else EXIT_NETWORK


# ---------------------------------------------------------------------------
# 命令行入口
# ---------------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(
        prog="web_reader.py",
        description="智能体联网阅读工作台：搜索与阅读公开网络内容（网页/GitHub/X/YouTube/Reddit/小红书），无需付费 API。只读公开内容，不绕过登录与风控。",
    )
    p.add_argument("--version", action="version", version=f"agent-web-reader {VERSION}")
    sub = p.add_subparsers(dest="command")

    def common(sp):
        sp.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
        sp.add_argument("-o", "--output", help="把结果保存到指定文件")
        sp.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="请求超时秒数（默认 20）")

    sp = sub.add_parser("fetch", help="抓取公开网页，提取标题与正文")
    sp.add_argument("url", help="网页链接")
    sp.add_argument("--max-chars", type=int, default=20000, help="正文最大字符数，超出截断并注明（默认 20000）")
    common(sp)
    sp.set_defaults(func=cmd_fetch)

    sp = sub.add_parser("github-search", help="用 GitHub 公开接口搜索仓库")
    sp.add_argument("keyword", help="搜索关键词")
    sp.add_argument("--limit", type=int, default=10, help="返回条数（默认 10）")
    common(sp)
    sp.set_defaults(func=cmd_github_search)

    sp = sub.add_parser("github-repo", help="查看仓库信息与 README")
    sp.add_argument("repo", help="owner/repo 或 GitHub 仓库链接")
    sp.add_argument("--max-chars", type=int, default=8000, help="README 最大字符数，超出截断并注明（默认 8000）")
    common(sp)
    sp.set_defaults(func=cmd_github_repo)

    sp = sub.add_parser("x-profile", help="读取 X 公开账号近期带媒体的帖子")
    sp.add_argument("account", help="X 用户名（可带 @）")
    sp.add_argument("--limit", type=int, default=10, help="返回条数（默认 10）")
    common(sp)
    sp.set_defaults(func=cmd_x_profile)

    sp = sub.add_parser("x-post", help="读取 X 单条公开帖子")
    sp.add_argument("post", help="帖子链接或纯数字 ID")
    common(sp)
    sp.set_defaults(func=cmd_x_post)

    sp = sub.add_parser("youtube", help="读取 YouTube 公开视频信息")
    sp.add_argument("url", help="视频链接")
    sp.add_argument("--max-chars", type=int, default=4000, help="简介最大字符数，超出截断并注明（默认 4000）")
    common(sp)
    sp.set_defaults(func=cmd_youtube)

    sp = sub.add_parser("reddit-search", help="尝试 Reddit 公开搜索（被拦截时如实报告）")
    sp.add_argument("keyword", help="搜索关键词")
    sp.add_argument("--limit", type=int, default=10, help="返回条数（默认 10）")
    common(sp)
    sp.set_defaults(func=cmd_reddit_search)

    sp = sub.add_parser("xiaohongshu", help="尝试读取小红书公开笔记页（需登录时如实报告）")
    sp.add_argument("url", help="小红书笔记链接")
    sp.add_argument("--max-chars", type=int, default=4000, help="正文最大字符数，超出截断并注明（默认 4000）")
    common(sp)
    sp.set_defaults(func=cmd_xiaohongshu)

    sp = sub.add_parser("digest", help="把多个来源文件合并成调研简报")
    sp.add_argument("files", nargs="+", help="来源文件（fetch 等命令保存的文本），可多个")
    sp.add_argument("--title", default="调研简报", help="简报标题（默认：调研简报）")
    sp.add_argument("--question", default="", help="本次调研要回答的问题")
    common(sp)
    sp.set_defaults(func=cmd_digest)

    sp = sub.add_parser("demo", help="一键演示：验证环境与网络")
    sp.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="请求超时秒数（默认 20）")
    sp.set_defaults(func=cmd_demo)

    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return EXIT_USAGE
    try:
        return args.func(args)
    except ReaderError as e:
        print(f"出错：{e}", file=sys.stderr)
        return e.exit_code
    except KeyboardInterrupt:
        print("已取消。", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
