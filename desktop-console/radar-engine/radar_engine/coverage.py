"""V3 coverage plan. Coverage configuration is not measured discovery recall."""
from datetime import date, datetime, timedelta, timezone

CHINA_TZ = timezone(timedelta(hours=8))
import re

REGIONS = ("北京","天津","河北","山西","内蒙古","辽宁","吉林","黑龙江","上海","江苏","浙江","安徽","福建","江西","山东","河南","湖北","湖南","广东","广西","海南","重庆","四川","贵州","云南","西藏","陕西","甘肃","青海","宁夏","新疆","香港","澳门","台湾")
TOPICS = {
    "ai": {
        "name": "人工智能",
        "query": "(大模型 OR Agent OR 多模态 OR AI4S) (挑战赛 OR 竞赛 OR 招募)",
        "source_id": "discover-cn-ai"
    },
    "robot": {
        "name": "机器人",
        "query": "(机器人 OR 具身智能 OR 人形机器人) (竞赛 OR 挑战赛 OR 招募)",
        "source_id": "discover-cn-robot"
    },
    "open-source": {
        "name": "开源技术",
        "query": "(OpenHarmony OR AtomGit OR Gitee OR OpenLET OR 开源) (贡献 OR 移植 OR 赛事 OR 招募)",
        "source_id": "v3-cn-open-source"
    },
    "hardware": {
        "name": "硬件开发",
        "query": "(嵌入式 OR 芯片 OR 物联网 OR 传感器 OR 电子设计) (竞赛 OR 挑战赛 OR 征集)",
        "source_id": "v3-cn-hardware"
    },
    "software": {
        "name": "软件开发",
        "query": "(编程 OR 软件工程 OR 操作系统 OR 应用开发) (大赛 OR 竞赛 OR 开发者挑战)",
        "source_id": "v3-cn-software"
    },
    "hackathon": {
        "name": "黑客松",
        "query": "(黑客松 OR hackathon OR 企业命题 OR 社区共创) (报名 OR 招募 OR 挑战)",
        "source_id": "v3-cn-hackathon"
    },
    "startup": {
        "name": "创新创业",
        "query": "(科技创新 OR 创新创业 OR OPC OR 硬科技) (大赛 OR 路演 OR 项目征集)",
        "source_id": "v3-cn-startup"
    },
    "design": {
        "name": "工业设计",
        "query": "(工业设计 OR 机械设计 OR 产品设计 OR 3D打印) (竞赛 OR 大赛 OR 征集)",
        "source_id": "v3-cn-design"
    },
    "expo": {
        "name": "展览展示",
        "query": "(科技展会 OR 机器人展 OR 硬件展示 OR Demo Day) (参展 OR 展位 OR 招募)",
        "source_id": "discover-cn-expo"
    },
    "industry": {
        "name": "产业交流",
        "query": "(开发者大会 OR 技术论坛 OR 产业大会 OR 企业开放日) (机器人 OR AI OR 硬件 OR 开源)",
        "source_id": "discover-cn-industry"
    },
    "incubation": {
        "name": "孵化扶持",
        "query": "(硬科技 OR 科创 OR 创业) (孵化 OR 训练营 OR 资金扶持 OR 项目招募)",
        "source_id": "discover-cn-incubation"
    },
    "career": {
        "name": "职业发展",
        "query": "(机器人 OR 人工智能 OR 嵌入式 OR 开源) (实习 OR 人才招募 OR 直通面试 OR 技术合作)",
        "source_id": "discover-cn-career"
    }
}
SLOTS = 5
REGION_QUERY = re.compile(r"\{coverage_region:([0-4])\}")

def regional_query(day, slot):
    # A rolling 7-day window covers 34 regions, with one repeated region.
    # Rotate the technical topic every seven days; never infer actual event venue.
    index = (day.toordinal() * SLOTS + slot) % len(REGIONS)
    topic = tuple(TOPICS)[(day.toordinal() // 7 + slot) % len(TOPICS)]
    return REGIONS[index], topic, REGIONS[index] + " " + TOPICS[topic]["query"]

def expand_search_query(query, day=None):
    day = day or datetime.now(CHINA_TZ).date()
    match = REGION_QUERY.fullmatch(query)
    if match:
        return regional_query(day, int(match.group(1)))[2]
    return query.replace("{year}", str(day.year)).replace("{next_year}", str(day.year + 1))

def query_context(source, started_at):
    """Freeze query and its region at scan start; never derive event location."""
    query = source.search_query
    if source.kind not in {"search", "social"} or not query:
        return {"executed_query":"","query_region":"","query_topic":""}
    day = datetime.fromisoformat(started_at.replace("Z","+00:00")).astimezone(CHINA_TZ).date()
    match = REGION_QUERY.fullmatch(query)
    if match:
        region, topic, actual = regional_query(day, int(match.group(1)))
    else:
        region, topic, actual = "", "", expand_search_query(query, day)
    return {"executed_query":actual,"query_region":region,"query_topic":topic}


def actual_coverage(attempts):
    regional = [row for row in attempts if row.get("query_region") in REGIONS]
    attempted = {row["query_region"] for row in regional}
    successful = {row["query_region"] for row in regional if row["status"] == "ok" and row["document_count"] > 0}
    return {"attempted_regions":sorted(attempted),"successful_regions":sorted(successful),
            "unattempted_regions":[r for r in REGIONS if r not in attempted],
            "regions_without_success":[r for r in REGIONS if r not in successful],
            "regional_attempt_count":len(regional),
            "regional_no_results":sum(row["status"]=="no_results" for row in regional),
            "regional_failed_or_blocked":sum(row["status"] in {"failed","blocked_or_failed"} for row in regional),
            "ecosystem_attempts":[row for row in attempts if row["source_id"].startswith("v3-eco-")],
            "note":"Actual query attempts and successful nonempty responses, not event recall or complete geographic coverage."}


def coverage_report(sources, status_rows, day=None):
    day = day or datetime.now(CHINA_TZ).date()
    enabled = {s.id:s for s in sources if s.enabled}
    statuses = {row["id"]:row for row in status_rows}
    def state(sid):
        row = statuses.get(sid, {})
        return {"configured": sid in enabled, "last_status": row.get("last_status", "never"),
                "last_scanned_at": row.get("last_scanned_at")}
    topics = []
    for key, info in TOPICS.items():
        ids = [info["source_id"], "wechat-cn-"+key, "xhs-cn-"+key]
        topics.append({"id":key,"name":info["name"],"channels":{sid:state(sid) for sid in ids}})
    planned = set()
    for offset in range(7):
        from datetime import timedelta
        for slot in range(SLOTS):
            if "v3-region-"+str(slot) in enabled:
                planned.add(regional_query(day + timedelta(days=offset), slot)[0])
    network_ids = ("university", "government", "park", "media", "association", "startup")
    return {"as_of":day.isoformat(),"configured_regions":list(REGIONS),
            "source_network": {key: state("v3-network-" + key) for key in network_ids},
            "planned_next_7_days":sorted(planned),"missing_planned_regions":[r for r in REGIONS if r not in planned],
            "region_slots":[{"source_id":"v3-region-"+str(slot),"region":regional_query(day,slot)[0],
                            "topic":regional_query(day,slot)[1],**state("v3-region-"+str(slot))} for slot in range(SLOTS)],
            "topics":topics,"configured_topic_count":sum(t["channels"][TOPICS[t["id"]]["source_id"]]["configured"] for t in topics),
            "note":"Configured/last source status only; not actual per-region coverage, successful discovery or recall."}
