from radar_engine.config import Source
from radar_engine.extractor import extract_opportunity
from radar_engine.models import FetchedDocument
from radar_engine.storage import RadarStore


def _event(source_id, url, title, alias, year):
    structured = {
        "title": title,
        "organizer": "机器人协会",
        "event_start": f"{year}-03-01",
        "date_precision": "day",
        "identifier": url,
        "aliases": [alias],
        "structured_method": "jsonld",
    }
    return FetchedDocument(source_id,url,title,
        f"{title} 机器人协会主办，报名截止：{year}-02-01",
        f"{title} 机器人协会主办。报名截止：{year}-02-01。",
        metadata={"structured_event":structured,"evidence_url":url})


def test_alias_identity_merges_same_edition_across_sources_but_not_new_edition(tmp_path):
    store = RadarStore(tmp_path / "aliases.sqlite")
    sources = [
        Source("official-cn","中文官网","https://cn.example.test",kind="html",scope="robotics",trust_level="official"),
        Source("official-en","English site","https://en.example.test",kind="html",scope="robotics",trust_level="official"),
    ]
    for source in sources:
        store.upsert_source(source)

    first = _event(sources[0].id,"https://cn.example.test/2027","2027年机器人挑战赛","Robot Challenge 2027","2027")
    candidate_a = extract_opportunity(first,sources[0])
    did_a = store.upsert_discovery(first)
    id_a = store.upsert_opportunity(did_a,sources[0].id,first.url,candidate_a)

    second = _event(sources[1].id,"https://en.example.test/2027","Robot Challenge 2027","2027年机器人挑战赛","2027")
    candidate_b = extract_opportunity(second,sources[1])
    did_b = store.upsert_discovery(second)
    id_b = store.upsert_opportunity(did_b,sources[1].id,second.url,candidate_b)
    assert id_b == id_a
    assert len(store.list_opportunities()) == 1
    merged = store.get_opportunity(id_a)
    assert len(merged["sources"]) == 2
    assert "2027年机器人挑战赛" in merged["aliases"]

    next_edition = _event(sources[1].id,"https://en.example.test/2028","Robot Challenge 2028","2027年机器人挑战赛","2028")
    candidate_c = extract_opportunity(next_edition,sources[1])
    did_c = store.upsert_discovery(next_edition)
    id_c = store.upsert_opportunity(did_c,sources[1].id,next_edition.url,candidate_c)
    assert id_c != id_a
    assert len(store.list_opportunities()) == 2
