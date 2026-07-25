"""
trending_search.py - 爆款素材搜索模块
自动从抖音/网络搜索谐音英语相关的爆款内容，提取创意灵感注入脚本生成。

使用方式:
    from trending_search import get_trending_references, search_trending
    refs = get_trending_references()      # 获取缓存的爆款参考（自动刷新）
    refs = search_trending("谐音英语")    # 主动搜索指定关键词
"""

import json
import re
import sys
import time
import os
import hashlib
from pathlib import Path
from datetime import datetime
from typing import Optional

import requests

# Windows 控制台编码修复
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

CACHE_DIR = Path("trending_cache")
CACHE_TTL = 86400  # 缓存有效期: 24小时

HEADERS_PC = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

HEADERS_MOBILE = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                  "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
                  "Mobile/15E148 Safari/604.1",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

# 默认搜索关键词组（轮流使用）
DEFAULT_KEYWORDS = [
    "谐音英语",
    "英语谐音梗 搞笑",
    "谐音记单词 爆款",
    "趣味英语 短视频",
    "英语单词 搞笑记忆",
]

# ─── 内置爆款参考数据（从网络搜集整理） ───
BUILTIN_TRENDS = {
    "last_updated": "2026-07-10",
    "search_keywords": DEFAULT_KEYWORDS,
    "items": [
        {
            "title": "一秒钟记一个单词 abandon",
            "source": "抖音热门",
            "url": "https://m.douyin.com/share/video/7497579809984367911",
            "pattern": "极速记忆挑战",
            "description": "用夸张的1秒记忆挑战吸引观众，节奏极快",
        },
        {
            "title": "APT 搞笑中文谐音版",
            "source": "抖音热门",
            "url": "https://m.douyin.com/share/note/7492026078517595432",
            "pattern": "歌曲谐音翻唱",
            "description": "把英文歌词用中文谐音翻唱，洗脑效果极强，APT→啊吧子",
        },
        {
            "title": "相声英文谐音梗",
            "source": "抖音专题",
            "url": "https://www.douyin.com/zhuanti/7406221298231396362",
            "pattern": "相声+英语",
            "description": "用相声的捧逗节奏来讲英语谐音梗，喜剧效果拉满",
        },
        {
            "title": "福来哥英文什么意思 (fly谐音)",
            "source": "抖音热门",
            "url": "https://m.douyin.com/zhuanti/7184253141842692157",
            "pattern": "人物IP化",
            "description": "把fly的谐音'福来'做成一个人物IP'福来哥'，反复出现加深印象",
        },
        {
            "title": "谐音记单词爆款合集",
            "source": "头条视频",
            "url": "https://m.toutiao.com/video/7580707991210049546/",
            "pattern": "合集连播",
            "description": "多个谐音单词连续播放，适合系列化运营",
        },
        {
            "title": "umbrella→俺不热啦",
            "source": "网络热门",
            "url": "",
            "pattern": "体感谐音",
            "description": "umbrella /ʌmˈbrelə/ → '俺不热啦'，结合打伞遮阳的场景，体感记忆法",
        },
        {
            "title": "banana→爸拿拿",
            "source": "网络热门",
            "url": "",
            "pattern": "家庭场景",
            "description": "banana /bəˈnɑːnə/ → '爸拿拿'，用家庭角色场景记忆，亲子向",
        },
        {
            "title": "dangerous→大脑热死",
            "source": "网络热门",
            "url": "",
            "pattern": "夸张谐音",
            "description": "dangerous /ˈdeɪndʒərəs/ → '大脑热死'，用极端夸张场景记忆",
        },
        {
            "title": "schedule→死贵的",
            "source": "网络热门",
            "url": "",
            "pattern": "吐槽谐音",
            "description": "schedule /ˈʃedjuːl/ → '死贵的'，打工人吐槽赶时间表还要花钱",
        },
        {
            "title": "chaos→吵死",
            "source": "网络热门",
            "url": "",
            "pattern": "极简谐音",
            "description": "chaos /ˈkeɪɒs/ → '吵死'，两个字的极简谐音，混乱=吵死，一秒记住",
        },
        {
            "title": "feeble→废物",
            "source": "网络热门",
            "url": "",
            "pattern": "吐槽谐音",
            "description": "feeble /ˈfiːbl/ → '废物'，虚弱无力→废物，直白好记",
        },
        {
            "title": "明康音译英文系列",
            "source": "抖音热门",
            "url": "https://m.douyin.com/zhuanti/7251718900306495526",
            "pattern": "个人IP系列",
            "description": "以'明康'为IP做音译英文系列，人设鲜明，系列化运营",
        },
    ],
    "creative_patterns": [
        {
            "pattern": "极速挑战",
            "description": "1秒/3秒/5秒记住一个单词，制造紧迫感",
            "example": "一秒钟记一个单词！",
        },
        {
            "pattern": "角色IP化",
            "description": "把谐音做成固定角色，反复出现加深印象",
            "example": "福来哥(fly)、盼大(panda)",
        },
        {
            "pattern": "相声节奏",
            "description": "用捧逗相声节奏讲谐音梗，先误会再揭晓",
            "example": "甲：够死他！乙：什么？甲：ghost！鬼来了！",
        },
        {
            "pattern": "歌曲翻唱",
            "description": "用中文谐音翻唱英文歌，洗脑循环",
            "example": "APT→啊吧子啊吧子",
        },
        {
            "pattern": "家庭场景",
            "description": "用爸妈爷奶等家庭角色做谐音场景，亲子向",
            "example": "banana→爸拿拿，family→发财咪",
        },
        {
            "pattern": "夸张反转",
            "description": "先用谐音制造极度夸张的场景，再反转为正确发音",
            "example": "俺不能死！→救护车来了→ambulance",
        },
    ],
}


# ─── 网络搜索 ───


def _douyin_search(keyword: str, count: int = 20) -> list:
    """
    尝试从抖音搜索获取结果。
    返回 [{"title": ..., "url": ..., "description": ..., "source": "抖音"}, ...]
    """
    results = []
    try:
        # 先获取首页 cookie
        session = requests.Session()
        session.headers.update(HEADERS_PC)
        home_resp = session.get("https://www.douyin.com/", timeout=10)

        # 尝试搜索
        search_url = "https://www.douyin.com/aweme/v1/web/search/item/"
        params = {
            "device_platform": "webapp",
            "aid": "6383",
            "channel": "channel_pc_web",
            "search_channel": "aweme_video_web",
            "keyword": keyword,
            "search_source": "normal_search",
            "query_type": "0",
            "search_id": "",
            "offset": "0",
            "count": str(count),
            "need_filter_settings": "0",
            "list_type": "single",
        }
        resp = session.get(search_url, params=params, timeout=15)
        if resp.status_code == 200:
            data = resp.json()
            for item in data.get("data", []):
                aweme = item.get("aweme_info", {})
                desc = aweme.get("desc", "")
                if desc:
                    # 清理描述文字
                    desc = re.sub(r"#\S+", "", desc).strip()
                    results.append({
                        "title": desc[:50],
                        "url": f"https://www.douyin.com/video/{aweme.get('aweme_id', '')}",
                        "description": desc[:200],
                        "source": "抖音",
                    })
    except Exception as e:
        print(f"  [trending] 抖音搜索异常: {e}")

    return results


def _duckduckgo_search(keyword: str, count: int = 15) -> list:
    """
    用 DuckDuckGo HTML 版搜索（无需 API key）。
    返回 [{"title": ..., "url": ..., "description": ..., "source": "网页搜索"}, ...]
    """
    results = []
    try:
        url = "https://html.duckduckgo.com/html/"
        params = {"q": keyword, "kl": "cn-zh"}
        resp = requests.post(url, data=params, headers=HEADERS_MOBILE, timeout=15)
        if resp.status_code == 200:
            # 简单正则提取搜索结果
            # 标题
            titles = re.findall(
                r'<a[^>]+class="result__a"[^>]*>(.*?)</a>',
                resp.text, re.DOTALL,
            )
            # 链接
            urls = re.findall(
                r'<a[^>]+class="result__a"[^>]+href="([^"]+)"',
                resp.text,
            )
            # 摘要
            snippets = re.findall(
                r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>',
                resp.text, re.DOTALL,
            )

            for i in range(min(len(titles), count)):
                title = re.sub(r"<[^>]+>", "", titles[i]).strip()
                link = urls[i] if i < len(urls) else ""
                snippet = re.sub(r"<[^>]+>", "", snippets[i]).strip() if i < len(snippets) else ""

                if title:
                    # 判断来源
                    source = "网页搜索"
                    if "douyin" in link or "抖音" in title:
                        source = "抖音"
                    elif "xiaohongshu" in link or "小红书" in title:
                        source = "小红书"
                    elif "bilibili" in link or "B站" in title:
                        source = "B站"

                    results.append({
                        "title": title[:60],
                        "url": link,
                        "description": snippet[:200],
                        "source": source,
                    })
    except Exception as e:
        print(f"  [trending] DuckDuckGo 搜索异常: {e}")

    return results


def _baidu_search(keyword: str, count: int = 10) -> list:
    """
    用百度搜索补充（移动端，更容易获取结果）。
    """
    results = []
    try:
        url = "https://m.baidu.com/s"
        params = {"word": keyword, "rn": str(count)}
        resp = requests.get(url, params=params, headers=HEADERS_MOBILE, timeout=10)
        if resp.status_code == 200:
            # 简单提取标题
            titles = re.findall(
                r'<article[^>]*>.*?<span[^>]*class="c-title-text"[^>]*>(.*?)</span>',
                resp.text, re.DOTALL,
            )
            for title in titles[:count]:
                clean = re.sub(r"<[^>]+>", "", title).strip()
                if clean and ("谐音" in clean or "英语" in clean or "单词" in clean):
                    results.append({
                        "title": clean[:60],
                        "url": "",
                        "description": clean[:200],
                        "source": "百度搜索",
                    })
    except Exception as e:
        print(f"  [trending] 百度搜索异常: {e}")

    return results


# ─── 缓存管理 ───


def _cache_path(keyword: str) -> Path:
    """获取缓存文件路径"""
    h = hashlib.md5(keyword.encode()).hexdigest()[:8]
    safe = re.sub(r"[^\w\u4e00-\u9fff]", "_", keyword)[:20]
    return CACHE_DIR / f"trend_{safe}_{h}.json"


def _load_cache(keyword: str) -> Optional[dict]:
    """加载缓存，如果过期则返回 None"""
    path = _cache_path(keyword)
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if time.time() - data.get("timestamp", 0) < CACHE_TTL:
            return data
    except Exception:
        pass
    return None


def _save_cache(keyword: str, results: list):
    """保存搜索结果到缓存"""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    data = {
        "keyword": keyword,
        "timestamp": time.time(),
        "updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "count": len(results),
        "results": results,
    }
    with open(_cache_path(keyword), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ─── 主接口 ───


def search_trending(
    keyword: str = None,
    keywords: list = None,
    use_cache: bool = True,
) -> list:
    """
    搜索爆款素材。

    Args:
        keyword: 单个搜索关键词
        keywords: 多个搜索关键词列表
        use_cache: 是否使用缓存（默认 True）

    Returns:
        list[dict]: 搜索结果列表
    """
    # 确定搜索词
    if keyword:
        search_terms = [keyword]
    elif keywords:
        search_terms = keywords
    else:
        # 每天轮换一个关键词
        idx = datetime.now().timetuple().tm_yday % len(DEFAULT_KEYWORDS)
        search_terms = [DEFAULT_KEYWORDS[idx]]

    all_results = []

    for term in search_terms:
        # 检查缓存
        if use_cache:
            cached = _load_cache(term)
            if cached:
                print(f"  [trending] 命中缓存: {term} ({cached['count']} 条)")
                all_results.extend(cached["results"])
                continue

        print(f"  [trending] 搜索中: {term}")

        # 多源搜索
        results = []
        results.extend(_douyin_search(term))
        results.extend(_duckduckgo_search(term))
        results.extend(_baidu_search(term))

        # 去重（按标题）
        seen_titles = set()
        unique = []
        for r in results:
            t = r["title"][:30]
            if t not in seen_titles:
                seen_titles.add(t)
                unique.append(r)

        results = unique

        if results:
            _save_cache(term, results)
            print(f"  [trending] 找到 {len(results)} 条素材")
        else:
            print(f"  [trending] 未找到网络结果，将使用内置数据")

        all_results.extend(results)

    return all_results


def get_trending_references(
    max_items: int = 15,
    use_cache: bool = True,
) -> str:
    """
    获取爆款参考文本，直接注入到编剧提示词中。

    Args:
        max_items: 最多包含的参考条目数
        use_cache: 是否使用缓存

    Returns:
        str: 格式化的参考文本，可直接拼入 system/user prompt
    """
    # 1. 搜索网络素材
    web_results = search_trending(use_cache=use_cache)

    # 2. 合并内置数据
    all_items = []

    # 网络结果优先
    for r in web_results[:max_items]:
        all_items.append({
            "title": r.get("title", ""),
            "source": r.get("source", "网络"),
            "description": r.get("description", ""),
        })

    # 补充内置数据
    remaining = max_items - len(all_items)
    if remaining > 0:
        for item in BUILTIN_TRENDS["items"][:remaining]:
            all_items.append({
                "title": item["title"],
                "source": item["source"],
                "description": item["description"],
            })

    # 3. 格式化为提示词文本
    if not all_items:
        return ""

    lines = []
    lines.append("【爆款素材参考】以下是近期谐音英语领域的热门内容，请参考其创意风格和表现手法：")
    lines.append("")

    for i, item in enumerate(all_items, 1):
        line = f"{i}. [{item['source']}] {item['title']}"
        if item.get("description"):
            line += f" — {item['description']}"
        lines.append(line)

    lines.append("")
    lines.append("【创意手法参考】")
    for p in BUILTIN_TRENDS.get("creative_patterns", []):
        lines.append(f"- {p['pattern']}: {p['description']}（如：{p['example']}）")

    return "\n".join(lines)


def refresh_trending(keywords: list = None):
    """强制刷新所有缓存（用于手动触发更新）"""
    if not keywords:
        keywords = DEFAULT_KEYWORDS
    for kw in keywords:
        path = _cache_path(kw)
        if path.exists():
            path.unlink()
    return search_trending(keywords=keywords, use_cache=False)


# ─── CLI 入口 ───

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="谐音英语爆款素材搜索")
    parser.add_argument("-k", "--keyword", help="搜索关键词")
    parser.add_argument("--refresh", action="store_true", help="强制刷新缓存")
    parser.add_argument("--refs", action="store_true", help="输出格式化的参考文本")
    args = parser.parse_args()

    if args.refresh:
        print("=== 强制刷新缓存 ===")
        results = refresh_trending()
        print(f"\n共获取 {len(results)} 条素材")
    elif args.refs:
        text = get_trending_references(use_cache=not args.refresh)
        print(text)
    else:
        kw = args.keyword or None
        results = search_trending(keyword=kw)
        print(f"\n共获取 {len(results)} 条素材:")
        for i, r in enumerate(results, 1):
            print(f"  {i}. [{r.get('source', '')}] {r['title']}")
            if r.get("description"):
                print(f"     {r['description'][:80]}")
