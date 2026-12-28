import type { DeliveryFormat, TimelineEvent } from "../types";

export type OpportunityMilestone = "registration_start" | "deadline" | "waiting" | "accepted";

export function opportunityMilestone(event: TimelineEvent): OpportunityMilestone | undefined {
  if (event.applicationStatus === "rejected") return undefined;
  if (event.radarOpportunityId) {
    if (event.radarEventKind === "registration_start") return "registration_start";
    if (event.radarEventKind === "deadline") return "deadline";
    if (event.radarEventKind === "result_date") return event.applicationStatus === "accepted" ? "accepted" : "waiting";
    return undefined;
  }
  if (event.project !== "赛事计划") return undefined;
  const anchor = event.anchor ?? "";
  if (/结果公布|结果公示|名单公布|入围公布|入选/.test(anchor)) return event.applicationStatus === "accepted" ? "accepted" : "waiting";
  if (/^(报名开始|报名开启|预报名开始|报名开放)/.test(anchor)) return "registration_start";
  if (/^(报名|预报名|参会报名|组队截止|资格确认截止)/.test(anchor)) return "deadline";
  return undefined;
}

export function opportunityFormat(event: TimelineEvent): DeliveryFormat {
  if (event.deliveryFormat && event.deliveryFormat !== "unknown") return event.deliveryFormat;
  if (event.project !== "赛事计划") return "unknown";
  const text = event.title + "；" + event.summary;
  const online = /全程线上|全球线上|免费线上|线上(?:初赛|开发|赛事|挑战赛|黑客松|创作赛|举行|举办|参赛)|(?:比赛|赛事|挑战赛)[，、：:\s]+线上/.test(text);
  const offline = /线下(?:场|硬件|黑客松|创造竞赛|决赛|创业|活动|答辩|举行|举办)|现场(?:测试|路演|展示|答辩)|(?:赴|在)(?:上海|深圳|青岛|重庆|佛山).{0,15}(?:路演|举行|举办)|深圳决赛|上海张江科学会堂|上海西岸N馆/.test(text);
  return online && offline ? "hybrid" : offline ? "offline" : online ? "online" : "unknown";
}

export const opportunityFormatLabels = {offline: "线下", online: "线上", hybrid: "混合", unknown: "待核实"} as const;
export const opportunityMilestoneLabels = {registration_start: "报名开始", deadline: "报名截止", waiting: "结果公布", accepted: "已入选"} as const;
