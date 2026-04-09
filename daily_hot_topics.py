# -*- coding: utf-8 -*-
"""
每日热点话题研究 & 邮件推送工具

功能：
1. 从百度热搜、头条热榜获取当日热门话题（微博/知乎作为备用源）
2. 筛选出前5个主流热门话题
3. 筛选出前5个情绪疗愈相关话题
4. 通过邮件发送整理好的内容
"""

import json
import re
import ssl
import smtplib
import configparser
import logging
import sys
import os
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

try:
    from urllib.request import Request, urlopen
    from urllib.error import URLError, HTTPError
    from urllib.parse import quote
except ImportError:
    from urllib2 import Request, urlopen, URLError, HTTPError
    from urllib import quote

# ============================================================
# 日志配置
# ============================================================
LOG_DIR = os.path.dirname(os.path.abspath(__file__))

# Windows 控制台 UTF-8 编码支持
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except AttributeError:
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(
            os.path.join(LOG_DIR, "daily_hot_topics.log"),
            encoding="utf-8",
        ),
    ],
)
logger = logging.getLogger(__name__)

# ============================================================
# 配置加载
# ============================================================
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.ini")
HISTORY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "topic_history.json")


def load_config():
    config = configparser.ConfigParser()
    config.read(CONFIG_PATH, encoding="utf-8")
    return config


# ============================================================
# 通用 HTTP 请求
# ============================================================
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


def http_get(url, headers=None, timeout=15):
    if headers is None:
        headers = {}
    headers.setdefault("User-Agent", USER_AGENT)

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    req = Request(url, headers=headers)
    try:
        resp = urlopen(req, timeout=timeout, context=ctx)
        data = resp.read()
        for encoding in ("utf-8", "gbk", "gb2312", "latin-1"):
            try:
                return data.decode(encoding)
            except (UnicodeDecodeError, LookupError):
                continue
        return data.decode("utf-8", errors="replace")
    except (URLError, HTTPError) as e:
        logger.error("请求失败 [%s]: %s", url, e)
        return None


# ============================================================
# 百度热搜
# ============================================================
def fetch_baidu_hot():
    """获取百度实时热搜榜"""
    logger.info("正在获取百度热搜...")
    topics = []

    url = "https://top.baidu.com/api/board?platform=wise&tab=realtime"
    text = http_get(url)
    if not text:
        logger.warning("百度热搜获取失败")
        return topics

    try:
        data = json.loads(text)
        if not data.get("success"):
            logger.warning("百度热搜返回失败状态")
            return topics

        # 百度API结构: data.cards[0].content[0].content[] 双层嵌套
        cards = data.get("data", {}).get("cards", [])
        for card in cards:
            outer_content = card.get("content", [])
            for wrapper in outer_content:
                if not isinstance(wrapper, dict):
                    continue
                # 内层 content 才是真正的热搜列表
                inner_items = wrapper.get("content", [])
                if not isinstance(inner_items, list):
                    continue
                for rank, item in enumerate(inner_items):
                    if not isinstance(item, dict):
                        continue
                    word = item.get("word", "")
                    if not word:
                        continue

                    # 百度API不提供精确热度分数，用排名反推权重
                    # 排名越靠前权重越高，确保与头条数据混排时排序合理
                    hot_score = max(0, 10000000 - rank * 100000)

                    search_url = item.get("url", "")
                    if not search_url:
                        search_url = "https://www.baidu.com/s?wd={}".format(quote(word))

                    topics.append({
                        "title": word,
                        "hot": hot_score,
                        "url": search_url,
                        "excerpt": "",
                        "source": "百度热搜",
                    })
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        logger.warning("百度热搜解析失败: %s", e)

    if topics:
        logger.info("百度热搜获取成功，共 %d 条", len(topics))
    else:
        logger.warning("百度热搜解析后无数据")
    return topics


# ============================================================
# 头条热榜
# ============================================================
def fetch_toutiao_hot():
    """获取今日头条热榜"""
    logger.info("正在获取头条热榜...")
    topics = []

    url = "https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc"
    headers = {
        "User-Agent": USER_AGENT,
        "Referer": "https://www.toutiao.com/",
    }
    text = http_get(url, headers=headers)
    if not text:
        logger.warning("头条热榜获取失败")
        return topics

    try:
        data = json.loads(text)
        items = data.get("data", [])
        for item in items:
            title = item.get("Title", "")
            if not title:
                continue

            hot_value = 0
            hot_value_str = item.get("HotValue", "0")
            try:
                hot_value = int(str(hot_value_str).replace(",", ""))
            except (ValueError, TypeError):
                pass

            item_url = item.get("Url", "")
            cluster_id = item.get("ClusterId", "")

            topics.append({
                "title": title,
                "hot": hot_value,
                "url": item_url,
                "excerpt": "",
                "source": "头条热榜",
            })
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        logger.warning("头条热榜解析失败: %s", e)

    if topics:
        logger.info("头条热榜获取成功，共 %d 条", len(topics))
    else:
        logger.warning("头条热榜解析后无数据")
    return topics


# ============================================================
# 抖音热搜
# ============================================================
def fetch_douyin_hot():
    """获取抖音实时热搜榜"""
    logger.info("正在获取抖音热搜...")
    topics = []

    url = "https://www.iesdouyin.com/web/api/v2/hotsearch/billboard/word/"
    text = http_get(url)
    if not text:
        logger.warning("抖音热搜获取失败")
        return topics

    try:
        data = json.loads(text)
        word_list = data.get("word_list", [])
        for item in word_list:
            word = item.get("word", "")
            if not word:
                continue

            hot_value = 0
            try:
                hot_value = int(item.get("hot_value", 0))
            except (ValueError, TypeError):
                pass

            search_url = "https://www.douyin.com/search/{}".format(quote(word))

            topics.append({
                "title": word,
                "hot": hot_value,
                "url": search_url,
                "excerpt": "",
                "source": "抖音热搜",
            })
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        logger.warning("抖音热搜解析失败: %s", e)

    if topics:
        logger.info("抖音热搜获取成功，共 %d 条", len(topics))
    else:
        logger.warning("抖音热搜解析后无数据")
    return topics


# ============================================================
# 微博热搜（备用）
# ============================================================
def fetch_weibo_hot():
    """获取微博实时热搜榜（备用数据源）"""
    logger.info("正在获取微博热搜...")
    topics = []

    url = "https://weibo.com/ajax/side/hotSearch"
    text = http_get(url)
    if text:
        try:
            data = json.loads(text)
            realtime = data.get("data", {}).get("realtime", [])
            for item in realtime:
                word = item.get("word", "")
                if word:
                    topics.append({
                        "title": word,
                        "hot": item.get("num", 0),
                        "url": "https://s.weibo.com/weibo?q={}".format(quote(word)),
                        "source": "微博热搜",
                    })
            if topics:
                logger.info("微博热搜获取成功，共 %d 条", len(topics))
                return topics
        except (json.JSONDecodeError, KeyError) as e:
            logger.warning("微博热搜解析失败: %s", e)

    # 备用移动端接口
    url2 = "https://m.weibo.cn/api/container/getIndex?containerid=106003type%3D25%26t%3D3%26disable_hot%3D1%26filter_type%3Drealtimehot"
    text2 = http_get(url2)
    if text2:
        try:
            data = json.loads(text2)
            cards = data.get("data", {}).get("cards", [])
            for card in cards:
                for item in card.get("card_group", []):
                    desc = item.get("desc", "")
                    if desc:
                        hot_value = 0
                        desc_extra = item.get("desc_extr", "")
                        if desc_extra:
                            try:
                                hot_value = int(str(desc_extra).replace(",", ""))
                            except (ValueError, TypeError):
                                pass
                        topics.append({
                            "title": desc,
                            "hot": hot_value,
                            "url": item.get("scheme", ""),
                            "source": "微博热搜",
                        })
            if topics:
                logger.info("微博热搜(备用)获取成功，共 %d 条", len(topics))
        except (json.JSONDecodeError, KeyError) as e:
            logger.warning("微博备用接口解析失败: %s", e)

    if not topics:
        logger.warning("微博热搜获取失败（非必须数据源，不影响整体运行）")
    return topics


# ============================================================
# 知乎热榜（备用）
# ============================================================
def fetch_zhihu_hot():
    """获取知乎热榜（备用数据源）"""
    logger.info("正在获取知乎热榜...")
    topics = []

    url = "https://www.zhihu.com/api/v3/feed/topstory/hot-lists/total?limit=50"
    headers = {
        "User-Agent": USER_AGENT,
        "Referer": "https://www.zhihu.com/hot",
    }
    text = http_get(url, headers=headers)
    if text:
        try:
            data = json.loads(text)
            items = data.get("data", [])
            for item in items:
                target = item.get("target", {})
                title = target.get("title", "")
                excerpt = target.get("excerpt", "")
                detail_text = item.get("detail_text", "")
                hot_value = 0
                if detail_text:
                    nums = re.findall(r"[\d.]+", detail_text.replace(",", ""))
                    if nums:
                        try:
                            val = float(nums[0])
                            if "\u4e07" in detail_text:
                                val *= 10000
                            hot_value = int(val)
                        except ValueError:
                            pass
                question_id = target.get("id", "")
                link = "https://www.zhihu.com/question/{}".format(question_id) if question_id else ""
                if title:
                    topics.append({
                        "title": title,
                        "hot": hot_value,
                        "url": link,
                        "excerpt": excerpt[:100] if excerpt else "",
                        "source": "知乎热榜",
                    })
            if topics:
                logger.info("知乎热榜获取成功，共 %d 条", len(topics))
                return topics
        except (json.JSONDecodeError, KeyError) as e:
            logger.warning("知乎热榜解析失败: %s", e)

    if not topics:
        logger.warning("知乎热榜获取失败（非必须数据源，不影响整体运行）")
    return topics


# ============================================================
# 话题筛选
# ============================================================
def filter_healing_topics(all_topics, keywords):
    """筛选情绪疗愈相关话题"""
    healing = []
    seen_titles = set()
    for topic in all_topics:
        title = topic.get("title", "")
        if title in seen_titles:
            continue
        title_lower = title.lower()
        excerpt_lower = topic.get("excerpt", "").lower()
        text = title_lower + " " + excerpt_lower
        for kw in keywords:
            if kw.lower() in text:
                topic_copy = dict(topic)
                topic_copy["matched_keyword"] = kw
                healing.append(topic_copy)
                seen_titles.add(title)
                break
    healing.sort(key=lambda x: x.get("hot", 0), reverse=True)
    return healing


def get_top_general_topics(all_topics, n=5):
    """获取前N个热门话题（按热度排序，去重）"""
    sorted_topics = sorted(all_topics, key=lambda x: x.get("hot", 0), reverse=True)
    seen = set()
    result = []
    for t in sorted_topics:
        title = t.get("title", "")
        if title not in seen:
            seen.add(title)
            result.append(t)
        if len(result) >= n:
            break
    return result


# ============================================================
# 历史数据管理
# ============================================================
def load_history():
    """读取历史数据文件，不存在或损坏则返回空字典"""
    if not os.path.exists(HISTORY_PATH):
        return {}
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError) as e:
        logger.warning("历史数据文件读取失败，将重建: %s", e)
        return {}


def save_history(history):
    """原子写入历史数据文件"""
    tmp_path = HISTORY_PATH + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, HISTORY_PATH)
        logger.info("历史数据已保存")
    except IOError as e:
        logger.error("历史数据保存失败: %s", e)


def record_today(history, date_key, general_pool, healing_pool):
    """将今天的话题数据写入历史"""
    # 存储时去掉 excerpt 字段节省空间
    def slim(topic):
        return {k: v for k, v in topic.items() if k != "excerpt"}

    history[date_key] = {
        "general": [slim(t) for t in general_pool],
        "healing": [slim(t) for t in healing_pool],
    }
    return history


def aggregate_topics(history, date_key, category, days, top_n=5):
    """
    聚合历史话题：按出现天数降序，热度为次要排序
    返回: [{"title": ..., "appearance_count": N, "sources": ..., "max_hot": ..., "url": ..., ...}, ...]
    """
    today = datetime.strptime(date_key, "%Y-%m-%d")
    # 收集时间窗口内的所有数据
    all_items = []  # (date_str, topic_dict)
    for i in range(days):
        d = today - timedelta(days=i)
        dk = d.strftime("%Y-%m-%d")
        if dk in history:
            for topic in history[dk].get(category, []):
                all_items.append((dk, topic))

    if not all_items:
        return []

    # 按 title 分组
    groups = {}
    for dk, topic in all_items:
        title = topic.get("title", "")
        if not title:
            continue
        if title not in groups:
            groups[title] = {
                "title": title,
                "dates": set(),
                "sources": set(),
                "max_hot": 0,
                "url": "",
                "latest_date": "",
                "matched_keyword": "",
            }
        g = groups[title]
        g["dates"].add(dk)
        source = topic.get("source", "")
        if source:
            g["sources"].add(source)
        hot = topic.get("hot", 0)
        if hot > g["max_hot"]:
            g["max_hot"] = hot
        # 保留最近一天的 url 和 matched_keyword
        if dk >= g["latest_date"]:
            g["latest_date"] = dk
            if topic.get("url"):
                g["url"] = topic["url"]
            if topic.get("matched_keyword"):
                g["matched_keyword"] = topic["matched_keyword"]

    # 转换为结果列表
    result = []
    for g in groups.values():
        result.append({
            "title": g["title"],
            "appearance_count": len(g["dates"]),
            "sources": "\u3001".join(sorted(g["sources"])),
            "max_hot": g["max_hot"],
            "url": g["url"],
            "matched_keyword": g.get("matched_keyword", ""),
        })

    # 排序：出现天数降序 -> 最高热度降序
    result.sort(key=lambda x: (x["appearance_count"], x["max_hot"]), reverse=True)
    return result[:top_n]


def get_historical_topics(history, date_key, top_n=5):
    """
    编排历史聚合逻辑：
    - 通用话题：近3天聚合
    - 疗愈话题：近3天聚合，为空则扩展到近30天
    返回: (hist_general, hist_healing, healing_window_label)
    """
    hist_general = aggregate_topics(history, date_key, "general", 3, top_n)
    hist_healing = aggregate_topics(history, date_key, "healing", 3, top_n)

    if hist_healing:
        healing_window_label = "近三天"
    else:
        hist_healing = aggregate_topics(history, date_key, "healing", 30, top_n)
        healing_window_label = "近三十天" if hist_healing else "近三天"

    return hist_general, hist_healing, healing_window_label


def cleanup_history(history, today_key, max_age_days=30):
    """删除超过 max_age_days 天的旧数据"""
    today = datetime.strptime(today_key, "%Y-%m-%d")
    cutoff = today - timedelta(days=max_age_days)
    old_keys = [k for k in history if datetime.strptime(k, "%Y-%m-%d") < cutoff]
    for k in old_keys:
        del history[k]
        logger.info("清理过期历史数据: %s", k)
    return history


# ============================================================
# 邮件内容格式化
# ============================================================
def format_email_html(general_topics, healing_topics, hist_general, hist_healing,
                      date_str, sources_info, healing_window_label):
    html_parts = []
    html_parts.append("""
    <html>
    <head>
    <meta charset="utf-8">
    <style>
        body {{ font-family: 'Microsoft YaHei', 'PingFang SC', sans-serif; background: #f5f5f5; padding: 20px; }}
        .container {{ max-width: 680px; margin: 0 auto; background: #fff; border-radius: 12px; overflow: hidden; box-shadow: 0 2px 12px rgba(0,0,0,0.08); }}
        .header {{ background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: #fff; padding: 28px 30px; }}
        .header h1 {{ margin: 0; font-size: 22px; font-weight: 600; }}
        .header p {{ margin: 8px 0 0; opacity: 0.85; font-size: 14px; }}
        .section {{ padding: 24px 30px; }}
        .section-title {{ font-size: 18px; font-weight: 600; color: #333; margin-bottom: 16px; padding-bottom: 10px; border-bottom: 2px solid #667eea; }}
        .section-title.hist-general {{ border-bottom-color: #43b883; }}
        .section-title.hist-healing {{ border-bottom-color: #e6a23c; }}
        .topic-card {{ background: #fafbfc; border-left: 4px solid #667eea; border-radius: 6px; padding: 14px 18px; margin-bottom: 12px; }}
        .topic-card.healing {{ border-left-color: #f093fb; }}
        .topic-card.hist-general {{ border-left-color: #43b883; }}
        .topic-card.hist-healing {{ border-left-color: #e6a23c; }}
        .topic-num {{ display: inline-block; width: 26px; height: 26px; line-height: 26px; text-align: center; background: #667eea; color: #fff; border-radius: 50%; font-size: 13px; font-weight: 600; margin-right: 10px; }}
        .topic-card.healing .topic-num {{ background: #f093fb; }}
        .topic-card.hist-general .topic-num {{ background: #43b883; }}
        .topic-card.hist-healing .topic-num {{ background: #e6a23c; }}
        .topic-title {{ font-size: 15px; font-weight: 600; color: #333; }}
        .topic-title a {{ color: #333; text-decoration: none; }}
        .topic-title a:hover {{ color: #667eea; }}
        .topic-meta {{ font-size: 12px; color: #999; margin-top: 6px; }}
        .topic-excerpt {{ font-size: 13px; color: #666; margin-top: 8px; line-height: 1.6; }}
        .tag {{ display: inline-block; background: #f0e6ff; color: #764ba2; font-size: 11px; padding: 2px 8px; border-radius: 10px; margin-left: 8px; }}
        .tag-days {{ display: inline-block; background: #e8f5e9; color: #2e7d32; font-size: 11px; padding: 2px 8px; border-radius: 10px; margin-left: 8px; }}
        .footer {{ text-align: center; padding: 20px 30px; font-size: 12px; color: #aaa; border-top: 1px solid #eee; }}
    </style>
    </head>
    <body>
    <div class="container">
        <div class="header">
            <h1>每日热点话题研究</h1>
            <p>{date} | 数据来源：{sources}</p>
        </div>
    """.format(date=date_str, sources=sources_info))

    # ---- 板块1: 今日实时 · 主流热门话题 ----
    html_parts.append('<div class="section">')
    html_parts.append('<div class="section-title">今日实时 · 主流热门话题 TOP {}</div>'.format(len(general_topics)))
    for i, topic in enumerate(general_topics, 1):
        title = topic.get("title", "")
        url = topic.get("url", "")
        hot = topic.get("hot", 0)
        source = topic.get("source", "")
        excerpt = topic.get("excerpt", "")

        hot_str = ""
        if hot > 0:
            if hot >= 10000:
                hot_str = "{:.1f}万热度".format(hot / 10000)
            else:
                hot_str = "{}热度".format(hot)

        title_html = '<a href="{}">{}</a>'.format(url, title) if url else title

        html_parts.append('<div class="topic-card">')
        html_parts.append('  <span class="topic-num">{}</span>'.format(i))
        html_parts.append('  <span class="topic-title">{}</span>'.format(title_html))
        meta_parts = []
        if source:
            meta_parts.append(source)
        if hot_str:
            meta_parts.append(hot_str)
        if meta_parts:
            html_parts.append('  <div class="topic-meta">{}</div>'.format(" | ".join(meta_parts)))
        if excerpt:
            html_parts.append('  <div class="topic-excerpt">{}</div>'.format(excerpt))
        html_parts.append('</div>')

    if not general_topics:
        html_parts.append('<p style="color:#999;">暂未获取到热门话题数据</p>')
    html_parts.append('</div>')

    # ---- 板块2: 今日实时 · 情绪疗愈话题 ----
    html_parts.append('<div class="section">')
    html_parts.append('<div class="section-title">今日实时 · 情绪疗愈话题 TOP {}</div>'.format(len(healing_topics)))
    for i, topic in enumerate(healing_topics, 1):
        title = topic.get("title", "")
        url = topic.get("url", "")
        hot = topic.get("hot", 0)
        source = topic.get("source", "")
        excerpt = topic.get("excerpt", "")
        matched_kw = topic.get("matched_keyword", "")

        hot_str = ""
        if hot > 0:
            if hot >= 10000:
                hot_str = "{:.1f}万热度".format(hot / 10000)
            else:
                hot_str = "{}热度".format(hot)

        title_html = '<a href="{}">{}</a>'.format(url, title) if url else title

        html_parts.append('<div class="topic-card healing">')
        html_parts.append('  <span class="topic-num">{}</span>'.format(i))
        html_parts.append('  <span class="topic-title">{}</span>'.format(title_html))
        if matched_kw:
            html_parts.append('  <span class="tag">#{}</span>'.format(matched_kw))
        meta_parts = []
        if source:
            meta_parts.append(source)
        if hot_str:
            meta_parts.append(hot_str)
        if meta_parts:
            html_parts.append('  <div class="topic-meta">{}</div>'.format(" | ".join(meta_parts)))
        if excerpt:
            html_parts.append('  <div class="topic-excerpt">{}</div>'.format(excerpt))
        html_parts.append('</div>')

    if not healing_topics:
        html_parts.append('<p style="color:#999;">今日热搜中暂未匹配到情绪疗愈相关话题。</p>')
    html_parts.append('</div>')

    # ---- 板块3: 近三天热门话题 ----
    html_parts.append('<div class="section">')
    html_parts.append('<div class="section-title hist-general">近三天热门话题 TOP {}</div>'.format(len(hist_general)))
    for i, topic in enumerate(hist_general, 1):
        title = topic.get("title", "")
        url = topic.get("url", "")
        count = topic.get("appearance_count", 0)
        sources = topic.get("sources", "")

        title_html = '<a href="{}">{}</a>'.format(url, title) if url else title

        html_parts.append('<div class="topic-card hist-general">')
        html_parts.append('  <span class="topic-num">{}</span>'.format(i))
        html_parts.append('  <span class="topic-title">{}</span>'.format(title_html))
        html_parts.append('  <span class="tag-days">出现{}天</span>'.format(count))
        if sources:
            html_parts.append('  <div class="topic-meta">{}</div>'.format(sources))
        html_parts.append('</div>')

    if not hist_general:
        html_parts.append('<p style="color:#999;">数据积累中，运行2天后将展示近三天趋势。</p>')
    html_parts.append('</div>')

    # ---- 板块4: 近三天/三十天情绪疗愈话题 ----
    html_parts.append('<div class="section">')
    html_parts.append('<div class="section-title hist-healing">{}情绪疗愈话题 TOP {}</div>'.format(
        healing_window_label, len(hist_healing)))
    for i, topic in enumerate(hist_healing, 1):
        title = topic.get("title", "")
        url = topic.get("url", "")
        count = topic.get("appearance_count", 0)
        sources = topic.get("sources", "")
        matched_kw = topic.get("matched_keyword", "")

        title_html = '<a href="{}">{}</a>'.format(url, title) if url else title

        html_parts.append('<div class="topic-card hist-healing">')
        html_parts.append('  <span class="topic-num">{}</span>'.format(i))
        html_parts.append('  <span class="topic-title">{}</span>'.format(title_html))
        html_parts.append('  <span class="tag-days">出现{}天</span>'.format(count))
        if matched_kw:
            html_parts.append('  <span class="tag">#{}</span>'.format(matched_kw))
        if sources:
            html_parts.append('  <div class="topic-meta">{}</div>'.format(sources))
        html_parts.append('</div>')

    if not hist_healing:
        html_parts.append('<p style="color:#999;">近期热搜中暂未匹配到情绪疗愈相关话题。可在 config.ini 中补充更多关键词。</p>')
    html_parts.append('</div>')

    html_parts.append("""
        <div class="footer">
            此邮件由「每日热点话题研究」工具自动生成<br>
            如需调整关键词或推送设置，请修改 config.ini
        </div>
    </div>
    </body>
    </html>
    """)

    return "\n".join(html_parts)


def format_email_text(general_topics, healing_topics, hist_general, hist_healing,
                      date_str, sources_info, healing_window_label):
    lines = []
    lines.append("=" * 50)
    lines.append("  每日热点话题研究 - {}".format(date_str))
    lines.append("  数据来源: {}".format(sources_info))
    lines.append("=" * 50)
    lines.append("")

    # ---- 板块1: 今日实时 · 主流热门话题 ----
    lines.append("【今日实时 · 主流热门话题 TOP {}】".format(len(general_topics)))
    lines.append("-" * 40)
    for i, topic in enumerate(general_topics, 1):
        title = topic.get("title", "")
        source = topic.get("source", "")
        hot = topic.get("hot", 0)
        url = topic.get("url", "")
        hot_str = ""
        if hot > 0:
            if hot >= 10000:
                hot_str = " {:.1f}万热度".format(hot / 10000)
            else:
                hot_str = " {}热度".format(hot)
        lines.append("{}. {} [{}]{}".format(i, title, source, hot_str))
        if url:
            lines.append("   链接: {}".format(url))
        excerpt = topic.get("excerpt", "")
        if excerpt:
            lines.append("   摘要: {}".format(excerpt))
        lines.append("")

    if not general_topics:
        lines.append("  暂未获取到热门话题数据")
        lines.append("")

    # ---- 板块2: 今日实时 · 情绪疗愈话题 ----
    lines.append("")
    lines.append("【今日实时 · 情绪疗愈话题 TOP {}】".format(len(healing_topics)))
    lines.append("-" * 40)
    for i, topic in enumerate(healing_topics, 1):
        title = topic.get("title", "")
        source = topic.get("source", "")
        hot = topic.get("hot", 0)
        url = topic.get("url", "")
        matched_kw = topic.get("matched_keyword", "")
        hot_str = ""
        if hot > 0:
            if hot >= 10000:
                hot_str = " {:.1f}万热度".format(hot / 10000)
            else:
                hot_str = " {}热度".format(hot)
        kw_str = " #{}".format(matched_kw) if matched_kw else ""
        lines.append("{}. {}{} [{}]{}".format(i, title, kw_str, source, hot_str))
        if url:
            lines.append("   链接: {}".format(url))
        lines.append("")

    if not healing_topics:
        lines.append("  今日热搜中暂未匹配到情绪疗愈相关话题")
        lines.append("")

    # ---- 板块3: 近三天热门话题 ----
    lines.append("")
    lines.append("【近三天热门话题 TOP {}】".format(len(hist_general)))
    lines.append("-" * 40)
    for i, topic in enumerate(hist_general, 1):
        title = topic.get("title", "")
        count = topic.get("appearance_count", 0)
        sources = topic.get("sources", "")
        url = topic.get("url", "")
        lines.append("{}. {} [出现{}天] {}".format(i, title, count, sources))
        if url:
            lines.append("   链接: {}".format(url))
        lines.append("")

    if not hist_general:
        lines.append("  数据积累中，运行2天后将展示近三天趋势")
        lines.append("")

    # ---- 板块4: 近三天/三十天情绪疗愈话题 ----
    lines.append("")
    lines.append("【{}情绪疗愈话题 TOP {}】".format(healing_window_label, len(hist_healing)))
    lines.append("-" * 40)
    for i, topic in enumerate(hist_healing, 1):
        title = topic.get("title", "")
        count = topic.get("appearance_count", 0)
        sources = topic.get("sources", "")
        url = topic.get("url", "")
        matched_kw = topic.get("matched_keyword", "")
        kw_str = " #{}".format(matched_kw) if matched_kw else ""
        lines.append("{}. {}{} [出现{}天] {}".format(i, title, kw_str, count, sources))
        if url:
            lines.append("   链接: {}".format(url))
        lines.append("")

    if not hist_healing:
        lines.append("  近期热搜中暂未匹配到情绪疗愈相关话题")
        lines.append("")

    lines.append("=" * 50)
    lines.append("此邮件由「每日热点话题研究」工具自动生成")
    return "\n".join(lines)


# ============================================================
# 邮件发送
# ============================================================
def send_email(config, subject, html_content, text_content):
    smtp_server = config.get("email", "smtp_server")
    smtp_port = config.getint("email", "smtp_port")
    sender = config.get("email", "sender_email")
    password = config.get("email", "sender_password")
    receiver = config.get("email", "receiver_email")

    msg = MIMEMultipart("alternative")
    msg["From"] = sender
    msg["To"] = receiver
    msg["Subject"] = subject

    msg.attach(MIMEText(text_content, "plain", "utf-8"))
    msg.attach(MIMEText(html_content, "html", "utf-8"))

    try:
        logger.info("正在连接邮件服务器 %s:%d ...", smtp_server, smtp_port)
        if smtp_port == 465:
            server = smtplib.SMTP_SSL(smtp_server, smtp_port)
        else:
            server = smtplib.SMTP(smtp_server, smtp_port)
            server.starttls()

        server.login(sender, password)
        server.sendmail(sender, [receiver], msg.as_string())
        server.quit()
        logger.info("邮件发送成功！收件人: %s", receiver)
        return True
    except smtplib.SMTPException as e:
        logger.error("邮件发送失败: %s", e)
        return False


# ============================================================
# 主流程
# ============================================================
def main():
    logger.info("=" * 50)
    logger.info("每日热点话题研究 - 开始运行")
    logger.info("=" * 50)

    # 加载配置
    config = load_config()
    top_n = config.getint("settings", "top_n", fallback=5)
    keywords_str = config.get("keywords", "healing_keywords", fallback="")
    healing_keywords = [kw.strip() for kw in keywords_str.split(",") if kw.strip()]

    logger.info("配置加载完成: top_n=%d, 疗愈关键词共 %d 个", top_n, len(healing_keywords))

    # 获取热点数据 —— 主数据源: 百度热搜 + 头条热榜
    all_topics = []
    active_sources = []

    baidu_topics = fetch_baidu_hot()
    if baidu_topics:
        all_topics.extend(baidu_topics)
        active_sources.append("百度热搜")

    toutiao_topics = fetch_toutiao_hot()
    if toutiao_topics:
        all_topics.extend(toutiao_topics)
        active_sources.append("头条热榜")

    douyin_topics = fetch_douyin_hot()
    if douyin_topics:
        all_topics.extend(douyin_topics)
        active_sources.append("抖音热搜")

    # 备用数据源: 微博热搜 + 知乎热榜
    weibo_topics = fetch_weibo_hot()
    if weibo_topics:
        all_topics.extend(weibo_topics)
        active_sources.append("微博热搜")

    zhihu_topics = fetch_zhihu_hot()
    if zhihu_topics:
        all_topics.extend(zhihu_topics)
        active_sources.append("知乎热榜")

    sources_info = "、".join(active_sources) if active_sources else "无"
    logger.info("共获取到 %d 条热点话题，来源: %s", len(all_topics), sources_info)

    if not all_topics:
        logger.error("未获取到任何热点数据，请检查网络连接")
        sys.exit(1)

    # 筛选话题
    general_topics = get_top_general_topics(all_topics, n=top_n)
    healing_topics = filter_healing_topics(all_topics, healing_keywords)[:top_n]

    # 为历史存储准备更大的数据池
    general_pool = get_top_general_topics(all_topics, n=50)
    healing_pool = filter_healing_topics(all_topics, healing_keywords)

    logger.info("筛选完成: 主流热门 %d 条, 情绪疗愈 %d 条",
                len(general_topics), len(healing_topics))

    # 历史数据管理
    now = datetime.now()
    today_key = now.strftime("%Y-%m-%d")
    history = load_history()
    record_today(history, today_key, general_pool, healing_pool)
    hist_general, hist_healing, healing_window_label = get_historical_topics(
        history, today_key, top_n)
    cleanup_history(history, today_key)
    save_history(history)

    logger.info("历史聚合: 近三天热门 %d 条, %s疗愈 %d 条",
                len(hist_general), healing_window_label, len(hist_healing))

    # 格式化内容（避免 Windows strftime 中文编码问题）
    weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    weekday_str = weekdays[now.weekday()]
    date_str = "{}年{}月{}日 {}".format(now.year, now.month, now.day, weekday_str)
    subject = "每日热点话题研究 - {}月{}日".format(now.month, now.day)

    html_content = format_email_html(
        general_topics, healing_topics, hist_general, hist_healing,
        date_str, sources_info, healing_window_label)
    text_content = format_email_text(
        general_topics, healing_topics, hist_general, hist_healing,
        date_str, sources_info, healing_window_label)

    # 打印到控制台（便于调试）
    print("\n" + text_content + "\n")

    # 检查邮箱配置是否已填写
    sender = config.get("email", "sender_email", fallback="")
    if "your_email" in sender or "your_authorization" in config.get("email", "sender_password", fallback=""):
        logger.warning("=" * 50)
        logger.warning("邮箱配置尚未填写！")
        logger.warning("请编辑 config.ini 填入真实的邮箱地址和授权码")
        logger.warning("话题内容已打印到上方控制台")
        logger.warning("=" * 50)
        return

    # 发送邮件
    success = send_email(config, subject, html_content, text_content)
    if success:
        logger.info("任务完成！")
    else:
        logger.error("邮件发送失败，请检查邮箱配置")
        sys.exit(1)


if __name__ == "__main__":
    main()
