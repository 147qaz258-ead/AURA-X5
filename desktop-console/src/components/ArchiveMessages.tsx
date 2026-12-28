import { useEffect, useMemo, useState } from "react";
import type { ArchiveAsset, SourceRecordDetail } from "../types";
import { api } from "../lib/api";

const labels: Record<string, string> = {
  complete: "已核对",
  observed: "已遍历",
  partial: "部分",
  na: "无",
  unknown: "未核实",
  failed: "失败",
};
const chunkSize = 384 * 1024;
function Asset({ asset, onChange }: { asset: ArchiveAsset; onChange: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState("");
  useEffect(
    () => () => {
      if (preview) URL.revokeObjectURL(preview);
    },
    [preview],
  );
  const work = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "附件操作失败");
    } finally {
      setBusy(false);
    }
  };
  const read = async (show: boolean) => {
    const parts: Uint8Array<ArrayBuffer>[] = [];
    for (let index = 0; ; index++) {
      const result = await api.archiveAsset({ op: "read", id: asset.id, index });
      if (result.data == null || result.hash !== asset.hash) throw Error("文件校验失败");
      parts.push(Uint8Array.from(atob(result.data), (c) => c.charCodeAt(0)));
      if (result.last) break;
    }
    const blob = new Blob(parts, {
      type:
        show && /^image\/(png|jpeg|webp|gif|avif|bmp)/.test(asset.mime)
          ? asset.mime
          : "application/octet-stream",
    });
    const digest = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
    if (Array.from(new Uint8Array(digest), (x) => x.toString(16).padStart(2, "0")).join("") !== asset.hash)
      throw Error("文件校验失败");
    const url = URL.createObjectURL(blob);
    if (show) {
      setPreview(url);
      return;
    }
    const link = document.createElement("a");
    link.download = asset.name;
    link.href = url;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  };
  const upload = async (file: File) => {
    if (!window.confirm("将 " + file.name + " 关联为「" + asset.name + "」的原件？请确认内容和来源。"))
      return;
    const transfer = crypto.randomUUID();
    for (let index = 0; index === 0 || index * chunkSize < file.size; index++) {
      const bytes = new Uint8Array(
        await file.slice(index * chunkSize, (index + 1) * chunkSize).arrayBuffer(),
      );
      let raw = "";
      for (let p = 0; p < bytes.length; p += 8192) raw += String.fromCharCode(...bytes.subarray(p, p + 8192));
      await api.archiveAsset({
        op: "write",
        transfer,
        mime: file.type,
        index,
        id: asset.id,
        data: btoa(raw),
        size: file.size,
        last: (index + 1) * chunkSize >= file.size,
      });
    }
    onChange();
  };
  return (
    <div className="archive-asset">
      <span title={asset.hash ?? undefined}>
        {asset.name} ·{" "}
        {asset.hash ? ((asset.bytes || 0) / 1024).toFixed(1) + " KB" : asset.reason || "待补齐"}
      </span>
      {asset.hash ? (
        <>
          {asset.kind === "image" && (
            <button disabled={busy} onClick={() => (preview ? setPreview("") : void work(() => read(true)))}>
              {preview ? "收起" : "预览"}
            </button>
          )}
          <button disabled={busy} onClick={() => void work(() => read(false))}>
            另存为
          </button>
        </>
      ) : (
        <label>
          补齐原件
          <input
            disabled={busy}
            type="file"
            onChange={(e) => {
              const file = e.currentTarget.files?.[0];
              if (file) void work(() => upload(file));
              e.currentTarget.value = "";
            }}
          />
        </label>
      )}
      {preview && <img src={preview} alt={asset.name} />}
      {busy && <small>处理中…</small>}
      {error && <small role="alert">{error}</small>}
    </div>
  );
}

export function ArchiveMessages({ detail, onChange }: { detail: SourceRecordDetail; onChange: () => void }) {
  const { archive, items, record } = detail;
  const [selection, setSelection] = useState("main");
  const { leaves, parents, ordinals } = useMemo(() => {
    const parents = new Map<string, string>();
    const ordinals = new Map(items.map((i) => [i.externalId, i.ordinal + 1]));
    for (const [id, edge] of Object.entries(archive?.edges ?? {}))
      if (edge.parent) parents.set(id, edge.parent);
    const nonLeaves = new Set(parents.values());
    return { parents, ordinals, leaves: items.filter((item) => !nonLeaves.has(item.externalId)) };
  }, [items, archive]);
  const path = new Set<string>();
  for (let key: string | undefined = selection; key && !path.has(key); key = parents.get(key)) path.add(key);
  const visible = items.filter(
    (item) =>
      selection === "all" ||
      (selection === "main" ? archive?.edges[item.externalId]?.active !== false : path.has(item.externalId)),
  );
  return (
    <>
      {archive && (
        <div className="archive-coverage">
          {Object.entries({ body: "正文", branches: "分支", images: "图片", files: "附件" }).map(
            ([key, label]) => (
              <span key={key}>
                {label} · {labels[archive.coverage[key]] || "未核实"}
              </span>
            ),
          )}
          {visible.length > 0 && visible.every((item) => !item.sourceTimestamp) && (
            <span>来源未提供发送时间，按消息序号显示</span>
          )}
          {Object.keys(archive.edges).length > 0 && (
            <select
              aria-label="切换回答分支"
              value={selection}
              onChange={(e) => setSelection(e.target.value)}
            >
              <option value="main">主分支</option>
              <option value="all">全部节点和父子关系</option>
              {leaves.map((m, i) => (
                <option key={m.id} value={m.externalId}>
                  分支 {i + 1} · #{m.ordinal + 1} {m.content.slice(0, 32)}
                </option>
              ))}
            </select>
          )}
        </div>
      )}
      <div className="chat-archive-messages" key={selection}>
        {visible.map((item) => {
          const parent = parents.get(item.externalId);
          const versions = archive?.versions[item.externalId] || [];
          return (
            <article key={item.id} className={"chat-archive-message " + item.role}>
              <div className="chat-archive-message-meta">
                <strong>{item.role === "user" ? "用户" : record.provider.toUpperCase()}</strong>
                <span>
                  #{item.ordinal + 1}
                  {selection === "all" && parent && " ← #" + (ordinals.get(parent) ?? "?")}
                </span>
                {item.sourceTimestamp && <time>{new Date(item.sourceTimestamp).toLocaleString()}</time>}
              </div>
              <pre>{item.content}</pre>
              {versions.length > 0 && (
                <details>
                  <summary>其他版本 · {versions.length}</summary>
                  {versions.map((v, i) => (
                    <pre key={i}>
                      {new Date(v.at).toLocaleString()}
                      {"\n"}
                      {v.content}
                    </pre>
                  ))}
                </details>
              )}
              {archive?.assets[item.externalId]?.map((asset) => (
                <Asset key={asset.id} asset={asset} onChange={onChange} />
              ))}
            </article>
          );
        })}
      </div>
    </>
  );
}
