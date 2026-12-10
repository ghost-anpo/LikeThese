const assert = require('node:assert/strict');
const { test } = require('node:test');

test('side-by-side zoom shares a fitted factor and bounds pan per image', async () => {
  const { comparisonPlacement } = await import('../review-ui-v2/js/zoom.js');
  const leftFit = comparisonPlacement(1600, 800, 600, 500, 1, 0, 0);
  const rightFit = comparisonPlacement(800, 1600, 600, 500, 1, 0, 0);
  assert.deepEqual(leftFit, { width: 600, height: 300, x: 0, y: 0 });
  assert.deepEqual(rightFit, { width: 250, height: 500, x: 0, y: 0 });

  const left = comparisonPlacement(1600, 800, 600, 500, 3, 0.1, -0.1);
  const right = comparisonPlacement(800, 1600, 600, 500, 3, 0.1, -0.1);
  assert.equal(left.width / leftFit.width, 3);
  assert.equal(right.height / rightFit.height, 3);
  assert.equal(left.y / left.height, right.y / right.height);
  assert.equal(right.x, 75);
  assert.equal(comparisonPlacement(200, 100, 600, 500, 1, 0.5, 0.5).x, 0);
});
