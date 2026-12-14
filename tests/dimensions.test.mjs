import assert from "node:assert/strict";
import test from "node:test";
import { compareSizes, layout } from "../src/mango/web/dimensions.js";

test("top, front and right show XY, XZ and YZ at a uniform scale", () => {
  const views = [["Top", 100, 84, 0, Math.PI / 2], ["Front", 100, 92, 0, 0], ["Right", 84, 92, Math.PI / 2, 0]];
  for (const [face, across, up, yaw, tilt] of views) {
    for (const [width, height] of [[300, 418], [746, 500]]) {
      const plan = layout([100, 84, 92], face, width, height);
      const c = plan.camera;
      assert.deepEqual([plan.horizontal, plan.vertical, c.yaw, c.tilt], [across, up, yaw, tilt]);
      const scale = .44 * c.zoom * Math.min(width, height) / c.radius;
      assert.ok(Math.abs(plan.dx * 2 - scale * across) < 1e-8);
      assert.ok(Math.abs(plan.dy * 2 - scale * up) < 1e-8);
      assert.ok(plan.x - plan.dx >= 63 && plan.y - plan.dy >= 63);
      assert.ok(plan.x + plan.dx < width && plan.y + plan.dy < height);
    }
  }
});

test("part comparisons measure size independent of assembly placement", () => {
  const first = [[0, 0, 0], [4, 3, 5]];
  assert.equal(compareSizes([first, [[1, -10, 2], [5, -7, 7]]]), "Same outer dimensions");
  assert.equal(compareSizes([first, [[1, -10, 2], [5, -7, 7.125]]]), "Height 5 → 5.125 mm");
});
