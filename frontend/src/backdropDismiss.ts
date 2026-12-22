/** 仅当同一次主指针操作在真正遮罩上按下并在遮罩上松开、且无拖选时才允许关闭。 */

const DRAG_THRESHOLD_PX = 8;

type ActivePointer = {
  pointerId: number;
  startX: number;
  startY: number;
  hadSelection: boolean;
};

type PointerLike = {
  target: EventTarget | null;
  currentTarget: EventTarget | null;
  isPrimary: boolean;
  pointerId: number;
  pointerType: string;
  button: number;
  clientX: number;
  clientY: number;
};

type RectLike = { left: number; right: number; top: number; bottom: number; width: number; height: number };

type ElementLike = {
  scrollHeight: number;
  clientHeight: number;
  scrollWidth: number;
  clientWidth: number;
  children?: ArrayLike<{ getBoundingClientRect: () => RectLike }>;
  getBoundingClientRect: () => RectLike;
};

function hasSelection(): boolean {
  try {
    return Boolean(typeof window !== 'undefined' && window.getSelection && window.getSelection()?.toString());
  } catch {
    return false;
  }
}

function isTrueBackdrop(event: PointerLike): boolean {
  if (event.target !== event.currentTarget || !event.currentTarget) return false;
  const el = event.currentTarget as unknown as ElementLike;
  if (typeof el.getBoundingClientRect !== 'function') return false;
  const box = el.getBoundingClientRect();
  // 排除原生滚动条上的点击/拖动
  if (el.scrollHeight > el.clientHeight && event.clientX >= box.left + el.clientWidth) return false;
  if (el.scrollWidth > el.clientWidth && event.clientY >= box.top + el.clientHeight) return false;
  // 排除可见直接子卡片矩形内的命中（兼容 full-viewport dialog 与普通遮罩 div）
  const children = el.children;
  if (children) {
    for (let i = 0; i < children.length; i++) {
      const child = children[i];
      if (!child || typeof child.getBoundingClientRect !== 'function') continue;
      const rect = child.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) continue;
      if (
        event.clientX >= rect.left &&
        event.clientX <= rect.right &&
        event.clientY >= rect.top &&
        event.clientY <= rect.bottom
      ) {
        return false;
      }
    }
  }
  return true;
}

export function createBackdropDismiss(onClose: () => void, canClose: () => boolean = () => true) {
  let active: ActivePointer | null = null;

  function reset() {
    active = null;
  }

  function pointerdown(event: PointerLike) {
    if (!event.isPrimary || (active !== null && active.pointerId !== event.pointerId)) {
      active = null;
      return;
    }
    if (event.pointerType === 'mouse' && event.button !== 0) {
      active = null;
      return;
    }
    if (!canClose() || !isTrueBackdrop(event)) {
      active = null;
      return;
    }
    active = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      hadSelection: hasSelection(),
    };
  }

  function pointermove(event: PointerLike) {
    if (!active || event.pointerId !== active.pointerId) return;
    if (Math.hypot(event.clientX - active.startX, event.clientY - active.startY) > DRAG_THRESHOLD_PX) {
      active = null;
    }
  }

  function pointerup(event: PointerLike) {
    const current = active;
    active = null;
    if (!current || !event.isPrimary || event.pointerId !== current.pointerId) return;
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    if (!canClose()) return;
    if (Math.hypot(event.clientX - current.startX, event.clientY - current.startY) > DRAG_THRESHOLD_PX) return;
    if (!isTrueBackdrop(event)) return;
    if (!current.hadSelection && hasSelection()) return;
    onClose();
  }

  const listeners = {
    pointerdown,
    pointermove,
    pointerup,
    pointercancel: reset,
    lostpointercapture: reset,
  };

  return { listeners, reset };
}
