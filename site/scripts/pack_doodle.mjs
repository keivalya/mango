// Packs the tessellated Doodle parts into one compact glTF binary for the site.
//   node scripts/pack_doodle.mjs build/doodle.json public/doodle.glb
// Positions stay in the CAD frame: millimetres, +Y forward, +Z up, marker tip at the origin.
import { readFile } from "node:fs/promises";
import { Document, NodeIO } from "@gltf-transform/core";
import { ALL_EXTENSIONS, EXTMeshoptCompression } from "@gltf-transform/extensions";
import { quantize, reorder, weld } from "@gltf-transform/functions";
import { MeshoptEncoder } from "meshoptimizer";

const [input, output] = process.argv.slice(2);
const source = JSON.parse(await readFile(input, "utf8"));
const doc = new Document();
const buffer = doc.createBuffer();
const scene = doc.createScene("doodle");
scene.setExtras({ parameters: source.parameters, motion: source.motion, edges: Object.fromEntries(Object.entries(source.parts).map(([k, p]) => [k, p.edges])) });

for (const [key, part] of Object.entries(source.parts)) {
  const prim = doc.createPrimitive()
    .setAttribute("POSITION", doc.createAccessor().setType("VEC3").setArray(new Float32Array(part.positions)).setBuffer(buffer))
    .setAttribute("NORMAL", doc.createAccessor().setType("VEC3").setArray(new Float32Array(part.normals)).setBuffer(buffer))
    .setIndices(doc.createAccessor().setType("SCALAR").setArray(new Uint32Array(part.indices)).setBuffer(buffer))
    .setMaterial(doc.createMaterial(key));
  const node = doc.createNode(key).setMesh(doc.createMesh(key).addPrimitive(prim)).setExtras({ bounds: part.bounds });
  scene.addChild(node);
}

await MeshoptEncoder.ready;
await doc.transform(
  weld(),
  reorder({ encoder: MeshoptEncoder }),
  quantize({ quantizePosition: 14, quantizeNormal: 10 }),
);
doc.createExtension(EXTMeshoptCompression).setRequired(true).setEncoderOptions({ method: EXTMeshoptCompression.EncoderMethod.FILTER });
const io = new NodeIO().registerExtensions(ALL_EXTENSIONS).registerDependencies({ "meshopt.encoder": MeshoptEncoder });
await io.write(output, doc);
const bytes = (await readFile(output)).length;
console.log(`${output}: ${(bytes / 1024).toFixed(1)} KB`);
