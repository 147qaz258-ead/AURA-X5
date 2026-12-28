import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Compass,
  Cpu,
  HardDrive,
  Keyboard,
  LoaderCircle,
  Monitor,
  RefreshCw,
  RotateCcw,
  Save,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import { humanizeError } from "../lib/errorTranslator";
import { isDesktopNative } from "../lib/runtime";
import type { AppSettings, ProviderInput, TimelineEvent, UpdateStatus } from "../types";
import { ModalFrame } from "./ModalFrame";
import { SettingToggle } from "./SettingToggle";

export interface SettingsOverlayProps {
  settings: AppSettings;
  initialTab?: "privacy" | "ai" | "display" | "data" | "update";
  onClose: () => void;
  onSave: (settings: AppSettings) => void;
  onDataChanged: () => void;
  onReplayOnboarding?: () => void;
  onOpenDeviceWizard?: () => void;
}

const FRIENDLY_PRIVACY_RULE_LABELS: Record<string, { title: string; desc: string }> = {
  password: {
    title: "密码管理器保护",
    desc: "自动跳过常见密码管理软件窗口，不进行截屏记录",
  },
  payment: {
    title: "网银与支付页面保护",
    desc: "遇到银行、付款、支付相关窗口自动跳过记录",
  },
  private: {
    title: "浏览器无痕 / 隐私窗口保护",
    desc: "自动跳过各类浏览器的无痕与隐私浏览窗口",
  },
};

export function SettingsOverlay({
  settings,
  initialTab = "privacy",
  onClose,
  onSave,
  onDataChanged,
  onReplayOnboarding,
  onOpenDeviceWizard,
}: SettingsOverlayProps) {
  const [draft, setDraft] = useState(() => structuredClone(settings));
  const [tab, setTab] = useState<"privacy" | "ai" | "display" | "data" | "update">(initialTab);
  const [apiKey, setApiKey] = useState("");
  const [deletedEvents, setDeletedEvents] = useState<TimelineEvent[] | null>(null);
  const [updateStatus, setUpdateStatus] = useState<UpdateStatus | null>(null);
  const [updateLoading, setUpdateLoading] = useState(false);
  const [updateStarting, setUpdateStarting] = useState(false);
  const [updateError, setUpdateError] = useState<string | null>(null);
  const desktopNative = isDesktopNative();

  const checkUpdates = useCallback(async () => {
    setUpdateLoading(true);
    setUpdateError(null);
    try {
      setUpdateStatus(await api.getUpdateStatus());
    } catch (error) {
      setUpdateError(humanizeError(error, { action: "检查更新" }));
    } finally {
      setUpdateLoading(false);
    }
  }, []);

  useEffect(() => {
    if (tab === "update") void checkUpdates();
  }, [tab, checkUpdates]);

  useEffect(() => {
    if (tab !== "update" || updateStatus?.updateState?.status !== "running") return;
    let cancelled = false;
    let timer: number;
    const poll = async () => {
      await checkUpdates();
      if (!cancelled) timer = window.setTimeout(() => void poll(), 1500);
    };
    timer = window.setTimeout(() => void poll(), 1500);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [tab, updateStatus?.updateState?.status, checkUpdates]);

  const startUpdate = async () => {
    setUpdateStarting(true);
    setUpdateError(null);
    try {
      const message = await api.startUpdate();
      setUpdateStatus((current) =>
        current
          ? {
              ...current,
              updateAvailable: false,
              updateState: { status: "running", phase: "starting", message },
              message,
            }
          : current,
      );
    } catch (error) {
      setUpdateError(humanizeError(error, { action: "启动更新" }));
    } finally {
      setUpdateStarting(false);
    }
  };

  const save = async () => {
    if (apiKey) {
      const input: ProviderInput = {
        kind: draft.provider.kind,
        baseUrl: draft.provider.baseUrl,
        model: draft.provider.model,
        apiKey,
      };
      await api.saveProvider(input);
      draft.provider.hasApiKey = true;
    }
    onSave({ ...draft, captureAllMonitors: false });
  };

  const tabTitle =
    tab === "privacy"
      ? "隐私与采集"
      : tab === "ai"
        ? "AI 模型"
        : tab === "display"
          ? "应用与交互"
          : tab === "data"
            ? "数据管理"
            : "软件更新";

  return (
    <ModalFrame onClose={onClose} className="settings-modal">
      <aside className="settings-nav">
        <header>
          <div className="brand-mark">AURA</div>
          <h2>设置</h2>
        </header>
        <nav>
          <button type="button" className={tab === "privacy" ? "active" : ""} onClick={() => setTab("privacy")}>
            <ShieldCheck size={16} /> 隐私与采集
          </button>
          <button type="button" className={tab === "ai" ? "active" : ""} onClick={() => setTab("ai")}>
            <Sparkles size={16} /> AI 模型
          </button>
          <button type="button" className={tab === "display" ? "active" : ""} onClick={() => setTab("display")}>
            <Monitor size={16} /> 桌面应用
          </button>
          <button type="button" className={tab === "data" ? "active" : ""} onClick={() => setTab("data")}>
            <HardDrive size={16} /> 数据管理
          </button>
          <button type="button" className={tab === "update" ? "active" : ""} onClick={() => setTab("update")}>
            <RefreshCw size={16} /> 软件更新
          </button>
        </nav>
        <div className="shortcut-note">
          <Keyboard size={16} />
          <span>
            <b>{draft.activationShortcut.replaceAll("+", " ")}</b> 唤起主窗口
            <br />
            <b>Esc</b> 关闭当前浮层
          </span>
        </div>
      </aside>
      <div className="settings-content">
        <header>
          <div>
            <span className="eyebrow">AURA 设置</span>
            <h2>{tabTitle}</h2>
          </div>
          <button type="button" className="icon-button" onClick={onClose} aria-label="关闭设置">
            <X />
          </button>
        </header>

        {tab === "privacy" && (
          <div className="settings-section">
            <SettingToggle
              label="自动记录屏幕记忆"
              detail="暂停后不会生成新截图或分析内容。"
              checked={!draft.recordingPaused}
              onChange={(checked) => setDraft({ ...draft, recordingPaused: !checked })}
            />
            <label className="field-row">
              <span>
                <b>截图周期</b>
                <small>仅截取当前活动窗口，自动排除隐私页面</small>
              </span>
              <select
                value={draft.captureIntervalSeconds}
                onChange={(event) => setDraft({ ...draft, captureIntervalSeconds: Number(event.target.value) })}
              >
                <option value={30}>30 秒</option>
                <option value={60}>60 秒</option>
                <option value={120}>2 分钟</option>
                <option value={300}>5 分钟</option>
              </select>
            </label>
            <div className="rule-list">
              <h3>默认隐私保护规则</h3>
              {draft.privacyRules.map((rule) => {
                const friendly = FRIENDLY_PRIVACY_RULE_LABELS[rule.id];
                return (
                  <SettingToggle
                    key={rule.id}
                    label={friendly?.title ?? rule.pattern}
                    detail={friendly?.desc ?? (rule.kind === "process" ? `排除应用进程：${rule.pattern}` : `排除窗口关键词：${rule.pattern}`)}
                    checked={rule.enabled}
                    onChange={(enabled) =>
                      setDraft({
                        ...draft,
                        privacyRules: draft.privacyRules.map((item) => (item.id === rule.id ? { ...item, enabled } : item)),
                      })
                    }
                  />
                );
              })}
            </div>
          </div>
        )}

        {tab === "ai" && (
          <div className="settings-section form-stack">
            <label>
              服务协议类型
              <select
                value={draft.provider.kind}
                onChange={(event) =>
                  setDraft({
                    ...draft,
                    provider: { ...draft.provider, kind: event.target.value as AppSettings["provider"]["kind"] },
                  })
                }
              >
                <option value="openai_responses">标准对话接口（Responses）</option>
                <option value="openai_compatible">通用兼容接口（Chat Completions）</option>
              </select>
            </label>
            <label>
              模型服务地址
              <input
                value={draft.provider.baseUrl}
                onChange={(event) =>
                  setDraft({ ...draft, provider: { ...draft.provider, baseUrl: event.target.value } })
                }
              />
            </label>
            <label>
              模型名称
              <input
                value={draft.provider.model}
                onChange={(event) => setDraft({ ...draft, provider: { ...draft.provider, model: event.target.value } })}
              />
            </label>
            <label>
              访问密钥
              <input
                type="password"
                autoComplete="off"
                value={apiKey}
                onChange={(event) => setApiKey(event.target.value)}
                placeholder={draft.provider.hasApiKey ? "已安全保存密钥，留空保持不变" : "填写模型访问密钥（配置后离线也可直接对话）"}
              />
            </label>
            <div className="privacy-disclosure">
              <ShieldCheck size={19} />
              <p>
                <b>隐私与使用说明</b>：配置密钥后，既用于屏幕时间总结，也可在未连接 AURA-X5 硬件时直接在「AURA 智能体」中与真实模型对话；未配置密钥时默认仅使用本地离线能力。
              </p>
            </div>
          </div>
        )}

        {tab === "display" && (
          <div className="settings-section">
            <label className="field-row">
              <span>
                <b>主窗口快捷键</b>
                <small>在任意应用中一键唤出 AURA 主界面</small>
              </span>
              <select
                value={draft.activationShortcut}
                onChange={(event) =>
                  setDraft({ ...draft, activationShortcut: event.target.value as AppSettings["activationShortcut"] })
                }
              >
                <option value="Ctrl+Shift+T">Ctrl + Shift + T（默认）</option>
                <option value="Ctrl+Alt+M">Ctrl + Alt + M</option>
                <option value="Ctrl+Alt+T">Ctrl + Alt + T</option>
              </select>
            </label>
            <SettingToggle
              label="减少动态效果"
              detail="将过渡动效简化为柔和淡入淡出，降低视觉干扰。"
              checked={draft.reducedMotion}
              onChange={(checked) => setDraft({ ...draft, reducedMotion: checked })}
            />
            <SettingToggle
              label="开机自动启动"
              detail="登录 Windows 后自动运行 AURA。"
              checked={draft.launchOnStartup}
              onChange={(checked) => setDraft({ ...draft, launchOnStartup: checked })}
            />
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", paddingTop: 8 }}>
              {onOpenDeviceWizard && (
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => {
                    onClose();
                    onOpenDeviceWizard();
                  }}
                >
                  <Cpu size={15} /> 连接或配对 AURA-X5 设备
                </button>
              )}
              {onReplayOnboarding && (
                <button
                  type="button"
                  className="secondary-button"
                  onClick={() => {
                    onClose();
                    onReplayOnboarding();
                  }}
                >
                  <Compass size={15} /> 重新查看新手引导
                </button>
              )}
            </div>
          </div>
        )}

        {tab === "data" && (
          <div className="settings-section data-settings">
            <div>
              <h3>截图保留策略</h3>
              <p>加密原图保留 {draft.screenshotRetentionDays} 天；过期后自动清理原图，仅保留时间线摘要与结构化记录。</p>
            </div>
            <button type="button" className="secondary-button" onClick={() => void api.listDeletedEvents().then(setDeletedEvents)}>
              <RotateCcw size={16} /> 查看最近删除
            </button>
            {deletedEvents && (
              <div className="deleted-list">
                {deletedEvents.length === 0 ? (
                  <small>最近 30 天没有删除的事件</small>
                ) : (
                  deletedEvents.map((event) => (
                    <div key={event.id}>
                      <span>
                        <b>{event.title}</b>
                        <small>{event.date}</small>
                      </span>
                      <button
                        type="button"
                        className="secondary-button"
                        onClick={() =>
                          void api.restoreEvent(event.id).then(() => {
                            setDeletedEvents(deletedEvents.filter((item) => item.id !== event.id));
                            onDataChanged();
                          })
                        }
                      >
                        恢复
                      </button>
                    </div>
                  ))
                )}
              </div>
            )}
            <button
              type="button"
              className="danger-button"
              onClick={() => {
                if (window.confirm("确定立即删除全部本地时间线、证据和截图？此操作无法撤销。")) {
                  void api.deleteAllData().then(() => {
                    setDeletedEvents([]);
                    onDataChanged();
                  });
                }
              }}
            >
              <Trash2 size={16} /> 清空全部本地数据
            </button>
          </div>
        )}

        {tab === "update" && (
          <div className="settings-section update-settings">
            <div className="update-version-row">
              <div>
                <span className="eyebrow">AURA 桌面端</span>
                <h3>AURA {updateStatus?.installedVersion ?? updateStatus?.currentVersion ?? "0.1.0"}</h3>
                <p>{desktopNative ? "所有个人数据独立存储在本地加密目录，更新不会影响你的记忆与日历。" : "当前正在浏览器体验模式中运行。"}</p>
              </div>
              {updateStatus?.updateState?.status === "running" ? (
                <LoaderCircle className="spin" size={24} />
              ) : updateStatus?.updateState?.status === "success" ? (
                <CheckCircle2 size={24} />
              ) : updateStatus?.updateState?.status === "failed" ? (
                <AlertTriangle size={24} />
              ) : (
                <RefreshCw size={24} />
              )}
            </div>

            <div className="update-summary">
              <b>
                {updateStatus?.updateState?.status === "running"
                  ? "正在更新应用"
                  : updateStatus?.updateAvailable
                    ? "发现可用更新"
                    : updateStatus?.updateState?.status === "success"
                      ? "已是最新版本"
                      : updateStatus?.updateState?.status === "failed"
                        ? "上次更新未完成"
                        : "版本状态"}
              </b>
              <p>
                {updateStatus?.updateAvailable
                  ? updateStatus.message
                  : updateStatus?.updateState?.message ?? updateStatus?.message ?? (updateLoading ? "正在检查版本状态…" : "点击下方按钮检查更新")}
              </p>
            </div>

            {updateStatus?.changedFiles.length ? (
              <details open className="update-file-list">
                <summary><b>检测到的变化</b>（{updateStatus.changedFileCount} 项）</summary>
                <div style={{ display: "grid", gap: 4, marginTop: 6 }}>
                  {updateStatus.changedFiles.slice(0, 8).map((file) => (
                    <code key={file}>{file}</code>
                  ))}
                </div>
              </details>
            ) : null}

            {updateError && (
              <div className="update-error">
                <AlertTriangle size={16} />
                {updateError}
              </div>
            )}

            <div className="update-actions">
              <button
                type="button"
                className="secondary-button"
                onClick={() => void checkUpdates()}
                disabled={updateLoading || updateStarting || updateStatus?.updateState?.status === "running"}
              >
                <RefreshCw size={15} className={updateLoading ? "spin" : ""} /> 检查更新
              </button>
              <button
                type="button"
                className="primary-button"
                onClick={() => void startUpdate()}
                disabled={
                  !updateStatus?.sourceAvailable ||
                  !updateStatus.updateAvailable ||
                  updateLoading ||
                  updateStarting ||
                  updateStatus.updateState?.status === "running"
                }
              >
                {updateStarting ? <LoaderCircle className="spin" size={15} /> : <RefreshCw size={15} />}
                {updateStarting ? "正在启动…" : "构建并安装更新"}
              </button>
            </div>

            <div className="update-safety-note">
              <CheckCircle2 size={17} />
              <p>更新仅替换程序本身；你的日历、记忆库、密钥、截图与个人设置全部完整保留。</p>
            </div>
          </div>
        )}

        {tab === "update" ? (
          <footer className="settings-footer">
            <button type="button" className="secondary-button" onClick={onClose}>
              关闭
            </button>
          </footer>
        ) : (
          <footer className="settings-footer">
            <button type="button" className="secondary-button" onClick={onClose}>
              取消
            </button>
            <button type="button" className="primary-button" onClick={() => void save()}>
              <Save size={16} /> 保存设置
            </button>
          </footer>
        )}
      </div>
    </ModalFrame>
  );
}
