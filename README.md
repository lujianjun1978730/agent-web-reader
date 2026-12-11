# 智能体联网阅读工作台（agent-web-reader）

一个原创的中文 AI 技能：给 AI 智能体一条命令就能搜索和阅读公开网络内容——网页、GitHub、X、YouTube、Reddit、小红书——无需付费 API，结论带来源标注，可复核。

An original AI skill (Chinese edition) that lets an AI agent search and read public web content with a single command — web pages, GitHub, X, YouTube, Reddit, and Xiaohongshu — with no paid API keys. Every finding cites its source, so results can be verified.

![封面图](images/封面图.png)

## 功能 / Features

| 命令 / Command | 说明 / Description |
| --- | --- |
| `fetch` | 抓取公开网页，提取标题、描述、正文与链接 / Fetch a public page and extract title, description, body text, and links |
| `github-search` | 用 GitHub 公开接口搜索仓库（星标/语言/简介）/ Search GitHub repositories via the public API |
| `github-repo` | 查看仓库信息与 README 原文 / Show repository details and README |
| `x-profile` / `x-post` | 读取 X 公开帖子全文、互动数据与媒体链接 / Read public X posts, engagement counts, and media links |
| `youtube` | 读取公开视频的标题、作者、简介、播放量 / Read public video title, author, description, and view count |
| `reddit-search` | 尝试 Reddit 公开搜索，被风控拦截时如实报告 / Try Reddit public search; report honestly when blocked |
| `xiaohongshu` | 尝试读取小红书公开笔记，需登录时如实报告 / Try public Xiaohongshu notes; report honestly when login is required |
| `digest` | 多个来源合并成带来源标注的调研简报 / Merge sources into a cited research brief |
| `demo` | 一键演示，验证环境与网络 / One-command demo that verifies setup and network |

## 平台能力与边界 / Platform Capabilities & Limits

![平台能力](images/示意图-平台能力.png)

| 平台 / Platform | 能读什么 / What it reads | 边界 / Limits |
| --- | --- | --- |
| 网页 / Web | 公开页面正文与链接 / Public page text and links | 脚本渲染页面可能提取不到正文 / JS-rendered pages may yield little text |
| GitHub | 仓库搜索、信息、README / Search, repo info, README | 只读公开仓库；未登录有频率限制 / Public repos only; unauthenticated rate limits apply |
| X | 公开帖子全文与媒体链接 / Public posts and media links | 账号列表为带媒体帖子；私密账号不读 / Profile listing covers media posts; private accounts excluded |
| YouTube | 标题、作者、简介、播放量 / Title, author, description, views | 不承诺字幕全文 / No full transcript guarantee |
| Reddit | 尝试公开搜索与 RSS / Public search and RSS attempts | 实测常被风控拦截，如实报告 / Often blocked by anti-bot controls; reported honestly |
| 小红书 / Xiaohongshu | 尝试公开笔记标题与正文 / Public note title and text attempts | 多数需登录，给出粘贴整理替代流程 / Mostly login-gated; paste-and-digest fallback provided |

## 使用流程 / Workflow

![使用流程](images/示意图-使用流程.png)

明确问题 → 选平台搜索 → 阅读原文 → 交叉核对 → 带来源的简报。
Define the question → search the right platforms → read the originals → cross-check → produce a cited brief.

## 安装说明 / Installation

**智能体一键安装 / Agent install**：把本仓库地址发给 Muse（或其他智能体），它会按仓库根目录 `AGENT-INSTALL.md` 与 `skill.json` 自动完成安装。Send this repository URL to Muse (or another agent) and it installs automatically following `AGENT-INSTALL.md` and `skill.json`.

### 方式一：作为 Muse 技能安装（推荐）/ Option 1: Install as a Muse skill (recommended)

1. 下载本仓库（Code → Download ZIP），解压得到 `agent-web-reader` 文件夹。
2. 把整个文件夹放到 Muse 的自定义技能目录：`~/workspace/custom-skills/agent-web-reader/`。
3. 确认文件夹里有 `SKILL.md`（技能主文件）。Muse 会自动发现这个技能。
4. 在对话里用中文说清想查什么，例如「帮我调研开源 Markdown 编辑器，整理成简报」「读一下这个链接」，Muse 会按技能流程搜索、阅读原文并交付带来源的结论。

1. Download this repository (Code → Download ZIP) and unzip it to get the `agent-web-reader` folder.
2. Place the whole folder in Muse's custom-skills directory: `~/workspace/custom-skills/agent-web-reader/`.
3. Make sure `SKILL.md` (the skill entry file) is present. Muse discovers the skill automatically.
4. Ask in plain words, e.g. "research open-source Markdown editors and brief me with sources"; Muse follows the skill workflow and delivers cited findings.

### 方式二：直接运行工具脚本 / Option 2: Run the tool script directly

只需要 Python 3.9+，无第三方包 / Requires only Python 3.9+; no third-party packages:

```bash
python3 scripts/web_reader.py demo
python3 scripts/web_reader.py fetch https://example.com/
python3 scripts/web_reader.py github-search "markdown editor" --limit 10
python3 scripts/web_reader.py github-repo tiansh/reader
python3 scripts/web_reader.py x-profile NASA --limit 5
python3 scripts/web_reader.py youtube "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
python3 scripts/test_web_reader.py   # 自测：核心项全部通过即环境正常 / self-test; core items passing means the setup works
```

详细中文说明见 `使用说明.txt`；实测记录见 `测试记录.md`。
See `使用说明.txt` for the full Chinese guide and `测试记录.md` for the test record.

## 合规边界 / Compliance

- 只读公开内容，不登录、不绕过付费墙/验证码/风控 / Public content only; no logins, no paywall or anti-bot bypass
- 每条结论标注来源与查询时间；抓不到就如实说 / Every finding cites its source and query time; misses are reported honestly
- 用自己的话概括，短引用注明出处，不整段搬运受版权保护文本 / Summarize in your own words; quote briefly with attribution
- 控制请求频率，尊重各平台条款 / Keep request rates modest and respect platform terms

## 结构 / Layout

```
SKILL.md                    技能主文件 / skill entry file
使用说明.txt                中文使用说明 / Chinese user guide
测试记录.md                 实测记录 / test record
scripts/web_reader.py       核心工具 / core tool
scripts/test_web_reader.py  自测脚本 / self-test script
references/                 平台接入说明、引用与合规规范 / platform guide & citation rules
templates/调研简报模板.md    简报模板 / research brief template
examples/                   真实运行生成的示例来源与简报 / sample sources & brief from real runs
images/                     封面图与示意图 / cover & diagrams
```

本仓库为 AI 原创技能，代码与文案均为原创编写。
This repository is an original AI-authored skill; all code and copy are original work.
