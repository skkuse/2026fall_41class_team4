"use strict";

function schematicPoint({matrix, bend}, [x, y]) {
  const [a, b, c, d, tx, ty] = matrix;
  let left = a * x + c * y + tx;
  let top = b * x + d * y + ty;
  if (bend) {
    const [center, halfSpan, height, linear, quadratic] = bend;
    const distance = Math.max(-1, Math.min(1, (left - center) / halfSpan));
    top -= distance * (linear + quadratic * distance);
    const slope = (linear + 2 * quadratic * distance) / halfSpan;
    left += (top - height) * slope / (1 + slope * slope);
  }
  return [left, top];
}
