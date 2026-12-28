"""Isolated Edge smoke test. All web responses and Native Messaging calls are fixtures."""

from playwright.sync_api import sync_playwright
from pathlib import Path
import tempfile, subprocess, os, struct, json, hashlib, sys, base64

picture = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
picture_redir = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")

extension = str(Path(__file__).resolve().parents[1] / "browser-extension")
with tempfile.TemporaryDirectory() as temp, sync_playwright() as p:
    ctx = p.chromium.launch_persistent_context(
        temp,
        channel="msedge",
        headless=True,
        args=[
            "--disable-extensions-except=" + extension,
            "--load-extension=" + extension,
            "--disable-background-networking",
            "--no-first-run",
            "--host-resolver-rules=MAP * ~NOTFOUND",
        ],
    )
    try:
        w = (
            ctx.service_workers[0]
            if ctx.service_workers
            else ctx.wait_for_event("serviceworker", timeout=10000)
        )
        print(w.url, flush=True)

        def route(r):
            print(r.request.url.split("?")[0][:60], flush=True)
            if r.request.url.startswith("https://chatgpt.com/backend-api/estuary/content"):
                return r.fulfill(
                    status=302,
                    headers={"Location": "https://files.oaiusercontent.com/redir-sample.png?temp=private"},
                    body=b"",
                )
            if r.request.url.startswith("https://files.oaiusercontent.com/redir-sample.png"):
                return r.fulfill(
                    body=picture_redir,
                    content_type="image/png",
                    headers={"Access-Control-Allow-Origin": "*"},
                )
            if r.request.url.startswith("https://chatgpt.com/files/sample.png"):
                return r.fulfill(body=picture, content_type="image/png")
            if r.request.url.startswith("https://chatgpt.com/files/"):
                return r.fulfill(
                    body=b"raw_attachment", content_type="application/octet-stream"
                )
            if r.request.url.startswith("https://chatgpt.com/"):
                return r.fulfill(
                    content_type="text/html; charset=utf-8",
                    body='<html><title>test</title><button aria-label="打开个人资料菜单"></button><nav><a href="/c/mock-a">A</a><a href="/c/mock-b">B</a></nav><div data-turn-key="q"><div data-user-message-bubble>Question</div><div data-chatgpt-assistant-response data-content-search-unit-key="q:2:assistant">Answer<img src="data:image/svg+xml,%3Csvg%3E"><img data-file-id="file-1" data-src="/files/sample.png?temp=private"><picture><source srcset="/backend-api/estuary/content?id=file_redir1 1600w"><img src="/backend-api/estuary/content?id=file_redir1" alt="redir-pic"></picture><a download="tool.zip" href="/files/abc?temp=private">file</a></div></div></html>',
                )
            r.abort()

        ctx.route("**/*", route)
        w.evaluate(
            """(redirB64) => {
    globalThis.requests=[]; globalThis.events=[]; const orig=tell; tell=async(...args)=>{events.push(["tab",...args.slice(0,2)]);return orig(...args)};
    const origFetch=globalThis.fetch.bind(globalThis);
    globalThis.fetch=async(url, init)=>{
      const href=String(url);
      if(href.startsWith("https://chatgpt.com/backend-api/estuary/content")){
        const raw=Uint8Array.from(atob(redirB64), c=>c.charCodeAt(0));
        const res=new Response(raw, {status:200, headers:{"content-type":"image/png","content-length":String(raw.length)}});
        Object.defineProperty(res, "url", {value:"https://files.oaiusercontent.com/redir-sample.png?temp=private"});
        return res;
      }
      return origFetch(url, init);
    };
    chrome.runtime.connectNative=()=>{
      let respond;
      return {onMessage:{addListener:fn=>{respond=fn}},onDisconnect:{addListener:()=>{}},disconnect:()=>{},postMessage:req=>{
      if(JSON.stringify(req).includes("temp=private"))throw Error("signed URL leaked");
      requests.push(req);events.push([req.type,req.job?.state,req.capture?.externalId,req.request?.op,req.request?.data]);
      queueMicrotask(()=>respond({requestId:req.requestId,ok:true,protocolVersion:2,data:{state:req.job?.state,record:{id:"fake",title:"test",itemCount:2},saved:req.request?.op==="write"}}));}};
    };
  }""",
            base64.b64encode(picture_redir).decode("ascii"),
        )
        tab = ctx.new_page()
        tab.goto("https://chatgpt.com/c/mock-a")
        tab.wait_for_timeout(550)
        tab_id = w.evaluate(
            "async()=> (await chrome.tabs.query({url:'https://chatgpt.com/*'}))[0].id"
        )
        info = w.evaluate("async tab=>await tell(tab,'identify')", tab_id)
        assert info == {"identity": "", "provider":"chatgpt"}
        print("Generic profile label did not bind an account", flush=True)
        w.evaluate(
            "async tab=>await control({action:'start',tab,account:'demo'})", tab_id
        )
        paused = False
        for i in range(75):
            tab.wait_for_timeout(800)
            status = w.evaluate("async()=>await control({action:'status'})")
            if not paused and status and status["done"] == 1 and status["state"] == "running":
                w.evaluate("async()=>await control({action:'pause'})")
                for _ in range(30):
                    tab.wait_for_timeout(200)
                    if not w.evaluate("running"):
                        break
                saved = w.evaluate("async()=>await control({action:'status'})")
                assert saved["state"] == "paused" and saved["done"] == 1
                paused = True
                w.evaluate("async tab=>await control({action:'resume',tab,account:'demo'})", tab_id)
                continue
            if status and status["state"] != "running":
                break
        print(status, flush=True)
        events = w.evaluate("events")
        print("Sync resumed and completed. Native requests:",len(events),flush=True)
        assert (
            paused
            and status["done"] == 2
            and status["failed"] == 0
            and len(
                [
                    e
                    for e in events
                    if e[0] == "asset_chunk"
                    and e[3] == "write"
                    and e[4] == "cmF3X2F0dGFjaG1lbnQ="
                ]
            )
            == 2
        )
        writes = [base64.b64decode(e[4]) for e in events if e[0]=="asset_chunk" and e[3]=="write"]
        assert len(writes) == 6 and writes.count(picture) == 2 and writes.count(picture_redir) == 2
        if "--native" in sys.argv:
            # Replay only our fixture requests through the production wire protocol.
            binary = os.environ.get("AURA_TEST_NATIVE_HOST") or (
                Path(extension).parent / "src-tauri/target/debug/aura-native-host.exe"
            )
            with tempfile.TemporaryDirectory() as root:
                host = subprocess.Popen(
                    [str(binary)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    env={**os.environ, "PERSONAL_TIMELINE_DATA_DIR": root},
                )
                try:
                    for request in w.evaluate("requests"):
                        if request["type"] == "asset_chunk":
                            request["request"]["record"] = record
                        body = json.dumps(request).encode()
                        host.stdin.write(struct.pack("<I", len(body)) + body)
                        host.stdin.flush()
                        size = struct.unpack("<I", host.stdout.read(4))[0]
                        result = json.loads(host.stdout.read(size))
                        assert (
                            result["ok"] and request["requestId"] == result["requestId"]
                        ), result
                        if request["type"] == "archive_batch":
                            record = result["data"]["record"]["id"]
                            assert result["data"]["record"]["itemCount"] == 2
                        if (
                            request["type"] == "asset_chunk"
                            and request["request"]["op"] == "write"
                        ):
                            assert (
                                result["data"]["hash"]
                                == hashlib.sha256(base64.b64decode(request["request"]["data"])).hexdigest()
                            )
                    chunks = list((Path(root) / "archive-assets").glob("*/0"))
                    assert (
                        len(chunks) == 3
                        and all(b"raw_attachment" not in c.read_bytes() and picture not in c.read_bytes() and picture_redir not in c.read_bytes() for c in chunks)
                    )
                    assert (
                        not (Path(root) / "timeline.db")
                        .read_bytes()
                        .startswith(b"SQLite format")
                    )
                    print(
                        "Native host V2 replay passed, encrypted database and deduplicated attachment verified"
                    )
                finally:
                    host.stdin.close()
                    host.wait(timeout=10)
    finally:
        ctx.close()
