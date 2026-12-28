import { Brain, Database, FolderKanban, MessagesSquare } from "lucide-react";
import { ChatArchivePanel } from "./ChatArchivePanel";
import { ConnectorsPanel } from "./ConnectorsPanel";
import { MemoryLibraryPanel } from "./MemoryLibraryPanel";
import { ProjectGraphPanel } from "./ProjectGraphPanel";

export type KnowledgeTab = "memory" | "projects" | "chats" | "connectors";

interface KnowledgeHubWorkspaceProps {
  activeTab: KnowledgeTab;
  onTabChange: (tab: KnowledgeTab) => void;
  memoryInitialStatus: "active" | "pending_review";
  memoryInitialSelectedId?: string | null;
  chatArchiveInitialId: string | null;
  onClearInitials: () => void;
  onOpenSourceUrl: (url: string) => void;
  onOpenDate: (date: string) => void;
  onClose: () => void;
}

export function KnowledgeHubWorkspace({
  activeTab,
  onTabChange,
  memoryInitialStatus,
  memoryInitialSelectedId = null,
  chatArchiveInitialId,
  onClearInitials,
  onOpenSourceUrl,
  onOpenDate,
  onClose,
}: KnowledgeHubWorkspaceProps) {
  return (
    <section className="hub-workspace" aria-label="记忆与项目工作台">
      <header className="hub-workspace-bar">
        <div className="hub-workspace-title">
          <strong>记忆与项目</strong>
          <small>统一管理个人记忆、项目关系、AI 对话归档与外部知识源</small>
        </div>
        <div className="hub-segmented-tabs" role="tablist" aria-label="知识模块切换">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "memory"}
            className={activeTab === "memory" ? "active" : ""}
            onClick={() => onTabChange("memory")}
          >
            <Brain size={15} /> 记忆库
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "projects"}
            className={activeTab === "projects" ? "active" : ""}
            onClick={() => onTabChange("projects")}
          >
            <FolderKanban size={15} /> 项目图谱
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "chats"}
            className={activeTab === "chats" ? "active" : ""}
            onClick={() => onTabChange("chats")}
          >
            <MessagesSquare size={15} /> 对话归档
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "connectors"}
            className={activeTab === "connectors" ? "active" : ""}
            onClick={() => onTabChange("connectors")}
          >
            <Database size={15} /> 数据源
          </button>
        </div>
      </header>

      <div className="hub-workspace-body">
        {activeTab === "memory" && (
          <MemoryLibraryPanel
            embedded
            initialStatus={memoryInitialStatus}
            initialSelectedId={memoryInitialSelectedId}
            onClose={onClose}
            onOpenSourceUrl={onOpenSourceUrl}
          />
        )}
        {activeTab === "projects" && (
          <ProjectGraphPanel
            embedded
            onClose={onClose}
            onOpenSourceUrl={onOpenSourceUrl}
            onOpenDate={onOpenDate}
          />
        )}
        {activeTab === "chats" && (
          <ChatArchivePanel
            embedded
            initialRecordId={chatArchiveInitialId}
            onClose={onClose}
            onOpenSourceUrl={onOpenSourceUrl}
            onOpenMemoryQueue={() => {
              onClearInitials();
              onTabChange("memory");
            }}
          />
        )}
        {activeTab === "connectors" && (
          <ConnectorsPanel
            embedded
            onClose={onClose}
            onOpenChatArchive={() => onTabChange("chats")}
          />
        )}
      </div>
    </section>
  );
}
