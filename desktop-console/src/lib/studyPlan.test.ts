import { beforeEach, describe, expect, it } from "vitest";
import {
  GOAL_TEMPLATES,
  STUDY_KEY,
  createGoalFromTemplate,
  daysRemaining,
  isTaskCompleted,
  loadStudyState,
  progressFor,
  reminderDue,
  taskKey,
  tasksForDate,
  validateDailyPlans,
} from "./studyPlan";

describe("generic personal goal & plan engine", () => {
  beforeEach(() => localStorage.clear());

  it("starts clean without hardcoded private exam data and creates goals from templates", () => {
    const initial = loadStudyState();
    expect(initial.goals).toEqual([]);
    expect(tasksForDate("2026-12-26", initial)).toEqual([]);

    const goal = createGoalFromTemplate(GOAL_TEMPLATES[0].id, "AURA-X5 冲刺");
    const nextState = { ...initial, goals: [goal], activeGoalId: goal.id };
    const tasks = tasksForDate("2026-12-26", nextState);
    expect(tasks.length).toBe(GOAL_TEMPLATES[0].defaultTasks.length);
    expect(tasks.reduce((n, t) => n + t.minutes, 0)).toBe(135);
    expect(daysRemaining("2026-12-30", "2026-12-26")).toBe(4);
  });

  it("supports per-date custom overrides while validating task schema", () => {
    const goal = createGoalFromTemplate("daily-rhythm");
    const state = { ...loadStudyState(), goals: [goal], activeGoalId: goal.id };
    const custom = { id: "demo-1", time: "14:00", title: "原型评审", detail: "完成全流程联调", minutes: 60 };
    state.dailyPlans = validateDailyPlans({
      "2026-12-26": [custom],
      "2026-12-27": [{ ...custom, time: "25:00" }],
    });
    state.completed[taskKey("2026-12-26", "demo-1", goal.id)] = true;

    expect(tasksForDate("2026-12-26", state)).toEqual([custom]);
    expect(progressFor("2026-12-26", state)).toEqual({ total: 1, done: 1 });
    expect(isTaskCompleted("2026-12-26", "demo-1", state)).toBe(true);
    expect(tasksForDate("2026-12-27", state).length).toBe(goal.defaultTasks.length);
  });

  it("persists goals and per-date completion across reloads", () => {
    const goal = createGoalFromTemplate("exam-prep", "英语口语提升");
    const state = { ...loadStudyState(), goals: [goal], activeGoalId: goal.id };
    const firstId = goal.defaultTasks[0].id;
    state.completed[taskKey("2026-12-26", firstId, goal.id)] = true;
    localStorage.setItem(STUDY_KEY, JSON.stringify(state));

    const reloaded = loadStudyState();
    expect(reloaded.goals).toHaveLength(1);
    expect(reloaded.goals[0].name).toBe("英语口语提升");
    expect(progressFor("2026-12-26", reloaded).done).toBe(1);
    expect(progressFor("2026-12-27", reloaded).done).toBe(0);
  });

  it("only reminds once per day after configured time when tasks remain unfinished", () => {
    const goal = createGoalFromTemplate("project-sprint");
    const state = { ...loadStudyState(), goals: [goal], activeGoalId: goal.id, reminderTime: "09:00" };
    expect(reminderDue(new Date(2026, 11, 26, 8, 59), state)).toBe(false);
    expect(reminderDue(new Date(2026, 11, 26, 9, 0), state)).toBe(true);
    expect(reminderDue(new Date(2026, 11, 26, 9, 5), { ...state, lastReminder: "2026-12-26" })).toBe(false);
    expect(reminderDue(new Date(2026, 11, 26, 9, 5), { ...state, enabled: false })).toBe(false);

    for (const t of tasksForDate("2026-12-26", state)) {
      state.completed[taskKey("2026-12-26", t.id, goal.id)] = true;
    }
    expect(reminderDue(new Date(2026, 11, 26, 9, 5), state)).toBe(false);
  });
});
