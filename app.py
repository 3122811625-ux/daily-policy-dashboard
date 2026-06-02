from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from pathlib import Path
import hashlib
import json
import re

import requests
import streamlit as st
import yfinance as yf


APP_DIR = Path(__file__).resolve().parent
STATE_FILE = APP_DIR / "crawler_state.json"
REPORTS_DIR = APP_DIR / "policy_reports"
REQUEST_TIMEOUT = 15
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0 Safari/537.36"
    )
}

COMPLIANCE_SOURCES = [
    {
        "source_name": "UL Marking and Labeling Systems Program",
        "category": "UL标签/印标认证",
        "policy_area": "UL认证标签与印标系统",
        "requirement_focus": "确认标签系统、油墨、基材和UL Mark是否满足UL 969及相关认证要求。",
        "business_action": "优先跟进工厂现有标签材料和油墨是否可进入UL认证体系。",
        "url": "https://www.ul.com/services/marking-and-labeling-systems-program",
        "keyword": "UL 969, marking and labeling, label system, UL Mark, Product iQ",
    },
    {
        "source_name": "FTC Textile and Wool Labeling Guide",
        "category": "美国服装标签规则",
        "policy_area": "美国普通服装标签合规",
        "requirement_focus": "关注纤维成分、原产国、RN/公司身份、洗护标签和英文表达要求。",
        "business_action": "整理成普通服装客户的基础标签合规检查清单。",
        "url": "https://www.ftc.gov/business-guidance/resources/threading-your-way-through-labeling-requirements-under-textile-wool-acts",
        "keyword": "fiber content, country of origin, RN, care labeling, textile",
    },
    {
        "source_name": "IABFLO Uniform Law Labels",
        "category": "Law Label州级要求",
        "policy_area": "美国Law Label州级要求",
        "requirement_focus": "关注注册、URN、适用产品范围、州级表格和更新周期。",
        "business_action": "先服务床品、家纺、家具和填充类产品客户，不急着铺全50州。",
        "url": "https://iabflo.org/Uniform-Law-Labels",
        "keyword": "law label, registration, URN, bedding, furniture",
    },
    {
        "source_name": "IABFLO Bedding and Furniture",
        "category": "Law Label模板",
        "policy_area": "床品与家具Law Label模板",
        "requirement_focus": "关注样本标签、填充材料声明、固定格式和州级示例。",
        "business_action": "沉淀可复用模板，方便后续给客户快速出标签初稿。",
        "url": "https://iabflo.org/Bedding-and-Furniture",
        "keyword": "bedding, furniture, sample label, TB 117, law label",
    },
    {
        "source_name": "UL Industrial and Occupational PPE",
        "category": "FR/PPE认证信息",
        "policy_area": "阻燃服/PPE测试认证",
        "requirement_focus": "关注NFPA 2112、ASTM F1506、arc rating、PPE场景和标签披露内容。",
        "business_action": "筛选愿意为高合规标签付费的工装、防护服和PPE客户。",
        "url": "https://www.ul.com/services/industrial-and-occupational-ppe-testing-and-certification",
        "keyword": "NFPA 2112, ASTM F1506, PPE, arc flash, flame resistant",
    },
    {
        "source_name": "OSHA 1910.269 App E",
        "category": "FR/PPE法规说明",
        "policy_area": "电弧与火焰防护法规",
        "requirement_focus": "关注电力作业中阻燃服、电弧等级和雇主防护责任。",
        "business_action": "用于解释FR/AR标签为什么不是普通水洗标，而是风险和责任信息。",
        "url": "https://www.osha.gov/laws-regs/regulations/standardnumber/1910/1910.269AppE",
        "keyword": "flames, electric arcs, arc rating, protective clothing",
    },
    {
        "source_name": "CPSC Clothing Business Guidance",
        "category": "召回/处罚风险",
        "policy_area": "服装燃烧风险与召回",
        "requirement_focus": "关注16 CFR Part 1610、儿童睡衣、燃烧性能和召回风险。",
        "business_action": "作为销售风险教育素材，提醒客户标签和法规错误会带来召回成本。",
        "url": "https://www.cpsc.gov/Business--Manufacturing/Business-Education/Business-Guidance/Clothing-OLD",
        "keyword": "16 CFR Part 1610, children's sleepwear, flammability, recall",
    },
]


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title_parts = []
        self.text_parts = []
        self._in_title = False
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "title":
            self._in_title = True
        if tag in {"script", "style", "noscript", "svg"}:
            self._skip_depth += 1

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
        if tag in {"script", "style", "noscript", "svg"} and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data):
        cleaned = re.sub(r"\s+", " ", data).strip()
        if not cleaned:
            return
        if self._in_title:
            self.title_parts.append(cleaned)
        elif not self._skip_depth:
            self.text_parts.append(cleaned)

    @property
    def title(self):
        return " ".join(self.title_parts).strip()

    @property
    def text(self):
        return " ".join(self.text_parts).strip()


def load_previous_hashes():
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_hashes(hashes):
    try:
        STATE_FILE.write_text(
            json.dumps(hashes, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        # Streamlit Cloud storage can be ephemeral. A failed local write should
        # not block the user from seeing the current crawl result.
        pass


def build_summary(text, keyword_text, max_length=320):
    keywords = [item.strip() for item in keyword_text.split(",") if item.strip()]
    lower_text = text.lower()
    best_position = 0

    for keyword in keywords:
        position = lower_text.find(keyword.lower())
        if position != -1:
            best_position = max(position - 90, 0)
            break

    summary = text[best_position : best_position + max_length]
    return re.sub(r"\s+", " ", summary).strip()


def find_keywords(text, keyword_text):
    lower_text = text.lower()
    matches = [
        keyword.strip()
        for keyword in keyword_text.split(",")
        if keyword.strip() and keyword.strip().lower() in lower_text
    ]
    return ", ".join(matches)


def fetch_source(source, previous_hashes):
    checked_at = datetime.now().strftime("%Y-%m-%d %H:%M")

    try:
        response = requests.get(
            source["url"],
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        return {
            "source_name": source["source_name"],
            "category": source["category"],
            "policy_area": source["policy_area"],
            "requirement_focus": source["requirement_focus"],
            "business_action": source["business_action"],
            "page_title": "",
            "url": source["url"],
            "keyword": source["keyword"],
            "keywords_found": "",
            "summary": f"抓取失败：{exc}",
            "last_checked_date": checked_at,
            "content_hash": "",
            "changed_or_not": "unknown",
            "status": "failed",
        }

    parser = TextExtractor()
    parser.feed(response.text)

    page_text = parser.text
    content_hash = hashlib.sha256(page_text.encode("utf-8")).hexdigest()[:16]
    previous_hash = previous_hashes.get(source["url"])
    changed = "new" if previous_hash is None else ("changed" if previous_hash != content_hash else "no")

    return {
        "source_name": source["source_name"],
        "category": source["category"],
        "policy_area": source["policy_area"],
        "requirement_focus": source["requirement_focus"],
        "business_action": source["business_action"],
        "page_title": parser.title or source["source_name"],
        "url": source["url"],
        "keyword": source["keyword"],
        "keywords_found": find_keywords(page_text, source["keyword"]),
        "summary": build_summary(page_text, source["keyword"]),
        "last_checked_date": checked_at,
        "content_hash": content_hash,
        "changed_or_not": changed,
        "status": "ok",
    }


def crawl_compliance_sources():
    previous_hashes = load_previous_hashes()
    rows = [None] * len(COMPLIANCE_SOURCES)

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {
            executor.submit(fetch_source, source, previous_hashes): index
            for index, source in enumerate(COMPLIANCE_SOURCES)
        }
        for future in as_completed(futures):
            rows[futures[future]] = future.result()

    latest_hashes = {
        row["url"]: row["content_hash"]
        for row in rows
        if row["status"] == "ok" and row["content_hash"]
    }
    if latest_hashes:
        save_hashes({**previous_hashes, **latest_hashes})

    return rows


def change_label(changed_or_not):
    labels = {
        "new": "首次记录",
        "changed": "发现变化",
        "no": "无变化",
        "unknown": "无法判断",
    }
    return labels.get(changed_or_not, "无法判断")


def priority_label(row):
    if row["changed_or_not"] == "changed":
        return "高：今天优先人工复核"
    if row["changed_or_not"] == "new":
        return "中：纳入基准库"
    if row["status"] != "ok":
        return "中：稍后重试或人工打开"
    return "低：继续监控"


def build_policy_report(rows):
    report_rows = []
    for row in rows:
        report_rows.append(
            {
                "日期": row["last_checked_date"],
                "政策领域": row["policy_area"],
                "来源": row["source_name"],
                "政策/要求": row["requirement_focus"],
                "规则变动": change_label(row["changed_or_not"]),
                "关键词命中": row["keywords_found"] or "未命中/抓取失败",
                "行动建议": row["business_action"],
                "优先级": priority_label(row),
                "来源链接": row["url"],
            }
        )
    return report_rows


def generate_ai_daily_brief(rows, report_rows):
    checked_date = datetime.now().strftime("%Y-%m-%d")
    changed_rows = [row for row in rows if row["changed_or_not"] == "changed"]
    new_rows = [row for row in rows if row["changed_or_not"] == "new"]
    failed_rows = [row for row in rows if row["status"] != "ok"]
    stable_rows = [row for row in rows if row["changed_or_not"] == "no"]

    lines = [f"AI摘要（{checked_date}）："]

    if changed_rows:
        changed_names = "、".join(row["policy_area"] for row in changed_rows)
        lines.append(f"今天检测到 {len(changed_rows)} 个政策来源发生内容变化：{changed_names}。建议先人工打开原文，确认是否涉及认证流程、标签内容、注册费用、测试标准或适用产品范围变化。")
    elif new_rows and not stable_rows:
        lines.append("今天是首次建立监控基准，系统已记录可访问页面的内容指纹。后续再次抓取时，才会判断是否发生规则变动。")
    else:
        lines.append(f"今天未检测到已建档来源的内容变化，{len(stable_rows)} 个来源保持稳定。可以继续按现有UL、FTC、IABFLO和PPE合规方向推进资料整理。")

    if new_rows and stable_rows:
        new_names = "、".join(row["policy_area"] for row in new_rows)
        lines.append(f"新增纳入监控的来源有 {len(new_rows)} 个：{new_names}。这些来源会作为以后判断变化的基准。")

    if failed_rows:
        failed_names = "、".join(row["source_name"] for row in failed_rows)
        lines.append(f"有 {len(failed_rows)} 个来源暂时无法自动抓取：{failed_names}。这类页面通常需要稍后重试或人工打开，不建议绕过网站权限限制。")

    high_priority = [row for row in report_rows if row["优先级"].startswith("高")]
    if high_priority:
        actions = "；".join(
            row["行动建议"].rstrip("。.!！")
            for row in high_priority[:3]
        )
        lines.append(f"今天的优先动作：{actions}。")
    else:
        lines.append("今天的建议动作：继续补齐标签合规资料库，把UL认证标签、普通服装标签、Law Label和FR/PPE标签分别整理成销售可用清单。")

    return "\n\n".join(lines)


def save_daily_policy_report(rows, report_rows, ai_brief):
    report = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "ai_brief": ai_brief,
        "policy_report": report_rows,
        "raw_crawl_rows": rows,
    }
    report_json = json.dumps(report, ensure_ascii=False, indent=2)

    try:
        REPORTS_DIR.mkdir(exist_ok=True)
        report_path = REPORTS_DIR / f"policy_report_{datetime.now().strftime('%Y-%m-%d')}.json"
        report_path.write_text(report_json, encoding="utf-8")
        return report_path, report_json
    except OSError:
        return None, report_json


def safe_get_text(url):
    try:
        return requests.get(url, timeout=8).text
    except requests.RequestException as exc:
        return f"暂时获取失败：{exc}"


def safe_get_json(url):
    try:
        return requests.get(url, timeout=8).json()
    except requests.RequestException:
        return {}


def safe_ticker_close(symbol):
    try:
        data = yf.Ticker(symbol).history(period="1d")
        if data.empty:
            return None
        return round(data["Close"].iloc[0], 2)
    except Exception:
        return None


st.set_page_config(page_title="每日情报系统", layout="wide")

st.title("我的每日情报系统")
st.caption(f"更新时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

col1, col2, col3 = st.columns(3)

with col1:
    st.subheader("天气")
    st.write(safe_get_text("https://wttr.in/London?format=3"))
    st.write(safe_get_text("https://wttr.in/Nantong?format=3"))

with col2:
    st.subheader("汇率")
    usd_data = safe_get_json("https://open.er-api.com/v6/latest/USD")
    gbp_data = safe_get_json("https://open.er-api.com/v6/latest/GBP")

    usd_cny = usd_data.get("rates", {}).get("CNY")
    gbp_cny = gbp_data.get("rates", {}).get("CNY")

    st.metric("USD/CNY", round(usd_cny, 2) if usd_cny else "暂无数据")
    st.metric("GBP/CNY", round(gbp_cny, 2) if gbp_cny else "暂无数据")

with col3:
    st.subheader("股市")
    nasdaq_close = safe_ticker_close("^IXIC")
    spy_close = safe_ticker_close("SPY")

    st.metric("NASDAQ", nasdaq_close if nasdaq_close else "暂无数据")
    st.metric("SPY ETF", spy_close if spy_close else "暂无数据")

st.divider()

st.header("合规情报爬虫")
st.caption("根据贴文最终建议，优先监控 UL、FTC、IABFLO、PPE/OSHA、CPSC 等官方来源。")

source_rows = [
    {
        "source_name": source["source_name"],
        "category": source["category"],
        "policy_area": source["policy_area"],
        "requirement_focus": source["requirement_focus"],
        "url": source["url"],
        "keyword": source["keyword"],
    }
    for source in COMPLIANCE_SOURCES
]
st.dataframe(
    source_rows,
    use_container_width=True,
    hide_index=True,
    column_config={"url": st.column_config.LinkColumn("url")},
)

if "compliance_rows" not in st.session_state:
    st.session_state.compliance_rows = []
if "policy_report_rows" not in st.session_state:
    st.session_state.policy_report_rows = []
if "ai_daily_brief" not in st.session_state:
    st.session_state.ai_daily_brief = ""
if "policy_report_path" not in st.session_state:
    st.session_state.policy_report_path = ""
if "policy_report_json" not in st.session_state:
    st.session_state.policy_report_json = ""

if st.button("立即抓取", type="primary"):
    with st.spinner("正在抓取官方页面..."):
        st.session_state.compliance_rows = crawl_compliance_sources()
        st.session_state.policy_report_rows = build_policy_report(
            st.session_state.compliance_rows
        )
        st.session_state.ai_daily_brief = generate_ai_daily_brief(
            st.session_state.compliance_rows,
            st.session_state.policy_report_rows,
        )
        report_path, report_json = save_daily_policy_report(
            st.session_state.compliance_rows,
            st.session_state.policy_report_rows,
            st.session_state.ai_daily_brief,
        )
        st.session_state.policy_report_path = str(report_path) if report_path else ""
        st.session_state.policy_report_json = report_json

compliance_rows = st.session_state.compliance_rows
policy_report_rows = st.session_state.policy_report_rows
ai_daily_brief = st.session_state.ai_daily_brief

if compliance_rows:
    status_count = {
        "成功": sum(row["status"] == "ok" for row in compliance_rows),
        "失败": sum(row["status"] != "ok" for row in compliance_rows),
        "变化": sum(row["changed_or_not"] == "changed" for row in compliance_rows),
        "新增": sum(row["changed_or_not"] == "new" for row in compliance_rows),
    }

    metric1, metric2, metric3, metric4 = st.columns(4)
    metric1.metric("成功页面", status_count["成功"])
    metric2.metric("失败页面", status_count["失败"])
    metric3.metric("检测到变化", status_count["变化"])
    metric4.metric("首次记录", status_count["新增"])

    st.subheader("AI摘要")
    st.caption("本摘要由本地规则生成，不调用外部模型，也不调用任何图片生成模型。")
    st.info(ai_daily_brief)

    tab_report, tab_raw = st.tabs(["每日政策报告", "原始抓取结果"])

    with tab_report:
        st.dataframe(
            policy_report_rows,
            use_container_width=True,
            hide_index=True,
            column_config={
                "政策/要求": st.column_config.TextColumn("政策/要求", width="large"),
                "行动建议": st.column_config.TextColumn("行动建议", width="large"),
                "来源链接": st.column_config.LinkColumn("来源链接"),
            },
        )

        if st.session_state.policy_report_json:
            report_file = Path(st.session_state.policy_report_path)
            if st.session_state.policy_report_path:
                st.success(f"今日报告已保存：{report_file}")
            else:
                st.warning("今日报告已生成。当前环境未保存到本地文件，但可以直接下载。")
            st.download_button(
                "下载今日政策报告 JSON",
                data=st.session_state.policy_report_json,
                file_name=f"policy_report_{datetime.now().strftime('%Y-%m-%d')}.json",
                mime="application/json",
            )

    with tab_raw:
        st.dataframe(
            compliance_rows,
            use_container_width=True,
            hide_index=True,
            column_config={
                "url": st.column_config.LinkColumn("url"),
                "summary": st.column_config.TextColumn("summary", width="large"),
                "requirement_focus": st.column_config.TextColumn(
                    "requirement_focus",
                    width="large",
                ),
                "business_action": st.column_config.TextColumn(
                    "business_action",
                    width="large",
                ),
            },
        )
else:
    st.info("点击“立即抓取”后，会生成每日政策报告、规则变动判断、AI摘要、页面标题、摘要、关键词命中、检查时间和内容哈希。")
