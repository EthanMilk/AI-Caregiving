const scalar = value => typeof value === 'string' ? value : '';

export function mallShelfLocation({ familyId, childId, agentId, ageStage, bookId } = {}) {
  const query = { section: 'books' };
  for (const [key, value] of Object.entries({ familyId, childId, agentId, ageStage, bookId })) {
    if (scalar(value)) query[key] = value;
  }
  return { path: '/learning', query };
}

export function mallShelfSelection(query = {}) {
  const id = scalar(query.id);
  const separator = query.view === 'reader' ? id.indexOf('~') : -1;
  const legacyChild = separator >= 0 ? id.slice(0, separator) : query.view === 'shelf' ? id : '';
  return {
    familyId: legacyChild && legacyChild !== query.childId ? '' : scalar(query.familyId),
    childId: legacyChild || scalar(query.childId),
    agentId: legacyChild && legacyChild !== query.childId ? '' : scalar(query.agentId),
    ageStage: scalar(query.ageStage),
    bookId: scalar(query.bookId) || (separator >= 0 ? id.slice(separator + 1) : '')
  };
}
