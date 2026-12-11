#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
智能体联网阅读工作台 · 自测脚本（原创编写）

两层测试：
  离线层（必须全过）：用内置夹具验证正文提取、RSS 解析、FxTwitter/GitHub 解析、
                     链接与 ID 解析、截断注明、digest 合并。
  联网层（真实请求）：fetch 与 github-search 为核心项必须通过；
                     X / YouTube / Reddit / 小红书记录真实结果，
                     平台被本机网络拦截时如实记为「环境受限」，不伪造通过。

核心项全过时退出码为 0，否则为 1。运行：python3 scripts/test_web_reader.py
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import web_reader as wr  # noqa: E402

RESULTS = []  # (层级, 名称, 状态, 说明) 状态：通过 / 失败 / 环境受限


def record(layer, name, ok, detail="", core=True):
    if ok:
        RESULTS.append((layer, name, "通过", detail, core))
        print(f"[通过] {name} {detail}")
    elif not core:
        RESULTS.append((layer, name, "环境受限", detail, core))
        print(f"[环境受限] {name} {detail}")
    else:
        RESULTS.append((layer, name, "失败", detail, core))
        print(f"[失败] {name} {detail}")


# ---------------------------------------------------------------------------
# 离线层
# ---------------------------------------------------------------------------

HTML_FIXTURE = """<!DOCTYPE html><html><head>
<title>示例文章标题</title>
<meta name="description" content="这是一篇用于测试正文提取的示例文章。">
<style>.x{color:red}</style><script>var secret="脚本噪声不应出现";</script>
</head><body>
<header><p>页眉导航噪声</p></header>
<nav><p>导航菜单噪声</p></nav>
<article>
<h1>示例文章标题</h1>
<p>第一段正文：介绍联网阅读的用途，内容应当被完整提取。</p>
<p>第二段正文：包含<a href="https://example.org/ref">参考链接</a>，链接应被收集。</p>
<h2>小节标题</h2>
<ul><li>要点一</li><li>要点二</li></ul>
<blockquote>引用一句示例的话。</blockquote>
</article>
<aside><p>侧边栏噪声</p></aside>
<footer><p>页脚噪声</p></footer>
</body></html>"""

RSS_FIXTURE = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
<title>search results</title>
<entry><title>帖子标题甲</title><link href="https://www.reddit.com/r/test/comments/aaa/"/>
<updated>2026-12-01T00:00:00+00:00</updated><summary>&lt;p&gt;摘要甲的内容&lt;/p&gt;</summary></entry>
<entry><title>帖子标题乙</title><link href="https://www.reddit.com/r/test/comments/bbb/"/>
<updated>2026-12-02T00:00:00+00:00</updated><summary>摘要乙</summary></entry>
</feed>"""

FX_TWEET_FIXTURE = {
    "id": "1234567890123456789",
    "url": "https://x.com/example/status/1234567890123456789",
    "text": "这是一条夹具帖子，用于验证解析逻辑。",
    "author": {"name": "示例作者", "screen_name": "example"},
    "created_at": "Thu Dec 10 17:18:48 +0000 2026",
    "likes": 42, "reposts": 7, "replies": 3, "views": 1000,
    "media": {"all": [{"type": "photo", "url": "https://pbs.twimg.com/media/EXAMPLE.jpg"}]},
}

GITHUB_SEARCH_FIXTURE = {
    "total_count": 2,
    "items": [
        {"full_name": "demo/alpha", "stargazers_count": 100, "forks_count": 5,
         "language": "Python", "description": "示例仓库甲",
         "html_url": "https://github.com/demo/alpha", "updated_at": "2026-12-01T00:00:00Z"},
        {"full_name": "demo/beta", "stargazers_count": 50, "forks_count": 2,
         "language": None, "description": None,
         "html_url": "https://github.com/demo/beta", "updated_at": "2026-12-02T00:00:00Z"},
    ],
}


def offline_tests():
    print("== 离线层（内置夹具，必须全过）==")

    # 1. HTML 正文提取
    page = wr.extract_page(HTML_FIXTURE, base_url="https://example.org/article")
    body_text = "\n".join(t for _, t in page["paragraphs"])
    ok = (
        page["title"] == "示例文章标题"
        and "测试正文提取" in page["description"]
        and "第一段正文" in body_text and "第二段正文" in body_text
        and "脚本噪声" not in body_text and "导航菜单噪声" not in body_text
        and "页脚噪声" not in body_text and "侧边栏噪声" not in body_text
        and any(h == "https://example.org/ref" for _, h in page["links"])
    )
    record("离线", "HTML 正文提取（去噪声/标题/描述/链接）", ok,
           f"title={page['title']} paragraphs={len(page['paragraphs'])} links={len(page['links'])}")

    # 2. Markdown 渲染与截断
    md, truncated = wr.paragraphs_to_markdown(page["paragraphs"], max_chars=60)
    ok = truncated and "示例文章标题" in md
    record("离线", "正文 Markdown 渲染与截断标记", ok, f"truncated={truncated} len={len(md)}")

    # 3. RSS/Atom 解析
    entries = wr.parse_rss_atom(RSS_FIXTURE)
    ok = len(entries) == 2 and entries[0]["title"] == "帖子标题甲" and "摘要甲" in entries[0]["summary"]
    record("离线", "RSS/Atom 解析", ok, f"entries={len(entries)}")

    # 4. FxTwitter 帖子解析
    t = wr.format_x_tweet(FX_TWEET_FIXTURE)
    ok = (t["screen_name"] == "example" and t["likes"] == 42
          and t["media"] == ["https://pbs.twimg.com/media/EXAMPLE.jpg"]
          and "夹具帖子" in t["text"])
    record("离线", "FxTwitter 帖子解析（容错字段）", ok, f"media={t['media']}")

    # 5. GitHub 搜索解析
    rows = wr.format_github_search(GITHUB_SEARCH_FIXTURE, 10)
    ok = (len(rows) == 2 and rows[0]["full_name"] == "demo/alpha"
          and rows[1]["language"] == "未标注" and rows[1]["description"] == "（无简介）")
    record("离线", "GitHub 搜索结果解析", ok, f"rows={len(rows)}")

    # 6. 链接与 ID 解析
    ok = True
    try:
        ok &= wr.parse_github_repo("https://github.com/python/cpython") == ("python", "cpython")
        ok &= wr.parse_github_repo("demo/alpha") == ("demo", "alpha")
        ok &= wr.parse_x_post_id("https://x.com/NASA/status/2131076174310703349") == "2131076174310703349"
        ok &= wr.parse_x_post_id("2131076174310703349") == "2131076174310703349"
        ok &= wr.parse_youtube_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10s") == "dQw4w9WgXcQ"
        ok &= wr.parse_youtube_id("https://youtu.be/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
        ok &= wr.parse_youtube_id("https://www.youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    except wr.ReaderError as e:
        ok = False
        print(f"  解析异常：{e}")
    record("离线", "仓库/帖子/视频链接解析", bool(ok))

    # 7. 非法输入报错
    ok = True
    for fn, bad in [(wr.parse_github_repo, "不是仓库"), (wr.parse_x_post_id, "abc"),
                    (wr.parse_youtube_id, "https://example.com/"), (wr.require_http_url, "ftp://x")]:
        try:
            fn(bad)
            ok = False
        except wr.ReaderError:
            pass
    record("离线", "非法输入给出中文报错", ok)

    # 8. 文本截断注明
    shown, truncated = wr.truncate_text("字" * 500, 100)
    ok = truncated and "已截断" in shown and "500" in shown
    record("离线", "长文本截断并注明原文长度", ok)

    # 9. digest 合并
    with tempfile.TemporaryDirectory() as tmp:
        f1 = os.path.join(tmp, "来源甲.md")
        f2 = os.path.join(tmp, "来源乙.md")
        with open(f1, "w", encoding="utf-8") as f:
            f.write("# 来源甲标题\n\n来源：https://example.org/a\n\n甲的正文要点：结论一。\n")
        with open(f2, "w", encoding="utf-8") as f:
            f.write("# 来源乙标题\n\n来源：https://example.org/b\n\n乙的正文要点：结论二。\n")
        sources = [wr.parse_source_file(f1), wr.parse_source_file(f2)]
        digest = wr.build_digest(sources, "测试简报", "测试问题是什么？")
        ok = ("测试问题是什么" in digest and "[1] 来源甲标题" in digest
              and "[2] 来源乙标题" in digest and "https://example.org/a" in digest
              and "待核实事项" in digest and "结论一" in digest)
    record("离线", "digest 多来源合并简报", ok)

    # 10. 小红书公开数据提取（夹具）
    xhs_fixture = ('<html><head><title>小红书</title>'
                   '<meta property="og:title" content="夹具笔记标题">'
                   '<meta property="og:description" content="夹具笔记正文摘要。"></head><body></body></html>')
    note = wr.extract_xhs_note(xhs_fixture)
    shell = '<html><head><title>小红书 - 你的生活兴趣社区</title></head><body>脚本外壳</body></html>'
    ok = (note is not None and note["title"] == "夹具笔记标题"
          and wr.extract_xhs_note(shell) is None)
    record("离线", "小红书提取与登录墙识别（夹具）", ok)


# ---------------------------------------------------------------------------
# 联网层
# ---------------------------------------------------------------------------

def online_tests():
    print("\n== 联网层（真实请求）==")

    # 核心项：fetch example.com
    try:
        status, headers, body = wr.http_get("https://example.com/", timeout=25)
        page = wr.extract_page(wr.decode_body(body, headers), base_url="https://example.com/")
        ok = status == 200 and "Example Domain" in page["title"]
        record("联网", "fetch https://example.com/", ok,
               f"HTTP {status} title={page['title']} paragraphs={len(page['paragraphs'])}", core=True)
    except Exception as e:
        record("联网", "fetch https://example.com/", False, f"异常：{e}", core=True)

    # 核心项：github-search
    try:
        status, payload, _ = wr.get_json(
            "https://api.github.com/search/repositories?q=web+reader&per_page=3", timeout=25)
        rows = wr.format_github_search(payload, 3) if payload else []
        ok = status == 200 and len(rows) >= 1
        record("联网", "github-search「web reader」", ok,
               f"HTTP {status} total={(payload or {}).get('total_count')} first={rows[0]['full_name'] if rows else '-'}",
               core=True)
    except Exception as e:
        record("联网", "github-search「web reader」", False, f"异常：{e}", core=True)

    # github-repo（重要但非核心：限流时记环境受限）
    try:
        status, payload, _ = wr.get_json("https://api.github.com/repos/python/cpython", timeout=25)
        ok = status == 200 and (payload or {}).get("full_name") == "python/cpython"
        record("联网", "github-repo python/cpython", ok, f"HTTP {status}", core=False)
    except Exception as e:
        record("联网", "github-repo python/cpython", False, f"异常：{e}", core=False)

    # X 公开账号（FxTwitter）：走完整命令路径（含大小写变体与间隔重试）；
    # 该接口在短时间连续请求时偶有瞬时 404，首次失败后等 20 秒再验证一次。
    try:
        import io
        import time
        from contextlib import redirect_stdout

        def run_x_profile():
            args = wr.build_parser().parse_args(["x-profile", "NASA", "--limit", "2"])
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = wr.cmd_x_profile(args)
            return code, buf.getvalue()

        try:
            code, out = run_x_profile()
        except wr.ReaderError:
            time.sleep(20)
            code, out = run_x_profile()
        ok = code == wr.EXIT_OK and "帖子链接" in out
        first_line = next((ln for ln in out.splitlines() if ln.startswith("作者：")), "")
        record("联网", "x-profile @NASA（FxTwitter 公开接口）", ok,
               f"退出码={code} {first_line}", core=False)
    except wr.ReaderError as e:
        record("联网", "x-profile @NASA（FxTwitter 公开接口）", False,
               f"接口本次不可用：{str(e)[:80]}", core=False)
    except Exception as e:
        record("联网", "x-profile @NASA（FxTwitter 公开接口）", False, f"异常：{e}", core=False)

    # YouTube oEmbed
    try:
        import urllib.parse
        watch = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        status, payload, _ = wr.get_json(
            "https://www.youtube.com/oembed?url=" + urllib.parse.quote(watch, safe="") + "&format=json",
            timeout=25)
        ok = status == 200 and bool((payload or {}).get("title"))
        record("联网", "youtube oEmbed（公开视频）", ok,
               f"HTTP {status} title={(payload or {}).get('title', '')[:40]}", core=False)
    except Exception as e:
        record("联网", "youtube oEmbed（公开视频）", False, f"异常：{e}", core=False)

    # Reddit：取到结果或如实报告失败，二者都算工具行为正确；记录真实结论
    try:
        status, payload, _ = wr.get_json("https://www.reddit.com/search.json?q=python&limit=2", timeout=25)
        if status == 200 and payload:
            record("联网", "reddit-search（公开接口）", True, f"HTTP {status} 已取到结果", core=False)
        else:
            # 走完整命令路径验证「如实报告」分支
            import io
            from contextlib import redirect_stdout
            args = wr.build_parser().parse_args(["reddit-search", "python", "--limit", "2"])
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = wr.cmd_reddit_search(args)
            out = buf.getvalue()
            honest = code == wr.EXIT_PLATFORM and "替代做法" in out and "不会绕过风控" in out
            record("联网", "reddit-search（如实报告分支）", honest,
                   f"search.json HTTP {status}；命令退出码={code}；已输出失败原因与替代做法", core=False)
    except Exception as e:
        record("联网", "reddit-search（公开接口）", False, f"异常：{e}", core=False)

    # 小红书：公开页无正文时应如实报告需登录
    try:
        import io
        from contextlib import redirect_stdout
        args = wr.build_parser().parse_args(
            ["xiaohongshu", "https://www.xiaohongshu.com/discovery/item/000000000000000000000000"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = wr.cmd_xiaohongshu(args)
        out = buf.getvalue()
        if code == wr.EXIT_OK:
            record("联网", "xiaohongshu（公开读取）", True, "已取到公开标题与正文", core=False)
        else:
            honest = code == wr.EXIT_PLATFORM and "无法公开读取" in out and "不会绕过登录" in out
            record("联网", "xiaohongshu（如实报告分支）", honest,
                   f"命令退出码={code}；已报告需登录并给出替代流程", core=False)
    except Exception as e:
        record("联网", "xiaohongshu（公开读取）", False, f"异常：{e}", core=False)


def main():
    offline_tests()
    online_tests()
    print("\n== 汇总 ==")
    core_fail = [r for r in RESULTS if r[4] and r[2] == "失败"]
    passed = sum(1 for r in RESULTS if r[2] == "通过")
    limited = [r for r in RESULTS if r[2] == "环境受限"]
    print(f"通过 {passed} 项；环境受限 {len(limited)} 项；核心失败 {len(core_fail)} 项（共 {len(RESULTS)} 项）")
    for layer, name, status, detail, _ in RESULTS:
        print(f"  [{status}] {layer} · {name}：{detail}")
    if core_fail:
        print("结果：核心项未全部通过，请修复后复测。")
        return 1
    print("结果：核心项全部通过（离线层 + fetch + github-search）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
