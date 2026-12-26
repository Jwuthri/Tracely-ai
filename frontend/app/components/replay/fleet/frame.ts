import { layoutOffice, type phoneStateAt, type Pose } from "../office";
import { isCustomer, type ReplayActor, type PlayEvent } from "../timeline";

export type StudioPose = Pose & { phone: ReturnType<typeof phoneStateAt> };

export type Frame = {
  poses: Map<string, StudioPose>;
  events: PlayEvent[];
  t: number;
  playing: boolean;
  followId?: string;
  selectedId?: string;
  alarmId?: string;
  pong: boolean;
};

export function accent(actor: ReplayActor, index: number) {
  const colors = ["#60eaf2", "#b69aff", "#73edb4", "#ff96b4", "#85baff", "#ff925c"];
  return isCustomer(actor) ? "#ffd076" : colors[index % colors.length];
}

export function activity(p: StudioPose) {
  if (p.phone === "talking") return "Delegating";
  if (p.phone === "ringing") return "Incoming handoff";
  if (p.action) return `${p.action.kind} · ${p.action.name}`;
  if (p.working) return "Working";
  if (p.at === "counter") return "At reception";
  if (p.at === "break") return "On break";
  return "Idle";
}

// Scene-only seating. The shared 2D layout has a shallower footprint and
// permits both overflow roots and children to occupy its second row.
export function studioLayout(actors: ReplayActor[]) {
  const layout = layoutOffice(actors);
  const staff = actors.filter(a => !isCustomer(a));
  if (staff.length === 1) {
    layout.desks[staff[0].id] = { x: 50, y: 56 };
    layout.deskScale = 1.28;
  } else if (staff.filter(a => !a.parent).length > 4 || staff.length > 13) {
    const columns = Math.max(4, Math.ceil(Math.sqrt(staff.length * 1.3)));
    const rows = Math.ceil(staff.length / columns);
    const dx = 60 / columns;
    const dy = 62 / rows;
    layout.deskScale = Math.min(1, dx / 15, dy / 20);
    staff.forEach((a, i) => {
      const row = Math.floor(i / columns);
      const count = Math.min(columns, staff.length - row * columns);
      layout.desks[a.id] = {
        x: 55 + (i % columns - (count - 1) / 2) * dx,
        y: 32 + (row + 0.38) * dy,
      };
    });
  }
  return layout;
}
