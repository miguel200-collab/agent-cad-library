const HEADER_SIZE = 20;

export function unpackMeshBinary(buffer) {
  const view = new DataView(buffer);
  const nv = view.getUint32(8, true);
  const nf = view.getUint32(12, true);
  const vOff = HEADER_SIZE;
  const vertices = new Float32Array(buffer, vOff, nv * 3);
  const fOff = vOff + nv * 12;
  const faces = new Uint32Array(buffer, fOff, nf * 3);
  return {
    vertexCount: nv,
    faceCount: nf,
    vertices,
    faces,
  };
}