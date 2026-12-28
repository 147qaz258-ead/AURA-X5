import { isoDate } from "./calendar";

export type StudyTask = {
  id: string;
  time: string;
  title: string;
  detail: string;
  minutes: number;
};

export interface GoalMilestone {
  id: string;
  date: string;
  title: string;
}

export interface GoalPlan {
  id: string;
  name: string;
  summary: string;
  targetDate: string;
  defaultTasks: StudyTask[];
  milestones: GoalMilestone[];
  createdAt: string;
}

export type StudyState = {
  goals: GoalPlan[];
  activeGoalId: string | null;
  completed: Record<string, boolean>;
  enabled: boolean;
  reminderTime: string;
  lastReminder: string;
  dailyPlans?: Record<string, StudyTask[]>;
};

export const STUDY_KEY = "aura.goal-plans.v2";
export const LEGACY_STUDY_KEY = "personal-timeline.study-plan.v1";

export interface GoalTemplate {
  id: string;
  name: string;
  badge: string;
  summary: string;
  offsetDays: number;
  defaultTasks: StudyTask[];
}

export const GOAL_TEMPLATES: GoalTemplate[] = [
  {
    id: "project-sprint",
    name: "项目研发冲刺",
    badge: "项目推进",
    summary: "拆解核心里程碑、每日深度开发与收尾复盘，保持稳定交付节奏。",
    offsetDays: 30,
    defaultTasks: [
      { id: "plan-sync", time: "09:30", title: "梳理今日核心目标", detail: "明确 1-2 项最关键的可交付产物", minutes: 15 },
      { id: "deep-build", time: "10:00", title: "深度研发与实现", detail: "屏蔽干扰，集中攻克核心模块", minutes: 90 },
      { id: "verify-wrap", time: "17:00", title: "测试验证与进度复盘", detail: "记录阻塞项并安排明日衔接点", minutes: 30 },
    ],
  },
  {
    id: "daily-rhythm",
    name: "个人自律与习惯",
    badge: "日常节奏",
    summary: "结合阅读、运动与晚间回顾，建立可持续的每日高能量习惯。",
    offsetDays: 21,
    defaultTasks: [
      { id: "morning-focus", time: "08:30", title: "晨间规划与阅读", detail: "确定今日三件大事并阅读 20 分钟", minutes: 30 },
      { id: "exercise", time: "18:30", title: "体能锻炼 / 户外步行", detail: "离开屏幕舒展身心，保持精力", minutes: 40 },
      { id: "evening-journal", time: "21:30", title: "晚间时间复盘", detail: "回顾今天的重要收获与明日提醒", minutes: 15 },
    ],
  },
  {
    id: "exam-prep",
    name: "通用备考学习",
    badge: "学习提升",
    summary: "适用于任何资格认证、语言或专业课程备考，科目与时间均可自由修改。",
    offsetDays: 60,
    defaultTasks: [
      { id: "core-study", time: "09:00", title: "核心知识点精学", detail: "按章节整理笔记并标记难点", minutes: 60 },
      { id: "practice-set", time: "14:30", title: "专项练习与限时测验", detail: "独立完成习题，及时核对思路", minutes: 60 },
      { id: "mistake-review", time: "20:00", title: "错题与高频考点复盘", detail: "总结失分原因，巩固薄弱环节", minutes: 30 },
    ],
  },
];

function futureDate(days: number, from = new Date()): string {
  const next = new Date(from.getFullYear(), from.getMonth(), from.getDate() + days);
  return isoDate(next);
}

export function createGoalFromTemplate(templateId: string, customName?: string): GoalPlan {
  const tpl = GOAL_TEMPLATES.find((item) => item.id === templateId);
  const now = new Date();
  const id = `goal-${crypto.randomUUID().slice(0, 8)}`;
  if (!tpl) {
    return {
      id,
      name: customName?.trim() || "我的新目标",
      summary: "自定义目标，可随时添加每日任务与阶段节点。",
      targetDate: futureDate(30, now),
      defaultTasks: [],
      milestones: [],
      createdAt: now.toISOString(),
    };
  }
  return {
    id,
    name: customName?.trim() || tpl.name,
    summary: tpl.summary,
    targetDate: futureDate(tpl.offsetDays, now),
    defaultTasks: tpl.defaultTasks.map((t) => ({ ...t })),
    milestones: [
      { id: `ms-${id}-1`, date: futureDate(Math.max(7, Math.round(tpl.offsetDays / 2)), now), title: "中期检查点" },
      { id: `ms-${id}-2`, date: futureDate(tpl.offsetDays, now), title: `${customName?.trim() || tpl.name} · 目标达成日` },
    ],
    createdAt: now.toISOString(),
  };
}

export function validateDailyPlans(value: unknown): Record<string, StudyTask[]> {
  const result: Record<string, StudyTask[]> = {};
  if (!value || typeof value !== "object" || Array.isArray(value)) return result;
  for (const [date, tasks] of Object.entries(value)) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || !Array.isArray(tasks) || !tasks.length || tasks.length > 20) continue;
    const ids = new Set<string>();
    const valid = tasks.every(
      (t) =>
        t &&
        typeof t.id === "string" &&
        /^[a-zA-Z0-9_-]{1,50}$/.test(t.id) &&
        !ids.has(t.id) &&
        !!ids.add(t.id) &&
        typeof t.time === "string" &&
        /^([01]\d|2[0-3]):[0-5]\d$/.test(t.time) &&
        typeof t.title === "string" &&
        t.title.trim().length > 0 &&
        t.title.length <= 100 &&
        typeof t.detail === "string" &&
        t.detail.length <= 1500 &&
        Number.isInteger(t.minutes) &&
        t.minutes >= 0 &&
        t.minutes <= 480,
    );
    if (valid) result[date] = tasks;
  }
  return result;
}

export function getActiveGoal(state: StudyState): GoalPlan | null {
  if (!state.goals.length) return null;
  return state.goals.find((g) => g.id === state.activeGoalId) ?? state.goals[0];
}

export function tasksForDate(date: string, state?: StudyState): StudyTask[] {
  if (!state) return [];
  if (state.dailyPlans?.[date]) return state.dailyPlans[date];
  const goal = getActiveGoal(state);
  if (!goal) return [];
  return goal.defaultTasks;
}

export const taskKey = (date: string, id: string, goalId?: string | null) =>
  goalId ? `${goalId}:${date}:${id}` : `${date}:${id}`;

export function isTaskCompleted(date: string, id: string, state: StudyState): boolean {
  const goalId = getActiveGoal(state)?.id;
  return Boolean(
    (goalId && state.completed[taskKey(date, id, goalId)]) || state.completed[taskKey(date, id)],
  );
}

export function progressFor(date: string, state: StudyState): { total: number; done: number } {
  const tasks = tasksForDate(date, state);
  return {
    total: tasks.length,
    done: tasks.filter((t) => isTaskCompleted(date, t.id, state)).length,
  };
}

export function loadStudyState(): StudyState {
  const defaults: StudyState = {
    goals: [],
    activeGoalId: null,
    completed: {},
    enabled: true,
    reminderTime: "09:00",
    lastReminder: "",
    dailyPlans: {},
  };
  try {
    const raw = localStorage.getItem(STUDY_KEY);
    if (raw) {
      const data = JSON.parse(raw) as Partial<StudyState> | null;
      if (data && typeof data === "object") {
        const goals = Array.isArray(data.goals)
          ? data.goals.filter(
              (g): g is GoalPlan =>
                Boolean(g && typeof g.id === "string" && typeof g.name === "string" && Array.isArray(g.defaultTasks)),
            )
          : [];
        const activeGoalId =
          typeof data.activeGoalId === "string" && goals.some((g) => g.id === data.activeGoalId)
            ? data.activeGoalId
            : goals[0]?.id ?? null;
        return {
          goals,
          activeGoalId,
          completed:
            data.completed && typeof data.completed === "object" && !Array.isArray(data.completed)
              ? data.completed
              : {},
          enabled: typeof data.enabled === "boolean" ? data.enabled : true,
          reminderTime:
            typeof data.reminderTime === "string" && /^([01]\d|2[0-3]):[0-5]\d$/.test(data.reminderTime)
              ? data.reminderTime
              : "09:00",
          lastReminder: typeof data.lastReminder === "string" ? data.lastReminder : "",
          dailyPlans: validateDailyPlans(data.dailyPlans),
        };
      }
    }

    // Smoothly migrate any legacy custom dailyPlans / preferences without carrying over hardcoded personal exam data.
    const legacyRaw = localStorage.getItem(LEGACY_STUDY_KEY);
    if (legacyRaw) {
      const legacy = JSON.parse(legacyRaw) as Record<string, unknown> | null;
      if (legacy && typeof legacy === "object") {
        return {
          ...defaults,
          completed:
            legacy.completed && typeof legacy.completed === "object" && !Array.isArray(legacy.completed)
              ? (legacy.completed as Record<string, boolean>)
              : {},
          enabled: typeof legacy.enabled === "boolean" ? legacy.enabled : true,
          reminderTime:
            typeof legacy.reminderTime === "string" && /^([01]\d|2[0-3]):[0-5]\d$/.test(legacy.reminderTime)
              ? legacy.reminderTime
              : "09:00",
          dailyPlans: validateDailyPlans(legacy.dailyPlans),
        };
      }
    }
  } catch {
    return defaults;
  }
  return defaults;
}

export function reminderDue(now: Date, state: StudyState): boolean {
  const date = isoDate(now);
  const time = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
  const p = progressFor(date, state);
  return state.enabled && p.total > 0 && p.total > p.done && state.lastReminder !== date && time >= state.reminderTime;
}

export function daysRemaining(targetDate: string, today: string): number {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(targetDate)) return 0;
  return Math.max(0, Math.round((Date.parse(targetDate) - Date.parse(today)) / 86_400_000));
}
