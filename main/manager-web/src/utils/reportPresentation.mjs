function freeze(value) {
  if (value && typeof value === 'object' && !Object.isFrozen(value)) {
    Object.values(value).forEach(freeze);Object.freeze(value);
  }
  return value;
}
// Report content is immutable. Vue need not attach observers to every paragraph.
export function freezeReport(report) { return freeze(report); }
export function sameReport(a, b) {
  return a === b || (!!a && !!b && JSON.stringify(a) === JSON.stringify(b));
}
