import * as T from "three";
import type { OfficeLayout } from "../office";
import { isCustomer, type ReplayActor } from "../timeline";
import { accent, bubbleSide, type Frame } from "./frame";
import { models, type Kit } from "./models";
import { studio, worldX, worldZ } from "./studio";

function robot(k: Kit, tint: string, guest: boolean, scale: number) {
  const { group, moving, shell, orb, drum, strip, bulb } = k;
  const base = group(moving);
  base.scale.setScalar(scale);
  k.shadow(base, 0, 0, 1.9, 1.5, 0.07 / scale);
  const halo = k.halo(base, tint, 0, 0.08 / scale, 0, 1.68, 1.68, 1);
  halo.rotation.x = -Math.PI / 2;
  const body = group(base);
  const ink = "#1b2a47", white = "#f1f7ff";
  shell(body, tint, 0, 0.68, 0, 0.82, 0.75, 0.62);
  shell(body, ink, 0, 0.73, 0.32, 0.4, 0.21, 0.05);
  strip(body, white, 0, 0.73, 0.35, 0.23, 0.055, 0.04);
  const head = group(body, 0, 1.43, 0);
  shell(head, white, 0, 0, 0, 1.23, 0.99, 0.98);
  shell(head, "#101c34", 0, 0, 0.41, 1.08, 0.72, 0.34);
  const mouth = strip(head, tint, 0, -0.19, 0.59, 0.23, 0.06, 0.06);
  if (guest) {
    drum(head, tint, 0, 0.49, 0, 1.57, 0.1, 1.57);
    drum(head, tint, 0, 0.63, 0, 1.08, 0.26, 1.08);
    drum(head, ink, 0, 0.57, 0, 1.09, 0.09, 1.09);
  } else {
    drum(head, ink, 0, 0.61, 0, 0.06, 0.31, 0.06);
    bulb(head, tint, 0, 0.79, 0, 0.21, 0.21, 0.21);
  }
  const sides = [-1, 1].map(d => {
    orb(head, tint, d * 0.6, 0, 0, 0.29, 0.6, 0.54);
    const eye = strip(head, tint, d * 0.21, 0, 0.59, 0.13, 0.29, 0.08);
    const hand = orb(body, white, d * 0.49, 0.65, 0.09, 0.32, 0.47, 0.38);
    const foot = shell(body, ink, d * 0.23, 0.22, 0.08, 0.37, 0.33, 0.55);
    return { d, eye, hand, foot };
  });
  return { base, halo, body, head, mouth, sides, tint, guest, scale };
}

const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n));
const home = 0.27;

export function createOffice(canvas: HTMLCanvasElement, actors: ReplayActor[], layout: OfficeLayout,
  labels: Map<string, HTMLButtonElement>, stations: Map<string, HTMLButtonElement>, failed: () => void) {
  const renderer = new T.WebGLRenderer({ canvas, alpha: true, antialias: true, powerPreference: "low-power" });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = T.PCFSoftShadowMap;
  renderer.shadowMap.autoUpdate = false;
  renderer.shadowMap.needsUpdate = true;
  const scene = new T.Scene();
  const camera = new T.OrthographicCamera(-1, 1, 1, -1, 0.1, 100);
  const key = new T.DirectionalLight("#fff0d6", 2.3);
  key.position.set(-7, 12, 5);
  key.castShadow = true;
  key.shadow.mapSize.set(1024, 1024);
  Object.assign(key.shadow.camera, { left: -13, right: 13, top: 12, bottom: -12, far: 36 });
  key.shadow.normalBias = 0.028;
  const rim = new T.DirectionalLight("#bba4ff", 1.7);
  rim.position.set(1, 3, -6);
  const sun = new T.PointLight("#ff9370", 45, 9);
  sun.position.set(-5, 3, -4.7);
  const cool = new T.PointLight("#65deff", 33, 8);
  cool.position.set(7.6, 3.4, 1.6);
  scene.add(new T.HemisphereLight("#e7f2ff", "#aaa6d4", 1.6), key, rim, sun, cool);
  const kit = models(scene);
  const { desks, ball } = studio(kit, layout, actors.filter(a => !isCustomer(a)).map(a => a.id));
  const bots = actors.map((actor, i) => {
    const guest = isCustomer(actor);
    const size = guest ? 0.89 : layout.deskScale * (actor.depth ? 0.88 : 1);
    return { actor, ...robot(kit, accent(actor, i), guest, size) };
  });
  const positions = new Map(bots.map(bot => [bot.actor.id, bot.base.position]));
  // One signal path per sender, including simultaneous delegations.
  const signals = bots.map(() => Array.from({ length: 14 }, () =>
    kit.bulb(kit.moving, "#87fffa", 0, 0, 0, 0, 0, 0)));
  kit.batch(kit.fixed)();
  const poseModels = kit.batch(kit.moving);
  const center = new T.Vector3(0, 1.34, 0);
  const projected = new T.Vector3();
  let width = 0, height = 0, yaw = home, pitch = 0.57, zoom = 1;
  let frame: Frame | undefined;
  let raf = 0, last = 0, snap = true;
  const anchors = bots.map(() => ({ x: 0, y: 0, radius: 0 }));
  const invalidate = () => { if (!raf) raf = requestAnimationFrame(draw); };

  function draw(now: number) {
    raf = 0;
    if (!frame || !width || !height) return;
    const { t, playing, poses, followId, selectedId, alarmId, events, pong } = frame;
    // Discrete seeks snap to their exact pose. While playing, ease only while
    // there is distance to cover. All recurring gestures use the replay clock.
    const dt = Math.min(50, now - last);
    last = now;
    const mix = snap || !playing ? 1 : 1 - Math.exp(-dt / 119);
    snap = false;
    const ease = (from: number, to: number) => {
      if (mix === 1 || Math.abs(to - from) < 0.003) return to;
      invalidate();
      return from + (to - from) * mix;
    };
    const focus = followId ? poses.get(followId) : undefined;
    zoom = ease(zoom, focus ? 1.76 : 1);
    center.x = ease(center.x, focus ? clamp(worldX(focus.x), -5.5, 5.5) : 0);
    center.z = ease(center.z, focus ? clamp(worldZ(focus.y), -3.4, 3.4) : 0);

    // Fit the projected footprint and rear wall, including at narrow aspect ratios.
    const halfW = 9.75 * Math.cos(yaw) + 5.95 * Math.abs(Math.sin(yaw));
    const depth = 5.95 * Math.cos(yaw) + 9.75 * Math.abs(Math.sin(yaw));
    const halfH = depth * Math.sin(pitch) + 2.31 * Math.cos(pitch);
    const h = Math.max(halfH, halfW * height / width) * 1.05 / zoom;
    const w = h * width / height;
    Object.assign(camera, { left: -w, right: w, top: h, bottom: -h });
    camera.position.set(Math.sin(yaw) * Math.cos(pitch), Math.sin(pitch), Math.cos(yaw) * Math.cos(pitch))
      .multiplyScalar(32).add(center);
    camera.lookAt(center);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    ball.scale.setScalar(pong ? 0.16 : 0);
    ball.position.set(-6.37 + Math.sin(t / 116) * 1.22, 1.1 + 0.57 * Math.abs(Math.cos(t / 116)), 4.05);
    for (const [id, desk] of desks) {
      const p = poses.get(id);
      const phone = p?.phone ?? "idle";
      desk.screen.userData.tint.set(id === alarmId ? "#ff5670" : p?.working && p.at === "desk" ? "#65ffea" : "#506588");
      desk.phone.userData.tint.set(phone === "idle" ? "#7182a1" : "#ffe374");
      desk.phone.rotation.z = phone === "ringing" ? Math.sin(t / 31) * 0.32 : 0;
    }
    for (const [kind, button] of stations) {
      projected.set(kind === "tool" ? 8.56 : -8.56, 2.98, -1.26).project(camera);
      button.hidden = Math.abs(projected.x) > 0.96 || Math.abs(projected.y) > 0.94;
      button.style.transform = `translate(${width * (1 + projected.x) / 2}px,${height * (1 - projected.y) / 2}px) translate(-50%, -100%)`;
    }
    let occupied = 0;
    for (const { actor, base, body, head, mouth, sides, halo, tint, scale, guest } of bots) {
      const p = poses.get(actor.id)!;
      const speaking = actor.id === frame.speakerId;
      const active = speaking || p.working || actor.id === selectedId || actor.id === alarmId;
      const x = worldX(p.x), z = worldZ(p.y);
      const pos = base.position;
      pos.set(ease(pos.x, x), 0, ease(pos.z, z));
      const walking = Math.abs(pos.x - x) + Math.abs(pos.z - z) > 0.06;
      const wave = Math.sin(t / 61);
      body.position.y = walking ? Math.abs(wave) * 0.16 : p.working ? 0.04 * Math.sin(t / 122) : 0;
      if (p.at === "desk" && !walking) body.position.y += 0.21;
      body.rotation.y = (walking ? Math.sign(x - pos.x) : p.facing) * (p.at === "desk" && !walking ? 0.12 : 0.67);
      head.rotation.x = -0.22;
      head.rotation.z = p.working ? Math.sin(t / 180) * 0.1 : 0;
      const color = actor.id === alarmId || (guest && p.mood === "grumpy") ? "#ff6377" : tint;
      if (speaking && p.bubble?.type === "speech" && p.working) {
        mouth.userData.tint.set(color);
        mouth.scale.set(0.24, 0.06 + Math.abs(wave) * 0.10, 0.06);
      } else mouth.scale.setScalar(0);
      for (const { d, eye, hand, foot } of sides) {
        eye.userData.tint.set(color);
        eye.rotation.z = p.mood === "grumpy" ? d * 0.45 : 0;
        eye.scale.y = p.mood === "happy" ? 0.1 : 0.29;
        hand.position.y = 0.69 + (p.working ? 0.31 + wave * d * 0.11 : 0);
        hand.position.z = p.working ? 0.49 : walking ? 0.11 + d * wave * 0.27 : 0.09;
        foot.position.z = 0.08 + (walking ? -wave * d * 0.26 : 0);
      }
      halo.userData.tint.set(color);
      halo.scale.setScalar(active ? 1.85 : 0);
      const label = labels.get(actor.id);
      if (!label) continue;
      projected.set(pos.x, (p.at === "desk" ? 2.68 : 2.45) * scale, pos.z).project(camera);
      const left = (projected.x + 1) * width / 2;
      const top = (1 - projected.y) * height / 2;
      label.style.setProperty("--hit-size", `${Math.max(24, width * scale / w)}px`);
      label.hidden = left < 0 || left > width || top > height || top < -32;
      const radius = Math.min(width < 540 ? 36 : 57, 11 + actor.name.length * 3.35);
      const anchor = anchors[occupied];
      anchor.x = clamp(left, radius, width - radius);
      anchor.y = Math.max(24, top);
      anchor.radius = radius;
      if (speaking) {
        label.dataset.side = bubbleSide(anchor.x, anchor.y, width);
        label.style.setProperty("--space-left", `${anchor.x - 10}px`);
        label.style.setProperty("--space-right", `${width - anchor.x - 10}px`);
      }
      let crowded = width < 540 && !active;
      for (let i = 0; i < occupied; i++) {
        const other = anchors[i];
        if (Math.abs(anchor.x - other.x) < radius + other.radius && Math.abs(anchor.y - other.y) < 24) {
          crowded = true;
          break;
        }
      }
      if (!crowded || active) occupied++;
      label.dataset.compact = String(crowded && !active);
      label.style.transform = `translate3d(${anchor.x}px,${anchor.y}px,0) translate(-50%,-100%)`;
    }
    let used = 0;
    for (const e of events) {
      if (e.pt > t || used === signals.length) break;
      if (!e.delegate_to || t >= e.pt + e.pdur) continue;
      const from = positions.get(e.actor), to = positions.get(e.delegate_to);
      if (!from || !to) continue;
      const dots = signals[used++];
      for (let i = 0; i < dots.length; i++) {
        const u = (i + 1) / (dots.length + 1);
        dots[i].position.lerpVectors(from, to, u);
        dots[i].position.y = 1.5 + Math.sin(Math.PI * u) * 1.8;
        dots[i].scale.setScalar(Math.abs(u - (t - e.pt) / e.pdur) < 0.08 ? 0.2 : 0.08);
      }
    }
    for (; used < signals.length; used++) {
      for (const dot of signals[used]) dot.scale.setScalar(0);
    }
    poseModels();
    try { renderer.render(scene, camera); } catch { failed(); }
  }

  const observer = new ResizeObserver(([entry]) => {
    ({ width, height } = entry.contentRect);
    renderer.setSize(width, height, false);
    invalidate();
  });
  observer.observe(canvas);
  return {
    update(next: Frame) {
      snap ||= !frame || next.t < frame.t || Math.abs(next.t - frame.t) > 450;
      frame = next;
      invalidate();
    },
    orbit(dx: number, dy: number) {
      yaw = clamp(yaw - dx * 0.006, -0.72, 0.72);
      pitch = clamp(pitch + dy * 0.005, 0.42, 0.94);
      invalidate();
    },
    reset() {
      yaw = home;
      pitch = 0.57;
      invalidate();
    },
    dispose() {
      observer.disconnect();
      cancelAnimationFrame(raf);
      scene.traverse(obj => {
        if (obj instanceof T.InstancedMesh) {
          obj.geometry.dispose();
          obj.material.map?.dispose();
          obj.material.dispose();
          obj.dispose();
        }
      });
      key.shadow.dispose();
      renderer.dispose();
    },
  };
}
