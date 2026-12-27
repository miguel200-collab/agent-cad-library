/** Worker: screen-box face selection without blocking the render thread. */

self.onmessage = (ev) => {
  const {
    centroids,
    faceNormals,
    faceCount,
    viewMatrix,
    projMatrix,
    rect,
    minX,
    maxX,
    minY,
    maxY,
    frontOnly,
    viewDir,
  } = ev.data;

  const m = new Float32Array(viewMatrix);
  const p = new Float32Array(projMatrix);
  const vd = new Float32Array(viewDir);
  const picked = [];

  const v = new Float32Array(4);
  const clip = new Float32Array(4);

  for (let f = 0; f < faceCount; f++) {
    const cx = centroids[f * 3];
    const cy = centroids[f * 3 + 1];
    const cz = centroids[f * 3 + 2];
    v[0] = cx;
    v[1] = cy;
    v[2] = cz;
    v[3] = 1;
    // view
    let vx =
      m[0] * v[0] + m[4] * v[1] + m[8] * v[2] + m[12] * v[3];
    let vy =
      m[1] * v[0] + m[5] * v[1] + m[9] * v[2] + m[13] * v[3];
    let vz =
      m[2] * v[0] + m[6] * v[1] + m[10] * v[2] + m[14] * v[3];
    let vw =
      m[3] * v[0] + m[7] * v[1] + m[11] * v[2] + m[15] * v[3];
    // proj
    clip[0] = p[0] * vx + p[4] * vy + p[8] * vz + p[12] * vw;
    clip[1] = p[1] * vx + p[5] * vy + p[9] * vz + p[13] * vw;
    clip[2] = p[2] * vx + p[6] * vy + p[10] * vz + p[14] * vw;
    clip[3] = p[3] * vx + p[7] * vy + p[11] * vz + p[15] * vw;
    const w = clip[3];
    if (Math.abs(w) < 1e-8) continue;
    const ndcX = clip[0] / w;
    const ndcY = clip[1] / w;
    const sx = rect.left + ((ndcX + 1) / 2) * rect.width;
    const sy = rect.top + ((1 - ndcY) / 2) * rect.height;
    if (sx < minX || sx > maxX || sy < minY || sy > maxY) continue;
    if (frontOnly) {
      const dot =
        faceNormals[f * 3] * vd[0] +
        faceNormals[f * 3 + 1] * vd[1] +
        faceNormals[f * 3 + 2] * vd[2];
      if (dot <= 0) continue;
    }
    picked.push(f);
  }
  self.postMessage({ picked }, []);
};