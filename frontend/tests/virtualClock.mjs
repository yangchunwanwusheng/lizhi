const settle = () => new Promise((resolve) => setImmediate(resolve));

/** 虚拟时钟。定时器按先后触发，每次触发前先让已经就绪的异步任务跑完。 */
export class Clock {
  now = 100000;
  timers = new Map();
  id = 0;
  set = (fn, ms = 0) => (this.timers.set(++this.id, { at: this.now + Math.max(0, ms), fn }), this.id);
  every = (fn, ms) => {
    const id = ++this.id;
    const next = () => this.timers.set(id, { at: this.now + ms, fn: () => { next(); fn(); } });
    next();
    return id;
  };
  clear = (id) => this.timers.delete(id);
  async run(ms) {
    const end = this.now + ms;
    for (;;) {
      await settle();
      const next = [...this.timers].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
      if (!next) break;
      this.timers.delete(next[0]);
      this.now = next[1].at;
      next[1].fn();
    }
    this.now = end;
    await settle();
  }
}
