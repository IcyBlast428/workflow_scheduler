export const dialogStack = [];
const origins = new Map();
const inertElements = new Map();
let originalOverflow = '';
let observer;

// 只观察通向顶层弹窗的各级容器，日志追加和表单重绘不需要重设背景。
function reconcile() {
  observer?.disconnect();
  const blocked = new Set();
  const top = dialogStack.at(-1);
  if (top?.isConnected) {
    for (let branch = top; branch.parentElement; branch = branch.parentElement) {
      const parent = branch.parentElement;
      observer.observe(parent, { childList: true });
      for (const sibling of parent.children) {
        if (sibling !== branch && !sibling.matches('.toast-root, script, style, link')) blocked.add(sibling);
      }
      if (parent === document.body) break;
    }
  }
  for (const [element, value] of inertElements) {
    if (blocked.has(element)) continue;
    element.inert = value;
    inertElements.delete(element);
  }
  for (const element of blocked) {
    if (!inertElements.has(element)) inertElements.set(element, element.inert);
    element.inert = true;
  }
}

function updateStack() {
  dialogStack.forEach((element, index) => { element.style.zIndex = String(100 + index * 10); });
  reconcile();
  document.dispatchEvent(new Event('wfs:dialogs'));
}

export function enterDialog(element, origin = document.activeElement) {
  if (origins.has(element)) return;
  if (!dialogStack.length) {
    originalOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    observer = new MutationObserver(reconcile);
  }
  origins.set(element, origin);
  dialogStack.push(element);
  updateStack();
}

export function leaveDialog(element) {
  const index = dialogStack.indexOf(element);
  if (index < 0) return;
  const origin = origins.get(element);
  const above = dialogStack[index + 1];
  origins.delete(element);
  dialogStack.splice(index, 1);
  // 下层先卸载时，把它的返回位置交给上层，避免将焦点移出仍打开的弹窗。
  if (above) origins.set(above, origin);
  updateStack();
  if (above) return;
  const parent = dialogStack.at(-1);
  if (!parent) {
    observer = null;
    document.body.style.overflow = originalOverflow;
  }
  // 确认操作可能同时移除下层的触发按钮，待界面更新后再恢复焦点。
  const restore = () => {
    if (dialogStack.at(-1) !== parent || document.activeElement !== document.body) return;
    if (origin?.isConnected && (!parent || parent.contains(origin))) origin.focus();
    if (parent && !parent.contains(document.activeElement)) {
      parent.querySelector('[role="dialog"]')?.focus({ preventScroll: true });
    }
  };
  if (parent) requestAnimationFrame(restore);
  else queueMicrotask(restore);
}
