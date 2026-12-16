"""把 ORCID / OpenAlex / Scholar 的中间数据合并为 Hugo 直接可用的 data/*.json。

优先级与合并规则
----------------
成果清单  : ORCID（权威、自动） → Scholar 导入补充（无 DOI 的按标题匹配）
单篇被引  : OpenAlex 自动值 → Scholar CSV 值（若提供，覆盖并标注来源）
引用总览  : OpenAlex 自动计算（去重后）；Scholar 手动值单独并列展示
人工覆盖  : data/overrides.json 拥有最高优先级，可隐藏/置顶/补中文标题/PDF
             /追加自定义条目/修正作者，且不会被自动同步覆盖

输出：
  data/publications.json   首页与论文页的条目
  data/auto_news.json      由第一/通讯作者论文按年月自动派生的高含金量动态
  data/metrics.json        引用指标（OpenAlex 自动 + Scholar 手动并列）
  data/profile.json        个人资料
  data/timeline.json       学术时间线（任职/教育/基金/服务）
  static/downloads/publications.bib   可下载 BibTeX
  static/admin/candidates.json        后台「从成果库挑选」候选库
  static/admin/review_journals.json   后台「首页审稿期刊」可编辑清单
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .lib.common import (
    DATA, DOWNLOADS, STATIC, ensure_dirs, norm_doi, norm_title, now_iso,
    read_json, stable_id, write_json,
)

OVERRIDES_TEMPLATE = {
    "hidden": [],
    "featured": [],
    "selected": [],
    "selected_items": [],
    "corresponding": [],
    "role_overrides": {},
    "home_review_journals": [],
    "auto_news_enabled": True,
    "auto_news_limit": 8,
    "home_selected_limit": 6,
    "items": {},
    "extra_items": [],
    "notes": "按 DOI（小写）或标题作为 key。role_overrides 是后台「全部成果与角色」维护的本人角色覆盖（first / corresponding / both / coauthor），对首页、论文页、CV、PDF 全站生效；selected_items 为后台维护的代表作完整清单（顺序即展示顺序），未设置时回退到 selected（DOI 列表）+ 自动影响力补足；home_selected_limit 控制首页默认展示篇数，其余折叠；home_review_journals 按 ISSN 指定首页精选审稿期刊；auto_news_enabled / auto_news_limit 控制由一作/通讯论文自动生成的动态。items 可用字段: title_zh, authors, featured, hidden, role, pdf_url, note, tags, year, journal。后台 /admin/ 可直接维护代表作、角色、审稿期刊与 site.json 的 news，无需修改代码。",
}

# 首页默认精选的高声誉审稿期刊（按 ISSN）；后台「首页审稿期刊」可随时改。
# 完整 63 刊统计仍保留在「教学与服务」子页。
DEFAULT_HOME_REVIEW_ISSNS = [
    "2210-6707",  # Sustainable Cities and Society
    "0195-9255",  # Environmental Impact Assessment Review
    "0360-1323",  # Building and Environment
    "0959-6526",  # Journal of Cleaner Production
    "2212-0955",  # Urban Climate
    "1569-8432",  # International Journal of Applied Earth Observation and Geoinformation
]
SELECTED_BADGE_STOPWORDS = {"of", "and", "the", "for", "in", "a", "an", "&"}

# 代表性成果的影响力权重：期刊层级为主，辅以单篇被引与年份近度。
# 仅当 overrides.selected 未列满 6 篇时用于自动补足；人工指定顺序始终优先。
JOURNAL_TIER = {
    "remote sensing of environment": 6.0,
    "landscape and urban planning": 6.0,
    "environmental science & technology": 5.5,
    "nature sustainability": 6.0,
    "sustainable cities and society": 4.8,
    "environmental impact assessment review": 4.8,
    "land use policy": 4.5,
    "energy and buildings": 4.3,
    "urban forestry & urban greening": 4.3,
    "environmental pollution": 4.2,
    "cities": 4.2,
    "building and environment": 4.0,
    "journal of cleaner production": 3.8,
    "urban climate": 3.4,
    "science of the total environment": 3.8,
    "ecological indicators": 3.4,
    "remote sensing": 3.0,
    "land": 2.8,
    "sustainability": 2.6,
}
SELF_NORMS = {"chunguanghu", "huchunguang"}
SELECTED_LIMIT = 6
LEAD_ROLES = ("first", "corresponding", "both")


def _norm_name(name: str) -> str:
    return re.sub(r"[^a-z]", "", str(name or "").lower())


def _self_index(authors: list) -> int | None:
    """与模板加粗逻辑一致：归一化后精确匹配本人姓名的两种顺序。"""
    for i, a in enumerate(authors or []):
        if _norm_name(a) in SELF_NORMS:
            return i
    return None


def _journal_tier(journal: str) -> float:
    j = str(journal or "").lower()
    return max((w for k, w in JOURNAL_TIER.items() if k in j), default=0.0)


def _impact(item: dict) -> float:
    """代表作自动排序分数：期刊层级 + 被引（对数）+ 年份近度 + 主导角色加成。"""
    cites = item.get("citations") or 0
    year = item.get("year") or 0
    role = item.get("role") or "coauthor"
    return (
        _journal_tier(item.get("journal")) * 3.0
        + math.log1p(max(cites, 0)) * 2.0
        + max(0, year - 2018) * 0.35
        + {"both": 3.0, "first": 2.0, "corresponding": 2.0}.get(role, 0.0)
    )
SITE_TEMPLATE = {
    "name": "Chunguang Hu",
    "tagline": "城市热环境与可持续城市研究",
    "headline": "城市热环境 · 城市形态 · 蓝绿基础设施 · 生态韧性",
    "affiliation": "Peking University",
    "affiliation_zh": "北京大学",
    "location": "Beijing, China",
    "email": "chunguangh@foxmail.com",
    "email_alt": "huchunguang@stu.pku.edu.cn",
    "avatar": "/images/avatar.svg",
    "cv_file": "/downloads/cv.pdf",
    "cv_note": "把正式 CV 另存为 static/downloads/cv-official.pdf，并把此处 cv_file 指向它；cv.pdf 由脚本自动生成",
    "links": [
        {"label": "ORCID", "url": "https://orcid.org/0009-0003-6832-3957", "icon": "orcid"},
        {"label": "Google Scholar", "url": "https://scholar.google.com/citations?user=XJVXW4YAAAAJ&hl=zh-CN", "icon": "scholar"},
        {"label": "ResearchGate", "url": "https://www.researchgate.net/profile/Chunguang-Hu-2", "icon": "rg"},
        {"label": "OpenAlex", "url": "https://openalex.org/authors/A5103083652", "icon": "openalex"},
    ],
    "research": [
        {
            "title": "城市热环境与热舒适",
            "title_en": "Urban Thermal Environment & Thermal Comfort",
            "description": "基于遥感与多源城市数据，刻画城市热岛、热暴露风险网络与居民热舒适的时空分异，识别热/冷核心的演化模式与驱动机制。",
            "keywords": ["城市热岛", "热暴露风险", "地表温度", "局地气候区"],
        },
        {
            "title": "2D/3D 城市形态与气候响应",
            "title_en": "2D/3D Urban Morphology & Climate Response",
            "description": "量化建筑高度、建筑足迹、城市形态异质性对地表温度与热环境的影响，揭示跨城乡梯度与城市功能区的空间非平稳性。",
            "keywords": ["城市形态", "建筑足迹", "空间异质性", "机器学习"],
        },
        {
            "title": "蓝绿基础设施与城市降温",
            "title_en": "Blue–Green Infrastructure & Urban Cooling",
            "description": "评估城市绿地、水体与蓝绿空间的降温效应及其非线性阈值，构建参数化量化框架，服务于气候适应型规划。",
            "keywords": ["蓝绿基础设施", "降温效应", "非线性阈值", "自然解决方案"],
        },
        {
            "title": "土地利用变化与生态韧性",
            "title_en": "Land Use Change & Ecological Resilience",
            "description": "研究土地利用/覆被变化、国土空间碳中和路径、生态韧性与城乡梯度上的生态公平问题。",
            "keywords": ["土地利用", "生态韧性", "碳中和", "环境公平"],
        },
        {
            "title": "遥感与地理空间人工智能",
            "title_en": "Remote Sensing & GeoAI",
            "description": "融合多时相遥感、高时空分辨率 NDVI 与可解释机器学习/深度学习方法，开展城市环境监测与预测建模。",
            "keywords": ["遥感", "可解释 AI", "时空融合", "目标检测"],
        },
        {
            "title": "城市大气污染与暴露",
            "title_en": "Urban Air Pollution & Exposure",
            "description": "分析 PM2.5 与气溶胶污染的空间分异、地理屏障效应以及城市绿地的调节作用。",
            "keywords": ["PM2.5", "大气污染", "暴露评估", "绿地调节"],
        },
    ],
    "projects": [
        {
            "title": "基于网络模型的流域聚落热暴露风险识别与精准缓解",
            "title_en": "Identification and Targeted Mitigation of Heat Exposure Risk in Watershed Settlements Based on Network Models",
            "role": "主持 / 承担",
            "funding": "中国矿业大学（Contract）",
            "period": "2025.11 – 2026.12",
            "status": "在研",
            "description": "以网络模型识别流域聚落的热暴露风险格局并提出靶向缓解策略。数据来源：ORCID 公开记录。",
            "tags": ["热暴露风险", "网络分析", "气候适应"],
        },
    ],
    # 留空则「课程教学」板块自动隐藏；补录真实课程后会自动显示，无需改模板
    "teaching": [],
    "service": "auto",
    "news": [
        {"date": "2026", "text": "担任 Discover Cities、Asian Journal of Water, Environment and Pollution 等期刊客座编辑。"},
    ],
}


def _ensure_manual_files():
    if not (DATA / "site.json").exists():
        write_json(DATA / "site.json", SITE_TEMPLATE)
    if not (DATA / "overrides.json").exists():
        write_json(DATA / "overrides.json", OVERRIDES_TEMPLATE)


def _bibtex_key(item: dict) -> str:
    first = (item.get("authors") or ["Anonymous"])[0].split()[-1] if item.get("authors") else "Anonymous"
    return f"{norm_title(first).replace(' ', '')}{item.get('year') or 'nd'}{stable_id(item.get('title', ''))[:5]}"


def write_bibtex(items: list[dict]) -> None:
    lines = []
    for it in items:
        if it.get("kind") != "article":
            continue
        key = _bibtex_key(it)
        lines.append(f"@article{{{key},")
        lines.append(f"  title   = {{{{{it.get('title', '')}}}}},")
        if it.get("authors"):
            lines.append("  author  = {" + " and ".join(it["authors"]) + "},")
        if it.get("journal"):
            lines.append(f"  journal = {{{{{it['journal']}}}}},")
        if it.get("year"):
            lines.append(f"  year    = {{{{{it['year']}}}}},")
        if it.get("doi"):
            lines.append(f"  doi     = {{{{{it['doi']}}}}},")
        if it.get("url"):
            lines.append(f"  url     = {{{{{it['url']}}}}},")
        lines.append("}")
        lines.append("")
    (DOWNLOADS / "publications.bib").write_text("\n".join(lines), encoding="utf-8")
    print(f"  -> {(DOWNLOADS / 'publications.bib').relative_to(DATA.parent)}")


def write_candidates(items: list[dict]) -> None:
    """后台「从成果库挑选」用的候选清单（随 ORCID 同步自动更新）。"""
    out = []
    for it in items:
        out.append({
            "id": it.get("id"),
            "doi": it.get("doi") or "",
            "title": it.get("title") or "",
            "authors": it.get("authors") or [],
            "journal": it.get("journal") or "",
            "year": it.get("year"),
            "role": it.get("role") or "coauthor",
            "auto_role": it.get("auto_role") or it.get("role") or "coauthor",
            "author_position": it.get("author_position") or 0,
            "citations": it.get("citations"),
            "url": it.get("doi_url") or it.get("url") or "",
        })
    write_json(STATIC / "admin" / "candidates.json",
               {"generated_at": now_iso(), "total": len(out), "items": out})


def write_review_candidates(items: list[dict], featured: list[str]) -> None:
    """后台「首页审稿期刊」用的完整期刊清单（随 ORCID 同步自动更新）。"""
    out = [{
        "issn": i.get("issn") or "",
        "name": i.get("name") or "",
        "publisher": i.get("publisher") or "",
        "reviews": i.get("reviews") or 0,
        "initials": i.get("initials") or "",
        "first_year": i.get("first_year"),
        "last_year": i.get("last_year"),
    } for i in items]
    write_json(STATIC / "admin" / "review_journals.json",
               {"generated_at": now_iso(), "total": len(out),
                "featured_issns": featured, "items": out})


def _badge_words(name: str) -> list[str]:
    return [w for w in re.split(r"[^A-Za-z0-9]+", str(name or ""))
            if w and w.lower() not in SELECTED_BADGE_STOPWORDS]


def _unique_initials(items: list[dict]) -> None:
    """重算期刊徽标缩写，确保同一批期刊内不重名（例如 EI 曾同时代表三份期刊）。

    优先用实词首字母（最多 3 个）；冲突时依次尝试「首词前 2 字母 + 其余首字母」、
    「首字母 + 第二词前 2 字母」，最后加序号兜底。结果只依赖期刊顺序，可重复生成。
    """
    used: set[str] = set()
    for it in items:
        words = _badge_words(it.get("name"))
        if not words:
            it["initials"] = "—"
            continue
        cands = ["".join(w[0].upper() for w in words[:3])]
        if len(words) > 3:
            cands.append("".join(w[0].upper() for w in words[:4]))
        cands.append(words[0][:2].upper() + "".join(w[0].upper() for w in words[1:3]))
        if len(words) > 1:
            cands.append(words[0][0].upper() + words[1][:2].lower())
        chosen = ""
        for c in cands:
            c = c[:4]
            if c and c not in used:
                chosen = c
                break
        if not chosen:
            n = 2
            while f"{cands[0][:3]}{n}" in used:
                n += 1
            chosen = f"{cands[0][:3]}{n}"
        used.add(chosen)
        it["initials"] = chosen


def _news_date(item: dict) -> str:
    """ORCID 的 date 形如 2026-11 / 2026-07-14 / 2026；统一成 2026.11 / 2026。"""
    raw = str(item.get("date") or "")
    m = re.match(r"^(\d{4})-(\d{2})", raw)
    if m:
        return f"{m.group(1)}.{m.group(2)}"
    return str(item.get("year") or "")


def write_auto_news(items: list[dict]) -> None:
    """一作/通讯论文发表时自动派生的高含金量动态（按年月倒序）。

    人工动态在 data/site.json 的 news 中维护；本文件由 ORCID/OpenAlex 同步自动生成，
    不与后台草稿冲突。首页把两者合并后按日期倒序展示。
    """
    out = []
    for it in items:
        role = it.get("role") or "coauthor"
        if role not in LEAD_ROLES:
            continue
        journal = it.get("journal") or ""
        title = it.get("title") or ""
        date = _news_date(it)
        if not date:
            continue
        label = {"first": "第一作者", "corresponding": "通讯作者",
                 "both": "第一作者兼通讯作者"}.get(role, "第一作者")
        label_en = {"first": "first author", "corresponding": "corresponding author",
                    "both": "first and corresponding author"}.get(role, "first author")
        out.append({
            "date": date,
            "text": f"以{label}在《{journal}》发表论文：{title}",
            "text_en": f"Published as {label_en} in {journal}: {title}",
            "role": role,
            "journal": journal,
            "title": title,
            "doi": it.get("doi") or "",
            "citations": it.get("citations"),
            "kind": "auto",
        })
    out.sort(key=lambda x: (x["date"], x.get("citations") or 0, x["title"]), reverse=True)
    write_json(DATA / "auto_news.json", {"generated_at": now_iso(), "total": len(out), "items": out})


def main() -> int:
    ensure_dirs()
    _ensure_manual_files()

    orcid_works = read_json(DATA / "_orcid_works.json", {"items": [], "orcid": ""})
    orcid_profile = read_json(DATA / "_orcid_profile.json", {})
    openalex = read_json(DATA / "_openalex.json", {})
    scholar = read_json(DATA / "_scholar.json", {"items": [], "metrics": {}})
    site = read_json(DATA / "site.json", SITE_TEMPLATE)
    ov = read_json(DATA / "overrides.json", OVERRIDES_TEMPLATE)

    hidden = set(norm_doi(x) or norm_title(x) for x in (ov.get("hidden") or []))
    featured = set(norm_doi(x) or norm_title(x) for x in (ov.get("featured") or []))
    # 代表作展示顺序（人工指定优先）与通讯作者认定（ORCID/OpenAlex 不提供该字段）
    selected_order = [norm_doi(x) or norm_title(x) for x in (ov.get("selected") or [])]
    corr_keys = set(norm_doi(x) or norm_title(x) for x in (ov.get("corresponding") or []))
    corr_keys.update(norm_doi(x) or norm_title(x) for x in (openalex.get("corresponding_dois") or []))
    # 后台「全部成果与角色」维护的显式角色（优先级最高，统一作用于全站）
    role_overrides: dict[str, str] = {}
    for k, v in (ov.get("role_overrides") or {}).items():
        if v in ("first", "corresponding", "both", "coauthor"):
            kk = norm_doi(k) or norm_title(k)
            if kk:
                role_overrides[kk] = v
    per_doi = openalex.get("per_doi_citations") or {}

    def _role_override(it: dict) -> str | None:
        for k in (norm_doi(it.get("doi")), norm_title(it.get("title"))):
            if k and k in role_overrides:
                return role_overrides[k]
        return None

    # Scholar 导入：按 DOI，其次按标题归一匹配
    sch_by_doi = {i["doi"]: i for i in scholar.get("items", []) if i.get("doi")}
    sch_by_title = {norm_title(i["title"]): i for i in scholar.get("items", []) if i.get("title")}

    items: list[dict] = []
    for raw in orcid_works.get("items", []):
        doi = norm_doi(raw.get("doi"))
        title = raw.get("title") or ""
        key = doi or norm_title(title)
        sch = sch_by_doi.get(doi) or sch_by_title.get(norm_title(title))

        cites = per_doi.get(doi)
        cite_src = "OpenAlex" if cites is not None else None
        if sch and sch.get("citations") is not None:
            cites = sch["citations"]
            cite_src = "Google Scholar (导出)"

        item = {
            "id": stable_id(doi or title, str(raw.get("put_code") or "")),
            "doi": doi,
            "title": title,
            "title_zh": "",
            "authors": raw.get("authors") or [],
            "year": raw.get("year"),
            "date": raw.get("date") or "",
            "journal": raw.get("journal") or "",
            "type": raw.get("type"),
            "type_label": raw.get("type_label") or "其他",
            "kind": raw.get("kind") or "article",
            "url": raw.get("url") or "",
            "doi_url": raw.get("doi_url") or "",
            "pdf_url": "",
            "citations": cites,
            "citations_source": cite_src,
            "featured": key in featured,
            "hidden": key in hidden or (ov.get("items", {}).get(doi or title, {}).get("hidden", False)),
            "note": "",
            "tags": [],
            "source": "ORCID",
        }
        # 人工覆盖（含按标题或 DOI 索引）
        patch = ov.get("items", {}).get(doi) or ov.get("items", {}).get(title) or {}
        for k in ("title_zh", "authors", "pdf_url", "note", "tags", "year", "journal", "kind", "featured", "hidden", "role", "image"):
            if k in patch:
                item[k] = patch[k]
        if item["featured"] or key in featured:
            item["featured"] = True
        items.append(item)

    for extra in ov.get("extra_items") or []:
        e = dict(extra)
        e.setdefault("id", stable_id(norm_doi(e.get("doi", "")) or e.get("title", "")))
        e.setdefault("kind", "article")
        e.setdefault("type_label", "其他")
        e.setdefault("authors", [])
        e.setdefault("source", "手动添加")
        e.setdefault("hidden", False)
        e.setdefault("featured", False)
        items.append(e)

    items.sort(key=lambda x: (-(x.get("year") or 0), x.get("title", "").lower()))
    # 只展示正式成果：ORCID 中混入的征稿/专刊通告（kind=non-article）默认不展示。
    # 如需展示某条，可在 overrides.items 里把它的 kind 覆盖为 "article"。
    visible = [i for i in items if not i.get("hidden") and i.get("kind") == "article"]

    # 作者角色：统一按优先级判定，供首页、论文页、CV 与 PDF 复用。
    # 1) overrides.role_overrides（后台「全部成果与角色」显式指定）
    # 2) overrides.items[key].role（旧的人工条目录入）、extra_items 自带 role
    # 3) 自动：作者位次第一 + overrides.corresponding / OpenAlex 通讯标记 → first / corresponding / both
    # 4) 其余为 coauthor
    for it in visible:
        authors = it.get("authors") or []
        idx = _self_index(authors)
        it["author_position"] = (idx + 1) if idx is not None else 0
        key = norm_doi(it.get("doi")) or norm_title(it.get("title"))
        manual = _role_override(it)
        if manual is None and it.get("role") in ("first", "corresponding", "both", "coauthor"):
            manual = it["role"]
        is_first = idx == 0
        is_corr = key in corr_keys
        auto = ("both" if is_first and is_corr
                else "first" if is_first
                else "corresponding" if is_corr
                else "coauthor")
        it["auto_role"] = auto
        it["role"] = manual if manual is not None else auto

    # 代表性成果：先按 overrides.selected 的人工顺序取，再用影响力评分从
    # 第一/通讯作者论文中补足。年份倒序只用于「最新发表」标签，不再决定首页置顶内容。
    by_key = {}
    for it in visible:
        by_key.setdefault(norm_doi(it.get("doi")) or norm_title(it.get("title")), it)
    selected: list[dict] = []
    manual = ov.get("selected_items") or []
    if manual:
        # 后台维护的完整清单优先：代表作的顺序与字段完全由人工决定，不受年份倒序影响。
        # 已在 ORCID 成果库中的条目继承自动同步字段；纯自定义条目补进全量清单。
        for idx, m in enumerate(manual):
            key = norm_doi(m.get("doi")) or norm_title(m.get("title"))
            lib = by_key.get(key)
            base = dict(lib) if lib else {}
            for k, v in m.items():
                if v is None or v == "":
                    continue
                # 成果库已有条目：角色以统一判定结果为准，避免两处设置不一致
                if lib and k == "role":
                    continue
                base[k] = v
            if lib:
                base["role"] = lib.get("role") or "coauthor"
            base.setdefault("id", stable_id(key))
            base.setdefault("kind", "article")
            base.setdefault("type_label", "期刊论文")
            base.setdefault("authors", [])
            if not lib:
                base.setdefault("role", "first")
            base["selected"] = True
            base["selected_order"] = idx
            if not lib:
                visible.append(base)
                by_key[key] = base
            selected.append(base)
    else:
        seen: set[str] = set()
        for k in selected_order:
            it = by_key.get(k)
            if it and it["id"] not in seen:
                selected.append(it)
                seen.add(it["id"])
        if len(selected) < SELECTED_LIMIT:
            pool = [i for i in visible if i.get("role") in LEAD_ROLES and i["id"] not in seen]
            pool.sort(key=lambda x: (-_impact(x), -(x.get("year") or 0), x.get("title") or ""))
            selected.extend(pool[:SELECTED_LIMIT - len(selected)])
        for it in selected:
            it["selected"] = True

    # 「★ 代表作」角标的正确位置：全量列表（首页「最新发表」、论文页「全部成果」）
    # 用 selected 字段判断某篇是否入选代表作；首页「代表作」标签页则由模板抑制该角标，
    # 避免板块内全员重复贴标。
    sel_ids = {i["id"] for i in selected}
    for it in visible:
        it["selected"] = it["id"] in sel_ids

    # 预分组：避免在 Hugo 模板里对混合类型做排序，渲染更可靠
    by_year: dict[str, list[dict]] = {}
    for it in visible:
        y = str(it.get("year") or "未标注")
        by_year.setdefault(y, []).append(it)
    year_keys = sorted((k for k in by_year if k != "未标注"), key=int, reverse=True)
    if "未标注" in by_year:
        year_keys.append("未标注")
    groups = [{"year": k, "label": k if k != "未标注" else "年份未标注", "items": by_year[k]} for k in year_keys]
    types = sorted({i.get("type_label") for i in visible if i.get("type_label")})

    pub_payload = {
        "generated_at": now_iso(),
        "orcid": orcid_works.get("orcid") or site.get("links", [{}])[0].get("url", ""),
        "total": len(visible),
        "articles": sum(1 for i in visible if i.get("kind") == "article"),
        "sources": ["ORCID 公共 API", "OpenAlex API", "Google Scholar 人工导出 / 人工填写"],
        "years": year_keys,
        "types": types,
        "groups": groups,
        "items": visible,
        "selected": selected,
        "selected_ids": [i["id"] for i in selected],
        "selected_count": len(selected),
        "role_counts": {
            r: sum(1 for i in visible if i.get("role") == r)
            for r in ("first", "corresponding", "both", "coauthor")
        },
    }
    write_json(DATA / "publications.json", pub_payload)

    metrics = {
        "generated_at": now_iso(),
        "openalex": {
            "available": bool(openalex),
            "works_count": openalex.get("works_count"),
            "total_citations": openalex.get("total_citations"),
            "h_index": openalex.get("h_index"),
            "i10_index": openalex.get("i10_index"),
            "max_citations": openalex.get("max_citations"),
            "citations_by_year": openalex.get("citations_by_year", []),
            "author_count": len(openalex.get("authors", [])),
            "deduplication": openalex.get("deduplication", ""),
            "source": "OpenAlex API（按 ORCID 自动同步，重复档案已按 DOI 去重）",
        },
        "scholar": {
            "available": any(v is not None for v in (scholar.get("metrics") or {}).values()),
            **(scholar.get("metrics") or {}),
            "profile_url": scholar.get("profile_url"),
            "source": "Google Scholar 个人主页人工抄录（无公开 API，禁止自动抓取）",
        },
        "orcid": {
            "works_count": orcid_works.get("count"),
            "source": "ORCID 公共 API",
        },
    }
    write_json(DATA / "metrics.json", metrics)

    profile = dict(orcid_profile)
    site_fields = ("name", "name_zh", "tagline", "tagline_en", "headline", "headline_en",
                   "affiliation", "affiliation_zh",
                   "location", "email", "email_alt", "avatar", "cv_file", "cv_note", "links")
    profile.update({k: site[k] for k in site_fields if k in site})
    profile["full_name"] = site.get("name") or profile.get("full_name") or "Chunguang Hu"
    profile.setdefault("emails", [])
    if site.get("email") and site["email"] not in profile["emails"]:
        profile["emails"].insert(0, site["email"])
    profile["teaching"] = site.get("teaching") or []
    write_json(DATA / "profile.json", profile)

    # 审稿期刊：ORCID peer-review 记录 → 按 ISSN 聚合 → Crossref/OpenAlex 解析期刊名
    reviews_raw = read_json(DATA / "_orcid_peer_reviews.json", {}) or {}
    review_items = reviews_raw.get("items") or []
    max_reviews = max((i.get("reviews") or 0 for i in review_items), default=0)
    for it in review_items:
        it["share"] = round((it.get("reviews") or 0) * 100 / max_reviews) if max_reviews else 0
    # 徽标缩写去重：Ecological Indicators / Ecological Informatics 曾同为 EI
    _unique_initials(review_items)
    # 首页精选：后台可编辑（overrides.home_review_journals，按 ISSN 指定顺序）；
    # 完整 63 刊列表仍由「教学与服务」子页展示。
    home_issns = [str(x).strip() for x in (ov.get("home_review_journals") or []) if str(x).strip()]
    if not home_issns:
        home_issns = list(DEFAULT_HOME_REVIEW_ISSNS)
    by_issn = {i.get("issn"): i for i in review_items if i.get("issn")}
    featured_items = [by_issn[k] for k in home_issns if k in by_issn]
    review_payload = {
        "generated_at": now_iso(),
        "available": bool(reviews_raw.get("available")) and bool(review_items),
        "total_reviews": reviews_raw.get("total_reviews", 0),
        "journal_count": reviews_raw.get("journal_count", len(review_items)),
        "resolved_count": reviews_raw.get("resolved_count", 0),
        "year_from": reviews_raw.get("year_from"),
        "year_to": reviews_raw.get("year_to"),
        "max_reviews": max_reviews,
        "items": review_items,
        "featured_issns": home_issns,
        "featured_items": featured_items,
        "source": "ORCID 公共 API（peer-review 记录）+ Crossref / OpenAlex 期刊名解析",
        "override_file": "data/review_journals_override.json",
    }
    write_json(DATA / "review_journals.json", review_payload)
    write_review_candidates(review_items, home_issns)

    timeline = {
        "employment": orcid_profile.get("employment", []),
        "education": orcid_profile.get("education", []),
        "fundings": orcid_profile.get("fundings", []),
        "services": orcid_profile.get("services", []),
        "peer_review_count": review_payload["total_reviews"] or orcid_profile.get("peer_review_count", 0),
        "review_journal_count": review_payload["journal_count"],
    }
    write_json(DATA / "timeline.json", timeline)

    write_bibtex(visible)
    write_candidates(visible)
    write_auto_news(visible)
    print(f"[build_data] 完成：{pub_payload['total']} 条展示成果"
          f"（正式论文 {pub_payload['articles']} 条）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
