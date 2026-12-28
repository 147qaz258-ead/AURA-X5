import json
from radar_engine.config import Source
from radar_engine.extractor import extract_opportunity
from radar_engine.storage import RadarStore
from radar_engine.structured_events import extract_structured_events


def _source():
    return Source("official-dynamic", "赛事官网", "https://official.example.test/events",
                  kind="html", scope="robotics,competition,hardware",
                  region="China", trust_level="official")


def test_next_data_hydration_extracts_full_event_and_persists_dates(tmp_path):
    payload = {"props":{"pageProps":{"events":[{
        "eventId":"robot-2027-01",
        "title":"2027年机器人挑战赛",
        "alternateName":["机器人挑战赛2027","Robot Challenge 2027"],
        "description":"面向机器人开发者的全国赛事",
        "startDate":"2027-02-01T09:30:00+08:00",
        "endDate":"2027-02-03T18:00:00+08:00",
        "registrationStart":"2026-12-01",
        "registrationDeadline":"2027-01-20",
        "submissionDeadline":"2027-01-25",
        "resultDate":"2027-02-10",
        "organizer":{"name":"某机器人协会"},
        "location":{"name":"深圳市"},
        "eventAttendanceMode":"OfflineEventAttendanceMode",
        "track":"嵌入式赛道",
        "division":"华南赛区",
        "registrationUrl":"https://official.example.test/register"
    }]}}}
    html = '<html><head><title>赛事中心</title></head><body><script id="__NEXT_DATA__" type="application/json">' + json.dumps(payload,ensure_ascii=False) + '</script></body></html>'
    documents = extract_structured_events("official-dynamic","https://official.example.test/events",html)
    assert len(documents) == 1
    doc = documents[0]
    assert doc.metadata["method"] == "hydration_json"
    assert doc.metadata["structured_event"]["registration_url"] == "https://official.example.test/register"
    assert "报名截止：2027-01-20" in doc.text
    candidate = extract_opportunity(doc,_source())
    assert candidate is not None
    assert candidate["start_date"] == "2027-02-01"
    assert candidate["event_end_date"] == "2027-02-03"
    assert candidate["date_precision"] == "minute"
    assert candidate["event_timezone"] == "+08:00"
    assert candidate["edition"] == "2027"
    assert candidate["track"] == "嵌入式赛道"
    assert candidate["sub_event"] == "华南赛区"
    assert "Robot Challenge 2027" in candidate["aliases"]
    store = RadarStore(tmp_path / "dynamic.sqlite")
    store.upsert_source(_source())
    discovery = store.upsert_discovery(doc)
    opportunity_id = store.upsert_opportunity(discovery,_source().id,doc.url,candidate)
    stored = store.get_opportunity(opportunity_id)
    assert stored["start_date"] == "2027-02-01"
    assert stored["event_end_date"] == "2027-02-03"
    assert stored["event_start_at"] == "2027-02-01T09:30:00+08:00"
    assert stored["date_precision"] == "minute"
    assert stored["edition"] == "2027"
    assert stored["track"] == "嵌入式赛道"
    assert stored["registration_url"] == "https://official.example.test/register"
    assert stored["aliases"]


def test_public_initial_state_json_and_unrelated_json_are_handled():
    state = {"competitions":[
        {"id":"c1","competitionName":"2027 OpenHarmony移植挑战赛",
         "registrationEnd":"2027-03-01","eventStart":"2027-03-15",
         "organizer":"开放原子开源基金会",
         "registrationUrl":"https://open.example.test/apply"},
        {"id":"not-event","title":"网站首页配置","theme":"dark"}
    ]}
    html = '<script>window.__INITIAL_STATE__ = ' + json.dumps(state,ensure_ascii=False) + ';</script>'
    docs = extract_structured_events("open","https://open.example.test/events",html)
    assert len(docs) == 1
    assert docs[0].title == "2027 OpenHarmony移植挑战赛"
    assert docs[0].metadata["structured_event"]["registration_url"].endswith("/apply")


def test_jsonld_still_extracts_and_deduplicates_events():
    event = {"@type":"Event","@id":"https://example.test/e1","name":"2027机器人挑战赛",
             "startDate":"2027-02-01","endDate":"2027-02-02",
             "description":"报名截止：2027-01-20"}
    html = '<script type="application/ld+json">' + json.dumps({"@graph":[event,event]}) + '</script>'
    docs = extract_structured_events("s","https://example.test/events",html)
    assert len(docs) == 1
    assert docs[0].metadata["structured_event"]["event_end"] == "2027-02-02"


def test_openatom_timeline_stages_merge_into_one_competition():
    payload = {"timeline": [
        {"id": "stage-1", "competitionId": "competition-1", "title": "报名开始", "startDate": "2026-05-15"},
        {"id": "stage-2", "competitionId": "competition-1", "title": "资格审查开始", "startDate": "2026-05-15"},
        {"id": "stage-3", "competitionId": "competition-1", "title": "提交作品开始", "startDate": "2026-06-01"},
        {"id": "stage-4", "competitionId": "competition-1", "title": "资格审查结束", "startDate": "2026-07-28"},
        {"id": "stage-5", "competitionId": "competition-1", "title": "报名截止", "startDate": "2026-07-28"},
        {"id": "stage-6", "competitionId": "competition-1", "title": "提交作品结束", "startDate": "2026-07-30"},
        {"id": "section-1", "competitionId": "competition-1", "title": "介绍", "content": "赛事介绍"},
        {"id": "section-2", "competitionId": "competition-1", "title": "作品提交", "content": "作品提交说明"},
    ]}
    title = "第四届开放原子大赛操作系统专项赛暨中国研究生操作系统开源创新大赛-开放原子大赛"
    html = (
        "<html><head><title>" + title + "</title></head><body>"
        "<script>window.__INITIAL_STATE__ = " + json.dumps(payload, ensure_ascii=False) + ";</script>"
        "</body></html>"
    )
    docs = extract_structured_events("openatom-os", "https://competition.openatom.tech/competitionInfo?id=competition-1", html)
    assert len(docs) == 1
    doc = docs[0]
    assert doc.title == title
    assert doc.metadata["method"] == "hydration_timeline"
    structured = doc.metadata["structured_event"]
    assert structured["registration_start"] == "2026-05-15"
    assert structured["registration_deadline"] == "2026-07-28"
    assert structured["submission_deadline"] == "2026-07-30"
    assert "资格审查开始" not in doc.text
    candidate = extract_opportunity(doc, _source())
    assert candidate is not None
    assert candidate["registration_start"] == "2026-05-15"
    assert candidate["deadline"] == "2026-07-28"
    assert candidate["submission_deadline"] == "2026-07-30"
    assert candidate["title"] == "第四届开放原子大赛操作系统专项赛暨中国研究生操作系统开源创新大赛"
