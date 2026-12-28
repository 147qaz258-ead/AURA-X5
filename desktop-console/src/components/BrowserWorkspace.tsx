import type { FormEvent, RefObject } from "react";
import {
  ArrowLeft,
  ArrowRight,
  CalendarDays,
  Globe,
  LoaderCircle,
  Maximize2,
  Minimize2,
  Plus,
  RefreshCw,
  X,
} from "lucide-react";
import { fullDateLabel } from "../lib/calendar";

export interface BrowserTab {
  id: string;
  label: string;
  url: string;
  title: string;
  loading: boolean;
}

interface BrowserWorkspaceProps {
  visible: boolean;
  expanded: boolean;
  paneWidth: number;
  contextDate: string;
  contextTitle: string;
  tabs: BrowserTab[];
  activeTab: BrowserTab | null;
  address: string;
  viewportRef: RefObject<HTMLDivElement | null>;
  onAddressChange: (value: string) => void;
  onNavigate: () => void;
  onBack: () => void;
  onForward: () => void;
  onReload: () => void;
  onActivate: (id: string) => void;
  onNewTab: () => void;
  onCloseTab: (id: string) => void;
  onToggleExpand: () => void;
  onCloseBrowser: () => void;
}

function tabLabel(tab: BrowserTab): string {
  if (tab.title && tab.title !== "新标签页") return tab.title;
  if (tab.url) {
    try {
      return new URL(tab.url).hostname;
    } catch {
      return tab.url;
    }
  }
  return "新标签页";
}

export function BrowserWorkspace({
  visible,
  expanded,
  paneWidth,
  contextDate,
  contextTitle,
  tabs,
  activeTab,
  address,
  viewportRef,
  onAddressChange,
  onNavigate,
  onBack,
  onForward,
  onReload,
  onActivate,
  onNewTab,
  onCloseTab,
  onToggleExpand,
  onCloseBrowser,
}: BrowserWorkspaceProps) {
  const submitAddress = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    onNavigate();
  };

  return (
    <section
      className={"browser-workspace" + (visible ? "" : " browser-workspace-hidden") + (expanded ? " browser-workspace-expanded" : "")}
      style={expanded ? undefined : { width: `${paneWidth}%`, flexBasis: `${paneWidth}%` }}
      aria-label="内置浏览器"
      aria-hidden={!visible}
    >
      {contextDate && (
        <div className="browser-context-bar">
          <div className="browser-context-date"><CalendarDays size={15} /><span>{fullDateLabel(contextDate)}</span></div>
          {contextTitle && <strong className="browser-context-title" title={contextTitle}>{contextTitle}</strong>}
        </div>
      )}
      <div className="browser-tab-strip">
        <div className="browser-tabs">
          {tabs.map((tab) => (
            <button
              type="button"
              className={"browser-tab" + (tab.id === activeTab?.id ? " active" : "")}
              aria-pressed={tab.id === activeTab?.id}
              key={tab.id}
              onClick={() => onActivate(tab.id)}
              title={tab.url || "新标签页"}
            >
              <Globe size={13} />
              <span className="browser-tab-title">{tabLabel(tab)}</span>
              <span
                className="browser-tab-close"
                role="button"
                aria-label={"关闭" + tabLabel(tab)}
                onClick={(event) => {
                  event.stopPropagation();
                  onCloseTab(tab.id);
                }}
              >
                <X size={12} />
              </span>
            </button>
          ))}
          <button type="button" className="browser-new-tab" onClick={onNewTab} aria-label="新建标签页">
            <Plus size={16} />
          </button>
        </div>
        <div className="browser-window-actions">
          <button
            type="button"
            className="browser-expand"
            onClick={onToggleExpand}
            aria-label={expanded ? "恢复分栏浏览" : "展开浏览器"}
            title={expanded ? "恢复分栏浏览" : "展开浏览器"}
          >
            {expanded ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
            <span>{expanded ? "恢复分栏" : "展开"}</span>
          </button>
          <button type="button" className="browser-return" onClick={onCloseBrowser}>
            返回日历
          </button>
        </div>
      </div>

      <div className="browser-toolbar">
        <button type="button" className="browser-nav-button" onClick={onBack} disabled={!activeTab?.url} aria-label="后退">
          <ArrowLeft size={17} />
        </button>
        <button type="button" className="browser-nav-button" onClick={onForward} disabled={!activeTab?.url} aria-label="前进">
          <ArrowRight size={17} />
        </button>
        <button type="button" className="browser-nav-button" onClick={onReload} disabled={!activeTab?.url} aria-label="刷新">
          {activeTab?.loading ? <LoaderCircle className="spin" size={16} /> : <RefreshCw size={16} />}
        </button>
        <form className="browser-address-form" onSubmit={submitAddress}>
          <Globe size={15} />
          <input
            aria-label="网址或搜索内容"
            value={address}
            onChange={(event) => onAddressChange(event.target.value)}
            placeholder="输入网址或搜索内容"
            spellCheck={false}
            autoComplete="off"
          />
          {address && (
            <button type="button" onClick={() => onAddressChange("")} aria-label="清空地址">
              <X size={14} />
            </button>
          )}
        </form>
      </div>

      <div className="browser-viewport" ref={viewportRef}>
        {!activeTab?.url && (
          <div className="browser-start-page">
            <div className="browser-start-icon"><Globe size={28} /></div>
            <h2>在应用内并排浏览资料</h2>
            <p>在上方地址栏输入网址按回车打开，或从日历事件与机会雷达的资料链接直接跳转，无需离开当前工作区。</p>
            <div className="browser-start-tips">
              <span>支持 HTTP / HTTPS 网页</span>
              <span>可拖动左侧分栏边线自由调整宽度</span>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
