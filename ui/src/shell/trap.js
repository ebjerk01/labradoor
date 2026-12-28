// use:trap — a dialog keeps the keyboard: focus goes into it (to `[data-first]`, else its first control), Tab goes round
// inside it, and when it closes focus returns to where it was.
const CONTROLS = 'button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]';

export function trap(node) {
  const before = document.activeElement;
  const controls = () => [...node.querySelectorAll(CONTROLS)].filter((e) => e.getClientRects().length);
  queueMicrotask(() => { if (!node.contains(document.activeElement)) (node.querySelector('[data-first]') || controls()[0])?.focus(); });
  function key(e) {
    if (e.key !== 'Tab') return;
    const list = controls();
    if (!list.length) return;
    const end = e.shiftKey ? list[0] : list[list.length - 1];
    if (document.activeElement === end || !node.contains(document.activeElement)) {
      e.preventDefault();
      (e.shiftKey ? list[list.length - 1] : list[0]).focus();
    }
  }
  node.addEventListener('keydown', key);
  return {
    destroy() {
      node.removeEventListener('keydown', key);
      if (before?.isConnected && (document.activeElement === document.body || node.contains(document.activeElement))) before.focus();
    },
  };
}
