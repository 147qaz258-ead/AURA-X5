import { Cpu, Sparkles } from "lucide-react";
import { AgentStudioPanel } from "./AgentStudioPanel";
import { AuraHardwareConsole } from "./AuraHardwareConsole";

export type AgentSubView = "studio" | "console";

interface AgentHubWorkspaceProps {
  activeTab: AgentSubView;
  onTabChange: (tab: AgentSubView) => void;
  onSchedule: () => void;
  onCalendarChanged?: () => Promise<void> | void;
  onClose: () => void;
}

export function AgentHubWorkspace({
  activeTab,
  onTabChange,
  onSchedule,
  onCalendarChanged,
  onClose,
}: AgentHubWorkspaceProps) {
  return (
    <section className="hub-workspace" aria-label="AURA 智能体中心">
      <header className="hub-workspace-bar">
        <div className="hub-workspace-title">
          <strong>AURA 智能体</strong>
          <small>连接 RDK X5 · 持续看屏采集 · 常驻 dsh 决策闭环与直接对话验证</small>
        </div>
        <div className="hub-segmented-tabs" role="tablist" aria-label="智能体模式切换">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "studio"}
            className={activeTab === "studio" ? "active" : ""}
            onClick={() => onTabChange("studio")}
          >
            <Sparkles size={15} /> 常驻大脑与决策闭环
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "console"}
            className={activeTab === "console" ? "active" : ""}
            onClick={() => onTabChange("console")}
          >
            <Cpu size={15} /> 看屏采集与审批通道
          </button>
        </div>
      </header>

      <div className="hub-workspace-body">
        {activeTab === "studio" && <AgentStudioPanel embedded onClose={onClose} />}
        {activeTab === "console" && (
          <AuraHardwareConsole
            embedded
            onClose={onClose}
            onSchedule={onSchedule}
            onCalendarChanged={onCalendarChanged}
          />
        )}
      </div>
    </section>
  );
}
