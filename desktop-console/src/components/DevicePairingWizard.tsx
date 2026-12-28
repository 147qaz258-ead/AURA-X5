import { useEffect, useState } from "react";
import {
  CheckCircle2,
  Cpu,
  KeyRound,
  LoaderCircle,
  Radar,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import {
  DEFAULT_AURA_HUB_URL,
  fetchAuraLiveTelemetry,
  probeAuraHub,
  requestBoardPairingCode,
} from "../lib/auraConsole";
import { humanizeError } from "../lib/errorTranslator";
import { isDesktopNative } from "../lib/runtime";
import { normalizeHubUrlInput, useAuraDevice } from "../context/AuraDeviceContext";
import type { DiscoveredAuraDevice } from "../types";
import { ModalFrame } from "./ModalFrame";
import "./deviceWizard.css";

interface CheckItem {
  label: string;
  ok: boolean | null;
  detail: string;
}

export function DevicePairingWizard({ onClose }: { onClose: () => void }) {
  const device = useAuraDevice();
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [scanning, setScanning] = useState(false);
  const [discovered, setDiscovered] = useState<DiscoveredAuraDevice[]>([]);
  const [hasScanned, setHasScanned] = useState(false);
  const [hostInput, setHostInput] = useState(() =>
    device.connectionState === "online" || device.hubUrl !== DEFAULT_AURA_HUB_URL
      ? device.hubUrl
      : "",
  );
  const [connecting, setConnecting] = useState(false);
  const [connectMessage, setConnectMessage] = useState<{ ok: boolean; text: string } | null>(null);

  // 6-digit pairing code state (primary UX)
  const [codeRequested, setCodeRequested] = useState(false);
  const [requestingCode, setRequestingCode] = useState(false);
  const [sixDigitCode, setSixDigitCode] = useState("");
  const [claimingCode, setClaimingCode] = useState(false);
  const [roamingSaving, setRoamingSaving] = useState(false);

  // Legacy 64-hex key (collapsed under advanced)
  const [pairingKey, setPairingKey] = useState("");
  const [savingPair, setSavingPair] = useState(false);
  const [pairMessage, setPairMessage] = useState<{ ok: boolean; text: string } | null>(null);

  const [checkingHealth, setCheckingHealth] = useState(false);
  const [checks, setChecks] = useState<CheckItem[]>([]);

  const desktopNative = isDesktopNative();

  const handleScan = async () => {
    setScanning(true);
    setConnectMessage(null);
    try {
      const list = await device.scanDevices(hostInput.trim() ? [hostInput.trim()] : []);
      setDiscovered(list);
      setHasScanned(true);
      if (list.length === 1 && !hostInput.trim()) {
        setHostInput(list[0].endpoint);
      }
    } finally {
      setScanning(false);
    }
  };

  // Auto-scan current Wi-Fi subnet when opening Step 1 while disconnected
  useEffect(() => {
    if (step === 1 && !hasScanned && device.connectionState !== "online") {
      void handleScan();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step]);

  const handleConnect = async (target = hostInput) => {
    setConnecting(true);
    setConnectMessage(null);
    try {
      const res = await device.connectToHost(target);
      setConnectMessage({ ok: res.ok, text: res.message });
      if (res.ok) {
        setHostInput(res.url);
      }
    } finally {
      setConnecting(false);
    }
  };

  const handleRequestPairingCode = async () => {
    const normalized = normalizeHubUrlInput(hostInput || device.hubUrl);
    if (!normalized) {
      setPairMessage({ ok: false, text: "请先在第 1 步扫描并选中设备，或填写有效的局域网 IP。" });
      return;
    }
    setRequestingCode(true);
    setPairMessage(null);
    try {
      const res = await requestBoardPairingCode(normalized);
      if (res.ok) {
        setCodeRequested(true);
        setPairMessage({
          ok: true,
          text: res.message || "6 位动态配对码已发送到 AURA-X5 屏幕，请在 5 分钟内输入。",
        });
      } else {
        setPairMessage({ ok: false, text: res.error || "未能触发配对码，请确认设备在线并已升级固件。" });
      }
    } catch (err) {
      setPairMessage({ ok: false, text: humanizeError(err, { endpoint: normalized, action: "获取配对码" }) });
    } finally {
      setRequestingCode(false);
    }
  };

  const handleClaimPairingCode = async () => {
    const normalized = normalizeHubUrlInput(hostInput || device.hubUrl);
    if (!normalized) {
      setPairMessage({ ok: false, text: "请先填写有效的设备局域网 IP。" });
      return;
    }
    const digits = sixDigitCode.replace(/\D/g, "");
    if (digits.length !== 6) {
      setPairMessage({ ok: false, text: "请输入 AURA-X5 屏幕上显示的 6 位数字配对码。" });
      return;
    }
    setClaimingCode(true);
    setPairMessage(null);
    try {
      const result = await api.claimDevicePairingCode(normalized, digits);
      setSixDigitCode("");
      setPairMessage({ ok: result.ok, text: result.message });
      await device.refreshPairing();
      await device.connectToHost(result.endpoint);
      if (result.ok) setStep(3);
    } catch (err) {
      setPairMessage({ ok: false, text: humanizeError(err, { action: "6 位码配对" }) });
    } finally {
      setClaimingCode(false);
    }
  };

  const handleUpdatePairedEndpoint = async () => {
    const normalized = normalizeHubUrlInput(hostInput || device.hubUrl);
    if (!normalized) return;
    setRoamingSaving(true);
    setPairMessage(null);
    try {
      const result = await api.updatePairedEndpoint(normalized);
      setPairMessage({ ok: result.ok, text: result.message });
      await device.refreshPairing();
      await device.connectToHost(result.endpoint);
      if (result.ok) setStep(3);
    } catch (err) {
      setPairMessage({ ok: false, text: humanizeError(err, { action: "更新设备地址" }) });
    } finally {
      setRoamingSaving(false);
    }
  };

  const handleSavePairing = async () => {
    const normalized = normalizeHubUrlInput(hostInput || device.hubUrl);
    if (!normalized) {
      setPairMessage({ ok: false, text: "请先填写有效的设备 IP 地址（例如 192.168.1.100）。" });
      return;
    }
    if (!pairingKey.trim()) {
      setPairMessage({ ok: false, text: "请输入 64 位十六进制配对密钥。" });
      return;
    }
    setSavingPair(true);
    setPairMessage(null);
    try {
      const result = await api.saveDevicePairing(normalized, pairingKey.trim());
      setPairingKey("");
      setPairMessage({ ok: result.ok, text: result.message });
      await device.refreshPairing();
      await device.connectToHost(result.endpoint);
      if (result.ok) {
        setStep(3);
      }
    } catch (err) {
      setPairMessage({ ok: false, text: humanizeError(err, { action: "保存配对" }) });
    } finally {
      setSavingPair(false);
    }
  };

  const runHealthCheck = async () => {
    setCheckingHealth(true);
    const target = normalizeHubUrlInput(hostInput) ?? device.hubUrl;
    const next: CheckItem[] = [];

    const hub = await probeAuraHub(target);
    next.push({
      label: "AURA-X5 原子身体主控 (:18080)",
      ok: hub.ok,
      detail: hub.ok
        ? `已连通（延迟 ${hub.latencyMs}ms · 芯片温度 ${hub.state?.soc_temp_c ?? "--"}°C）`
        : humanizeError(hub.error, { endpoint: target }),
    });

    const tele = hub.ok ? await fetchAuraLiveTelemetry(target) : null;
    const dsh = tele?.ai_modules?.resident_dsh;
    const dshActive = Boolean(tele?.ai_modules?.dsh_active ?? dsh?.online);
    const dshPort = tele?.ai_modules?.dsh_port ?? dsh?.port ?? 3081;
    next.push({
      label: `板端常驻唯一中心大脑 (dsh :${dshPort})`,
      ok: hub.ok ? dshActive : false,
      detail: dshActive
        ? `常驻在线 · 已注册 ${dsh?.tools?.length ?? 4} 个原子工具${dsh?.model ? ` · 模型 ${dsh.model}` : ""}`
        : !hub.ok
          ? "请先连通主控节点后检测板端常驻大脑"
          : tele?.ai_modules?.dsh_status === "starting"
            ? "板端常驻 dsh 服务启动中，请稍候重新检测"
            : `未检测到本机回环 :${dshPort}/health 响应，请确认 aura-board-brain 服务已运行`,
    });

    const s1 = tele?.ai_modules?.system1_gate;
    next.push({
      label: `端侧看屏快筛 (System 1 :${s1?.port ?? 18083})`,
      ok: s1?.enabled ? true : null,
      detail: s1?.enabled
        ? `已开启快筛${s1.model ? ` (${s1.model})` : ""}`
        : "未开启（属可选模块，当前信号将直通板端常驻大脑）",
    });

    await device.refreshPairing();
    const pairStatus = await api.getDevicePairingStatus().catch(() => device.pairing);
    next.push({
      label: "端到端加密配对",
      ok: desktopNative ? pairStatus.configured && pairStatus.endpoint === target : null,
      detail: !desktopNative
        ? "当前在浏览器体验模式中运行；加密配对凭据仅在 AURA 桌面客户端安全写入本机"
        : pairStatus.configured && pairStatus.endpoint === target
          ? `已绑定 ${pairStatus.endpoint}（加密日历同步与主动提案审批已就绪）`
          : pairStatus.configured
            ? `本机已有配对密钥（旧地址 ${pairStatus.endpoint}），返回第 2 步点「沿用密钥切换地址」即可免重配`
            : "尚未完成安全配对，返回第 2 步使用 6 位配对码即可 3 秒绑定",
    });

    setChecks(next);
    setCheckingHealth(false);
  };

  useEffect(() => {
    if (step === 3) {
      void runHealthCheck();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step]);

  const normalizedCurrent = normalizeHubUrlInput(hostInput || device.hubUrl);
  const canAutoRoam =
    desktopNative &&
    device.pairing.configured &&
    Boolean(normalizedCurrent) &&
    device.pairing.endpoint !== normalizedCurrent;

  return (
    <ModalFrame onClose={onClose} className="device-wizard-modal">
      <header className="wizard-header">
        <div className="wizard-title">
          <div className="wizard-mark"><Cpu size={20} /></div>
          <div>
            <h2>连接你的 AURA-X5 设备</h2>
            <p>自动扫描当前 Wi-Fi 网段，3 步完成发现、安全配对与状态自检</p>
          </div>
        </div>
        <button type="button" className="icon-button" onClick={onClose} aria-label="关闭配对向导">
          <X size={18} />
        </button>
      </header>

      <div className="wizard-steps" role="tablist" aria-label="配对步骤">
        <button type="button" className={step === 1 ? "active" : step > 1 ? "done" : ""} onClick={() => setStep(1)}>
          <span>1</span> 发现并连接设备
        </button>
        <button type="button" className={step === 2 ? "active" : step > 2 ? "done" : ""} onClick={() => setStep(2)}>
          <span>2</span> 6 位码安全配对
        </button>
        <button type="button" className={step === 3 ? "active" : ""} onClick={() => setStep(3)}>
          <span>3</span> 连通状态自检
        </button>
      </div>

      <div className="wizard-body">
        {step === 1 && (
          <div className="wizard-pane">
            <div className="wizard-guide-box">
              <strong>连接前快速确认</strong>
              <ul>
                <li>确保 AURA-X5 已接通电源，7 寸触屏已亮起进入主界面。</li>
                <li>确保设备与当前电脑连接在同一个 Wi-Fi，或通过 USB 网线直连。</li>
              </ul>
            </div>

            <div className="wizard-section-head">
              <strong>局域网自动发现（自动扫描当前 Wi-Fi 网段）</strong>
              <button type="button" className="primary-button" disabled={scanning} onClick={() => void handleScan()}>
                {scanning ? <LoaderCircle size={15} className="spin" /> : <Radar size={15} />}
                {scanning ? "正在扫描当前网段…" : "重新扫描设备"}
              </button>
            </div>

            {discovered.length > 0 ? (
              <div className="wizard-device-list">
                {discovered.map((item) => (
                  <button
                    type="button"
                    key={item.endpoint}
                    className={`wizard-device-item ${hostInput === item.endpoint ? "selected" : ""}`}
                    onClick={() => {
                      setHostInput(item.endpoint);
                      void handleConnect(item.endpoint);
                    }}
                  >
                    <Wifi size={17} />
                    <div>
                      <strong>{item.label}</strong>
                      <small>{item.endpoint} · 延迟 {item.latencyMs}ms{item.socTempC != null ? ` · ${item.socTempC}°C` : ""}</small>
                    </div>
                    {item.paired ? <span className="wizard-tag ok">已配对</span> : <span className="wizard-tag">点击连接</span>}
                  </button>
                ))}
              </div>
            ) : hasScanned && !scanning ? (
              <div className="wizard-empty-scan">
                <WifiOff size={18} />
                <div>
                  <strong>当前网段暂未自动发现 AURA-X5</strong>
                  <p>请确认设备与电脑在同一个 Wi-Fi，或查看设备 7 寸屏幕右上角显示的 IP 地址，在下方直接输入连接。</p>
                </div>
              </div>
            ) : (
              <p className="wizard-hint">
                {scanning ? <LoaderCircle size={14} className="spin" /> : null}
                {scanning ? "正在自动扫描当前 Wi-Fi 下的 AURA-X5 设备，请稍候…" : "点击「重新扫描设备」自动寻找在线的 AURA-X5。"}
              </p>
            )}

            <div className="wizard-manual-box">
              <label htmlFor="wizard-host-input">手动输入设备 IP 或地址</label>
              <div className="wizard-inline-row">
                <input
                  id="wizard-host-input"
                  value={hostInput}
                  onChange={(e) => setHostInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") void handleConnect();
                  }}
                  placeholder="输入屏幕右上角显示的 IP（例如 192.168.1.100）"
                />
                <button type="button" className="secondary-button" disabled={connecting || !hostInput.trim()} onClick={() => void handleConnect()}>
                  {connecting ? <LoaderCircle size={14} className="spin" /> : <RefreshCw size={14} />}
                  {connecting ? "检测中…" : "测试并连接"}
                </button>
              </div>
              {connectMessage && (
                <div className={`wizard-alert ${connectMessage.ok ? "ok" : "warn"}`} role="status">
                  {connectMessage.text}
                </div>
              )}
            </div>
          </div>
        )}

        {step === 2 && (
          <div className="wizard-pane">
            <div className="wizard-guide-box">
              <strong><ShieldCheck size={15} /> 本地端到端加密保护</strong>
              <p>日历同步、桌面受控执行与主动提案审批均采用本地 AES-256 加密，只信任与你完成配对的这台 AURA-X5。</p>
            </div>

            {canAutoRoam && (
              <div className="wizard-alert ok wizard-roam-box">
                <div>
                  <strong><Sparkles size={14} /> 检测到设备更换了 Wi-Fi 地址</strong>
                  <p>本机已保存过配对密钥（旧地址 {device.pairing.endpoint}），无需重新输入配对码，直接切换至 {normalizedCurrent} 即可恢复同步。</p>
                </div>
                <button
                  type="button"
                  className="primary-button"
                  disabled={roamingSaving}
                  onClick={() => void handleUpdatePairedEndpoint()}
                >
                  {roamingSaving ? "切换中…" : "沿用密钥切换地址"}
                </button>
              </div>
            )}

            {device.pairing.configured && !canAutoRoam && (
              <div className="wizard-alert ok">
                <CheckCircle2 size={15} /> 当前已安全绑定：{device.pairing.endpoint}
              </div>
            )}

            {!desktopNative && (
              <div className="wizard-alert warn">
                当前正在浏览器体验模式中运行，加密配对密钥仅能在 <strong>AURA 桌面客户端</strong> 中安全写入本机；你仍可在浏览器里免费体验智能体对话、定时唤醒与本地沙盒提案。
              </div>
            )}

            <div className="wizard-form">
              <div className="wizard-code-card">
                <div className="wizard-section-head">
                  <strong>推荐：6 位动态配对码（3 秒完成）</strong>
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={requestingCode || !normalizedCurrent}
                    onClick={() => void handleRequestPairingCode()}
                  >
                    {requestingCode ? <LoaderCircle size={14} className="spin" /> : <Sparkles size={14} />}
                    {codeRequested ? "重新获取配对码" : "在设备屏幕显示配对码"}
                  </button>
                </div>
                <p className="wizard-hint">点击后，AURA-X5 的 7 寸屏幕上会显示 6 位数字，输入下方即可自动完成加密握手。</p>
                <div className="wizard-inline-row">
                  <input
                    aria-label="6 位动态配对码"
                    inputMode="numeric"
                    maxLength={8}
                    value={sixDigitCode}
                    onChange={(e) => setSixDigitCode(e.target.value.replace(/[^\d\s]/g, ""))}
                    placeholder="输入设备屏幕上的 6 位数字"
                  />
                  <button
                    type="button"
                    className="primary-button"
                    disabled={claimingCode || !desktopNative || sixDigitCode.replace(/\D/g, "").length !== 6}
                    onClick={() => void handleClaimPairingCode()}
                  >
                    {claimingCode ? <LoaderCircle size={14} className="spin" /> : <KeyRound size={14} />}
                    {claimingCode ? "验证中…" : "完成配对"}
                  </button>
                </div>
              </div>

              {pairMessage && (
                <div className={`wizard-alert ${pairMessage.ok ? "ok" : "warn"}`} role="status">
                  {pairMessage.text}
                </div>
              )}

              <details className="wizard-advanced-details">
                <summary>高级选项：手动导入 64 位配对密钥</summary>
                <div className="wizard-advanced-body">
                  <label>
                    设备地址
                    <input
                      value={hostInput}
                      onChange={(e) => setHostInput(e.target.value)}
                      placeholder="例如 192.168.1.100"
                    />
                  </label>
                  <label>
                    配对密钥（64 位十六进制字符）
                    <input
                      type="password"
                      autoComplete="off"
                      value={pairingKey}
                      onChange={(e) => setPairingKey(e.target.value)}
                      placeholder="粘贴设备端导出的 64 位密钥"
                    />
                  </label>
                  <button
                    type="button"
                    className="secondary-button"
                    disabled={savingPair || !desktopNative}
                    onClick={() => void handleSavePairing()}
                  >
                    {savingPair ? <LoaderCircle size={15} className="spin" /> : <KeyRound size={15} />}
                    {savingPair ? "正在保存并验证…" : "保存手动密钥"}
                  </button>
                </div>
              </details>
            </div>
          </div>
        )}

        {step === 3 && (
          <div className="wizard-pane">
            <div className="wizard-section-head">
              <strong>连接状态自检</strong>
              <button type="button" className="secondary-button" disabled={checkingHealth} onClick={() => void runHealthCheck()}>
                <RefreshCw size={14} className={checkingHealth ? "spin" : ""} /> 重新检测
              </button>
            </div>
            <div className="wizard-checks">
              {checks.map((item) => (
                <div key={item.label} className={`wizard-check-row ${item.ok === true ? "ok" : item.ok === false ? "fail" : "neutral"}`}>
                  <span className="wizard-check-dot" />
                  <div>
                    <strong>{item.label}</strong>
                    <p>{item.detail}</p>
                  </div>
                </div>
              ))}
              {checkingHealth && checks.length === 0 && (
                <p className="wizard-hint"><LoaderCircle size={15} className="spin" /> 正在逐项检测设备服务…</p>
              )}
            </div>
          </div>
        )}
      </div>

      <footer className="wizard-footer">
        {step > 1 ? (
          <button type="button" className="secondary-button" onClick={() => setStep((s) => (s === 3 ? 2 : 1))}>
            上一步
          </button>
        ) : (
          <button type="button" className="secondary-button" onClick={onClose}>
            稍后再连
          </button>
        )}
        <div className="wizard-footer-right">
          {step < 3 ? (
            <button type="button" className="primary-button" onClick={() => setStep((s) => (s === 1 ? 2 : 3))}>
              下一步
            </button>
          ) : (
            <button type="button" className="primary-button" onClick={onClose}>
              完成
            </button>
          )}
        </div>
      </footer>
    </ModalFrame>
  );
}
