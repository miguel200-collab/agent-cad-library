import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { acceleratedRaycast, computeBoundsTree } from "three-mesh-bvh";

import { unpackMeshBinary } from "./mesh_binary.js";

THREE.BufferGeometry.prototype.computeBoundsTree = computeBoundsTree;
THREE.Mesh.prototype.raycast = acceleratedRaycast;

const canvas = document.getElementById("canvas");
const hoverEl = document.getElementById("hover-readout");
const selCountEl = document.getElementById("sel-count");
const meshMeta = document.getElementById("mesh-meta");
const opSelect = document.getElementById("op-select");
const paramFields = document.getElementById("param-fields");
const boxOverlay = document.getElementById("box-overlay");
const variantTree = document.getElementById("variant-tree");

/** @type {import('./mesh_binary.js')} */
let info = null;
let sourceHash = "";
let parentVariantId = null;
let faceCount = 0;
/** @type {Set<number>} */
let selected = new Set();
/** @type {Uint8Array | null} */
let selectionMask = null;
let centroids = null;
let faceNormals = null;
let boxSelectWorker = null;
let wallThrottle = 0;
let wallAbort = null;

const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0d0e10);
const camera = new THREE.PerspectiveCamera(50, 1, 0.1, 5000);
camera.position.set(80, 60, 80);
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.mouseButtons = {
  LEFT: null,
  MIDDLE: THREE.MOUSE.DOLLY,
  RIGHT: THREE.MOUSE.ROTATE,
};

const hemi = new THREE.HemisphereLight(0xffffff, 0x444444, 0.9);
scene.add(hemi);
const dir = new THREE.DirectionalLight(0xffffff, 0.6);
dir.position.set(1, 2, 1);
scene.add(dir);

let mesh = null;
let ghostMesh = null;
let idPickMesh = null;
let idPickTarget = null;
let idPickPixels = null;
const idPickScene = new THREE.Scene();
const idPickMaterial = new THREE.ShaderMaterial({
  vertexShader: `
    attribute float aFaceId;
    varying float vFaceId;
    void main() {
      vFaceId = aFaceId;
      gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
    }
  `,
  fragmentShader: `
    varying float vFaceId;
    void main() {
      float id = vFaceId + 1.0;
      float r = mod(id, 256.0) / 255.0;
      float g = mod(floor(id / 256.0), 256.0) / 255.0;
      float b = mod(floor(id / 65536.0), 256.0) / 255.0;
      gl_FragColor = vec4(r, g, b, 1.0);
    }
  `,
});
const raycaster = new THREE.Raycaster();
raycaster.firstHitOnly = true;

const _vec = new THREE.Vector3();
const _ndc = new THREE.Vector3();

function resize() {
  const wrap = canvas.parentElement;
  const w = wrap.clientWidth;
  const h = wrap.clientHeight;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
window.addEventListener("resize", resize);

function attachFaceIds(geo) {
  const idx = geo.index;
  const nVert = idx.count;
  const faceIds = new Float32Array(nVert);
  for (let f = 0; f < nVert / 3; f++) {
    faceIds[f * 3] = f;
    faceIds[f * 3 + 1] = f;
    faceIds[f * 3 + 2] = f;
  }
  geo.setAttribute("aFaceId", new THREE.BufferAttribute(faceIds, 1));
}

function buildGeometry(vertices, faces, profile = null) {
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(vertices.slice(), 3));
  geo.setIndex(new THREE.BufferAttribute(faces.slice(), 1));
  geo.computeVertexNormals();
  attachFaceIds(geo);
  const tBvh = performance.now();
  geo.computeBoundsTree({ lazyGeneration: false });
  if (profile) profile.bvhMs = performance.now() - tBvh;
  return geo;
}

function gpuFacesInScreenBox(x0, y0, x1, y1, frontOnly = true) {
  if (!idPickMesh) return [];
  idPickMaterial.side = frontOnly ? THREE.FrontSide : THREE.DoubleSide;
  const rect = canvas.getBoundingClientRect();
  const minX = Math.min(x0, x1) - rect.left;
  const maxX = Math.max(x0, x1) - rect.left;
  const minY = Math.min(y0, y1) - rect.top;
  const maxY = Math.max(y0, y1) - rect.top;
  const w = Math.max(1, Math.ceil(maxX - minX));
  const h = Math.max(1, Math.ceil(maxY - minY));
  const dpr = renderer.getPixelRatio();
  const fullW = Math.floor(rect.width * dpr);
  const fullH = Math.floor(rect.height * dpr);
  if (!idPickTarget || idPickTarget.width !== w || idPickTarget.height !== h) {
    if (idPickTarget) idPickTarget.dispose();
    idPickTarget = new THREE.WebGLRenderTarget(w, h);
    idPickPixels = new Uint8Array(w * h * 4);
  }
  const oldTarget = renderer.getRenderTarget();
  camera.setViewOffset(fullW, fullH, Math.floor(minX * dpr), Math.floor(minY * dpr), Math.ceil(w * dpr), Math.ceil(h * dpr));
  camera.updateProjectionMatrix();
  renderer.setRenderTarget(idPickTarget);
  renderer.clear();
  renderer.render(idPickScene, camera);
  renderer.readRenderTargetPixels(idPickTarget, 0, 0, w, h, idPickPixels);
  renderer.setRenderTarget(oldTarget);
  camera.clearViewOffset();
  camera.updateProjectionMatrix();
  const ids = new Set();
  for (let i = 0; i < w * h; i++) {
    const o = i * 4;
    const id = idPickPixels[o] + idPickPixels[o + 1] * 256 + idPickPixels[o + 2] * 65536 - 1;
    if (id >= 0 && id < faceCount) ids.add(id);
  }
  return Array.from(ids);
}

function computeFaceData(geo) {
  const pos = geo.attributes.position;
  const idx = geo.index;
  const nf = idx.count / 3;
  centroids = new Float32Array(nf * 3);
  faceNormals = new Float32Array(nf * 3);
  const a = new THREE.Vector3();
  const b = new THREE.Vector3();
  const c = new THREE.Vector3();
  const cb = new THREE.Vector3();
  const ab = new THREE.Vector3();
  for (let f = 0; f < nf; f++) {
    const i0 = idx.getX(f * 3);
    const i1 = idx.getX(f * 3 + 1);
    const i2 = idx.getX(f * 3 + 2);
    a.fromBufferAttribute(pos, i0);
    b.fromBufferAttribute(pos, i1);
    c.fromBufferAttribute(pos, i2);
    cb.subVectors(c, b);
    ab.subVectors(a, b);
    cb.cross(ab).normalize();
    const cx = (a.x + b.x + c.x) / 3;
    const cy = (a.y + b.y + c.y) / 3;
    const cz = (a.z + b.z + c.z) / 3;
    centroids[f * 3] = cx;
    centroids[f * 3 + 1] = cy;
    centroids[f * 3 + 2] = cz;
    faceNormals[f * 3] = cb.x;
    faceNormals[f * 3 + 1] = cb.y;
    faceNormals[f * 3 + 2] = cb.z;
  }
  selectionMask = new Uint8Array(nf);
}

function refreshSelectionColors(prevMask = null) {
  if (!mesh) return;
  const t0 = performance.now();
  const colors = mesh.geometry.attributes.color;
  const nf = faceCount;
  for (let f = 0; f < nf; f++) {
    const now = selectionMask[f];
    if (prevMask && prevMask[f] === now) continue;
    const c = now ? 1.0 : 0.35;
    const i = f * 9;
    for (let k = 0; k < 9; k++) colors.array[i + k] = c;
  }
  colors.needsUpdate = true;
  window.__lastSelectionHighlightMs = performance.now() - t0;
}

function setSelectedFaces(ids, mode = "replace") {
  const prev = new Uint8Array(selectionMask);
  if (mode === "replace") {
    selectionMask.fill(0);
    selected.clear();
  }
  for (const id of ids) {
    if (id >= 0 && id < faceCount) {
      if (mode === "toggle") {
        if (selectionMask[id]) {
          selectionMask[id] = 0;
          selected.delete(id);
        } else {
          selectionMask[id] = 1;
          selected.add(id);
        }
      } else {
        selectionMask[id] = 1;
        selected.add(id);
      }
    }
  }
  selCountEl.textContent = String(selected.size);
  refreshSelectionColors(prev);
}

document.getElementById("btn-clear").onclick = () => setSelectedFaces([], "replace");

document.getElementById("btn-invert").onclick = () => {
  const prev = new Uint8Array(selectionMask);
  for (let f = 0; f < faceCount; f++) {
    selectionMask[f] = selectionMask[f] ? 0 : 1;
  }
  selected = new Set();
  for (let f = 0; f < faceCount; f++) {
    if (selectionMask[f]) selected.add(f);
  }
  selCountEl.textContent = String(selected.size);
  refreshSelectionColors(prev);
};

/** Box select state */
let boxDrag = null;

function clientToOverlayRect(x0, y0, x1, y1) {
  const rect = canvas.getBoundingClientRect();
  const left = Math.min(x0, x1) - rect.left;
  const top = Math.min(y0, y1) - rect.top;
  const w = Math.abs(x1 - x0);
  const h = Math.abs(y1 - y0);
  boxOverlay.style.left = `${left}px`;
  boxOverlay.style.top = `${top}px`;
  boxOverlay.style.width = `${w}px`;
  boxOverlay.style.height = `${h}px`;
}

function ensureBoxWorker() {
  if (!boxSelectWorker) {
    boxSelectWorker = new Worker(new URL("./box_select_worker.js", import.meta.url), {
      type: "module",
    });
  }
  return boxSelectWorker;
}

function facesInScreenBoxAsync(x0, y0, x1, y1, frontOnly) {
  const gpuMin = window.__gpuBoxThreshold ?? 50_000;
  // GPU id buffer keeps nearest surface only; occluded/back faces need CPU frustum path.
  if (faceCount > gpuMin && frontOnly) {
    return Promise.resolve(gpuFacesInScreenBox(x0, y0, x1, y1, true));
  }
  if (faceCount > gpuMin && !frontOnly) {
    return Promise.resolve(facesInScreenBox(x0, y0, x1, y1, false));
  }
  const rect = canvas.getBoundingClientRect();
  const minX = Math.min(x0, x1);
  const maxX = Math.max(x0, x1);
  const minY = Math.min(y0, y1);
  const maxY = Math.max(y0, y1);
  const viewDir = new THREE.Vector3();
  camera.getWorldDirection(viewDir);
  viewDir.negate();
  camera.updateMatrixWorld();
  const viewMatrix = camera.matrixWorldInverse.elements.slice();
  const projMatrix = camera.projectionMatrix.elements.slice();
  const worker = ensureBoxWorker();
  return new Promise((resolve) => {
    const onMsg = (ev) => {
      worker.removeEventListener("message", onMsg);
      resolve(ev.data.picked);
    };
    worker.addEventListener("message", onMsg);
    worker.postMessage({
      centroids,
      faceNormals,
      faceCount,
      viewMatrix,
      projMatrix,
      rect: { left: rect.left, top: rect.top, width: rect.width, height: rect.height },
      minX,
      maxX,
      minY,
      maxY,
      frontOnly,
      viewDir: [viewDir.x, viewDir.y, viewDir.z],
    });
  });
}

/** Sync fallback for tests / benchmark hooks */
function facesInScreenBox(x0, y0, x1, y1, frontOnly) {
  const rect = canvas.getBoundingClientRect();
  const minX = Math.min(x0, x1);
  const maxX = Math.max(x0, x1);
  const minY = Math.min(y0, y1);
  const maxY = Math.max(y0, y1);
  const picked = [];
  const viewDir = new THREE.Vector3();
  camera.getWorldDirection(viewDir);
  viewDir.negate();
  for (let f = 0; f < faceCount; f++) {
    _vec.set(centroids[f * 3], centroids[f * 3 + 1], centroids[f * 3 + 2]);
    _ndc.copy(_vec).project(camera);
    const sx = rect.left + ((_ndc.x + 1) / 2) * rect.width;
    const sy = rect.top + ((1 - _ndc.y) / 2) * rect.height;
    if (sx < minX || sx > maxX || sy < minY || sy > maxY) continue;
    if (frontOnly) {
      const nx = faceNormals[f * 3];
      const ny = faceNormals[f * 3 + 1];
      const nz = faceNormals[f * 3 + 2];
      const dot = nx * viewDir.x + ny * viewDir.y + nz * viewDir.z;
      if (dot <= 0) continue;
    }
    picked.push(f);
  }
  return picked;
}

canvas.addEventListener("pointerdown", (ev) => {
  if (ev.button !== 0 || ev.shiftKey) return;
  boxDrag = { x0: ev.clientX, y0: ev.clientY, x1: ev.clientX, y1: ev.clientY };
  boxOverlay.classList.remove("hidden");
  clientToOverlayRect(boxDrag.x0, boxDrag.y0, boxDrag.x1, boxDrag.y1);
});

canvas.addEventListener("pointermove", (ev) => {
  if (!boxDrag) {
    updateHover(ev);
    return;
  }
  boxDrag.x1 = ev.clientX;
  boxDrag.y1 = ev.clientY;
  clientToOverlayRect(boxDrag.x0, boxDrag.y0, boxDrag.x1, boxDrag.y1);
});

canvas.addEventListener("pointerup", async (ev) => {
  if (boxDrag) {
    const frontOnly = document.getElementById("front-facing").checked;
    const dx = Math.abs(boxDrag.x1 - boxDrag.x0);
    const dy = Math.abs(boxDrag.y1 - boxDrag.y0);
    if (dx > 4 && dy > 4) {
      const releaseT0 = performance.now();
      const faces = await facesInScreenBoxAsync(
        boxDrag.x0,
        boxDrag.y0,
        boxDrag.x1,
        boxDrag.y1,
        frontOnly,
      );
      window.__lastBoxSelectComputeMs = performance.now() - releaseT0;
      setSelectedFaces(faces, "replace");
      window.__lastReleaseToCountMs = performance.now() - releaseT0;
      await new Promise((resolve) => {
        requestAnimationFrame(() => {
          requestAnimationFrame(() => {
            window.__lastReleaseToPaintMs = performance.now() - releaseT0;
            resolve();
          });
        });
      });
      boxDrag.didSelect = true;
    }
    boxDrag = null;
    boxOverlay.classList.add("hidden");
    return;
  }
});

canvas.addEventListener("click", (ev) => {
  pickFace(ev, ev.shiftKey);
});

async function updateHover(ev) {
  if (!mesh) return;
  const t0 = performance.now();
  const hit = raycastAt(ev);
  window.__lastHoverPickMs = performance.now() - t0;
  if (!window.__hoverSamples) window.__hoverSamples = [];
  window.__hoverSamples.push(window.__lastHoverPickMs);
  if (window.__hoverSamples.length > 24) window.__hoverSamples.shift();
  if (!hit) {
    hoverEl.textContent = "Hover a face";
    return;
  }
  const faceId = hit.faceIndex;
  const pt = hit.point;
  const n = hit.face.normal;
  hoverEl.textContent =
    `face ${faceId}\n` +
    `pos ${pt.x.toFixed(2)}, ${pt.y.toFixed(2)}, ${pt.z.toFixed(2)} mm\n` +
    `normal ${n.x.toFixed(3)}, ${n.y.toFixed(3)}, ${n.z.toFixed(3)}\n` +
    `wall …`;

  const now = performance.now();
  if (window.__skipWallHover || now - wallThrottle < 200) return;
  wallThrottle = now;
  const ctrl = new AbortController();
  if (wallAbort) wallAbort.abort();
  wallAbort = ctrl;
  try {
    const w = await fetch("/api/wall_thickness", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        point: [pt.x, pt.y, pt.z],
        normal: [n.x, n.y, n.z],
      }),
      signal: ctrl.signal,
    }).then((r) => r.json());
    const wall = w.value_mm != null ? `${w.value_mm} mm` : "n/a";
    if (!ctrl.signal.aborted) {
      hoverEl.textContent =
        `face ${faceId}\n` +
        `pos ${pt.x.toFixed(2)}, ${pt.y.toFixed(2)}, ${pt.z.toFixed(2)} mm\n` +
        `normal ${n.x.toFixed(3)}, ${n.y.toFixed(3)}, ${n.z.toFixed(3)}\n` +
        `wall ${wall}`;
    }
  } catch {
    /* aborted or offline */
  }
}

function raycastAt(ev) {
  const rect = canvas.getBoundingClientRect();
  const x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
  const y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
  raycaster.setFromCamera(new THREE.Vector2(x, y), camera);
  const hits = raycaster.intersectObject(mesh, false);
  return hits[0] || null;
}

function pickFace(ev, toggle) {
  const hit = raycastAt(ev);
  if (!hit) return;
  setSelectedFaces([hit.faceIndex], toggle ? "toggle" : "replace");
}

function cameraPayload() {
  return {
    position: [camera.position.x, camera.position.y, camera.position.z],
    target: [controls.target.x, controls.target.y, controls.target.z],
    fov_deg: camera.fov,
  };
}

function collectParams() {
  const op = opSelect.value;
  const spec = info.op_ui[op];
  const params = {};
  for (const f of spec.fields) {
    const el = document.getElementById(`param-${f.key}`);
    if (!el) continue;
    if (f.type === "bool") params[f.key] = el.checked;
    else params[f.key] = Number(el.value);
  }
  return params;
}

function buildChangeRequest() {
  const face_ids = Array.from(selected).sort((a, b) => a - b);
  const params = collectParams();
  const op = opSelect.value;
  const engineParams = { ...params };
  if (op === "mirror") {
    engineParams.plane_normal = [
      params.plane_normal_x ?? 1,
      params.plane_normal_y ?? 0,
      params.plane_normal_z ?? 0,
    ];
    delete engineParams.plane_normal_x;
    delete engineParams.plane_normal_y;
    delete engineParams.plane_normal_z;
  }
  return {
    schema_version: 1,
    source_file_sha256: sourceHash,
    op,
    params: engineParams,
    selection: { face_ids, transition_band_mm: 0.5 },
    camera: cameraPayload(),
    note: document.getElementById("note").value || "",
    parent_variant_id: parentVariantId,
  };
}

document.getElementById("btn-export").onclick = async () => {
  const doc = buildChangeRequest();
  const blob = new Blob([JSON.stringify(doc, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "change_request.json";
  a.click();
  URL.revokeObjectURL(a.href);
  window.__lastExport = doc;
};

document.getElementById("btn-apply").onclick = async () => {
  const doc = buildChangeRequest();
  const res = await fetch("/api/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ change_request: doc }),
  }).then((r) => r.json());
  if (res.error) {
    alert(res.error);
    return;
  }
  window.__lastApply = res;
  document.getElementById("report-panel").classList.remove("hidden");
  document.getElementById("report-text").textContent = JSON.stringify(res.report, null, 2);
  document.getElementById("download-3mf").href = res.download_3mf;
  parentVariantId = res.variant_id || parentVariantId;
  await loadResultGhost(res.tokens?.before_mesh);
  await reloadMeshFromServer();
  await refreshVariants();
};

async function loadResultGhost(beforeToken) {
  if (!beforeToken) return;
  const buf = await fetch(`/api/result_mesh?token=${beforeToken}`).then((r) => r.arrayBuffer());
  const { vertices, faces } = unpackMeshBinary(buf);
  const geo = buildGeometry(vertices, faces);
  if (ghostMesh) {
    scene.remove(ghostMesh);
    ghostMesh.geometry.dispose();
    ghostMesh.material.dispose();
  }
  const mat = new THREE.MeshStandardMaterial({
    color: 0x44ffaa,
    transparent: true,
    opacity: 0.35,
    depthWrite: false,
  });
  ghostMesh = new THREE.Mesh(geo, mat);
  scene.add(ghostMesh);
}

function rebuildParamFields(op) {
  paramFields.innerHTML = "";
  const spec = info.op_ui[op];
  for (const f of spec.fields) {
    const row = document.createElement("div");
    row.className = "param-row";
    const label = document.createElement("label");
    label.textContent = f.label;
    row.appendChild(label);
    if (f.type === "bool") {
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.id = `param-${f.key}`;
      cb.checked = Boolean(f.default);
      row.appendChild(cb);
    } else {
      const num = document.createElement("input");
      num.type = "number";
      num.id = `param-${f.key}`;
      num.min = f.min;
      num.max = f.max;
      num.step = f.step;
      num.value = f.default;
      const range = document.createElement("input");
      range.type = "range";
      range.min = f.min;
      range.max = f.max;
      range.step = f.step;
      range.value = f.default;
      range.oninput = () => {
        num.value = range.value;
      };
      num.oninput = () => {
        range.value = num.value;
      };
      row.appendChild(num);
      row.appendChild(range);
    }
    paramFields.appendChild(row);
  }
}

opSelect.onchange = () => rebuildParamFields(opSelect.value);

function buildVariantTree(variants) {
  const children = new Map();
  const roots = [];
  for (const [id, rec] of Object.entries(variants)) {
    const pid = rec.parent_id;
    if (!pid) roots.push(id);
    else {
      if (!children.has(pid)) children.set(pid, []);
      children.get(pid).push(id);
    }
  }
  function renderNode(id, depth) {
    const li = document.createElement("li");
    li.style.paddingLeft = `${depth * 12}px`;
    li.textContent = id.slice(0, 8);
    if (id === parentVariantId) li.classList.add("active");
    li.onclick = async (ev) => {
      ev.stopPropagation();
      parentVariantId = id;
      await fetch("/api/parent_variant", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ parent_variant_id: id }),
      });
      await fetch("/api/switch_variant", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ variant_id: id }),
      });
      await reloadMeshFromServer();
      await refreshVariants();
    };
    variantTree.appendChild(li);
    for (const kid of children.get(id) || []) renderNode(kid, depth + 1);
  }
  for (const r of roots) renderNode(r, 0);
}

async function refreshVariants() {
  const idx = await fetch("/api/variants").then((r) => r.json());
  variantTree.innerHTML = "";
  buildVariantTree(idx.variants || {});
}

document.getElementById("btn-branch").onclick = async () => {
  await fetch("/api/parent_variant", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ parent_variant_id: parentVariantId }),
  });
};

async function reloadMeshFromServer() {
  const profile = {};
  const tFetch = performance.now();
  const buf = await fetch("/api/mesh").then((r) => r.arrayBuffer());
  profile.fetchMs = performance.now() - tFetch;
  loadMeshBuffer(buf, profile);
  const tFrame = performance.now();
  renderer.render(scene, camera);
  profile.firstFrameMs = performance.now() - tFrame;
  window.__profile = profile;
}

function loadMeshBuffer(buffer, profile = null) {
  const tParse = performance.now();
  const { vertices, faces, faceCount: nf } = unpackMeshBinary(buffer);
  if (profile) profile.parseMs = performance.now() - tParse;
  faceCount = nf;
  if (mesh) {
    scene.remove(mesh);
    mesh.geometry.dispose();
    mesh.material.dispose();
  }
  const prof = profile || {};
  const geo = buildGeometry(vertices, faces, prof);
  const tUpload = performance.now();
  const colors = new Float32Array(nf * 3 * 3);
  colors.fill(0.35);
  geo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
  mesh = new THREE.Mesh(
    geo,
    new THREE.MeshStandardMaterial({ vertexColors: true, metalness: 0.05, roughness: 0.85 }),
  );
  scene.add(mesh);
  computeFaceData(geo);
  if (idPickMesh) {
    idPickScene.remove(idPickMesh);
    idPickMesh.geometry.dispose();
  }
  idPickMesh = new THREE.Mesh(geo, idPickMaterial);
  idPickScene.add(idPickMesh);
  if (prof) prof.gpuUploadMs = performance.now() - tUpload;
  if (faceCount > 500_000) {
    renderer.setPixelRatio(1);
  }
  selected = new Set();
  selectionMask.fill(0);
  selCountEl.textContent = "0";
  geo.computeBoundingBox();
  const box = geo.boundingBox;
  const size = new THREE.Vector3();
  box.getSize(size);
  const center = new THREE.Vector3();
  box.getCenter(center);
  controls.target.copy(center);
  const dist = size.length() * 1.2;
  camera.position.copy(center).add(new THREE.Vector3(dist, dist * 0.7, dist));
  controls.update();
}

async function boot() {
  info = await fetch("/api/info").then((r) => r.json());
  sourceHash = info.source_file_sha256;
  parentVariantId = info.parent_variant_id;
  meshMeta.textContent = `${info.triangle_count.toLocaleString()} tris · ${info.mesh_path}`;
  for (const op of info.ops) {
    const opt = document.createElement("option");
    opt.value = op;
    opt.textContent = info.op_ui[op].label || op;
    opSelect.appendChild(opt);
  }
  rebuildParamFields(info.ops[0]);
  await reloadMeshFromServer();
  await refreshVariants();
  resize();
  warmupGpuPick();
  window.__viewerReady = true;
  if (window.__benchmarkHooks) window.__benchmarkHooks.onReady();
  const bench = new URLSearchParams(window.location.search).get("bench");
  if (bench === "1") {
    await runClientBenchmark();
  }
}

/** Sync GPU queue without extra rAF waits (readPixels fence). */
function drainGpuIdle() {
  try {
    const gl = renderer.getContext();
    if (typeof gl.finish === "function") gl.finish();
    const px = new Uint8Array(4);
    gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
  } catch {
    /* software WebGL may omit readPixels paths */
  }
}

/** Flush pending highlight uploads so the next pick's readPixels is not stalled. */
function settleSelectionGpu() {
  renderer.render(scene, camera);
  drainGpuIdle();
}

function warmupGpuPick() {
  if (!idPickMesh || faceCount <= (window.__gpuBoxThreshold ?? 50_000)) return;
  const rect = canvas.getBoundingClientRect();
  gpuFacesInScreenBox(rect.left + 40, rect.top + 40, rect.right - 40, rect.bottom - 40, true);
  settleSelectionGpu();
}

function benchLogPhase(name) {
  if (!window.__benchPhaseLog) window.__benchPhaseLog = [];
  window.__benchPhaseLog.push(name);
}

function medianOf(nums) {
  if (!nums.length) return 0;
  const s = [...nums].sort((a, b) => a - b);
  return s[Math.floor(s.length / 2)];
}

async function measureProgrammaticSamples(sampleCount = 5) {
  const counts = [];
  const paints = [];
  for (let i = 0; i < sampleCount; i++) {
    setSelectedFaces([], "replace");
    settleSelectionGpu();
    await runBoxSelectBenchmarkSample();
    counts.push(window.__lastReleaseToCountMs || 0);
    paints.push(window.__lastReleaseToPaintMs || 0);
  }
  return {
    sample_count: sampleCount,
    release_to_count_ms: medianOf(counts),
    release_to_paint_ms: medianOf(paints),
  };
}

async function measureSelectionSamples(sampleCount = 5) {
  const counts = [];
  const paints = [];
  const computes = [];
  const highlights = [];
  for (let i = 0; i < sampleCount; i++) {
    setSelectedFaces([], "replace");
    settleSelectionGpu();
    await runBoxSelectBenchmarkSample();
    counts.push(window.__lastReleaseToCountMs || 0);
    paints.push(window.__lastReleaseToPaintMs || 0);
    computes.push(window.__lastBoxSelectComputeMs || 0);
    highlights.push(window.__lastSelectionHighlightMs || 0);
  }
  return {
    sample_count: sampleCount,
    compute_ms: medianOf(computes),
    highlight_ms: medianOf(highlights),
    release_to_count_ms: medianOf(counts),
    release_to_paint_ms: medianOf(paints),
  };
}

async function runBoxSelectBenchmarkSample() {
  const rect = canvas.getBoundingClientRect();
  const x0 = rect.left + 40;
  const y0 = rect.top + 40;
  const x1 = rect.right - 40;
  const y1 = rect.bottom - 40;
  const releaseT0 = performance.now();
  const frontOnly = document.getElementById("front-facing").checked;
  const faces = await facesInScreenBoxAsync(x0, y0, x1, y1, frontOnly);
  window.__lastBoxSelectComputeMs = performance.now() - releaseT0;
  setSelectedFaces(faces, "replace");
  window.__lastReleaseToCountMs = performance.now() - releaseT0;
  await new Promise((resolve) => {
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        window.__lastReleaseToPaintMs = performance.now() - releaseT0;
        resolve();
      });
    });
  });
}

async function runClientBenchmark(options = {}) {
  const selectionBeforeOrbit = options.selectionBeforeOrbit !== false;
  window.__benchPhaseLog = [];
  window.__skipWallHover = true;
  warmupGpuPick();
  benchLogPhase("programmatic_samples_start");
  const selectionProgrammatic = await measureProgrammaticSamples(5);
  benchLogPhase("programmatic_samples_end");
  let selectionBench;
  let orbitMed = 0;
  const runOrbitLoop = () => {
    benchLogPhase("orbit_start");
    const orbitFrames = [];
    for (let i = 0; i < 30; i++) {
      orbitFrames.push(window.__orbitStep() || 0);
    }
    benchLogPhase("orbit_end");
    return medianOf(orbitFrames);
  };
  const runBenchSelection = async () => {
    benchLogPhase("bench_selection_samples_start");
    selectionBench = await measureSelectionSamples(5);
    benchLogPhase("bench_selection_samples_end");
  };
  if (selectionBeforeOrbit) {
    await runBenchSelection();
    orbitMed = runOrbitLoop();
  } else {
    orbitMed = runOrbitLoop();
    await runBenchSelection();
  }
  const report = {
    recorded_at: new Date().toISOString(),
    triangle_count: faceCount,
    mesh_path: info?.mesh_path || null,
    browser: {
      userAgent: navigator.userAgent,
      hardwareConcurrency: navigator.hardwareConcurrency,
    },
    gpu: (() => {
      try {
        const gl = renderer.getContext();
        const dbg = gl.getExtension("WEBGL_debug_renderer_info");
        return {
          vendor: dbg ? gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL) : null,
          renderer: dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : null,
        };
      } catch {
        return { vendor: null, renderer: null };
      }
    })(),
    load: { ...(window.__profile || {}) },
    bench_phase_log: [...window.__benchPhaseLog],
    selection_programmatic: selectionProgrammatic,
    selection_bench: selectionBench,
    selection: selectionBench,
    hover_pick_ms: window.__lastHoverPickMs || 0,
    orbit_frame_median_ms: orbitMed,
  };
  window.__clientBenchmarkReport = report;
  const name = `mac_gpu_timing_${faceCount}tris.json`;
  const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
  console.log("point-change benchmark", report);
  return report;
}

window.runClientBenchmark = runClientBenchmark;
window.drainGpuIdle = drainGpuIdle;
window.measureSelectionSamples = measureSelectionSamples;
window.measureProgrammaticSamples = measureProgrammaticSamples;
window.settleSelectionGpu = settleSelectionGpu;
window.warmupGpuPick = warmupGpuPick;
window.runBoxSelectBenchmarkSample = runBoxSelectBenchmarkSample;
window.benchLogPhase = benchLogPhase;

let lastFrame = performance.now();
function animate() {
  requestAnimationFrame(animate);
  controls.update();
  renderer.render(scene, camera);
  const now = performance.now();
  window.__lastFrameMs = now - lastFrame;
  lastFrame = now;
}
animate();

boot();

window.facesInScreenBox = facesInScreenBox;
window.facesInScreenBoxAsync = facesInScreenBoxAsync;
window.gpuFacesInScreenBox = gpuFacesInScreenBox;
window.__controls = controls;
window.__renderer = renderer;
window.__scene = scene;
window.__camera = camera;
window.__orbitStep = () => {
  const off = new THREE.Vector3().subVectors(camera.position, controls.target);
  const sph = new THREE.Spherical().setFromVector3(off);
  sph.theta -= 0.06;
  off.setFromSpherical(sph);
  camera.position.copy(controls.target).add(off);
  controls.update();
  renderer.render(scene, camera);
  return window.__lastFrameMs;
};

export { facesInScreenBox, faceCount, buildChangeRequest, reloadMeshFromServer };