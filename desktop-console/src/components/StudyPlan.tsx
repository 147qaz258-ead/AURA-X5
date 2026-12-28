import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { Plus, Sparkles, Target, Trash2, X } from "lucide-react";
import { isoDate } from "../lib/calendar";
import {
  GOAL_TEMPLATES,
  STUDY_KEY,
  createGoalFromTemplate,
  daysRemaining,
  getActiveGoal,
  isTaskCompleted,
  loadStudyState,
  progressFor,
  reminderDue,
  taskKey,
  tasksForDate,
  validateDailyPlans,
  type GoalPlan,
  type StudyState,
  type StudyTask,
} from "../lib/studyPlan";
import { ModalFrame } from "./ModalFrame";
import "./studyPlan.css";

export function useStudyPlan() {
  const [state, setState] = useState(loadStudyState);
  const [today, setToday] = useState(() => isoDate(new Date()));
  const [notice, setNotice] = useState<string | null>(null);
  const [storageError, setStorageError] = useState(false);
  const latest = useRef(state);
  latest.current = state;

  useEffect(() => {
    try {
      localStorage.setItem(STUDY_KEY, JSON.stringify(state));
      setStorageError(false);
    } catch {
      setStorageError(true);
    }
  }, [state]);

  useEffect(() => {
    const check = () => {
      const now = new Date();
      const date = isoDate(now);
      const current = latest.current;
      setToday(date);
      if (!reminderDue(now, current)) return;
      const next = { ...current, lastReminder: date };
      latest.current = next;
      setState(next);
      setNotice(date);
    };
    check();
    const timer = window.setInterval(check, 15_000);
    window.addEventListener("focus", check);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", check);
    };
  }, []);

  useEffect(() => {
    if (!window.__TAURI_INTERNALS__) return;
    let active = true;
    const refresh = async () => {
      try {
        const dailyPlans = validateDailyPlans(await invoke("read_daily_study_plans"));
        if (active && Object.keys(dailyPlans).length > 0) {
          setState((s) => ({
            ...s,
            dailyPlans: { ...dailyPlans, ...(s.dailyPlans ?? {}) },
          }));
        }
      } catch {
        // Keep local goal plans when optional desktop override files are absent.
      }
    };
    void refresh();
    const timer = window.setInterval(refresh, 60_000);
    window.addEventListener("focus", refresh);
    return () => {
      active = false;
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
    };
  }, []);

  const toggle = (date: string, id: string) =>
    setState((s) => {
      const goalId = getActiveGoal(s)?.id;
      const key = taskKey(date, id, goalId);
      const wasDone = isTaskCompleted(date, id, s);
      const nextCompleted = { ...s.completed, [key]: !wasDone };
      if (wasDone) delete nextCompleted[taskKey(date, id)];
      return { ...s, completed: nextCompleted };
    });

  return { state, setState, today, notice, dismiss: () => setNotice(null), toggle, storageError };
}

export function StudyPlanPanel({
  date,
  state,
  onToggle,
  onDeleteTask,
  onOpen,
}: {
  date: string;
  state: StudyState;
  onToggle: (date: string, id: string) => void;
  onDeleteTask?: (id: string) => void;
  onOpen?: () => void;
}) {
  const tasks = tasksForDate(date, state);
  if (!tasks.length) return null;
  const p = progressFor(date, state);
  const activeGoal = getActiveGoal(state);
  const milestone = activeGoal?.milestones.find((m) => m.date === date);

  return (
    <section className="study-panel" aria-label="当天目标任务">
      <div className="study-heading">
        <strong>{state.dailyPlans?.[date] ? "当日定制清单" : "每日计划清单"}</strong>
        <span>
          {p.done}/{p.total} 完成 · {tasks.reduce((n, t) => n + t.minutes, 0)} 分钟
        </span>
      </div>
      <div className="study-track">
        <i style={{ width: `${(p.done / p.total) * 100}%` }} />
      </div>
      {milestone && <p className="study-milestone">重要节点：{milestone.title}</p>}
      {tasks.map((t) => (
        <div className="study-task-row" key={t.id}>
          <label className="study-task">
            <input
              type="checkbox"
              checked={isTaskCompleted(date, t.id, state)}
              onChange={() => onToggle(date, t.id)}
            />
            <time>{t.time}</time>
            <span>
              <strong>{t.title}</strong>
              {t.detail && <small>{t.detail}</small>}
            </span>
            {t.minutes > 0 && <small>{t.minutes} 分</small>}
          </label>
          {onDeleteTask && (
            <button
              type="button"
              className="study-task-remove"
              aria-label={`删除任务 ${t.title}`}
              title="删除此任务"
              onClick={() => onDeleteTask(t.id)}
            >
              <Trash2 size={14} />
            </button>
          )}
        </div>
      ))}
      {onOpen && (
        <button type="button" className="soft-button" onClick={onOpen}>
          管理目标与提醒设置
        </button>
      )}
    </section>
  );
}

export function StudyPlanDialog({
  date,
  today,
  state,
  onClose,
  onToggle,
  onSettings,
  storageError,
  embedded = false,
}: {
  date: string;
  today: string;
  state: StudyState;
  onClose: () => void;
  onToggle: (date: string, id: string) => void;
  onSettings: (fn: (s: StudyState) => StudyState) => void;
  storageError: boolean;
  embedded?: boolean;
}) {
  const [day, setDay] = useState(date);
  const [creatingGoal, setCreatingGoal] = useState(false);
  const [goalName, setGoalName] = useState("");
  const [goalSummary, setGoalSummary] = useState("");
  const [goalTargetDate, setGoalTargetDate] = useState(() => {
    const next = new Date();
    next.setDate(next.getDate() + 30);
    return isoDate(next);
  });

  const [newTaskTime, setNewTaskTime] = useState("09:00");
  const [newTaskTitle, setNewTaskTitle] = useState("");
  const [newTaskDetail, setNewTaskDetail] = useState("");
  const [newTaskMinutes, setNewTaskMinutes] = useState("30");
  const [taskScope, setTaskScope] = useState<"day" | "template">("template");

  const activeGoal = getActiveGoal(state);
  const tasks = tasksForDate(day, state);
  const daysLeft = activeGoal ? daysRemaining(activeGoal.targetDate, today) : 0;

  const applyTemplate = (templateId: string) => {
    const created = createGoalFromTemplate(templateId);
    onSettings((s) => ({
      ...s,
      goals: [created, ...s.goals],
      activeGoalId: created.id,
    }));
    setCreatingGoal(false);
  };

  const handleCreateCustomGoal = () => {
    const trimmed = goalName.trim();
    if (!trimmed) return;
    const created: GoalPlan = {
      id: `goal-${crypto.randomUUID().slice(0, 8)}`,
      name: trimmed,
      summary: goalSummary.trim() || "自定义个人目标计划。",
      targetDate: goalTargetDate,
      defaultTasks: [],
      milestones: [{ id: `ms-${Date.now()}`, date: goalTargetDate, title: `${trimmed} · 目标日期` }],
      createdAt: new Date().toISOString(),
    };
    onSettings((s) => ({
      ...s,
      goals: [created, ...s.goals],
      activeGoalId: created.id,
    }));
    setGoalName("");
    setGoalSummary("");
    setCreatingGoal(false);
  };

  const handleDeleteGoal = (goalId: string) => {
    if (!window.confirm("确定删除这个目标计划吗？这不会影响你的日历时间记忆。")) return;
    onSettings((s) => {
      const remaining = s.goals.filter((g) => g.id !== goalId);
      return {
        ...s,
        goals: remaining,
        activeGoalId: s.activeGoalId === goalId ? remaining[0]?.id ?? null : s.activeGoalId,
      };
    });
  };

  const handleAddTask = () => {
    const title = newTaskTitle.trim();
    if (!title) return;
    const minutes = Math.max(0, Math.min(480, Math.round(Number(newTaskMinutes) || 30)));
    const task: StudyTask = {
      id: `t-${Date.now().toString(36)}`,
      time: /^\d{2}:\d{2}$/.test(newTaskTime) ? newTaskTime : "09:00",
      title,
      detail: newTaskDetail.trim(),
      minutes,
    };

    onSettings((s) => {
      if (taskScope === "day" || !activeGoal) {
        const current = tasksForDate(day, s);
        return {
          ...s,
          dailyPlans: {
            ...(s.dailyPlans ?? {}),
            [day]: [...current, task].sort((a, b) => a.time.localeCompare(b.time)),
          },
        };
      }
      return {
        ...s,
        goals: s.goals.map((g) =>
          g.id === activeGoal.id
            ? { ...g, defaultTasks: [...g.defaultTasks, task].sort((a, b) => a.time.localeCompare(b.time)) }
            : g,
        ),
      };
    });
    setNewTaskTitle("");
    setNewTaskDetail("");
  };

  const handleDeleteTask = (taskId: string) => {
    onSettings((s) => {
      if (s.dailyPlans?.[day]) {
        const nextDayTasks = s.dailyPlans[day].filter((t) => t.id !== taskId);
        const nextDaily = { ...s.dailyPlans };
        if (nextDayTasks.length) nextDaily[day] = nextDayTasks;
        else delete nextDaily[day];
        return { ...s, dailyPlans: nextDaily };
      }
      if (!activeGoal) return s;
      return {
        ...s,
        goals: s.goals.map((g) =>
          g.id === activeGoal.id ? { ...g, defaultTasks: g.defaultTasks.filter((t) => t.id !== taskId) } : g,
        ),
      };
    });
  };

  const body = (
    <>
      <header className="study-dialog-header">
        <div className="study-dialog-title">
          <div className="study-dialog-mark"><Target size={20} /></div>
          <div>
            <h2>{activeGoal ? activeGoal.name : "目标与计划"}</h2>
            <small>
              {activeGoal
                ? `目标日期 ${activeGoal.targetDate} · 剩余 ${daysLeft} 天`
                : "自由定制你的个人目标、里程碑与每日行动清单"}
            </small>
          </div>
        </div>
        <div className="study-dialog-actions">
          <button type="button" className="secondary-button" onClick={() => setCreatingGoal((v) => !v)}>
            <Plus size={14} /> {creatingGoal ? "取消新建" : "新建目标"}
          </button>
          {!embedded && (
            <button type="button" className="icon-button" onClick={onClose} aria-label="关闭">
              <X size={18} />
            </button>
          )}
        </div>
      </header>

      <div className="study-dialog-scroll">
        {state.goals.length > 0 && (
          <div className="goal-switcher" role="tablist" aria-label="我的目标">
            {state.goals.map((g) => (
              <div key={g.id} className={`goal-pill ${activeGoal?.id === g.id ? "active" : ""}`}>
                <button
                  type="button"
                  onClick={() => onSettings((s) => ({ ...s, activeGoalId: g.id }))}
                >
                  {g.name}
                </button>
                <button
                  type="button"
                  className="goal-pill-delete"
                  aria-label={`删除目标 ${g.name}`}
                  onClick={() => handleDeleteGoal(g.id)}
                >
                  <X size={12} />
                </button>
              </div>
            ))}
          </div>
        )}

        {(creatingGoal || !activeGoal) && (
          <section className="goal-onboarding-box">
            <div className="goal-onboarding-head">
              <strong><Sparkles size={15} /> {activeGoal ? "新建一个目标计划" : "创建你的第一个目标计划"}</strong>
              <p>选择一套模板立即开始，或从空白创建完全属于你自己的计划。</p>
            </div>
            <div className="goal-template-grid">
              {GOAL_TEMPLATES.map((tpl) => (
                <button
                  type="button"
                  key={tpl.id}
                  className="goal-template-card"
                  onClick={() => applyTemplate(tpl.id)}
                >
                  <span className="goal-template-badge">{tpl.badge}</span>
                  <strong>{tpl.name}</strong>
                  <p>{tpl.summary}</p>
                  <small>预设 {tpl.defaultTasks.length} 项可编辑日常任务</small>
                </button>
              ))}
            </div>

            <div className="goal-custom-form">
              <strong>自定义空白目标</strong>
              <div className="goal-custom-row">
                <input
                  aria-label="目标名称"
                  value={goalName}
                  onChange={(e) => setGoalName(e.target.value)}
                  placeholder="例如：完成 AURA-X5 硬件原型 / 养成早起阅读习惯"
                />
                <input
                  aria-label="目标日期"
                  type="date"
                  value={goalTargetDate}
                  onChange={(e) => setGoalTargetDate(e.target.value)}
                />
              </div>
              <input
                aria-label="目标说明"
                value={goalSummary}
                onChange={(e) => setGoalSummary(e.target.value)}
                placeholder="目标说明（选填）"
              />
              <button
                type="button"
                className="primary-button"
                disabled={!goalName.trim()}
                onClick={handleCreateCustomGoal}
              >
                <Plus size={15} /> 创建自定义目标
              </button>
            </div>
          </section>
        )}

        {activeGoal && !creatingGoal && (
          <>
            {activeGoal.summary && <p className="study-goals">{activeGoal.summary}</p>}
            <div className="study-date-bar">
              <input
                aria-label="计划日期"
                type="date"
                value={day}
                onChange={(e) => setDay(e.target.value)}
              />
              <button type="button" className="soft-button" onClick={() => setDay(today)}>
                今天
              </button>
            </div>

            <StudyPlanPanel
              date={day}
              state={state}
              onToggle={onToggle}
              onDeleteTask={handleDeleteTask}
            />

            {!tasks.length && (
              <div className="study-empty-day">
                当天还没有安排任务，请在下方添加一项每日固定任务或当日临时任务。
              </div>
            )}

            <section className="study-add-task">
              <div className="study-add-head">
                <strong>添加任务</strong>
                <div className="study-scope-switch">
                  <button
                    type="button"
                    className={taskScope === "template" ? "active" : ""}
                    onClick={() => setTaskScope("template")}
                  >
                    加入每日计划
                  </button>
                  <button
                    type="button"
                    className={taskScope === "day" ? "active" : ""}
                    onClick={() => setTaskScope("day")}
                  >
                    仅限 {day} 当日
                  </button>
                </div>
              </div>
              <div className="study-add-grid">
                <input
                  aria-label="任务时间"
                  type="time"
                  value={newTaskTime}
                  onChange={(e) => setNewTaskTime(e.target.value)}
                />
                <input
                  aria-label="任务标题"
                  value={newTaskTitle}
                  onChange={(e) => setNewTaskTitle(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") handleAddTask();
                  }}
                  placeholder="任务标题（如：核心功能开发）"
                />
                <div className="study-minutes-field">
                  <input
                    aria-label="预计分钟"
                    type="number"
                    min={0}
                    max={480}
                    value={newTaskMinutes}
                    onChange={(e) => setNewTaskMinutes(e.target.value)}
                    placeholder="30"
                  />
                  <span>分钟</span>
                </div>
              </div>
              <div className="study-add-footer">
                <input
                  aria-label="任务备注"
                  value={newTaskDetail}
                  onChange={(e) => setNewTaskDetail(e.target.value)}
                  placeholder="补充说明（选填）"
                />
                <button
                  type="button"
                  className="primary-button"
                  disabled={!newTaskTitle.trim()}
                  onClick={handleAddTask}
                >
                  <Plus size={14} /> 添加
                </button>
              </div>
            </section>
          </>
        )}

        <section className="study-settings">
          <h3>每日提醒</h3>
          <div className="study-reminder-row">
            <label>
              <input
                type="checkbox"
                checked={state.enabled}
                onChange={(e) => onSettings((s) => ({ ...s, enabled: e.target.checked }))}
              />
              启用每日未完成提醒
            </label>
            <label>
              提醒时间
              <input
                type="time"
                aria-label="每日提醒时间"
                value={state.reminderTime}
                onChange={(e) => {
                  const value = e.target.value;
                  if (value) onSettings((s) => ({ ...s, reminderTime: value }));
                }}
              />
            </label>
          </div>
          <small>按电脑本地时间检查当天未完成任务，仅在应用运行期间提醒。</small>
          {storageError && <p role="alert">本地存储不可用，完成状态可能无法保留。</p>}
        </section>
      </div>
    </>
  );

  if (embedded) {
    return (
      <section className="study-workspace-page" aria-label="目标与计划">
        {body}
      </section>
    );
  }

  return (
    <ModalFrame onClose={onClose} className="study-modal">
      {body}
    </ModalFrame>
  );
}
