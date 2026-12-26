import * as T from "three";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";

/** A small set of reusable molds. Group transforms let us pose a whole robot, but
 * the GPU draws all the shells, eyes, etc. of a given material in one call. */
export function models(scene: T.Scene) {
  const cube = new T.BoxGeometry();
  const round = new RoundedBoxGeometry(1, 1, 1, 2, 0.18);
  const ball = new T.SphereGeometry(0.5, 12, 8);
  const cylinder = new T.CylinderGeometry(0.5, 0.5, 1, 16);
  const plane = new T.PlaneGeometry();
  const ring = new T.RingGeometry(0.46, 0.5, 48);
  const matte = new T.MeshStandardMaterial({ roughness: 0.76 });
  const led = new T.MeshBasicMaterial();
  const soft = new T.MeshBasicMaterial({
    map: paint(64, 64, (ctx) => {
      const g = ctx.createRadialGradient(32, 32, 0, 32, 32, 32);
      g.addColorStop(0, "#ffffffee");
      g.addColorStop(0.55, "#ffffff66");
      g.addColorStop(1, "#ffffff00");
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, 64, 64);
    }),
    transparent: true, depthWrite: false,
  });

  const fixed = new T.Group();
  const moving = new T.Group();
  const group = (parent: T.Object3D, x = 0, y = 0, z = 0) => {
    const g = new T.Group();
    g.position.set(x, y, z);
    parent.add(g);
    return g;
  };

  function mold(geometry: T.BufferGeometry, material: T.Material = matte) {
    return (parent: T.Object3D, color: string, x: number, y: number, z: number, w: number, h: number, d: number) => {
      const part = new T.Mesh(geometry, material);
      part.position.set(x, y, z);
      part.scale.set(w, h, d);
      part.userData.tint = new T.Color(color);
      parent.add(part);
      return part;
    };
  }
  const patch = mold(plane, soft);
  const halo = mold(ring, led);
  function shadow(parent: T.Object3D, x: number, z: number, w: number, d: number, y = 0.055) {
    const p = patch(parent, "#162139", x, y, z, w, d, 1);
    p.rotation.x = -Math.PI / 2;
    return p;
  }
  function batch(root: T.Group) {
    const groups = new Map<string, T.Mesh[]>();
    root.traverse((part) => {
      if (!(part instanceof T.Mesh)) return;
      const key = part.geometry.uuid + part.material.uuid;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key)!.push(part);
    });
    const updates = Array.from(groups.values(), (parts) => {
      const { geometry, material } = parts[0];
      const mesh = new T.InstancedMesh(geometry, material, parts.length);
      mesh.frustumCulled = false; // instance transforms change independently
      mesh.castShadow = root === fixed && material === matte;
      mesh.receiveShadow = material === matte;
      scene.add(mesh);
      return () => {
        for (let i = 0; i < parts.length; i++) {
          mesh.setMatrixAt(i, parts[i].matrixWorld);
          mesh.setColorAt(i, parts[i].userData.tint);
        }
        mesh.instanceMatrix.needsUpdate = true;
        mesh.instanceColor!.needsUpdate = true;
      };
    });
    return () => {
      root.updateMatrixWorld();
      for (const update of updates) update();
    };
  }
  return {
    fixed, moving, group, shadow, halo, batch,
    box: mold(cube), shell: mold(round), orb: mold(ball), drum: mold(cylinder),
    light: mold(cube, led), bulb: mold(ball, led), strip: mold(round, led),
    mural: (map: T.Texture) => mold(plane, new T.MeshBasicMaterial({ map })),
  };
}

export type Kit = ReturnType<typeof models>;

export function paint(w: number, h: number, draw: (ctx: CanvasRenderingContext2D) => void) {
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  draw(canvas.getContext("2d")!);
  const map = new T.CanvasTexture(canvas);
  map.colorSpace = T.SRGBColorSpace;
  return map;
}
