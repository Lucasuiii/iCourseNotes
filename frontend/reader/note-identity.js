/* Shared by the web reader, both desktop readers and the Windows host. */
(function (root) {
  // Keep the source in stored references. A Mac local note may still exist
  // alongside its published version; a Windows local ID is a job, not a lecture.
  function canonical(id) {
    const s = String(id || '').trim();
    if (/^d\d+$/.test(s)) return 'data:' + s.slice(1);
    if (/^g\d+$/.test(s)) return 'external:' + s.slice(1);
    if (/^aarchive-/.test(s)) return 'archive:' + s.slice(1);
    if (/^l\d+$/.test(s)) return 'mac-local:' + s.slice(1);
    return s;
  }

  function published(id) {
    return /^(?:data|mac-local):(\d+)$/.exec(canonical(id))?.[1] || '';
  }

  function lectureKeyOf(note, readerID) {
    const sid = String(note?.sub_id ?? '').trim();
    if (sid) return sid;
    const id = canonical(String(note?.id ?? '').trim() || readerID);
    return published(id) || id.replace(/^(?:data|archive|external):/, '');
  }

  function isIsolated(id) {
    return /^(?:external|archive):/.test(canonical(id));
  }

  function matchesAnnotation(ann, note, readerID) {
    if (!ann || ann.deleted_at) return false;
    const targetId = canonical(String(readerID ?? '').trim() || String(note?.id ?? '').trim());
    const annId = canonical(ann.note_id);
    if (targetId && annId && (isIsolated(targetId) || isIsolated(annId))) {
      return annId === targetId;
    }
    const lkey = lectureKeyOf(note, readerID);
    return Boolean(lkey) && String(ann.lecture_key ?? '').trim() === lkey;
  }

  const api = {canonical, published, lectureKeyOf, isIsolated, matchesAnnotation};
  if (root) {
    root.ICS = root.ICS || {};
    root.ICS.noteIdentity = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
