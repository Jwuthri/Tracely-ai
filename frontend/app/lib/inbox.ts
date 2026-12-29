export type InboxEntry = {
  id: string; revision: string; kind: "Incident"|"Audit"|"Regression"|"Cost"|"Judge"|"Autopilot";
  title: string; detail: string; agent: string; at: string; priority: "high"|"medium"|"low";
  action: string; href: string; owner: string; snoozedUntil: string|null; resolved: boolean;
};
export type InboxData = {
  project: string; agents: number; items: InboxEntry[];
  members: {id:string; name:string}[];
};
export type InboxEdit = {
  id:string; revision:string; project:string; action:"assign"|"snooze"|"resolve"|"reopen"; value?:string;
};
