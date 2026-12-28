import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Brain, CalendarDays, ChevronRight, Cpu, LoaderCircle, Search, Sparkles } from "lucide-react";
import { useAuraDevice } from "../context/AuraDeviceContext";
import { api } from "../lib/api";
import type { SearchResult } from "../types";
import { ModalFrame } from "./ModalFrame";

export interface SearchOverlayProps {
  onClose: () => void;
  onOpen: (result: SearchResult) => void;
}

function formatBadgeLabel(badge?: string): string | null {
  if (!badge) return null;
  if (badge === "ANCHOR") return "关键节点";
  if (badge === "MANUAL") return "手动记录";
  if (badge === "FIRST") return "首次记录";
  return badge;
}

export function SearchOverlay({ onClose, onOpen }: SearchOverlayProps) {
  const device = useAuraDevice();
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [semanticSearching, setSemanticSearching] = useState(false);
  const [searchMode, setSearchMode] = useState<"keyword" | "semantic">("keyword");
  const [semanticSummary, setSemanticSummary] = useState("");
  const [searchError, setSearchError] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const searchEpochRef = useRef(0);

  useEffect(() => inputRef.current?.focus(), []);
  useEffect(() => {
    setSearchError("");
    setSearchMode("keyword");
    setSemanticSummary("");
    const trimmed = query.trim();
    const epoch = ++searchEpochRef.current;
    if (!trimmed) {
      setResults([]);
      setSearching(false);
      return;
    }
    let cancelled = false;
    setSearching(true);
    const timeout = window.setTimeout(async () => {
      if (cancelled || searchEpochRef.current !== epoch) return;
      try {
        const [eventRes, memoryRes, hwRes] = await Promise.allSettled([
          api.search(trimmed),
          typeof api.listMemories === "function" ? api.listMemories(trimmed, undefined, "all") : Promise.resolve([]),
          device.connectionState === "online"
            ? fetch(`${device.hubUrl.replace(/\/+$/, "")}/api/memory/search?q=${encodeURIComponent(trimmed)}&limit=10`, {
                signal: AbortSignal.timeout(2200),
              })
                .then((r) => (r.ok ? r.json() : null))
                .then((data) => (Array.isArray(data?.memories) ? data.memories : []))
            : Promise.resolve([]),
        ]);

        if (cancelled || searchEpochRef.current !== epoch) return;

        const merged: SearchResult[] = [];
        if (eventRes.status === "fulfilled") {
          for (const item of eventRes.value) {
            merged.push({ ...item, kind: item.kind ?? "event" });
          }
        }
        if (memoryRes.status === "fulfilled") {
          for (const mem of memoryRes.value) {
            merged.push({
              id: `memory-${mem.id}`,
              eventId: mem.id,
              memoryId: mem.id,
              kind: "memory",
              date: (mem.updatedAt || mem.createdAt || "").slice(0, 10) || "个人记忆",
              title: mem.title,
              snippet: mem.preview,
              badge: mem.projectName ? `记忆 · ${mem.projectName}` : "个人记忆",
            });
          }
        }
        if (hwRes.status === "fulfilled") {
          for (const item of hwRes.value as Array<Record<string, unknown>>) {
            const id = String(item.id ?? Math.random());
            const title = String(item.title || item.anchored_memory || "硬件记忆").slice(0, 60);
            const snippet = String(item.summary || item.anchored_memory || "").slice(0, 140);
            const created = String(item.created_at || "").slice(0, 10) || "AURA-X5";
            merged.push({
              id: `hw-memory-${id}`,
              eventId: id,
              memoryId: id,
              kind: "hardware_memory",
              date: created,
              title,
              snippet,
              badge: "AURA-X5 记忆",
            });
          }
        }
        setResults(merged);
      } catch (error) {
        if (!cancelled && searchEpochRef.current === epoch) {
          setSearchError(error instanceof Error ? error.message : "搜索暂时不可用");
        }
      } finally {
        if (!cancelled && searchEpochRef.current === epoch) setSearching(false);
      }
    }, 180);
    return () => {
      cancelled = true;
      window.clearTimeout(timeout);
    };
  }, [query, device.connectionState, device.hubUrl]);

  const runSemanticSearch = async () => {
    const trimmed = query.trim();
    if (!trimmed) return;
    const epoch = ++searchEpochRef.current;
    setSearching(false);
    setSemanticSearching(true);
    setSearchError("");
    setSemanticSummary("");
    try {
      const semantic = await api.semanticSearch(trimmed);
      if (searchEpochRef.current === epoch) {
        const mapped = semantic.map((item) => ({ ...item, kind: item.kind ?? "event" }));
        setResults(mapped);
        setSearchMode("semantic");
        setSemanticSummary(
          mapped.length > 0
            ? `AI 语义重排完成：已按语义相关度返回 ${mapped.length} 条最相关记录。`
            : "AI 语义查找完成：未找到与该语义相近的日程或记忆。",
        );
      }
    } catch (error) {
      if (searchEpochRef.current === epoch) {
        setSearchError(error instanceof Error ? error.message : typeof error === "string" ? error : "语义搜索暂不可用");
      }
    } finally {
      if (searchEpochRef.current === epoch) setSemanticSearching(false);
    }
  };

  const eventResults = results.filter((item) => (item.kind ?? "event") === "event");
  const memoryResults = results.filter((item) => item.kind === "memory");
  const hardwareResults = results.filter((item) => item.kind === "hardware_memory");

  const renderGroup = (title: string, icon: React.ReactNode, items: SearchResult[]) => {
    if (items.length === 0) return null;
    return (
      <div className="search-result-group">
        <div className="search-group-heading">
          {icon}
          <span>{title}</span>
          <small>{items.length}</small>
        </div>
        {items.map((result) => {
          const badgeLabel = formatBadgeLabel(result.badge);
          return (
            <button key={result.id} onClick={() => onOpen(result)}>
              <time>{result.date}</time>
              <span>
                <strong>{result.title}</strong>
                <small>{result.snippet}</small>
              </span>
              {badgeLabel && <em>{badgeLabel}</em>}
              <ChevronRight size={16} />
            </button>
          );
        })}
      </div>
    );
  };

  return (
    <ModalFrame onClose={onClose} className="search-modal">
      <div className="command-input">
        <Search size={19} />
        <input
          ref={inputRef}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="搜索日期、日程、个人记忆库或 AURA-X5 硬件记忆…"
        />
        <kbd>Esc</kbd>
      </div>
      <div className="search-body">
        {!query && (
          <div className="search-hint">
            <Sparkles size={24} />
            <p>一处搜索你的全部时间安排、个人记忆库与已连接的 AURA-X5 记忆。</p>
            <span>例如：买咖啡 · 隐私规则 · 项目推进计划</span>
          </div>
        )}
        {query && (
          <div className="search-mode-row">
            <span>
              {searchMode === "semantic"
                ? "当前结果：AI 语义相关度排序"
                : `同时检索时间日历与记忆库${device.connectionState === "online" ? "（含 AURA-X5）" : ""}`}
            </span>
            <button disabled={semanticSearching} onClick={() => void runSemanticSearch()}>
              <Sparkles size={14} /> {semanticSearching ? "语义匹配中…" : "AI 语义查找"}
            </button>
          </div>
        )}
        {semanticSummary && !semanticSearching && !searchError && (
          <div className="search-semantic-banner" role="status">
            <Sparkles size={14} /> {semanticSummary}
          </div>
        )}
        {(searching || semanticSearching) && (
          <div className="loading-row">
            <LoaderCircle className="spin" size={18} />{" "}
            {semanticSearching ? "正在对本地候选摘要做语义排序" : "正在查找日程与记忆…"}
          </div>
        )}
        {searchError && (
          <div className="search-error">
            <AlertTriangle size={15} /> {searchError}
          </div>
        )}
        {!searching && !semanticSearching && query && results.length === 0 && !searchError && (
          <div className="empty-search">没有找到匹配的日程或记忆。可以换个关键词，或尝试 AI 语义查找。</div>
        )}
        <div className="search-results">
          {renderGroup("时间日历", <CalendarDays size={13} />, eventResults)}
          {renderGroup("个人记忆库", <Brain size={13} />, memoryResults)}
          {renderGroup("AURA-X5 硬件记忆", <Cpu size={13} />, hardwareResults)}
        </div>
      </div>
      <footer className="keyboard-footer">
        <span>本地关键词实时检索，不上传任何隐私数据</span>
        <span>Esc 关闭</span>
      </footer>
    </ModalFrame>
  );
}
