import { useState } from "react";
import { CalendarDays, Check, ChevronRight, Cpu, ShieldCheck } from "lucide-react";
import { isDesktopNative } from "../lib/runtime";
import type { AppSettings } from "../types";
import { SettingToggle } from "./SettingToggle";
import { Wordmark } from "./TimelineNav";

export interface OnboardingProps {
  step: number;
  settings: AppSettings;
  onStep: (step: number) => void;
  onComplete: (settings: AppSettings, openDeviceWizard?: boolean) => void;
}

export function Onboarding({ step, settings, onStep, onComplete }: OnboardingProps) {
  const [draft, setDraft] = useState(() => structuredClone(settings));
  const desktopNative = isDesktopNative();

  return (
    <main className="onboarding">
      <Wordmark />
      <div className="onboarding-card" key={step}>
        <div className="stepper">
          {[0, 1, 2].map((item) => (
            <span key={item} className={item === step ? "active" : item < step ? "done" : ""}>
              {item < step ? <Check size={14} /> : item + 1}
            </span>
          ))}
        </div>

        {step === 0 && (
          <>
            <div className="onboarding-icon"><CalendarDays /></div>
            <h1>让每一天，<br />都有迹可循。</h1>
            <p>AURA 将你的时间日历、个人记忆、项目脉络与 AURA-X5 桌面伙伴融为一体。</p>
            <ul>
              <li><Check size={15} /> 按月、周或天回溯工作片段与日程</li>
              <li><Check size={15} /> 本地加密保存记忆，证据随时可查可删</li>
              <li><Check size={15} /> 可选连接 AURA-X5 硬件，体验语音与主动提案</li>
            </ul>
          </>
        )}

        {step === 1 && (
          <>
            <div className="onboarding-icon"><ShieldCheck /></div>
            <h1>隐私边界，由你决定</h1>
            <p>默认只关注当前活动窗口，并自动避开密码、支付与无痕浏览窗口；你随时可以一键暂停。</p>
            <div className="source-options">
              <SettingToggle
                label="开启屏幕时间记忆"
                detail={desktopNative ? "自动整理活动窗口与屏幕片段，可随时在左下角暂停" : "浏览器体验模式不会录制屏幕，安装桌面端后自动启用"}
                checked={!draft.recordingPaused}
                disabled={!desktopNative}
                onChange={(checked) => setDraft({ ...draft, recordingPaused: !checked })}
              />
              <label className="field-row">
                <span>
                  <b>截图间隔</b>
                  <small>加密原图默认保留 7 天，到期自动清理</small>
                </span>
                <select
                  value={draft.captureIntervalSeconds}
                  onChange={(event) => setDraft({ ...draft, captureIntervalSeconds: Number(event.target.value) })}
                >
                  <option value={30}>每 30 秒</option>
                  <option value={60}>每 60 秒（推荐）</option>
                  <option value={120}>每 2 分钟</option>
                  <option value={300}>每 5 分钟</option>
                </select>
              </label>
            </div>
          </>
        )}

        {step === 2 && (
          <>
            <div className="onboarding-icon"><Cpu /></div>
            <h1>是否连接 AURA-X5 硬件伙伴？</h1>
            <p>
              没有硬件也可以完整使用桌面日历、记忆库、项目图谱与目标计划；如果你手边有 AURA-X5 设备，可以立即通过局域网向导一键配对。
            </p>
            <div className="provider-preview">
              <b>本地优先 · 数据留在你身边</b>
              <small>文字识别与记忆检索优先在本地完成，所有设备通信均经端到端加密。</small>
            </div>
          </>
        )}

        <footer>
          {step > 0 && (
            <button type="button" className="secondary-button" onClick={() => onStep(step - 1)}>
              上一步
            </button>
          )}
          {!step && !desktopNative && <a href="?demo">跳过并预览示例日历</a>}
          <span />
          {step < 2 ? (
            <button type="button" className="primary-button" onClick={() => onStep(step + 1)}>
              继续 <ChevronRight size={16} />
            </button>
          ) : (
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <button
                type="button"
                className="secondary-button"
                onClick={() => onComplete(draft, true)}
              >
                进入并配对硬件
              </button>
              <button
                type="button"
                className="primary-button"
                onClick={() => onComplete(draft, false)}
              >
                进入 AURA <ChevronRight size={16} />
              </button>
            </div>
          )}
        </footer>
      </div>
    </main>
  );
}
