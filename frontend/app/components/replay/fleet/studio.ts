import type { OfficeLayout, Pt } from "../office";
import { paint, type Kit } from "./models";

export const worldX = (x: number) => (x - 50) * 0.18;
export const worldZ = (y: number) => (y - 59) * 0.13;
const iron = "#28334c";
const oak = "#e3a174";
const snow = "#eaf4ff";
const mint = "#76f9ed";

// A continuous panorama behind the mullions. Seeded so resizing and scrubbing
// never change which windows are lit.
function skyline() {
  return paint(2048, 384, (ctx) => {
    let seed = 13;
    const rand = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    const g = ctx.createLinearGradient(0, 0, 0, 330);
    ["#302b76", "#865edd", "#ff9caa", "#ffbf83"].forEach((c, i) => g.addColorStop(i / 3, c));
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, 2048, 384);
    ctx.fillStyle = "#ffefdc";
    for (let i = 0; i < 170; i++) ctx.fillRect(rand() * 2048, rand() * 166, 2, 2);
    ctx.shadowColor = "#ffba89";
    ctx.shadowBlur = 50;
    ctx.beginPath();
    ctx.arc(424, 138, 72, 0, Math.PI * 2);
    ctx.fill();
    ctx.shadowBlur = 0;
    ["#795da7", "#49468a", "#252e60"].forEach((color, layer) => {
      for (let x = 0; x < 2048;) {
        const w = 48 + rand() * 90;
        const top = 95 + 70 * layer + rand() * 160;
        ctx.fillStyle = color;
        ctx.fillRect(x, top, w, 384);
        ctx.fillRect(x + w / 3, top - 12, w / 3, 14);
        if (rand() > 0.65) ctx.fillRect(x + w / 2, top - 62, 4, 64);
        for (let y = top + 14; y < 384; y += 19) {
          for (let j = 9; j < w - 8; j += 18) {
            if (rand() < 0.57) continue;
            ctx.fillStyle = rand() > 0.45 ? "#ffc991" : "#abb6ff";
            ctx.fillRect(x + j, y, 8, 9);
          }
        }
        x += w + rand() * 9;
      }
    });
  });
}

export function studio(k: Kit, layout: OfficeLayout, deskIds: string[]) {
  const { group, fixed, moving, box, shell, orb, drum, light, bulb, shadow } = k;
  // Cutaway plinth, chamfered rim and inset floor panels.
  shell(fixed, "#202c49", 0, -0.44, 0, 19.3, 0.76, 11.7);
  shell(fixed, "#5583b2", 0, -0.28, 0, 19.34, 0.085, 11.74);
  box(fixed, "#4e607e", 0, -0.1, 0, 19, 0.16, 11.4);
  for (let i = 0; i < 10; i++) {
    for (let j = 0; j < 6; j++) {
      box(fixed, (i + j) % 2 ? "#8195b0" : "#889bb4", (i - 4.5) * 1.9, -0.035, (j - 2.5) * 1.9, 1.88, 0.07, 1.88);
    }
  }
  for (const side of [-1, 1]) {
    box(fixed, iron, side * 9.4, 0.24, 0, 0.28, 0.52, 11.5);
    light(fixed, mint, side * 9.4, 0.51, 0, 0.08, 0.025, 11.25);
    light(fixed, mint, side * 6.75, -0.28, 5.88, 1.75, 0.06, 0.035);
    box(fixed, iron, side * 9.38, 1.75, -4.48, 0.32, 3.5, 2.46);
    for (let i = 0; i < 6; i++) {
      box(fixed, "#63688a", side * 9.18, 1.84, -5.42 + i * 0.38, 0.12, 3.1, 0.17);
    }
  }
  box(fixed, iron, 0, 1.76, -5.62, 18.9, 3.6, 0.34);
  k.mural(skyline())(fixed, "#ffffff", 0, 1.98, -5.43, 18.5, 2.75, 1);
  for (let i = -4; i <= 4; i++) box(fixed, iron, i * 2.3, 1.99, -5.36, 0.105, 2.92, 0.17);
  box(fixed, iron, 0, 0.64, -5.24, 18.8, 0.14, 0.58);
  light(fixed, "#ffbb90", 0, 0.5, -5.12, 18.5, 0.055, 0.06);
  box(fixed, "#465178", 0, 3.56, -5.56, 19.08, 0.14, 0.53);

  const plant = (x: number, z: number, s = 1) => {
    const pot = group(fixed, x, 0, z);
    pot.scale.setScalar(s);
    shadow(pot, 0, 0, 1.7, 1.4);
    drum(pot, snow, 0, 0.37, 0, 0.78, 0.68, 0.78);
    drum(pot, "#26334d", 0, 0.72, 0, 0.7, 0.04, 0.7);
    for (let i = 0; i < 9; i++) {
      const leaf = group(pot, 0, 0.69, 0);
      leaf.rotation.y = i * 2.4;
      orb(leaf, ["#32c496", "#60dfb4", "#15947e"][i % 3], 0.28, 0.44 + (i % 3) * 0.18, 0, 0.23, 1.18, 0.42).rotation.z = -0.95 + 0.1 * i;
    }
  };
  plant(-8.34, -4.24, 1.3);
  plant(-2.77, -4.33, 0.9);
  plant(4.06, -4.24);
  plant(8.52, 4.6, 1.4);
  plant(-8.45, 1.12);

  // The rear lounge and reception desk.
  const couch = group(fixed, -5.53, 0, -4.16);
  shadow(couch, 0, 0, 5.8, 2.85);
  shell(couch, "#b95656", 0, 0.38, 0, 3.96, 0.54, 1.5);
  shell(couch, "#eb775e", 0, 0.92, -0.58, 4, 1.23, 0.46);
  for (const d of [-1, 1]) {
    shell(couch, "#ff9470", d * 0.85, 0.68, 0.14, 1.65, 0.32, 1.16);
    shell(couch, "#ea715b", d * 1.91, 0.78, 0, 0.45, 0.79, 1.58);
    shell(couch, d > 0 ? "#ffcd79" : snow, d * 1.28, 1.12, -0.14, 0.67, 0.66, 0.29).rotation.z = d * 0.19;
  }
  const counter = group(fixed, 5.85, 0, -3.1);
  shadow(counter, 0, 0, 2.45, 3.8);
  shell(counter, "#fbdfba", 0, 0.55, 0, 0.8, 1.1, 2.36);
  shell(counter, oak, 0, 1.09, 0, 1, 0.15, 2.52);
  light(counter, "#ffedc9", 0, 0.87, 0, 0.83, 0.09, 2.39);
  drum(counter, iron, 0, 1.21, 0.68, 0.32, 0.09, 0.32);
  orb(counter, "#ffc849", 0, 1.28, 0.68, 0.29, 0.18, 0.29);

  // Books and server bays along the side aisles.
  for (const side of [-1, 1]) {
    const rack = group(fixed, side * 8.56, 0, -1.26);
    rack.rotation.y = -side * 0.8;
    shadow(rack, 0, 0, 3.5, 2.1);
    box(rack, iron, 0, 1.37, 0, 2.42, 2.74, 0.74);
    for (let row = 0; row < 3; row++) {
      const y = 0.52 + row * 0.8;
      if (side < 0) {
        box(rack, oak, 0, y - 0.36, 0.36, 2.4, 0.1, 0.46);
        for (let j = 0; j < 10; j++) {
          const h = 0.4 + ((j * 7 + row) % 6) * 0.052;
          box(rack, ["#a488ff", "#ee9296", "#efc580", "#7cbad9", "#5dd3b9"][(j + row) % 5],
            j * 0.216 - 0.97, y - 0.31 + h / 2, 0.37, 0.18, h, 0.33);
        }
      } else {
        shell(rack, "#465776", 0, y, 0.39, 2.13, 0.65, 0.22);
        for (let i = 0; i < 6; i++) box(rack, iron, i * 0.15 - 0.81, y, 0.51, 0.065, 0.34, 0.04);
        light(rack, row === 2 ? "#ffbd62" : mint, 0.63, y, 0.51, 0.45, 0.09, 0.04);
      }
    }
    light(rack, side < 0 ? "#dfb8ff" : "#ffbd62", 0, 2.62, 0.39, 2.1, 0.08, 0.04);
  }

  const rug = (x: number, z: number, w: number, d: number, color: string) => {
    shell(fixed, "#435479", x, 0.014, z, w, 0.025, d);
    shell(fixed, "#96acd0", x, 0.026, z, w - 0.2, 0.018, d - 0.2);
    shell(fixed, color, x, 0.036, z, w - 0.28, 0.016, d - 0.28);
  };
  rug(0.66, 0.6, 10.46, 7.47, "#465886");
  rug(-6.52, 3.54, 4.7, 3.94, "#536a91");
  // Espresso machine and water dispenser.
  for (const x of [-7.33, -5.61]) {
    const cafe = group(fixed, x, 0, 1);
    shadow(cafe, 0, 0, 2.15, 1.6);
    shell(cafe, snow, 0, 0.89, 0, 1.1, 1.7, 0.85);
    box(cafe, iron, 0, 1.08, 0.39, 0.91, 0.81, 0.09);
    if (x > -6) drum(cafe, "#43beff", 0, 2.02, 0, 0.74, 0.78, 0.74);
    else shell(cafe, "#cb6446", 0, 1.68, 0, 1.22, 0.49, 0.98);
    drum(cafe, snow, 0, 0.84, 0.48, 0.26, 0.32, 0.26);
  }
  const table = group(fixed, -6.37, 0, 4.05);
  shadow(table, 0, 0, 3.5, 2.46);
  for (const x of [-0.86, 0.86]) box(table, iron, x, 0.43, 0, 0.13, 0.8, 1);
  box(table, snow, 0, 0.84, 0, 2.38, 0.14, 1.42);
  box(table, "#139893", 0, 0.92, 0, 2.29, 0.025, 1.33);
  box(table, snow, 0, 0.95, 0, 2.32, 0.02, 0.04);
  box(table, iron, 0, 1.05, 0, 0.04, 0.25, 1.48);
  const ball = bulb(moving, "#fff4bd", -6.8, 1.26, 4, 0.16, 0.16, 0.16);

  const desks = new Map(deskIds.map(id => [id, workstation(k, layout.desks[id], layout.deskScale)]));
  return { desks, ball };
}

function workstation(k: Kit, pt: Pt, scale: number) {
  const { group, fixed, moving, shadow, box, shell, light, drum } = k;
  const x = worldX(pt.x), z = worldZ(pt.y) + 0.86 * scale;
  const desk = group(fixed, x, 0, z);
  const display = group(moving, x, 0, z);
  desk.scale.setScalar(scale);
  display.scale.setScalar(scale);
  shadow(desk, 0, 0, 3.74, 1.92, 0.06 / scale);
  for (const d of [-1, 1]) box(desk, iron, d * 0.99, 0.49, 0, 0.17, 0.89, 0.8);
  shell(desk, oak, 0, 0.94, 0, 2.52, 0.17, 1.04);
  box(desk, iron, -0.49, 1.15, 0.1, 0.16, 0.26, 0.14);
  shell(desk, iron, -0.67, 1.37, 0.1, 0.96, 0.62, 0.14);
  const screen = light(display, mint, -0.67, 1.37, 0.18, 0.82, 0.48, 0.02);
  for (let i = 0; i < 3; i++) box(desk, iron, -0.78 + i * 0.06, 1.49 - i * 0.12, 0.2, 0.42 + i * 0.08, 0.05, 0.02);
  box(desk, snow, 0.27, 1.05, -0.17, 0.72, 0.06, 0.29);
  drum(desk, snow, 0.9, 1.19, -0.13, 0.27, 0.33, 0.27);
  drum(desk, "#62302d", 0.9, 1.36, -0.13, 0.21, 0.02, 0.21);
  shell(desk, iron, 0.81, 1.09, 0.25, 0.48, 0.12, 0.27);
  const phone = k.strip(display, mint, 0.81, 1.17, 0.25, 0.5, 0.12, 0.16);
  return { screen, phone };
}
