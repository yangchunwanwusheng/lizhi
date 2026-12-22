import test from 'node:test'
import assert from 'node:assert/strict'
import { createBackdropDismiss } from '../src/backdropDismiss.ts'

function makeOverlay({
  scrollHeight = 900,
  clientHeight = 900,
  scrollWidth = 1440,
  clientWidth = 1440,
  childRect = { left: 500, right: 940, top: 200, bottom: 600, width: 440, height: 400 },
} = {}) {
  return {
    scrollHeight,
    clientHeight,
    scrollWidth,
    clientWidth,
    getBoundingClientRect: () => ({ left: 0, right: clientWidth, top: 0, bottom: clientHeight, width: clientWidth, height: clientHeight }),
    children: [{ getBoundingClientRect: () => childRect }],
  }
}

function pointerEvent(overlay, overrides = {}) {
  return {
    target: overlay,
    currentTarget: overlay,
    isPrimary: true,
    pointerId: 1,
    pointerType: 'mouse',
    button: 0,
    clientX: 40,
    clientY: 40,
    ...overrides,
  }
}

function withSelection(text, fn) {
  const previous = globalThis.window
  globalThis.window = { getSelection: () => ({ toString: () => text }) }
  try {
    return fn()
  } finally {
    globalThis.window = previous
  }
}

test('direct backdrop tap closes modal', () => {
  let closed = 0
  const overlay = makeOverlay()
  const bd = createBackdropDismiss(() => { closed++ })
  bd.listeners.pointerdown(pointerEvent(overlay, { clientX: 50, clientY: 50 }))
  bd.listeners.pointerup(pointerEvent(overlay, { clientX: 52, clientY: 51 }))
  assert.equal(closed, 1)
})

test('inside-to-outside and outside-to-inside drags do not close modal', () => {
  let closed = 0
  const overlay = makeOverlay()
  const childTarget = {}
  const bd = createBackdropDismiss(() => { closed++ })

  // Inside -> outside
  bd.listeners.pointerdown(pointerEvent(overlay, { target: childTarget, clientX: 600, clientY: 300 }))
  bd.listeners.pointermove(pointerEvent(overlay, { clientX: 80, clientY: 300 }))
  bd.listeners.pointerup(pointerEvent(overlay, { clientX: 80, clientY: 300 }))
  assert.equal(closed, 0)

  // Outside -> inside (over child card rect even if target === overlay)
  bd.listeners.pointerdown(pointerEvent(overlay, { clientX: 80, clientY: 300 }))
  bd.listeners.pointermove(pointerEvent(overlay, { clientX: 600, clientY: 300 }))
  bd.listeners.pointerup(pointerEvent(overlay, { clientX: 600, clientY: 300 }))
  assert.equal(closed, 0)

  // Click strictly inside child rect when event.target === overlay (full-viewport dialog)
  bd.listeners.pointerdown(pointerEvent(overlay, { clientX: 650, clientY: 350 }))
  bd.listeners.pointerup(pointerEvent(overlay, { clientX: 650, clientY: 350 }))
  assert.equal(closed, 0)
})

test('drag beyond threshold, touch scroll, cancel, lost capture, and pointer mismatch never close', () => {
  let closed = 0
  const overlay = makeOverlay()
  const bd = createBackdropDismiss(() => { closed++ })

  // Drag > 8px on backdrop
  bd.listeners.pointerdown(pointerEvent(overlay, { clientX: 50, clientY: 50 }))
  bd.listeners.pointermove(pointerEvent(overlay, { clientX: 70, clientY: 50 }))
  bd.listeners.pointerup(pointerEvent(overlay, { clientX: 50, clientY: 50 }))
  assert.equal(closed, 0)

  // pointercancel
  bd.listeners.pointerdown(pointerEvent(overlay, { clientX: 50, clientY: 50 }))
  bd.listeners.pointercancel()
  bd.listeners.pointerup(pointerEvent(overlay, { clientX: 50, clientY: 50 }))
  assert.equal(closed, 0)

  // lostpointercapture
  bd.listeners.pointerdown(pointerEvent(overlay, { clientX: 50, clientY: 50 }))
  bd.listeners.lostpointercapture()
  bd.listeners.pointerup(pointerEvent(overlay, { clientX: 50, clientY: 50 }))
  assert.equal(closed, 0)

  // Different pointerId / multi-touch
  bd.listeners.pointerdown(pointerEvent(overlay, { pointerId: 1, clientX: 50, clientY: 50 }))
  bd.listeners.pointerup(pointerEvent(overlay, { pointerId: 2, clientX: 50, clientY: 50 }))
  assert.equal(closed, 0)

  // Secondary non-primary pointer
  bd.listeners.pointerdown(pointerEvent(overlay, { pointerId: 1, clientX: 50, clientY: 50 }))
  bd.listeners.pointerdown(pointerEvent(overlay, { pointerId: 2, isPrimary: false, clientX: 80, clientY: 80 }))
  bd.listeners.pointerup(pointerEvent(overlay, { pointerId: 1, clientX: 50, clientY: 50 }))
  assert.equal(closed, 0)

  // Right mouse button
  bd.listeners.pointerdown(pointerEvent(overlay, { button: 2, clientX: 50, clientY: 50 }))
  bd.listeners.pointerup(pointerEvent(overlay, { button: 2, clientX: 50, clientY: 50 }))
  assert.equal(closed, 0)
})

test('busy guard, scrollbar click, and newly created text selection block dismiss', () => {
  let busy = true
  let closed = 0
  const overlay = makeOverlay({ scrollHeight: 1600, clientHeight: 900, clientWidth: 1425 })
  const bd = createBackdropDismiss(() => { closed++ }, () => !busy)

  // Busy
  bd.listeners.pointerdown(pointerEvent(overlay, { clientX: 50, clientY: 50 }))
  bd.listeners.pointerup(pointerEvent(overlay, { clientX: 50, clientY: 50 }))
  assert.equal(closed, 0)

  busy = false
  // Scrollbar hit
  bd.listeners.pointerdown(pointerEvent(overlay, { clientX: 1435, clientY: 200 }))
  bd.listeners.pointerup(pointerEvent(overlay, { clientX: 1435, clientY: 200 }))
  assert.equal(closed, 0)

  // New text selection formed during pointer interaction
  withSelection('', () => {
    bd.listeners.pointerdown(pointerEvent(overlay, { clientX: 50, clientY: 50 }))
  })
  withSelection('selected text', () => {
    bd.listeners.pointerup(pointerEvent(overlay, { clientX: 50, clientY: 50 }))
  })
  assert.equal(closed, 0)
})
