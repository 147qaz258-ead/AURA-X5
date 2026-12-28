import { useEffect, useRef, useState } from 'react';
import { Activity, Camera, Hand, RefreshCw, SlidersHorizontal } from 'lucide-react';
import { useAuraDevice } from '../context/AuraDeviceContext';
import { type AuraLiveTelemetry, triggerCameraAction, updateBoardHardwarePolicy } from '../lib/auraConsole';
import { type LiveSnapshot } from '../lib/liveSnapshot';
import { LiveVision } from './LiveVision';
import '../styles/liveDashboard.css';

interface AuraLiveDashboardProps {
  onClose: () => void;
  onOpenConsole?: () => void;
  onOpenStudio?: () => void;
}

function renderEfieldCanvas(
  canvas: HTMLCanvasElement,
  efield: AuraLiveTelemetry['efield'] | null,
  phase: number,
) {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  // Background subtle radial field glow
  const grad = ctx.createRadialGradient(w * 0.5, h * 0.62, 12, w * 0.5, h * 0.55, w * 0.52);
  const handActive = Boolean(efield?.online && efield.active && [efield.x,efield.y,efield.z].every(Number.isFinite));
  grad.addColorStop(0, handActive ? 'rgba(56, 189, 248, 0.24)' : 'rgba(56, 189, 248, 0.08)');
  grad.addColorStop(1, 'rgba(6, 11, 24, 0)');
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, w, h);

  // Project normalized 3D coordinates (nx, ny in [0,1], nz in [0,1] where 0=close to pad, 1=far)
  // onto 2D isometric canvas space.
  const cx = w * 0.5;
  const baseY = h * 0.74;
  const rx = Math.min(w * 0.34, 155);
  const ry = Math.min(h * 0.17, 46);
  const heightSpan = h * 0.52;

  const project = (nx: number, ny: number, elev: number) => {
    const ux = (nx - 0.5) * 2; // -1..1
    const uy = (ny - 0.5) * 2; // -1..1
    const isoX = cx + (ux - uy * 0.55) * rx;
    const isoY = baseY + (ux * 0.32 + uy * 0.78) * ry - elev * heightSpan;
    return { x: isoX, y: isoY };
  };

  // Draw sensing pad quadrilateral + grid
  const pNW = project(0, 0, 0);
  const pNE = project(1, 0, 0);
  const pSE = project(1, 1, 0);
  const pSW = project(0, 1, 0);

  ctx.beginPath();
  ctx.moveTo(pNW.x, pNW.y);
  ctx.lineTo(pNE.x, pNE.y);
  ctx.lineTo(pSE.x, pSE.y);
  ctx.lineTo(pSW.x, pSW.y);
  ctx.closePath();
  ctx.fillStyle = 'rgba(14, 30, 62, 0.85)';
  ctx.fill();
  ctx.strokeStyle = efield?.online ? 'rgba(56, 189, 248, 0.65)' : 'rgba(148, 163, 184, 0.3)';
  ctx.lineWidth = 1.6;
  ctx.stroke();

  // Grid lines on pad
  ctx.strokeStyle = 'rgba(125, 211, 252, 0.16)';
  ctx.lineWidth = 1;
  for (let i = 1; i <= 3; i++) {
    const t = i / 4;
    const a = project(t, 0, 0);
    const b = project(t, 1, 0);
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    ctx.stroke();
    const c = project(0, t, 0);
    const d = project(1, t, 0);
    ctx.beginPath();
    ctx.moveTo(c.x, c.y);
    ctx.lineTo(d.x, d.y);
    ctx.stroke();
  }

  // 5 MGC3130 Electrodes (North, South, East, West, Center)
  const touched = new Set((efield?.touched ?? []).map((t) => t.toLowerCase()));
  const electrodes: Array<{ id: string; label: string; nx: number; ny: number }> = [
    { id: 'north', label: 'N', nx: 0.5, ny: 0.14 },
    { id: 'south', label: 'S', nx: 0.5, ny: 0.86 },
    { id: 'west', label: 'W', nx: 0.14, ny: 0.5 },
    { id: 'east', label: 'E', nx: 0.86, ny: 0.5 },
    { id: 'center', label: 'C', nx: 0.5, ny: 0.5 },
  ];

  // Real hand 3D elevation (MGC3130 z: 0=touching pad, 1=top of field; clamp smoothly)
  const hx = efield ? Math.max(0, Math.min(1, efield.x)) : 0.5;
  const hy = efield ? Math.max(0, Math.min(1, efield.y)) : 0.5;
  const hzElev = efield ? Math.max(0.06, Math.min(0.95, 1 - efield.z * 0.72)) : 0.5;
  const handPt = project(hx, hy, hzElev);

  // Draw dynamic 3D electric field flux lines rising from electrodes
  const pulse = 0.5 + 0.5 * Math.sin(phase * 0.05);
  electrodes.forEach((el) => {
    const base = project(el.nx, el.ny, 0);
    const isTouched = touched.has(el.id);
    const top = project(el.nx, el.ny, 0.82);

    ctx.beginPath();
    ctx.moveTo(base.x, base.y);
    if (handActive) {
      // Real field lines bend toward detected 3D hand coordinates
      const ctrlX = (base.x + handPt.x) * 0.5;
      const ctrlY = Math.min(base.y, handPt.y) - 18;
      ctx.quadraticCurveTo(ctrlX, ctrlY, handPt.x, handPt.y);
      ctx.strokeStyle = isTouched ? 'rgba(250, 204, 21, 0.9)' : 'rgba(56, 189, 248, 0.58)';
      ctx.lineWidth = isTouched ? 2.4 : 1.4;
    } else {
      // Calm standby baseline E-field arcs
      ctx.quadraticCurveTo(
        base.x + (el.nx - 0.5) * 18,
        (base.y + top.y) * 0.5 - pulse * 6,
        top.x,
        top.y,
      );
      ctx.strokeStyle = efield?.online ? 'rgba(56, 189, 248, 0.22)' : 'rgba(148, 163, 184, 0.14)';
      ctx.lineWidth = 1;
    }
    ctx.stroke();

    if (isTouched) {
      ctx.beginPath();
      ctx.arc(base.x,base.y,9 + (phase % 24),0,Math.PI*2);
      ctx.strokeStyle = '#facc15';
      ctx.stroke();
    }
    // Electrode node
    ctx.beginPath();
    ctx.arc(base.x, base.y, isTouched ? 7.5 : 5, 0, Math.PI * 2);
    ctx.fillStyle = isTouched ? '#facc15' : handActive ? '#38bdf8' : '#475569';
    ctx.fill();
    ctx.fillStyle = '#e2e8f0';
    ctx.font = '600 10px sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(el.label, base.x, base.y + 15);
  });

  // Equipotential elliptical rings floating above the pad
  for (let r = 1; r <= 3; r++) {
    const elev = r * 0.24;
    const center = project(handActive ? hx : 0.5, handActive ? hy : 0.5, elev);
    const radX = (handActive ? 26 + r * 20 : 28 + r * 24) * (0.94 + 0.06 * Math.sin(phase * 0.04 + r));
    const radY = radX * 0.34;
    ctx.beginPath();
    ctx.ellipse(center.x, center.y, radX, radY, 0, 0, Math.PI * 2);
    ctx.strokeStyle = handActive
      ? `rgba(125, 211, 252, ${0.42 - r * 0.09})`
      : `rgba(56, 189, 248, ${0.18 - r * 0.04})`;
    ctx.lineWidth = 1.1;
    ctx.stroke();
  }

  // Draw real 3D hand trail if present
  const trail = efield?.trail ?? [];
  if (trail.length > 1) {
    ctx.beginPath();
    trail.forEach((pt, idx) => {
      const pr = project(pt.x, pt.y, Math.max(0.06, Math.min(0.95, 1 - pt.z * 0.72)));
      if (idx === 0) ctx.moveTo(pr.x, pr.y);
      else ctx.lineTo(pr.x, pr.y);
    });
    ctx.strokeStyle = 'rgba(167, 139, 250, 0.75)';
    ctx.lineWidth = 2;
    ctx.stroke();
  }

  // Draw live 3D hand sphere & drop-shadow projection ONLY when hand is genuinely in the E-field
  if (handActive) {
    const shadow = project(hx, hy, 0);
    ctx.beginPath();
    ctx.setLineDash([3, 3]);
    ctx.moveTo(shadow.x, shadow.y);
    ctx.lineTo(handPt.x, handPt.y);
    ctx.strokeStyle = 'rgba(248, 250, 252, 0.5)';
    ctx.lineWidth = 1.2;
    ctx.stroke();
    ctx.setLineDash([]);

    ctx.beginPath();
    ctx.arc(shadow.x, shadow.y, 6, 0, Math.PI * 2);
    ctx.fillStyle = 'rgba(56, 189, 248, 0.45)';
    ctx.fill();

    const sphereGrad = ctx.createRadialGradient(handPt.x - 3, handPt.y - 3, 2, handPt.x, handPt.y, 14);
    sphereGrad.addColorStop(0, '#ffffff');
    sphereGrad.addColorStop(0.45, '#38bdf8');
    sphereGrad.addColorStop(1, 'rgba(99, 102, 241, 0.2)');
    ctx.beginPath();
    ctx.arc(handPt.x, handPt.y, 13, 0, Math.PI * 2);
    ctx.fillStyle = sphereGrad;
    ctx.fill();
  }

  ctx.textAlign = 'right';
  ctx.fillStyle = handActive ? '#7dd3fc' : '#94a3b8';
  ctx.font = '600 11.5px sans-serif';
  ctx.fillText(
    !efield?.online
      ? '传感器未接入'
      : handActive
        ? `检测到手掌位置 (${hx.toFixed(2)}, ${hy.toFixed(2)}, ${efield?.z.toFixed(2)})`
        : '感应监听中 · 伸手靠近设备上方即可触发 3D 感应',
    w - 14,
    22,
  );
}

const fmt = (v: number | null | undefined, unit = '', digits = 1) =>
  v == null ? '未采集' : Number(v.toFixed(digits)) + unit;
const states = { active:'运行中', idle:'待命', sleeping:'休眠', unavailable:'未采集', offline:'离线' };
function Spark({values, max}: {values:number[]; max?: number}) {
  if (values.length < 2) return null;
  const top = max ?? Math.max(...values,1);
  const points = values.map((v,i) => [i*90/(values.length-1),23-21*v/top].join(',')).join(' ');
  return <svg className="lv-spark" viewBox="0 0 91 26" aria-label="近期趋势">
    <polyline fill="none" stroke="currentColor" strokeWidth="1.6" points={points}/></svg>;
}

function Matrix({s}: {s: LiveSnapshot}) {
  const audio = s.live?.audio;
  return <div className="lv-grid lv-matrix">
    <article><h3>BPU 实时引擎</h3>
      {s.models.slice(0,2).map(m => <div className="lv-engine" key={m.id}>
        <div className="lv-row"><strong>{m.name}</strong><em>BPU · hbm_runtime</em>
          <span className={m.status}>{states[m.status]}{m.status === 'idle' && !m.updated_at && ' · 尚无触发'}</span></div>
        <div className="lv-row"><b>{fmt(m.fps,' FPS',2)}</b><span>耗时 {fmt(m.latency_ms,' ms',2)}</span>
          <Spark values={m.recent_latency_ms}/></div>
        <div className="lv-row">时间占比（估算） {fmt(m.bpu_time_share_est_pct,'%',2)}
          {m.bpu_time_share_est_pct != null && <meter min={0} max={100} value={m.bpu_time_share_est_pct}/>}</div>
        <small>{m.last_summary}</small>
      </div>)}
    </article>
    <article><h3>CPU 协同模型</h3>
      {s.models.slice(2).map(m => <div key={m.id} className={'lv-model '+(m.changed && m.mode === 'on_demand' ? 'pulse' : '')}>
        <div className="lv-row"><em>CPU</em><strong>{m.name}</strong>
          <span className={m.status}>{states[m.status]}{m.status === 'idle' && !m.updated_at && m.mode === 'on_demand' && ' · 尚无触发'}</span>
          {m.fps != null && <span>{fmt(m.fps,' FPS')}</span>}
          <span>{m.id === 'memory' ? '平均' : m.id === 'tts' ? '合成' : '耗时'} {fmt(m.latency_ms,' ms')}</span>
          {m.id === 'asr' && audio?.online && audio.energy != null && <meter aria-label="麦克风电平" value={audio.energy} max={1}/>}
          {m.id === 'tts' && m.status === 'active' && <progress aria-label="正在播报"/>}
        </div>
        <small title={m.last_summary}>{m.id === 'tts' && '客户端 · 非本地合成 · '}{m.last_summary || '未采集'}
          {m.id === 'tts' && s.live?.samples?.tts && ' · 播报总时长 '+s.live.samples.tts.ms+' ms'}</small>
      </div>)}
    </article>
  </div>;
}

const tabs = ['全部事件','OCR 快照','语音记录','记忆提炼'];
const filters = [/.*/, /ocr/i, /asr|voice|tts|语音|听写|播报/i, /memory|qwen|distill|consolidate|记忆/i];
function Events({items}: {items: LiveSnapshot['events']}) {
  const [tab,setTab] = useState(0);
  const rows = items.filter(e => filters[tab].test(e.source+' '+e.detail));
  return <article><div className="lv-row"><h3>决策链路 · dsh :3081</h3>
    {tabs.map((name,i) => <button key={name} aria-pressed={tab === i} onClick={() => setTab(i)}>{name}</button>)}</div>
    <div className="lv-events">{!rows.length && '待命 · 尚无触发'}
      {rows.map(e => <div key={e.timestamp+e.source}>
        <time>{new Date(e.timestamp*1000).toLocaleTimeString('zh-CN',{hour12:false})}</time>
        <b>{e.source}</b> {e.detail} {e.latency_ms != null && '('+e.latency_ms+' ms)'}
        {e.dsh_decision && <strong> → dsh: {e.dsh_decision}</strong>}
        {e.screen_echo && ' → '+e.screen_echo}
      </div>)}</div>
  </article>;
}

export function AuraLiveDashboard({onClose,onOpenConsole,onOpenStudio}: AuraLiveDashboardProps) {
  const {snapshot:s, setWatching, openPairingWizard, connectToHost, connectionState} = useAuraDevice();
  const {device:d, gesture:g, live} = s;
  const [host,setHost] = useState(d.endpoint);
  const [error,setError] = useState('');
  const field = useRef<HTMLCanvasElement>(null);
  const control = live?.camera?.control;
  const {present, posture, distance, angle} = s.overlay.gimbal;
  useEffect(() => { setWatching(true); return () => setWatching(false); },[setWatching]);
  useEffect(() => { setHost(d.endpoint); setError(''); },[d.endpoint]);
  useEffect(() => {
    let raf: number;
    function draw(t:number) {
      if (field.current) renderEfieldCanvas(field.current,g,t/20);
      if (g?.active || g?.touched.length) raf = requestAnimationFrame(draw);
    }
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  },[g]);
  async function camera(policy: boolean) {
    setError('');
    try {
      const result = policy ? await updateBoardHardwarePolicy({
        camera_control_policy: control?.policy === 'always_on' ? 'agent_only' : 'always_on',
      },d.endpoint) : await triggerCameraAction({
        op: s.streaming ? 'close' : 'open', actor:'live_dashboard', owner:s.streaming ? 'agent' : 'manual',
        reason:'桌面预览', duration_s: s.streaming ? undefined : 30,
      },d.endpoint);
      if (!result.ok) setError(result.error || '相机操作失败');
    } catch (err) { setError(String(err)); }
  }
  return <section className="live-dashboard" aria-label="设备与感知">
    <header className="live-dash-header">
      <div className="live-dash-title"><h2><Activity size={18}/>设备与感知
        <span className={'live-pill '+(d.connected ? 'ok' : 'off')}>{d.connected ? '● 已连接 · '+fmt(d.latency_ms,' ms') :
          connectionState === 'checking' ? '检测中' : '未连接 AURA-X5'}</span></h2></div>
      <form className="live-dash-controls" onSubmit={async e => {
        e.preventDefault();
        const result = await connectToHost(host);
        setError(result.ok ? '' : result.message);
      }}>
        <input className="live-dash-host-input" aria-label="设备地址" value={host} onChange={e => setHost(e.target.value)}/>
        <button><RefreshCw size={12}/> 连接设备</button>
        <button type="button" onClick={openPairingWizard}><SlidersHorizontal size={12}/> 配对向导</button>
        {onOpenConsole && <button type="button" onClick={onOpenConsole}>看屏采集</button>}
        {onOpenStudio && <button type="button" onClick={onOpenStudio}>常驻大脑</button>}
        <button type="button" onClick={onClose}>返回日历</button>
      </form>
    </header>
    {!d.connected && <div className="lv-banner">请确认 RDK X5 已通电并与电脑在同一网络。 <button onClick={openPairingWizard}>打开配对向导</button></div>}
    {d.connected && !live && <small>实时遥测未采集 · {d.endpoint}</small>}
    {error && <div role="status" className="offline">{error}</div>}
    <div className="lv-lights">{s.services.map(x => <span key={x.id} className={x.status} title={states[x.status]}>
      ● {x.name}</span>)}</div>
    <article className="lv-stats">
      <div>BPU 总占用 <b>{fmt(d.bpu_total_pct,'%')}</b><Spark values={d.bpu_history} max={100}/></div>
      <div>CPU 总占用 <b>{fmt(d.cpu_total_pct,'%')}</b></div>
      <div>内存 <b>{d.mem_total_mb && d.mem_used_mb != null ? fmt(d.mem_used_mb,'',0)+' / '+fmt(d.mem_total_mb,' MB',0) : '未采集'}</b></div>
      <div>芯片温度 <b>{fmt(d.temp_c,'°C')}</b></div>
    </article>
    <div className="lv-grid">
      <article>
        <div className="lv-row"><h3><Camera size={15}/>统一视觉</h3>
          {control && <><button onClick={() => camera(true)} title="切换相机策略">{control.policy === 'always_on' ? '持续预览' : '按需自动休眠'} ⇄</button>
            <button disabled={control.blocked} onClick={() => camera(false)}>{s.streaming ? '关闭预览' : '唤醒 30 秒'}</button></>}
        </div>
        <LiveVision snapshot={s}/>
        <footer>{present == null ? '在座未采集' : present ? '在座' : '离座'} · {posture} · 距离 {fmt(distance)} · 云台 {fmt(angle,'°')}</footer>
      </article>
      <article className="lv-field"><h3><Hand size={15}/>3D 隔空手势电场</h3>
        <canvas width={520} height={255} ref={field} aria-label="SEN0202 三维坐标"/>
        <footer>{g ? <>{g.last_label} · 凌空触碰 {g.touch_count ?? '未采集'} · 电极 {g.touched.join(' / ') || '无'}
          {g.active && <div>{['X','Y','Z'].map((k,i) => k+' '+fmt([g.x,g.y,g.z][i],'',3)).join(' · ')}</div>}
          {g.warning && <div>{g.warning}</div>}</> : d.connected ? '传感器未接入' : '未连接'}</footer>
      </article>
    </div>
    <Matrix s={s}/>
    <Events items={s.events}/>
  </section>;
}
