import { useEffect, useRef, useState } from "react";
import { BellRing, CalendarPlus, Clock, X } from "lucide-react";
import { useAuraDevice } from "../context/AuraDeviceContext";
import { api } from "../lib/api";
import { fetchAgentOverview, scheduleAgentWakeup } from "../lib/auraConsole";
import { isoDate } from "../lib/calendar";

interface AmbientNotice {
  id: string;
  kind: "wakeup" | "proactive";
  title: string;
  body: string;
  time: string;
}

/**
 * Global ambient notification pill mounted at app root.
 * Surfaces central-agent autonomous wakeups and emergent proactive notices when connected.
 */
export function AmbientProactiveBar({
  onCalendarUpdated,
}: {
  onCalendarUpdated: () => Promise<void> | void;
}) {
  const device = useAuraDevice();
  const [notice, setNotice] = useState<AmbientNotice | null>(null);
  const [busy, setBusy] = useState(false);
  const initializedRef = useRef(false);
  const seenWakeupIdsRef = useRef(new Set<string>());
  const seenEventSeqRef = useRef(0);

  useEffect(() => {
    if (device.connectionState !== "online") {
      initializedRef.current = false;
      return;
    }
    let disposed = false;

    const poll = async () => {
      const ov = await fetchAgentOverview(device.hubUrl);
      if (disposed || !ov) return;

      const firedWakeups = (ov.wakeups ?? []).filter((w) => w.status === "fired");
      const proactiveEvents = (ov.events ?? []).filter(
        (ev) => ev.kind === "proactive_report" || ev.kind === "wakeup_fired",
      );

      if (!initializedRef.current) {
        firedWakeups.forEach((w) => seenWakeupIdsRef.current.add(w.id));
        for (const ev of ov.events ?? []) {
          if (ev.seq > seenEventSeqRef.current) seenEventSeqRef.current = ev.seq;
        }
        initializedRef.current = true;
        return;
      }

      for (const w of firedWakeups) {
        if (!seenWakeupIdsRef.current.has(w.id)) {
          seenWakeupIdsRef.current.add(w.id);
          setNotice({
            id: `wakeup-${w.id}`,
            kind: "wakeup",
            title: `AURA 定时提醒 · ${w.goal}`,
            body: w.last_result || `时间到啦：${w.goal}`,
            time: new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false }),
          });
          return;
        }
      }

      for (const ev of proactiveEvents) {
        if (ev.seq > seenEventSeqRef.current) {
          seenEventSeqRef.current = ev.seq;
          const reply = String((ev.detail as Record<string, unknown>)?.reply || ev.summary || "").trim();
          if (reply) {
            setNotice({
              id: `ev-${ev.seq}`,
              kind: "proactive",
              title: "AURA 主动提醒",
              body: reply.replace(/^主动汇报\s*\([^)]*\):\s*/, ""),
              time: ev.time || new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false }),
            });
          }
        }
      }
      for (const ev of ov.events ?? []) {
        if (ev.seq > seenEventSeqRef.current) seenEventSeqRef.current = ev.seq;
      }
    };

    void poll();
    const timer = window.setInterval(() => void poll(), 4000);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, [device.connectionState, device.hubUrl]);

  if (!notice) return null;

  const handleSnooze = async () => {
    setBusy(true);
    try {
      await scheduleAgentWakeup(
        { goal: notice.title.replace(/^AURA 定时提醒 · /, ""), after_seconds: 600 },
        device.hubUrl,
      );
      setNotice(null);
    } finally {
      setBusy(false);
    }
  };

  const handleSaveToCalendar = async () => {
    setBusy(true);
    try {
      const now = new Date();
      const pad = (n: number) => String(n).padStart(2, "0");
      await api.createSchedule({
        date: isoDate(now),
        start: `${pad(now.getHours())}:${pad(now.getMinutes())}`,
        title: notice.title.replace(/^AURA 定时提醒 · /, "AURA 提醒："),
      });
      await onCalendarUpdated();
      setNotice(null);
    } finally {
      setBusy(false);
    }
  };

  const handleDismiss = () => {
    setNotice(null);
  };

  return (
    <div className="ambient-proactive-bar" role="status" aria-live="polite">
      <div className="ambient-proactive-icon">
        <BellRing size={17} />
      </div>
      <div className="ambient-proactive-copy">
        <strong>
          {notice.title} <small>{notice.time}</small>
        </strong>
        <p>{notice.body}</p>
      </div>
      <div className="ambient-proactive-actions">
        <button type="button" className="soft-button" disabled={busy} onClick={() => void handleSaveToCalendar()}>
          <CalendarPlus size={13} /> 记入日历
        </button>
        <button type="button" className="soft-button" disabled={busy} onClick={() => void handleSnooze()}>
          <Clock size={13} /> 10 分钟后
        </button>
        <button type="button" className="icon-button" onClick={handleDismiss} aria-label="知道了">
          <X size={15} />
        </button>
      </div>
    </div>
  );
}
